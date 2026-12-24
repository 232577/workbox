#include "zip_metadata_checker.hpp"
#include "project_name_comparison.hpp" // existing system-only ICU loader, NOT project-name normalization
#include <archive.h>
#include <archive_entry.h>

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstring>
#include <limits>
#include <iterator>
#include <map>
#include <set>
#include <span>
#include <string_view>
#include <utility>
#ifdef _WIN32
#include <bcrypt.h>
#endif

namespace workbox::prototype {
#ifdef WORKBOX_ZIP_METADATA_TEST
// Isolated anonymous test executable only, never linked into product.
void zipMetadataTestAfterReadChunk() noexcept;
bool zipMetadataTestForceUnsupportedIcu() noexcept;
#endif
namespace {
using State = ZipMetadataState;
constexpr std::size_t maxInput = 32u*1024*1024, maxDirectory = 8u*1024*1024;
constexpr std::size_t maxMembers = 4096, maxPath = 4096, maxDepth = 128, maxParentDepth = 64;
constexpr std::uint64_t maxDeclared = 512ull*1024*1024;

#ifdef _WIN32
struct Handle {
    HANDLE value{INVALID_HANDLE_VALUE};
    ~Handle() { if(value!=INVALID_HANDLE_VALUE) CloseHandle(value); }
    Handle() = default;
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;
};
struct Algorithm { BCRYPT_ALG_HANDLE value{}; ~Algorithm(){if(value) BCryptCloseAlgorithmProvider(value,0);} };
struct Digest { BCRYPT_HASH_HANDLE value{}; ~Digest(){if(value) BCryptDestroyHash(value);} };

bool strictPath(const std::filesystem::path& p) {
    const auto& s=p.native();
    if(s.size()<4 || s.size()>=32760 || s[1]!=L':' || s[2]!=L'\\' ||
       !((s[0]>=L'A'&&s[0]<=L'Z')||(s[0]>=L'a'&&s[0]<=L'z')) || p!=p.lexically_normal()) return false;
    for(const auto& part:p.relative_path()) {
        const auto& t=part.native();
        if(t.empty() || t.size()>255 || t.back()==L'.'||t.back()==L' ' ||
           t.find_first_of(L"<>:\"/\\|?*")!=t.npos ||
           std::any_of(t.begin(),t.end(),[](wchar_t c){return c<32||c==127;})) return false;
    }
    const auto root=p.root_path();
    wchar_t format[32]{};
    return GetDriveTypeW(root.c_str())==DRIVE_FIXED &&
           GetVolumeInformationW(root.c_str(),nullptr,0,nullptr,nullptr,nullptr,format,32) &&
           CompareStringOrdinal(format,-1,L"NTFS",-1,TRUE)==CSTR_EQUAL &&
           CompareStringOrdinal(p.extension().c_str(),-1,L".zip",-1,TRUE)==CSTR_EQUAL;
}
bool samePath(HANDLE h,const std::filesystem::path& p) {
    std::vector<wchar_t> buf(32768);
    const DWORD size=GetFinalPathNameByHandleW(h,buf.data(),static_cast<DWORD>(buf.size()),FILE_NAME_NORMALIZED|VOLUME_NAME_DOS);
    const auto& wanted=p.native();
    return size>4 && size<buf.size() && std::wstring_view(buf.data(),4)==L"\\\\?\\" &&
           CompareStringOrdinal(buf.data()+4,static_cast<int>(size-4),wanted.data(),
                                static_cast<int>(wanted.size()),TRUE)==CSTR_EQUAL;
}
State pinParents(const std::filesystem::path& path,std::vector<std::unique_ptr<Handle>>& pins,std::stop_token stop) {
    if(stop.stop_requested()) return State::cancelled;
    const auto relative=path.relative_path();
    std::size_t depth=0;
    for(auto it=relative.begin();it!=relative.end();++it) {
        if(stop.stop_requested()) return State::cancelled;
        if(++depth>maxParentDepth) return State::overBudget;
    }
    auto current=path.root_path();
    auto pin=[&] {
        auto h=std::make_unique<Handle>();
        h->value=CreateFileW(current.c_str(),FILE_READ_ATTRIBUTES,FILE_SHARE_READ|FILE_SHARE_WRITE,
            nullptr,OPEN_EXISTING,FILE_FLAG_BACKUP_SEMANTICS|FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
        BY_HANDLE_FILE_INFORMATION id{};
        if(h->value==INVALID_HANDLE_VALUE||!samePath(h->value,current)||
           !GetFileInformationByHandle(h->value,&id)||!(id.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)||
           (id.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT)) return false;
        pins.push_back(std::move(h)); return true;
    };
    if(!pin()) return State::unsafeSource;
    for(const auto& part:relative) {
        if(stop.stop_requested()) return State::cancelled;
        current/=part;
        if(!pin()) return State::unsafeSource;
    }
    return stop.stop_requested()?State::cancelled:State::ready;
}
bool onlyMainStream(HANDLE h,std::int64_t size) {
    alignas(FILE_STREAM_INFO) std::array<std::byte,4096> data{};
    if(!GetFileInformationByHandleEx(h,FileStreamInfo,data.data(),static_cast<DWORD>(data.size()))) return false;
    FILE_STREAM_INFO info{};
    std::memcpy(&info,data.data(),sizeof info);
    constexpr std::wstring_view unnamed=L"::$DATA";
    return !info.NextEntryOffset&&info.StreamSize.QuadPart==size&&
           info.StreamNameLength==unnamed.size()*sizeof(wchar_t)&&
           !std::memcmp(data.data()+offsetof(FILE_STREAM_INFO,StreamName),unnamed.data(),info.StreamNameLength);
}
bool fileFacts(HANDLE h,const std::filesystem::path& path,ZipMetadataProof& p) {
    BY_HANDLE_FILE_INFORMATION info{};
    FILE_ID_INFO id{};
    FILETIME t{};
    LARGE_INTEGER size{};
    if(h==INVALID_HANDLE_VALUE||GetFileType(h)!=FILE_TYPE_DISK||!samePath(h,path)||
       !GetFileInformationByHandle(h,&info)||info.nNumberOfLinks!=1||
       (info.dwFileAttributes&(FILE_ATTRIBUTE_REPARSE_POINT|FILE_ATTRIBUTE_DIRECTORY))||
       !GetFileInformationByHandleEx(h,FileIdInfo,&id,sizeof id)||!GetFileTime(h,nullptr,nullptr,&t)||
       !GetFileSizeEx(h,&size)||size.QuadPart<0) return false;
    constexpr std::uint64_t epoch=116444736000000000ULL;
    const auto tick=(static_cast<std::uint64_t>(t.dwHighDateTime)<<32)|t.dwLowDateTime;
    const auto distance=tick>=epoch?tick-epoch:epoch-tick;
    if(distance>static_cast<std::uint64_t>((std::numeric_limits<std::int64_t>::max)())/100) return false;
    p.source=path; p.bytes=size.QuadPart;
    const auto ns=static_cast<std::int64_t>(distance*100);
    p.mtimeNs=tick>=epoch?ns:-ns; p.volumeSerial=id.VolumeSerialNumber;
    static_assert(sizeof(id.FileId.Identifier)==sizeof(p.fileId));
    std::copy_n(id.FileId.Identifier,p.fileId.size(),p.fileId.begin());
    return p.volumeSerial && std::any_of(p.fileId.begin(),p.fileId.end(),[](auto b){return b!=0;}) &&
           onlyMainStream(h,p.bytes);
}
bool sameFacts(const ZipMetadataProof& a,const ZipMetadataProof& b) {
    return a.source==b.source&&a.fileId==b.fileId&&a.volumeSerial==b.volumeSerial&&
           a.bytes==b.bytes&&a.mtimeNs==b.mtimeNs;
}
State readCompressed(HANDLE file,std::vector<std::uint8_t>& bytes,std::string& sha,std::stop_token stop) {
    Algorithm algo;
    if(BCryptOpenAlgorithmProvider(&algo.value,BCRYPT_SHA256_ALGORITHM,nullptr,0)<0) return State::ioError;
    ULONG count{},objSize{},hashLen{};
    if(BCryptGetProperty(algo.value,BCRYPT_OBJECT_LENGTH,reinterpret_cast<PUCHAR>(&objSize),sizeof objSize,&count,0)<0||
       !objSize||objSize>1024*1024||
       BCryptGetProperty(algo.value,BCRYPT_HASH_LENGTH,reinterpret_cast<PUCHAR>(&hashLen),sizeof hashLen,&count,0)<0||
       hashLen!=32) return State::ioError;
    std::vector<UCHAR> obj(objSize);
    Digest hash;
    if(BCryptCreateHash(algo.value,&hash.value,obj.data(),objSize,nullptr,0,0)<0) return State::ioError;
    for(std::size_t offset=0;offset<bytes.size();) {
        if(stop.stop_requested()) return State::cancelled;
        const auto chunk=static_cast<DWORD>(std::min<std::size_t>(64*1024,bytes.size()-offset));
        DWORD n{};
        if(!ReadFile(file,bytes.data()+offset,chunk,&n,nullptr)||!n||
           BCryptHashData(hash.value,bytes.data()+offset,n,0)<0) return State::changed;
        offset+=n;
#ifdef WORKBOX_ZIP_METADATA_TEST
        zipMetadataTestAfterReadChunk();
#endif
    }
    UCHAR extra{}; DWORD n{};
    if(!ReadFile(file,&extra,1,&n,nullptr)||n) return State::changed;
    std::array<UCHAR,32> result{};
    if(BCryptFinishHash(hash.value,result.data(),static_cast<ULONG>(result.size()),0)<0) return State::ioError;
    constexpr std::string_view hex="0123456789abcdef";
    sha.clear(); sha.reserve(64);
    for(const auto v:result) {sha.push_back(hex[v>>4]);sha.push_back(hex[v&15]);}
    return stop.stop_requested()?State::cancelled:State::ready;
}

const detail::SystemNameIcu& pathIcuSystem() {
    static const detail::SystemNameIcu system;
    return system;
}
bool pathNormalizationSupported() {
#ifdef WORKBOX_ZIP_METADATA_TEST
    if(zipMetadataTestForceUnsupportedIcu()) return false;
#endif
    const auto& system=pathIcuSystem();
    const auto version=system.get<decltype(&::u_getUnicodeVersion)>("u_getUnicodeVersion");
    if(!version ||
       !system.get<decltype(&::u_charAge)>("u_charAge") ||
       !system.get<decltype(&::unorm2_getNFKCInstance)>("unorm2_getNFKCInstance") ||
       !system.get<decltype(&::unorm2_normalize)>("unorm2_normalize") ||
       !system.get<decltype(&::u_strFoldCase)>("u_strFoldCase") ||
       !system.get<decltype(&::u_isUWhiteSpace)>("u_isUWhiteSpace")) return false;
    UVersionInfo v{};version(v);return v[0]>=14;
}
// Match Python bundle_analyzer._path_key, not WorkBox's project APP-name rules.
// Reject NFKC-produced separators/dot/device names and unsafe/invisible scalars.
// This is not a Windows extraction-safety certificate.
struct PathKey { State status=State::unsafeMember; std::string key; };
PathKey pathPartKey(std::string_view input) {
    const auto& system=pathIcuSystem();
    static const auto version=system.get<decltype(&::u_getUnicodeVersion)>("u_getUnicodeVersion");
    static const auto age=system.get<decltype(&::u_charAge)>("u_charAge");
    static const auto norm=system.get<decltype(&::unorm2_getNFKCInstance)>("unorm2_getNFKCInstance");
    static const auto normalize=system.get<decltype(&::unorm2_normalize)>("unorm2_normalize");
    static const auto fold=system.get<decltype(&::u_strFoldCase)>("u_strFoldCase");
    static const auto space=system.get<decltype(&::u_isUWhiteSpace)>("u_isUWhiteSpace");
    if(!version||!age||!norm||!normalize||!fold||!space) return {State::unsupported,{}};
    UVersionInfo v{};version(v); if(v[0]<14) return {State::unsupported,{}};
    if(input.empty()||input.size()>1024) return {};
    const int n=MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,input.data(),static_cast<int>(input.size()),nullptr,0);
    if(n<=0||n>255) return {};
    std::wstring wide(n,L'\0');
    if(MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,input.data(),static_cast<int>(input.size()),wide.data(),n)!=n) return {};
    const auto forbidden=[](UChar32 ch){return ch<32||ch==127||ch==L':'||ch==L'\\'||ch==L'/'||
          ch==L'<'||ch==L'>'||ch==L'|'||ch==L'"'||ch==L'?'||ch==L'*'||
          ch==0x00ad||ch==0x034f||ch==0x061c||ch==0x180e||ch==0xfeff||
          (ch>=0x200b&&ch<=0x200f)||(ch>=0x202a&&ch<=0x202e)||(ch>=0x2060&&ch<=0x206f);};
    if(wide.back()==L'.'||wide.back()==L' ') return {};
    std::basic_string<UChar> raw(wide.begin(),wide.end());
    for(int32_t i=0;i<n;) {
        UChar32 ch{}; U16_NEXT(raw.data(),i,n,ch);
        UVersionInfo a{};age(ch,a);
        if(forbidden(ch)) return {};
        if(!a[0]||a[0]>14) return {State::unsupported,{}};
    }
    UErrorCode status=U_ZERO_ERROR;
    const auto* nfkc=norm(&status);
    if(U_FAILURE(status)||!nfkc) return {};
    std::array<UChar,4096> normal{},folded{};
    const auto len=normalize(nfkc,raw.data(),n,normal.data(),static_cast<int32_t>(normal.size()),&status);
    if(U_FAILURE(status)||len<=0||normal[len-1]==L'.'||normal[len-1]==L' ') return {};
    std::basic_string<UChar> compact;
    bool separating=false;
    for(int32_t i=0;i<len;) {
        const auto start=i; UChar32 ch{}; U16_NEXT(normal.data(),i,len,ch);
        if(forbidden(ch)) return {};
        if(space(ch)) separating=!compact.empty();
        else { if(separating) compact.push_back(' '); compact.append(normal.data()+start,i-start); separating=false; }
    }
    const auto out=fold(folded.data(),static_cast<int32_t>(folded.size()),compact.data(),
                        static_cast<int32_t>(compact.size()),U_FOLD_CASE_DEFAULT,&status);
    if(U_FAILURE(status)||out<=0) return {};
    const std::wstring text(folded.data(),folded.data()+out);
    auto stem=text.substr(0,text.find(L'.'));
    while(!stem.empty()&&stem.back()==L' ') stem.pop_back();
    const auto device=stem==L"con"||stem==L"prn"||stem==L"aux"||stem==L"nul"||
        stem==L"conin$"||stem==L"conout$"||
        (stem.size()==4&&(stem.starts_with(L"com")||stem.starts_with(L"lpt"))&&stem[3]>=L'0'&&stem[3]<=L'9');
    const auto tilde=stem.rfind(L'~');
    // Reject suspicious explicit DOS short-name alias spellings (e.g. PROGRA~1);
    // this cannot prove every filesystem's case/8.3 alias equivalence.
    const auto shortAlias=stem.size()<=8&&tilde!=stem.npos&&tilde>0&&tilde+1<stem.size()&&
        std::all_of(stem.begin()+tilde+1,stem.end(),[](wchar_t c){return c>=L'0'&&c<=L'9';});
    if(text==L"."||text==L".."||device||shortAlias) return {};
    const auto b=WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,text.data(),out,nullptr,0,nullptr,nullptr);
    if(b<=0) return {};
    std::string key(b,'\0');
    if(WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,text.data(),out,key.data(),b,nullptr,nullptr)!=b) return {};
    return {State::ready,std::move(key)};
}

