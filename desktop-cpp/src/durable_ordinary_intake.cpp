#include "durable_ordinary_intake.hpp"

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <winsqlite/winsqlite3.h>
#else
#include <sqlite3.h>
#endif
#include <algorithm>
#include <charconv>
#include <vector>
#include <initializer_list>
#include <map>
#include <stdexcept>
#include <string_view>
#include <utility>

namespace workbox::prototype {
namespace {
namespace fs = std::filesystem;
using State = DurableIntakeState;

std::string utf8(const fs::path& path)
{
    const auto s = path.u8string();
    return {reinterpret_cast<const char*>(s.data()), s.size()};
}
fs::path fromUtf8(std::string_view s)
{
    auto path = fs::u8path(s.begin(), s.end());
    path.make_preferred();
    return path;
}
void require(bool ok) { if (!ok) throw std::runtime_error("intake fixture SQL contract"); }
void execute(sqlite3* db, const char* sql)
{
    require(sqlite3_exec(db, sql, nullptr, nullptr, nullptr) == SQLITE_OK);
}
class Query {
public:
    Query(sqlite3* db, const char* sql) {
        const auto rc = sqlite3_prepare_v2(db, sql, -1, &stmt_, nullptr);
        if (rc != SQLITE_OK) { sqlite3_finalize(stmt_); stmt_ = nullptr; require(false); }
    }
    ~Query() { sqlite3_finalize(stmt_); }
    Query(const Query&) = delete;
    Query& operator=(const Query&) = delete;
    template<class... T> Query& bind(const T&... values) {
        int i=1; (bindOne(i++, values), ...); return *this;
    }
    bool row() {
        const int rc=sqlite3_step(stmt_);
        require(rc == SQLITE_ROW || rc == SQLITE_DONE); return rc == SQLITE_ROW;
    }
    void done() { require(!row()); }
    std::string text(int c) const {
        const auto* p=sqlite3_column_text(stmt_, c);
        require(p != nullptr);
        return {reinterpret_cast<const char*>(p), static_cast<std::size_t>(sqlite3_column_bytes(stmt_, c))};
    }
    std::int64_t number(int c) const {
        require(sqlite3_column_type(stmt_, c) == SQLITE_INTEGER);
        return sqlite3_column_int64(stmt_, c);
    }
private:
    void bindOne(int n, std::string_view value) {
        require(value.size() < 1024 * 1024);
        require(sqlite3_bind_text(stmt_, n, value.data(), static_cast<int>(value.size()), SQLITE_TRANSIENT) == SQLITE_OK);
    }
    void bindOne(int n, std::int64_t value) { require(sqlite3_bind_int64(stmt_, n, value) == SQLITE_OK); }
    sqlite3_stmt* stmt_{};
};
class Transaction {
public:
    explicit Transaction(sqlite3* db, bool writer = true): db_(db) {
        require(sqlite3_get_autocommit(db_));
        execute(db_, writer ? "BEGIN IMMEDIATE" : "BEGIN");
    }
    ~Transaction() { if (!sqlite3_get_autocommit(db_)) sqlite3_exec(db_, "ROLLBACK", nullptr, nullptr, nullptr); }
    void commit() { execute(db_, "COMMIT"); }
    Transaction(const Transaction&) = delete;
    Transaction& operator=(const Transaction&) = delete;
private:
    sqlite3* db_;
};

bool lowerHex(const std::string& s, std::size_t length)
{
    return s.size() == length && std::all_of(s.begin(), s.end(), [](char c) {
        return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
    });
}

bool suitable(const AnonymousIntakeChoice& c, const OrdinaryStageRequest& r)
{
    auto ext=utf8(r.source.extension());
    for (auto& x:ext) if (x>='A' && x<='Z') x+= 'a'-'A';
    return c.projectId>0 && c.sessionGeneration>0 && c.observationSerial>0 &&
        c.remoteRound==1 && c.localRound==1 && !c.account.empty() && !c.task.empty() &&
        !c.title.empty() && !c.revision.empty() && r.bytes>0 && ext==".docx" &&
        lowerHex(r.sha256,64) && lowerHex(r.operationId,32) &&
        (!r.approvedSource || (r.approvedSource->bytes==r.bytes && r.approvedSource->sha256==r.sha256)) &&
        (r.reviewFenceKey.empty()||lowerHex(r.reviewFenceKey,64)) &&
        r.operationId != std::string(32,'0') &&
        r.source.is_absolute() && r.directory.is_absolute() &&
        r.source==r.source.lexically_normal() && r.directory==r.directory.lexically_normal();
}
bool enabledDb(sqlite3* db)
{
    if (!db || !sqlite3_get_autocommit(db) || sqlite3_db_readonly(db,"main")!=0) return false;
    Query fk(db,"PRAGMA foreign_keys"), sync(db,"PRAGMA synchronous"), journal(db,"PRAGMA journal_mode"),
          version(db,"PRAGMA user_version");
    if (!version.row() || version.number(0)!=1 || !fk.row() || fk.number(0)!=1 || !sync.row() || sync.number(0)<2 || !journal.row()) return false;
    const auto mode=journal.text(0);
    Query databases(db,"PRAGMA database_list");
    if (!databases.row() || databases.text(1)!="main" || databases.row()) return false;
    return mode=="delete" || mode=="truncate" || mode=="persist" || mode=="wal";
}

struct Paths {
    std::string source,workspace,final,stage,filename,key;
};

std::string encode(std::initializer_list<std::string_view> fields)
{
    // Length-delimited UTF-8 or ASCII; unlike delimiter join it cannot alias.
    std::string s;
    for (const auto v:fields) { s+=std::to_string(v.size()); s+=':'; s+=v; }
    return s;
}
std::string identityKey(const OrdinaryFileIdentity&);
Paths paths(const AnonymousIntakeChoice& c, const OrdinaryStageRequest& r)
{
    Paths p{utf8(r.source),utf8(r.directory),utf8(r.directory/r.source.filename()),
            utf8(r.directory/fromUtf8("~$workbox-intake-"+r.operationId+".partial")),utf8(r.source.filename()),{}};
    p.key=encode({r.operationId,std::to_string(c.projectId),c.account,c.task,c.title,c.revision,
                  std::to_string(c.sessionGeneration),std::to_string(c.observationSerial),
                  std::to_string(c.remoteRound),std::to_string(c.localRound),
                  p.source,p.workspace,p.final,p.stage,std::to_string(r.bytes),r.sha256});
    if(r.approvedSource) p.key+=encode({"approved-source-v2",identityKey(r.approvedSource->identity),
                                      std::to_string(r.approvedSource->mtimeNs),identityKey(r.approvedSource->directoryIdentity)});
    if(!r.reviewFenceKey.empty())p.key+=encode({"file-picker-fence-v1",r.reviewFenceKey});
    return p;
}
std::string identityKey(const OrdinaryFileIdentity& id)
{
    std::string s=std::to_string(id.volumeSerial)+":";
    constexpr std::string_view digits="0123456789abcdef";
    for (auto b:id.fileId) { s+=digits[b>>4]; s+=digits[b&15]; }
    return s;
}
std::string evidenceKey(const OrdinaryStageIntent& i)
{
    return encode({i.operationId,utf8(i.sourcePath),utf8(i.stagedPath),utf8(i.finalPath),
                   identityKey(i.sourceIdentity),identityKey(i.directoryIdentity),identityKey(i.payloadIdentity),
                   std::to_string(i.verifiedBytes),i.verifiedSha256,std::to_string(i.mtimeNs)});
}

// The marker is a fixture-only authorization gate, not a production ACL.
// Refuse other DBs even if they happen to have compatible business tables.
// Root and exact workspace registration must match inside each write transaction.
// Scope/registration facts shared by the writer's existing real-path
// gate and the anonymous test-only readback of a private SQLite copy.
// No snapshot source can authorize intakeImpl or any mutation.
bool registeredFixtureFacts(sqlite3* db,const AnonymousIntakeChoice& c,const OrdinaryStageRequest& r,
    const Paths& p,const fs::path& root)
{
    if (!root.is_absolute() || root!=root.lexically_normal() ||
        !utf8(root.filename()).starts_with("cpp-intake-fixture-") ||
        r.directory!=root/"work"/fromUtf8("WB-"+std::to_string(c.projectId))) return false;
    const auto parent=r.source.parent_path();
    const bool ordinary=parent==root/"incoming"||parent==root/"incoming-redrop"||parent==root/"incoming-conflict";
    if(!ordinary){
        // Only a separately provisioned fixture folder, and only after the
        // same checked review callback/fingerprint as the ordinary GUI route.
        // No nested/raw explicitly-selected legacy intake bypass.
        if(parent.parent_path()!=root/"incoming-folders"||!r.approvedSource||r.reviewFenceKey.empty()||
           r.bytes>20LL*1024*1024*1024||
           utf8(parent.filename())!=c.title||utf8(r.source.stem())!=c.title)return false;
        const auto member=inspectSingleFolderWord(parent);
        if(!member||member->path!=r.source||member->directoryIdentity!=r.approvedSource->directoryIdentity)return false;
    }
    // Anonymous fixture registers only real, disjoint sibling project directories.
    // Reject aliases and any differently rooted registration, not just the selected row.
    {
        Query rows(db,"SELECT project_id,path,group_path FROM project_workspaces");
        while (rows.row()) {
            const auto id=rows.number(0);
            const auto dir=fromUtf8(rows.text(1));
            if (id<1 || dir!=root/"work"/fromUtf8("WB-"+std::to_string(id)) ||
                fromUtf8(rows.text(2))!=root/"work") return false;
#ifdef _WIN32
            const auto attrs=GetFileAttributesW(dir.c_str());
            if (attrs==INVALID_FILE_ATTRIBUTES || !(attrs&FILE_ATTRIBUTE_DIRECTORY) ||
                (attrs&FILE_ATTRIBUTE_REPARSE_POINT)) return false;
#else
            return false; // ordinary backend is not implemented here
#endif
        }
    }
    // First-copy, round 1 only. No history/release/recovery/alias-family state.
    Query q(db,R"sql(
SELECT 1 FROM projects p
JOIN project_workspaces w ON w.project_id=p.id AND w.batch_id=p.batch_id
JOIN original_site_active_projects o ON o.active_project_id=p.id AND o.project_id=p.id
WHERE p.id=? AND p.name=? COLLATE BINARY AND w.path=? COLLATE BINARY AND w.group_path=? COLLATE BINARY
  AND o.account_username=? COLLATE BINARY AND o.task_id=? COLLATE BINARY AND o.title=p.name COLLATE BINARY
  AND o.revision=? COLLATE BINARY AND o.round=? AND o.return_revision='' AND o.website_completed_revision=''
  AND o.available=1 AND o.stage IN('待制作','进行中')
  AND p.status IN('待开发','开发中','待交付') AND p.delivered_at IS NULL AND p.delivered_zip_id IS NULL
  AND NOT EXISTS(SELECT 1 FROM project_details WHERE project_id=p.id AND archived_at IS NOT NULL)
  AND NOT EXISTS(SELECT 1 FROM project_deletions WHERE project_id=p.id)
  AND NOT EXISTS(SELECT 1 FROM project_change_blocks WHERE project_id=p.id)
  AND NOT EXISTS(SELECT 1 FROM project_canonical WHERE canonical_id=p.id AND project_id!=p.id)
  AND NOT EXISTS(SELECT 1 FROM original_site_reworks WHERE old_id=p.id OR new_id=p.id)
  AND NOT EXISTS(SELECT 1 FROM original_site_bindings b WHERE b.task_id=o.task_id AND b.available=1 AND b.project_id!=p.id)
  AND NOT EXISTS(SELECT 1 FROM delivery_events WHERE project_id=p.id)
  AND NOT EXISTS(SELECT 1 FROM original_site_deliveries WHERE project_id=p.id)
  AND NOT EXISTS(SELECT 1 FROM zip_project_links WHERE project_id=p.id)
  AND NOT EXISTS(SELECT 1 FROM document_version_commits WHERE project_id=p.id)
  AND NOT EXISTS(SELECT 1 FROM document_history_roots)
  AND NOT EXISTS(SELECT 1 FROM workflow_archive_roots)
  AND NOT EXISTS(SELECT 1 FROM workflow_settings WHERE key='working_copy_release_enabled' AND value!='false')
)sql");
    return q.bind(c.projectId,c.title,p.workspace,utf8(root/"work"),c.account,c.task,c.revision,c.remoteRound).row();
}
bool fresh(sqlite3* db, const AnonymousIntakeChoice& c, const OrdinaryStageRequest& r, const Paths& p)
{
    if (sqlite3_get_autocommit(db)) return false;
    fs::path root;
    {
        Query q(db, R"sql(SELECT root FROM wb_cpp_intake_fixture_scope
            WHERE singleton=1 AND kind='anonymous-copy-redrop-v2' AND account=? COLLATE BINARY
              AND generation=? AND serial=? AND complete=1)sql");
        if (!q.bind(c.account,c.sessionGeneration,c.observationSerial).row()) return false;
        root=fromUtf8(q.text(0));
    }
    const char* dbPath=sqlite3_db_filename(db,"main");
    if (!dbPath || fromUtf8(dbPath)!=root/"fixture.sqlite")return false;
    return registeredFixtureFacts(db,c,r,p,root);
}
constexpr auto basis="explicit existing project (anonymous native fixture)";

// The native material list itself has a 128-row display/verification bound.
// This anonymous slice never silently drops a row beyond that bound. It does
// not impose a two-file limit; full Python unbounded history remains separate.
constexpr std::size_t maximumVisibleOrdinaryFiles=128;
struct CopiedAnchor {
    std::int64_t fileId{},mtimeNs{},bytes{};
    std::string anchorOp, originalEvidence, directoryId, payloadId, finalPath, filename, sha256;
    bool operator==(const CopiedAnchor&) const = default;
};
struct Slot : CopiedAnchor {
    bool duplicate{};
    std::vector<CopiedAnchor> siblings;
    bool operator==(const Slot&) const = default;
};

// Decode only the immutable copied evidence representation already emitted by
// the first-copy backend. Length-prefixing avoids ambiguity from NTFS paths,
// titles or identity delimiters. Unrecognized evidence is NOT deduplication proof.
std::optional<std::vector<std::string_view>> decodeFields(std::string_view key,std::size_t count)
{
    std::vector<std::string_view> fields;
    while (!key.empty() && fields.size()<count) {
        const auto colon=key.find(':');
        if (colon==key.npos || !colon || colon>12) return std::nullopt;
        std::size_t n{};
        const auto result=std::from_chars(key.data(),key.data()+colon,n);
        if (result.ec!=std::errc{} || result.ptr!=key.data()+colon || n>key.size()-colon-1) return std::nullopt;
        key.remove_prefix(colon+1);
        fields.push_back(key.substr(0,n));
        key.remove_prefix(n);
    }
    if (!key.empty() || fields.size()!=count) return std::nullopt;
    return fields;
}

bool recordedIdentity(std::string_view key)
{
    const auto colon=key.find(':');
    if(colon==key.npos || colon==0 || key.size()-colon!=33)return false;
    std::uint64_t volume{};
    const auto result=std::from_chars(key.data(),key.data()+colon,volume);
    return result.ec==std::errc{} && result.ptr==key.data()+colon &&
        lowerHex(std::string(key.substr(colon+1)),32);
}
std::optional<CopiedAnchor> selectCopiedAnchor(sqlite3* db,const AnonymousIntakeChoice& c,
    const fs::path& directory,const std::string& workspace,std::int64_t id,const std::string& final,
    const std::string& filename,const std::string& sha,std::int64_t bytes)
{
    const auto part=fromUtf8(filename);
    auto ext=utf8(part.extension());
    for(auto& ch:ext)if(ch>='A'&&ch<='Z')ch+='a'-'A';
    if(id<=0 || filename.empty() || part!=part.filename() || part=="." || part==".." ||
       filename.starts_with("~$") || ext!=".docx" || bytes<=0 || !lowerHex(sha,64) ||
       final!=utf8(directory/part))return std::nullopt;
    Query pathCount(db,"SELECT count(*) FROM work_files WHERE path=? COLLATE NOCASE");
    if(!pathCount.bind(final).row() || pathCount.number(0)!=1)return std::nullopt;
    Query q(db,R"sql(
SELECT w.id,o.op_id,o.evidence,w.mtime_ns,o.source_path,o.stage_path
FROM work_files w
JOIN wb_cpp_ordinary_intake_ops o ON o.file_id=w.id AND o.kind='copied' AND o.phase='committed'
JOIN file_intake_events e ON e.id=o.event_id AND e.work_file_id=w.id AND e.status='copied'
WHERE w.id=? AND w.project_id=? AND w.path=? COLLATE BINARY AND w.filename=? COLLATE BINARY
  AND w.sha256=? COLLATE BINARY AND w.size=?
  AND o.project_id=w.project_id AND o.anchor_op_id='' AND o.workspace=? COLLATE BINARY
  AND o.source_path=w.source_path COLLATE BINARY AND o.final_path=w.path COLLATE BINARY
  AND o.sha256=w.sha256 COLLATE BINARY AND o.bytes=w.size AND o.mtime_ns=w.mtime_ns
  AND o.account=? COLLATE BINARY AND o.task=? COLLATE BINARY AND o.title=? COLLATE BINARY
  AND o.revision=? COLLATE BINARY AND o.remote_round=? AND o.local_round=?
  AND e.project_id=w.project_id AND e.project_name=o.title COLLATE BINARY
  AND e.source_path=w.source_path COLLATE BINARY AND e.target_path=w.path COLLATE BINARY
  AND e.filename=w.filename COLLATE BINARY AND e.sha256=w.sha256 COLLATE BINARY
  AND e.manual=1 AND e.basis=? AND e.candidate_ids=('['||o.project_id||']')
  AND NOT EXISTS(SELECT 1 FROM work_file_supersessions WHERE old_file_id=w.id)
)sql");
    if (!q.bind(id,c.projectId,final,filename,sha,bytes,workspace,c.account,c.task,c.title,
                c.revision,c.remoteRound,c.localRound,basis).row()) return std::nullopt;
    const auto fileId=q.number(0),mtime=q.number(3);
    const auto op=q.text(1),encoding=q.text(2),src=q.text(4),stage=q.text(5);
    if (fileId!=id || !lowerHex(op,32) || q.row()) return std::nullopt;
    const auto fields=decodeFields(encoding,10);
    if (!fields || (*fields)[0]!=op || (*fields)[1]!=src || (*fields)[2]!=stage ||
        (*fields)[3]!=final || !recordedIdentity((*fields)[4]) || !recordedIdentity((*fields)[5]) ||
        !recordedIdentity((*fields)[6]) || (*fields)[7]!=std::to_string(bytes) || (*fields)[8]!=sha ||
        (*fields)[9]!=std::to_string(mtime) || utf8(fromUtf8(src).filename())!=filename ||
        stage!=utf8(directory/fromUtf8("~$workbox-intake-"+op+".partial"))) return std::nullopt;
    return CopiedAnchor{fileId,mtime,bytes,op,encoding,std::string((*fields)[5]),std::string((*fields)[6]),
                        final,filename,sha};
}
#ifdef _WIN32
// SQLite NOCASE is ASCII-only; NTFS path spelling can additionally differ by
// Unicode ordinal case. The old path-count guard stays, and this metadata-only
// check rejects collisions in that broader *native* spelling domain. It never
// opens a foreign registered path or grants permission from it.
bool nativePathCardinality(sqlite3* db,const Paths& paths,const Slot& slot)
{
    const auto ordinalLess=[](const std::wstring& a,const std::wstring& b){
        require(a.size()<32767 && b.size()<32767);
        const auto result=CompareStringOrdinal(a.data(),static_cast<int>(a.size()),
                                               b.data(),static_cast<int>(b.size()),TRUE);
        require(result!=0);
        return result==CSTR_LESS_THAN;
    };
    auto spelling=[](std::string_view text){
        auto p=fromUtf8(text).lexically_normal();
        p.make_preferred();
        auto native=p.native();
        // Also block a registered device-prefix spelling of the same local
        // path. It is never an allowed source or target in the actual backend.
        if(native.starts_with(L"\\\\?\\") && native.size()>6 &&
           native[5]==L':' && native[6]==L'\\')native.erase(0,4);
        return native;
    };
    struct Count{int expected{},seen{};};
    std::map<std::wstring,Count,decltype(ordinalLess)> targets(ordinalLess);
    targets.emplace(spelling(paths.final),Count{slot.duplicate?1:0,0});
    for(const auto& sibling:slot.siblings)
        if(!targets.emplace(spelling(sibling.finalPath),Count{1,0}).second)return false;
    Query rows(db,"SELECT path FROM work_files");
    while(rows.row()){
        const auto path=spelling(rows.text(0));
        const auto found=targets.find(path);
        if(found!=targets.end() && ++found->second.seen>found->second.expected)return false;
    }
    return std::all_of(targets.begin(),targets.end(),[](const auto& item){return item.second.expected==item.second.seen;});
}
#endif
std::optional<Slot> selectSlot(sqlite3* db,const AnonymousIntakeChoice& c,const OrdinaryStageRequest& r,const Paths& p)
{
    // A path collision is not a project collision. Every existing row in
    // the chosen project must independently prove its copied anchor, scope,
    // exact workspace and receipt; never hide an ambiguous/unproven row.
    Query rows(db,"SELECT id,path,filename,sha256,size FROM work_files WHERE project_id=? ORDER BY id");
    Query target(db,"SELECT count(*) FROM work_files WHERE path=? COLLATE NOCASE");
    if(!target.bind(p.final).row())return std::nullopt;
    const auto targetCount=target.number(0);
    if(targetCount<0 || targetCount>1)return std::nullopt;
    Slot slot;
    std::size_t count=0;
    std::vector<std::string> payloads;
    std::string directory;
    rows.bind(c.projectId);
    while(rows.row()){
        if(++count>maximumVisibleOrdinaryFiles)return std::nullopt;
        const auto anchor=selectCopiedAnchor(db,c,r.directory,p.workspace,rows.number(0),rows.text(1),
                                             rows.text(2),rows.text(3),rows.number(4));
        if(!anchor || (!directory.empty() && directory!=anchor->directoryId) ||
           std::find(payloads.begin(),payloads.end(),anchor->payloadId)!=payloads.end())return std::nullopt;
        directory=anchor->directoryId;payloads.push_back(anchor->payloadId);
        if(anchor->finalPath==p.final){
            if(slot.duplicate || targetCount!=1 || anchor->filename!=p.filename ||
               anchor->sha256!=r.sha256 || anchor->bytes!=r.bytes)return std::nullopt;
            static_cast<CopiedAnchor&>(slot)=*anchor;
            slot.duplicate=true;
        }else slot.siblings.push_back(*anchor);
    }
    // A case-insensitive match to another path/project, or an over-limit
    // new row, is not a deduplication proof and cannot authorize copying.
    if((targetCount!=0)!=slot.duplicate || (!slot.duplicate && count==maximumVisibleOrdinaryFiles))
        return std::nullopt;
#ifdef _WIN32
    if(!nativePathCardinality(db,p,slot))return std::nullopt;
#endif
    return slot;
}

bool anchorMatches(const CopiedAnchor& anchor,const OrdinarySourceFingerprint& proof)
{
    return proof.bytes==anchor.bytes && proof.sha256==anchor.sha256 && proof.mtimeNs==anchor.mtimeNs &&
        identityKey(proof.identity)==anchor.payloadId && identityKey(proof.directoryIdentity)==anchor.directoryId;
}
std::optional<std::vector<RetainedOrdinaryMaterial>> retainSiblings(const Slot& slot,std::stop_token stop)
{
    std::vector<RetainedOrdinaryMaterial> held;
    held.reserve(slot.siblings.size());
    for(const auto& anchor:slot.siblings){
        if(stop.stop_requested())return std::nullopt;
        auto path=fromUtf8(anchor.finalPath);
        VerifiedOrdinaryWord lease;
        if(!lease.retain(path,stop))return std::nullopt;
        const auto proof=lease.fingerprint();
        if(!proof || !anchorMatches(anchor,*proof) || !lease.matches(*proof))return std::nullopt;
        held.push_back({anchor.fileId,std::move(path),*proof,std::move(lease)});
    }
    return held;
}
bool siblingsMatch(const Slot& slot,std::span<const RetainedOrdinaryMaterial> held)
{
    if(slot.siblings.size()!=held.size())return false;
    for(std::size_t i=0;i<held.size();++i){
        const auto& anchor=slot.siblings[i];
        const auto& material=held[i];
        if(anchor.fileId!=material.workFileId || anchor.finalPath!=utf8(material.path) ||
           !anchorMatches(anchor,material.proof) || !material.matches())return false;
    }
    return true;
}
bool hasUnresolved(sqlite3* db,std::int64_t project)
{
    Query q(db,"SELECT 1 FROM wb_cpp_ordinary_intake_ops WHERE project_id=? AND phase!='committed'");
    return q.bind(project).row();
}

std::string pairEvidenceKey(const OrdinaryPairEvidence& e,const OrdinaryStageRequest& r,const Slot& slot)
{
    return encode({"duplicate",r.operationId,slot.anchorOp,utf8(e.sourcePath),utf8(e.targetPath),
                   identityKey(e.sourceIdentity),identityKey(e.directoryIdentity),identityKey(e.targetIdentity),
                   std::to_string(e.verifiedBytes),e.verifiedSha256,std::to_string(e.sourceMtimeNs),std::to_string(e.targetMtimeNs)});
}

enum class Existing { none, samePending, sameCommitted, mismatch };
Existing existing(sqlite3* db, const AnonymousIntakeChoice& c,const OrdinaryStageRequest& r,const Paths& p)
{
    Query q(db,R"sql(SELECT request_key,phase,project_id,account,generation,serial,task,title,revision,
              remote_round,local_round,source_path,workspace,final_path,stage_path,bytes,sha256
        FROM wb_cpp_ordinary_intake_ops WHERE op_id=?)sql");
    if (!q.bind(r.operationId).row()) return Existing::none;
    if (q.text(0)!=p.key || q.number(2)!=c.projectId || q.text(3)!=c.account ||
        q.number(4)!=c.sessionGeneration || q.number(5)!=c.observationSerial || q.text(6)!=c.task ||
        q.text(7)!=c.title || q.text(8)!=c.revision || q.number(9)!=c.remoteRound ||
        q.number(10)!=c.localRound || q.text(11)!=p.source || q.text(12)!=p.workspace ||
        q.text(13)!=p.final || q.text(14)!=p.stage || q.number(15)!=r.bytes || q.text(16)!=r.sha256)
        return Existing::mismatch;
    return q.text(1)=="committed" ? Existing::sameCommitted : Existing::samePending;
}
DurableIntakeReceipt readReceipt(sqlite3* db,const AnonymousIntakeChoice& c,const OrdinaryStageRequest& r,const Paths& p,State state)
{
    if (existing(db,c,r,p)!=Existing::sameCommitted) return {State::pending,0,0};
    const auto slot=selectSlot(db,c,r,p);
    if (!slot || !slot->duplicate) return {State::pending,0,0};
    Query q(db,R"sql(
SELECT w.id,e.id,o.kind,o.anchor_op_id FROM wb_cpp_ordinary_intake_ops o
JOIN work_files w ON w.id=o.file_id
JOIN file_intake_events e ON e.id=o.event_id AND e.work_file_id=w.id
JOIN projects project ON project.id=o.project_id AND project.status='待交付'
      AND project.delivered_at IS NULL AND project.delivered_zip_id IS NULL
WHERE o.op_id=? AND o.phase='committed' AND o.request_key=? AND o.evidence IS NOT NULL
  AND w.project_id=o.project_id AND (o.kind='duplicate' OR w.source_path=o.source_path COLLATE BINARY)
  AND w.path=o.final_path COLLATE BINARY
  AND w.filename=? COLLATE BINARY AND w.size=o.bytes AND w.sha256=o.sha256 AND w.mtime_ns=o.mtime_ns
  AND e.status=o.kind AND e.project_id=o.project_id AND e.project_name=o.title COLLATE BINARY
  AND e.source_path=o.source_path COLLATE BINARY AND e.target_path=o.final_path COLLATE BINARY
  AND e.filename=w.filename COLLATE BINARY AND e.sha256=o.sha256 AND e.manual=1 AND e.basis=?
  AND e.candidate_ids=('['||o.project_id||']')
  AND NOT EXISTS(SELECT 1 FROM work_file_supersessions WHERE old_file_id=w.id)
)sql");
    if (!q.bind(r.operationId,p.key,p.filename,basis).row()) return {State::pending,0,0};
    const auto file=q.number(0), event=q.number(1);
    const auto kind=q.text(2),anchor=q.text(3);
    if (file<=0 || file!=slot->fileId || event<=0 || q.row()) return {State::pending,0,0};
    if (kind=="copied" && anchor.empty() && slot->anchorOp==r.operationId)
        return {state,file,event,false,IntakeReceiptKind::copied};
    if (kind=="duplicate" && anchor==slot->anchorOp && anchor!=r.operationId)
        return {state,file,event,false,IntakeReceiptKind::duplicate};
    return {State::pending,0,0};
}
}

bool retainedOrdinaryMaterialsMatch(std::span<const RetainedOrdinaryMaterial> held) noexcept
{
    return std::all_of(held.begin(),held.end(),[](const auto& material){return material.matches();});
}

namespace {
DurableIntakeReceipt intakeImpl(
    sqlite3* db,const AnonymousIntakeChoice& choice,const OrdinaryStageRequest& input,std::stop_token stop,
    const AnonymousFileReviewCheck& checkedReview)
{
    OrdinaryStageRequest r=input; r.source.make_preferred(); r.directory.make_preferred();
    bool possibleReservation=false;
    try {
        if (!suitable(choice,r) || !enabledDb(db) || stop.stop_requested()) return {};
        if(static_cast<bool>(checkedReview)!=!r.reviewFenceKey.empty())return {};
        const auto p=paths(choice,r);
        const auto freshForReview=[&]{
            return fresh(db,choice,r,p)&&(!checkedReview||checkedReview(db,choice,r));
        };
        OrdinaryFileStage stage;
        OrdinaryExistingPair pair;
        Slot selected;
        {
            Transaction tx(db);
            if (!freshForReview()) return {};
            const auto seen=existing(db,choice,r,p);
            if (seen==Existing::mismatch) return {};
            if (seen==Existing::samePending) return {State::pending,0,0};
            if (seen==Existing::sameCommitted) {
                possibleReservation=true;
                return readReceipt(db,choice,r,p,State::replayed_receipt);
            }
            if(hasUnresolved(db,choice.projectId))return {State::pending,0,0};
            const auto candidate=selectSlot(db,choice,r,p);
            if (!candidate) return {}; // same name different bytes or ambiguous/unproven history
            selected=*candidate;
            Query insert(db,R"sql(
INSERT INTO wb_cpp_ordinary_intake_ops(op_id,project_id,request_key,account,generation,serial,
    task,title,revision,remote_round,local_round,source_path,workspace,final_path,stage_path,bytes,sha256,
    kind,anchor_op_id,phase)
VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'reserved')
)sql");
            insert.bind(r.operationId,choice.projectId,p.key,choice.account,choice.sessionGeneration,
                choice.observationSerial,choice.task,choice.title,choice.revision,choice.remoteRound,choice.localRound,
                p.source,p.workspace,p.final,p.stage,r.bytes,r.sha256,
                selected.duplicate?"duplicate":"copied",selected.anchorOp).done();
            possibleReservation=true; // even failed COMMIT is not proof of no durable row
            tx.commit();
        }
        const auto pending=DurableIntakeReceipt{State::pending,0,0};
        // The reserved per-project intent remains exclusive while all previously
        // copied siblings are hashed, with no SQLite writer held. If one is
        // missing, tampered, replaced or ambiguously registered, retain the
        // reservation for reconciliation instead of publishing another material.
        if(!sqlite3_get_autocommit(db)||stop.stop_requested())return pending;
        auto heldSiblings=retainSiblings(selected,stop);
        if(!heldSiblings || !siblingsMatch(selected,*heldSiblings))return pending;
        auto requestMatches=[&](const OrdinaryStageRequest& staged) {
            return staged.source==r.source && staged.directory==r.directory &&
                staged.operationId==r.operationId && staged.bytes==r.bytes && staged.sha256==r.sha256 &&
                staged.approvedSource==r.approvedSource&&staged.reviewFenceKey==r.reviewFenceKey;
        };
        auto current=[&](const char* phase) {
            if (!freshForReview() || existing(db,choice,r,p)!=Existing::samePending ||
                selectSlot(db,choice,r,p)!=selected || !siblingsMatch(selected,*heldSiblings)) return false;
            Query q(db,"SELECT 1 FROM wb_cpp_ordinary_intake_ops WHERE op_id=? AND request_key=? AND phase=? AND kind=? AND anchor_op_id=?");
            return q.bind(r.operationId,p.key,phase,selected.duplicate?"duplicate":"copied",selected.anchorOp).row();
        };
        bool preparing=true;
        auto guard=[&](const OrdinaryStageRequest& staged) {
            if (!requestMatches(staged)) return false;
            if (preparing) {
                // Before opening/copying the source, spend only a short read
                // snapshot on authority. End it (no SQLite transaction/lock)
                // before returning to OrdinaryFileStage's read/hash/write loop.
                if (!sqlite3_get_autocommit(db)) return false;
                Transaction snapshot(db,false);
                const bool allowed=current("reserved") && !stop.stop_requested();
                snapshot.commit();
                return allowed && sqlite3_get_autocommit(db)!=0;
            }
            // The same callback is called later by publish while the caller
            // holds BEGIN IMMEDIATE. It must never gain permission if called
            // outside the final transaction.
            return !sqlite3_get_autocommit(db) && current("prepared");
        };

        // The durable reservation serializes this project, not the DB.
        // Both paths perform actual hashing outside SQLite transactions.
        std::optional<OrdinaryStageIntent> intent;
        std::optional<OrdinaryPairEvidence> pairProof;
        std::string verifiedEvidence;
        std::int64_t mtimeNs{};
        if (!sqlite3_get_autocommit(db) || stop.stop_requested()) return pending;
        if (selected.duplicate) {
            if (pair.retain(r,guard,stop)!=OrdinaryStageResult::ready) return pending;
            pairProof=pair.evidence();
            if (!pairProof || utf8(pairProof->sourcePath)!=p.source || utf8(pairProof->targetPath)!=p.final ||
                pairProof->verifiedBytes!=r.bytes || pairProof->verifiedSha256!=r.sha256 ||
                identityKey(pairProof->directoryIdentity)!=selected.directoryId ||
                identityKey(pairProof->targetIdentity)!=selected.payloadId ||
                pairProof->targetMtimeNs!=selected.mtimeNs) return pending;
            // No staged/new work file: this op owns held duplicate evidence only.
            verifiedEvidence=pairEvidenceKey(*pairProof,r,selected);
            mtimeNs=pairProof->targetMtimeNs;
        } else {
            if (stage.prepare(r,guard,stop)!=OrdinaryStageResult::ready) return pending;
            intent=stage.intent();
            if (!intent || intent->operationId!=r.operationId || utf8(intent->stagedPath)!=p.stage ||
                utf8(intent->sourcePath)!=p.source || utf8(intent->finalPath)!=p.final ||
                intent->verifiedBytes!=r.bytes || intent->verifiedSha256!=r.sha256 ||
                (!selected.siblings.empty()&&identityKey(intent->directoryIdentity)!=selected.siblings.front().directoryId)) return pending;
            verifiedEvidence=evidenceKey(*intent);
            mtimeNs=intent->mtimeNs;
        }
        if (!sqlite3_get_autocommit(db)) return pending;
        {
            Transaction tx(db);
            // Authority, scope and registration may have changed during copy.
            // Never promote a former snapshot's stage after such a change.
            if (stop.stop_requested() || !current("reserved")) return pending;
            Query record(db,R"sql(
UPDATE wb_cpp_ordinary_intake_ops SET phase='prepared',evidence=?,mtime_ns=?
 WHERE op_id=? AND request_key=? AND phase='reserved'
)sql");
            record.bind(verifiedEvidence,mtimeNs,r.operationId,p.key).done();
            require(sqlite3_changes(db)==1);
            tx.commit();
        }
        preparing=false;
        {
            Transaction tx(db);
            if (stop.stop_requested() || !guard(r)) return pending;
            {
                Query proof(db,R"sql(SELECT 1 FROM wb_cpp_ordinary_intake_ops
                    WHERE op_id=? AND request_key=? AND phase='prepared' AND evidence=? AND mtime_ns=?)sql");
                if (!proof.bind(r.operationId,p.key,verifiedEvidence,mtimeNs).row()) return pending;
            }
            std::int64_t fileId=selected.fileId;
            if (selected.duplicate) {
                // No rename, overwrite, work_files insert, or workfile metadata
                // mutation. The new real intake log is the new op's receipt.
                if (!pairProof || !pair.matches(*pairProof) || stop.stop_requested()) return pending;
            } else {
                if (stage.publish(stop)!=OrdinaryStageResult::published) return pending;
                // Successful rename is the cancellation boundary for first-copy.
                if (!freshForReview()) return pending;
                Query file(db,R"sql(
INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns) VALUES(?,?,?,?,?,?,?)
)sql");
                file.bind(choice.projectId,p.source,p.final,p.filename,r.bytes,r.sha256,mtimeNs).done();
                fileId=sqlite3_last_insert_rowid(db);
            }
            if (!freshForReview()) return pending;
            Query event(db,R"sql(
INSERT INTO file_intake_events(status,source_path,filename,target_path,project_id,project_name,
    basis,candidate_ids,manual,message,sha256,work_file_id)
VALUES(?,?,?,?,?,?,?,?,1,'',?,?)
)sql");
            event.bind(selected.duplicate?"duplicate":"copied",p.source,p.filename,p.final,choice.projectId,choice.title,basis,
                "["+std::to_string(choice.projectId)+"]",r.sha256,fileId).done();
            const auto eventId=sqlite3_last_insert_rowid(db);
            Query update(db,R"sql(
UPDATE projects SET status='待交付',delivered_at=NULL,delivered_zip_id=NULL,
   updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
 WHERE id=? AND (status!='待交付' OR delivered_at IS NOT NULL OR delivered_zip_id IS NOT NULL)
)sql");
            update.bind(choice.projectId).done();
            Query commitReceipt(db,R"sql(
UPDATE wb_cpp_ordinary_intake_ops SET phase='committed',file_id=?,event_id=?
 WHERE op_id=? AND request_key=? AND phase='prepared' AND evidence=?
)sql");
            commitReceipt.bind(fileId,eventId,r.operationId,p.key,verifiedEvidence).done();
            require(sqlite3_changes(db)==1);
            const auto heldVerified=[&] {
                if(!siblingsMatch(selected,*heldSiblings))return false;
                if (selected.duplicate) return pairProof && pair.matches(*pairProof) && !stop.stop_requested();
                return intent && stage.recheckPublishedIntent(*intent)==OrdinaryStageResult::published;
            };
            const auto completeAnchors=[&] {
                const auto now=selectSlot(db,choice,r,p);
                return now && now->duplicate && now->fileId==fileId && now->siblings==selected.siblings &&
                    (selected.duplicate ? static_cast<const CopiedAnchor&>(*now)==static_cast<const CopiedAnchor&>(selected)
                                        : now->anchorOp==r.operationId && now->originalEvidence==verifiedEvidence);
            };
            if (!freshForReview() || !heldVerified() || !completeAnchors()) return pending;
            // Triggers can silently suppress/alter an INSERT or status UPDATE.
            // Validate exact metadata plus pending status before committing all rows.
            const auto checked=readReceipt(db,choice,r,p,State::committed);
            if (checked.state!=State::committed || checked.workFileId!=fileId ||
                checked.intakeEventId!=eventId || checked.kind!=(selected.duplicate?IntakeReceiptKind::duplicate:IntakeReceiptKind::copied))
                return pending;
            // One last held-handle ADS/identity/mtime check immediately before commit.
            if (!freshForReview() || !heldVerified() || !completeAnchors()) return pending;
            tx.commit();
        }
        // Fresh readback of exactly one matching committed file and log receipt.
        // Holds stage's published handle through this boundary.
        {
            Transaction readback(db,false);
            if (!freshForReview() || !siblingsMatch(selected,*heldSiblings)) return pending;
            const auto now=selectSlot(db,choice,r,p);
            const auto receipt=readReceipt(db,choice,r,p,State::committed);
            if(!now || !now->duplicate || now->siblings!=selected.siblings ||
               (selected.duplicate ? static_cast<const CopiedAnchor&>(*now)!=static_cast<const CopiedAnchor&>(selected)
                                   : now->anchorOp!=r.operationId || now->originalEvidence!=verifiedEvidence) ||
               !siblingsMatch(selected,*heldSiblings) ||
               (selected.duplicate ? !pairProof||!pair.matches(*pairProof)
                   : !intent||stage.recheckPublishedIntent(*intent)!=OrdinaryStageResult::published))return pending;
            readback.commit();
            return receipt;
        }
    } catch (...) {
        // Stage RAII only abandons provable own hidden stage, never a published
        // payload. Reserved/prepared rows are deliberately retained and block
        // automatic retries; this is detection, not crash-recovery completion.
        return {possibleReservation?State::pending:State::refused,0,0};
    }
} // intakeImpl
} // namespace

