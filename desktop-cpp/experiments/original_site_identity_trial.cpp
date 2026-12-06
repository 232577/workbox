// Isolated import gate. Compiled as an experiment, not linked into WorkBox.
#include "original_site_snapshot.hpp"

#ifdef _WIN32
#include <winsqlite/winsqlite3.h>
#else
#include <sqlite3.h>
#endif
#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QRegularExpression>
#include <QSet>

#include <iostream>
#include <initializer_list>
#include <memory>
#include <stdexcept>

namespace {
using namespace workbox::original_site;
using Db = std::unique_ptr<sqlite3, decltype(&sqlite3_close)>;
using Statement = std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)>;

void checked(int code) {
    if (code != SQLITE_OK) throw std::runtime_error("SQLite operation failed");
}

Statement query(sqlite3* db, const char* sql) {
    sqlite3_stmt* raw = nullptr;
    checked(sqlite3_prepare_v2(db, sql, -1, &raw, nullptr));
    return Statement(raw, sqlite3_finalize);
}

void bind(sqlite3_stmt* stmt, int index, const QString& value) {
    const auto bytes = value.toUtf8();
    checked(sqlite3_bind_text(stmt, index, bytes.constData(), static_cast<int>(bytes.size()), SQLITE_TRANSIENT));
}

bool next(sqlite3_stmt* stmt) {
    const auto result = sqlite3_step(stmt);
    if (result != SQLITE_ROW && result != SQLITE_DONE)
        throw std::runtime_error("SQLite read failed");
    return result == SQLITE_ROW;
}

QJsonObject reconcile(sqlite3* db, const QString& account, const Task& task) {
    QJsonObject result{{"task", task.id}};
    const auto own = query(db, R"SQL(
        SELECT a.active_project_id,
               b.available AND d.archived_at IS NULL AND NOT EXISTS (
                   SELECT 1 FROM project_change_blocks x WHERE x.project_id=a.active_project_id
               )
        FROM original_site_bindings b
        LEFT JOIN original_site_active_projects a ON a.project_id=b.project_id
        LEFT JOIN project_details d ON d.project_id=a.active_project_id
        WHERE b.account_username=? AND b.task_id=?
    )SQL");
    bind(own.get(), 1, account);
    bind(own.get(), 2, task.id);
    if (next(own.get())) {
        const auto id = sqlite3_column_int64(own.get(), 0);
        const bool available = sqlite3_column_int(own.get(), 1) != 0 && id > 0;
        if (next(own.get())) throw std::runtime_error("Duplicate existing binding");
        result.insert("disposition", available ? "existing" : "review");
        if (available) result.insert("project", QString::number(id));
        return result;
    }

    const auto possible = query(db, R"SQL(
        SELECT EXISTS(SELECT 1 FROM original_site_bindings WHERE task_id=?)
            OR EXISTS(SELECT 1 FROM site_task_project_links WHERE task_id=?)
            OR EXISTS(SELECT 1 FROM projects WHERE name=?)
    )SQL");
    bind(possible.get(), 1, task.id);
    bind(possible.get(), 2, task.id);
    bind(possible.get(), 3, task.title.trimmed());
    if (!next(possible.get())) throw std::runtime_error("Cannot check existing jobs");
    // A title is never an identity; a previous owner or unclear match requires review.
    result.insert("disposition", sqlite3_column_int(possible.get(), 0) ? "review" : "unmatched");
    return result;
}

void requireFixture(sqlite3* db) {
    const auto marker = query(db, "SELECT token FROM workbox_identity_test_fixture");
    if (!next(marker.get()) || QByteArray(reinterpret_cast<const char*>(
            sqlite3_column_text(marker.get(), 0))) != "anonymous-copy-v1" || next(marker.get()))
        throw std::runtime_error("Not an anonymous replay fixture");
}

