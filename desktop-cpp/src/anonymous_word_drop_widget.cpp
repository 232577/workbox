#include "anonymous_word_drop_widget.hpp"
#include "project_store.hpp"
#include "word_material_name.hpp"
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QByteArrayView>
#include <QEvent>
#include <QDragEnterEvent>
#include <QDropEvent>
#include <QLabel>
#include <QListWidget>
#include <QMimeData>
#include <QPushButton>
#include <QRegularExpression>
#include <QThread>
#include <QUuid>
#include <QUrl>
#include <QVBoxLayout>
#include <QHBoxLayout>
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <winsqlite/winsqlite3.h>
#include <algorithm>
#include <array>
#include <set>
#include <stdexcept>

namespace workbox::prototype {
#ifdef WORKBOX_ANON_QT_DROP_TEST
bool anonymousQtDropTestLoseReadback() noexcept;
#endif
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
// Actual fixture-only mutation seam between held-target and memory-snapshot
// readback. Test creates real conflicting SQLite registration facts.
void anonymousWordBoardTestBeforeSnapshot(std::int64_t project) noexcept;
void anonymousWordBoardTestSnapshotRead(std::stop_token) noexcept;
bool anonymousWordBoardTestHoldGuiReceipt(std::int64_t project,QWidget* context,std::function<void()> deliver);
#endif
namespace {
namespace fs=std::filesystem;

std::string utf8(const fs::path& p) {
    const auto s=p.u8string(); return {reinterpret_cast<const char*>(s.data()),s.size()};
}
std::string utf8(const QString& s) { return s.toUtf8().toStdString(); }
bool sameChoice(const AnonymousIntakeChoice& a,const AnonymousIntakeChoice& b) {
    return a.projectId==b.projectId && a.account==b.account && a.task==b.task &&
        a.title==b.title && a.revision==b.revision && a.sessionGeneration==b.sessionGeneration &&
        a.observationSerial==b.observationSerial && a.remoteRound==b.remoteRound && a.localRound==b.localRound;
}
bool samePacket(const AnonymousDropScope& a,const AnonymousDropScope& b) {
    return a.complete==b.complete && a.tasks.size()==b.tasks.size() &&
        std::equal(a.tasks.begin(),a.tasks.end(),b.tasks.begin(),sameChoice);
}
bool validPacket(const AnonymousDropScope& s) {
    if (!s.complete || s.tasks.empty() || s.tasks.size()>10000) return false;
    const auto& first=s.tasks.front();
    auto field=[](const std::string& x){return !x.empty() && x.size()<=4096 && x.find('\0')==x.npos;};
    std::set<std::int64_t> ids; std::set<std::string> tasks;
    for (const auto& t:s.tasks) {
        if (t.projectId<1 || !field(t.account) || t.account!=first.account || !field(t.task) ||
            !field(t.title) || !field(t.revision) || t.sessionGeneration<1 ||
            t.sessionGeneration!=first.sessionGeneration || t.observationSerial<1 ||
            t.observationSerial!=first.observationSerial || t.remoteRound<1 || t.localRound<1 ||
            !ids.insert(t.projectId).second || !tasks.insert(t.task).second) return false;
    }
    return true;
}
struct PacketViews {
    std::vector<std::string_view> ids;
    std::vector<CopiedSiteTaskIdentity> observed;
    std::vector<IntakeReviewBinding> fullBindings;
    SiteBoardScope scope{};
    explicit PacketViews(const AnonymousDropScope& s) {
        for (const auto& t:s.tasks) { ids.push_back(t.task); observed.push_back({t.account,t.task,t.title,t.revision});
            fullBindings.push_back({{t.projectId,t.localRound},t.account,t.task,t.title,t.revision,t.remoteRound}); }
        scope={s.tasks.front().account,s.complete,ids,static_cast<std::uint64_t>(s.tasks.front().sessionGeneration)};
    }
};
bool plainLocal(const fs::path& p) {
    const auto raw=p.native();
    if (raw.size()<3 || raw[1]!=L':' || raw[2]!=L'\\' || !p.is_absolute() ||
        p!=p.lexically_normal() || raw.find(L':',2)!=raw.npos) return false;
    const auto relative=p.relative_path();
    return std::all_of(relative.begin(),relative.end(),[](const auto& part) {
        return part!=L"." && part!=L".." && !part.native().empty() && part.native().back()!=L'.' && part.native().back()!=L' ';
    });
}
bool fixtureTree(const fs::path& root) {
    // The host owns this pre-provisioned anonymous root; never infer it from
    // the dropped URL. This check is not a production ACL or authentication.
    if (!plainLocal(root) || !utf8(root.filename()).starts_with("cpp-intake-fixture-") ||
        GetDriveTypeW(root.root_path().c_str())!=DRIVE_FIXED) return false;
    auto p=root.root_path();
    for (const auto& part:root.relative_path()) {
        p/=part;
        const auto a=GetFileAttributesW(p.c_str());
        if (a==INVALID_FILE_ATTRIBUTES || !(a&FILE_ATTRIBUTE_DIRECTORY) || (a&FILE_ATTRIBUTE_REPARSE_POINT)) return false;
    }
    const auto attrs=GetFileAttributesW((root/"fixture.sqlite").c_str());
    return attrs!=INVALID_FILE_ATTRIBUTES && !(attrs&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT));
}

struct Db {
    sqlite3* db{};
    Db(const fs::path& root,bool write,bool ackConnection=false) {
        if (!fixtureTree(root)||(ackConnection&&!sqlite3_threadsafe())) return;
        const auto path=utf8(root/"fixture.sqlite");
        const auto rc=sqlite3_open_v2(path.c_str(),&db,
            (write?SQLITE_OPEN_READWRITE:SQLITE_OPEN_READONLY)|SQLITE_OPEN_PRIVATECACHE|
            (ackConnection?SQLITE_OPEN_FULLMUTEX:0),nullptr);
        if (rc!=SQLITE_OK || (ackConnection&&sqlite3_busy_timeout(db,0)!=SQLITE_OK)) { if(db)sqlite3_close(db);db=nullptr;return; }
        if (write && sqlite3_exec(db,"PRAGMA foreign_keys=ON;PRAGMA synchronous=FULL",nullptr,nullptr,nullptr)!=SQLITE_OK) {
            sqlite3_close(db);db=nullptr;
        }
    }
    ~Db(){ if(db)sqlite3_close(db); }
    Db(const Db&)=delete; Db& operator=(const Db&)=delete;
    bool marker(const fs::path& root,const AnonymousDropScope& s) const {
        if (!db||!validPacket(s)) return false;
        sqlite3_stmt* raw=nullptr;
        const auto rc=sqlite3_prepare_v2(db,R"sql(SELECT 1 FROM wb_cpp_intake_fixture_scope
            WHERE singleton=1 AND kind='anonymous-copy-redrop-v2' AND complete=1
              AND root=? COLLATE BINARY AND account=? COLLATE BINARY AND generation=? AND serial=?)sql",-1,&raw,nullptr);
        std::unique_ptr<sqlite3_stmt,decltype(&sqlite3_finalize)> q(raw,sqlite3_finalize);
        if (rc!=SQLITE_OK) return false;
        const auto r=utf8(root); const auto& first=s.tasks.front();
        if (sqlite3_bind_text(q.get(),1,r.c_str(),-1,SQLITE_TRANSIENT)!=SQLITE_OK ||
            sqlite3_bind_text(q.get(),2,first.account.c_str(),-1,SQLITE_TRANSIENT)!=SQLITE_OK ||
            sqlite3_bind_int64(q.get(),3,first.sessionGeneration)!=SQLITE_OK ||
            sqlite3_bind_int64(q.get(),4,first.observationSerial)!=SQLITE_OK) return false;
        return sqlite3_step(q.get())==SQLITE_ROW && sqlite3_step(q.get())==SQLITE_DONE;
    }
};
// The value is meaningful only on this very same connection; do not
// compare tokens between connections or carry them across process restart.
std::optional<std::int64_t> dataVersion(sqlite3* db) {
    if(!db)return std::nullopt;
    sqlite3_stmt* raw=nullptr;
    const auto rc=sqlite3_prepare_v2(db,"PRAGMA data_version",-1,&raw,nullptr);
    std::unique_ptr<sqlite3_stmt,decltype(&sqlite3_finalize)> q(raw,sqlite3_finalize);
    if(rc!=SQLITE_OK||sqlite3_step(q.get())!=SQLITE_ROW||
       sqlite3_column_type(q.get(),0)!=SQLITE_INTEGER)return std::nullopt;
    const auto version=sqlite3_column_int64(q.get(),0);
    if(version<1||sqlite3_step(q.get())!=SQLITE_DONE)return std::nullopt;
    return version;
}
std::vector<std::string> spellings(const fs::path& source) {
    const auto stem=QString::fromStdWString(source.stem().wstring());
    std::vector<std::string> names{utf8(stem)};
    // Recognize a bounded download-number suffix (including full-width forms).
    // Keep the literal spelling as well; these are evidence for a picker only.
    const QRegularExpression suffix(QStringLiteral(R"(^(.+?)\s*(?:\([0-9０-９]{1,8}\)|（[0-9０-９]{1,8}）)$)"));
    const auto m=suffix.match(stem);
    if (m.hasMatch()) {
        auto shorter=utf8(m.captured(1).trimmed());
        if (!shorter.empty() && shorter!=names.front()) names.push_back(std::move(shorter));
    }
    return names;
}
// Private digest of the entire immutable anonymous scope and the exact
// current picker evidence. No raw hidden foreign title or ID is exported.
std::string fileReviewKey(const AnonymousDropScope& scope,std::span<const std::string_view> names,
                          const IntakeReviewProjection& projection) {
    QCryptographicHash hash(QCryptographicHash::Sha256);
    auto add=[&](std::string_view v){
        const auto len=std::to_string(v.size())+":";
        hash.addData(QByteArrayView(len.data(),static_cast<qsizetype>(len.size())));
        hash.addData(QByteArrayView(v.data(),static_cast<qsizetype>(v.size())));
    };
    auto number=[&](auto v){add(std::to_string(v));};
    add("anonymous-file-picker-v1");number(scope.complete);number(scope.tasks.size());
    for(const auto& b:scope.tasks) {
        number(b.projectId);add(b.account);add(b.task);add(b.title);add(b.revision);
        number(b.sessionGeneration);number(b.observationSerial);number(b.remoteRound);number(b.localRound);
    }
    number(names.size());for(auto name:names)add(name);
    number(projection.needsDisambiguation);number(projection.ordinalNeedsProof);
    number(projection.bindings.size());for(const auto& b:projection.bindings){
        number(b.id.projectId);number(b.id.localReworkRound);
        add(b.account);add(b.task);add(b.title);add(b.revision);number(b.remoteRound);
    }
    number(projection.ordinalAliases.size());for(const auto& [id,alias]:projection.ordinalAliases){
        number(id.projectId);number(id.localReworkRound);add(alias);
    }
    return hash.result().toHex().toStdString();
}
struct FileRoute {
    IntakeReviewProjection projection;
    std::string fenceKey;
};
bool sameBindings(const IntakeReviewProjection& a,const IntakeReviewProjection& b) {
    return a.visible==b.visible&&a.bindings.size()==b.bindings.size()&&
        std::equal(a.bindings.begin(),a.bindings.end(),b.bindings.begin(),[](const auto& x,const auto& y){
            return x.id==y.id&&x.account==y.account&&x.task==y.task&&x.title==y.title&&
                   x.revision==y.revision&&x.remoteRound==y.remoteRound;
        });
}
// Independently prove the same exact candidate set using both the folder and
// file names. No intersection/guessing away a conflict. Confirmation remains
// mandatory; ProjectStore still governs historical, hidden and ordinal risk.
template<class Resolve>
std::optional<FileRoute> routeSource(const fs::path& root,const AnonymousDropScope& scope,
                                    const fs::path& source,Resolve&& resolve){
    const bool isFolderMember=source.parent_path().parent_path()==root/"incoming-folders";
    const auto stem=utf8(source.stem());
    const auto material=isFolderMember?std::optional<std::vector<std::string>>{}:
        orderedManualWordTiers(stem);
    auto names=material?*material:spellings(source);
    auto mode=material?FileIntakeNameMode::orderedKnownWordMaterialTail:FileIntakeNameMode::existingSpellings;
    std::vector<std::string_view> views;for(const auto& n:names)views.push_back(n);
    auto file=resolve(views,mode);
    if(!file)return std::nullopt;
    // Preserve previously admitted exact/counter and known manual requests
    // (including their old durable receipt fence). Only a previously empty
    // independent Word review enters the new stricter ordered path. That
    // path rechecks all literal/copy spellings, including hidden denied ones,
    // before a shorter annotation candidate. It never treats an empty
    // visible set as proof of absence or changes the folder predicate.
    if(!material&&!isFolderMember&&!file->ordinalNeedsProof&&file->visible.empty()&&file->bindings.empty()){
        auto annotated=orderedOpenWordAnnotationTiers(stem);
        if(annotated&&std::all_of(names.begin(),names.end(),[&](const auto& name){
            return std::find(annotated->begin(),annotated->end(),name)!=annotated->end();
        })){
            views.clear();names=std::move(*annotated);
            for(const auto& n:names)views.push_back(n);
            mode=FileIntakeNameMode::orderedOpenWordAnnotation;
            file=resolve(views,mode);
            if(!file)return std::nullopt;
        }
    }
    auto key=fileReviewKey(scope,views,*file);
    if(mode!=FileIntakeNameMode::existingSpellings){
        const auto input=std::string(mode==FileIntakeNameMode::orderedKnownWordMaterialTail?
            "anonymous-known-word-material-v1:":"anonymous-open-word-annotation-v1:")+key;
        key=QCryptographicHash::hash(QByteArrayView(input.data(),static_cast<qsizetype>(input.size())),
                                      QCryptographicHash::Sha256).toHex().toStdString();
    }
    if(isFolderMember){
        const auto folderName=utf8(source.parent_path().filename());
        const std::array<std::string_view,1> directoryNames{folderName};
        const auto folder=resolve(directoryNames,FileIntakeNameMode::existingSpellings);
        if(!folder||folder->ordinalNeedsProof||file->ordinalNeedsProof||!sameBindings(*file,*folder)||
           file->bindings.empty())return std::nullopt;
        const auto directoryKey=fileReviewKey(scope,directoryNames,*folder);
        const auto input=std::string("anonymous-single-word-folder-v1:")+key+directoryKey;
        key=QCryptographicHash::hash(QByteArrayView(input.data(),static_cast<qsizetype>(input.size())),
                                      QCryptographicHash::Sha256).toHex().toStdString();
        file->needsDisambiguation=true;
    }
    return FileRoute{std::move(*file),std::move(key)};
}
AnonymousFileReviewCheck reviewCheck(fs::path root,AnonymousDropScope s,fs::path source,std::shared_ptr<OrdinalRiskCache> memo) {
    return [root=std::move(root),s=std::move(s),source=std::move(source),memo=std::move(memo)](sqlite3* db,const AnonymousIntakeChoice& selected,const OrdinaryStageRequest& req){
        if(req.source!=source||req.reviewFenceKey.empty()||!validPacket(s))return false;
        const PacketViews packet(s);
        const auto route=routeSource(root,s,source,[&](auto names,FileIntakeNameMode mode){
            return projectFileIntakeReviewInTransaction(db,packet.scope,s.tasks.front().sessionGeneration,
                s.tasks.front().observationSerial,packet.observed,names,packet.fullBindings,memo.get(),mode);
        });
        if(!route||route->projection.ordinalNeedsProof||route->fenceKey!=req.reviewFenceKey)return false;
        return std::any_of(route->projection.bindings.begin(),route->projection.bindings.end(),[&](const auto& b){
            return b.id.projectId==selected.projectId&&b.id.localReworkRound==selected.localRound&&
                b.account==selected.account&&b.task==selected.task&&b.title==selected.title&&
                b.revision==selected.revision&&b.remoteRound==selected.remoteRound&&
                b.remoteRound==1&&b.id.localReworkRound==1;
        });
    };
}
struct Review {
    bool valid{},ambiguous{};
    std::vector<AnonymousIntakeChoice> candidates;
    std::optional<OrdinarySourceFingerprint> source;
    bool ordinalNeedsProof{};
    std::string fenceKey;
    fs::path actualSource;
};
bool sameReview(const Review& a,const Review& b) {
    return a.valid && b.valid && !a.ordinalNeedsProof && !b.ordinalNeedsProof &&
        a.ambiguous==b.ambiguous && !a.fenceKey.empty() && a.fenceKey==b.fenceKey && a.source && a.source==b.source &&
        !a.actualSource.empty()&&a.actualSource==b.actualSource&&a.candidates.size()==b.candidates.size() &&
        std::equal(a.candidates.begin(),a.candidates.end(),b.candidates.begin(),sameChoice);
}
bool completeBoardSnapshot(const ProjectStore&,const AnonymousDropScope&);
Review review(const fs::path& root,const AnonymousDropScope& s,const fs::path& input,
              std::stop_token stop,bool requireCompleteBoard=false,OrdinalRiskCache* memo=nullptr) try {
    if(stop.stop_requested()) return {};
    { Db marker(root,false); if(!marker.marker(root,s)) return {}; }
    auto source=input;
    std::optional<SingleFolderWord> member;
    if(input.parent_path()==root/"incoming-folders"){
        member=inspectSingleFolderWord(input,stop);
        if(!member)return {};
        source=member->path;
        // The first folder slice accepts actual full-title spellings only.
        // No inferred folder aliases or a generic/mismatched member name.
        if(source.stem()!=input.filename())return {};
    }
    // Read only basic attributes here. The actual fingerprint and receipt
    // path later pin/validate handles; neither directories nor reparse leaves
    // should even offer a Word picker.
    const auto parent=GetFileAttributesW(source.parent_path().c_str());
    const auto attrs=GetFileAttributesW(source.c_str());
    if(parent==INVALID_FILE_ATTRIBUTES || !(parent&FILE_ATTRIBUTE_DIRECTORY) ||
       (parent&FILE_ATTRIBUTE_REPARSE_POINT) || attrs==INVALID_FILE_ATTRIBUTES ||
       (attrs&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT))) return {};
    const PacketViews packet(s);
    ProjectStore store(root/"fixture.sqlite");
    if(requireCompleteBoard && !completeBoardSnapshot(store,s))return {};
    auto route=routeSource(root,s,source,[&](auto names,FileIntakeNameMode mode){
        return store.projectFileIntakeReview(packet.scope,static_cast<std::uint64_t>(s.tasks.front().sessionGeneration),
            packet.observed,names,packet.fullBindings,memo,mode);
    });
    if (!route || stop.stop_requested()) return {};
    const auto* projected=&route->projection;
    Review result{true,projected->needsDisambiguation,{},{}};
    result.ordinalNeedsProof=projected->ordinalNeedsProof;
    if(result.ordinalNeedsProof)return result; // no candidate, hash, or write target
    result.fenceKey=route->fenceKey;
    result.actualSource=source;
    if(projected->bindings.size()!=projected->visible.size())return {};
    for(std::size_t index=0;index<projected->visible.size();++index) {
        const auto& id=projected->visible[index];
        const auto& binding=projected->bindings[index];
        if(binding.id!=id)return {};
        // Use the same real SQLite statement's binding evidence, never the
        // supplied packet's projectId -> title association on its own.
        const AnonymousIntakeChoice actual{id.projectId,binding.account,binding.task,binding.title,binding.revision,
            s.tasks.front().sessionGeneration,s.tasks.front().observationSerial,binding.remoteRound,id.localReworkRound};
        auto found=std::find_if(s.tasks.begin(),s.tasks.end(),[&](const auto& c){return c.projectId==id.projectId;});
        if(found==s.tasks.end() || !sameChoice(*found,actual))return {};
        if(member&&actual.title!=utf8(input.filename()))return {};
        if(actual.localRound==1 && actual.remoteRound==1) result.candidates.push_back(actual);
        else result.ambiguous=true;
    }
    if(!result.candidates.empty()) {
        result.source=fingerprintOrdinaryWord(source,stop);
        if(!result.source || stop.stop_requested())return {};
        if(member){
            const auto fresh=inspectSingleFolderWord(input,stop);
            if(!fresh||fresh->path!=source||fresh->directoryIdentity!=member->directoryIdentity||
               result.source->directoryIdentity!=member->directoryIdentity)return {};
        }
    }
    if(requireCompleteBoard && !validAnonymousWordFixture(root,s))return {};
    return result;
} catch(...) { return {}; }

