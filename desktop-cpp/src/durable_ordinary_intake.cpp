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
#include <initializer_list>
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
Paths paths(const AnonymousIntakeChoice& c, const OrdinaryStageRequest& r)
{
    Paths p{utf8(r.source),utf8(r.directory),utf8(r.directory/r.source.filename()),
            utf8(r.directory/fromUtf8("~$workbox-intake-"+r.operationId+".partial")),utf8(r.source.filename()),{}};
    p.key=encode({r.operationId,std::to_string(c.projectId),c.account,c.task,c.title,c.revision,
                  std::to_string(c.sessionGeneration),std::to_string(c.observationSerial),
                  std::to_string(c.remoteRound),std::to_string(c.localRound),
                  p.source,p.workspace,p.final,p.stage,std::to_string(r.bytes),r.sha256});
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
bool fresh(sqlite3* db, const AnonymousIntakeChoice& c, const OrdinaryStageRequest& r, const Paths& p)
{
    if (sqlite3_get_autocommit(db)) return false;
    fs::path root;
    {
        Query q(db, R"sql(SELECT root FROM wb_cpp_intake_fixture_scope
            WHERE singleton=1 AND kind='anonymous-first-copy-v1' AND account=? COLLATE BINARY
              AND generation=? AND serial=? AND complete=1)sql");
        if (!q.bind(c.account,c.sessionGeneration,c.observationSerial).row()) return false;
        root=fromUtf8(q.text(0));
    }
    const char* dbPath=sqlite3_db_filename(db,"main");
    if (!dbPath || !root.is_absolute() || root!=root.lexically_normal() ||
        !utf8(root.filename()).starts_with("cpp-intake-fixture-") ||
        fromUtf8(dbPath)!=root/"fixture.sqlite" || r.source.parent_path()!=root/"incoming" ||
        r.directory!=root/"work"/fromUtf8("WB-"+std::to_string(c.projectId))) return false;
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
bool emptySlot(sqlite3* db,const AnonymousIntakeChoice& c,const Paths& p)
{
    // No existing files in this first slice. Re-drop/managed-copy history need
    // a separate held-target comparison before any production duplicate receipt.
    Query q(db,"SELECT 1 WHERE NOT EXISTS(SELECT 1 FROM work_files WHERE project_id=? OR path=? COLLATE NOCASE)");
    return q.bind(c.projectId,p.final).row();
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
constexpr auto basis="explicit existing project (anonymous native fixture)";
DurableIntakeReceipt readReceipt(sqlite3* db,const AnonymousIntakeChoice& c,const OrdinaryStageRequest& r,const Paths& p,State state)
{
    if (existing(db,c,r,p)!=Existing::sameCommitted) return {State::pending,0,0};
    Query q(db,R"sql(
SELECT w.id,e.id FROM wb_cpp_ordinary_intake_ops o
JOIN work_files w ON w.id=o.file_id
JOIN file_intake_events e ON e.id=o.event_id AND e.work_file_id=w.id
JOIN projects project ON project.id=o.project_id AND project.status='待交付'
      AND project.delivered_at IS NULL AND project.delivered_zip_id IS NULL
WHERE o.op_id=? AND o.phase='committed' AND o.request_key=? AND o.evidence IS NOT NULL
  AND w.project_id=o.project_id AND w.source_path=o.source_path COLLATE BINARY AND w.path=o.final_path COLLATE BINARY
  AND w.filename=? COLLATE BINARY AND w.size=o.bytes AND w.sha256=o.sha256 AND w.mtime_ns=o.mtime_ns
  AND e.status='copied' AND e.project_id=o.project_id AND e.project_name=o.title COLLATE BINARY
  AND e.source_path=o.source_path COLLATE BINARY AND e.target_path=o.final_path COLLATE BINARY
  AND e.filename=w.filename COLLATE BINARY AND e.sha256=o.sha256 AND e.manual=1 AND e.basis=?
  AND e.candidate_ids=('['||o.project_id||']')
  AND NOT EXISTS(SELECT 1 FROM work_file_supersessions WHERE old_file_id=w.id)
)sql");
    if (!q.bind(r.operationId,p.key,p.filename,basis).row()) return {State::pending,0,0};
    const auto file=q.number(0), event=q.number(1);
    if (file<=0 || event<=0 || q.row()) return {State::pending,0,0};
    return {state,file,event};
}
}

namespace {
DurableIntakeReceipt intakeImpl(
    sqlite3* db,const AnonymousIntakeChoice& choice,const OrdinaryStageRequest& input,std::stop_token stop)
{
    OrdinaryStageRequest r=input; r.source.make_preferred(); r.directory.make_preferred();
    bool possibleReservation=false;
    try {
        if (!suitable(choice,r) || !enabledDb(db) || stop.stop_requested()) return {};
        const auto p=paths(choice,r);
        OrdinaryFileStage stage;
        {
            Transaction tx(db);
            if (!fresh(db,choice,r,p)) return {};
            const auto seen=existing(db,choice,r,p);
            if (seen==Existing::mismatch) return {};
            if (seen==Existing::samePending) return {State::pending,0,0};
            if (seen==Existing::sameCommitted) {
                possibleReservation=true;
                return readReceipt(db,choice,r,p,State::replayed_receipt);
            }
            if (!emptySlot(db,choice,p)) return {};
            {
                Query unresolved(db,"SELECT 1 FROM wb_cpp_ordinary_intake_ops WHERE project_id=? AND phase!='committed'");
                if (unresolved.bind(choice.projectId).row()) return {State::pending,0,0};
            }
            Query insert(db,R"sql(
INSERT INTO wb_cpp_ordinary_intake_ops(op_id,project_id,request_key,account,generation,serial,
    task,title,revision,remote_round,local_round,source_path,workspace,final_path,stage_path,bytes,sha256,phase)
VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'reserved')
)sql");
            insert.bind(r.operationId,choice.projectId,p.key,choice.account,choice.sessionGeneration,
                choice.observationSerial,choice.task,choice.title,choice.revision,choice.remoteRound,choice.localRound,
                p.source,p.workspace,p.final,p.stage,r.bytes,r.sha256).done();
            possibleReservation=true; // even failed COMMIT is not proof of no durable row
            tx.commit();
        }
        const auto pending=DurableIntakeReceipt{State::pending,0,0};
        auto requestMatches=[&](const OrdinaryStageRequest& staged) {
            return staged.source==r.source && staged.directory==r.directory &&
                staged.operationId==r.operationId && staged.bytes==r.bytes && staged.sha256==r.sha256;
        };
        auto current=[&](const char* phase) {
            if (!fresh(db,choice,r,p) || !emptySlot(db,choice,p) ||
                existing(db,choice,r,p)!=Existing::samePending) return false;
            Query q(db,"SELECT 1 FROM wb_cpp_ordinary_intake_ops WHERE op_id=? AND request_key=? AND phase=?");
            return q.bind(r.operationId,p.key,phase).row();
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

        // The durable reserved row and one-unresolved-project constraint
        // serialize the project, not the database. No long SQLite lock around
        // disk reads, SHA-256, copy, flush, reread or source/destination handles.
        if (!sqlite3_get_autocommit(db) || stop.stop_requested() ||
            stage.prepare(r,guard,stop)!=OrdinaryStageResult::ready) return pending;
        if (!sqlite3_get_autocommit(db)) return pending;
        const auto evidence=stage.intent();
        if (!evidence || evidence->operationId!=r.operationId || utf8(evidence->stagedPath)!=p.stage ||
            utf8(evidence->sourcePath)!=p.source || utf8(evidence->finalPath)!=p.final ||
            evidence->verifiedBytes!=r.bytes || evidence->verifiedSha256!=r.sha256) return pending;
        const auto intent=*evidence;
        const auto verifiedEvidence=evidenceKey(intent);
        {
            Transaction tx(db);
            // Authority, scope and registration may have changed during copy.
            // Never promote a former snapshot's stage after such a change.
            if (stop.stop_requested() || !current("reserved")) return pending;
            Query record(db,R"sql(
UPDATE wb_cpp_ordinary_intake_ops SET phase='prepared',evidence=?,mtime_ns=?
 WHERE op_id=? AND request_key=? AND phase='reserved'
)sql");
            record.bind(verifiedEvidence,intent.mtimeNs,r.operationId,p.key).done();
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
                if (!proof.bind(r.operationId,p.key,verifiedEvidence,intent.mtimeNs).row()) return pending;
            }
            if (stage.publish(stop)!=OrdinaryStageResult::published) return pending;
            // Successful rename is the cancellation boundary. A late cancel
            // cannot undo it; complete the metadata only if scope is still fresh.
            if (!fresh(db,choice,r,p)) return pending;

            // Same real Python row schema and transaction: first-copy branch,
            // no rotation, managed-copy release, delivery events or remote writes.
            Query file(db,R"sql(
INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns) VALUES(?,?,?,?,?,?,?)
)sql");
            file.bind(choice.projectId,p.source,p.final,p.filename,r.bytes,r.sha256,intent.mtimeNs).done();
            const auto fileId=sqlite3_last_insert_rowid(db);
            Query event(db,R"sql(
INSERT INTO file_intake_events(status,source_path,filename,target_path,project_id,project_name,
    basis,candidate_ids,manual,message,sha256,work_file_id)
VALUES('copied',?,?,?,?,?,?,?,1,'',?,?)
)sql");
            event.bind(p.source,p.filename,p.final,choice.projectId,choice.title,basis,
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
            if (!fresh(db,choice,r,p) ||
                stage.recheckPublishedIntent(intent)!=OrdinaryStageResult::published) return pending;
            // Triggers can silently suppress/alter an INSERT or status UPDATE.
            // Validate exact metadata plus pending status before committing all rows.
            const auto checked=readReceipt(db,choice,r,p,State::committed);
            if (checked.state!=State::committed || checked.workFileId!=fileId ||
                checked.intakeEventId!=eventId) return pending;
            // One last held-handle ADS/identity/mtime check immediately before commit.
            if (stage.recheckPublishedIntent(intent)!=OrdinaryStageResult::published) return pending;
            tx.commit();
        }
        // Fresh readback of exactly one matching committed file and log receipt.
        // Holds stage's published handle through this boundary.
        {
            Transaction readback(db,false);
            if (!fresh(db,choice,r,p)) return pending;
            const auto receipt=readReceipt(db,choice,r,p,State::committed);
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
    sqlite3* db,const AnonymousIntakeChoice& choice,const OrdinaryStageRequest& r,std::stop_token stop)
{
    if (!db || !sqlite3_get_autocommit(db)) return {};
    auto receipt=intakeImpl(db,choice,r,stop);
    // The scoped transaction destructors attempted rollback on every refusal.
    // A failed rollback must never allow this connection to continue normal work.
    if (!sqlite3_get_autocommit(db)) return {State::pending,0,0,true};
    return receipt;
}
} // namespace workbox::prototype