// Read-only proposal. Even an explicit confirmation does not execute a move.
QJsonObject previewRelink(sqlite3* db, const Account& login, const Task& task, const QJsonObject& intent) {
    requireFixture(db);
    const auto refused=[](const char* why) { return QJsonObject{{"state","review"},{"reason",why}}; };
    const auto account=canonicalUsername(login.username);
    const auto action=intent.value("action").toString();
    const auto source=intent.value("source").toString();
    const auto destination=intent.value("destination").toString();
    const auto revision=intent.value("revision").toString();
    const QRegularExpression localId(QStringLiteral("^[1-9][0-9]{0,17}$"));
    if(intent.size()!=7 || !intent.value("confirm").isBool() || !localId.match(source).hasMatch() ||
       (action=="detach" ? !destination.isEmpty() : action!="rebind" ||
           !localId.match(destination).hasMatch() || source==destination) ||
       !intent.value("destination").isString() || intent.value("task").toString()!=task.id ||
       intent.value("account").toString()!=account || revision.isEmpty()) return refused("invalid-intent");
    if(!intent.value("confirm").toBool())return QJsonObject{{"state","unconfirmed"}};
    const auto owner=canonicalUsername(task.owner);
    if(task.stage!=Stage::ready || owner.isEmpty() ||
       (owner!=account && owner!=canonicalUsername(login.name)) || revision!=task.revision)
        return refused("web-identity-changed");
    const auto match=reconcile(db,account,task);
    if(match.value("disposition").toString()!="existing"||match.value("project").toString()!=source)
        return refused("local-binding-changed");
    const auto existing=query(db,R"SQL(
        SELECT b.revision,b.stage,b.round,b.return_revision,
          EXISTS(SELECT 1 FROM original_site_deliveries x WHERE x.project_id=b.project_id)
        FROM original_site_bindings b WHERE b.account_username=? AND b.task_id=? AND b.project_id=?
    )SQL");
    bind(existing.get(),1,account);bind(existing.get(),2,task.id);bind(existing.get(),3,source);
    if(!next(existing.get()))return refused("local-binding-changed");
    const auto readText=[&](int col){
        return QString::fromUtf8(reinterpret_cast<const char*>(sqlite3_column_text(existing.get(),col)));
    };
    if(readText(0)!=revision||readText(1)!=task.rawStatus||sqlite3_column_int64(existing.get(),2)!=1||
       !readText(3).isEmpty())return refused("local-version-changed");
    if(sqlite3_column_int(existing.get(),4))return refused("site-delivery-history");
    if(action=="rebind"){
        const auto target=query(db,R"SQL(
            SELECT 1 FROM projects p JOIN project_canonical c ON c.project_id=p.id
            LEFT JOIN project_details d ON d.project_id=p.id
            WHERE p.id=? AND c.canonical_id=p.id AND d.archived_at IS NULL
              AND NOT EXISTS(SELECT 1 FROM original_site_bindings b JOIN project_canonical x ON x.project_id=b.project_id
                    WHERE x.canonical_id=p.id)
              AND NOT EXISTS(SELECT 1 FROM site_task_project_links l JOIN project_canonical x ON x.project_id=l.project_id
                    WHERE x.canonical_id=p.id)
              AND NOT EXISTS(SELECT 1 FROM project_change_blocks x WHERE x.project_id=p.id)
        )SQL");
        bind(target.get(),1,destination);
        if(!next(target.get()))return refused("destination-not-eligible");
    }
    return QJsonObject{{"state","preview"},{"action",action},{"source",source},{"destination",destination},
        {"task",task.id},{"preserveLocalArchive",true},{"writes",false}};
}