// Validate every card against the *same* worker-owned SQLite snapshot. The
// legacy board intentionally includes local/unbound projects in some scopes;
// they are not safe to expose as an authenticated-only intake board.
bool completeBoardSnapshot(const ProjectStore& snapshot,const AnonymousDropScope& s) {
    const PacketViews packet(s);
    std::set<std::int64_t> proven;
    std::vector<std::string_view> names;
    const auto verify=[&](){
        const auto projection=snapshot.projectIntakeReview(packet.scope,
            s.tasks.front().sessionGeneration,packet.observed,names);
        if(!projection || projection->bindings.size()!=projection->visible.size())return false;
        for(std::size_t index=0;index<projection->bindings.size();++index) {
            const auto& b=projection->bindings[index];
            if(b.id!=projection->visible[index])return false;
            const auto match=std::find_if(s.tasks.begin(),s.tasks.end(),[&](const auto& t){return t.projectId==b.id.projectId;});
            if(match==s.tasks.end())return false;
            const AnonymousIntakeChoice actual{b.id.projectId,b.account,b.task,b.title,b.revision,
                s.tasks.front().sessionGeneration,s.tasks.front().observationSerial,b.remoteRound,b.id.localReworkRound};
            if(!sameChoice(*match,actual))return false;
            proven.insert(b.id.projectId);
        }
        return true;
    };
    for(const auto& t:s.tasks) {
        if(std::find(names.begin(),names.end(),t.title)==names.end())names.push_back(t.title);
        if(names.size()==16){if(!verify())return false;names.clear();}
    }
    if(!names.empty()&&!verify())return false;
    if(proven.size()!=s.tasks.size())return false;
    const auto rows=snapshot.listProjects({},std::nullopt,false,std::nullopt,&packet.scope);
    if(rows.projects.size()!=s.tasks.size() ||
       !snapshot.listProjects({},std::nullopt,true,std::nullopt,&packet.scope).projects.empty())return false;
    std::set<std::int64_t> seen;
    for(const auto& row:rows.projects){
        const auto found=std::find_if(s.tasks.begin(),s.tasks.end(),[&](const auto& c){return c.projectId==row.id;});
        const auto& binding=row.originalSiteBinding;
        if(found==s.tasks.end() || !seen.insert(row.id).second || row.name!=found->title ||
           !binding || binding->accountUsername!=found->account || binding->taskId!=found->task ||
           binding->workspaceRegistered!=true)return false;
    }
    return true;
}

