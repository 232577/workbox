#pragma once

#include <QJsonObject>
#include <QList>
#include <QString>

#include <functional>
#include <optional>

namespace workbox::original_site {

enum class Role { material, code };
enum class Stage { ready, working, completed, returned, unknown };

struct Account {
    QString username;
    QString name;
    Role role;
    qint64 version;
};

struct Task {
    QString id;
    QString title;
    QString owner;
    QString updated;
    QString rawStatus;
    QString revision;
    Stage stage;
};

struct Snapshot {
    std::optional<Account> account;
    QList<Task> tasks;
};

QString canonicalUsername(const QString& username);

// The browser filters by material owner before returning this wire reply.
Snapshot decodeSnapshot(const QJsonObject& reply);
QList<Task> activeTasks(const Snapshot& snapshot);

// Opt-in trial: reserve through the fixture journal before the caller may
// attempt a mock send. No transport or production storage is owned here.
class CopiedStartTrial {
public:
    using VerifyLocal = std::function<bool(const Account&, const Task&)>;
    using Reserve = std::function<bool(const Account&, const Task&)>;
    CopiedStartTrial() = default;
    CopiedStartTrial(const CopiedStartTrial&) = delete;
    CopiedStartTrial& operator=(const CopiedStartTrial&) = delete;
    bool begin(const Snapshot& readyRead, const QString& taskId, const VerifyLocal& verifyLocal,
               const Reserve& reserve);
    bool observe(const Snapshot& independentRead);

private:
    struct Intent {
        QString username;
        qint64 sessionVersion;
        QString taskId;
        QString title;
        QString owner;
    };
    std::optional<Intent> intent_;
    bool confirmed_{};
};

}  // namespace workbox::original_site
