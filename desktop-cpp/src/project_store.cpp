#include "project_store.hpp"
#include "project_name_comparison.hpp"
#include "word_material_name.hpp"
#include "zip_source_integrity.hpp"
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
#include "startup_perf_fixture.hpp"
#endif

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
#include <array>
#include <charconv>
#include <chrono>
#include <cstdio>
#include <iterator>
#include <stdexcept>
#include <tuple>
#include <unordered_set>
#include <utility>

namespace workbox::prototype {
namespace {

constexpr std::array<std::string_view, 4> statusNames{"待开发", "开发中", "待交付", "已交付"};

enum class FileCheck { missing, regular, unsafe };

bool validLocalPath(const std::filesystem::path& path)
{
    if (!path.is_absolute() || path != path.lexically_normal()) return false;
#ifdef _WIN32
    const auto drive = path.root_name().native();
    if (drive.size() != 2 || drive[1] != L':' ||
            !((drive[0] >= L'A' && drive[0] <= L'Z') || (drive[0] >= L'a' && drive[0] <= L'z'))) return false;
#endif
    for (const auto& part : path.relative_path()) {
        const auto units = part.native();
        if (units.empty() || part == "." || part == ".." ||
                units.find(static_cast<std::filesystem::path::value_type>(':')) != units.npos ||
                units.find(static_cast<std::filesystem::path::value_type>(0)) != units.npos) return false;
#ifdef _WIN32
        if (units.back() == L'.' || units.back() == L' ') return false;
#endif
    }
    return true;
}

bool strictLocalChild(const std::filesystem::path& root, const std::filesystem::path& file)
{
    if (!validLocalPath(root) || !validLocalPath(file)) return false;
    const auto [remainingRoot, remainingFile] = std::mismatch(root.begin(), root.end(), file.begin(), file.end());
    return remainingRoot == root.end() && remainingFile != file.end();
}

bool workspaceRootsOverlap(std::filesystem::path left, std::filesystem::path right)
{
    left.make_preferred();
    right.make_preferred();
    auto b = right.begin();
    for (auto a = left.begin(); a != left.end() && b != right.end(); ++a, ++b) {
#ifdef _WIN32
        const auto& x = a->native();
        const auto& y = b->native();
        if (x.size() > 32767 || y.size() > 32767) return true;
        const int compared = CompareStringOrdinal(x.data(), static_cast<int>(x.size()),
                                                   y.data(), static_cast<int>(y.size()), TRUE);
        if (compared == 0) return true;
        if (compared != CSTR_EQUAL) return false;
#else
        if (*a != *b) return false;
#endif
    }
    return true; // sharing a root or nesting it leaves ambiguous file ownership
}

FileCheck checkScopedFile(const std::filesystem::path& root, const std::filesystem::path& file, std::int64_t bytes)
{
    if (bytes <= 0 || !strictLocalChild(root,file)) return FileCheck::unsafe;
    std::filesystem::path current = file.root_path();
    const auto parts = file.relative_path();
    for (auto i = parts.begin(); i != parts.end(); ++i) {
        current /= *i;
        const bool last = std::next(i) == parts.end();
#ifdef _WIN32
        const auto attrs = GetFileAttributesW(current.c_str());
        if (attrs == INVALID_FILE_ATTRIBUTES) {
            const auto error = GetLastError();
            return error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND ? FileCheck::missing : FileCheck::unsafe;
        }
        if (attrs & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE)) return FileCheck::unsafe;
        if (static_cast<bool>(attrs & FILE_ATTRIBUTE_DIRECTORY) != !last) return FileCheck::unsafe;
#else
        std::error_code statusError;
        const auto state = std::filesystem::symlink_status(current, statusError);
        if (state.type() == std::filesystem::file_type::not_found) return FileCheck::missing;
        if (statusError || (last ? !std::filesystem::is_regular_file(state) : !std::filesystem::is_directory(state)))
            return FileCheck::unsafe;
#endif
    }
    std::error_code sizeError;
    const auto size = std::filesystem::file_size(file, sizeError);
    return !sizeError && size == static_cast<std::uintmax_t>(bytes) ? FileCheck::regular : FileCheck::unsafe;
}

FileCheck checkCandidate(const std::filesystem::path& root, const std::filesystem::path& file, std::int64_t bytes)
{
    if (!validLocalPath(file)) return FileCheck::unsafe;
    auto suffix = file.extension().string();
    std::transform(suffix.begin(), suffix.end(), suffix.begin(), [](char c) {
        return c >= 'A' && c <= 'Z' ? static_cast<char>(c - 'A' + 'a') : c;
    });
    return suffix == ".zip" ? checkScopedFile(root,file,bytes) : FileCheck::unsafe;
}

// Keep local creation-batch totals separate from result filters and any original-site batch.
// Own-batch membership needs no recursion. Only merge edges can add foreign-batch
// membership; UNION deduplicates those paths and also terminates corrupt cycles.
constexpr const char* listingSql = R"sql(
    WITH RECURSIVE
    search(term) AS (SELECT lower(?)),
    merged_members(batch_id, project_id) AS (
        SELECT p.batch_id, pm.target_id
        FROM project_merges pm JOIN projects p ON p.id=pm.source_id
        UNION
        SELECT mm.batch_id, pm.target_id
        FROM merged_members mm JOIN project_merges pm ON pm.source_id=mm.project_id
    ),
    intake_totals(batch_id, total) AS (
        SELECT batch_id, SUM(total) FROM (
            SELECT p.batch_id, COUNT(*) AS total
            FROM projects p
            WHERE NOT EXISTS (SELECT 1 FROM project_merges pm WHERE pm.source_id=p.id)
              AND NOT EXISTS (SELECT 1 FROM project_deletions gone
                              WHERE gone.project_id=p.id AND gone.deleted_at IS NOT NULL)
            GROUP BY p.batch_id
            UNION ALL
            SELECT mm.batch_id, COUNT(*)
            FROM merged_members mm JOIN projects valid ON valid.id=mm.project_id
            WHERE mm.batch_id IS NOT valid.batch_id
              AND NOT EXISTS (SELECT 1 FROM project_merges pm WHERE pm.source_id=valid.id)
              AND NOT EXISTS (SELECT 1 FROM project_deletions gone
                              WHERE gone.project_id=valid.id AND gone.deleted_at IS NOT NULL)
            GROUP BY mm.batch_id
        ) GROUP BY batch_id
    )
    SELECT p.id, p.name, p.status, p.urgent, d.due_date, b.name, pb.project_id IS NOT NULL,
           COALESCE(bt.total, 0), b.id, p.created_at, substr(d.notes,1,121)
    FROM projects p JOIN batches b ON b.id=p.batch_id
    LEFT JOIN intake_totals bt ON bt.batch_id=b.id
    LEFT JOIN project_details d ON d.project_id=p.id
    LEFT JOIN project_deletions x ON x.project_id=p.id
    LEFT JOIN project_change_blocks pb ON pb.project_id=p.id
    CROSS JOIN search
    WHERE (d.archived_at IS NOT NULL) = ? AND x.deleted_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM project_merges pm WHERE pm.source_id=p.id)
        AND (search.term=''
            OR instr(lower(p.name),search.term)>0
            OR instr(lower(b.name),search.term)>0
            OR instr(lower(COALESCE(d.notes,'')),search.term)>0
            OR EXISTS (SELECT 1 FROM zips z JOIN zip_project_links l ON l.zip_id=z.id
                       WHERE l.project_id=p.id AND instr(lower(z.filename),search.term)>0))
    ORDER BY p.urgent DESC, d.due_date IS NULL, d.due_date ASC, p.id DESC
)sql";

[[noreturn]] void fail(sqlite3* connection, const char* context) {
    throw std::runtime_error(std::string(context) + " " +
                             (connection ? sqlite3_errmsg(connection) : "SQLite"));
}

void requireOk(int result, sqlite3* connection, const char* context) {
    if (result != SQLITE_OK) {
        fail(connection, context);
    }
}

void execute(sqlite3* connection, const char* sql) {
    requireOk(sqlite3_exec(connection, sql, nullptr, nullptr, nullptr),
              connection, "数据库操作失败。");
}

class Statement {
public:
    Statement(sqlite3* connection, const std::string& sql) : connection_(connection) {
        sqlite3_stmt* statement = nullptr;
        const int result = sqlite3_prepare_v2(connection, sql.c_str(), -1, &statement, nullptr);
        statement_.reset(statement);
        requireOk(result, connection, "无法读取 WorkBox 数据结构。");
    }

    void bind(int index, std::string_view value) {
        requireOk(sqlite3_bind_text(statement_.get(), index, value.empty() ? "" : value.data(),
                                   static_cast<int>(value.size()), SQLITE_TRANSIENT),
                  connection_, "无法绑定查询文字。");
    }

    void bind(int index, std::int64_t value) {
        requireOk(sqlite3_bind_int64(statement_.get(), index, value),
                  connection_, "无法绑定项目编号。");
    }

    void bindNull(int index) {
        requireOk(sqlite3_bind_null(statement_.get(), index), connection_, "无法绑定空截止日期。");
    }

    bool next() {
        const int result = sqlite3_step(statement_.get());
        if (result == SQLITE_ROW) {
            return true;
        }
        if (result != SQLITE_DONE) {
            fail(connection_, "无法执行项目查询。");
        }
        return false;
    }

    std::string text(int column) const {
        const auto* bytes = sqlite3_column_text(statement_.get(), column);
        if (!bytes) {
            return {};
        }
        return {reinterpret_cast<const char*>(bytes),
                static_cast<std::size_t>(sqlite3_column_bytes(statement_.get(), column))};
    }

    std::int64_t integer(int column) const {
        return sqlite3_column_int64(statement_.get(), column);
    }

    int columnType(int column) const {
        return sqlite3_column_type(statement_.get(), column);
    }

    void appendEvidenceRow(std::string& out) const {
        out += 'R';
        for (int col=0; col<sqlite3_column_count(statement_.get()); ++col) {
            const auto type=sqlite3_column_type(statement_.get(), col);
            if (type==SQLITE_NULL) { out += 'N'; continue; }
            if (type!=SQLITE_INTEGER && type!=SQLITE_TEXT)
                throw std::runtime_error("Unsupported evidence type.");
            const auto* p=sqlite3_column_text(statement_.get(), col);
            const auto n=sqlite3_column_bytes(statement_.get(), col);
            if (!p || n>65536 || out.size()+static_cast<size_t>(n)>4*1024*1024)
                throw std::runtime_error("Evidence exceeds preview limit.");
            out += type==SQLITE_INTEGER ? 'I' : 'T';
            out += std::to_string(n);
            out += ':';
            out.append(reinterpret_cast<const char*>(p), n);
        }
    }

private:
    struct Finalize {
        void operator()(sqlite3_stmt* statement) const noexcept { sqlite3_finalize(statement); }
    };
    sqlite3* connection_;
    std::unique_ptr<sqlite3_stmt, Finalize> statement_;
};

// Historical project_canonical uses recursive UNION ALL. A reachable cycle
// can keep the SQLite read (and any window/worker owning it) alive without
// returning, even when quick_check and foreign_key_check succeed. Inspect
// only the copied database, before opening that view. A missing view keeps
// the existing legacy path; no data/schema/cache or valid chain is changed.
void rejectReachableMergeCycle(sqlite3* db)
{
    Statement view(db, "SELECT 1 FROM sqlite_master WHERE type='view' AND name='project_canonical'");
    if (!view.next()) return;

    using Id = std::int64_t;
    enum class Visit { unseen, visiting, complete };
    struct Node {
        std::vector<Id> successors;
        bool projectSeed = false;
        bool unknownSuccessor = false;
        Visit visit = Visit::unseen;
    };
    std::unordered_map<Id, Node> graph;
    // Historic source_id is the INTEGER PRIMARY KEY. Scan real merge rows
    // once, not all projects or every path in the recursive view. SQLite's
    // own equality decides whether the target actually has a next merge
    // source (historical source_id is indexed by its integer primary key).
    // NULL/missing targets are terminal. Duplicate legacy source rows remain
    // distinct edges; they must not invent a cycle.
    Statement edges(db, R"sql(
        SELECT m.source_id,
            (SELECT n.source_id FROM project_merges n
             WHERE n.source_id=m.target_id LIMIT 1),
            EXISTS(SELECT 1 FROM projects p WHERE m.source_id=p.id)
        FROM project_merges m
    )sql");
    while (edges.next()) {
        // NULL source never equals a project's ID or a recursive join.
        if (edges.columnType(0) == SQLITE_NULL) continue;
        const bool seed = edges.integer(2) != 0;
        if (edges.columnType(0) != SQLITE_INTEGER) {
            // Official schemas have an integer primary key. Do not reinterpret
            // an unknown identity as an integer (or reject a disconnected
            // orphan solely because it has that unsupported shape).
            if (seed) throw std::runtime_error("项目合并关系含无法核对的编号，未修改原数据库。");
            continue;
        }
        auto& node = graph[edges.integer(0)];
        node.projectSeed = node.projectSeed || seed;
        if (edges.columnType(1) == SQLITE_INTEGER) node.successors.push_back(edges.integer(1));
        else if (edges.columnType(1) != SQLITE_NULL) node.unknownSuccessor = true;
    }

    // Iterative DFS uses one state per source and one stack entry per current
    // chain; each edge is visited at most once. As in the historical view,
    // traversal starts from actual project IDs. A disconnected orphan cycle
    // cannot be reached by that view. No recursion-depth limit on valid chains.
    struct Frame { Node* node; std::size_t next = 0; };
    std::vector<Frame> stack;
    for (auto& [id, root] : graph) {
        (void)id;
        if (!root.projectSeed || root.visit != Visit::unseen) continue;
        root.visit = Visit::visiting;
        stack.push_back({&root});
        while (!stack.empty()) {
            auto& frame = stack.back();
            if (frame.node->unknownSuccessor)
                throw std::runtime_error("项目合并关系含无法核对的编号，未修改原数据库。");
            if (frame.next == frame.node->successors.size()) {
                frame.node->visit = Visit::complete;
                stack.pop_back();
                continue;
            }
            const auto target = graph.find(frame.node->successors[frame.next++]);
            if (target == graph.end() || target->second.visit == Visit::complete) continue;
            if (target->second.visit == Visit::visiting)
                throw std::runtime_error("项目合并关系存在循环，未修改原数据库；请保留原库核对合并记录。");
            target->second.visit = Visit::visiting;
            stack.push_back({&target->second});
        }
    }
}

class WriteTransaction {
public:
    explicit WriteTransaction(sqlite3* connection) : connection_(connection) {
        execute(connection_, "BEGIN IMMEDIATE");
    }

    ~WriteTransaction() {
        if (!committed_) {
            sqlite3_exec(connection_, "ROLLBACK", nullptr, nullptr, nullptr);
        }
    }

    void commit() {
        execute(connection_, "COMMIT");
        committed_ = true;
    }

private:
    sqlite3* connection_;
    bool committed_ = false;
};

class ReadSnapshot {
public:
    explicit ReadSnapshot(sqlite3* db) : db_(db) { execute(db_, "BEGIN DEFERRED"); }
    ~ReadSnapshot() { sqlite3_exec(db_, "ROLLBACK", nullptr, nullptr, nullptr); }
    ReadSnapshot(const ReadSnapshot&) = delete;
    ReadSnapshot& operator=(const ReadSnapshot&) = delete;
private:
    sqlite3* db_;
};

Status parseStatus(const std::string& value) {
    for (std::size_t index = 0; index < statusNames.size(); ++index) {
        if (value == statusNames[index]) {
            return static_cast<Status>(index);
        }
    }
    throw std::runtime_error("项目包含不支持的状态。");
}

std::string_view editableStatusName(Status target) {
    switch (target) {
    case Status::pending:
        return statusNames[0];
    case Status::active:
        return statusNames[1];
    case Status::ready:
        return statusNames[2];
    default:
        throw std::invalid_argument("批量操作仅支持待开发、开发中和待交付。");
    }
}

std::string_view trimSearch(std::string_view query) {
    constexpr std::string_view whitespace = " \t\n\r\f\v";
    const auto first = query.find_first_not_of(whitespace);
    if (first == std::string_view::npos) {
        return {};
    }
    return query.substr(first, query.find_last_not_of(whitespace) - first + 1);
}

std::optional<std::vector<std::int64_t>> parseReceiptProjectIds(std::string_view json)
{
    // The stored contract is a nonempty JSON array of positive integer SQLite IDs.
    if (json.size() > 4 * 1024 * 1024) return std::nullopt;
    const auto spaces = [&] {
        while (!json.empty() && std::string_view(" \t\r\n").find(json.front()) != std::string_view::npos)
            json.remove_prefix(1);
    };
    spaces();
    if (json.empty() || json.front() != '[') return std::nullopt;
    json.remove_prefix(1);
    std::vector<std::int64_t> ids;
    for (;;) {
        spaces();
        if (json.empty() || json.front() < '1' || json.front() > '9') return std::nullopt;
        std::int64_t id = 0;
        const auto begin = json.data();
        const auto result = std::from_chars(begin, begin + json.size(), id);
        if (result.ec != std::errc{} || id <= 0) return std::nullopt;
        ids.push_back(id);
        json.remove_prefix(result.ptr - begin);
        spaces();
        if (json.empty()) return std::nullopt;
        const auto separator = json.front();
        json.remove_prefix(1);
        if (separator == ']') {
            spaces();
            if (json.empty()) return ids;
            return std::nullopt;
        }
        if (separator != ',') return std::nullopt;
    }
}