struct Work {
    DurableIntakeReceipt receipt{};
    std::optional<OrdinaryStageRequest> request;
    bool boardReadBack{},reviewChanged{},payloadVerified{};
    std::size_t materialCount{};
    // Hold actual registered target through board validation and completion
    // delivery; do not retain a default-stream lease in the UI indefinitely.
    std::shared_ptr<VerifiedOrdinaryWord> heldPayload;
    // Keep the actual verified sibling payloads too, until the exact board
    // snapshot and the GUI ACK are accepted. No material-only inferred list.
    std::vector<RetainedOrdinaryMaterial> heldSiblings;
    std::unique_ptr<ProjectStore> verifiedBoard;
    // Worker owns this FULLMUTEX/no-wait connection until finished, then
    // hands it exclusively to GUI. No active txn/statement across handoff.
    std::unique_ptr<Db> ackDb;
    std::optional<std::int64_t> ackVersion;
};
void readBoard(Work& result,const fs::path& root,const AnonymousDropScope& s,const AnonymousIntakeChoice& selected,
               std::stop_token stop,bool requireCompleteBoard,const std::shared_ptr<OrdinalRiskCache>& memo)
{
    if(!result.request || (result.receipt.state!=DurableIntakeState::committed &&
        result.receipt.state!=DurableIntakeState::replayed_receipt))return;
    {
        // Metadata receipt alone is NOT proof of current physical delivery
        // material. Retain and hash the actual original copied target before
        // displaying/acknowledging it; the helper does no SQL writes.
        Db db(root,true);
        if(stop.stop_requested()||!db.marker(root,s))return;
        auto lease=retainAnonymousWordReceiptPayload(db.db,selected,*result.request,result.receipt,stop,&result.heldSiblings);
        if(!lease)return;
        result.heldPayload=std::make_shared<VerifiedOrdinaryWord>(std::move(*lease));
    }
    const auto proof=result.heldPayload->fingerprint();
    if(!proof)return;
    result.payloadVerified=result.heldPayload->matches(*proof) &&
        retainedOrdinaryMaterialsMatch(result.heldSiblings);
    if(!result.payloadVerified || stop.stop_requested())return;
    // Start the SAME dedicated observer before constructing the whole board
    // snapshot. A disjoint receipt may commit/ACK while this read is paused.
    // Capturing the token after the private copy would bless that stale board.
    auto ack=std::make_unique<Db>(root,true,true);
    if(!ack->db||!ack->marker(root,s))return;
    const auto before=dataVersion(ack->db);
    if(!before)return;
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
    if(requireCompleteBoard)anonymousWordBoardTestBeforeSnapshot(selected.projectId);
#endif
    const PacketViews packet(s);
    auto board=requireCompleteBoard?readAnonymousWordBoardSnapshot(root,s,stop):
        std::make_unique<ProjectStore>(root/"fixture.sqlite");
    if(!board)return;
    const auto route=routeSource(root,s,result.request->source,[&](auto names,FileIntakeNameMode mode){
        return board->projectFileIntakeReview(packet.scope,s.tasks.front().sessionGeneration,packet.observed,
                                             names,packet.fullBindings,memo.get(),mode);
    });
    if(!route||route->projection.ordinalNeedsProof||route->fenceKey!=result.request->reviewFenceKey)return;
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
    if(requireCompleteBoard && !board->verifiesAnonymousWordReceipt(
        selected,*result.request,result.receipt,*proof,result.heldSiblings))return;
#else
    if(requireCompleteBoard)return; // no same-board fixture hook in old independent target
#endif
    const auto rows=board->listProjects({},std::nullopt,false,std::nullopt,&packet.scope);
    const auto found=std::find_if(rows.projects.begin(),rows.projects.end(),[&](const auto& p){
        return p.id==selected.projectId && p.status==Status::ready;
    });
    if(found==rows.projects.end())return;
    const auto materials=board->listRegisteredMaterials(selected.projectId);
    result.materialCount=materials.files.size();
    // Every registered ordinary row is in the exact verified receipt/anchor
    // set. The board may display the full list, not simply its newest row.
    auto exactMaterialCount=[&](std::string_view filename,std::int64_t bytes){
        return std::count_if(materials.files.begin(),materials.files.end(),[&](const auto& f){
            return !f.zipArchive && f.filename==filename && f.bytes==bytes;
        })==1;
    };
    result.boardReadBack=!materials.incomplete && !materials.unavailable &&
        materials.files.size()==1+result.heldSiblings.size() &&
        exactMaterialCount(utf8(result.request->source.filename()),result.request->bytes) &&
        std::all_of(result.heldSiblings.begin(),result.heldSiblings.end(),[&](const auto& sibling){
            return exactMaterialCount(utf8(sibling.path.filename()),sibling.proof.bytes);
        });
    result.payloadVerified=result.heldPayload->matches(*proof) &&
        retainedOrdinaryMaterialsMatch(result.heldSiblings);
    result.boardReadBack=result.boardReadBack && result.payloadVerified && !stop.stop_requested();
    if(!result.boardReadBack)return;
    // Reconfirm current live receipt and exact review proof on the observer
    // opened BEFORE taking the private board snapshot. The same token brackets
    // the whole board copy, readback lookup transaction and later GUI ACK.
    // An intervening disjoint DB commit fails here before adopting a stale
    // board (do NOT hide a newer already acknowledged board).
    if(dataVersion(ack->db)!=before||!ack->marker(root,s)){
        result.boardReadBack=false;return;
    }
    const auto actual=lookupAnonymousRegisteredWord(ack->db,selected,*result.request,
        reviewCheck(root,s,result.request->source,memo),&*proof,result.heldSiblings);
    const auto after=dataVersion(ack->db);
    if(!before||after!=before||!sqlite3_get_autocommit(ack->db)||actual.connectionMustClose||
       actual.state!=DurableIntakeState::replayed_receipt||actual.kind!=result.receipt.kind||
       actual.workFileId!=result.receipt.workFileId||actual.intakeEventId!=result.receipt.intakeEventId||
       !result.heldPayload->matches(*proof)||!retainedOrdinaryMaterialsMatch(result.heldSiblings)||stop.stop_requested()) {
        result.boardReadBack=false;return;
    }
    result.ackVersion=after;
    result.ackDb=std::move(ack);
    result.verifiedBoard=std::move(board);
}