// Fixed-header consistency fence, intentionally limited classic ZIP32. The
// actual ZIP metadata reader below is libarchive; this fence verifies raw names
// and offsets BEFORE libarchive may canonicalize or truncate names. No payload
// parser or decompression is implemented here.
using Bytes=std::span<const std::uint8_t>;
std::uint16_t u16(Bytes b,std::size_t i) { return static_cast<std::uint16_t>(b[i]|(std::uint16_t(b[i+1])<<8)); }
std::uint32_t u32(Bytes b,std::size_t i) { return std::uint32_t(u16(b,i))|(std::uint32_t(u16(b,i+2))<<16); }
std::string_view chars(Bytes b,std::size_t i,std::size_t n) {
    return {reinterpret_cast<const char*>(b.data()+i),n};
}
State extraFields(Bytes b) {
    while(!b.empty()) {
        if(b.size()<4) return State::invalidStructure;
        const auto tag=u16(b,0),len=u16(b,2); b=b.subspan(4);
        if(len>b.size()) return State::invalidStructure;
        // Timestamp-only extra fields allowed; reject ZIP64, Unicode path
        // override, AES and all other unknown formats in this narrow slice.
        if(tag!=0x5455 && tag!=0x000a) return State::unsupported;
        b=b.subspan(len);
    }
    return State::ready;
}
struct PathTree {
    std::map<std::string,std::string> dirs;
    std::set<std::string> files,members;
    std::size_t retained{};
};
State memberPath(std::string_view name,bool directory,PathTree& tree,std::string& normalized,bool& countable) {
    if(name.empty()||name.size()>maxPath||name.find('\0')!=name.npos||
       name.starts_with('/')||name.find_first_of("\\:")!=name.npos) return State::unsafeMember;
    auto path=name;
    if(directory&&path.ends_with('/')) path.remove_suffix(1);
    if(path.empty()||path.ends_with('/')) return State::unsafeMember;
    std::string rawPrefix,keyPrefix;
    bool metadata=false;
    std::size_t depth=0;
    while(!path.empty()) {
        if(++depth>maxDepth) return State::overBudget;
        const auto cut=path.find('/');
        const bool end=cut==path.npos;
        const auto raw=path.substr(0,cut);
        const auto key=pathPartKey(raw);
        if(key.status!=State::ready) return key.status;
        if(!keyPrefix.empty()) {rawPrefix+='/';keyPrefix+='/';}
        rawPrefix+=raw;keyPrefix+=key.key;
        if(keyPrefix.size()>maxPath) return State::overBudget;
        // Bound aggregate prefix storage, not just each central member. Even
        // many deeply nested names cannot inflate this map without limit.
        const bool newDir=(!end||directory)&&!tree.dirs.contains(keyPrefix);
        const bool newFile=end&&!directory&&!tree.files.contains(keyPrefix);
        if(newDir||newFile) {
            constexpr std::size_t maxRetained=16u*1024*1024,maxNodes=16384;
            const auto cost=2*keyPrefix.size()+rawPrefix.size()+256;
            if(tree.dirs.size()+tree.files.size()>=maxNodes||cost>maxRetained-tree.retained) return State::overBudget;
            tree.retained+=cost;
        }
        metadata=metadata||key.key=="__macosx"||key.key==".ds_store";
        if(!end||directory) {
            if(tree.files.contains(keyPrefix)) return State::unsafeMember;
            const auto [it,added]=tree.dirs.emplace(keyPrefix,rawPrefix);
            if(!added&&it->second!=rawPrefix) return State::unsafeMember;
        } else {
            if(tree.dirs.contains(keyPrefix)||!tree.files.insert(keyPrefix).second) return State::unsafeMember;
        }
        if(end) break;
        path.remove_prefix(cut+1);
    }
    if(!tree.members.insert(keyPrefix).second) return State::unsafeMember;
    normalized=std::move(keyPrefix);
    countable=!directory&&!metadata;
    return State::ready;
}