struct ReceiptMemberships {
    std::unordered_map<std::int64_t, std::vector<IntakeReceiptBatch>> byProject;
    std::vector<IntakeReceiptBatch> options;
    std::size_t warnings = 0;
};

ReceiptMemberships readReceiptMemberships(sqlite3* db)
{
    ReceiptMemberships result;
    bool receipts = false, canonicalView = false, groupMessages = false;
    Statement objects(db, R"sql(
        SELECT name FROM sqlite_master
        WHERE type IN ('table','view') AND name IN ('intake_receipts','project_canonical','task_group_messages')
    )sql");
    while (objects.next()) {
        const auto name = objects.text(0);
        receipts = receipts || name == "intake_receipts";
        canonicalView = canonicalView || name == "project_canonical";
        groupMessages = groupMessages || name == "task_group_messages";
    }
    if (!receipts) return result;
    if (!canonicalView) {
        ++result.warnings;
        return result;
    }
    std::unordered_set<std::int64_t> covered;
    if (groupMessages) {
        Statement claimed(db, R"sql(
            SELECT receipt_id FROM task_group_messages WHERE receipt_id IS NOT NULL
            UNION
            SELECT r.id FROM task_group_messages g JOIN messages m ON m.id=g.history_message_id
            JOIN intake_receipts r ON r.batch_id=m.batch_id AND r.raw_text=m.raw_text WHERE r.state='committed'
        )sql");
        while (claimed.next()) covered.insert(claimed.integer(0));
    }
    struct Identity { std::int64_t canonical; Status status; bool deleted; };
    std::unordered_map<std::int64_t, Identity> projects;
    Statement identities(db, R"sql(
        SELECT c.project_id, c.canonical_id, p.status, d.deleted_at IS NOT NULL
        FROM project_canonical c JOIN projects p ON p.id=c.canonical_id
        LEFT JOIN project_deletions d ON d.project_id=p.id
    )sql");
    while (identities.next()) {
        projects.emplace(identities.integer(0), Identity{
            identities.integer(1), parseStatus(identities.text(2)), identities.integer(3) != 0});
    }
    Statement rows(db, R"sql(
        SELECT id, project_ids, COALESCE(strftime('%Y%m%d', created_at, '+8 hours'), '')
        FROM intake_receipts WHERE state='committed' ORDER BY julianday(created_at), id
    )sql");
    while (rows.next()) {
        const auto receiptId = rows.integer(0);
        if (covered.contains(receiptId)) continue;
        const auto ids = parseReceiptProjectIds(rows.text(1));
        if (!ids) {
            ++result.warnings;
            continue;
        }
        std::unordered_set<std::int64_t> members;
        const auto day = rows.text(2);
        IntakeReceiptBatch batch{receiptId, 0, 0, 0,
            "R" + (day.empty() ? std::string("未知") : day.substr(2)) + "-" + std::to_string(receiptId)};
        bool missing = false;
        for (const auto id : *ids) {
            const auto found = projects.find(id);
            if (found == projects.end()) {
                missing = true;
                continue;
            }
            const auto& project = found->second;
            if (!members.insert(project.canonical).second || project.deleted) continue;
            ++batch.total;
            batch.delivered += project.status == Status::delivered;
            batch.pendingDelivery += project.status == Status::ready;
        }
        if (missing) ++result.warnings;
        if (batch.total > 0) result.options.push_back(batch);
        for (const auto id : members) result.byProject[id].push_back(batch);
    }
    return result;
}

void validateProjectIds(std::span<const std::int64_t> ids) {
    if (ids.empty() || ids.size() > 500) {
        throw std::invalid_argument("请选择 1 至 500 个不同的项目。");
    }
    std::unordered_set<std::int64_t> unique;
    for (const auto id : ids) {
        if (id <= 0 || !unique.insert(id).second) {
            throw std::invalid_argument("批量操作包含无效或重复的项目编号。");
        }
    }
}

std::string placeholders(std::size_t count) {
    std::string result = "?";
    for (std::size_t i = 1; i < count; ++i) {
        result += ",?";
    }
    return result;
}

void copyDatabase(sqlite3* destination, sqlite3* source) {
    sqlite3_backup* backup = sqlite3_backup_init(destination, "main", source, "main");
    if (!backup) {
        fail(destination, "无法读取数据库副本。");
    }
    const int copyResult = sqlite3_backup_step(backup, -1);
    const int finishResult = sqlite3_backup_finish(backup);
    if (copyResult != SQLITE_DONE || finishResult != SQLITE_OK) {
        fail(destination, "无法完成数据库复制，请检查输入是否可读。");
    }
}

void bindIds(Statement& statement, std::span<const std::int64_t> ids, int index) {
    for (const auto id : ids) {
        statement.bind(index++, id);
    }
}

}  // namespace

void ProjectStore::CloseDatabase::operator()(sqlite3* connection) const noexcept {
    sqlite3_close(connection);
}

#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
bool ProjectStore::verifiesAnonymousWordReceipt(const AnonymousIntakeChoice& choice,const OrdinaryStageRequest& request,
    const DurableIntakeReceipt& receipt,const OrdinarySourceFingerprint& proof,
    std::span<const RetainedOrdinaryMaterial> siblings) const {
    return verifyAnonymousWordReceiptSnapshot(connection_.get(),anonymousFixtureOrigin_,choice,request,receipt,proof,siblings);
}
void ProjectStore::denyAnonymousBoardProjectReadForTest() {
    auto* db=connection_.get();
    const auto* name=sqlite3_db_filename(db,"main");
    if(!name||*name||anonymousFixtureOrigin_.filename()!="fixture.sqlite"||
       !anonymousFixtureOrigin_.parent_path().filename().string().starts_with("cpp-intake-fixture-"))
        throw std::runtime_error("fixture-only memory read failure");
    const auto deny=[](void*,int action,const char* object,const char*,const char*,const char*)->int {
        return action==SQLITE_READ&&object&&std::string_view(object)=="projects"?SQLITE_DENY:SQLITE_OK;
    };
    if(sqlite3_set_authorizer(db,deny,nullptr)!=SQLITE_OK)
        throw std::runtime_error("fixture SQLite authorizer setup failed");
}
#endif

ProjectStore::ProjectStore(const std::filesystem::path& source) {
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
    workbox::startup_perf::mark(workbox::startup_perf::Event::sourceOpenStart);
#endif
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
    anonymousFixtureOrigin_=source;
#endif
    if (!std::filesystem::is_regular_file(source)) {
        throw std::invalid_argument("请选择一个已有的匿名 WorkBox 数据库副本。");
    }
    sqlite3* original = nullptr;
    const auto path = source.u8string();
    int result = sqlite3_open_v2(reinterpret_cast<const char*>(path.c_str()), &original,
                                 SQLITE_OPEN_READONLY | SQLITE_OPEN_PRIVATECACHE, nullptr);
    std::unique_ptr<sqlite3, CloseDatabase> input(original);
    requireOk(result, original, "无法以只读方式打开数据库。");
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
    workbox::startup_perf::mark(workbox::startup_perf::Event::sourceOpenDone);
#endif

    sqlite3* snapshot = nullptr;
    result = sqlite3_open_v2(":memory:", &snapshot, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE |
                            SQLITE_OPEN_PRIVATECACHE, nullptr);
    connection_.reset(snapshot);
    requireOk(result, snapshot, "无法创建内存副本。");

    copyDatabase(snapshot, original);
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
    workbox::startup_perf::mark(workbox::startup_perf::Event::backupDone);
#endif
    execute(snapshot, "PRAGMA foreign_keys=ON");
    Statement version(snapshot, "PRAGMA user_version");
    if (!version.next() || (version.integer(0) != 0 && version.integer(0) != 1)) {
        throw std::runtime_error("此数据库版本尚未在 C++ 原型中验证。");
    }
    editable_ = version.integer(0) == 1;
    rejectReachableMergeCycle(snapshot);
    const Statement schema(snapshot, listingSql);
    if (editable_) {
        const Statement statusFields(snapshot,
                                     "SELECT delivered_at, delivered_zip_id, updated_at FROM projects LIMIT 0");
    }
    Statement bindingView(snapshot, R"sql(
        SELECT 1 FROM sqlite_master WHERE type='view' AND name='original_site_active_projects'
    )sql");
    if (bindingView.next()) {
        // Bindings do not change during this prototype's private snapshot session.
        Statement workspaceTable(snapshot, R"sql(
            SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_workspaces'
        )sql");
        const bool hasWorkspaceTable = workspaceTable.next();
        Statement bindings(snapshot, hasWorkspaceTable ? R"sql(
            SELECT active_project_id, task_id, account_username,
                   EXISTS (SELECT 1 FROM project_workspaces w WHERE w.project_id=b.active_project_id)
            FROM original_site_active_projects b
            WHERE task_id<>'' AND account_username<>''
        )sql" : R"sql(
            SELECT active_project_id, task_id, account_username FROM original_site_active_projects
            WHERE task_id<>'' AND account_username<>''
        )sql");
        while (bindings.next()) {
            originalSiteBindings_.emplace(bindings.integer(0),
                OriginalSiteBinding{bindings.text(1), bindings.text(2),
                    hasWorkspaceTable ? std::optional{bindings.integer(3) != 0} : std::nullopt});
        }
        // Older snapshots can expose task bindings without any site-batch metadata.
        Statement columns(snapshot, "PRAGMA table_info(original_site_active_projects)");
        bool haveId = false, haveName = false, haveUrgency = false;
        while (columns.next()) {
            haveId = haveId || columns.text(1) == "source_batch_id";
            haveName = haveName || columns.text(1) == "source_batch_name";
            haveUrgency = haveUrgency || columns.text(1) == "source_urgency";
        }
        originalSiteBatchColumns_ = haveId && haveName;
        if (haveUrgency) {
            // The released board uses only the active, uniquely owned binding
            // for the canonical project, never a stale mirror or title match.
            Statement urgency(snapshot, R"sql(
                SELECT o.active_project_id, COALESCE(o.source_urgency, '')
                FROM original_site_active_projects o
                WHERE COALESCE(o.source_urgency, '') <> ''
            )sql");
            while (urgency.next())
                originalUrgencyByProject_.emplace(urgency.integer(0), urgency.text(1));
        }
    }
    Statement collaborationTables(snapshot, R"sql(
        SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN
            ('collaboration_zip_deliveries','collaboration_deliveries','collaboration_delivery_review')
    )sql");
    if (collaborationTables.next() && collaborationTables.integer(0) == 3) {
        // Keep local delivery and online confirmation separate. A historical
        // receipt cannot confirm a newer event on the same project.
        try {
            Statement states(snapshot, R"sql(
                SELECT p.id, CASE
                  WHEN d.request IS NULL OR r.request IS NOT NULL THEN 'review'
                  WHEN typeof(d.expected_revision)<>'integer' OR d.expected_revision<0 THEN 'review'
                  WHEN d.state='applied' AND typeof(d.service_event)='integer' AND d.service_event>0
                       AND typeof(d.service_revision)='integer'
                       AND d.service_revision=d.expected_revision+1 THEN 'applied'
                  WHEN d.state='pending' AND d.service_revision IS NULL
                       AND d.service_event IS NULL THEN 'pending' ELSE 'review' END
                FROM collaboration_zip_deliveries z
                JOIN delivery_events e ON e.id=z.event_id JOIN projects p ON p.id=e.project_id
                LEFT JOIN collaboration_deliveries d ON d.request=z.request
                LEFT JOIN collaboration_delivery_review r ON r.request=d.request
                WHERE p.status='已交付' AND e.id=(
                    SELECT max(id) FROM delivery_events WHERE project_id=p.id)
            )sql");
            while (states.next()) {
                const auto state = states.text(1);
                collaborationByProject_.emplace(states.integer(0), state == "applied" ? SyncState::applied
                    : state == "pending" ? SyncState::pending : SyncState::review);
            }
        } catch (const std::runtime_error&) {
            // An incomplete optional schema must never produce a half-read status.
            collaborationByProject_.clear();
        }
    }
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
    workbox::startup_perf::mark(workbox::startup_perf::Event::databaseReady);
#endif
}

std::filesystem::path ProjectStore::saveTrialCopy(const std::filesystem::path& newDirectory) const {
    if (!canEdit()) {
        throw std::invalid_argument("未标记版本的数据库仅可浏览，不可保存试用副本。");
    }
    if (newDirectory.empty() || !std::filesystem::create_directory(newDirectory)) {
        throw std::invalid_argument("请选择一个尚未存在的试用副本目录。");
    }
    // SQLite writes only to an unpublished staging file in the newly created directory.
    // A failed or interrupted save leaves no completed filename to reopen.
    const auto staging = newDirectory / "trial.pending";
    const auto final = newDirectory / "workbox-trial.db";
    {
        sqlite3* opened = nullptr;
        const auto path = staging.u8string();
        const int result = sqlite3_open_v2(reinterpret_cast<const char*>(path.c_str()), &opened,
                                           SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE |
                                           SQLITE_OPEN_PRIVATECACHE, nullptr);
        std::unique_ptr<sqlite3, CloseDatabase> destination(opened);
        requireOk(result, opened, "无法创建试用数据库副本。");
        execute(opened, "PRAGMA synchronous=FULL");
        copyDatabase(opened, connection_.get());
        Statement check(opened, "PRAGMA quick_check");
        if (!check.next() || check.text(0) != "ok" || check.next()) {
            throw std::runtime_error("试用数据库完整性校验失败。");
        }
        Statement relations(opened, "PRAGMA foreign_key_check");
        if (relations.next()) {
            throw std::runtime_error("试用数据库含缺失的项目关联，未保存正式副本。");
        }
    }
    // Hard-link the fully closed file without overwriting any existing name.
    // Fail closed on file systems that do not support hard links.
    std::filesystem::create_hard_link(staging, final);
    std::error_code cleanup;
    std::filesystem::remove(staging, cleanup);
    return final;
}

RegisteredMaterials ProjectStore::listRegisteredMaterials(std::int64_t projectId) const
{
    if (projectId <= 0) return {{}, false, true};
    RegisteredMaterials result;
    try {
        auto* db = connection_.get();
        Statement owner(db, "SELECT 1 FROM projects p WHERE id=? "
                            "AND NOT EXISTS(SELECT 1 FROM project_merges WHERE source_id=p.id) "
                            "AND NOT EXISTS(SELECT 1 FROM project_deletions WHERE project_id=p.id AND deleted_at IS NOT NULL)");
        owner.bind(1, projectId);
        if (!owner.next()) return {{}, false, true};
        const auto hasTable = [db](std::string_view name) {
            Statement row(db, "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?");
            row.bind(1, name);
            return row.next();
        };
        const auto collect = [&](const std::string& sql, bool zip) {
            Statement query(db, sql);
            query.bind(1, projectId);
            unsigned seen = 0;
            while (query.next()) {
                if (++seen > 128) { result.incomplete = true; break; }
                std::string filename = query.text(0);
                const auto bytes = query.integer(1);
                const auto hash = query.text(2);
                const auto invalidName = filename.empty() || filename == "." || filename == ".." ||
                    filename.size() > 1024 || std::any_of(filename.begin(), filename.end(), [](unsigned char c) {
                        return c < 32 || c == 127 || c == '/' || c == '\\' || c == ':';
                    });
                const bool hashKnown = hash.size() == 64 && std::all_of(hash.begin(), hash.end(), [](char c) {
                    return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
                });
                if (invalidName || !hashKnown || bytes < 0 || (zip && bytes == 0)) { result.incomplete = true; continue; }
                result.files.push_back({std::move(filename), bytes, zip});
            }
        };
        if (hasTable("work_files")) {
            const std::string ordinary = "SELECT f.filename, f.size, f.sha256 FROM work_files f "
                "WHERE f.id IN (SELECT MAX(id) FROM work_files WHERE project_id=? GROUP BY path COLLATE NOCASE) "
                "AND typeof(f.size)='integer' AND length(f.filename)<=1024 AND length(f.sha256)=64 ";
            collect(ordinary + (hasTable("work_file_supersessions") ?
                "AND NOT EXISTS(SELECT 1 FROM work_file_supersessions s WHERE s.old_file_id=f.id) " : "") +
                "ORDER BY f.id DESC LIMIT 129", false);
        } else result.incomplete = true;
        collect("SELECT z.filename,z.size,z.sha256 FROM zips z JOIN zip_project_links l ON l.zip_id=z.id "
                "WHERE l.project_id=? AND typeof(z.size)='integer' AND length(z.filename)<=1024 "
                "AND length(z.sha256)=64 ORDER BY z.id DESC LIMIT 129", true);
    } catch (const std::runtime_error&) {
        return {{}, false, true};
    }
    return result;
}