Work receive(const fs::path& root,const AnonymousDropScope& s,const fs::path& src,
             const AnonymousIntakeChoice& selected,const Review& approved,const std::string& op,std::stop_token stop,bool requireCompleteBoard) {
    Work result;
    try {
        const auto memo=std::make_shared<OrdinalRiskCache>();
        const auto fresh=review(root,s,src,stop,requireCompleteBoard,memo.get());
        if(stop.stop_requested())return result;
        if(!sameReview(approved,fresh) || !std::any_of(fresh.candidates.begin(),fresh.candidates.end(),
            [&](const auto& c){return sameChoice(c,selected);})) {
            result.reviewChanged=true; return result;
        }
        OrdinaryStageRequest req{fresh.actualSource,root/"work"/("WB-"+std::to_string(selected.projectId)),
                                 approved.source->bytes,approved.source->sha256,op,approved.source,approved.fenceKey};
        {
            Db db(root,true);
            if(!db.marker(root,s)||stop.stop_requested())return result;
            result.request=req;
            result.receipt=intakeAnonymousRegisteredWord(db.db,selected,req,stop,reviewCheck(root,s,req.source,memo));
        }
#ifdef WORKBOX_ANON_QT_DROP_TEST
        // Failure injection: actual durable commit succeeded, presentation
        // readback unavailable. Never manufacture a receipt for this test.
        if(result.receipt.state==DurableIntakeState::committed && anonymousQtDropTestLoseReadback())
            return result;
#endif
        readBoard(result,root,s,selected,stop,requireCompleteBoard,memo);
    } catch(...) {}
    return result;
}
Work queryExisting(const fs::path& root,const AnonymousDropWorkers::Pending& old,
                   const fs::path& source,const Review& approved,std::stop_token stop,bool requireCompleteBoard)
{
    Work result;result.request=old.request;
    try {
        if(stop.stop_requested())return result;
        const auto memo=std::make_shared<OrdinalRiskCache>();
        const auto fresh=review(root,old.scope,source,stop,requireCompleteBoard,memo.get());
        if(stop.stop_requested())return result;
        if(fresh.actualSource!=old.request.source || approved.source!=old.request.approvedSource ||
           approved.fenceKey!=old.request.reviewFenceKey || !sameReview(approved,fresh)) {
            result.reviewChanged=true;return result;
        }
        {
            Db db(root,true);
            if(stop.stop_requested()||!db.marker(root,old.scope))return result;
            result.receipt=lookupAnonymousRegisteredWord(db.db,old.selected,old.request,reviewCheck(root,old.scope,old.request.source,memo));
        }
        readBoard(result,root,old.scope,old.selected,stop,requireCompleteBoard,memo);
    } catch(...) {}
    return result;
}
}

