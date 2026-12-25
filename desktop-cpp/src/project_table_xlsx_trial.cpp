#include "project_table_export.hpp"
#include <xlsxwriter.h>
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdlib>
#include <ctime>
#include <memory>
#include <sstream>
#include <iomanip>
#include <random>
#include <cstddef>
#include <cstring>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <bcrypt.h>
#else
#include <fcntl.h>
#include <unistd.h>
#include <sys/stat.h>
#include <cerrno>
#endif

namespace workbox::prototype {
namespace fs=std::filesystem;
static_assert(LXW_VERSION_ID==123,"PJ12 trial requires pinned libxlsxwriter 1.2.3");
namespace {
std::string utf8(const fs::path& path){
    auto text=path.u8string();return {reinterpret_cast<const char*>(text.data()),text.size()};
}
std::string beijingNow(){
    auto time=std::chrono::system_clock::to_time_t(std::chrono::system_clock::now()+std::chrono::hours(8));
    std::tm tm{};
#ifdef _WIN32
    if(gmtime_s(&tm,&time)!=0)return {};
#else
    if(!gmtime_r(&time,&tm))return {};
#endif
    std::ostringstream s;s<<std::put_time(&tm,"%Y-%m-%dT%H:%M:%S")<<"+08:00";return s.str();
}
std::string randomName(){
    std::array<unsigned char,16> bytes{};
#ifdef _WIN32
    if(BCryptGenRandom(nullptr,bytes.data(),static_cast<ULONG>(bytes.size()),BCRYPT_USE_SYSTEM_PREFERRED_RNG)<0)return {};
#else
    std::random_device random;
    for(auto& value:bytes)value=static_cast<unsigned char>(random());
#endif
    std::string name=".workbox-export-";
    constexpr char hex[]="0123456789abcdef";
    for(auto b:bytes){name+=hex[b>>4];name+=hex[b&15];}
    return name+".partial";
}
bool plainTarget(const fs::path& source,const fs::path& target){
    if(!source.is_absolute()||source!=source.lexically_normal()||source.filename()!="fixture.sqlite"||
       !utf8(source.parent_path().filename()).starts_with("cpp-project-export-fixture-")||
       !target.is_absolute()||target!=target.lexically_normal()||target.parent_path()!=source.parent_path()/"exports"||
       target.extension()!=".xlsx"||target.filename().stem().empty())return false;
    for(const auto& part:target.relative_path()){
        const auto s=utf8(part);
        if(s.empty()||s=="."||s==".."||s.back()=='.'||s.back()==' '||
           s.find_first_of(":\\<>|?*\r\n")!=s.npos||s.find('\0')!=s.npos)return false;
    }
    auto stem=utf8(target.stem());
    std::transform(stem.begin(),stem.end(),stem.begin(),[](unsigned char c){return c>='a'&&c<='z'?c-32:c;});
    const auto first=stem.substr(0,stem.find('.'));
    if(first=="CON"||first=="PRN"||first=="AUX"||first=="NUL"||
       (first.size()==4&&(first.starts_with("COM")||first.starts_with("LPT"))&&first[3]>='1'&&first[3]<='9'))return false;
    return true;
}
#ifdef _WIN32
struct DirectoryPins{
    std::vector<HANDLE> handles;
    ~DirectoryPins(){for(auto h:handles)CloseHandle(h);}
    bool open(const fs::path& path){
        if(GetDriveTypeW(path.root_path().c_str())!=DRIVE_FIXED)return false;
        wchar_t filesystem[32]{};
        if(!GetVolumeInformationW(path.root_path().c_str(),nullptr,0,nullptr,nullptr,nullptr,filesystem,32)||
           std::wstring_view(filesystem)!=L"NTFS")return false;
        auto at=path.root_path();
        for(const auto& part:path.relative_path()){
            at/=part;
            auto handle=CreateFileW(at.c_str(),FILE_READ_ATTRIBUTES,FILE_SHARE_READ|FILE_SHARE_WRITE,
                nullptr,OPEN_EXISTING,FILE_FLAG_BACKUP_SEMANTICS|FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
            if(handle==INVALID_HANDLE_VALUE)return false;
            handles.push_back(handle);
            BY_HANDLE_FILE_INFORMATION fact{};
            if(!GetFileInformationByHandle(handle,&fact)||!(fact.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)||
               (fact.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT))return false;
        }
        return !handles.empty();
    }
};
struct Stage{
    HANDLE handle=INVALID_HANDLE_VALUE;
    bool published{};
    ~Stage(){
        if(handle==INVALID_HANDLE_VALUE)return;
        if(!published){FILE_DISPOSITION_INFO disposition{TRUE};SetFileInformationByHandle(handle,FileDispositionInfo,&disposition,sizeof disposition);}
        CloseHandle(handle);
    }
};
// Same held-directory, no-replacement rename primitive as the established ZIP trial.
bool renameExclusive(HANDLE stage,HANDLE directory,const std::wstring& filename){
    std::vector<wchar_t> buffer(32768);
    auto n=GetFinalPathNameByHandleW(directory,buffer.data(),static_cast<DWORD>(buffer.size()),FILE_NAME_NORMALIZED|VOLUME_NAME_DOS);
    if(n<=4||n>=buffer.size()||n+filename.size()+1>=buffer.size())return false;
    std::wstring path(buffer.data(),n);
    if(path.back()!=L'\\')path+=L'\\';
    path+=filename;
    const auto bytes=path.size()*sizeof(wchar_t);
    auto size=std::max(offsetof(FILE_RENAME_INFO,FileName)+bytes+sizeof(wchar_t),sizeof(FILE_RENAME_INFO));
    auto blob=std::make_unique<std::byte[]>(size);
    auto* rename=::new(blob.get()) FILE_RENAME_INFO{};
    rename->ReplaceIfExists=FALSE;rename->FileNameLength=static_cast<DWORD>(bytes);
    std::memcpy(blob.get()+offsetof(FILE_RENAME_INFO,FileName),path.c_str(),bytes+sizeof(wchar_t));
    return SetFileInformationByHandle(stage,FileRenameInfo,rename,static_cast<DWORD>(size))!=0;
}
#else
struct Fd{int value=-1;~Fd(){if(value>=0)close(value);}};
bool openPrivateDirectory(const fs::path& path,Fd& out){
    Fd dir{open("/",O_RDONLY|O_DIRECTORY|O_CLOEXEC)};
    if(dir.value<0)return false;
    for(const auto& part:path.relative_path()){
        const int next=openat(dir.value,part.c_str(),O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
        if(next<0)return false;
        close(dir.value);dir.value=next;
        if(utf8(part).starts_with("cpp-project-export-fixture-")){
            struct stat s{};
            if(fstat(next,&s)||s.st_uid!=geteuid()||(s.st_mode&077)!=0)return false;
        }
    }
    out.value=dir.value;dir.value=-1;return true;
}
struct Stage{
    int dir;std::string leaf;Fd file;bool own{};
    ~Stage(){if(own){
        struct stat a{},b{};
        if(!fstat(file.value,&a)&&!fstatat(dir,leaf.c_str(),&b,AT_SYMLINK_NOFOLLOW)&&a.st_dev==b.st_dev&&a.st_ino==b.st_ino)
            unlinkat(dir,leaf.c_str(),0);
    }}
};
#endif
}
std::optional<std::vector<char>> generateProjectTableXlsx(const ProjectTablePayload& payload,const fs::path& temporary,
    std::stop_token stop)try{
    if(stop.stop_requested()||!validProjectTablePayload(payload)||!temporary.is_absolute()||
       !fs::is_directory(temporary))return {};
    const auto tmp=utf8(temporary);
    const char* buffer=nullptr;size_t size=0;
    lxw_workbook_options options{};options.tmpdir=const_cast<char*>(tmp.c_str());
    options.output_buffer=&buffer;options.output_buffer_size=&size;
    std::unique_ptr<lxw_workbook,decltype(&lxw_workbook_free)> book(workbook_new_opt(nullptr,&options),lxw_workbook_free);
    if(!book)return {};
    auto* table=workbook_add_worksheet(book.get(),"项目清单");
    auto* notes=workbook_add_worksheet(book.get(),"导出说明");
    auto* heading=workbook_add_format(book.get());
    auto* body=workbook_add_format(book.get());
    if(!table||!notes||!heading||!body)return {};
    format_set_bold(heading);format_set_font_color(heading,LXW_COLOR_WHITE);format_set_bg_color(heading,0x245A81);
    format_set_text_wrap(body);format_set_align(body,LXW_ALIGN_VERTICAL_TOP);
    const auto put=[](lxw_worksheet* sheet,lxw_row_t r,lxw_col_t c,const std::string& value,lxw_format* style){
        return worksheet_write_string(sheet,r,c,value.c_str(),style)==LXW_NO_ERROR;
    };
    constexpr std::array<double,10> widths{42,16,20,18,32,10,16,48,16,22};
    for(lxw_col_t c=0;c<projectTableColumns.size();++c){
        if(worksheet_set_column(table,c,c,widths[c],nullptr)!=LXW_NO_ERROR||
           !put(table,0,c,std::string(projectTableColumns[c]),heading))return {};
    }
    for(lxw_row_t r=0;r<payload.rows.size();++r){
        if(stop.stop_requested())return {};
        for(lxw_col_t c=0;c<projectTableColumns.size();++c)
            if(!put(table,r+1,c,payload.rows[r][c],body))return {};
    }
    worksheet_freeze_panes(table,1,0);
    if(worksheet_autofilter(table,0,0,static_cast<lxw_row_t>(payload.rows.size()),9)!=LXW_NO_ERROR)return {};
    worksheet_set_landscape(table);worksheet_set_paper(table,9);worksheet_fit_to_pages(table,1,0);
    if(worksheet_repeat_rows(table,0,0)!=LXW_NO_ERROR)return {};
    const auto now=beijingNow();if(now.empty())return {};
    if(worksheet_set_column(notes,0,0,28,nullptr)!=LXW_NO_ERROR||
       worksheet_set_column(notes,1,1,88,nullptr)!=LXW_NO_ERROR||
       !put(notes,0,0,"项目",heading)||!put(notes,0,1,"说明",heading)||
       !put(notes,1,0,"导出范围",body)||!put(notes,1,1,payload.scopeLabel,body)||
       !put(notes,2,0,"项目数",body)||worksheet_write_number(notes,2,1,static_cast<double>(payload.rows.size()),body)!=LXW_NO_ERROR||
       !put(notes,3,0,"导出时间（北京时间）",body)||!put(notes,3,1,now,body)||
       !put(notes,4,0,"日期口径",body)||!put(notes,4,1,"项目首次新增日期（北京时间）；重复收件不改变日期。",body)||
       !put(notes,5,0,"范围口径",body)||!put(notes,5,1,"项目编号在点击时固定，字段取同一只读快照。",body)||
       !put(notes,6,0,"批次口径",body)||!put(notes,6,1,"收件批次编号可有多个，整批进度不代表本次导出数量。",body))return {};
    worksheet_freeze_panes(notes,1,0);
    if(worksheet_autofilter(notes,0,0,6,1)!=LXW_NO_ERROR||stop.stop_requested())return {};
    const auto result=workbook_close(book.release());
    std::unique_ptr<const char,void(*)(const char*)> owned(buffer,[](const char* p){std::free(const_cast<char*>(p));});
    if(result!=LXW_NO_ERROR||!owned||!size||size>64*1024*1024||stop.stop_requested())return {};
    return std::vector<char>(buffer,buffer+size);
}catch(...){return {};}

bool publishAnonymousProjectTableXlsx(const fs::path& source,const fs::path& target,std::span<const char> bytes,std::stop_token stop)try{
    if(stop.stop_requested()||!plainTarget(source,target)||bytes.size()<4||bytes.size()>64*1024*1024||
       std::string_view(bytes.data(),4)!="PK\003\004")return false;
    const auto leaf=randomName();if(leaf.empty())return false;
#ifdef _WIN32
    DirectoryPins pins;if(!pins.open(target.parent_path()))return false;
    const auto original=GetFileAttributesW(source.c_str());
    if(original==INVALID_FILE_ATTRIBUTES||original&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT))return false;
    Stage stage{CreateFileW((target.parent_path()/fs::u8path(leaf)).c_str(),GENERIC_WRITE|DELETE,
         FILE_SHARE_READ,nullptr,CREATE_NEW,FILE_ATTRIBUTE_NORMAL|FILE_FLAG_OPEN_REPARSE_POINT,nullptr)};
    if(stage.handle==INVALID_HANDLE_VALUE)return false;
    while(!bytes.empty()){
        if(stop.stop_requested())return false;
        DWORD count=0;const auto size=static_cast<DWORD>(std::min<std::size_t>(bytes.size(),64*1024));
        if(!WriteFile(stage.handle,bytes.data(),size,&count,nullptr)||count!=size)return false;
        bytes=bytes.subspan(count);
    }
    if(!FlushFileBuffers(stage.handle)||stop.stop_requested())return false;
    if(!renameExclusive(stage.handle,pins.handles.back(),target.filename().wstring()))return false;
    stage.published=true;return true;
#else
    Fd root;if(!openPrivateDirectory(source.parent_path(),root))return false;
    struct stat info{};
    if(fstatat(root.value,"fixture.sqlite",&info,AT_SYMLINK_NOFOLLOW)||!S_ISREG(info.st_mode))return false;
    Fd dir{openat(root.value,"exports",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC)};
    if(dir.value<0)return false;
    Stage stage{dir.value,leaf,Fd{openat(dir.value,leaf.c_str(),O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600)}};
    if(stage.file.value<0)return false;stage.own=true;
    while(!bytes.empty()){
        if(stop.stop_requested())return false;
        const auto n=write(stage.file.value,bytes.data(),std::min<std::size_t>(bytes.size(),64*1024));
        if(n<0&&errno==EINTR)continue;
        if(n<=0)return false;bytes=bytes.subspan(static_cast<std::size_t>(n));
    }
    if(fsync(stage.file.value)||stop.stop_requested())return false;
    struct stat a{},b{};
    if(fstat(stage.file.value,&a)||fstatat(dir.value,leaf.c_str(),&b,AT_SYMLINK_NOFOLLOW)||
       a.st_dev!=b.st_dev||a.st_ino!=b.st_ino)return false;
    if(linkat(dir.value,leaf.c_str(),dir.value,target.filename().c_str(),0))return false;
    (void)fsync(dir.value);
    return true;
#endif
}catch(...){return false;}
}