ProjectListing ProjectStore::listProjects(std::string_view search, std::optional<Status> status,
                                         bool archivedOnly, std::optional<std::int64_t> receiptId,
                                         const SiteBoardScope* scope, const ProjectCreatedDateRange* created,
                                         const ProjectDueFilter* due) const {
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
    workbox::startup_perf::mark(workbox::startup_perf::Event::queryBegin);
#endif
    search = trimSearch(search);
    if (search.size() > 4000) {
        throw std::invalid_argument("搜索文字过长。");
    }
    if (created) {
        const auto validDay = [](const std::string& day) {
            return day.size() == 10 && projectExportBeijingDate(day + "T00:00Z") == day;
        };
        if (created->unknownOnly ? (!created->first.empty() || !created->last.empty())
                                 : (!validDay(created->first) || !validDay(created->last) || created->first > created->last))
            throw std::invalid_argument("新增日期必须按 YYYY-MM-DD 提供，开始日期不能晚于结束日期。");
    }
    // The unfiltered query remains byte-for-byte the old default. SQL does
    // the actual optional deadline comparison, retaining NULL versus legacy
    // empty text, and leaves the creation-batch totals CTE independent.
    std::string dueSql;
    std::string weekEnd;
    if (due) {
        if (due->today.size()!=10 || projectExportBeijingDate(due->today+"T00:00Z")!=due->today)
            throw std::invalid_argument("截止日期筛选基准日期无效。");
        const char* predicate=nullptr;
        switch(due->kind) {
        case ProjectDueKind::overdue: predicate="d.due_date < ?3";break;
        case ProjectDueKind::today: predicate="d.due_date = ?3";break;
        case ProjectDueKind::unscheduled: predicate="d.due_date IS NULL";break;
        case ProjectDueKind::week: {
            using namespace std::chrono;
            const auto number=[&](std::size_t offset,std::size_t length) {
                int result=0;
                const auto first=due->today.data()+offset;
                const auto parsed=std::from_chars(first,first+length,result);
                if(parsed.ec!=std::errc{} || parsed.ptr!=first+length)
                    throw std::invalid_argument("截止日期筛选基准日期无效。");
                return result;
            };
            const year_month_day start{year{number(0,4)},month{static_cast<unsigned>(number(5,2))},
                                       day{static_cast<unsigned>(number(8,2))}};
            const year_month_day end{sys_days{start}+days{6}};
            const int y=static_cast<int>(end.year());
            std::array<char,11> iso{};
            if(!start.ok() || y<1 || y>9999 || std::snprintf(iso.data(),iso.size(),"%04d-%02u-%02u",y,
                static_cast<unsigned>(end.month()),static_cast<unsigned>(end.day()))!=10)
                throw std::invalid_argument("截止日期筛选超出允许的日期范围。");
            weekEnd=iso.data();
            predicate="d.due_date BETWEEN ?3 AND ?4";break;
        }
        default: throw std::invalid_argument("无效的截止日期筛选。");
        }
        dueSql=listingSql;
        const auto order=dueSql.find("    ORDER BY p.urgent");
        if(order==std::string::npos) throw std::logic_error("原项目排序查询结构不匹配。");
        dueSql.insert(order,std::string("    AND p.status!='已交付' AND ")+predicate+"\n");
    }
    if (scope && receiptId) return {};
    const auto eligible = scope
        ? siteBoardEligibleProjectIds(scope->account, scope->complete, scope->taskIds) : std::vector<std::int64_t>{};
    // Python makes completed remote tasks unavailable for intake. The verified
    // completion marker still admits the existing card for display, not intake.
    const auto completed = scope && !archivedOnly ? websiteCompletedProjectIds(*scope) : std::vector<std::int64_t>{};
    const auto admitted = [&](std::int64_t id) {
        return !scope || std::binary_search(eligible.begin(), eligible.end(), id) ||
               std::binary_search(completed.begin(), completed.end(), id);
    };
    std::unordered_map<std::int64_t, OriginalSiteBatch> siteBatchByProject;
    if (scope && originalSiteBatchColumns_ && scope->complete && !scope->account.empty() &&
        (!eligible.empty() || !completed.empty())) {
        std::unordered_map<std::string, OriginalSiteBatch> totals;
        std::unordered_map<std::int64_t, std::string> membership;
        Statement batches(connection_.get(), R"sql(
            SELECT o.active_project_id, o.source_batch_id, TRIM(COALESCE(o.source_batch_name,'')), p.status
            FROM original_site_active_projects o JOIN projects p ON p.id=o.active_project_id
            LEFT JOIN project_deletions d ON d.project_id=p.id
            WHERE o.account_username=? AND o.source_batch_id!='' AND d.deleted_at IS NULL
        )sql");
        batches.bind(1, scope->account);
        while (batches.next()) {
            const auto id = batches.integer(0);
            if (!admitted(id)) continue;
            const auto batchId = batches.text(1);
            const auto name = batches.text(2);
            const auto state = parseStatus(batches.text(3));
            if (!membership.emplace(id, batchId).second) continue;
            auto& total = totals.try_emplace(batchId, OriginalSiteBatch{batchId, {}, 0, 0, 0}).first->second;
            if (name > total.label) total.label = name;
            ++total.total;
            if (state == Status::delivered) ++total.delivered;
            if (state == Status::ready) ++total.pendingDelivery;
        }
        for (const auto& [id, batchId] : membership) {
            auto& entry = totals.at(batchId);
            if (entry.label.empty()) entry.label = "原站批次 " + batchId;
            siteBatchByProject.emplace(id, entry);
        }
    } else if (!scope && originalSiteBatchColumns_) {
        // Match the released board's authoritative active bindings, not title or guessed membership.
        Statement batches(connection_.get(), R"sql(
            WITH totals AS (
                SELECT o.source_batch_id AS batch_id,
                    MAX(NULLIF(TRIM(o.source_batch_name), '')) AS label,
                    SUM(d.deleted_at IS NULL) AS total,
                    SUM(d.deleted_at IS NULL AND p.status='已交付') AS delivered,
                    SUM(d.deleted_at IS NULL AND p.status='待交付') AS pending
                FROM original_site_active_projects o JOIN projects p ON p.id=o.active_project_id
                LEFT JOIN project_deletions d ON d.project_id=p.id
                WHERE o.source_batch_id!=''
                GROUP BY o.source_batch_id
            )
            SELECT o.active_project_id, t.batch_id, COALESCE(t.label, '原站批次 ' || t.batch_id),
                t.total, t.delivered, t.pending
            FROM original_site_active_projects o JOIN totals t ON t.batch_id=o.source_batch_id
        )sql");
        while (batches.next()) {
            siteBatchByProject.emplace(batches.integer(0), OriginalSiteBatch{
                batches.text(1), batches.text(2), batches.integer(3), batches.integer(4), batches.integer(5)});
        }
    }
    Statement statement(connection_.get(), due ? dueSql : listingSql);
    statement.bind(1, search);
    statement.bind(2, static_cast<std::int64_t>(archivedOnly));
    if(due && due->kind!=ProjectDueKind::unscheduled) statement.bind(3,due->today);
    if(due && due->kind==ProjectDueKind::week) statement.bind(4,weekEnd);
    ProjectListing result;
    ReceiptMemberships receipts;
    try {
        if (!scope) receipts = readReceiptMemberships(connection_.get());
    } catch (const std::runtime_error&) {
        // Optional receipt metadata must not make the verified base project list unreadable.
        receipts.warnings = 1;
    }
    result.receiptWarnings = receipts.warnings;
    result.receiptOptions = std::move(receipts.options);
    while (statement.next()) {
        const auto id = statement.integer(0);
        if (!admitted(id)) continue;
        if (created) {
            const auto day = projectExportBeijingDate(statement.text(9));
            if (created->unknownOnly ? day.has_value() : (!day || *day < created->first || *day > created->last)) continue;
        }
        const auto state = parseStatus(statement.text(2));
        auto receipt = receipts.byProject.find(id);
        if (receiptId && (receipt == receipts.byProject.end() ||
                std::none_of(receipt->second.begin(), receipt->second.end(),
                    [&](const auto& marker) { return marker.id == *receiptId; }))) continue;
        ++result.statusCounts[static_cast<std::size_t>(state)];
        if (!status || state == *status) {
            const auto binding = originalSiteBindings_.find(id);
            const auto siteBatch = siteBatchByProject.find(id);
            const auto collaboration = collaborationByProject_.find(id);
            const auto urgency = originalUrgencyByProject_.find(id);
            result.projects.push_back({id, statement.text(1), state,
                                       statement.integer(3) != 0, statement.text(4),
                                       statement.text(5), statement.integer(6) != 0,
                                       binding == originalSiteBindings_.end()
                                           ? std::nullopt : std::optional{binding->second},
                                       scope ? 0 : statement.integer(7),
                                       siteBatch == siteBatchByProject.end()
                                           ? std::nullopt : std::optional{siteBatch->second},
                                       scope ? 0 : statement.integer(8),
                                       receipt == receipts.byProject.end()
                                           ? std::vector<IntakeReceiptBatch>{} : std::move(receipt->second),
                                       state == Status::delivered && collaboration != collaborationByProject_.end()
                                           ? collaboration->second : SyncState::absent,
                                       urgency == originalUrgencyByProject_.end() ? std::string{} : urgency->second,
                                       statement.text(9), statement.text(10)});
        }
    }
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
    workbox::startup_perf::mark(workbox::startup_perf::Event::queryDone);
#endif
    return result;
}

SiteBoardVisibility ProjectStore::siteBoardVisibility(std::int64_t projectId, std::string_view account,
                                                       bool complete, std::span<const std::string_view> taskIds) const {
    using Decision = SiteBoardVisibility;
    try {
        const auto binding = originalSiteBindings_.find(projectId);
        if (binding != originalSiteBindings_.end()) {
            if (account.empty()) return Decision::noVerifiedList;
            if (binding->second.accountUsername != account) return Decision::otherAccount;
            if (!complete) return Decision::noVerifiedList;
            if (std::find(taskIds.begin(), taskIds.end(), binding->second.taskId) == taskIds.end()) {
                return Decision::missingTask;
            }
            Statement active(connection_.get(),
                "SELECT available FROM original_site_active_projects WHERE active_project_id=?");
            active.bind(1, projectId);
            return active.next() && active.integer(0) == 1 ? Decision::currentTask : Decision::unresolvedBinding;
        }
        Statement project(connection_.get(), "SELECT 1 FROM projects WHERE id=?");
        project.bind(1, projectId);
        if (!project.next()) return Decision::unresolvedBinding;
        Statement canonical(connection_.get(),
            "SELECT 1 FROM sqlite_master WHERE type='view' AND name='project_canonical'");
        const bool hasCanonical = canonical.next();
        for (const char* table : {"original_site_bindings", "site_task_project_links"}) {
            Statement exists(connection_.get(), "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?");
            exists.bind(1, table);
            if (!exists.next()) continue;
            const std::string sql = std::string("SELECT 1 FROM ") + table + " site " + (hasCanonical
                ? "LEFT JOIN project_canonical c ON c.project_id=site.project_id WHERE COALESCE(c.canonical_id,site.project_id)=?"
                : "WHERE site.project_id=?");
            Statement link(connection_.get(), sql);
            link.bind(1, projectId);
            if (link.next()) return Decision::unresolvedBinding;
        }
        return Decision::local;
    } catch (const std::runtime_error&) {
        return Decision::unresolvedBinding;
    }
}

std::vector<std::int64_t> ProjectStore::websiteCompletedProjectIds(const SiteBoardScope& scope) const
{
    if (!scope.complete || !scope.sessionGeneration.value_or(0) ||
        scope.account.empty() || scope.taskIds.empty()) return {};
    try {
        const std::unordered_set<std::string_view> confirmed(scope.taskIds.begin(), scope.taskIds.end());
        Statement rows(connection_.get(), R"sql(
            WITH unique_bindings AS (
                SELECT active_project_id FROM original_site_active_projects
                GROUP BY active_project_id HAVING COUNT(*)=1
            )
            SELECT p.id, b.task_id
            FROM unique_bindings u JOIN original_site_active_projects b USING(active_project_id)
            JOIN projects p ON p.id=b.active_project_id AND p.id=b.project_id
            WHERE b.account_username=? AND b.task_id<>'' AND b.stage='材料完成'
              AND b.website_completed_revision<>'' AND b.website_completed_revision=b.revision
              AND p.id>0 AND p.status<>'已交付'
              AND NOT EXISTS (SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM project_deletions x WHERE x.project_id=p.id AND x.deleted_at IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=p.id)
            ORDER BY p.id
        )sql");
        rows.bind(1, scope.account);
        std::vector<std::int64_t> result;
        while (rows.next()) {
            if (confirmed.contains(rows.text(1))) result.push_back(rows.integer(0));
        }
        return result;
    } catch (const std::runtime_error&) {
        // Older databases may not contain a verified website completion marker.
        return {};
    }
}

bool ProjectStore::applyOrderedSiteObservation(const SiteBoardScope& scope, const OrderedSiteObservation& row) {
    const auto digits = [](std::string_view v) {
        return !v.empty() && std::all_of(v.begin(), v.end(), [](char c) {return c >= '0' && c <= '9';});
    };
    const auto stamp = [&](std::string_view s) {
        if (s.size()!=32 || s[4]!='-' || s[7]!='-' || s[10]!='T' || s[13]!=':' || s[16]!=':' ||
            s[19]!='.' || s.substr(26)!="+00:00" || !digits(s.substr(20,6))) return false;
        const auto number = [&](std::size_t from, std::size_t len) {
            const auto part=s.substr(from,len);
            int result=-1;
            if (digits(part)) (void)std::from_chars(part.data(),part.data()+part.size(),result);
            return result;
        };
        const int y=number(0,4), m=number(5,2), d=number(8,2);
        const int h=number(11,2), min=number(14,2), sec=number(17,2);
        return y>0 && m>0 && d>0 && h>=0 && h<24 && min>=0 && min<60 && sec>=0 && sec<60 &&
            std::chrono::year_month_day(std::chrono::year(y),std::chrono::month(static_cast<unsigned>(m)),
                                       std::chrono::day(static_cast<unsigned>(d))).ok();
    };
    const bool complete = row.stage=="材料完成";
    const bool returned = row.stage=="预审退回";
    if (!canEdit() || !scope.complete || !scope.sessionGeneration.value_or(0) || scope.account.empty() ||
        scope.account.size()>255 || scope.account.find('\0')!=std::string_view::npos ||
        !digits(row.task) || row.task.size()>16 || row.task.front()=='0' ||
        (row.task.size()==16 && row.task>"9007199254740991") ||
        std::count(scope.taskIds.begin(),scope.taskIds.end(),row.task)!=1 ||
        row.title.empty() || row.title.size()>800 || row.title.find('\0')!=std::string_view::npos ||
        row.revision.size()!=73 || !row.revision.starts_with("observed-") ||
        row.revision.substr(9).find_first_not_of("0123456789abcdef")!=std::string_view::npos ||
        !stamp(row.observedAt) || (!complete && !returned && row.stage!="待制作" && row.stage!="进行中")) return false;
    try {
        auto* db=connection_.get();
        WriteTransaction transaction(db);
        Statement current(db,R"sql(
            SELECT b.project_id,b.website_observed_at,b.website_completed_revision
            FROM original_site_active_projects b
            JOIN projects p ON p.id=b.project_id AND p.id=b.active_project_id
            WHERE b.account_username=? AND b.task_id=? AND b.title=?
              AND p.status<>'已交付' AND p.delivered_at IS NULL AND p.delivered_zip_id IS NULL
              AND NOT EXISTS (SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM project_deletions d WHERE d.project_id=p.id AND d.deleted_at IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=p.id)
              AND NOT EXISTS (SELECT 1 FROM project_change_blocks x WHERE x.project_id=p.id)
              AND NOT EXISTS (SELECT 1 FROM original_site_deliveries s WHERE s.project_id=p.id
                              AND s.status IN ('pending','needs_check','completed'))
        )sql");
        current.bind(1,scope.account); current.bind(2,row.task); current.bind(3,row.title);
        if (!current.next()) return false;
        const auto id=current.integer(0);
        const auto before=current.text(1), marker=current.text(2);
        if (id<=0 || current.next() || (before.empty() ? !marker.empty() :
            (!stamp(before) || row.observedAt<=before))) return false;
        Statement apply(db,R"sql(
            UPDATE original_site_bindings
               SET stage=?,revision=?,website_completed_revision=?,website_observed_at=?,available=?,
                   source_copy_alias='',return_revision=CASE WHEN ? THEN ? ELSE return_revision END
             WHERE project_id=? AND account_username=? AND task_id=? AND title=? AND website_observed_at=?
        )sql");
        apply.bind(1,row.stage); apply.bind(2,row.revision);
        apply.bind(3,complete ? row.revision : std::string_view{}); apply.bind(4,row.observedAt);
        apply.bind(5,std::int64_t(!complete)); apply.bind(6,std::int64_t(returned)); apply.bind(7,row.revision);
        apply.bind(8,id); apply.bind(9,scope.account); apply.bind(10,row.task); apply.bind(11,row.title); apply.bind(12,before);
        (void)apply.next();
        if (sqlite3_changes(db)!=1) return false;
        transaction.commit();
        return true;
    } catch (const std::runtime_error&) {
        return false;
    }
}

static std::vector<std::string> exportScopeTasks(const SiteBoardScope& scope) {
    std::vector<std::string> result(scope.taskIds.begin(), scope.taskIds.end());
    std::sort(result.begin(), result.end());
    result.erase(std::unique(result.begin(), result.end()), result.end());
    return result;
}

std::optional<FrozenProjectExportSelection> ProjectStore::freezeProjectExportSelection(
        const SiteBoardScope& scope, ProjectExportMode mode, std::span<const std::int64_t> visibleIds) const {
    if (!scope.complete || scope.account.empty() || !scope.sessionGeneration.value_or(0) ||
        (mode != ProjectExportMode::selectedRows && mode != ProjectExportMode::filteredRows)) return std::nullopt;
    const auto ids = scopedProjectExportIds(scope, mode, visibleIds);
    if (!ids || ids->empty()) return std::nullopt;
    FrozenProjectExportSelection selection;
    selection.account_ = scope.account;
    selection.sessionGeneration_ = *scope.sessionGeneration;
    selection.taskIds_ = exportScopeTasks(scope);
    selection.mode_ = mode;
    selection.projectIds_ = *ids;
    return selection;
}

