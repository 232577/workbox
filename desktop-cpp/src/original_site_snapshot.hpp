#pragma once

#include <QJsonArray>
#include <QJsonObject>
#include <QList>
#include <QString>

#include <cstdint>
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

// Check the entire native response before projecting rows to one owner.
bool hasUniqueRawSiteIds(const QJsonArray& rows);

// The account and its document generation come from an independent native
// observation. Neither a state row nor an API response may select an account.
bool matchesSiteIdentity(const Account& visible, const QJsonObject& me);
std::optional<Snapshot> decodeCompleteSiteState(const Account& verified, const QJsonObject& state);

// The browser filters by material owner before returning this wire reply.
Snapshot decodeSnapshot(const QJsonObject& reply);
QList<Task> activeTasks(const Snapshot& snapshot);

// Owned by the native reader on its event thread. Generation and completeness
// come from native session and pagination, never from the row payload.
class ReadOnlySnapshotSession {
public:
    struct Ticket {
        std::uint64_t generation;
        std::uint64_t serial;
        bool operator==(const Ticket&) const = default;
    };
    ReadOnlySnapshotSession() = default;
    ReadOnlySnapshotSession(const ReadOnlySnapshotSession&) = delete;
    ReadOnlySnapshotSession& operator=(const ReadOnlySnapshotSession&) = delete;
    bool select(std::uint64_t nativeGeneration, const Account& independentlyVerified);
    bool hasAccount() const { return account_.has_value(); }
    void revoke();
    std::optional<Ticket> begin();
    std::optional<Snapshot> finish(Ticket ticket, const Account& before, const Snapshot& decoded,
                                   const Account& after, bool completeListing);

private:
    std::uint64_t generation_{};
    std::uint64_t serial_{};
    std::optional<Account> account_;
    std::optional<Ticket> pending_;
};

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