State rawFence(Bytes b,std::vector<ZipMetadataMember>& members,std::stop_token stop) {
    if(b.size()<22) return State::invalidStructure;
    if(u32(b,0)!=0x04034b50u&&u32(b,0)!=0x06054b50u) return State::invalidStructure;
    std::optional<std::size_t> end;
    const auto start=b.size()>65557?b.size()-65557:0;
    for(std::size_t n=b.size()-22;;--n) {
        if(stop.stop_requested()) return State::cancelled;
        if(u32(b,n)==0x06054b50u && n+22+u16(b,n+20)==b.size()) {
            if(end) return State::invalidStructure; // ambiguous EOCD
            end=n;
        }
        if(n==start) break;
    }
    if(!end) return State::invalidStructure;
    const auto e=*end;
    const auto entries=u16(b,e+10);
    if(u16(b,e+4)||u16(b,e+6)||u16(b,e+8)!=entries||entries==0xffff) return State::unsupported;
    const auto centralBytes=std::uint64_t(u32(b,e+12)),centralOffset=std::uint64_t(u32(b,e+16));
    if(centralBytes==0xffffffffu||centralOffset==0xffffffffu) return State::unsupported;
    if(entries>maxMembers||centralBytes>maxDirectory) return State::overBudget;
    if(centralOffset+centralBytes!=e) return State::invalidStructure;
    std::size_t pos=static_cast<std::size_t>(centralOffset);
    std::vector<std::pair<std::uint64_t,std::uint64_t>> ranges;
    PathTree tree;
    std::uint64_t total=0;
    members.clear();members.reserve(entries);
    for(std::size_t i=0;i<entries;++i) {
        if(stop.stop_requested()) return State::cancelled;
        if(pos>e||e-pos<46||u32(b,pos)!=0x02014b50u) return State::invalidStructure;
        const auto flags=u16(b,pos+8),method=u16(b,pos+10);
        const auto compressed=u32(b,pos+20),expanded=u32(b,pos+24);
        const auto nameLen=u16(b,pos+28),extraLen=u16(b,pos+30),commentLen=u16(b,pos+32);
        const auto offset=std::uint64_t(u32(b,pos+42));
        const auto external=u32(b,pos+38);
        if(u16(b,pos+34)||offset==0xffffffffu||compressed==0xffffffffu||expanded==0xffffffffu) return State::unsupported;
        if((flags&~0x0800u)||(!(method==0||method==8))) return State::unsupported;
        if(nameLen==0||nameLen>maxPath) return State::unsafeMember;
        if(46ull+nameLen+extraLen+commentLen>e-pos) return State::invalidStructure;
        const auto name=chars(b,pos+46,nameLen);
        if(!(flags&0x0800u)&&std::any_of(name.begin(),name.end(),[](unsigned char c){return c>=128;}))
            return State::unsupported; // no implicit code-page guesses
        if(const auto s=extraFields(b.subspan(pos+46+nameLen,extraLen));s!=State::ready) return s;
        const auto kind=(external>>16)&0170000u;
        if(kind&&kind!=0100000u&&kind!=0040000u) return State::unsafeMember;
        const auto directory=name.ends_with('/')||kind==0040000u||(external&0x10u);
        if((directory&&kind==0100000u)||(directory&&expanded)) return State::unsafeMember;
        if(method==0&&compressed!=expanded) return State::invalidStructure;
        if(expanded>maxDeclared-total) return State::overBudget;
        total+=expanded;
        ZipMetadataMember m{std::string(name),{},directory,false,compressed,expanded};
        if(const auto s=memberPath(name,directory,tree,m.normalizedPathKey,m.countable);s!=State::ready) return s;
        if(offset>centralOffset||centralOffset-offset<30) return State::invalidStructure;
        const auto local=static_cast<std::size_t>(offset);
        if(u32(b,local)!=0x04034b50u||u16(b,local+6)!=flags||u16(b,local+8)!=method||
           u32(b,local+14)!=u32(b,pos+16)||u32(b,local+18)!=compressed||u32(b,local+22)!=expanded)
            return State::invalidStructure;
        const auto localName=u16(b,local+26),localExtra=u16(b,local+28);
        const auto recordEnd=offset+30ull+localName+localExtra+compressed;
        if(localName!=nameLen||recordEnd>centralOffset||chars(b,local+30,localName)!=name) return State::invalidStructure;
        if(const auto s=extraFields(b.subspan(local+30+localName,localExtra));s!=State::ready) return s;
        ranges.emplace_back(offset,recordEnd);
        members.push_back(std::move(m));
        pos+=46ull+nameLen+extraLen+commentLen;
    }
    if(pos!=e) return State::invalidStructure;
    std::sort(ranges.begin(),ranges.end());
    std::uint64_t prior=0;
    for(const auto& r:ranges) {
        if(r.first!=prior||r.second<r.first) return State::invalidStructure; // no overlaps/gaps/SFX
        prior=r.second;
    }
    if(prior!=centralOffset) return State::invalidStructure;
    return State::ready;
}