QString applyObservation(sqlite3* db, const QString& account, const QString& loginAlias,
                         const Task& task, const QString& expectedRevision) {
    requireFixture(db);
    if (reconcile(db, account, task).value("disposition").toString() != "existing")
        return QStringLiteral("ignored");
    const auto existing = query(db, R"SQL(
        SELECT title,revision,stage,round,COALESCE(return_revision,'')
        FROM original_site_bindings WHERE account_username=? AND task_id=?
    )SQL");
    bind(existing.get(), 1, account);
    bind(existing.get(), 2, task.id);
    if (!next(existing.get())) throw std::runtime_error("Missing eligible binding");
    const auto title = QString::fromUtf8(reinterpret_cast<const char*>(sqlite3_column_text(existing.get(), 0)));
    const auto revision = QString::fromUtf8(reinterpret_cast<const char*>(sqlite3_column_text(existing.get(), 1)));
    const auto stage = QString::fromUtf8(reinterpret_cast<const char*>(sqlite3_column_text(existing.get(), 2)));
    const auto round = sqlite3_column_int64(existing.get(), 3);
    const auto returned = QString::fromUtf8(reinterpret_cast<const char*>(sqlite3_column_text(existing.get(), 4)));
    const auto owner = canonicalUsername(task.owner);
    if(owner.isEmpty() || (owner!=account && owner!=canonicalUsername(loginAlias)) ||
       task.stage!=Stage::ready || stage!=task.rawStatus || round!=1 || !returned.isEmpty())
        return QStringLiteral("review");
    if (title == task.title && revision == task.revision)
        return QStringLiteral("unchanged");
    // A replay may carry an old observation. Never silently replace a newer one.
    if (revision != expectedRevision)
        return QStringLiteral("stale");
    // No prior source timestamp is retained by this limited adapter. An observed
    // revision for an explicitly time-stamped task is not proven to be title-only.
    if (!task.updated.isEmpty() || title == task.title)
        return QStringLiteral("review");
    const auto update = query(db, R"SQL(
        UPDATE original_site_bindings SET title=?,revision=?
        WHERE account_username=? AND task_id=? AND revision=?
    )SQL");
    bind(update.get(), 1, task.title);
    bind(update.get(), 2, task.revision);
    bind(update.get(), 3, account);
    bind(update.get(), 4, task.id);
    bind(update.get(), 5, expectedRevision);
    if (sqlite3_step(update.get()) != SQLITE_DONE || sqlite3_changes(db) != 1)
        throw std::runtime_error("Observation was not updated exactly once");
    return QStringLiteral("updated");
}

bool completeFixtureList(const QJsonObject& document, const Snapshot& snapshot) {
    // Synthetic transport evidence, not a claim about the production site.
    if (!snapshot.account) return false;
    const auto proof = document.value("fixtureListEvidence").toObject();
    const auto& login = *snapshot.account;
    const auto account = canonicalUsername(login.username);
    const auto pages = proof.value("expectedPages").toInteger(-1);
    for (const auto& row : document.value("rows").toArray()) {
        const auto owner = row.toObject().value("fixtureOwnerAccount");
        if (!owner.isString() || canonicalUsername(owner.toString()) != account)
            return false;
    }
    return proof.value("scope") == QJsonValue("all-account-tasks") &&
           proof.value("transport") == QJsonValue("ok") &&
           proof.value("accountBefore").isString() &&
           proof.value("accountAfter").isString() &&
           canonicalUsername(proof.value("accountBefore").toString()) == account &&
           canonicalUsername(proof.value("accountAfter").toString()) == account &&
           proof.value("versionBefore").toInteger(-1) == login.version &&
           proof.value("versionAfter").toInteger(-1) == login.version &&
           pages > 0 && pages == proof.value("receivedPages").toInteger(-1) &&
           proof.value("expectedRows").toInteger(-1) == snapshot.tasks.size();
}

QJsonArray planAbsences(sqlite3* db, const Snapshot& snapshot) {
    QSet<QString> observed;
    // Completed and unknown statuses still prove presence in a full list.
    for (const auto& task : snapshot.tasks)
        observed.insert(task.id);
    const auto current = query(db, R"SQL(
        SELECT task_id FROM original_site_bindings
        WHERE account_username=? AND available=1 ORDER BY task_id
    )SQL");
    bind(current.get(), 1, canonicalUsername(snapshot.account->username));
    QJsonArray rows;
    while (next(current.get())) {
        const auto id = QString::fromUtf8(reinterpret_cast<const char*>(sqlite3_column_text(current.get(), 0)));
        if (!observed.contains(id))
            rows.append(QJsonObject{{"task", id}, {"disposition", "would-check-absence"}});
    }
    return rows;
}

qint64 insertRow(sqlite3* db, const char* sql, std::initializer_list<QString> params) {
    const auto stmt = query(db, sql);
    int index = 1;
    for (const auto& value : params) bind(stmt.get(), index++, value);
    if (sqlite3_step(stmt.get()) != SQLITE_DONE || sqlite3_changes(db) != 1)
        throw std::runtime_error("Fixture insert failed");
    return sqlite3_last_insert_rowid(db);
}

