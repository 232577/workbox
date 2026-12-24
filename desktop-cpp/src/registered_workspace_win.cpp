#include "registered_workspace_win.hpp"
#include "registered_workspace_manifest.hpp"
#include "registered_workspace_win_config.hpp"
#include "project_store.hpp"

#ifndef _WIN32
#error Registered Windows owner must never be compiled on an unverified platform
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <aclapi.h>
#include <sddl.h>
#include <QCryptographicHash>
#include <QDir>
#include <QFileDialog>
#include <QSettings>
#include <algorithm>
#include <array>
#include <cstddef>
#include <cstring>
#include <optional>
#include <iterator>
#include <string_view>
#include <stdexcept>
#include <vector>

namespace workbox::prototype {
namespace {
using Path=std::filesystem::path;
using Result=RegisteredWorkspaceWin::Result;

// Handle-backed fixture admission. This is deliberately not an ACL writer,
// production identity, Python-compatible lease, or general persistent owner.
class Handle {
public:
    Handle()=default;
    explicit Handle(HANDLE h):h_(h){}
    ~Handle(){reset();}
    Handle(const Handle&)=delete;
    Handle& operator=(const Handle&)=delete;
    Handle(Handle&& other) noexcept:h_(std::exchange(other.h_,INVALID_HANDLE_VALUE)){}
    Handle& operator=(Handle&& other) noexcept {
        if(this!=&other){reset();h_=std::exchange(other.h_,INVALID_HANDLE_VALUE);}return *this;
    }
    explicit operator bool() const noexcept {return h_!=INVALID_HANDLE_VALUE&&h_!=nullptr;}
    HANDLE get() const noexcept {return h_;}
private:
    void reset() noexcept {if(*this)CloseHandle(h_);h_=INVALID_HANDLE_VALUE;}
    HANDLE h_=INVALID_HANDLE_VALUE;
};
struct TokenUserFact {
    std::vector<unsigned char> userSid,systemSid;
    QString text;
};
struct LocalDescriptor {
    PSECURITY_DESCRIPTOR value=nullptr;
    ~LocalDescriptor(){if(value)LocalFree(value);}
    LocalDescriptor()=default;
    LocalDescriptor(const LocalDescriptor&)=delete;
    LocalDescriptor& operator=(const LocalDescriptor&)=delete;
};
Path asNativePath(const QString& value){return Path(QDir::toNativeSeparators(value).toStdWString());}
QString configuredRoot(){return QString::fromUtf8(WORKBOX_WIN_QA_ROOT_UTF8);}
QString parentText(const QString& value){return value.left(value.lastIndexOf(u'/'));}
QString leafText(const QString& value){return value.mid(value.lastIndexOf(u'/')+1);}

bool rootSyntax(const QString& value)
{
    const auto prefix=QStringLiteral("wb-native-owner-qa-");
    const auto name=leafText(value);
    return isRegisteredWorkspaceCanonicalPath(value) && name.startsWith(prefix) &&
           isRegisteredWorkspaceId(name.mid(prefix.size()));
}
std::optional<TokenUserFact> currentUser()
{
    HANDLE raw=nullptr;
    if(!OpenProcessToken(GetCurrentProcess(),TOKEN_QUERY,&raw))return {};
    Handle token(raw);DWORD bytes=0;
    if(GetTokenInformation(token.get(),TokenUser,nullptr,0,&bytes) ||
       GetLastError()!=ERROR_INSUFFICIENT_BUFFER || bytes<sizeof(TOKEN_USER)||bytes>65536)return {};
    std::vector<unsigned char> data(bytes);
    if(!GetTokenInformation(token.get(),TokenUser,data.data(),bytes,&bytes))return {};
    const auto* info=reinterpret_cast<const TOKEN_USER*>(data.data());
    if(!info->User.Sid||!IsValidSid(info->User.Sid))return {};
    TokenUserFact result;
    result.userSid.resize(GetLengthSid(info->User.Sid));
    if(!CopySid(static_cast<DWORD>(result.userSid.size()),result.userSid.data(),info->User.Sid))return {};
    result.systemSid.resize(SECURITY_MAX_SID_SIZE);
    auto systemBytes=static_cast<DWORD>(result.systemSid.size());
    if(!CreateWellKnownSid(WinLocalSystemSid,nullptr,result.systemSid.data(),&systemBytes))return {};
    result.systemSid.resize(systemBytes);
    if(EqualSid(result.userSid.data(),result.systemSid.data()))return {}; // independent ordinary QA user
    LPWSTR text=nullptr;
    if(!ConvertSidToStringSidW(result.userSid.data(),&text))return {};
    result.text=QString::fromWCharArray(text);
    LocalFree(text);
    return result;
}
std::unique_ptr<LocalDescriptor> privateAcl(HANDLE handle,const TokenUserFact& token)
{
    auto sd=std::make_unique<LocalDescriptor>();
    PSID owner=nullptr;PACL dacl=nullptr;
    if(GetSecurityInfo(handle,SE_FILE_OBJECT,OWNER_SECURITY_INFORMATION|DACL_SECURITY_INFORMATION,
        &owner,nullptr,&dacl,nullptr,&sd->value)!=ERROR_SUCCESS || !sd->value||!owner||!dacl||
        !IsValidSecurityDescriptor(sd->value)||!IsValidSid(owner)||
        !EqualSid(owner,const_cast<unsigned char*>(token.userSid.data()))||!IsValidAcl(dacl))return {};
    SECURITY_DESCRIPTOR_CONTROL control{};DWORD revision=0;
    if(!GetSecurityDescriptorControl(sd->value,&control,&revision)||
       !(control&SE_DACL_PRESENT)||!(control&SE_DACL_PROTECTED))return {};
    ACL_SIZE_INFORMATION facts{};
    if(!GetAclInformation(dacl,&facts,sizeof facts,AclSizeInformation)||facts.AceCount!=2)return {};
    // Exact deliberately narrow provisioner strategy: two explicit full-file
    // allows, the actual non-system token SID and LocalSystem. Refuse broad,
    // inherited, unknown/object/callback ACEs and unreadable security.
    bool user=false,system=false;
    for(DWORD i=0;i<facts.AceCount;++i){
        void* rawAce=nullptr;
        if(!GetAce(dacl,i,&rawAce)||!rawAce)return {};
        const auto* ace=static_cast<const ACCESS_ALLOWED_ACE*>(rawAce);
        if(ace->Header.AceType!=ACCESS_ALLOWED_ACE_TYPE||ace->Header.AceFlags!=0||
           ace->Mask!=FILE_ALL_ACCESS||ace->Header.AceSize<offsetof(ACCESS_ALLOWED_ACE,SidStart)+8)return {};
        auto sid=const_cast<DWORD*>(&ace->SidStart);
        if(!IsValidSid(sid)||GetLengthSid(sid)>ace->Header.AceSize-offsetof(ACCESS_ALLOWED_ACE,SidStart))return {};
        if(EqualSid(sid,const_cast<unsigned char*>(token.userSid.data()))&&!user)user=true;
        else if(EqualSid(sid,const_cast<unsigned char*>(token.systemSid.data()))&&!system)system=true;
        else return {};
    }
    if(!user||!system)return {};
    return sd;
}
bool fixedNtfs(const Path& p)
{
    const auto s=p.native();
    if(s.size()<3||s.size()>=32760||s[1]!=L':'||s[2]!=L'\\')return false;
    wchar_t type[32]{};
    return GetDriveTypeW(p.root_path().c_str())==DRIVE_FIXED &&
        GetVolumeInformationW(p.root_path().c_str(),nullptr,0,nullptr,nullptr,nullptr,type,32) &&
        CompareStringOrdinal(type,-1,L"NTFS",-1,TRUE)==CSTR_EQUAL;
}
bool sameLocalName(HANDLE handle,const Path& path)
{
    std::vector<wchar_t> out(32768);
    const auto n=GetFinalPathNameByHandleW(handle,out.data(),static_cast<DWORD>(out.size()),
        FILE_NAME_NORMALIZED|VOLUME_NAME_DOS);
    if(n<=4||n>=out.size())return false;
    const std::wstring_view full(out.data(),n),prefix=L"\\\\?\\";
    const auto expected=path.native();
    // No expansion/fallback for DOS aliases or junctions.
    return full.starts_with(prefix)&&CompareStringOrdinal(full.data()+4,static_cast<int>(n-4),
        expected.data(),static_cast<int>(expected.size()),TRUE)==CSTR_EQUAL;
}
QString fileIdentity(HANDLE h)
{
    FILE_ID_INFO info{};
    if(!GetFileInformationByHandleEx(h,FileIdInfo,&info,sizeof info)||!info.VolumeSerialNumber||
       std::all_of(std::begin(info.FileId.Identifier),std::end(info.FileId.Identifier),[](auto c){return c==0;}))return {};
    return QString::number(static_cast<qulonglong>(info.VolumeSerialNumber))+u':'+QString::fromLatin1(
        QByteArray(reinterpret_cast<const char*>(info.FileId.Identifier),sizeof info.FileId.Identifier).toHex());
}
Handle openDirectory(const Path& path,bool verifyPrivate,const TokenUserFact& token)
{
    // Data read access and no delete-share, not an attributes-only pin.
    Handle dir(CreateFileW(path.c_str(),FILE_LIST_DIRECTORY|FILE_READ_ATTRIBUTES|SYNCHRONIZE|(verifyPrivate?READ_CONTROL:0),
        FILE_SHARE_READ|FILE_SHARE_WRITE,nullptr,OPEN_EXISTING,FILE_FLAG_BACKUP_SEMANTICS|FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
    BY_HANDLE_FILE_INFORMATION facts{};
    if(!dir||GetFileType(dir.get())!=FILE_TYPE_DISK||!GetFileInformationByHandle(dir.get(),&facts)||
       !(facts.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)||(facts.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT)||
       !sameLocalName(dir.get(),path)||fileIdentity(dir.get()).isEmpty()||
       (verifyPrivate&&!privateAcl(dir.get(),token)))return {};
    return dir;
}
using DirectoryChain=std::vector<Handle>;
bool pinRoot(const Path& root,const TokenUserFact& user,DirectoryChain& chain)
{
    if(!root.is_absolute()||!fixedNtfs(root))return false;
    Path at=root.root_path();
    auto first=openDirectory(at,false,user);
    if(!first)return false;
    chain.push_back(std::move(first));
    for(const auto& part:root.relative_path()){
        at/=part;
        auto h=openDirectory(at,at==root,user);
        if(!h)return false;
        chain.push_back(std::move(h));
    }
    return chain.size()>1;
}
bool ordinaryRegular(HANDLE h,const Path& path)
{
    BY_HANDLE_FILE_INFORMATION f{};
    return h!=INVALID_HANDLE_VALUE&&GetFileType(h)==FILE_TYPE_DISK&&sameLocalName(h,path)&&
        GetFileInformationByHandle(h,&f)&&f.nNumberOfLinks==1&&
        !(f.dwFileAttributes&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT|FILE_ATTRIBUTE_OFFLINE));
}
bool onlyUnnamedStream(HANDLE h,LONGLONG length)
{
    alignas(FILE_STREAM_INFO) std::array<std::byte,4096> data{};
    if(!GetFileInformationByHandleEx(h,FileStreamInfo,data.data(),static_cast<DWORD>(data.size())))return false;
    FILE_STREAM_INFO info{};
    std::memcpy(&info,data.data(),sizeof info);
    constexpr std::wstring_view stream=L"::$DATA";
    return info.NextEntryOffset==0 && info.StreamSize.QuadPart==length &&
        info.StreamNameLength==stream.size()*sizeof(wchar_t)&&
        std::memcmp(data.data()+offsetof(FILE_STREAM_INFO,StreamName),stream.data(),info.StreamNameLength)==0;
}
Handle readExisting(const Path& path,DWORD share,DWORD* failure=nullptr)
{
    const auto file=CreateFileW(path.c_str(),GENERIC_READ|READ_CONTROL,share,nullptr,OPEN_EXISTING,
                               FILE_FLAG_OPEN_REPARSE_POINT|FILE_FLAG_SEQUENTIAL_SCAN,nullptr);
    if(failure)*failure=file==INVALID_HANDLE_VALUE?GetLastError():ERROR_SUCCESS;
    return Handle(file);
}
std::optional<QByteArray> readExact(HANDLE h,const Path& path,qsizetype cap,const TokenUserFact& token)
{
    LARGE_INTEGER size{},zero{};
    if(!ordinaryRegular(h,path)||!privateAcl(h,token)||!GetFileSizeEx(h,&size)||
       size.QuadPart<=0||size.QuadPart>cap||!onlyUnnamedStream(h,size.QuadPart)||
       !SetFilePointerEx(h,zero,nullptr,FILE_BEGIN))return {};
    const auto before=fileIdentity(h);
    if(before.isEmpty())return {};
    QByteArray data;data.reserve(static_cast<qsizetype>(size.QuadPart));
    std::array<char,65536> buf{};
    while(data.size()<size.QuadPart){
        DWORD got=0;
        const auto want=static_cast<DWORD>(std::min<LONGLONG>(buf.size(),size.QuadPart-data.size()));
        if(!ReadFile(h,buf.data(),want,&got,nullptr)||!got||got>want)return {};
        data.append(buf.data(),static_cast<qsizetype>(got));
    }
    DWORD tail=0;LARGE_INTEGER after{};
    if(!ReadFile(h,buf.data(),1,&tail,nullptr)||tail||!GetFileSizeEx(h,&after)||after.QuadPart!=size.QuadPart||
       fileIdentity(h)!=before||!ordinaryRegular(h,path)||!onlyUnnamedStream(h,size.QuadPart))return {};
    return data;
}
QString sha(const QByteArray& value)
{
    return QString::fromLatin1(QCryptographicHash::hash(value,QCryptographicHash::Sha256).toHex());
}
bool absent(const Path& path)
{
    SetLastError(ERROR_SUCCESS);
    return GetFileAttributesW(path.c_str())==INVALID_FILE_ATTRIBUTES&&GetLastError()==ERROR_FILE_NOT_FOUND;
}
bool noForeignState(const Path& database)
{
    for(const auto* suffix:{L"-wal",L"-shm",L"-journal",L".session.lock"}){
        auto other=database;other+=suffix;
        if(!absent(other))return false;
    }
    return true;
}
constexpr qsizetype maxSeedBytes=64*1024*1024;
bool closedSeed(const QByteArray& bytes)
{
    return bytes.size()>=100 && bytes.left(16)==QByteArray("SQLite format 3\0",16) &&
           bytes[18]==1 && bytes[19]==1;
}
bool expectedWorkspacePath(const QString& selected,QString& workspace)
{
    const auto root=configuredRoot();
    if(!rootSyntax(root)||!isRegisteredWorkspaceCanonicalPath(selected)||
       leafText(selected)!=QStringLiteral("workspace.json"))return false;
    workspace=parentText(selected);
    const auto prefix=QStringLiteral("cpp-registered-win-workspace-");
    const auto child=leafText(workspace);
    return parentText(workspace)==root&&child.startsWith(prefix)&&
           isRegisteredWorkspaceId(child.mid(prefix.size()));
}
} // namespace

struct RegisteredWorkspaceWinUi::Impl {
    TokenUserFact user;
    Path root,settings,results;
    DirectoryChain pins;
    Handle settingsHandle,resultsHandle;
    bool probe(const QString& path,Path& result) const
    {
        const auto clean=QDir::fromNativeSeparators(path);
        const auto prefix=QStringLiteral("probe-"),suffix=QStringLiteral(".txt");
        const auto name=leafText(clean);
        if(!isRegisteredWorkspaceCanonicalPath(clean)||
           parentText(clean)!=configuredRoot()+QStringLiteral("/probe-results")||
           !name.startsWith(prefix)||!name.endsWith(suffix)||
           !isRegisteredWorkspaceId(name.mid(prefix.size(),name.size()-prefix.size()-suffix.size())))return false;
        result=asNativePath(clean);
        return sameLocalName(resultsHandle.get(),results)&&
               privateAcl(resultsHandle.get(),user)&&absent(result);
    }
};
RegisteredWorkspaceWinUi::RegisteredWorkspaceWinUi()=default;
RegisteredWorkspaceWinUi::~RegisteredWorkspaceWinUi()=default;
std::unique_ptr<RegisteredWorkspaceWinUi> RegisteredWorkspaceWinUi::prepare()
try {
    const auto root=configuredRoot();
    auto user=currentUser();
    if(!rootSyntax(root)||!user)return {};
    auto ui=std::unique_ptr<RegisteredWorkspaceWinUi>(new RegisteredWorkspaceWinUi);
    ui->impl_=std::make_unique<Impl>();auto& x=*ui->impl_;
    x.user=std::move(*user);x.root=asNativePath(root);
    if(!pinRoot(x.root,x.user,x.pins))return {};
    x.settings=x.root/L"chooser-settings";x.results=x.root/L"probe-results";
    x.settingsHandle=openDirectory(x.settings,true,x.user);
    x.resultsHandle=openDirectory(x.results,true,x.user);
    if(!x.settingsHandle||!x.resultsHandle)return {};
    QSettings::setDefaultFormat(QSettings::IniFormat);
    const auto isolated=root+QStringLiteral("/chooser-settings");
    QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,isolated);
    QSettings::setPath(QSettings::IniFormat,QSettings::SystemScope,isolated);
    return ui;
}catch(...){return {};}
QString RegisteredWorkspaceWinUi::chooseManifest() const
{
    if(!impl_||!impl_->settingsHandle)return {};
    // Do not open native OS recent-file dialogs or ordinary user settings.
    return QFileDialog::getOpenFileName(nullptr,QStringLiteral("选择已登记匿名 Windows 只读工作区"),
        configuredRoot(),QStringLiteral("工作区登记文件 (workspace.json)"),nullptr,QFileDialog::DontUseNativeDialog);
}
bool RegisteredWorkspaceWinUi::acceptsFreshProbe(const QString& path) const
try {Path out;return impl_&&impl_->probe(path,out);}catch(...){return false;}
bool RegisteredWorkspaceWinUi::writeFreshProbe(const QString& path,const QByteArray& data) const
try {
    Path out;
    if(!impl_||data.isEmpty()||data.size()>4096||!impl_->probe(path,out))return false;
    auto& x=*impl_;
    // Native CREATE_NEW only within the pre-registered QA result directory.
    // Never overwrite a raced probe, and no ACL mutation of existing files.
    auto security=privateAcl(x.resultsHandle.get(),x.user);
    if(!security)return false;
    SECURITY_ATTRIBUTES attrs{sizeof attrs,security->value,FALSE};
    Handle f(CreateFileW(out.c_str(),GENERIC_READ|GENERIC_WRITE|READ_CONTROL,0,&attrs,CREATE_NEW,
                        FILE_ATTRIBUTE_NORMAL|FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
    if(!f||!ordinaryRegular(f.get(),out)||!privateAcl(f.get(),x.user))return false;
    DWORD written=0;
    return WriteFile(f.get(),data.constData(),static_cast<DWORD>(data.size()),&written,nullptr)&&
        written==static_cast<DWORD>(data.size())&&FlushFileBuffers(f.get());
}catch(...){return false;}

struct RegisteredWorkspaceWin::Impl {
    TokenUserFact user;
    Path qaRoot,workspace,record,database,lease;
    DirectoryChain parents;
    Handle workspaceHandle,recordHandle,leaseHandle,seedHandle;
    RegisteredWorkspaceManifest manifest;
    QString recordDigest,recordIdentity;
    bool sealed() const
    {
        if(!noForeignState(database)||!privateAcl(parents.back().get(),user)||!privateAcl(workspaceHandle.get(),user)||
            !sameLocalName(parents.back().get(),qaRoot)||fileIdentity(parents.back().get())!=manifest.qaRootIdentity||
            !sameLocalName(workspaceHandle.get(),workspace)||fileIdentity(workspaceHandle.get())!=manifest.workspaceIdentity||
            !sameLocalName(recordHandle.get(),record)||fileIdentity(recordHandle.get())!=recordIdentity||
            !sameLocalName(leaseHandle.get(),lease)||fileIdentity(leaseHandle.get())!=manifest.leaseIdentity||
            !sameLocalName(seedHandle.get(),database)||fileIdentity(seedHandle.get())!=manifest.databaseIdentity)return false;
        auto recordBytes=readExact(recordHandle.get(),record,8192,user);
        auto leaseBytes=readExact(leaseHandle.get(),lease,4096,user);
        auto data=readExact(seedHandle.get(),database,maxSeedBytes,user);
        return recordBytes&&sha(*recordBytes)==recordDigest&&leaseBytes&&
               *leaseBytes==QByteArray("anonymous-owner-v1:")+manifest.workspaceId.toLatin1()+'\n'&&
               sha(*leaseBytes)==manifest.leaseDigest&&data&&closedSeed(*data)&&
               sha(*data)==manifest.databaseDigest&&noForeignState(database);
    }
};
RegisteredWorkspaceWin::RegisteredWorkspaceWin()=default;
RegisteredWorkspaceWin::~RegisteredWorkspaceWin()=default;
bool RegisteredWorkspaceWin::requiresRegistration(const QString& positional)
{
    // Lexical routing only; no native metadata or filesystem resolution here.
    // Physical identity and all Win32 handles are checked only by open().
    return isRegisteredWorkspaceReservedRoute(positional,configuredRoot(),QDir::currentPath());
}
std::pair<Result,std::unique_ptr<RegisteredWorkspaceWin>> RegisteredWorkspaceWin::open(
    const QString& selectedRegistration,const QString& trustedExternalPin)
try {
    const auto selected=QDir::fromNativeSeparators(selectedRegistration);
    QString workspace;
    if(!isRegisteredWorkspaceSha256(trustedExternalPin)||!expectedWorkspacePath(selected,workspace))return {Result::refused,nullptr};
    auto user=currentUser();if(!user)return {Result::refused,nullptr};
    auto owner=std::unique_ptr<RegisteredWorkspaceWin>(new RegisteredWorkspaceWin);
    owner->impl_=std::make_unique<Impl>();auto& x=*owner->impl_;
    x.user=std::move(*user);x.qaRoot=asNativePath(configuredRoot());x.workspace=asNativePath(workspace);
    if(!pinRoot(x.qaRoot,x.user,x.parents))return {Result::refused,nullptr};
    x.workspaceHandle=openDirectory(x.workspace,true,x.user);
    if(!x.workspaceHandle)return {Result::refused,nullptr};
    x.record=asNativePath(selected);x.database=x.workspace/L"fixture.sqlite";x.lease=x.workspace/L"anonymous-owner.lease";
    x.recordHandle=readExisting(x.record,FILE_SHARE_READ);
    if(!x.recordHandle)return {Result::refused,nullptr};
    auto bytes=readExact(x.recordHandle.get(),x.record,8192,x.user);
    if(!bytes)return {Result::refused,nullptr};
    auto manifest=parseRegisteredWorkspaceManifest(*bytes,trustedExternalPin);
    if(!manifest||manifest->workspacePath!=workspace||manifest->ownerSid!=x.user.text||
       manifest->qaRootIdentity!=fileIdentity(x.parents.back().get())||
       manifest->workspaceIdentity!=fileIdentity(x.workspaceHandle.get())||
       !noForeignState(x.database))return {Result::refused,nullptr};
    x.manifest=std::move(*manifest);x.recordDigest=trustedExternalPin;x.recordIdentity=fileIdentity(x.recordHandle.get());
    if(x.recordIdentity.isEmpty())return {Result::refused,nullptr};
    // Mature Windows sharing, pre-existing immutable QA sentinel, no stale PID
    // inference, no removal/creation, no interoperability claim with Python.
    DWORD lockFailure=ERROR_SUCCESS;
    x.leaseHandle=readExisting(x.lease,0,&lockFailure);
    if(!x.leaseHandle)return {lockFailure==ERROR_SHARING_VIOLATION?Result::busy:Result::refused,nullptr};
    auto leaseBytes=readExact(x.leaseHandle.get(),x.lease,4096,x.user);
    if(!leaseBytes||fileIdentity(x.leaseHandle.get())!=x.manifest.leaseIdentity||
       sha(*leaseBytes)!=x.manifest.leaseDigest||!noForeignState(x.database))return {Result::refused,nullptr};
    // Actual data read access, deny write/delete sharing, kept until UI/store
    // are destroyed. Never rely on FILE_READ_ATTRIBUTES-only path observation.
    x.seedHandle=readExisting(x.database,FILE_SHARE_READ);
    if(!x.seedHandle||!x.sealed())return {Result::refused,nullptr};
    return {Result::ready,std::move(owner)};
}catch(...){return {Result::refused,nullptr};}
const Path& RegisteredWorkspaceWin::databasePath() const
{
    if(!impl_)throw std::runtime_error("Registered Windows owner unavailable.");
    return impl_->database;
}
std::unique_ptr<ProjectStore> RegisteredWorkspaceWin::readOnlyStore() const
{
    // Hold exact admitted filesystem handles throughout the standard real
    // SQLite read-only open and backup. No deserialize or disk temp assumption.
    if(!impl_||!impl_->sealed())throw std::runtime_error("Registered anonymous source changed.");
    auto store=std::unique_ptr<ProjectStore>(new ProjectStore(impl_->database,true));
    if(!impl_->sealed()||store->canEdit())throw std::runtime_error("Registered anonymous read-only source rejected.");
    return store;
}

} // namespace workbox::prototype