State libraryCheck(Bytes input,const std::vector<ZipMetadataMember>& members,std::stop_token stop) {
    using Owned=std::unique_ptr<archive,decltype(&archive_read_free)>;
    Owned archiveReader(archive_read_new(),archive_read_free);
    if(!archiveReader||archive_read_support_filter_none(archiveReader.get())!=ARCHIVE_OK||
       archive_read_support_format_zip_seekable(archiveReader.get())!=ARCHIVE_OK) return State::unsupported;
    // Explicitly turn off AppleDouble interpretation: even next_header may
    // otherwise read/inflate Mac metadata. A missing/unsupported option fails closed.
    if(archive_read_set_format_option(archiveReader.get(),"zip","mac-ext",nullptr)!=ARCHIVE_OK)
        return State::unsupported;
    if(archive_read_open_memory(archiveReader.get(),input.data(),input.size())!=ARCHIVE_OK) return State::invalidStructure;
    std::map<std::string_view,const ZipMetadataMember*> remaining;
    for(const auto& m:members) remaining.emplace(m.utf8Name,&m);
    for(;;) {
        if(stop.stop_requested()) return State::cancelled;
        archive_entry* entry=nullptr;
        const auto status=archive_read_next_header(archiveReader.get(),&entry);
        if(status==ARCHIVE_EOF) return remaining.empty()?State::ready:State::invalidStructure;
        if(status!=ARCHIVE_OK||!entry) return State::invalidStructure;
        const auto type=archive_entry_filetype(entry);
        const auto* name=archive_entry_pathname_utf8(entry);
        if(!name||!(type==AE_IFREG||type==AE_IFDIR)||archive_entry_is_encrypted(entry)!=0||
           archive_entry_hardlink(entry)||archive_entry_symlink(entry)) return State::unsafeMember;
        auto it=remaining.find(name);
        if(it==remaining.end()) return State::invalidStructure; // parser/raw spelling disagreement
        const auto& m=*it->second;
        if(!archive_entry_size_is_set(entry)) return State::invalidStructure;
        const auto size=archive_entry_size(entry);
        if(m.directory!=(type==AE_IFDIR)||size<0||static_cast<std::uint64_t>(size)!=m.declaredBytes)
            return State::invalidStructure;
        remaining.erase(it);
        // No explicit member data or extract calls; pinned 3.7.4 seekable ZIP
        // skip does not decode a member. Whole compressed input was read for SHA;
        // libarchive may consume raw bytes/header metadata. No member CRC claim.
        if(archive_read_data_skip(archiveReader.get())!=ARCHIVE_OK) return State::invalidStructure;
    }
}
#endif
} // namespace