std::optional<std::vector<ProjectExportSourceRow>> ProjectStore::readFrozenProjectExportSelection(
        const FrozenProjectExportSelection& selection, const SiteBoardScope& current, bool directCurrentBindingsOnly) const {
    if (!current.complete || !current.sessionGeneration ||
        *current.sessionGeneration != selection.sessionGeneration_ || current.account != selection.account_ ||
        exportScopeTasks(current) != selection.taskIds_) return std::nullopt;
    return scopedProjectExportSourceRows(current, selection.mode_, selection.projectIds_, directCurrentBindingsOnly);
}

std::optional<std::vector<std::int64_t>> ProjectStore::scopedProjectExportIds(
        const SiteBoardScope& scope, ProjectExportMode mode, std::span<const std::int64_t> frozenIds) const {
    constexpr std::size_t maxDataRows = 1'048'575;  // One Excel row is reserved for headers.
    const bool pending = mode == ProjectExportMode::allPending;
    if (pending ? !frozenIds.empty() :
        ((mode != ProjectExportMode::filteredRows && mode != ProjectExportMode::selectedRows) ||
         frozenIds.empty() || frozenIds.size() > maxDataRows)) return std::nullopt;
    const auto listing = listProjects({}, pending ? std::optional{Status::pending} : std::nullopt,
                                      false, std::nullopt, &scope);
    std::vector<std::int64_t> ids;
    if (pending) {
        if (listing.projects.size() > maxDataRows) return std::nullopt;
        ids.reserve(listing.projects.size());
        for (const auto& project : listing.projects) ids.push_back(project.id);
        return ids;
    }
    std::unordered_set<std::int64_t> eligible;
    eligible.reserve(listing.projects.size());
    for (const auto& project : listing.projects) eligible.insert(project.id);
    std::unordered_set<std::int64_t> seen;
    ids.reserve(frozenIds.size());
    for (const auto id : frozenIds) {
        if (id <= 0 || !eligible.contains(id)) return std::nullopt;
        if (seen.insert(id).second) ids.push_back(id);
    }
    return ids;
}

static std::optional<std::string> exportBeijingDateAndRank(std::string_view timestamp, std::int64_t* rank) {
    using namespace std::chrono;
    if (timestamp.size() < 16 || timestamp.size() > 48 || timestamp[4] != '-' ||
        timestamp[7] != '-' || (timestamp[10] != 'T' && timestamp[10] != ' ') ||
        timestamp[13] != ':') return std::nullopt;
    const auto number = [&](std::size_t begin, std::size_t size) {
        if (begin > timestamp.size() || size > timestamp.size() - begin) return -1;
        int value = 0;
        for (std::size_t i = begin; i < begin + size; ++i) {
            if (timestamp[i] < '0' || timestamp[i] > '9') return -1;
            value = value * 10 + timestamp[i] - '0';
        }
        return value;
    };
    const int y = number(0, 4), m = number(5, 2), d = number(8, 2);
    const int h = number(11, 2), minute = number(14, 2);
    if (y < 1 || m < 1 || m > 12 || d < 1 || d > 31 || h < 0 ||
        h > 23 || minute < 0 || minute > 59) return std::nullopt;
    const year_month_day dayAtSource{year{y}, month{static_cast<unsigned>(m)}, day{static_cast<unsigned>(d)}};
    if (!dayAtSource.ok()) return std::nullopt;
    std::size_t at = 16;
    int second = 0;
    if (at < timestamp.size() && timestamp[at] == ':') {
        second = number(at + 1, 2);
        if (second < 0 || second > 59) return std::nullopt;
        at += 3;
    }
    int micros = 0;
    if (at < timestamp.size() && (timestamp[at] == '.' || timestamp[at] == ',')) {
        const auto first = ++at;
        while (at < timestamp.size() && timestamp[at] >= '0' && timestamp[at] <= '9') ++at;
        if (first == at) return std::nullopt;
        for (std::size_t i = 0; i < 6; ++i)
            micros = micros * 10 + (first + i < at ? timestamp[first + i] - '0' : 0);
    }
    int offset = 0; // Legacy SQLite values without an offset are UTC.
    if (at < timestamp.size()) {
        const char sign = timestamp[at++];
        if (sign == '+' || sign == '-') {
            const int oh = number(at, 2);
            if (oh < 0 || oh > 23) return std::nullopt;
            at += 2;
            int om = 0;
            if (at < timestamp.size()) {
                if (timestamp[at] == ':') ++at;
                om = number(at, 2);
                if (om < 0 || om > 59) return std::nullopt;
                at += 2;
            }
            offset = (sign == '+' ? 1 : -1) * (oh * 60 + om);
        } else if (sign != 'Z') {
            return std::nullopt;
        }
    }
    if (at != timestamp.size()) return std::nullopt;
    // Shift the date by a small day offset without narrowing a wide calendar
    // date into the platform's system_clock precision.
    const auto dayShift = floor<days>(hours{h + 8} + minutes{minute - offset} + seconds{second});
    const year_month_day result{sys_days{dayAtSource} + dayShift};
    const int resultYear = static_cast<int>(result.year());
    if (resultYear < 1 || resultYear > 9999) return std::nullopt;
    std::array<char, 11> date{};
    if (std::snprintf(date.data(), date.size(), "%04d-%02u-%02u", resultYear,
                     static_cast<unsigned>(result.month()), static_cast<unsigned>(result.day())) != 10)
        return std::nullopt;
    if (rank) {
        const auto epochDays = sys_days{dayAtSource}.time_since_epoch().count();
        *rank = ((static_cast<std::int64_t>(epochDays) * 86400 + h * 3600 +
                  (minute - offset) * 60 + second) * 1000000) + micros;
    }
    return date.data();
}

std::optional<std::string> projectExportBeijingDate(std::string_view timestamp) {
    return exportBeijingDateAndRank(timestamp, nullptr);
}

// Project canonical membership is resolved only for the verified export
// selection. A covered member must not suppress an uncovered sibling's batch.
static void fillExportBatchCodes(sqlite3* db, std::vector<ProjectExportSourceRow>& rows, bool strict = false) {
    using Id = std::int64_t;
    std::unordered_set<Id> selected, covered, skippedReceipts;
    for (const auto& row : rows) selected.insert(row.id);
    std::unordered_set<std::string> tables;
    Statement schema(db, "SELECT name FROM sqlite_master WHERE type IN ('table','view')");
    while (schema.next()) tables.insert(schema.text(0));
    if (!tables.contains("project_canonical") || !tables.contains("batches")) return;
    struct Member { Id target, batch; };
    std::unordered_map<Id, Member> members;
    Statement links(db, "SELECT p.id,c.canonical_id,p.batch_id FROM projects p JOIN project_canonical c ON c.project_id=p.id");
    while (links.next())
        if (selected.contains(links.integer(1)))
            members.emplace(links.integer(0), Member{links.integer(1), links.integer(2)});
    struct Marker { std::optional<Id> rank; Id id; char kind; std::string code; };
    std::unordered_map<Id, std::vector<Marker>> markers;
    auto marker = [](char kind, Id id, std::string stamp, std::string code = {}) {
        Id rank{};
        auto day = exportBeijingDateAndRank(stamp, &rank);
        if (code.empty()) {
            std::string date = day.value_or("未知");
            std::erase(date, '-');
            code = kind + date + "-" + std::to_string(id);
        }
        return Marker{day ? std::optional<Id>(rank) : std::nullopt, id, kind, std::move(code)};
    };
    auto attach = [&](Id raw, const Marker& value) {
        const auto it = members.find(raw);
        if (it == members.end()) return;
        covered.insert(raw);
        markers[it->second.target].push_back(value);
    };
    if(strict&&tables.contains("task_items")&&(!tables.contains("task_groups")||!tables.contains("task_actions")))
        throw std::runtime_error("任务批次依据无法核实，未导出。");
    if (tables.contains("task_groups") && tables.contains("task_items") && tables.contains("task_actions")) {
        if(strict){
            Statement missing(db,R"sql(
                WITH latest AS (SELECT task_id,MAX(id) AS action_id FROM task_actions WHERE kind='move' GROUP BY task_id)
                SELECT i.project_id FROM task_items i
                LEFT JOIN latest l ON l.task_id=i.id LEFT JOIN task_actions a ON a.id=l.action_id
                LEFT JOIN task_groups g ON g.id=CASE WHEN l.action_id IS NULL THEN i.original_group_id ELSE a.target_group_id END
                WHERE g.id IS NULL OR typeof(g.code)!='text' OR length(g.code)=0)sql");
            while(missing.next())if(members.contains(missing.integer(0)))
                throw std::runtime_error("任务批次依据无法核实，未导出。");
        }
        Statement groups(db, R"sql(
            WITH latest AS (SELECT task_id,MAX(id) AS action_id FROM task_actions WHERE kind='move' GROUP BY task_id)
            SELECT i.project_id,g.id,g.created_at,g.code FROM task_items i
            LEFT JOIN latest l ON l.task_id=i.id LEFT JOIN task_actions a ON a.id=l.action_id
            JOIN task_groups g ON g.id=CASE WHEN l.action_id IS NULL THEN i.original_group_id ELSE a.target_group_id END
            WHERE typeof(g.code)='text' AND length(g.code)>0)sql");
        while (groups.next()) attach(groups.integer(0), marker('G',groups.integer(1),groups.text(2),groups.text(3)));
    }
    if (tables.contains("intake_receipts")) {
        if (tables.contains("task_group_messages")) {
            Statement claims(db, "SELECT DISTINCT receipt_id FROM task_group_messages WHERE receipt_id IS NOT NULL");
            while (claims.next()) skippedReceipts.insert(claims.integer(0));
            if (tables.contains("messages")) {
                Statement legacy(db, R"sql(SELECT DISTINCT r.id FROM task_group_messages gm
                    JOIN messages m ON m.id=gm.history_message_id
                    JOIN intake_receipts r ON r.batch_id=m.batch_id AND r.raw_text=m.raw_text
                    WHERE r.state='committed')sql");
                while (legacy.next()) skippedReceipts.insert(legacy.integer(0));
            }
        }
        Statement receipts(db, "SELECT id,project_ids,created_at FROM intake_receipts WHERE state='committed'");
        while (receipts.next()) {
            if (skippedReceipts.contains(receipts.integer(0))) continue;
            const auto ids = parseReceiptProjectIds(receipts.text(1));
            if (!ids) {
                if (strict) throw std::runtime_error("收件批次依据无法核实，未导出。");
                continue;
            }
            const auto value = marker('R', receipts.integer(0), receipts.text(2));
            for (Id raw : *ids) attach(raw, value);
        }
    }
    std::unordered_map<Id, Marker> batches;
    Statement batch(db, "SELECT id,created_at FROM batches");
    while (batch.next()) batches.emplace(batch.integer(0), marker('B',batch.integer(0),batch.text(1)));
    for (const auto& [raw, member] : members) {
        const auto it = batches.find(member.batch);
        if (!covered.contains(raw) && it != batches.end()) attach(raw,it->second);
    }
    for (auto& row : rows) {
        auto& values = markers[row.id];
        // B, G, R sort in the same order as batch:, group:, receipt:.
        std::sort(values.begin(), values.end(), [](const Marker& a, const Marker& b) {
            return std::tie(a.rank,a.id,a.kind) > std::tie(b.rank,b.id,b.kind);
        });
        values.erase(std::unique(values.begin(),values.end(),[](const Marker& a,const Marker& b) {
            return a.kind==b.kind && a.id==b.id;
        }),values.end());
        for (auto& value : values) row.batchCodes.push_back(std::move(value.code));
    }
}

