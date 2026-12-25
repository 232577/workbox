#include "material_check_trial.hpp"
#include "project_store.hpp"
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QRegularExpression>
#include <algorithm>
#include <array>
#include <map>
#include <set>
#include <stdexcept>
#include <utility>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <dirent.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <cerrno>
#endif

namespace workbox::prototype {
namespace {
namespace fs=std::filesystem;
using namespace std::literals;
constexpr std::size_t limit=500;
std::string utf8(const fs::path& path){const auto s=path.u8string();return {reinterpret_cast<const char*>(s.data()),s.size()};}
QString q(std::string_view text){
    const auto value=QString::fromUtf8(text.data(),static_cast<qsizetype>(text.size()));
    if(value.toUtf8().toStdString()!=text)throw std::runtime_error("invalid utf8");
    return value;
}
bool leaf(std::string_view s){
    if(s.empty()||s=="."||s==".."||s.size()>4096||s.back()=='.'||s.back()==' '||
       s.find_first_of("/\\:<>|?*\"\r\n")!=s.npos||
       std::any_of(s.begin(),s.end(),[](unsigned char c){return c<32||c==127;}))return false;
    std::string stem(s.substr(0,s.find('.')));
    std::transform(stem.begin(),stem.end(),stem.begin(),[](unsigned char c){return c>='a'&&c<='z'?static_cast<char>(c-32):static_cast<char>(c);});
    if(stem=="CON"||stem=="PRN"||stem=="AUX"||stem=="NUL"||stem=="CONIN$"||stem=="CONOUT$")return false;
    if(stem.starts_with("COM")||stem.starts_with("LPT")){
        const auto suffix=std::string_view(stem).substr(3);
        if((suffix.size()==1&&suffix.front()>='1'&&suffix.front()<='9')||suffix=="¹"||suffix=="²"||suffix=="³")return false;
    }
    return true;
}
std::optional<fs::path> plain(std::string_view value)try{
    if(value.empty()||value.size()>32768||value.starts_with("//")||value.starts_with("\\\\")||value.find('\0')!=value.npos)return {};
    auto path=fs::u8path(value);path.make_preferred();
    if(!path.is_absolute()||path!=path.lexically_normal())return {};
#ifdef _WIN32
    const auto native=path.native();if(native.size()<3||native[1]!=L':'||native[2]!=L'\\')return {};
#endif
    for(const auto& part:path.relative_path())if(!leaf(utf8(part)))return {};
    return path;
}catch(...){return {};}
bool partEqual(const fs::path& a,const fs::path& b){
#ifdef _WIN32
    return CompareStringOrdinal(a.c_str(),-1,b.c_str(),-1,TRUE)==CSTR_EQUAL;
#else
    return a==b;
#endif
}
bool inside(const fs::path& path,const fs::path& root){
    auto p=path.begin(),r=root.begin();
    for(;r!=root.end();++r,++p)if(p==path.end()||!partEqual(*p,*r))return false;
    return true;
}
bool equalPath(const fs::path& a,const fs::path& b){return inside(a,b)&&inside(b,a);}
std::string pathKey(const fs::path& p){
#ifdef _WIN32
    return q(utf8(p)).toCaseFolded().toUtf8().toStdString();
#else
    return utf8(p);
#endif
}
enum class ItemKind { regular,directory,unsafe,missing };
struct Fact{
    ItemKind kind{ItemKind::unsafe};
    std::uint64_t volume{},identity{},size{},mtime{},mtimeExtra{};
    bool operator==(const Fact&)const=default;
};
struct Entry{std::string name;Fact fact;bool operator==(const Entry&)const=default;};
#ifdef _WIN32
class DirectoryLease {
    std::vector<HANDLE> handles_;
    fs::path path_;
public:
    ~DirectoryLease(){for(auto h:handles_)CloseHandle(h);}
    bool open(const fs::path& path){
        if(GetDriveTypeW(path.root_path().c_str())!=DRIVE_FIXED)return false;
        wchar_t filesystem[32]{};
        if(!GetVolumeInformationW(path.root_path().c_str(),nullptr,0,nullptr,nullptr,nullptr,filesystem,32)||
            std::wstring_view(filesystem)!=L"NTFS")return false;
        auto at=path.root_path();
        for(const auto& part:path.relative_path()){
            at/=part;
            auto h=CreateFileW(at.c_str(),FILE_LIST_DIRECTORY|FILE_READ_ATTRIBUTES,FILE_SHARE_READ|FILE_SHARE_WRITE,
                nullptr,OPEN_EXISTING,FILE_FLAG_BACKUP_SEMANTICS|FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
            if(h==INVALID_HANDLE_VALUE)return false;
            handles_.push_back(h);BY_HANDLE_FILE_INFORMATION info{};
            if(!GetFileInformationByHandle(h,&info)||!(info.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)||
                (info.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT))return false;
        }
        path_=path;return !handles_.empty();
    }
    Fact identity()const{
        if(handles_.empty())return {};
        BY_HANDLE_FILE_INFORMATION info{};
        if(!GetFileInformationByHandle(handles_.back(),&info)||!(info.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)||
           (info.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT))return {};
        return {ItemKind::directory,info.dwVolumeSerialNumber,(std::uint64_t(info.nFileIndexHigh)<<32)|info.nFileIndexLow,0,
            (std::uint64_t(info.ftLastWriteTime.dwHighDateTime)<<32)|info.ftLastWriteTime.dwLowDateTime};
    }
    Fact at(const std::string& name)const{
        if(!leaf(name))return {};
        const auto p=path_/fs::u8path(name);
        const auto attrs=GetFileAttributesW(p.c_str());
        if(attrs==INVALID_FILE_ATTRIBUTES){const auto e=GetLastError();return {e==ERROR_FILE_NOT_FOUND||e==ERROR_PATH_NOT_FOUND?ItemKind::missing:ItemKind::unsafe};}
        if(attrs&FILE_ATTRIBUTE_REPARSE_POINT)return {};
        if(attrs&FILE_ATTRIBUTE_DIRECTORY)return {ItemKind::directory};
        auto h=CreateFileW(p.c_str(),FILE_READ_ATTRIBUTES,FILE_SHARE_READ,nullptr,OPEN_EXISTING,FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
        if(h==INVALID_HANDLE_VALUE)return {};
        BY_HANDLE_FILE_INFORMATION fact{};const bool ok=GetFileInformationByHandle(h,&fact)&&
             GetFileType(h)==FILE_TYPE_DISK&&!(fact.dwFileAttributes&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT))&&fact.nNumberOfLinks==1;
        CloseHandle(h);if(!ok)return {};
        return {ItemKind::regular,fact.dwVolumeSerialNumber,(std::uint64_t(fact.nFileIndexHigh)<<32)|fact.nFileIndexLow,
                (std::uint64_t(fact.nFileSizeHigh)<<32)|fact.nFileSizeLow,
                (std::uint64_t(fact.ftLastWriteTime.dwHighDateTime)<<32)|fact.ftLastWriteTime.dwLowDateTime};
    }
    std::optional<std::vector<Entry>> scan(std::stop_token stop)const{
        WIN32_FIND_DATAW info{};const auto h=FindFirstFileW((path_/L"*").c_str(),&info);
        if(h==INVALID_HANDLE_VALUE){if(GetLastError()==ERROR_FILE_NOT_FOUND)return std::vector<Entry>{};return {};}
        std::vector<Entry> entries;bool ok=true;DWORD error=0;
        do{
            const auto name=utf8(fs::path(info.cFileName));if(name=="."||name=="..")continue;
            if(stop.stop_requested()||entries.size()==limit){ok=false;break;}
            // Inspect the selected workspace only; no following of reparse targets.
            entries.push_back({name,at(name)});
        }while(FindNextFileW(h,&info));
        error=GetLastError();FindClose(h);
        if(!ok||error!=ERROR_NO_MORE_FILES)return {};
        std::sort(entries.begin(),entries.end(),[](const auto& a,const auto& b){return a.name<b.name;});
        return entries;
    }
};
#else
class DirectoryLease {
    int fd_=-1;
public:
    ~DirectoryLease(){if(fd_>=0)close(fd_);}
    bool open(const fs::path& path){
        fd_=::open("/",O_RDONLY|O_DIRECTORY|O_CLOEXEC);if(fd_<0)return false;
        for(const auto& part:path.relative_path()){
            const auto next=openat(fd_,part.c_str(),O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
            if(next<0)return false;
            close(fd_);fd_=next;
            if(utf8(part).starts_with("cpp-material-check-fixture-")){
                struct stat s{};if(fstat(fd_,&s)||s.st_uid!=geteuid()||(s.st_mode&077)!=0)return false;
            }
        }
        return true;
    }
    Fact identity()const{
        struct stat info{};
        if(fd_<0||fstat(fd_,&info)||!S_ISDIR(info.st_mode))return {};
        return {ItemKind::directory,std::uint64_t(info.st_dev),std::uint64_t(info.st_ino),0,
            std::uint64_t(info.st_mtim.tv_sec),std::uint64_t(info.st_mtim.tv_nsec)};
    }
    Fact at(const std::string& name)const{
        if(!leaf(name))return {};
        struct stat info{};
        if(fstatat(fd_,name.c_str(),&info,AT_SYMLINK_NOFOLLOW)){
            return {errno==ENOENT?ItemKind::missing:ItemKind::unsafe};
        }
        if(S_ISDIR(info.st_mode))return {ItemKind::directory};
        if(!S_ISREG(info.st_mode)||info.st_nlink!=1||info.st_size<0)return {};
        return {ItemKind::regular,std::uint64_t(info.st_dev),std::uint64_t(info.st_ino),
            std::uint64_t(info.st_size),std::uint64_t(info.st_mtim.tv_sec),std::uint64_t(info.st_mtim.tv_nsec)};
    }
    std::optional<std::vector<Entry>> scan(std::stop_token stop)const{
        // Opening "." gives an independent directory stream, unlike dup()
        // which would share the old directory offset for the repeat scan.
        const int readfd=openat(fd_,".",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
        if(readfd<0)return {};
        auto* dir=fdopendir(readfd);if(!dir){close(readfd);return {};}
        std::vector<Entry> entries;bool ok=true;
        while(true){
            errno=0;const auto* item=readdir(dir);
            if(!item){if(errno)ok=false;break;}
            std::string name(item->d_name);if(name=="."||name=="..")continue;
            if(stop.stop_requested()||entries.size()==limit){ok=false;break;}
            entries.push_back({name,at(name)});
        }
        closedir(dir);if(!ok)return {};
        std::sort(entries.begin(),entries.end(),[](const auto& a,const auto& b){return a.name<b.name;});
        return entries;
    }
};
#endif
struct Rule{QString id,label,family;int count{};QStringList terms;};
QString normalized(QString value){
    value=value.normalized(QString::NormalizationForm_KC);
    value.remove(QRegularExpression(QStringLiteral("[\\s_\\-—·]+"),QRegularExpression::UseUnicodePropertiesOption));
    return value.toCaseFolded();
}
const std::map<QString,QStringList> families{
    {"word",QStringLiteral(".docx .doc .docm .dotx .dotm .rtf .wps .odt .ott").split(u' ')},
    {"pdf",{".pdf"}},{"sheet",QStringLiteral(".xlsx .xls .xlsm .xlsb .xltx .xltm .csv .tsv .et .ods .ots").split(u' ')},
    {"slides",QStringLiteral(".pptx .ppt .pptm .pps .ppsx .ppsm .potx .potm .dps .odp .otp").split(u' ')},
    {"text",QStringLiteral(".txt .md .log .json .xml .yaml .yml .html .htm .ini .cfg").split(u' ')},
    {"image",QStringLiteral(".png .jpg .jpeg .gif .bmp .tif .tiff .webp .svg .heic").split(u' ')},
    {"video",QStringLiteral(".mp4 .wmv .avi .mov .mkv .m4v .webm").split(u' ')},
    {"audio",QStringLiteral(".mp3 .wav .m4a .aac .flac .ogg .wma").split(u' ')},
    {"archive",{".zip",".7z",".rar"}}
};
bool textValid(const QString& s,int limit,bool empty=false){
    if(s.size()>limit||(!empty&&s.trimmed().isEmpty()))return false;
    for(auto c:s)if(c.unicode()<32&&c!=u'\t'&&c!=u'\r'&&c!=u'\n')return false;
    return true;
}
std::optional<std::vector<Rule>> parseRules(const std::optional<std::string>& raw,const QString& project){
    if(!raw)return std::vector<Rule>{};
    const auto doc=QJsonDocument::fromJson(QByteArray::fromStdString(*raw));
    if(!doc.isObject())return {};
    const auto top=doc.object();
    if(top.size()!=2||!top.value("schema").isDouble()||top.value("schema").toDouble()!=1||
       !top.value("rules").isArray()||top.value("rules").toArray().size()>40)return {};
    std::vector<Rule> out;std::set<QString> ids;
    for(const auto& value:top.value("rules").toArray()){
        if(!value.isObject())return {};
        const auto o=value.toObject();
        for(const auto& key:o.keys())if(key!="id"&&key!="label"&&key!="family"&&key!="count"&&key!="keywords")return {};
        if(!o.value("id").isString()||!o.value("label").isString()||!o.value("family").isString()||
           (o.contains("keywords")&&!o.value("keywords").isString())||(o.contains("count")&&!o.value("count").isDouble()))return {};
        Rule r{o.value("id").toString(),o.value("label").toString(),o.value("family").toString(),o.contains("count")?o.value("count").toInt(-1):1};
        const auto text=o.value("keywords").toString();
        if(!textValid(r.id,100)||!textValid(r.label,100)||!families.contains(r.family)||!ids.insert(r.id).second||
           r.count<1||r.count>20||!textValid(text,1300,true))return {};
        const auto words=text.normalized(QString::NormalizationForm_KC).split(QRegularExpression(QStringLiteral("[，,+\\s]+"),QRegularExpression::UseUnicodePropertiesOption),Qt::SkipEmptyParts);
        if(words.size()>12)return {};
        for(const auto& word:words){
            const bool token=word=="{software}"||word==QStringLiteral("软件名称")||word==QStringLiteral("当前软件名")||word==QStringLiteral("{软件名称}");
            if(word.size()>100||(!token&&(word.contains(u'{')||word.contains(u'}'))))return {};
            const auto term=normalized(token?project:word);if(term.isEmpty())return {};
            if(!r.terms.contains(term))r.terms.push_back(term);
        }
        out.push_back(std::move(r));
    }
    std::sort(out.begin(),out.end(),[](const auto& a,const auto& b){return a.id<b.id;});
    return out;
}
QString fileName(const MaterialRegistration& r){
    if(!r.filename.empty())return leaf(r.filename)?q(r.filename):QStringLiteral("无效登记名称");
    auto p=plain(r.path);return p?q(utf8(p->filename())):QStringLiteral("无效登记路径");
}
}
MaterialCheckResult checkAnonymousLocalMaterials(const fs::path& source,std::int64_t project,std::stop_token stop) try{
    MaterialCheckResult result;result.projectId=project;
    auto unavailable=[&](QString why){result.status=QStringLiteral("读取不完整：")+why;result.complete=false;return result;};
    if(stop.stop_requested())return {project,QStringLiteral("已取消")};
    const auto root=source.parent_path();
    if(!plain(utf8(source))||source.filename()!="fixture.sqlite"||!utf8(root.filename()).starts_with("cpp-material-check-fixture-"))
        return {project,QStringLiteral("未授权：仅匿名私有核查目录")};
    DirectoryLease fixture;if(!fixture.open(root))return unavailable(QStringLiteral("匿名目录无法安全读取"));
    const auto rootIdentity=fixture.identity();
    const auto original=fixture.at("fixture.sqlite");
    if(rootIdentity.kind!=ItemKind::directory||original.kind!=ItemKind::regular||original.size>64*1024*1024)return unavailable(QStringLiteral("匿名数据库不可核验"));
    ProjectStore store(source);
    const auto plan=store.readLocalMaterialCheckPlan(project,utf8(root));
    if(plan.state==MaterialPlanState::restricted)return {project,QStringLiteral("未授权：此项目不能核查")};
    if(plan.state!=MaterialPlanState::ready)return unavailable(QStringLiteral("登记或规则读取失败"));
    const auto workspace=plain(plan.workspace);
    if(!workspace||!equalPath(*workspace,root/"work"/("WB-"+std::to_string(project))))
        return unavailable(QStringLiteral("无已核验的专用工作目录"));
    std::vector<fs::path> boundaries;
    for(const auto& raw:plan.boundaries){auto p=plain(raw);if(!p)return unavailable(QStringLiteral("目录登记不可核验"));boundaries.push_back(*p);}
    if(plan.archiveRoot){
        const auto doc=QJsonDocument::fromJson(QByteArray("[")+QByteArray::fromStdString(*plan.archiveRoot)+"]");
        if(!doc.isArray()||doc.array().size()!=1||!doc.array().at(0).isString())return unavailable(QStringLiteral("归档目录设置无效"));
        auto p=plain(doc.array().at(0).toString().toUtf8().toStdString());if(!p)return unavailable(QStringLiteral("归档目录设置无效"));boundaries.push_back(*p);
    }
    // Do not enumerate a directory shared or nested with another registered work area.
    for(const auto& p:boundaries)if(inside(*workspace,p)||inside(p,*workspace))return unavailable(QStringLiteral("登记目录重叠"));
    std::set<std::string> excluded;
    for(const auto& raw:plan.excludedPaths){auto p=plain(raw);if(!p)return unavailable(QStringLiteral("历史或归档路径不可核验"));excluded.insert(pathKey(*p));}
    DirectoryLease dir;
    if(!dir.open(*workspace))return unavailable(QStringLiteral("工作目录缺失、不可读或非安全目录"));
    const auto dirIdentity=dir.identity();
    if(dirIdentity.kind!=ItemKind::directory)return unavailable(QStringLiteral("工作目录身份待核查"));
    const auto entries=dir.scan(stop);if(!entries)return unavailable(QStringLiteral("目录读取取消或超过边界"));
    bool incomplete=false;
    std::map<std::string,const MaterialRegistration*> current;
    for(const auto& r:plan.registrations){
        if(r.kind!=MaterialRegistrationKind::current){
            result.files.push_back({fileName(r),r.kind==MaterialRegistrationKind::history?QStringLiteral("历史文稿（不计）"):QStringLiteral("归档登记（不计）"),{}});
            continue;
        }
        auto path=plain(r.path);
        if(!path||!equalPath(path->parent_path(),*workspace)||!leaf(r.filename)||!partEqual(path->filename(),fs::u8path(r.filename))){
            result.files.push_back({fileName(r),QStringLiteral("已登记 · 待核查"),{}});incomplete=true;continue;
        }
        const auto key=pathKey(*path);
        if(excluded.contains(key))continue;
        const auto [found,inserted]=current.try_emplace(key,&r); // latest path registration only
        if(!inserted){
            const auto previous=plain(found->second->path);
            if(!previous||!equalPath(*previous,*path))incomplete=true;
        }
    }
    std::set<std::string> seen;
    std::vector<std::size_t> candidates;
    constexpr std::array<std::string_view,6> cache{".git","node_modules",".venv","venv","__pycache__",".cache"};
    for(const auto& entry:*entries){
        if(stop.stop_requested())return {project,QStringLiteral("已取消")};
        if(!leaf(entry.name)){incomplete=true;continue;}
        const auto key=pathKey(*workspace/fs::u8path(entry.name));
        if(excluded.contains(key)||entry.name.starts_with("~$"))continue;
        const auto found=current.find(key);const bool reg=found!=current.end();
        auto name=q(entry.name);
        if(!seen.insert(key).second){result.files.push_back({name,QStringLiteral("路径身份冲突，待核查"),{}});incomplete=true;continue;}
        if(entry.fact.kind==ItemKind::directory&&std::find(cache.begin(),cache.end(),entry.name)!=cache.end())continue;
        if(entry.fact.kind!=ItemKind::regular){
            result.files.push_back({name,QStringLiteral("待核查：非普通文件或目录未扫描"),{}});incomplete=true;continue;
        }
        if(reg&&(!found->second->bytes||std::uint64_t(*found->second->bytes)!=entry.fact.size)){
            result.files.push_back({name,QStringLiteral("已登记 · 元数据不符，待核查"),{}});incomplete=true;continue;
        }
        candidates.push_back(result.files.size());
        result.files.push_back({name,reg?QStringLiteral("已登记 · 存在（未验证内容）"):QStringLiteral("未登记 · 存在（未验证内容）"),{}});
    }
    for(const auto& [key,r]:current)if(!seen.contains(key))
        result.files.push_back({fileName(*r),QStringLiteral("已登记 · 缺失"),{}});
    const auto rules=parseRules(plan.rules,q(plan.projectName));
    if(!rules)return unavailable(QStringLiteral("保存的规则无法读取，未改动原设置"));
    for(const auto& rule:*rules)result.rules.push_back({rule.label,rule.count,0,rule.count});
    bool ambiguous=false;
    for(auto index:candidates){
        auto& f=result.files[index];const auto dot=f.filename.lastIndexOf(u'.');
        const auto suffix=dot>0?f.filename.mid(dot).toCaseFolded():QString();
        const auto stem=normalized(dot>0?f.filename.left(dot):f.filename);
        std::vector<std::size_t> matching;QStringList labels;
        for(std::size_t i=0;i<rules->size();++i){
            const auto& r=(*rules)[i];
            if(families.at(r.family).contains(suffix)&&std::all_of(r.terms.begin(),r.terms.end(),[&](const auto& term){return stem.contains(term);})){
                matching.push_back(i);labels.push_back(r.label);
            }
        }
        if(matching.size()==1){auto& row=result.rules[matching[0]];row.matched=std::min(row.matched+1,row.required);row.missing=row.required-row.matched;f.assignment=labels.first();}
        else if(matching.size()>1){ambiguous=true;f.assignment=QStringLiteral("归属待确认：")+labels.join(QStringLiteral("；"));}
        else f.assignment=QStringLiteral("未匹配");
    }
    // Repeat the metadata-only scan and the exact local DB plan; any ordinary
    // concurrent change invalidates this result. Never read file contents.
    if(stop.stop_requested())return {project,QStringLiteral("已取消")};
    const auto repeat=dir.scan(stop);
    DirectoryLease checkDirectory;
    DirectoryLease checkFixture;
    if(!repeat||*repeat!=*entries||dir.identity()!=dirIdentity||
       !checkDirectory.open(*workspace)||checkDirectory.identity()!=dirIdentity||checkDirectory.scan(stop)!=entries||
       fixture.identity()!=rootIdentity||!checkFixture.open(root)||checkFixture.identity()!=rootIdentity||
       checkFixture.at("fixture.sqlite")!=original||fixture.at("fixture.sqlite")!=original)
        return unavailable(QStringLiteral("检查期间目录或登记变化，请重试"));
    ProjectStore fresh(source);
    if(fresh.readLocalMaterialCheckPlan(project,utf8(root))!=plan||
       fixture.at("fixture.sqlite")!=original||checkFixture.at("fixture.sqlite")!=original)
        return unavailable(QStringLiteral("检查期间项目或规则变化，请重试"));
    if(incomplete)return unavailable(QStringLiteral("部分材料无法核验"));
    if(rules->empty())result.status=QStringLiteral("未配置规则（不默认套用材料要求）");
    else if(ambiguous)result.status=QStringLiteral("归属待确认，未重复计数");
    else if(std::any_of(result.rules.begin(),result.rules.end(),[](const auto& r){return r.missing>0;}))result.status=QStringLiteral("材料不齐");
    else {result.status=QStringLiteral("已按名称规则收齐（未验证文件内容）");result.complete=true;}
    return result;
}catch(...){return {project,QStringLiteral("读取不完整：无法安全核查")};}
EmptyDeliveryReview reviewAnonymousEmptyDelivery(const fs::path& source,std::int64_t project) try {
    using State=EmptyDeliveryReviewState;
    const auto root=source.parent_path();
    if(!plain(utf8(source))||source.filename()!="fixture.sqlite"||
       !utf8(root.filename()).starts_with("cpp-material-check-fixture-"))return {State::restricted};
    DirectoryLease fixture;
    if(!fixture.open(root))return {};
    const auto rootIdentity=fixture.identity(),sourceIdentity=fixture.at("fixture.sqlite");
    const auto noSidecars=[](const DirectoryLease& root){
        return root.at("fixture.sqlite-wal").kind==ItemKind::missing&&
               root.at("fixture.sqlite-shm").kind==ItemKind::missing&&
               root.at("fixture.sqlite-journal").kind==ItemKind::missing;
    };
    // Do not attempt another SQLite open on an uncertain live/WAL source.
    if(rootIdentity.kind!=ItemKind::directory||sourceIdentity.kind!=ItemKind::regular||
       sourceIdentity.size>64*1024*1024||!noSidecars(fixture))return {};
    const ProjectStore store(source);
    const auto plan=store.readLocalEmptyDeliveryPlan(project,utf8(root));
    const auto state=[](EmptyDeliveryPlanState s) {
        switch(s){
        case EmptyDeliveryPlanState::restricted:return State::restricted;
        case EmptyDeliveryPlanState::recorded:return State::recorded;
        default:return State::unavailable;
        }
    };
    if(plan.state!=EmptyDeliveryPlanState::ready)return {state(plan.state)};
    const auto workspace=plain(plan.materials.workspace);
    if(!workspace||!equalPath(*workspace,root/"work"/("WB-"+std::to_string(project))))return {};
    // Keep the exact same authorized area as FL05. No opening other projects.
    for(const auto& raw:plan.materials.boundaries){
        const auto p=plain(raw);if(!p||inside(*workspace,*p)||inside(*p,*workspace))return {};
    }
    // A registered ZIP at this directory is not "no files" even if the
    // current link points elsewhere or the payload has been lost.
    for(const auto& raw:plan.materials.excludedPaths){
        const auto p=plain(raw);if(!p)return {};
        if(inside(*workspace,*p)||inside(*p,*workspace))return {State::recorded};
    }
    if(plan.materials.archiveRoot){
        const auto doc=QJsonDocument::fromJson(QByteArray("[")+QByteArray::fromStdString(*plan.materials.archiveRoot)+"]");
        if(!doc.isArray()||doc.array().size()!=1||!doc.array().at(0).isString())return {};
        const auto p=plain(doc.array().at(0).toString().toUtf8().toStdString());
        if(!p||inside(*workspace,*p)||inside(*p,*workspace))return {};
    }
    DirectoryLease dir;if(!dir.open(*workspace))return {};
    const auto identity=dir.identity();
    if(identity.kind!=ItemKind::directory)return {};
    const auto entries=dir.scan({});
    if(!entries)return {};
    // All entries, including temporary, hidden, nested, excluded/unknown or
    // unsafe children, prevent treating the directory as observed empty.
    if(!entries->empty())return {State::directoryEntries};
    DirectoryLease againDirectory,againFixture;
    if(dir.identity()!=identity||!againDirectory.open(*workspace)||againDirectory.identity()!=identity||
       !againFixture.open(root)||againFixture.identity()!=rootIdentity||fixture.identity()!=rootIdentity||
       fixture.at("fixture.sqlite")!=sourceIdentity||againFixture.at("fixture.sqlite")!=sourceIdentity||
       !noSidecars(fixture)||!noSidecars(againFixture))return {State::changed};
    const auto repeated=againDirectory.scan({});
    if(!repeated)return {};
    if(!repeated->empty())return {State::directoryEntries};
    const ProjectStore fresh(source);
    const auto verified=fresh.readLocalEmptyDeliveryPlan(project,utf8(root));
    if(verified.state!=EmptyDeliveryPlanState::ready)return {state(verified.state)};
    if(verified!=plan||againFixture.at("fixture.sqlite")!=sourceIdentity||dir.identity()!=identity||
       againDirectory.identity()!=identity||!noSidecars(againFixture))return {State::changed};
    auto facts=[](const Fact& f){return std::array<std::uint64_t,5>{f.volume,f.identity,f.size,f.mtime,f.mtimeExtra};};
    EmptyDeliveryReview result{State::observedEmpty,plan};
    auto out=result.observation.begin();
    for(const auto& fact:{facts(rootIdentity),facts(sourceIdentity),facts(identity)})out=std::copy(fact.begin(),fact.end(),out);
    // Observed facts only: directory handles cannot exclude later file creation.
    return result;
}catch(...){return {};}
}