struct CreatedProject { qint64 id; qint64 batch; };

CreatedProject findOrCreateFixtureProject(sqlite3* db, const QString& account, const Task& task) {
    requireFixture(db);
    const auto batchName = QStringLiteral("Anonymous retry fixture #") + task.id;
    const auto match = reconcile(db, account, task);
    const auto disposition = match.value("disposition").toString();
    if (disposition == "existing") {
        const auto project = query(db, R"SQL(
            SELECT p.id,p.batch_id FROM projects p JOIN batches b ON b.id=p.batch_id
            JOIN original_site_bindings o ON o.project_id=p.id
            JOIN site_task_project_links l ON l.project_id=p.id AND l.task_id=o.task_id
            WHERE o.account_username=? AND o.task_id=? AND b.name=?
        )SQL");
        bind(project.get(), 1, account);
        bind(project.get(), 2, task.id);
        bind(project.get(), 3, batchName);
        if (next(project.get()) && match.value("project").toString().toLongLong() == sqlite3_column_int64(project.get(), 0))
            return {sqlite3_column_int64(project.get(), 0), sqlite3_column_int64(project.get(), 1)};
        return {};
    }
    if (disposition != "unmatched") return {};
    const auto batch = insertRow(db, "INSERT INTO batches(name) VALUES (?)", {batchName});
    const auto batchId = QString::number(batch);
    const auto title = task.title.trimmed();
    const auto message = insertRow(db, "INSERT INTO messages(batch_id,raw_text) VALUES (?,?)", {batchId, title});
    const auto project = insertRow(db, "INSERT INTO projects(message_id,batch_id,name) VALUES (?,?,?)",
                                   {QString::number(message), batchId, title});
    const auto projectId = QString::number(project);
    insertRow(db, "INSERT INTO site_task_project_links(task_id,project_id) VALUES (?,?)", {task.id, projectId});
    insertRow(db, "INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage) "
                  "VALUES (?,?,?,?,?,?)", {account, task.id, projectId, task.title, task.revision, task.rawStatus});
    return {project, batch};
}

QString ensureFixtureDirectory(sqlite3* db, const QDir& root, CreatedProject project) {
    const auto projectId = QString::number(project.id);
    const auto name = QStringLiteral("fixture-project-") + projectId;
    const auto path = root.absoluteFilePath(name);
    const QFileInfo info(path);
    const auto workspace = query(db, "SELECT path FROM project_workspaces WHERE project_id=?");
    bind(workspace.get(), 1, projectId);
    const bool alreadyRegistered = next(workspace.get());
    if (alreadyRegistered) {
        if (QString::fromUtf8(reinterpret_cast<const char*>(sqlite3_column_text(workspace.get(), 0))) != path)
            return QStringLiteral("directory-pending");
        return info.isDir() && !info.isSymLink() && !info.isJunction()
            ? QStringLiteral("ready") : QStringLiteral("directory-pending");
    }
    // Do not reuse pre-existing paths (including files, directories and links).
    if (info.exists() || info.isSymLink() || info.isJunction() || !root.mkdir(name))
        return QStringLiteral("directory-pending");
    insertRow(db, "INSERT INTO project_workspaces(project_id,path,group_path,batch_id) VALUES (?,?,?,?)",
              {projectId, path, root.absolutePath(), QString::number(project.batch)});
    return QStringLiteral("ready");
}
} // namespace