#ifdef _WIN32
struct ZipMetadataLease::Impl {
    std::vector<std::unique_ptr<Handle>> parents;
    Handle source;
    ZipMetadataProof result;
};
#else
struct ZipMetadataLease::Impl {};
#endif
ZipMetadataLease::ZipMetadataLease() noexcept=default;
ZipMetadataLease::~ZipMetadataLease()=default;
ZipMetadataLease::ZipMetadataLease(ZipMetadataLease&&) noexcept=default;

ZipMetadataState ZipMetadataLease::inspect(std::filesystem::path path,std::stop_token stop) try {
    impl_.reset();
#ifdef _WIN32
    if(stop.stop_requested()) return State::cancelled;
    path.make_preferred();
    if(!strictPath(path)) return State::unsafeSource;
    if(!pathNormalizationSupported()) return State::unsupported;
    auto p=std::make_unique<Impl>();
    if(const auto s=pinParents(path.parent_path(),p->parents,stop);s!=State::ready) return s;
    p->source.value=CreateFileW(path.c_str(),GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,
                               FILE_FLAG_OPEN_REPARSE_POINT|FILE_FLAG_SEQUENTIAL_SCAN,nullptr);
    if(!fileFacts(p->source.value,path,p->result)) return State::unsafeSource;
    if(p->result.bytes>static_cast<std::int64_t>(maxInput)) return State::overBudget;
    if(p->result.bytes<22) return State::invalidStructure;
    std::vector<std::uint8_t> data(static_cast<std::size_t>(p->result.bytes));
    if(const auto s=readCompressed(p->source.value,data,p->result.sha256,stop);s!=State::ready) return s;
    if(const auto s=rawFence(data,p->result.members,stop);s!=State::ready) return s;
    if(const auto s=libraryCheck(data,p->result.members,stop);s!=State::ready) return s;
    ZipMetadataProof current;
    if(!fileFacts(p->source.value,path,current)||!sameFacts(current,p->result)) return State::changed;
    if(stop.stop_requested()) return State::cancelled;
    impl_=std::move(p);
    return State::ready;
#else
    (void)path;(void)stop;return State::unsupported;
#endif
} catch(...) { impl_.reset();return State::ioError; }

std::optional<ZipMetadataProof> ZipMetadataLease::proof() const {
#ifdef _WIN32
    if(impl_) return impl_->result;
#endif
    return {};
}
bool ZipMetadataLease::matches(const ZipMetadataProof& expected) const noexcept try {
#ifdef _WIN32
    ZipMetadataProof current;
    return impl_&&impl_->result==expected&&fileFacts(impl_->source.value,expected.source,current)&&
           sameFacts(current,expected);
#else
    (void)expected;return false;
#endif
} catch(...) { return false; }
void ZipMetadataLease::release() noexcept { impl_.reset(); }

} // namespace workbox::prototype