bool sameAnonymousDropScope(const AnonymousDropScope& a,const AnonymousDropScope& b){return samePacket(a,b);}
bool validAnonymousDropScope(const AnonymousDropScope& s){return validPacket(s);}
bool validAnonymousWordFixture(const fs::path& root,const AnonymousDropScope& s) try {
    const Db db(root,false);return db.marker(root,s);
} catch(...) {return false;}
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
std::function<bool()> beginAnonymousWordBoardObservation(
    const fs::path& root,const AnonymousDropScope& scope) try {
    auto observer=std::make_shared<Db>(root,false,true); // read-only; no busy wait
    if(!observer->db||!observer->marker(root,scope))return {};
    const auto before=dataVersion(observer->db);
    if(!before)return {};
    auto check=[observer,root,scope,before]() noexcept {
        try {
            return sqlite3_get_autocommit(observer->db)&&
                dataVersion(observer->db)==before&&observer->marker(root,scope)&&
                dataVersion(observer->db)==before;
        }catch(...){return false;}
    };
    if(!check())return {};
    return check;
} catch(...) {return {};}
#endif
std::unique_ptr<ProjectStore> readAnonymousWordBoardSnapshot(
    const fs::path& root,const AnonymousDropScope& s,std::stop_token stop) try {
    if(stop.stop_requested()||!validAnonymousWordFixture(root,s))return {};
    auto snapshot=std::make_unique<ProjectStore>(root/"fixture.sqlite");
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
    anonymousWordBoardTestSnapshotRead(stop);
#endif
    if(stop.stop_requested()||!completeBoardSnapshot(*snapshot,s)||
       !validAnonymousWordFixture(root,s)||stop.stop_requested())return {};
    return snapshot;
} catch(...) {return {};}

AnonymousDropWorkers::~AnonymousDropWorkers(){drain();}
bool AnonymousDropWorkers::hasActive(std::int64_t projectId) const noexcept {
    return projectId>0 && std::any_of(active_.begin(),active_.end(),[&](const auto& x){return x.projectId==projectId;});
}
QThread* AnonymousDropWorkers::create(std::function<void()> work,std::shared_ptr<std::stop_source> stop,std::int64_t projectId)
{
    if(draining_ || hasActive(projectId))return nullptr;
    auto* thread=QThread::create(std::move(work));
    thread->setParent(&owner_);
    active_.push_back({thread,std::move(stop),projectId});
    QObject::connect(thread,&QThread::finished,&owner_,[this,thread]{
        std::erase_if(active_,[thread](const auto& item){return item.thread==thread;});
        thread->deleteLater();
    },Qt::QueuedConnection);
    return thread;
}
void AnonymousDropWorkers::remember(Pending p)
{
    if(p.receipt.state==DurableIntakeState::refused)return;
    std::lock_guard lock(mutex_);
    auto match=std::find_if(unresolved_.begin(),unresolved_.end(),[&](const auto& old){
        return old.request.operationId==p.request.operationId;
    });
    if(match==unresolved_.end())unresolved_.push_back(std::move(p));
    else *match=std::move(p);
}
std::optional<AnonymousDropWorkers::Pending> AnonymousDropWorkers::pendingFor(std::int64_t id) const
{
    std::lock_guard lock(mutex_);
    auto match=std::find_if(unresolved_.begin(),unresolved_.end(),[&](const auto& p){return p.selected.projectId==id;});
    return match==unresolved_.end()?std::nullopt:std::optional<Pending>{*match};
}
void AnonymousDropWorkers::acknowledge(std::string_view op)
{
    std::lock_guard lock(mutex_);
    std::erase_if(unresolved_,[&](const auto& p){return p.request.operationId==op;});
}
void AnonymousDropWorkers::drain()
{
    if(draining_)return;
    draining_=true;
    // Only host shutdown calls this, never worker cancellation or widget dtor.
    for(const auto& item:active_)item.stop->request_stop();
    for(const auto& item:active_)item.thread->wait();
    // All background results now live in unresolved_ or durable journal.
    // Finish queued owner cleanup after joining; QWidget observers may be gone.
    QCoreApplication::sendPostedEvents(&owner_,QEvent::MetaCall);
    active_.clear();
}