DurableIntakeReceipt intakeAnonymousRegisteredWord(
    sqlite3* db,const AnonymousIntakeChoice& choice,const OrdinaryStageRequest& r,std::stop_token stop,
    const AnonymousFileReviewCheck& checkedReview)
{
    if (!db || !sqlite3_get_autocommit(db)) return {};
    // Autocommit alone does not prove a caller has no implicit read lock.
    // Never step/reset/finalize another caller's live statement.
    for (auto* q=sqlite3_next_stmt(db,nullptr);q;q=sqlite3_next_stmt(db,q))
        if (sqlite3_stmt_busy(q)) return {};
    auto receipt=intakeImpl(db,choice,r,stop,checkedReview);
    // The scoped transaction destructors attempted rollback on every refusal.
    // A failed rollback must never allow this connection to continue normal work.
    if (!sqlite3_get_autocommit(db)) return {State::pending,0,0,true};
    return receipt;
}

DurableIntakeReceipt lookupAnonymousRegisteredWord(
    sqlite3* db,const AnonymousIntakeChoice& choice,const OrdinaryStageRequest& input,
    const AnonymousFileReviewCheck& checkedReview,const OrdinarySourceFingerprint* targetProof,
    std::span<const RetainedOrdinaryMaterial> siblings)
{
    if(!db || !sqlite3_get_autocommit(db) || (!targetProof&&!siblings.empty())) return {};
    for(auto* q=sqlite3_next_stmt(db,nullptr);q;q=sqlite3_next_stmt(db,q))
        if(sqlite3_stmt_busy(q)) return {};
    try {
        OrdinaryStageRequest r=input; r.source.make_preferred(); r.directory.make_preferred();
        if(!suitable(choice,r)||!enabledDb(db)||static_cast<bool>(checkedReview)!=!r.reviewFenceKey.empty())return {};
        const auto p=paths(choice,r);
        DurableIntakeReceipt receipt;
        {
            Transaction snapshot(db,false);
            if(fresh(db,choice,r,p)&&(!checkedReview||checkedReview(db,choice,r))) {
                const auto stored=existing(db,choice,r,p);
                if(stored==Existing::samePending)receipt={State::pending,0,0};
                else if(stored==Existing::sameCommitted){
                    receipt=readReceipt(db,choice,r,p,State::replayed_receipt);
                    if(targetProof){
                        const auto slot=selectSlot(db,choice,r,p);
                        if(!slot||!slot->duplicate||hasUnresolved(db,choice.projectId)||
                           !anchorMatches(*slot,*targetProof)||!siblingsMatch(*slot,siblings))
                            receipt={State::pending,0,0};
                    }
                }
            }
            snapshot.commit();
        }
        return receipt;
    } catch(...) {
        return {State::pending,0,0,!sqlite3_get_autocommit(db)};
    }
}