std::optional<std::vector<ProjectExportSourceRow>> ProjectStore::scopedProjectExportSourceRows(
        const SiteBoardScope& scope, ProjectExportMode mode, std::span<const std::int64_t> frozenIds,
        bool directCurrentBindingsOnly) const {
    try {
        auto* db = connection_.get();
        const ReadSnapshot snapshot(db);
        const auto ids = scopedProjectExportIds(scope, mode, frozenIds);
        if (!ids || ids->empty()) return std::nullopt;
        if (directCurrentBindingsOnly) {
            // This selected-table slice has no authority to export local fallback,
            // other accounts or an old merge/rework family. Verify direct binding
            // and its current membership in the same read snapshot as the rows.
            if (mode != ProjectExportMode::selectedRows || !scope.complete || scope.account.empty() ||
                !scope.sessionGeneration.value_or(0) || ids->size()>500) return std::nullopt;
            const std::unordered_set<std::string_view> tasks(scope.taskIds.begin(),scope.taskIds.end());
            if(tasks.empty() || tasks.size()!=scope.taskIds.size()) return std::nullopt;
            for(const auto id:*ids){
                Statement binding(db,R"sql(
                    SELECT b.account_username,b.task_id
                    FROM original_site_active_projects b JOIN projects p ON p.id=b.project_id
                    WHERE p.id=? AND b.active_project_id=p.id AND b.title=p.name COLLATE BINARY
                      AND typeof(b.round)='integer' AND b.round=1 AND typeof(b.available)='integer' AND b.available=1
                      AND b.revision!='' AND b.website_completed_revision='' AND b.return_revision=''
                      AND NOT EXISTS(SELECT 1 FROM project_merges m WHERE m.source_id=p.id OR m.target_id=p.id)
                      AND NOT EXISTS(SELECT 1 FROM original_site_reworks r WHERE r.old_id=p.id OR r.new_id=p.id
                                     OR (r.account=b.account_username AND r.task_id=b.task_id))
                      AND NOT EXISTS(SELECT 1 FROM project_change_blocks c WHERE c.project_id=p.id)
                      AND NOT EXISTS(SELECT 1 FROM project_deletions d WHERE d.project_id=p.id)
                      AND NOT EXISTS(SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
                )sql");
                binding.bind(1,id);
                if(!binding.next() || binding.text(0)!=scope.account || !tasks.contains(binding.text(1)) ||
                   binding.next()) return std::nullopt;
            }
        }
        std::vector<ProjectExportSourceRow> result;
        result.reserve(ids->size());
        constexpr std::size_t chunkSize = 800;
        for (std::size_t start = 0; start < ids->size(); start += chunkSize) {
            const auto count = std::min(chunkSize, ids->size() - start);
            std::string sql = R"sql(
                SELECT p.id,p.name,p.status,t.name,p.created_at,p.urgent,d.due_date,d.notes
                FROM projects p
                LEFT JOIN project_details d ON d.project_id=p.id
                LEFT JOIN project_type_links l ON l.project_id=p.id
                LEFT JOIN project_types t ON t.id=l.type_id
                WHERE p.id IN ()sql";
            for (std::size_t i = 0; i < count; ++i) sql += i ? ",?" : "?";
            sql += ')';
            Statement query(db, sql);
            for (std::size_t i = 0; i < count; ++i)
                query.bind(static_cast<int>(i + 1), (*ids)[start + i]);
            std::unordered_map<std::int64_t, ProjectExportSourceRow> rows;
            rows.reserve(count);
            while (query.next()) {
                const auto id = query.integer(0);
                const auto added = query.text(4);
                if (!rows.emplace(id, ProjectExportSourceRow{id, query.text(1), parseStatus(query.text(2)),
                                  query.text(3), added, query.integer(5) != 0,
                                  query.text(6), query.text(7), projectExportBeijingDate(added), {}}).second)
                    return std::nullopt;
            }
            for (std::size_t i = 0; i < count; ++i) {
                const auto found = rows.find((*ids)[start + i]);
                if (found == rows.end()) return std::nullopt;
                result.push_back(std::move(found->second));
            }
        }
        if(directCurrentBindingsOnly&&readReceiptMemberships(db).warnings!=0)return std::nullopt;
        fillExportBatchCodes(db, result, directCurrentBindingsOnly);
        if(directCurrentBindingsOnly&&std::any_of(result.begin(),result.end(),[](const auto& r){return r.batchCodes.empty();}))
            return std::nullopt;
        return result;
    } catch (const std::runtime_error&) {
        return std::nullopt;
    }
}

std::vector<std::int64_t> ProjectStore::siteBoardEligibleProjectIds(
        std::string_view account, bool complete, std::span<const std::string_view> taskIds) const {
    using Id = std::int64_t;
    try {
        auto* db = connection_.get();
        std::unordered_set<std::string> schema;
        Statement objects(db, R"sql(
            SELECT name FROM sqlite_master
            WHERE (type='view' AND name IN ('project_canonical','original_site_active_projects'))
               OR (type='table' AND name IN ('original_site_bindings','site_task_project_links'))
        )sql");
        while (objects.next()) schema.insert(objects.text(0));

        std::unordered_set<Id> siteOwned, visibleRemote;
        const bool hasCanonical = schema.contains("project_canonical");
        for (const char* table : {"original_site_bindings", "site_task_project_links"}) {
            if (!schema.contains(table)) continue;
            const auto sql = hasCanonical
                ? std::string("SELECT DISTINCT COALESCE(c.canonical_id,site.project_id) FROM ") + table +
                      " site LEFT JOIN project_canonical c ON c.project_id=site.project_id"
                : std::string("SELECT DISTINCT project_id FROM ") + table;
            Statement links(db, sql);
            while (links.next()) siteOwned.insert(links.integer(0));
        }

        if (schema.contains("original_site_active_projects")) {
            const std::unordered_set<std::string_view> confirmed(taskIds.begin(), taskIds.end());
            Statement bindings(db, R"sql(
                SELECT active_project_id, MIN(account_username), MIN(task_id), MIN(available), COUNT(*)
                FROM original_site_active_projects GROUP BY active_project_id
            )sql");
            while (bindings.next()) {
                const auto id = bindings.integer(0);
                siteOwned.insert(id);
                if (complete && !account.empty() && bindings.integer(4) == 1 && bindings.integer(3) == 1 &&
                        bindings.text(1) == account && confirmed.contains(bindings.text(2))) {
                    visibleRemote.insert(id);
                }
            }
        }

        Statement projects(db, "SELECT id FROM projects ORDER BY id");
        std::vector<Id> eligible;
        while (projects.next()) {
            const auto id = projects.integer(0);
            if (!siteOwned.contains(id) || visibleRemote.contains(id)) eligible.push_back(id);
        }
        return eligible;
    } catch (const std::runtime_error&) {
        // On a changed/inconsistent source schema, an unscoped list is not a safe fallback.
        return {};
    }
}

std::optional<std::vector<ExactProjectNameCandidate>> ProjectStore::listExactProjectNameCandidates(
    std::int64_t sourceId, std::string_view name, const SiteBoardScope* scope) const {
    if (!canEdit() || sourceId <= 0 || name.empty() || name.size() > 800 ||
        name.find('\0') != std::string_view::npos) return std::nullopt;
    const auto visible = scope
        ? siteBoardEligibleProjectIds(scope->account, scope->complete, scope->taskIds)
        : siteBoardEligibleProjectIds({}, false, {});
    if (!std::binary_search(visible.begin(), visible.end(), sourceId)) return std::nullopt;
    Statement rows(connection_.get(), R"sql(
        SELECT p.id,
            EXISTS(SELECT 1 FROM project_merges m WHERE m.source_id=p.id),
            EXISTS(SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
            OR EXISTS(SELECT 1 FROM project_deletions x WHERE x.project_id=p.id)
            OR EXISTS(SELECT 1 FROM project_change_blocks b WHERE b.project_id=p.id)
        FROM projects p WHERE p.id=? OR p.name COLLATE BINARY = ? ORDER BY p.id
    )sql");
    rows.bind(1, sourceId);
    rows.bind(2, name);
    bool sourceFound = false;
    std::vector<ExactProjectNameCandidate> candidates;
    while (rows.next()) {
        const auto id = rows.integer(0);
        const bool merged = rows.integer(1) != 0;
        const bool blocked = rows.integer(2) != 0;
        if (id == sourceId) {
            if (merged || blocked) return std::nullopt;
            sourceFound = true;
        } else if (!merged && std::binary_search(visible.begin(), visible.end(), id)) {
            candidates.push_back({id, blocked});
        }
    }
    if (!sourceFound) return std::nullopt;
    return candidates;
}

namespace {
std::optional<IntakeReviewProjection> exactIntakeReviewOn(
        sqlite3*,bool,const SiteBoardScope&,std::uint64_t,
        std::span<const CopiedSiteTaskIdentity>,std::span<const std::string_view>,std::size_t* = nullptr);
}
std::optional<IntakeReviewProjection> ProjectStore::projectIntakeReview(
        const SiteBoardScope& current, std::uint64_t observationGeneration,
        std::span<const CopiedSiteTaskIdentity> observed,
        std::span<const std::string_view> storedSpellings) const {
    return exactIntakeReviewOn(connection_.get(),canEdit(),current,observationGeneration,observed,storedSpellings);
}
namespace {
std::optional<IntakeReviewProjection> exactIntakeReviewOn(
        sqlite3* db,bool editable,const SiteBoardScope& current,std::uint64_t observationGeneration,
        std::span<const CopiedSiteTaskIdentity> observed,
        std::span<const std::string_view> storedSpellings,std::size_t* rawMatches) {
    const auto field = [](std::string_view s) {
        return !s.empty() && s.size() <= 4096 && s.find('\0') == s.npos;
    };
    if (!db || !editable || !current.complete || !field(current.account) || observationGeneration == 0 ||
        current.sessionGeneration != observationGeneration || storedSpellings.empty() ||
        storedSpellings.size() > 16) return std::nullopt;
    std::unordered_set<std::string_view> tasks;
    for (auto id : current.taskIds)
        if (!field(id) || !tasks.insert(id).second) return std::nullopt;
    std::unordered_map<std::string_view, const CopiedSiteTaskIdentity*> packet;
    for (const auto& o : observed)
        if (o.account != current.account || !tasks.contains(o.task) || !field(o.title) || !field(o.revision) ||
            !packet.emplace(o.task,&o).second) return std::nullopt;

    if (packet.size() != tasks.size()) return std::nullopt;

    std::string sql = "WITH requested(value) AS (VALUES ";
    for (auto name : storedSpellings) {
        if (!field(name)) return std::nullopt;
        sql += "(?),";
    }
    sql.back() = ')';
    // One statement over the private snapshot. The raw-binding universe and
    // deduplicated candidates precede visibility; siteBoardEligibleProjectIds
    // would incorrectly discard hidden namesakes. Source-only aliases are
    // review hints, never evidence of a current batch/ordinal by themselves.
    sql += R"sql(
        , raw AS (
            SELECT c.canonical_id AS pid, b.* FROM original_site_bindings b
            JOIN project_canonical c ON c.project_id=b.project_id
        ), named AS (
            SELECT p.id AS pid, 1 AS recorded FROM projects p
             WHERE NOT EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=p.id)
               AND p.name COLLATE BINARY IN (SELECT value FROM requested)
            UNION ALL SELECT c.canonical_id, 1 FROM project_name_aliases a
              JOIN project_canonical c ON c.project_id=a.project_id
              WHERE a.name COLLATE BINARY IN (SELECT value FROM requested)
            UNION ALL SELECT pid, 0 FROM raw
              WHERE title COLLATE BINARY IN (SELECT value FROM requested)
                 OR source_intake_alias COLLATE BINARY IN (SELECT value FROM requested)
                 OR source_copy_alias COLLATE BINARY IN (SELECT value FROM requested)
        ), matched AS (SELECT pid, MAX(recorded) AS recorded FROM named GROUP BY pid)
        SELECT p.id, n.recorded, o.account_username, o.task_id, o.title, o.revision,
            COALESCE(h.round_number,1),
            o.available=1 AND o.project_id=p.id AND o.title=p.name COLLATE BINARY
            AND (SELECT COUNT(*) FROM raw WHERE pid=p.id)=1
            AND NOT EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=p.id)
            AND NOT EXISTS (SELECT 1 FROM project_deletions x WHERE x.project_id=p.id AND x.deleted_at IS NOT NULL)
            AND NOT EXISTS (SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
            AND NOT EXISTS (SELECT 1 FROM project_change_blocks k WHERE k.project_id=p.id)
            AND NOT EXISTS (SELECT 1 FROM original_site_reworks r WHERE r.old_id=p.id)
            AND (h.new_id IS NULL OR (h.account=o.account_username AND h.task_id=o.task_id
                                     AND typeof(h.round_number)='integer' AND h.round_number>=2))
            AND NOT EXISTS (SELECT 1 FROM original_site_reworks r WHERE r.account=o.account_username
                             AND r.task_id=o.task_id AND r.round_number>COALESCE(h.round_number,1)),
            o.round
        FROM matched n JOIN projects p ON p.id=n.pid
        LEFT JOIN original_site_active_projects o ON o.active_project_id=p.id
        LEFT JOIN original_site_reworks h ON h.new_id=p.id
        ORDER BY p.id)sql";
    try {
        Statement query(db,sql);
        int ordinal=0;
        for (auto name : storedSpellings) query.bind(++ordinal,name);
        IntakeReviewProjection out;
        std::size_t total=0;
        std::int64_t lastId=0;
        bool recorded=false;
        while (query.next()) {
            ++total;
            const auto id=query.integer(0);
            if (id <= lastId) return std::nullopt; // duplicate active view row, or invalid id
            lastId=id;
            if (query.text(2)!=current.account) continue;
            const auto entry=packet.find(query.text(3));
            if (entry==packet.end() || entry->second->title!=query.text(4) ||
                entry->second->revision!=query.text(5)) continue;
            // Only the matched current identity may affect this decision.
            // SQLite integer affinity and CHECK do not guarantee storage class.
            if(query.columnType(6)!=SQLITE_INTEGER||query.columnType(8)!=SQLITE_INTEGER)
                return std::nullopt;
            const auto localRound=query.integer(6);
            const auto remoteRound=query.integer(8);
            if(localRound<1||remoteRound<1)return std::nullopt;
            if(query.integer(7)!=1)continue;
            const IntakeReviewId visible{id,localRound};
            out.visible.push_back(visible);
            out.bindings.push_back({visible,std::string(query.text(2)),std::string(query.text(3)),
                                    std::string(query.text(4)),std::string(query.text(5)),remoteRound});
            recorded=query.integer(1)==1;
        }
        out.needsDisambiguation = total!=1 || out.visible.size()!=1 || !recorded;
        if(rawMatches)*rawMatches=total; // internal only; never exposed in picker evidence
        return out;
    } catch (const std::runtime_error&) {
        return std::nullopt; // missing #195 evidence must never turn into a local/auto route
    }
}


} // namespace
std::optional<std::string> OrdinalRiskCache::compare(std::string_view suffix) {
    const std::string key(suffix);
    if(const auto it=entries_.find(key);it!=entries_.end())return it->second;
    const auto result=comparisonProjectName(suffix);
    const auto size=key.size()+(result?result->size():0);
    constexpr std::size_t cap=8*1024*1024;
    if(entries_.size()<50000&&size<=cap-bytes_) {
        entries_.emplace(key,result);bytes_+=size;
    }
    return result;
}
namespace {
// A narrow *possible* explicit ordinal, never a title normalizer. Keep the
// original title; do not remove a bare numeric prefix. ASCII/fullwidth
// digits (1..3, positive), explicit punctuation and at most one space.
// No fuzzy equivalence or NFKC here: compare the remaining bytes exactly.
std::optional<std::string_view> possibleOrdinalRemainder(std::string_view title,bool looseSpaces=false) {
    auto rest=title;
    unsigned count=0,number=0;
    while(count<3 && !rest.empty()) {
        int digit=-1;std::size_t width=0;
        const auto c=static_cast<unsigned char>(rest[0]);
        if(c>='0'&&c<='9'){digit=c-'0';width=1;}
        else if(rest.size()>=3 && rest.starts_with("\xef\xbc")) {
            const auto tail=static_cast<unsigned char>(rest[2]);
            if(tail>=0x90&&tail<=0x99){digit=tail-0x90;width=3;}
        }
        if(digit<0)break;
        number=number*10+static_cast<unsigned>(digit);
        ++count;rest.remove_prefix(width);
    }
    if(!count||!number)return std::nullopt;
    constexpr std::array<std::string_view,5> markers{
        ".", "\xef\xbc\x8e", "\xe3\x80\x81", ")", "\xef\xbc\x89"};
    const auto marker=std::find_if(markers.begin(),markers.end(),
        [&rest](auto m){return rest.starts_with(m);});
    if(marker==markers.end())return std::nullopt;
    rest.remove_prefix(marker->size());
    do {
        if(rest.starts_with(" "))rest.remove_prefix(1);
        else if(rest.starts_with("\xe3\x80\x80"))rest.remove_prefix(3);
        else break;
    } while(looseSpaces);
    if(rest.empty()||rest.starts_with(" ")||rest.starts_with("\xe3\x80\x80"))return std::nullopt;
    return rest;
}
bool sameObservedBinding(const CopiedSiteTaskIdentity& o,const IntakeReviewBinding& b) {
    return o.account==b.account&&o.task==b.task&&o.title==b.title&&o.revision==b.revision;
}
bool sameIntakeBinding(const IntakeReviewBinding& a,const IntakeReviewBinding& b) {
    return a.id==b.id&&a.account==b.account&&a.task==b.task&&a.title==b.title&&
        a.revision==b.revision&&a.remoteRound==b.remoteRound;
}
// Complete current packet: actual registered active identities, not just
// a packet's self-reported cardinality. Indexed single-account read; no names
// from another account and no project status (our own ready update is allowed).
bool filePacketMatches(sqlite3* db,const SiteBoardScope& current,
                       std::span<const CopiedSiteTaskIdentity> observed,
                       std::span<const IntakeReviewBinding> expected) {
    if(expected.empty()||expected.size()!=current.taskIds.size())return false;
    std::unordered_map<std::string_view,const IntakeReviewBinding*> packet;
    std::unordered_map<std::string_view,const CopiedSiteTaskIdentity*> identity;
    for(const auto& o:observed)identity.emplace(o.task,&o);
    for(const auto& b:expected) {
        const auto o=identity.find(b.task);
        if(b.account!=current.account||o==identity.end()||!sameObservedBinding(*o->second,b)||
           !packet.emplace(b.task,&b).second)return false;
    }
    Statement rows(db,R"sql(
        SELECT o.active_project_id,o.account_username,o.task_id,o.title,o.revision,
               COALESCE(h.round_number,1),o.round
        FROM original_site_active_projects o
        LEFT JOIN original_site_reworks h ON h.new_id=o.active_project_id
        WHERE o.account_username COLLATE BINARY=? AND o.available=1
          AND o.project_id=o.active_project_id ORDER BY o.active_project_id)sql");
    rows.bind(1,current.account);
    std::size_t count=0;
    while(rows.next()) {
        const auto task=rows.text(2);const auto found=packet.find(task);
        if(found==packet.end())return false;
        const auto& b=*found->second;
        if(rows.columnType(5)!=SQLITE_INTEGER||rows.columnType(6)!=SQLITE_INTEGER)return false;
        const auto localRound=rows.integer(5);
        const auto remoteRound=rows.integer(6);
        if(localRound<1||remoteRound<1)return false;
        if(b.id.projectId!=rows.integer(0)||b.account!=rows.text(1)||
           b.title!=rows.text(3)||b.revision!=rows.text(4)||
           b.id.localReworkRound!=localRound||b.remoteRound!=remoteRound)return false;
        ++count;packet.erase(found);
    }
    return count==expected.size()&&packet.empty();
}

std::optional<IntakeReviewProjection> fileIntakeReviewOn(
        sqlite3* db,bool editable,const SiteBoardScope& current,std::uint64_t observationGeneration,
        std::span<const CopiedSiteTaskIdentity> observed,std::span<const std::string_view> storedSpellings,
        std::span<const IntakeReviewBinding> completePacket,OrdinalRiskCache* memo,
        std::size_t* rawMatches=nullptr) try {
    OrdinalRiskCache localMemo;
    if(!memo)memo=&localMemo;
    auto answer=exactIntakeReviewOn(db,editable,current,observationGeneration,observed,storedSpellings,rawMatches);
    if(answer&&!completePacket.empty()&&!filePacketMatches(db,current,observed,completePacket))return std::nullopt;
    if(!answer)return std::nullopt;
    const auto block=[&] {
        answer->visible.clear();answer->bindings.clear();answer->ordinalAliases.clear();
        answer->needsDisambiguation=true;answer->ordinalNeedsProof=true;
    };
    std::vector<const CopiedSiteTaskIdentity*> possible;
    std::vector<std::string_view> fullTitles;
    std::unordered_map<std::string,std::string> provenAliases;
#ifdef _WIN32
    std::vector<std::string> normalizedSpellings;
    bool normalizedReady=false;
#endif
    for(const auto& task:observed) {
        const auto suffix=possibleOrdinalRemainder(task.title);
        if(!suffix||std::find(storedSpellings.begin(),storedSpellings.end(),*suffix)==storedSpellings.end()) {
#ifdef _WIN32
            // Existing ICU comparison only as a blocker, never as an alias.
            // Current packet check first; hidden shaped titles are checked
            // separately by the indexed bounded source query below.
            const auto loose=possibleOrdinalRemainder(task.title,true);
            if(loose) {
                if(!normalizedReady) {
                    for(auto spelling:storedSpellings) {
                        const auto key=memo->compare(spelling);
                        if(!key){block();return answer;}
                        normalizedSpellings.push_back(*key);
                    }
                    normalizedReady=true;
                }
                const auto key=memo->compare(*loose);
                if(!key||std::find(normalizedSpellings.begin(),normalizedSpellings.end(),*key)!=normalizedSpellings.end()) {
                    block();return answer;
                }
            }
#endif
            continue;
        }
        // Exact account/generation/cardinality were already checked.
        // Limit the secondary evidence query and fail closed.
        if(possible.size()==16){block();return answer;}
        possible.push_back(&task);
        if(std::find(fullTitles.begin(),fullTitles.end(),task.title)==fullTitles.end())
            fullTitles.push_back(task.title);
    }

    // Inactive/superseded titles may not appear in the trusted current packet.
    // Query only the current account's registered bindings and immutable rework
    // title history, with a suffix/length/leading-digit prefilter. The limit is
    // applied AFTER this conservative superset filter; 17 means fail closed
    // even if some are later ruled out by the exact UTF-8 grammar. Never reveal
    // hidden title/ID, and never turn a historical spelling into a candidate.
    try {
        std::string ownSql="WITH requested(value) AS (VALUES ";
        for(auto spelling:storedSpellings) {
            (void)spelling;ownSql+="(?),";
        }
        ownSql.back()=')';
        ownSql+=R"sql(
            , owned(title,task,revision,historical,available,intake_alias) AS (
                SELECT title,task_id,revision,0,available,source_intake_alias
                FROM original_site_bindings WHERE account_username COLLATE BINARY=?
                UNION ALL
                SELECT title,task_id,revision,1,0,''
                FROM original_site_reworks WHERE account COLLATE BINARY=?
            )
            SELECT title,task,revision,historical,available,intake_alias FROM owned
            WHERE (unicode(substr(title,1,1)) BETWEEN 48 AND 57
                   OR unicode(substr(title,1,1)) BETWEEN 65296 AND 65305)
              AND EXISTS (SELECT 1 FROM requested
                          WHERE length(title)-length(value) BETWEEN 2 AND 5
                            AND substr(title,-length(value)) COLLATE BINARY=value)
            LIMIT 17)sql";
        Statement own(db,ownSql);
        int parameter=0;
        for(auto spelling:storedSpellings)own.bind(++parameter,spelling);
        own.bind(++parameter,current.account);
        own.bind(++parameter,current.account);
        std::size_t encountered=0;
        while(own.next()) {
            if(++encountered>16){block();return answer;}
            const auto title=own.text(0);
            const auto suffix=possibleOrdinalRemainder(title);
            if(!suffix||std::find(storedSpellings.begin(),storedSpellings.end(),*suffix)==storedSpellings.end())
                continue;
            if(own.integer(3)!=0||own.integer(4)!=1) {
                block();return answer; // immutable history or unavailable binding
            }
            const auto taskId=own.text(1),revision=own.text(2),alias=own.text(5);
            if(std::none_of(possible.begin(),possible.end(),[&](const auto* o) {
                return o->task==taskId&&o->title==title&&o->revision==revision;
            }) || alias!=*suffix || !provenAliases.emplace(taskId,alias).second) {
                block();return answer; // current exact intake alias required; copy/local alias not proof
            }
        }
    } catch(const std::runtime_error&) {
        return std::nullopt; // missing history/schema/proof never widens selection
    }

#ifdef _WIN32
    // History-only normalized risk. The exact fast path above remains; SQL
    // cannot implement the verified ICU NFKC/casefold/space rules, so only use
    // SQL for a conservative, account-indexed *shape* prefilter. In particular,
    // no ASCII-only lower/LIKE or guessed canonical alias. A title whose
    // explicit ASCII/fullwidth ordinal marker is followed by repeated spaces
    // is still a possible risk. A purely normalized match blocks, never adds.
    // Skip entirely when no file-write candidate is left. No data from other
    // accounts; no results exposed except the generic blocked indication.
    if(std::any_of(answer->bindings.begin(),answer->bindings.end(),[](const auto& b){
           return b.id.localReworkRound==1&&b.remoteRound==1;
       })) {
        try {
            // Avoid repeated linear scan of current packet; its normalized
            // titles were already examined. Available raw titles not proven
            // by that packet, unavailable rows and immutable history remain.
            std::unordered_map<std::string_view,const CopiedSiteTaskIdentity*> currentTasks;
            for(const auto& task:observed)currentTasks.emplace(task.task,&task);
            Statement hidden(db,R"sql(
                WITH owned(title,task,revision,historical,available) AS (
                    SELECT title,task_id,revision,0,available FROM original_site_bindings
                        WHERE account_username COLLATE BINARY=?
                    UNION ALL
                    SELECT title,task_id,revision,1,0 FROM original_site_reworks
                        WHERE account COLLATE BINARY=?
                )
                SELECT title,task,revision,historical,available FROM owned
                WHERE (unicode(substr(title,1,1)) BETWEEN 48 AND 57
                       OR unicode(substr(title,1,1)) BETWEEN 65296 AND 65305)
                  AND (instr(title,'.') BETWEEN 2 AND 4 OR instr(title,'．') BETWEEN 2 AND 4
                       OR instr(title,'、') BETWEEN 2 AND 4 OR instr(title,')') BETWEEN 2 AND 4
                       OR instr(title,'）') BETWEEN 2 AND 4)
                LIMIT 100001)sql");
            hidden.bind(1,current.account);hidden.bind(2,current.account);
            std::size_t examined=0;
            while(hidden.next()) {
                // Scope only, after shape prefilter. This is a conservative
                // resource ceiling beyond ordinary account sizes, not the
                // exact 17 possible-candidate cap or a 1k normal-account cutoff.
                // If reached, do not choose from an incomplete history. The
                // production indexed normalization path is still a later gate.
                if(++examined>100000){block();return answer;}
                const auto title=hidden.text(0),task=hidden.text(1),revision=hidden.text(2);
                const auto it=currentTasks.find(task);
                if(hidden.integer(3)==0&&hidden.integer(4)==1&&it!=currentTasks.end()&&
                   it->second->title==title&&it->second->revision==revision)continue;
                const auto loose=possibleOrdinalRemainder(title,true);
                if(!loose)continue;
                if(!normalizedReady) {
                    for(auto spelling:storedSpellings) {
                        const auto key=memo->compare(spelling);
                        if(!key){block();return answer;}
                        normalizedSpellings.push_back(*key);
                    }
                    normalizedReady=true;
                }
                const auto key=memo->compare(*loose);
                if(!key||std::find(normalizedSpellings.begin(),normalizedSpellings.end(),*key)!=normalizedSpellings.end()) {
                    block();return answer;
                }
            }
        } catch(const std::runtime_error&) {return std::nullopt;}
    }
#endif
    if(possible.empty())return answer;
    // Both projections query the same worker-owned private SQLite snapshot.
    // Reuse the actual existing raw-universe/canonical/availability/round checks;
    // do not trust a guessed ID, the packet title, batch label, or foreign row.
    const auto full=exactIntakeReviewOn(db,editable,current,observationGeneration,observed,fullTitles);
    if(!full)return std::nullopt;
    for(const auto* task:possible) {
        const auto found=std::find_if(full->bindings.begin(),full->bindings.end(),
            [task](const auto& b){return sameObservedBinding(*task,b);});
        if(found==full->bindings.end()||
           std::count_if(full->bindings.begin(),full->bindings.end(),
                         [task](const auto& b){return sameObservedBinding(*task,b);})!=1) {
            // Stale or unverified potential title cannot favor an exact namesake.
            block();return answer;
        }
        const auto alias=provenAliases.find(found->task);
        if(found->id.localReworkRound!=1||found->remoteRound!=1||alias==provenAliases.end()||
           std::none_of(answer->bindings.begin(),answer->bindings.end(),
                        [&found](const auto& b){return sameIntakeBinding(*found,b);})) {
            // Evidence only blocks. Never mint an alias, candidate, or write target.
            block();return answer;
        }
        answer->ordinalAliases.emplace_back(found->id,alias->second);
    }
    // All potential titles already have real matching stored-spelling evidence.
    // Preserve the original candidate set and require a deliberate manual choice.
    answer->needsDisambiguation=true;
    return answer;
} catch(const std::runtime_error&) { return std::nullopt; }