AnonymousWordDropWidget::AnonymousWordDropWidget(fs::path root,ScopeProvider provider,AnonymousDropWorkers& workers,
    QWidget* parent,BoardAdopter boardAdopter,BoardInvalidator boardInvalidator)
    : QWidget(parent),root_(std::move(root)),provider_(std::move(provider)),boardAdopter_(std::move(boardAdopter)),
      boardInvalidator_(std::move(boardInvalidator)),workers_(workers) {
    root_.make_preferred();
    setAcceptDrops(true);
    auto* layout=new QVBoxLayout(this);
    layout->addWidget(new QLabel(QStringLiteral("拖入一份 Word 或匿名单 Word 文件夹，确认所属项目"),this));
    status_=new QLabel(this); status_->setObjectName("intakeStatus"); status_->setWordWrap(true);
    status_->setTextFormat(Qt::PlainText);
    layout->addWidget(status_);
    candidateList_=new QListWidget(this);candidateList_->setObjectName("intakeCandidates");
    candidateList_->setSelectionMode(QAbstractItemView::SingleSelection);
    layout->addWidget(candidateList_);
    auto* actions=new QHBoxLayout;
    confirm_=new QPushButton(QStringLiteral("确认收件"),this);confirm_->setObjectName("intakeConfirm");
    cancel_=new QPushButton(QStringLiteral("取消"),this);cancel_->setObjectName("intakeCancel");
    actions->addWidget(confirm_);actions->addWidget(cancel_);layout->addLayout(actions);
    connect(confirm_,&QPushButton::clicked,this,[this]{selectCurrent();});
    connect(cancel_,&QPushButton::clicked,this,[this]{cancel();});
    connect(candidateList_,&QListWidget::currentRowChanged,this,[this](int row){
        confirm_->setEnabled(phase_==AnonymousDropPhase::choosing && row>=0);
    });
    setPhase(AnonymousDropPhase::idle,QStringLiteral("等待拖入本地 Word 文件"));
}
AnonymousWordDropWidget::~AnonymousWordDropWidget() { if(stop_)stop_->request_stop(); }

bool AnonymousWordDropWidget::busy() const noexcept {
    return phase_==AnonymousDropPhase::reviewing || phase_==AnonymousDropPhase::choosing || phase_==AnonymousDropPhase::writing;
}
void AnonymousWordDropWidget::setPhase(AnonymousDropPhase p,const QString& text) {
    phase_=p; status_->setText(text);
    if(p!=AnonymousDropPhase::choosing)candidateList_->clear();
    candidateList_->setEnabled(p==AnonymousDropPhase::choosing);
    confirm_->setEnabled(p==AnonymousDropPhase::choosing && candidateList_->currentRow()>=0);
    cancel_->setEnabled(busy());
}
std::optional<AnonymousDropScope> AnonymousWordDropWidget::currentScope() const try {
    if(!provider_)return std::nullopt;
    auto s=provider_(); if(!s||!validPacket(*s))return std::nullopt;
    return s;
} catch(...) { return std::nullopt; }

