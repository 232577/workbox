// Read-only first import gate. Compiled as an experiment, not linked into WorkBox.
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
} // namespace

int main(int argc, char** argv) {
    QCoreApplication app(argc, argv);
    const auto args = app.arguments();
    if (args.size() != 3)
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
        !packet.isFile() || packet.isSymLink() || packet.isJunction())
        return 2;
    try {
        QFile payload(packet.absoluteFilePath());
        if (!payload.open(QIODevice::ReadOnly) || payload.size() > 65536)
            return 3;
        const auto snapshot = decodeSnapshot(QJsonDocument::fromJson(payload.read(65537)).object());
        if (!snapshot.account || snapshot.account->role != Role::material)
            return 3;
        sqlite3* raw = nullptr;
        const auto path = database.absoluteFilePath().toUtf8();
        const auto status = sqlite3_open_v2(path.constData(), &raw, SQLITE_OPEN_READONLY, nullptr);
        const Db db(raw, sqlite3_close);
        checked(status);
        checked(sqlite3_exec(db.get(), "PRAGMA query_only=ON; BEGIN", nullptr, nullptr, nullptr));
        QJsonArray rows;
        const auto account = canonicalUsername(snapshot.account->username);
        for (const auto& task : activeTasks(snapshot))
            rows.append(reconcile(db.get(), account, task));
        checked(sqlite3_exec(db.get(), "COMMIT", nullptr, nullptr, nullptr));
        std::cout << QJsonDocument(rows).toJson(QJsonDocument::Compact).constData() << std::endl;
        return 0;
    } catch (const std::exception&) {
        return 4;
    }
}
