#pragma once

#include <QString>
#include <QStringList>
#include <optional>

namespace workbox::prototype {

struct StartupEntry {
    QString owner;
    QString executable;
    QStringList arguments;
    bool operator==(const StartupEntry&) const = default;
};

enum class StartupState { Off, On, Conflict, Stale, Unavailable, VerificationFailed };

struct StartupRead {
    bool readable = false;
    std::optional<StartupEntry> entry;
};

// Compare-and-replace is atomic at the backend. Never overwrite an entry which
// has changed between inspection and mutation, even when it uses the same slot.
class StartupStore {
public:
    enum class Write { Applied, Changed, Failed };
    virtual ~StartupStore() = default;
    virtual StartupRead read() = 0;
    virtual Write replace(const std::optional<StartupEntry>& expected,
                          const std::optional<StartupEntry>& desired) = 0;
};

class StartupPreference {
public:
    StartupPreference(StartupStore& store, const QString& executable, const QString& database);
    StartupState state();
    StartupState setEnabled(bool enabled);

private:
    StartupState classify(const StartupRead& read) const;
    StartupStore& store_;
    std::optional<StartupEntry> entry_;
};

}  // namespace workbox::prototype