struct MaterialTierRisk {bool exactSeen{},historical{},normalizedConflict{};};
std::optional<std::vector<MaterialTierRisk>> materialTierRisksOn(
    sqlite3* db,std::span<const std::string_view> tiers,OrdinalRiskCache& memo) {
    std::vector<MaterialTierRisk> risks(tiers.size());
#ifdef _WIN32
    std::vector<std::string> keys;
    for(auto tier:tiers){
        const auto key=memo.compare(tier);
        if(!key)return std::nullopt;
        keys.push_back(*key);
    }
#else
    (void)memo; // Linux has only raw-spelling review; the durable Word writer is Windows-only.
#endif
    // The hidden name universe never leaves this function. An old title that
    // no longer exists as a visible project is not absence proof. A raw
    // format/case conflict is a blocker, not a normalized match or alias.
    // Bounded distinct-name scan only for the new explicit material path.
    Statement names(db,R"sql(
      WITH known(value,old) AS (
        SELECT p.name,EXISTS(SELECT 1 FROM project_merges m WHERE m.source_id=p.id) FROM projects p
        UNION ALL SELECT name,1 FROM project_name_aliases
        UNION ALL SELECT title,1 FROM original_site_reworks
        UNION ALL SELECT title,available!=1 FROM original_site_bindings
        UNION ALL SELECT source_intake_alias,available!=1 FROM original_site_bindings
        UNION ALL SELECT source_copy_alias,available!=1 FROM original_site_bindings
      )
      SELECT value,MAX(old),typeof(value) FROM known
      WHERE value IS NOT NULL AND value!='' GROUP BY value COLLATE BINARY LIMIT 50001
    )sql");
    std::size_t count=0;
    while(names.next()){
        if(++count>50000||names.text(2)!="text")return std::nullopt;
        const auto value=names.text(0);
#ifdef _WIN32
        const auto normalized=memo.compare(value);
        if(!normalized)return std::nullopt;
#endif
        for(std::size_t i=0;i<tiers.size();++i){
            if(value==tiers[i]){
                risks[i].exactSeen=true;
                risks[i].historical|=names.integer(1)!=0;
            }
#ifdef _WIN32
            else if(*normalized==keys[i])risks[i].normalizedConflict=true;
#endif
        }
    }
    return risks;
}
std::optional<IntakeReviewProjection> orderedWordMaterialReviewOn(
        sqlite3* db,bool editable,const SiteBoardScope& current,std::uint64_t generation,
        std::span<const CopiedSiteTaskIdentity> observed,std::span<const std::string_view> spellings,
        std::span<const IntakeReviewBinding> completePacket,OrdinalRiskCache* memo,FileIntakeNameMode mode) try {
    if(spellings.empty()||completePacket.empty())return std::nullopt;
    const auto expected=mode==FileIntakeNameMode::orderedOpenWordAnnotation?
        orderedOpenWordAnnotationTiers(spellings.front()):orderedManualWordTiers(spellings.front());
    if(!expected||expected->size()!=spellings.size()||
       !std::equal(expected->begin(),expected->end(),spellings.begin()))return std::nullopt;
    OrdinalRiskCache localMemo;
    if(!memo)memo=&localMemo;
    std::size_t rawCount=0;
    auto found=fileIntakeReviewOn(db,editable,current,generation,observed,spellings.first(1),
                                  completePacket,memo,&rawCount);
    if(!found)return std::nullopt; // complete current binding packet first
    const auto risks=materialTierRisksOn(db,spellings,*memo);
    if(!risks)return std::nullopt;
    for(std::size_t i=0;i<spellings.size();++i){
        if(i){
            rawCount=0;found=fileIntakeReviewOn(db,editable,current,generation,observed,spellings.subspan(i,1),
                                               completePacket,memo,&rawCount);
            if(!found)return std::nullopt;
        }
        const auto& risk=(*risks)[i];
        // Absence and denied/history/normalized conflicts have the same empty
        // outward result. In particular, NEVER prefer a shorter title when
        // an unavailable/foreign historical full spelling exists.
        if(risk.historical||risk.normalizedConflict||found->ordinalNeedsProof)return IntakeReviewProjection{};
        if(!rawCount){
            if(risk.exactSeen)return IntakeReviewProjection{};
            continue;
        }
        if(rawCount!=found->visible.size()||found->bindings.size()!=found->visible.size())
            return IntakeReviewProjection{};
        if(mode==FileIntakeNameMode::orderedOpenWordAnnotation&&
           openWordAnnotationVersionConflict(spellings.front(),spellings[i]))
            return IntakeReviewProjection{};
        for(const auto& binding:found->bindings){
            if(binding.id.localReworkRound!=1||binding.remoteRound!=1)return IntakeReviewProjection{};
            // Exact registered title or existing proven ordinal alias only.
            // Never create a new alias from an old title or source copy hint.
            if(binding.title!=spellings[i]&&(mode==FileIntakeNameMode::orderedOpenWordAnnotation||
                std::none_of(found->ordinalAliases.begin(),found->ordinalAliases.end(),
                [&](const auto& a){return a.first==binding.id&&a.second==spellings[i];})))
                return IntakeReviewProjection{};
        }
        found->needsDisambiguation=true; // always require explicit stable project ID
        return found; // literal tier wins; no lower-name candidates are added
    }
    return IntakeReviewProjection{};
}catch(const std::runtime_error&){return std::nullopt;}
} // namespace

std::optional<IntakeReviewProjection> ProjectStore::projectFileIntakeReview(
        const SiteBoardScope& current,std::uint64_t generation,
        std::span<const CopiedSiteTaskIdentity> observed,std::span<const std::string_view> spellings,
        std::span<const IntakeReviewBinding> completePacket,OrdinalRiskCache* memo,FileIntakeNameMode mode) const {
    if(mode==FileIntakeNameMode::orderedKnownWordMaterialTail||mode==FileIntakeNameMode::orderedOpenWordAnnotation)
        return orderedWordMaterialReviewOn(connection_.get(),canEdit(),current,generation,observed,spellings,completePacket,memo,mode);
    return fileIntakeReviewOn(connection_.get(),canEdit(),current,generation,observed,spellings,completePacket,memo);
}
std::optional<IntakeReviewProjection> projectFileIntakeReviewInTransaction(
    sqlite3* db,const SiteBoardScope& current,std::uint64_t generation,std::int64_t serial,
    std::span<const CopiedSiteTaskIdentity> observed,std::span<const std::string_view> spellings,
    std::span<const IntakeReviewBinding> completePacket,OrdinalRiskCache* memo,FileIntakeNameMode mode) try {
    if(!db||sqlite3_get_autocommit(db)||generation==0||serial<1||completePacket.empty())return std::nullopt;
    Statement marker(db,R"sql(
        SELECT root FROM wb_cpp_intake_fixture_scope WHERE singleton=1 AND kind='anonymous-copy-redrop-v2'
        AND account COLLATE BINARY=? AND generation=? AND serial=? AND complete=1)sql");
    marker.bind(1,current.account);marker.bind(2,static_cast<std::int64_t>(generation));marker.bind(3,serial);
    if(!marker.next())return std::nullopt;
    auto root=std::filesystem::u8path(marker.text(0));root.make_preferred();
    const auto* name=sqlite3_db_filename(db,"main");
    if(marker.next()||!name||!*name||!root.is_absolute()||root!=root.lexically_normal()||
       !root.filename().string().starts_with("cpp-intake-fixture-"))return std::nullopt;
    auto actual=std::filesystem::u8path(name);actual.make_preferred();
    if(actual!=root/"fixture.sqlite")return std::nullopt;
    if(mode==FileIntakeNameMode::orderedKnownWordMaterialTail||mode==FileIntakeNameMode::orderedOpenWordAnnotation)
        return orderedWordMaterialReviewOn(db,true,current,generation,observed,spellings,completePacket,memo,mode);
    return fileIntakeReviewOn(db,true,current,generation,observed,spellings,completePacket,memo);
} catch(...) {return std::nullopt;}

