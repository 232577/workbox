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

QString applyObservation(sqlite3* db, const QString& account, const Task& task,
                         const QString& expectedRevision) {
    const auto marker = query(db, "SELECT token FROM workbox_identity_test_fixture");
    if (!next(marker.get()) || QByteArray(reinterpret_cast<const char*>(
            sqlite3_column_text(marker.get(), 0))) != "anonymous-copy-v1" || next(marker.get()))
        throw std::runtime_error("Not an anonymous replay fixture");
    if (reconcile(db, account, task).value("disposition").toString() != "existing")
        return QStringLiteral("ignored");
    const auto existing = query(db, R"SQL(
        SELECT title,revision FROM original_site_bindings WHERE account_username=? AND task_id=?
    )SQL");
    bind(existing.get(), 1, account);
    bind(existing.get(), 2, task.id);
    if (!next(existing.get())) throw std::runtime_error("Missing eligible binding");
    const auto title = QString::fromUtf8(reinterpret_cast<const char*>(sqlite3_column_text(existing.get(), 0)));
    const auto revision = QString::fromUtf8(reinterpret_cast<const char*>(sqlite3_column_text(existing.get(), 1)));
    if (title == task.title && revision == task.revision)
        return QStringLiteral("unchanged");
    // A replay may carry an old observation. Never silently replace a newer one.
    if (revision != expectedRevision)
        return QStringLiteral("stale");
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
} // namespace

int main(int argc, char** argv) {
    QCoreApplication app(argc, argv);
    const auto args = app.arguments();
    const bool apply = args.size() == 5 && args[3] == QStringLiteral("--apply-fixture");
    const bool plan = args.size() == 4 && args[3] == QStringLiteral("--plan-fixture-absence");
    if (args.size() != 3 && !apply && !plan)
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
        if (apply && (snapshot.tasks.size() != 1 || tasks.size() != 1 ||
                      tasks.front().stage != Stage::ready || args[4].size() > 128))
            return 3;
        sqlite3* raw = nullptr;
        const auto path = database.absoluteFilePath().toUtf8();
        const auto status = sqlite3_open_v2(path.constData(), &raw,
                                            apply ? SQLITE_OPEN_READWRITE : SQLITE_OPEN_READONLY, nullptr);
        const Db db(raw, sqlite3_close);
        checked(status);
        if (apply) checked(sqlite3_busy_timeout(db.get(), 1500));
        checked(sqlite3_exec(db.get(), apply ? "BEGIN IMMEDIATE" : "PRAGMA query_only=ON; BEGIN",
                             nullptr, nullptr, nullptr));
        QJsonArray rows;
        const auto account = canonicalUsername(snapshot.account->username);
        if (plan) {
            rows = planAbsences(db.get(), snapshot);
        } else if (apply) {
            const auto& task = tasks.front();
            rows.append(QJsonObject{{"task", task.id},
                                    {"observation", applyObservation(db.get(), account, task, args[4])}});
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