std::optional<VerifiedOrdinaryWord> retainAnonymousWordReceiptPayload(
    sqlite3* db,const AnonymousIntakeChoice& choice,const OrdinaryStageRequest& input,
    const DurableIntakeReceipt& expected,std::stop_token stop,std::vector<RetainedOrdinaryMaterial>* siblings)
{
    if(siblings)siblings->clear();
    if(!db || !sqlite3_get_autocommit(db) || stop.stop_requested())return std::nullopt;
    for(auto* q=sqlite3_next_stmt(db,nullptr);q;q=sqlite3_next_stmt(db,q))
        if(sqlite3_stmt_busy(q))return std::nullopt;
    try {
        OrdinaryStageRequest r=input;r.source.make_preferred();r.directory.make_preferred();
        if(!suitable(choice,r)||!enabledDb(db)||
           (expected.state!=State::committed && expected.state!=State::replayed_receipt))return std::nullopt;
        const auto p=paths(choice,r);
        auto inspect=[&]()->std::optional<Slot>{
            if(!fresh(db,choice,r,p)||hasUnresolved(db,choice.projectId))return std::nullopt;
            const auto actual=readReceipt(db,choice,r,p,State::replayed_receipt);
            if(actual.state!=State::replayed_receipt || actual.workFileId!=expected.workFileId ||
                actual.intakeEventId!=expected.intakeEventId || actual.kind!=expected.kind)return std::nullopt;
            return selectSlot(db,choice,r,p);
        };
        std::optional<Slot> prior;
        {
            Transaction snapshot(db,false);
            prior=inspect();
            snapshot.commit();
        }
        if(!prior || !prior->duplicate || (!siblings&&!prior->siblings.empty()) || stop.stop_requested())return std::nullopt;
        auto other=retainSiblings(*prior,stop);
        if(!other)return std::nullopt;
        VerifiedOrdinaryWord held;
        if(!held.retain(r.directory/r.source.filename(),stop))return std::nullopt;
        const auto proof=held.fingerprint();
        if(!proof||!anchorMatches(*prior,*proof))return std::nullopt;
        {
            Transaction snapshot(db,false);
            if(inspect()!=prior || !held.matches(*proof) || !siblingsMatch(*prior,*other) ||
               stop.stop_requested())return std::nullopt;
            snapshot.commit();
        }
        if(siblings)*siblings=std::move(*other);
        return std::optional<VerifiedOrdinaryWord>{std::move(held)};
    }catch(...){return std::nullopt;}
}
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
bool verifyAnonymousWordReceiptSnapshot(sqlite3* db,const fs::path& fixtureOrigin,
    const AnonymousIntakeChoice& c,const OrdinaryStageRequest& input,const DurableIntakeReceipt& expected,
    const OrdinarySourceFingerprint& proof,std::span<const RetainedOrdinaryMaterial> siblings) try {
    if(!db||!sqlite3_get_autocommit(db)||
       (expected.state!=State::committed&&expected.state!=State::replayed_receipt)||
       expected.kind==IntakeReceiptKind::none)return false;
    const auto* filename=sqlite3_db_filename(db,"main");
    if(!filename||*filename||sqlite3_db_readonly(db,"main")!=0)return false; // private :memory: copy only
    for(auto* q=sqlite3_next_stmt(db,nullptr);q;q=sqlite3_next_stmt(db,q))
        if(sqlite3_stmt_busy(q))return false;
    { Query version(db,"PRAGMA user_version"), fk(db,"PRAGMA foreign_keys"), databases(db,"PRAGMA database_list");
      if(!version.row()||version.number(0)!=1||!fk.row()||fk.number(0)!=1||
         !databases.row()||databases.text(1)!="main"||databases.row())return false; }
    OrdinaryStageRequest r=input;r.source.make_preferred();r.directory.make_preferred();
    if(!suitable(c,r)||!r.approvedSource)return false;
    const auto p=paths(c,r);
    Transaction snapshot(db,false);
    fs::path root;
    { Query marker(db,R"sql(SELECT root FROM wb_cpp_intake_fixture_scope
         WHERE singleton=1 AND kind='anonymous-copy-redrop-v2' AND account=? COLLATE BINARY
           AND generation=? AND serial=? AND complete=1)sql");
      if(!marker.bind(c.account,c.sessionGeneration,c.observationSerial).row())return false;
      root=fromUtf8(marker.text(0));if(marker.row())return false; }
    if(fixtureOrigin!=root/"fixture.sqlite"||!registeredFixtureFacts(db,c,r,p,root)||hasUnresolved(db,c.projectId))return false;
    const auto actual=readReceipt(db,c,r,p,State::replayed_receipt);
    const auto slot=selectSlot(db,c,r,p);
    if(actual.state!=State::replayed_receipt||actual.kind!=expected.kind||
       actual.workFileId!=expected.workFileId||actual.intakeEventId!=expected.intakeEventId||
       !slot||!slot->duplicate||slot->fileId!=expected.workFileId||
       !anchorMatches(*slot,proof)||!siblingsMatch(*slot,siblings))
        return false;
    // This specific op's immutable evidence, not only its copied anchor.
    // A duplicate is an independent event referencing the exact copied file.
    Query evidence(db,"SELECT evidence,mtime_ns FROM wb_cpp_ordinary_intake_ops WHERE op_id=?");
    if(!evidence.bind(r.operationId).row())return false;
    const auto encoded=evidence.text(0);
    if(evidence.number(1)!=proof.mtimeNs||evidence.row())return false;
    const auto& source=*r.approvedSource;
    if(actual.kind==IntakeReceiptKind::copied) {
        const auto fields=decodeFields(encoded,10);
        if(encoded!=slot->originalEvidence||!fields||
           (*fields)[4]!=identityKey(source.identity)||source.mtimeNs!=proof.mtimeNs)return false;
    } else if(actual.kind==IntakeReceiptKind::duplicate) {
        const auto fields=decodeFields(encoded,12);
        if(!fields||(*fields)[0]!="duplicate"||(*fields)[1]!=r.operationId||
           (*fields)[2]!=slot->anchorOp||(*fields)[3]!=p.source||(*fields)[4]!=p.final||
           (*fields)[5]!=identityKey(source.identity)||(*fields)[6]!=slot->directoryId||
           (*fields)[7]!=slot->payloadId||(*fields)[8]!=std::to_string(r.bytes)||
           (*fields)[9]!=r.sha256||(*fields)[10]!=std::to_string(source.mtimeNs)||
           (*fields)[11]!=std::to_string(proof.mtimeNs))return false;
    } else return false;
    snapshot.commit();
    return true;
} catch(...) {return false;}
#endif
} // namespace workbox::prototype