std::optional<ProjectNamePreview> ProjectStore::previewNormalizedProjectName(
    std::int64_t sourceId, std::string_view name, const SiteBoardScope* scope) const {
    if (!canEdit() || sourceId <= 0) return std::nullopt;
    const auto visible = scope
        ? siteBoardEligibleProjectIds(scope->account, scope->complete, scope->taskIds)
        : siteBoardEligibleProjectIds({}, false, {});
    if (!std::binary_search(visible.begin(), visible.end(), sourceId)) return std::nullopt;
    const auto key = comparisonProjectName(name);
    ProjectNamePreview preview{key.has_value(), {}};
    Statement rows(connection_.get(), R"sql(
        SELECT p.id, p.name,
            EXISTS(SELECT 1 FROM project_merges m WHERE m.source_id=p.id),
            EXISTS(SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
            OR EXISTS(SELECT 1 FROM project_deletions x WHERE x.project_id=p.id)
            OR EXISTS(SELECT 1 FROM project_change_blocks b WHERE b.project_id=p.id)
        FROM projects p ORDER BY p.id
    )sql");
    bool sourceFound = false;
    while (rows.next()) {
        const auto id = rows.integer(0);
        if (!std::binary_search(visible.begin(), visible.end(), id)) continue;
        const bool merged = rows.integer(2) != 0;
        const bool blocked = rows.integer(3) != 0;
        if (id == sourceId) {
            if (merged || blocked) return std::nullopt;
            sourceFound = true;
        } else if (key && !merged) {
            auto stored = rows.text(1);
            const auto candidateKey = comparisonProjectName(stored);
            if (!candidateKey) preview.complete = false;
            else if (*candidateKey == *key) preview.candidates.push_back({id, blocked, std::move(stored)});
        }
    }
    if (!sourceFound) return std::nullopt;
    return preview;
}

// Reverse the immutable merge links from the two verified live roots only. Keep the
// canonical root AND physical owner, including for shared ZIPs and historical files.
static std::string registeredMergeEvidence(sqlite3* db, std::int64_t source, std::int64_t target,
                                           const SiteBoardScope& scope) {
    constexpr auto family = R"sql(WITH RECURSIVE f(root,id) AS (
        SELECT ?1,?1 UNION SELECT ?2,?2 UNION
        SELECT f.root,m.source_id FROM f JOIN project_merges m ON m.target_id=f.id LIMIT 4097)
        )sql";
    std::string evidence;
    size_t rowCount=0;
    auto capture=[&](const char* sql) {
        Statement rows(db,std::string(family)+sql+" LIMIT 4097");
        rows.bind(1,source); rows.bind(2,target);
        evidence += 'S';
        while (rows.next()) {
            if (++rowCount>4096) throw std::runtime_error("Too many records to confirm.");
            rows.appendEvidenceRow(evidence);
        }
    };
    capture("SELECT root,id FROM f ORDER BY root,id");
    const auto tasks=exportScopeTasks(scope);
    Statement bindings(db,std::string(family)+
        "SELECT b.account_username,b.task_id,f.root,b.project_id,b.title,b.revision,b.stage,b.round,"
        "b.return_revision,b.available,b.source_batch_id,b.source_batch_name,b.source_urgency "
        "FROM f JOIN original_site_bindings b ON b.project_id=f.id ORDER BY f.root,b.project_id LIMIT 4097");
    bindings.bind(1,source); bindings.bind(2,target);
    evidence += 'S';
    while (bindings.next()) {
        if (++rowCount>4096 || bindings.text(0)!=scope.account ||
            !std::binary_search(tasks.begin(),tasks.end(),bindings.text(1)))
            throw std::runtime_error("Unverified historical project owner.");
        bindings.appendEvidenceRow(evidence);
    }
    capture("SELECT f.root,l.project_id,l.task_id FROM f JOIN site_task_project_links l "
            "ON l.project_id=f.id ORDER BY f.root,l.project_id,l.task_id");
    capture("SELECT f.root,w.id,w.project_id,w.source_path,w.path,w.filename,w.size,w.sha256,w.mtime_ns,w.created_at "
            "FROM f JOIN work_files w ON w.project_id=f.id ORDER BY f.root,w.id");
    capture("SELECT f.root,f.id,z.id,z.project_id,z.path,z.filename,z.size,z.sha256,z.mtime_ns,z.created_at "
            "FROM f JOIN zip_project_links l ON l.project_id=f.id "
            "JOIN zips z ON z.id=l.zip_id ORDER BY f.root,f.id,z.id");
    capture("SELECT f.root,e.id,e.project_id,e.project_name,e.batch_name,e.kind,e.zip_id,e.archive_path,"
            "e.archive_signature,e.occurred_at,e.legacy_source_key FROM f JOIN delivery_events e "
            "ON e.project_id=f.id ORDER BY f.root,e.id");
    capture("SELECT f.root,a.* FROM f JOIN delivery_events e ON e.project_id=f.id "
            "JOIN delivery_event_actions a ON a.event_id=e.id ORDER BY f.root,a.id");
    capture("SELECT f.root,a.* FROM f JOIN project_delivery_count_actions a ON a.project_id=f.id ORDER BY f.root,a.id");
    capture("SELECT f.root,m.* FROM f JOIN project_delivery_history_markers m ON m.project_id=f.id ORDER BY f.root,m.id");
    // Archive and document-history tables are created lazily by the Python modules.
    auto optional=[&](const char* name,const char* sql) {
        Statement table(db,"SELECT type FROM sqlite_master WHERE name=?");
        table.bind(1,name);
        if (!table.next()) { evidence += 'A'; return; }
        if (table.text(0)!="table") throw std::runtime_error("Unexpected evidence schema.");
        capture(sql);
    };
    optional("project_delivery_archives","SELECT f.root,a.* FROM f JOIN project_delivery_archives a "
             "ON a.project_id=f.id ORDER BY f.root,a.id");
    optional("project_workspaces","SELECT f.root,w.project_id,w.path,w.group_path,w.batch_id FROM f "
             "JOIN project_workspaces w ON w.project_id=f.id ORDER BY f.root,w.project_id");
    optional("work_file_supersessions","SELECT f.root,s.* FROM f JOIN work_files w ON w.project_id=f.id "
             "JOIN work_file_supersessions s ON s.old_file_id=w.id ORDER BY f.root,s.old_file_id");
    return evidence;
}

std::optional<FrozenProjectMergePair> ProjectStore::freezeProjectMergePair(
    std::int64_t sourceId, std::int64_t targetId, std::string_view name, const SiteBoardScope& scope) const {
    if (!scope.complete || scope.account.empty() || !scope.sessionGeneration.value_or(0) ||
        sourceId <= 0 || targetId <= 0 || sourceId == targetId) return std::nullopt;
    try {
        auto* db = connection_.get();
        const ReadSnapshot snapshot(db);
        const auto preview = previewNormalizedProjectName(sourceId, name, &scope);
        if (!preview || !preview->complete ||
            std::none_of(preview->candidates.begin(), preview->candidates.end(),
                [targetId](const auto& c) { return c.id == targetId && !c.blocked; })) return std::nullopt;
        Statement rows(db, R"sql(
            SELECT p.id,p.name,p.status,COALESCE(d.notes,''),COALESCE(d.due_date,'')
            FROM projects p LEFT JOIN project_details d ON d.project_id=p.id
            WHERE p.id IN (?,?)
        )sql");
        rows.bind(1, sourceId);
        rows.bind(2, targetId);
        FrozenProjectMergePair pair;
        while (rows.next()) {
            const auto id = rows.integer(0);
            auto& item = id == sourceId ? pair.source_ : pair.target_;
            item = {id, rows.text(1), rows.text(2), rows.text(3), rows.text(4)};
        }
        if (pair.source_.id != sourceId || pair.target_.id != targetId) return std::nullopt;
        pair.account_ = scope.account;
        pair.generation_ = *scope.sessionGeneration;
        pair.taskIds_ = exportScopeTasks(scope);
        pair.proposedName_ = name;
        pair.candidates_ = preview->candidates;
        pair.registeredEvidence_ = registeredMergeEvidence(db,sourceId,targetId,scope);
        return pair;
    } catch (const std::runtime_error&) {
        return std::nullopt;
    }
}

bool ProjectStore::recheckProjectMergePair(
    const FrozenProjectMergePair& pair, const SiteBoardScope& scope) const {
    if (!scope.complete || scope.account != pair.account_ ||
        scope.sessionGeneration != pair.generation_ || exportScopeTasks(scope) != pair.taskIds_) return false;
    const auto current = freezeProjectMergePair(pair.source_.id, pair.target_.id, pair.proposedName_, scope);
    return current && current->source_ == pair.source_ && current->target_ == pair.target_ &&
        current->candidates_ == pair.candidates_ && current->registeredEvidence_ == pair.registeredEvidence_;
}

bool ProjectStore::verifyRegisteredMergeWorkFiles(
    const FrozenProjectMergePair& pair, const SiteBoardScope& scope,
    const std::filesystem::path& allowedRoot, std::stop_token stop) const {
    if (stop.stop_requested() || !validLocalPath(allowedRoot) || !allowedRoot.has_relative_path() ||
        !recheckProjectMergePair(pair, scope)) return false;
    try {
        {
            auto* db = connection_.get();
            const ReadSnapshot snapshot(db);
            Statement roots(db, R"sql(
                SELECT path FROM project_workspaces WHERE project_id IN (?,?) ORDER BY project_id
            )sql");
            roots.bind(1,pair.source_.id);
            roots.bind(2,pair.target_.id);
            std::optional<std::filesystem::path> firstRoot;
            while (roots.next()) {
                auto candidate = std::filesystem::u8path(roots.text(0));
                if (!strictLocalChild(allowedRoot, candidate) ||
                    (firstRoot && workspaceRootsOverlap(*firstRoot, candidate))) return false;
                firstRoot = std::move(candidate);
            }
            Statement rows(db, R"sql(
                SELECT p.path,w.path,w.size,w.sha256 FROM work_files w
                LEFT JOIN project_workspaces p ON p.project_id=w.project_id
                WHERE w.project_id IN (?,?) ORDER BY w.id LIMIT 4097
            )sql");
            rows.bind(1,pair.source_.id);
            rows.bind(2,pair.target_.id);
            std::size_t count = 0;
            while (rows.next()) {
                if (stop.stop_requested() || ++count > 4096) return false;
                const auto workspace = std::filesystem::u8path(rows.text(0));
                const auto file = std::filesystem::u8path(rows.text(1));
                const auto bytes = rows.integer(2);
                // A matching hash does not prove ownership if another path is
                // hard-linked to the same file.
                if (!strictLocalChild(allowedRoot, workspace) ||
                    checkScopedFile(workspace,file,bytes) != FileCheck::regular ||
                    !matchesUnaliasedMergeWorkFile(file,bytes,rows.text(3),stop)) return false;
            }
        }
        return !stop.stop_requested() && recheckProjectMergePair(pair, scope);
    } catch (const std::exception&) {
        return false;
    }
}

std::optional<VerifiedMergeWorkPlan> ProjectStore::planRegisteredMergeWorkFiles(
    const FrozenProjectMergePair& pair, const SiteBoardScope& scope,
    const std::filesystem::path& allowedRoot, std::stop_token stop) const
{
#ifdef _WIN32
    if (stop.stop_requested() || !allowedRoot.has_relative_path() ||
        !recheckProjectMergePair(pair, scope)) return std::nullopt;
    try {
        auto* db = connection_.get();
        VerifiedMergeWorkPlan plan;
        std::filesystem::path sourceRoot, targetRoot;
        const auto directory = [&](const std::filesystem::path& path) {
            if (!strictLocalChild(allowedRoot, path)) return false;
            auto current = path.root_path();
            for (const auto& part : path.relative_path()) {
                current /= part;
                const auto attr = GetFileAttributesW(current.c_str());
                if (attr == INVALID_FILE_ATTRIBUTES || !(attr & FILE_ATTRIBUTE_DIRECTORY) ||
                    (attr & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE))) return false;
            }
            return true;
        };
        {
            const ReadSnapshot snapshot(db);
            Statement roots(db, "SELECT project_id,path FROM project_workspaces WHERE project_id IN (?,?)");
            roots.bind(1, pair.source_.id);
            roots.bind(2, pair.target_.id);
            while (roots.next()) {
                auto& root = roots.integer(0) == pair.source_.id ? sourceRoot : targetRoot;
                if (!root.empty()) return std::nullopt;
                root = std::filesystem::u8path(roots.text(1));
                if (!directory(root)) return std::nullopt;
            }
            if (sourceRoot.empty() || targetRoot.empty() || workspaceRootsOverlap(sourceRoot, targetRoot))
                return std::nullopt;

            Statement table(db, "SELECT type FROM sqlite_master WHERE name='work_file_supersessions'");
            const bool hasHistory = table.next();
            if (hasHistory && table.text(0) != "table") return std::nullopt;
            if (hasHistory) {
                Statement invalid(db, R"sql(
                    SELECT 1 FROM work_file_supersessions s
                    JOIN work_files w ON w.id=s.old_file_id
                    LEFT JOIN work_files n ON n.id=s.new_file_id
                    WHERE w.project_id IN (?,?) AND s.new_file_id IS NOT NULL
                      AND (n.id IS NULL OR n.project_id<>w.project_id OR n.id=w.id) LIMIT 1
                )sql");
                invalid.bind(1, pair.source_.id);
                invalid.bind(2, pair.target_.id);
                if (invalid.next()) return std::nullopt;
            }
            const std::string sql = std::string(
                "SELECT w.id,w.project_id,w.path,w.size,w.sha256 FROM work_files w WHERE w.project_id IN (?,?) ") +
                (hasHistory ? "AND NOT EXISTS (SELECT 1 FROM work_file_supersessions s WHERE s.old_file_id=w.id) " : "") +
                "ORDER BY w.id LIMIT 4097";
            Statement rows(db, sql.c_str());
            rows.bind(1, pair.source_.id);
            rows.bind(2, pair.target_.id);
            std::vector<std::filesystem::path> occupied;
            while (rows.next()) {
                if (stop.stop_requested() || plan.leases_.size() >= 4096) return std::nullopt;
                const auto id = rows.integer(0);
                const auto owner = rows.integer(1);
                const auto path = std::filesystem::u8path(rows.text(2));
                const auto size = rows.integer(3);
                auto digest = rows.text(4);
                const auto& root = owner == pair.source_.id ? sourceRoot : targetRoot;
                if (id <= 0 || checkScopedFile(root, path, size) != FileCheck::regular) return std::nullopt;
                auto lease = retainVerifiedMergeWorkFile(path, size, digest, stop);
                if (!lease) return std::nullopt;
                plan.leases_.push_back(std::move(lease));
                if (owner == pair.source_.id) {
                    if (path.parent_path() != sourceRoot) return std::nullopt;
                    auto destination = targetRoot / path.filename();
                    plan.moves_.push_back({id, owner, pair.target_.id, size, path,
                                           std::move(destination), std::move(digest)});
                } else {
                    occupied.push_back(path);
                }
            }
            if (plan.moves_.empty()) return std::nullopt;
            for (const auto& entry : plan.moves_) {
                if (stop.stop_requested() ||
                    std::any_of(occupied.begin(), occupied.end(), [&](const auto& used) {
                        return workspaceRootsOverlap(used, entry.destination);
                    })) return std::nullopt;
                occupied.push_back(entry.destination);
            }
        }
        if (!recheckProjectMergePair(pair, scope) || !directory(sourceRoot) || !directory(targetRoot) ||
            std::any_of(plan.moves_.begin(), plan.moves_.end(), [&](const auto& entry) {
                return checkScopedFile(targetRoot, entry.destination, entry.size) != FileCheck::missing;
            }) || stop.stop_requested()) return std::nullopt;
        return plan;
    } catch (const std::exception&) {
        return std::nullopt;
    }
#else
    (void)pair; (void)scope; (void)allowedRoot; (void)stop;
    return std::nullopt;
#endif
}

ZipDeliverySource ProjectStore::previewZipDelivery(std::int64_t projectId,
                                                    const std::filesystem::path& allowedRoot) const {
    using State = ZipDeliverySourceState;
    if (!editable_ || projectId <= 0) return {State::notReady, std::nullopt};
    Statement project(connection_.get(), R"sql(
        SELECT p.status,
          EXISTS (SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
          OR EXISTS (SELECT 1 FROM project_deletions d WHERE d.project_id=p.id)
          OR EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=p.id)
          OR EXISTS (SELECT 1 FROM project_change_blocks b WHERE b.project_id=p.id)
        FROM projects p WHERE p.id=?
    )sql");
    project.bind(1, projectId);
    if (!project.next() || parseStatus(project.text(0)) != Status::ready || project.integer(1))
        return {State::notReady, std::nullopt};
    Statement workspaces(connection_.get(), "SELECT 1 FROM project_workspaces WHERE project_id=?");
    workspaces.bind(1, projectId);
    if (workspaces.next()) return {State::workspaceNeedsReview, std::nullopt};
    Statement zips(connection_.get(), R"sql(
        SELECT z.id,z.path,z.size FROM zips z
        JOIN zip_project_links l ON l.zip_id=z.id
        LEFT JOIN zip_bundles b ON b.zip_id=z.id
        WHERE l.project_id=? AND COALESCE(b.match_state,'matched')='matched'
        ORDER BY z.id
    )sql");
    zips.bind(1, projectId);
    std::optional<std::int64_t> chosen;
    bool multiple = false;
    while (zips.next()) {
        const auto result = checkCandidate(allowedRoot, std::filesystem::u8path(zips.text(1)), zips.integer(2));
        if (result == FileCheck::unsafe) return {State::unsafe, std::nullopt};
        if (result == FileCheck::missing) continue;
        if (chosen) multiple = true;
        chosen = zips.integer(0);
    }
    if (multiple) return {State::ambiguous, std::nullopt};
    return chosen ? ZipDeliverySource{State::singleZip, chosen}
                  : ZipDeliverySource{State::noFiles, std::nullopt};
}

bool ProjectStore::verifyZipDeliverySource(std::int64_t projectId, std::int64_t selectedZip,
                                           const std::filesystem::path& allowedRoot,
                                           std::stop_token stop) const {
    if (stop.stop_requested() || selectedZip <= 0) return false;
    const auto source = previewZipDelivery(projectId, allowedRoot);
    if (source.state != ZipDeliverySourceState::singleZip || source.zipId != selectedZip) return false;
    Statement row(connection_.get(), "SELECT path,size,sha256 FROM zips WHERE id=?");
    row.bind(1, selectedZip);
    if (!row.next()) return false;
    auto file = std::filesystem::u8path(row.text(0));
    return matchesRecordedZipBytes(file.make_preferred(), row.integer(1), row.text(2), stop);
}

std::vector<std::int64_t> ProjectStore::startCopiedProjects(std::span<const std::int64_t> ids) {
    if (!canEdit() || ids.empty() || ids.size() > 500 ||
        std::any_of(ids.begin(), ids.end(), [](auto id) { return id <= 0; })) return {};

    std::unordered_set<std::int64_t> seen;
    std::vector<std::int64_t> selected;
    selected.reserve(ids.size());
    for (const auto id : ids) {
        if (!seen.insert(id).second) continue;
        const auto collaboration = collaborationByProject_.find(id);
        if (collaboration != collaborationByProject_.end() &&
            (collaboration->second == SyncState::pending || collaboration->second == SyncState::review)) continue;
        selected.push_back(id);
    }
    if (selected.empty()) return {};

    auto* connection = connection_.get();
    WriteTransaction transaction(connection);
    std::unordered_set<std::int64_t> changed;
    {
        Statement update(connection, R"sql(
            UPDATE projects SET status=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE status=? AND delivered_at IS NULL AND delivered_zip_id IS NULL
              AND NOT EXISTS (SELECT 1 FROM project_details d WHERE d.project_id=projects.id AND d.archived_at IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM project_deletions d WHERE d.project_id=projects.id)
              AND NOT EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=projects.id)
              AND NOT EXISTS (SELECT 1 FROM project_change_blocks b WHERE b.project_id=projects.id)
              AND projects.id IN (
        )sql" + placeholders(selected.size()) + ") RETURNING id");
        update.bind(1, editableStatusName(Status::active));
        update.bind(2, editableStatusName(Status::pending));
        bindIds(update, selected, 3);
        while (update.next()) changed.insert(update.integer(0));
    }
    std::erase_if(selected, [&](auto id) { return !changed.contains(id); });
    transaction.commit();
    return selected;
}