int main(int argc, char** argv) {
    QCoreApplication app(argc, argv);
    const auto args = app.arguments();
    const bool apply = args.size() == 5 && args[3] == QStringLiteral("--apply-fixture");
    const bool plan = args.size() == 4 && args[3] == QStringLiteral("--plan-fixture-absence");
    const bool create = args.size() == 4 && args[3] == QStringLiteral("--create-fixture");
    const bool relink = args.size() == 4 && args[3] == QStringLiteral("--preview-fixture-relink");
    const bool write = apply || create;
    if (args.size() != 3 && !write && !plan && !relink)
        return 2;
    const QFileInfo database(args[1]);
    const QFileInfo packet(args[2]);
    const QDir parent = database.dir();
    const QRegularExpression scratch(QStringLiteral("^wb-identity-[a-z0-9_]{8}$"));
    if (!scratch.match(parent.dirName()).hasMatch() ||
        QFileInfo(parent.absolutePath()).isSymLink() || QFileInfo(parent.absolutePath()).isJunction() ||
        QFileInfo(parent.absolutePath()).dir().canonicalPath() != QDir(QDir::tempPath()).canonicalPath() ||
        database.fileName() != QStringLiteral("anonymous-copy.db") ||
        packet.fileName() != QStringLiteral("snapshot.json") ||
        database.absolutePath() != packet.absolutePath() ||
        !database.isFile() || database.isSymLink() || database.isJunction() ||
        !packet.isFile() || packet.isSymLink() || packet.isJunction()) {
        std::cerr << "Isolated fixture path validation failed" << std::endl;
        return 2;
    }
    try {
        QFile payload(packet.absoluteFilePath());
        if (!payload.open(QIODevice::ReadOnly) || payload.size() > 65536)
            return 3;
        const auto document = QJsonDocument::fromJson(payload.read(65537)).object();
        const auto snapshot = decodeSnapshot(document);
        if (!snapshot.account || snapshot.account->role != Role::material)
            return 3;
        if (plan && !completeFixtureList(document, snapshot))
            return 3;
        const auto tasks = activeTasks(snapshot);
        const auto account = canonicalUsername(snapshot.account->username);
        if (write && (snapshot.tasks.size() != 1 || tasks.size() != 1 ||
            (create && tasks.front().stage != Stage::ready)))
            return 3;
        if ((apply && args[4].size() > 128) ||
            (create && (account != "fixture-a" || tasks.front().id != "991001")))
            return 3;
        sqlite3* raw = nullptr;
        const auto path = database.absoluteFilePath().toUtf8();
        const auto status = sqlite3_open_v2(path.constData(), &raw,
                                            write ? SQLITE_OPEN_READWRITE : SQLITE_OPEN_READONLY, nullptr);
        const Db db(raw, sqlite3_close);
        checked(status);
        if (write) checked(sqlite3_busy_timeout(db.get(), 1500));
        checked(sqlite3_exec(db.get(), write ? "PRAGMA foreign_keys=ON; BEGIN IMMEDIATE" : "PRAGMA query_only=ON; BEGIN",
                             nullptr, nullptr, nullptr));
        QJsonArray rows;
        if (relink) {
            if(snapshot.tasks.size()!=1 || !document.value("fixtureRelinkIntent").isObject())return 3;
            rows.append(previewRelink(db.get(),*snapshot.account,snapshot.tasks.front(),
                document.value("fixtureRelinkIntent").toObject()));
        } else if (plan) {
            rows = planAbsences(db.get(), snapshot);
        } else if (apply) {
            const auto& task = tasks.front();
            rows.append(QJsonObject{{"task", task.id},
                                    {"observation", applyObservation(db.get(), account, snapshot.account->name, task, args[4])}});
        } else if (create) {
            const auto project = findOrCreateFixtureProject(db.get(), account, tasks.front());
            checked(sqlite3_exec(db.get(), "COMMIT; BEGIN IMMEDIATE", nullptr, nullptr, nullptr));
            // Recheck after committing before touching the workspace. Neither
            // a removed binding nor an intervening merge can authorize it.
            const auto same = project.id > 0 &&
                reconcile(db.get(), account, tasks.front()).value("project").toString() == QString::number(project.id);
            if (same)
                rows.append(QJsonObject{{"project", QString::number(project.id)},
                                        {"workspace", ensureFixtureDirectory(db.get(), parent, project)}});
            else
                rows.append(QJsonObject{{"workspace", "review"}});
        } else {
            for (const auto& task : tasks)
                rows.append(reconcile(db.get(), account, task));
        }
        checked(sqlite3_exec(db.get(), "COMMIT", nullptr, nullptr, nullptr));
        std::cout << QJsonDocument(rows).toJson(QJsonDocument::Compact).constData() << std::endl;
        return 0;
    } catch (const std::exception&) {
        return 4;
    }
}
