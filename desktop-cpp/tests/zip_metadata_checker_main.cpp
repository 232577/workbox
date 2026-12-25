#define NOMINMAX
#include <windows.h>
#include <psapi.h>
#include "zip_metadata_checker.hpp"
#include "project_name_comparison.hpp"
#include <archive.h>
#include <zlib.h>
#include <algorithm>
#include <bit>
#include <fstream>
#include <iterator>
#include <filesystem>
#include <iostream>
#include <string_view>

using namespace workbox::prototype;
namespace fs=std::filesystem;
namespace {
enum class Fault { none, cancelMid, lateAds };
Fault fault{};
std::stop_source* sourceStop=nullptr;
fs::path lateStream;
bool acted=false, faultOK=false, simulateMissingIcu=false;
std::string hex(std::string_view s) {
    std::string out;out.reserve(2*s.size());
    constexpr std::string_view digits="0123456789abcdef";
    for(const unsigned char c:s) {out+=digits[c>>4];out+=digits[c&15];}
    return out;
}
std::string readSmall(const fs::path& path) {
    // Only fixture sentinel files, never an archive member or a user file.
    std::ifstream in(path,std::ios::binary);
    if(!in)return {};
    std::array<char,64> data{};
    in.read(data.data(),static_cast<std::streamsize>(data.size()));
    return {data.data(),static_cast<std::size_t>(in.gcount())};
}
std::string modulePathHex(HMODULE module) {
    if(!module)return {};
    std::wstring path(32768,L'\0');
    const auto n=GetModuleFileNameW(module,path.data(),static_cast<DWORD>(path.size()));
    if(!n||n>=path.size())return {};
    const int bytes=WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,path.data(),static_cast<int>(n),nullptr,0,nullptr,nullptr);
    if(bytes<=0)return {};
    std::string utf8(bytes,'\0');
    if(WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,path.data(),static_cast<int>(n),utf8.data(),bytes,nullptr,nullptr)!=bytes)return {};
    return hex(utf8);
}
std::string dllFor(const char* exportName) {
    // vcpkg headers can deliberately omit dllimport, so &function may point
    // at an EXE import thunk. Locate the unique loaded module exporting the
    // required API and verify the export address actually belongs to that DLL.
    std::array<HMODULE,256> modules{};
    DWORD needed{};
    if(!K32EnumProcessModules(GetCurrentProcess(),modules.data(),static_cast<DWORD>(sizeof modules),&needed)||
       needed>sizeof modules||needed%sizeof(HMODULE))return {};
    HMODULE selected{};
    const auto main=GetModuleHandleW(nullptr);
    for(std::size_t i=0;i<needed/sizeof(HMODULE);++i) {
        const auto module=modules[i];
        if(module==main)continue;
        const auto proc=GetProcAddress(module,exportName);
        if(!proc)continue;
        HMODULE actual{};
        static_assert(sizeof(proc)==sizeof(LPCWSTR));
        if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                              std::bit_cast<LPCWSTR>(proc),&actual)||actual!=module||selected)return {};
        selected=module;
    }
    return modulePathHex(selected);
}
std::string dotted(const UVersionInfo& v) {
    return std::to_string(v[0])+"."+std::to_string(v[1])+"."+std::to_string(v[2])+"."+std::to_string(v[3]);
}
int runtimeInfo() {
    const detail::SystemNameIcu icu;
    const auto unicode=icu.get<decltype(&::u_getUnicodeVersion)>("u_getUnicodeVersion");
    if(!unicode)return 3;
    UVersionInfo version{};unicode(version);
    const auto library=icu.get<decltype(&::u_getVersion)>("u_getVersion");
    UVersionInfo icuVersion{};if(library)library(icuVersion);
    const auto archivePath=dllFor("archive_version_number"), zlibPath=dllFor("zlibVersion");
    const auto icuPath=modulePathHex(GetModuleHandleW(L"icu.dll"));
    const auto* details=archive_version_details();
    const auto* archiveText=archive_version_string();
    const auto* archiveZlib=archive_zlib_version();
    const auto* zlibText=zlibVersion();
    if(archivePath.empty()||zlibPath.empty()||icuPath.empty()||!details||!archiveText||!archiveZlib||!zlibText)return 3;
    std::cout<<"archive-header="<<ARCHIVE_VERSION_NUMBER<<'\n'
             <<"archive-runtime="<<archive_version_number()<<'\n'
             <<"archive-version="<<archiveText<<'\n'
             <<"archive-details="<<details<<'\n'
             <<"archive-zlib-header="<<archiveZlib<<'\n'
             <<"zlib-header="<<ZLIB_VERSION<<'\n'
             <<"zlib-runtime="<<zlibText<<'\n'
             <<"icu-unicode="<<dotted(version)<<'\n'
             <<"icu-version="<<(library?dotted(icuVersion):"unavailable")<<'\n'
             <<"archive-dll-hex="<<archivePath<<'\n'
             <<"zlib-dll-hex="<<zlibPath<<'\n'
             <<"icu-dll-hex="<<icuPath<<'\n';
    return 0;
}
bool blockedSharingError() {
    const auto err=GetLastError();
    return err==ERROR_SHARING_VIOLATION||err==ERROR_ACCESS_DENIED;
}
bool renameDeleteBlocked(const fs::path& source,const fs::path& root) {
    const auto moved=root/"unexpected-rename.tmp";
    if(fs::exists(moved))return false;
    if(MoveFileExW(source.c_str(),moved.c_str(),0)||!blockedSharingError())return false;
    if(DeleteFileW(source.c_str())||!blockedSharingError())return false;
    return fs::exists(source)&&!fs::exists(moved);
}
}
namespace workbox::prototype {
bool zipMetadataTestForceUnsupportedIcu() noexcept { return simulateMissingIcu; }
void zipMetadataTestAfterReadChunk() noexcept {
    if(acted||fault==Fault::none)return;
    acted=true;
    if(fault==Fault::cancelMid) {
        faultOK=sourceStop&&sourceStop->request_stop();
    } else {
        const auto h=CreateFileW(lateStream.c_str(),GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
                                  nullptr,CREATE_NEW,FILE_ATTRIBUTE_NORMAL,nullptr);
        if(h!=INVALID_HANDLE_VALUE) {
            DWORD written{};
            faultOK=WriteFile(h,"late",4,&written,nullptr)!=0&&written==4;
            CloseHandle(h);
        }
    }
}
}
const char* label(ZipMetadataState s) {
    switch(s) {
      case ZipMetadataState::ready:return "ready";
      case ZipMetadataState::cancelled:return "cancelled";
      case ZipMetadataState::unsupported:return "unsupported";
      case ZipMetadataState::unsafeSource:return "unsafe-source";
      case ZipMetadataState::invalidStructure:return "invalid-structure";
      case ZipMetadataState::unsafeMember:return "unsafe-member";
      case ZipMetadataState::overBudget:return "over-budget";
      case ZipMetadataState::ioError:return "io-error";
      case ZipMetadataState::changed:return "changed";
    }
    return "invalid-state";
}
int main(int argc,char** argv) try {
    if(argc!=2&&argc!=3) return 2;
    const auto root=fs::current_path();
    if(!root.filename().wstring().starts_with(L"cpp-zip-metadata-fixture-")) return 2;
    if(argc==2&&std::string_view(argv[1])=="--runtime")return runtimeInfo();
    const fs::path name(argv[1]);
    const std::string_view mode=argc==3?argv[2]:"";
    const bool parentRename=mode=="--parent-rename-release";
    if(name.empty()||name.has_root_path()||name.extension()!=".zip"||
       (name.has_parent_path()&&name.generic_string()!="jump/ancestor.zip"&&
        !(parentRename&&name.generic_string()=="parentA/leaf.zip")))return 2;
    auto source=root/name;
    std::stop_source cancellation;
    if(mode=="--cancel") {
        cancellation.request_stop();
    } else if(mode=="--cancel-mid") {
        if(name!="cancel-mid.zip"||fs::file_size(source)<=65536)return 2;
        fault=Fault::cancelMid;sourceStop=&cancellation;
    } else if(mode=="--late-ads") {
        if(name!="late-ads.zip")return 2;
        fault=Fault::lateAds;lateStream=fs::path(source.native()+L":late");
    } else if(mode=="--no-icu") {
        simulateMissingIcu=true;
    } else if(mode=="--parent-depth") {
        if(name!="parent-budget.zip")return 2;
        // Lexical resource-limit case: reject BEFORE opening any of these
        // nonexistent directories, no synthetic tree creation or stat loops.
        source=root;
        for(int i=0;i<65;++i)source/=L"x";
        source/=name;
    } else if(mode=="--late-ads-after-ready") {
        if(name!="late-ready.zip")return 2;
    } else if(parentRename) {
        if(name.generic_string()!="parentA/leaf.zip")return 2;
    } else if(!mode.empty()&&mode!="--lease-reuse")return 2;
    ZipMetadataLease lease;
    const auto state=lease.inspect(source,cancellation.get_token());
    if(fault!=Fault::none&&(!acted||!faultOK))return 5;
    std::cout<<label(state)<<'\n';
    if(state!=ZipMetadataState::ready) return lease.proof()?3:0;
    const auto p=lease.proof();
    if(!p||!lease.matches(*p)) return 3;
    auto mismatched=*p; ++mismatched.mtimeNs;
    if(lease.matches(mismatched))return 3;
    HANDLE writer=CreateFileW(source.c_str(),GENERIC_WRITE,
        FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,nullptr,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,nullptr);
    if(writer!=INVALID_HANDLE_VALUE) {CloseHandle(writer);return 3;}
    if(!blockedSharingError()||!renameDeleteBlocked(source,root))return 3;
    std::cout<<p->sha256<<'\n'<<p->members.size()<<'\n'<<
        std::count_if(p->members.begin(),p->members.end(),[](const auto& e){return e.countable;})<<'\n';
    // Length- and delimiter-safe, UTF-8 byte exact per-member evidence.
    for(const auto& m:p->members) {
        std::cout<<"member\t"<<hex(m.utf8Name)<<'\t'<<hex(m.normalizedPathKey)<<'\t'
                 <<(m.directory?"dir":"file")<<'\t'<<(m.countable?1:0)<<'\t'
                 <<m.compressedBytes<<'\t'<<m.declaredBytes<<'\n';
    }
    if(mode=="--late-ads-after-ready") {
        const auto streamPath=fs::path(source.native()+L":late_ready");
        const auto h=CreateFileW(streamPath.c_str(),GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
                                  nullptr,CREATE_NEW,FILE_ATTRIBUTE_NORMAL,nullptr);
        if(h==INVALID_HANDLE_VALUE)return 5; // actual late stream must be created
        DWORD written{};
        const bool wrote=WriteFile(h,"late",4,&written,nullptr)!=0&&written==4;
        const bool closed=CloseHandle(h)!=0;
        if(!wrote||!closed||lease.matches(*p)||lease.proof()!=p)return 5;
        lease.release();
        if(lease.matches(*p)||lease.proof()||readSmall(streamPath)!="late")return 5;
        if(lease.inspect(source)!=ZipMetadataState::unsafeSource||lease.proof()||lease.matches(*p))return 5;
        std::cout<<"late-ready-ads: invalidated, preserved, reinspection-refused\n";
    } else if(parentRename) {
        const auto parent=source.parent_path(), moved=root/"parentB";
        const auto sentinel=parent/"sentinel.txt";
        if(fs::exists(moved)||readSmall(sentinel)!="parent-proof")return 5;
        if(MoveFileExW(parent.c_str(),moved.c_str(),0)||!blockedSharingError())return 5;
        if(fs::exists(moved)||!fs::exists(source)||readSmall(sentinel)!="parent-proof"||!lease.matches(*p))return 5;
        lease.release();
        if(lease.proof()||lease.matches(*p)||!MoveFileExW(parent.c_str(),moved.c_str(),0)||fs::exists(parent))return 5;
        // Read the moved file via a fresh lease, then release it before renaming
        // back. Exact same object and byte hash, not merely a directory name.
        ZipMetadataLease movedLease;
        if(movedLease.inspect(moved/"leaf.zip")!=ZipMetadataState::ready)return 5;
        const auto q=movedLease.proof();
        if(!q||!movedLease.matches(*q)||q->fileId!=p->fileId||q->volumeSerial!=p->volumeSerial||
           q->sha256!=p->sha256||q->members!=p->members||readSmall(moved/"sentinel.txt")!="parent-proof")return 5;
        movedLease.release();
        if(!MoveFileExW(moved.c_str(),parent.c_str(),0)||fs::exists(moved)||!fs::exists(source)||
           readSmall(sentinel)!="parent-proof")return 5;
        std::cout<<"parent-rename: held-refused, released-success, bytes-preserved\n";
    } else if(mode=="--lease-reuse") {
        if(lease.inspect(source)!=ZipMetadataState::ready||!lease.matches(*p))return 3;
        if(lease.inspect(root/"definitely-missing.zip")==ZipMetadataState::ready||lease.proof()||lease.matches(*p))return 3;
        writer=CreateFileW(source.c_str(),GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
                           nullptr,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,nullptr);
        if(writer==INVALID_HANDLE_VALUE)return 3;
        CloseHandle(writer); // open only; no modification
        const auto moved=root/"lease-released-rename.tmp";
        if(fs::exists(moved)||!MoveFileExW(source.c_str(),moved.c_str(),0)||
           !MoveFileExW(moved.c_str(),source.c_str(),0))return 3;
    }
    lease.release();
    return lease.proof()||lease.matches(*p)?3:0;
} catch(...) { return 4; }