std::optional<fs::path> AnonymousWordDropWidget::sourceForMime(const QMimeData* mime,Qt::DropActions actions) const {
    if (!mime || !(actions&Qt::CopyAction) || !mime->hasUrls()) return std::nullopt;
    const auto urls=mime->urls();
    if(urls.size()!=1)return std::nullopt;
    return sourceForUrl(urls.front(),true);
}
std::optional<fs::path> AnonymousWordDropWidget::sourceForUrl(const QUrl& url,bool allowFolder) const {
    if(!url.isLocalFile() || !url.host().isEmpty() || url.hasQuery() || url.hasFragment())return std::nullopt;
    fs::path p(url.toLocalFile().toStdWString());p.make_preferred();
    if(!plainLocal(p))return std::nullopt;
    // Only the dedicated anonymous folder source. No synchronous directory
    // enumeration here; the worker proves type, member set and identities.
    if(allowFolder&&p.parent_path()==root_/"incoming-folders")return p;
    if(
       (p.parent_path()!=root_/"incoming" && p.parent_path()!=root_/"incoming-redrop" &&
        p.parent_path()!=root_/"incoming-conflict") ||
       p.filename().native().starts_with(L"~$") ||
       QString::fromStdWString(p.extension().wstring()).compare(QStringLiteral(".docx"),Qt::CaseInsensitive)!=0)
        return std::nullopt;
    return p;
}
bool AnonymousWordDropWidget::acceptsDrop(const QMimeData* mime,Qt::DropActions actions) const {
    return !busy() && currentScope().has_value() && sourceForMime(mime,actions).has_value();
}
void AnonymousWordDropWidget::dragEnterEvent(QDragEnterEvent* event) {
    if(acceptsDrop(event->mimeData(),event->possibleActions())) {
        event->setDropAction(Qt::CopyAction);event->accept();
    } else event->ignore();
}
void AnonymousWordDropWidget::dropEvent(QDropEvent* event) {receiveDrop(*event);}
void AnonymousWordDropWidget::receiveDrop(QDropEvent& incoming) {
    auto* event=&incoming;
    if (busy()) { event->ignore(); return; }
    const auto src=sourceForMime(event->mimeData(),event->possibleActions()); const auto s=currentScope();
    if (!src || !s) {
        visibleReceipt_.reset();approvedSource_.reset();approvedReviewFence_.clear();proposedScope_.reset();candidates_.clear();
        event->ignore();setPhase(AnonymousDropPhase::refused,QStringLiteral("未收件：仅支持当前范围的单份本地 Word 或匿名单文件夹"));
        return;
    }
    event->setDropAction(Qt::CopyAction);event->accept();
    beginReview(*src,*s);
}
bool AnonymousWordDropWidget::reviewChosenFile(const QUrl& url,const AnonymousDropScope& opened) {
    const auto scope=currentScope();
    if(busy() || !scope || !samePacket(opened,*scope))return false;
    const auto source=sourceForUrl(url);
    if(!source) {
        visibleReceipt_.reset();approvedSource_.reset();approvedReviewFence_.clear();proposedScope_.reset();candidates_.clear();
        setPhase(AnonymousDropPhase::refused,QStringLiteral("未收件：仅支持当前范围的单份本地 Word"));
        return false;
    }
    beginReview(*source,*scope);
    return true;
}
void AnonymousWordDropWidget::beginReview(const fs::path& source,const AnonymousDropScope& scope) {
    visibleReceipt_.reset();approvedSource_.reset();approvedReviewFence_.clear();approvedSourcePath_.clear();
    source_=source;proposedScope_=scope;candidates_.clear();candidateList_->clear();
    const auto stop=std::make_shared<std::stop_source>();stop_=stop;
    auto result=std::make_shared<Review>();
    const bool requireCompleteBoard=static_cast<bool>(boardAdopter_);
    auto* thread=workers_.create([root=root_,scope,source,stop,result,requireCompleteBoard]{
        try{*result=review(root,scope,source,stop->get_token(),requireCompleteBoard);}catch(...){}
    },stop);
    if(!thread){stop_.reset();setPhase(AnonymousDropPhase::refused,QStringLiteral("后台任务不可用"));return;}
    connect(thread,&QThread::finished,this,[this,result,scope,stop]{
        stop_.reset();
        if(stop->stop_requested()){setPhase(AnonymousDropPhase::cancelled,QStringLiteral("已取消，未收件"));return;}
        const auto now=currentScope();
        if(now && samePacket(*now,scope) && result->ordinalNeedsProof) {
            setPhase(AnonymousDropPhase::refused,
                QStringLiteral("未收件：项目名前的编号待核对，请确认原站项目或别名后重试"));
            return;
        }
        if(!now || !samePacket(*now,scope) || !result->valid || result->candidates.empty()) {
            const bool folder=source_.parent_path()==root_/"incoming-folders";
            setPhase(AnonymousDropPhase::refused,folder?
                QStringLiteral("未收件：仅支持含一份普通 Word 的平面文件夹，且目录与文件归属必须一致"):
                QStringLiteral("没有可确认的当前项目，请刷新任务后再试"));return;
        }
        candidates_=result->candidates;
        approvedSource_=result->source;approvedAmbiguous_=result->ambiguous;approvedReviewFence_=result->fenceKey;
        approvedSourcePath_=result->actualSource;
        candidateList_->clear();
        for(const auto& c:candidates_) candidateList_->addItem(
            QString::fromUtf8(c.title.c_str())+QStringLiteral("  [项目 %1]").arg(c.projectId));
        if(result->ambiguous || candidates_.size()!=1) candidateList_->setCurrentRow(-1);
        else candidateList_->setCurrentRow(0);
        setPhase(AnonymousDropPhase::choosing,source_.parent_path()==root_/"incoming-folders"?
            QStringLiteral("文件夹仅含一份 Word：%1，请明确选择所属项目")
                .arg(QString::fromStdWString(result->actualSource.filename().wstring())):result->ambiguous?
            QStringLiteral("有歧义，请明确选择项目"):QStringLiteral("请确认所属已有项目"));
    },Qt::QueuedConnection);
    setPhase(AnonymousDropPhase::reviewing,QStringLiteral("正在核对所属项目"));
    thread->start();
}
void AnonymousWordDropWidget::selectCurrent() {
    if(phase_!=AnonymousDropPhase::choosing)return;
    const auto row=candidateList_->currentRow();
    if(row<0 || static_cast<std::size_t>(row)>=candidates_.size())return;
    const auto now=currentScope();
    if(!now || !proposedScope_ || !samePacket(*now,*proposedScope_)) {
        setPhase(AnonymousDropPhase::refused,QStringLiteral("登录或任务范围已变化，未收件"));return;
    }
    const auto choice=candidates_[row]; const auto source=source_;
    if(!approvedSource_||approvedSourcePath_.empty()) {setPhase(AnonymousDropPhase::refused,QStringLiteral("源文件未核验，请重新拖放"));return;}
    if(approvedReviewFence_.empty()){setPhase(AnonymousDropPhase::refused,QStringLiteral("未核验收件范围"));return;}
    const Review approval{true,approvedAmbiguous_,candidates_,approvedSource_,false,approvedReviewFence_,approvedSourcePath_};
    if(workers_.hasActive(choice.projectId)) {
        setPhase(AnonymousDropPhase::pending,QStringLiteral("此项目仍有后台工作，未重复提交"));return;
    }
    const auto old=workers_.pendingFor(choice.projectId);
    if(old && (!sameChoice(old->selected,choice) || !samePacket(old->scope,*now))) {
        setPhase(AnonymousDropPhase::pending,QStringLiteral("此项目有旧范围的待核对收件，请先恢复；未重复提交"));return;
    }
    if(old && (old->request.source!=approval.actualSource || old->request.approvedSource!=approval.source ||
               old->request.reviewFenceKey!=approval.fenceKey)) {
        setPhase(AnonymousDropPhase::pending,QStringLiteral("本次拖入的文件与待核对原请求不同，未接收新文件"));return;
    }
    // Never mint a new opId for an unresolved project in this host lifetime.
    // Only the same original request evidence asks for its old durable receipt.
    const bool checking=old.has_value();
    const auto op=checking?old->request.operationId:utf8(QUuid::createUuid().toString(QUuid::Id128).toLower());
    auto stop=std::make_shared<std::stop_source>();stop_=stop;
    auto result=std::make_shared<Work>();
    auto* owner=&workers_;
    const bool requireCompleteBoard=static_cast<bool>(boardAdopter_);
    auto* thread=workers_.create([root=root_,scope=*now,source,choice,approval,op,stop,result,old,owner,requireCompleteBoard]{
        try{
            *result=old?queryExisting(root,*old,source,approval,stop->get_token(),requireCompleteBoard):
                receive(root,scope,source,choice,approval,op,stop->get_token(),requireCompleteBoard);
            if(result->request && result->receipt.state!=DurableIntakeState::refused)
                owner->remember({scope,choice,*result->request,result->receipt});
        }catch(...){}
    },stop,choice.projectId);
    if(!thread){stop_.reset();setPhase(AnonymousDropPhase::refused,QStringLiteral("后台任务不可用"));return;}
    auto deliver=[this,result,scope=*now,choice,stop,op,checking]{
        stop_.reset(); visibleReceipt_.reset();
        const auto now=currentScope();
        if(!now || !samePacket(*now,scope)) {
            setPhase(AnonymousDropPhase::pending,QStringLiteral("任务范围已变化，请刷新核对收件结果"));return;
        }
        const auto& r=result->receipt;
        if((r.state==DurableIntakeState::committed || r.state==DurableIntakeState::replayed_receipt) &&
            result->boardReadBack && r.kind!=IntakeReceiptKind::none) {
            // A completed worker result may wait in the GUI event queue
            // while another controller ACKs a disjoint project. Refuse the
            // old result BEFORE adoption; its invalidator must not clear
            // a newer already-authorized visible board.
            const auto* observer=result->ackDb.get();
            if(!observer||!observer->db||!result->ackVersion||
               !sqlite3_get_autocommit(observer->db)||
               dataVersion(observer->db)!=result->ackVersion) {
                setPhase(AnonymousDropPhase::pending,QStringLiteral("收件已登记，当前视图有更新；请核对原回执，勿重复提交"));return;
            }
            // A registered receipt is not enough for a real-board success.
            // The adopter receives the exact already-validated worker snapshot,
            // on the GUI thread, with the target lease still held. No new
            // database copy/hash or file writes on the GUI thread.
            if(boardAdopter_) {
                try {
                    const auto proof=result->heldPayload?result->heldPayload->fingerprint():std::nullopt;
                    if(!result->verifiedBoard || !result->request || !proof ||
                       !result->heldPayload->matches(*proof) || !retainedOrdinaryMaterialsMatch(result->heldSiblings) ||
                       !boardAdopter_(scope,choice,*result->request,r,std::move(*result->verifiedBoard),
                                      *result->heldPayload,*proof,result->heldSiblings) ||
                       !result->heldPayload->matches(*proof) || !retainedOrdinaryMaterialsMatch(result->heldSiblings)) {
                        if(boardInvalidator_)boardInvalidator_(scope,false);
                        setPhase(AnonymousDropPhase::pending,QStringLiteral("收件已登记，原看板尚未核对；请勿重复提交"));return;
                    }
                } catch(...) {
                    if(boardInvalidator_) {try{boardInvalidator_(scope,false);}catch(...){}}
                    setPhase(AnonymousDropPhase::pending,QStringLiteral("收件已登记，原看板尚未核对；请勿重复提交"));return;
                }
            }
            const auto after=currentScope();
            if(!after||!samePacket(*after,scope)){
                if(boardInvalidator_) {try{boardInvalidator_(scope,false);}catch(...){}}
                setPhase(AnonymousDropPhase::pending,QStringLiteral("任务范围已变化，请刷新核对收件结果"));return;
            }
            // Rendered snapshot is not yet acknowledged. A second connection
            // may have committed another task/alias mutation during modelReset.
            // Try a short no-wait writer fence on the same worker-validated
            // connection; data_version changes for commits on other connections.
            // No full DB copy/hash, worker join, or UI/modal callback while held.
            const auto prior=workers_.pendingFor(choice.projectId);
            bool acknowledged=false,released=false;
            auto* ack=result->ackDb?result->ackDb->db:nullptr;
            if(ack&&result->ackVersion&&prior&&result->request&&samePacket(prior->scope,scope)&&
               sameChoice(prior->selected,choice)&&prior->request.operationId==op&&
               prior->request.source==result->request->source&&prior->request.directory==result->request->directory&&
               prior->request.bytes==result->request->bytes&&prior->request.sha256==result->request->sha256&&
               prior->request.approvedSource==result->request->approvedSource&&
               prior->request.reviewFenceKey==result->request->reviewFenceKey&&
               prior->receipt.kind==r.kind&&prior->receipt.state==r.state&&!prior->receipt.connectionMustClose&&
               prior->receipt.workFileId==r.workFileId&&prior->receipt.intakeEventId==r.intakeEventId&&
               sqlite3_get_autocommit(ack)&&sqlite3_exec(ack,"BEGIN IMMEDIATE",nullptr,nullptr,nullptr)==SQLITE_OK) {
                try {
                    const auto proof=result->heldPayload?result->heldPayload->fingerprint():std::nullopt;
                    const auto live=currentScope();
                    if(dataVersion(ack)==result->ackVersion&&result->ackDb->marker(root_,scope)&&
                       live&&samePacket(*live,scope)&&proof&&result->heldPayload->matches(*proof)&&
                       retainedOrdinaryMaterialsMatch(result->heldSiblings)) {
                        // Linearization point. Only private in-memory ACK, no Qt
                        // status signals and no writes to the source/fixture DB.
                        visibleReceipt_=r;
                        workers_.acknowledge(op);
                        acknowledged=true;
                    }
                }catch(...){}
                released=sqlite3_exec(ack,"ROLLBACK",nullptr,nullptr,nullptr)==SQLITE_OK&&
                         sqlite3_get_autocommit(ack);
            }
            // Discard the connection even if the read-only lock release failed.
            // If the provisional ACK happened but release is uncertain, restore
            // exact pending evidence before any user-visible success.
            result->ackDb.reset();result->ackVersion.reset();
            if(!acknowledged||!released) {
                visibleReceipt_.reset();
                if(acknowledged&&prior)workers_.remember(*prior);
                if(boardInvalidator_){try{boardInvalidator_(scope,true);}catch(...){}}
                setPhase(AnonymousDropPhase::pending,QStringLiteral("收件已登记，确认时范围或数据库已变化，请核对原回执，勿重复提交"));
                return;
            }
            const auto kind=checking?QStringLiteral("原收件回执已核对"):
                (r.kind==IntakeReceiptKind::duplicate?QStringLiteral("重复材料已识别"):QStringLiteral("收件成功"));
            setPhase(AnonymousDropPhase::completed,kind+QStringLiteral(" · 待交付 · 材料 %1 · 文件 %2 · 收件记录 %3")
                .arg(result->materialCount).arg(r.workFileId).arg(r.intakeEventId));
        } else if(result->reviewChanged) {
            setPhase(checking?AnonymousDropPhase::pending:AnonymousDropPhase::refused,
                checking?QStringLiteral("本次文件证据已变化，未接收新文件，原回执仍待核对"):
                         QStringLiteral("源文件或候选项目已变化，请重新拖放确认"));
        } else if((r.state==DurableIntakeState::committed || r.state==DurableIntakeState::replayed_receipt) &&
                  !result->payloadVerified) {
            setPhase(AnonymousDropPhase::pending,QStringLiteral("登记回执存在，但本地材料字节待核对，请处理；未重复提交"));
        } else if(checking || r.state==DurableIntakeState::pending || r.state==DurableIntakeState::committed ||
                  r.state==DurableIntakeState::replayed_receipt) {
            setPhase(AnonymousDropPhase::pending,QStringLiteral("收件结果待核对，请勿重复提交"));
        } else {
            setPhase(stop->stop_requested()?AnonymousDropPhase::cancelled:AnonymousDropPhase::refused,
                     QStringLiteral("未确认收件"));
        }
    };
    connect(thread,&QThread::finished,this,[this,choice,deliver=std::move(deliver)]() mutable {
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
        // Native test holds an already delivered finished signal before the
        // controller's GUI callback; another real controller can ACK first.
        if(anonymousWordBoardTestHoldGuiReceipt(choice.projectId,this,deliver))return;
#endif
        deliver();
    },Qt::QueuedConnection);
    setPhase(AnonymousDropPhase::writing,checking?QStringLiteral("正在核对原收件，不重复提交"):
            QStringLiteral("后台收件中，可继续操作界面"));
    thread->start();
}
void AnonymousWordDropWidget::refreshTrustedScope()
{
    const auto now=currentScope();
    if(!proposedScope_ || (now && samePacket(*now,*proposedScope_)))return;
    visibleReceipt_.reset();candidates_.clear();candidateList_->clear();approvedSource_.reset();approvedReviewFence_.clear();
    if(phase_==AnonymousDropPhase::reviewing || phase_==AnonymousDropPhase::writing) {
        if(stop_)stop_->request_stop();
        cancel_->setEnabled(false);
        status_->setText(QStringLiteral("任务范围已变化，等待后台实际结果"));
    } else {
        proposedScope_.reset();
        setPhase(AnonymousDropPhase::refused,QStringLiteral("任务范围已变化，请重新选择"));
    }
}
void AnonymousWordDropWidget::cancel() {
    if(phase_==AnonymousDropPhase::choosing) {
        candidates_.clear();candidateList_->clear();proposedScope_.reset();
        setPhase(AnonymousDropPhase::cancelled,QStringLiteral("已取消选择，未收件"));
    } else if(stop_) {
        stop_->request_stop();cancel_->setEnabled(false);status_->setText(QStringLiteral("正在取消，等待后台结果"));
    }
}
} // namespace workbox::prototype