ProjectDetails ProjectStore::readProjectDetails(std::int64_t id) const {
    if (id <= 0) throw std::invalid_argument("项目编号无效。");
    Statement row(connection_.get(), R"sql(
        SELECT d.notes,d.due_date FROM projects p
        LEFT JOIN project_details d ON d.project_id=p.id WHERE p.id=?
    )sql");
    row.bind(1, id);
    if (!row.next()) throw std::out_of_range("项目不存在，请刷新列表。");
    auto due = row.text(1);
    return {row.text(0), due.empty() ? std::nullopt : std::optional{std::move(due)}};
}

static bool validDetailsNote(std::string_view value) {
    if (value.size() > 40000) return false;
    std::size_t count = 0;
    for (std::size_t i = 0; i < value.size();) {
        if (++count > 10000) return false;
        const auto head = static_cast<unsigned char>(value[i++]);
        if (head <= 0x7F) continue;
        const auto extra = head < 0xE0 ? 1u : head < 0xF0 ? 2u : 3u;
        if (head < 0xC2 || head > 0xF4 || extra > value.size() - i) return false;
        const auto next = static_cast<unsigned char>(value[i]);
        if ((head == 0xE0 && next < 0xA0) || (head == 0xED && next >= 0xA0) ||
            (head == 0xF0 && next < 0x90) || (head == 0xF4 && next >= 0x90)) return false;
        for (std::size_t j = 0; j < extra; ++j)
            if ((static_cast<unsigned char>(value[i++]) & 0xC0) != 0x80) return false;
    }
    return true;
}

void ProjectStore::updateProjectDetails(std::int64_t id, const ProjectDetails& details) {
    if (!canEdit()) throw std::invalid_argument("未标记版本的数据库仅可浏览，不可编辑项目详情。");
    validateProjectIds(std::span<const std::int64_t>(&id, 1));
    if (!validDetailsNote(details.notes))
        throw std::invalid_argument("备注需要有效文本，且不能超过 10,000 个字符。");
    const bool hasDue = details.dueDate && !details.dueDate->empty();
    if (hasDue && (details.dueDate->size() != 10 ||
            projectExportBeijingDate(*details.dueDate + "T00:00Z") != *details.dueDate))
        throw std::invalid_argument("截止日期必须是有效的 YYYY-MM-DD 日期。");
    auto* connection = connection_.get();
    WriteTransaction transaction(connection);
    {
        Statement editable(connection, R"sql(
            SELECT EXISTS (SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
                OR EXISTS (SELECT 1 FROM project_deletions x WHERE x.project_id=p.id)
                OR EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=p.id)
                OR EXISTS (SELECT 1 FROM project_change_blocks b WHERE b.project_id=p.id)
            FROM projects p WHERE p.id=?
        )sql");
        editable.bind(1, id);
        if (!editable.next()) throw std::out_of_range("项目不存在，请刷新列表。");
        if (editable.integer(0)) throw std::invalid_argument("请先恢复项目，再编辑项目详情。");
    }
    Statement detailsUpdate(connection, R"sql(
        INSERT INTO project_details(project_id,notes,due_date) VALUES (?,?,?)
        ON CONFLICT(project_id) DO UPDATE SET notes=excluded.notes,due_date=excluded.due_date
    )sql");
    detailsUpdate.bind(1, id);
    detailsUpdate.bind(2, details.notes);
    if (hasDue) detailsUpdate.bind(3, *details.dueDate);
    else detailsUpdate.bindNull(3);
    detailsUpdate.next();
    Statement stamp(connection, "UPDATE projects SET updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?");
    stamp.bind(1, id);
    stamp.next();
    transaction.commit();
}

void ProjectStore::setProjectStatus(std::span<const std::int64_t> ids, Status target,
                                    std::span<const std::int64_t> confirmedDelivered) {
    if (!canEdit()) {
        throw std::invalid_argument("未标记版本的数据库仅可浏览，不可修改状态。");
    }
    validateProjectIds(ids);
    for (const auto project : ids) {
        const auto item = collaborationByProject_.find(project);
        if (item != collaborationByProject_.end() &&
            (item->second == SyncState::pending || item->second == SyncState::review)) {
            throw std::invalid_argument("所选项目含未确认的协作交付，请先核对后再改状态。");
        }
    }
    const auto targetName = editableStatusName(target);
    const std::unordered_set<std::int64_t> permitted(confirmedDelivered.begin(), confirmedDelivered.end());
    const auto inClause = placeholders(ids.size());
    auto* connection = connection_.get();
    WriteTransaction transaction(connection);
    {
        Statement checks(connection, R"sql(
            SELECT p.id, p.status,
                EXISTS (SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
                OR EXISTS (SELECT 1 FROM project_deletions x WHERE x.project_id=p.id)
                OR EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=p.id)
                OR EXISTS (SELECT 1 FROM project_change_blocks b WHERE b.project_id=p.id)
            FROM projects p WHERE p.id IN (
        )sql" + inClause + ")");
        bindIds(checks, ids, 1);
        std::size_t count = 0;
        while (checks.next()) {
            if (checks.integer(2) != 0) {
                throw std::runtime_error("所选项目中有已归档、已删除、已合并或等待目录恢复的项目。");
            }
            if (parseStatus(checks.text(1)) == Status::delivered && !permitted.contains(checks.integer(0))) {
                throw std::runtime_error("所选项目中有未经确认的已交付项目，请核对后再试。");
            }
            ++count;
        }
        if (count != ids.size()) {
            throw std::runtime_error("部分所选项目已不存在，请刷新清单。");
        }
    }

    Statement update(connection, R"sql(
        UPDATE projects SET status=?, delivered_at=NULL, delivered_zip_id=NULL,
            updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id IN (
    )sql" + inClause + ")");
    update.bind(1, targetName);
    bindIds(update, ids, 2);
    update.next();
    if (sqlite3_changes(connection) != static_cast<int>(ids.size())) {
        throw std::runtime_error("批量状态写入不完整，已撤销本次操作。");
    }
    transaction.commit();
}

bool ProjectStore::verifiesCopiedSiteStart(std::int64_t projectId, const CopiedSiteTaskIdentity& observed) const {
    const auto bounded = [](std::string_view value, std::size_t limit) {
        return !value.empty() && value.size() <= limit && value.find('\0') == std::string_view::npos;
    };
    if (!canEdit() || projectId <= 0 || !bounded(observed.account, 255) || !bounded(observed.task, 32) ||
        !bounded(observed.title, 512) || !bounded(observed.revision, 2048)) return false;
    const auto state = collaborationByProject_.find(projectId);
    if (state != collaborationByProject_.end() &&
        (state->second == SyncState::pending || state->second == SyncState::review)) return false;
    try {
        Statement row(connection_.get(), R"sql(
            SELECT p.id FROM projects p
            JOIN original_site_active_projects b ON b.active_project_id=p.id AND b.project_id=p.id
            WHERE p.id=? AND p.status='开发中' AND p.delivered_at IS NULL AND p.delivered_zip_id IS NULL
              AND b.available=1 AND b.round=1 AND b.return_revision='' AND b.stage='待制作'
              AND b.account_username=? AND b.task_id=? AND b.title=? AND b.revision=?
              AND NOT EXISTS (SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM project_deletions d WHERE d.project_id=p.id)
              AND NOT EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=p.id)
              AND NOT EXISTS (SELECT 1 FROM project_change_blocks x WHERE x.project_id=p.id)
              AND NOT EXISTS (SELECT 1 FROM original_site_deliveries r
                              WHERE r.project_id=p.id AND r.status IN ('pending','needs_check','completed'))
        )sql");
        row.bind(1, projectId);
        row.bind(2, observed.account);
        row.bind(3, observed.task);
        row.bind(4, observed.title);
        row.bind(5, observed.revision);
        return row.next() && row.integer(0) == projectId && !row.next();
    } catch (const std::exception&) {
        return false; // Unrecognized or unavailable local state never proves a site write.
    }
}

std::int64_t ProjectStore::latestDeliveryEventId(std::int64_t projectId) const {
    Statement latest(connection_.get(), "SELECT coalesce(max(id),0) FROM delivery_events WHERE project_id=?");
    latest.bind(1, projectId);
    return latest.next() ? latest.integer(0) : 0;
}

std::optional<std::int64_t> ProjectStore::currentZipDeliveryEvent(std::int64_t projectId, std::int64_t zipId,
                                                                std::int64_t afterEvent) const {
    if (projectId <= 0 || zipId <= 0 || afterEvent < 0) return {};
    Statement check(connection_.get(), R"sql(
        SELECT e.id FROM delivery_events e JOIN projects p ON p.id=e.project_id
        WHERE p.id=? AND e.zip_id=? AND e.id>? AND p.status='已交付' AND e.kind='manual-zip'
          AND p.delivered_zip_id=e.zip_id AND e.id=(
              SELECT max(past.id) FROM delivery_events past WHERE past.project_id=p.id
          )
    )sql");
    check.bind(1, projectId);
    check.bind(2, zipId);
    check.bind(3, afterEvent);
    return check.next() ? std::optional{check.integer(0)} : std::nullopt;
}

std::optional<VerifiedSiteDelivery> ProjectStore::verifyPendingZipSiteDelivery(
    std::int64_t projectId, std::int64_t zipId, std::int64_t eventId,
    const std::filesystem::path& archiveRoot) const
{
    if (projectId <= 0 || zipId <= 0 || eventId <= 0 || !validLocalPath(archiveRoot)) return {};
    const auto read = [&]() -> std::optional<std::tuple<VerifiedSiteDelivery, std::string, std::int64_t, std::string>> {
        Statement row(connection_.get(), R"sql(
          SELECT b.round,b.account_username,b.task_id,s.title,b.revision,e.archive_path,z.size,z.sha256,b.return_revision
          FROM delivery_events e JOIN projects p ON p.id=e.project_id
          JOIN zips z ON z.id=e.zip_id
          JOIN original_site_deliveries s ON s.event_id=e.id
          JOIN original_site_active_projects b ON b.project_id=s.project_id AND b.active_project_id=p.id
          LEFT JOIN project_details d ON d.project_id=p.id
          WHERE p.id=? AND e.zip_id=? AND e.id=? AND e.kind='manual-zip'
            AND p.status='已交付' AND p.delivered_zip_id=e.zip_id AND p.delivered_at=e.occurred_at
            AND e.id=(SELECT max(id) FROM delivery_events WHERE project_id=p.id)
            AND NOT COALESCE((SELECT voided FROM delivery_event_actions WHERE event_id=e.id
                              ORDER BY id DESC LIMIT 1),0)
            AND NOT EXISTS(SELECT 1 FROM project_merges WHERE target_id=p.id AND created_at>=e.occurred_at)
            AND NOT EXISTS(SELECT 1 FROM project_deletions WHERE project_id=p.id)
            AND NOT EXISTS(SELECT 1 FROM project_change_blocks WHERE project_id=p.id)
            AND d.archived_at IS NULL AND b.available=1 AND b.round=s.round AND b.title=s.title
            AND b.return_revision=s.return_revision AND s.status='pending' AND s.claim_token=''
            AND (s.approved_revision='' OR (s.approved_revision=b.revision AND b.return_revision=''))
            AND NOT EXISTS(SELECT 1 FROM original_site_deliveries old JOIN original_site_bindings other
                           ON other.project_id=old.project_id WHERE other.task_id=b.task_id
                          AND old.event_id<>e.id AND (old.status='needs_check' OR
                            (old.status='completed' AND (other.account_username<>b.account_username OR old.round>=b.round))))
        )sql");
        row.bind(1, projectId);
        row.bind(2, zipId);
        row.bind(3, eventId);
        if (!row.next()) return {};
        return std::tuple(VerifiedSiteDelivery{eventId,row.integer(0),row.text(1),row.text(2),row.text(3),row.text(4),row.text(8)},
                          row.text(5),row.integer(6),row.text(7));
    };
    try {
        const auto original = read();
        if (!original) return {};
        const auto& [proof, file, bytes, digest] = *original;
        const auto archive = std::filesystem::u8path(file);
        if (proof.account.empty() || proof.task.empty() || proof.title.empty() || proof.revision.empty() ||
                checkCandidate(archiveRoot, archive, bytes) != FileCheck::regular ||
                !matchesRecordedZipBytes(archive, bytes, digest)) return {};
        return proof;
    } catch (const std::exception&) {
        return {}; // Unrecognized older schema or unavailable bytes cannot approve a write.
    }
}

std::optional<VerifiedSiteDelivery> ProjectStore::verifyPendingFileSiteDelivery(
    std::int64_t projectId, std::int64_t eventId, const TrialArchiveVerifier& verify) const
{
    if (projectId<=0 || eventId<=0 || !verify) return {};
    try {
        Statement row(connection_.get(), R"sql(
          SELECT b.account_username,b.task_id,s.title,b.revision,a.path,a.signature,a.manifest
          FROM delivery_events e JOIN projects p ON p.id=e.project_id
          JOIN project_delivery_archives a ON a.project_id=p.id AND a.path=e.archive_path
                                          AND a.signature=e.archive_signature
          JOIN original_site_deliveries s ON s.event_id=e.id
          JOIN original_site_active_projects b ON b.project_id=s.project_id AND b.active_project_id=p.id
          LEFT JOIN project_details d ON d.project_id=p.id
          WHERE p.id=? AND e.id=? AND e.kind='manual-files' AND e.zip_id IS NULL
            AND p.delivered_zip_id IS NULL AND p.status='已交付' AND p.delivered_at=e.occurred_at
            AND e.id=(SELECT max(id) FROM delivery_events WHERE project_id=p.id)
            AND NOT COALESCE((SELECT voided FROM delivery_event_actions WHERE event_id=e.id ORDER BY id DESC LIMIT 1),0)
            AND NOT EXISTS(SELECT 1 FROM project_merges WHERE target_id=p.id AND created_at>=e.occurred_at)
            AND NOT EXISTS(SELECT 1 FROM project_deletions WHERE project_id=p.id)
            AND NOT EXISTS(SELECT 1 FROM project_change_blocks WHERE project_id=p.id)
            AND d.archived_at IS NULL AND b.available=1 AND b.round=1 AND s.round=1
            AND b.title=s.title AND b.return_revision='' AND s.return_revision=''
            AND s.status='pending' AND s.claim_token='' AND s.approved_revision=b.revision AND b.revision!=''
            AND b.stage IN ('待制作','进行中')
            AND NOT EXISTS(SELECT 1 FROM original_site_deliveries old JOIN original_site_bindings other
                           ON other.project_id=old.project_id WHERE other.task_id=b.task_id
                          AND old.event_id<>e.id AND old.status IN ('pending','needs_check','completed'))
        )sql");
        row.bind(1,projectId);
        row.bind(2,eventId);
        if (!row.next()) return {};
        const auto archive=std::filesystem::u8path(row.text(4));
        const auto signature=row.text(5), manifest=row.text(6);
        VerifiedSiteDelivery proof{eventId,1,row.text(0),row.text(1),row.text(2),row.text(3),{}};
        if (proof.account.empty() || proof.task.empty() || proof.title.empty() ||
            manifest.empty() || manifest.size()>65536 || !validLocalPath(archive) || !verify(archive,signature,manifest)) return {};
        return proof;
    } catch (const std::exception&) { return {}; }
}

void ProjectStore::setProjectArchived(std::span<const std::int64_t> ids, bool archived) {
    if (!canEdit()) {
        throw std::invalid_argument("未标记版本的数据库仅可浏览，不可归档或恢复。");
    }
    validateProjectIds(ids);
    const auto inClause = placeholders(ids.size());
    auto* connection = connection_.get();
    WriteTransaction transaction(connection);
    {
        Statement check(connection, R"sql(
            SELECT COUNT(*)
            FROM projects p
            WHERE NOT EXISTS(SELECT 1 FROM project_deletions d WHERE d.project_id = p.id)
              AND NOT EXISTS(SELECT 1 FROM project_merges m WHERE m.source_id = p.id)
              AND NOT EXISTS(SELECT 1 FROM project_change_blocks b WHERE b.project_id = p.id)
              AND p.id IN (
        )sql" + inClause + ")");
        bindIds(check, ids, 1);
        if (!check.next() || check.integer(0) != static_cast<std::int64_t>(ids.size())) {
            throw std::runtime_error("项目不存在、已删除、已合并或等待恢复，未更新本批归档状态。");
        }
    }
    {
        Statement ensure(connection, "INSERT OR IGNORE INTO project_details(project_id) "
                                     "SELECT id FROM projects WHERE id IN (" + inClause + ")");
        bindIds(ensure, ids, 1);
        ensure.next();
    }
    const std::string value = archived
        ? "COALESCE(archived_at,strftime('%Y-%m-%dT%H:%M:%fZ','now'))" : "NULL";
    Statement update(connection, "UPDATE project_details SET archived_at=" + value +
                                 " WHERE project_id IN (" + inClause + ")");
    bindIds(update, ids, 1);
    update.next();
    if (sqlite3_changes(connection) != static_cast<int>(ids.size())) {
        throw std::runtime_error("批量归档状态写入不完整，已撤销本次操作。");
    }
    transaction.commit();
}

}  // namespace workbox::prototype
