#include "startup_preference.hpp"

#include <QDir>
#include <QFileInfo>

namespace workbox::prototype {
namespace {
QString stableLocalFile(const QString& path)
{
    const auto normalized = QDir::fromNativeSeparators(path);
    if (!QDir::isAbsolutePath(normalized) || normalized.startsWith(u':') ||
        normalized.startsWith(QStringLiteral("//")) || normalized.contains(QChar::Null)) return {};
#ifdef Q_OS_WIN
    if (normalized.size() < 3 || !normalized.at(0).isLetter() ||
        normalized.at(1) != u':' || normalized.at(2) != u'/') return {};
#endif
    const QFileInfo file(normalized);
    if (!file.isFile()) return {};
    const auto canonical = file.canonicalFilePath();
    return canonical.startsWith(QStringLiteral("//")) ? QString{} : canonical;
}
}

StartupPreference::StartupPreference(StartupStore& store, const QString& executable, const QString& database)
    : store_(store)
{
    const auto app = stableLocalFile(executable);
    const auto db = stableLocalFile(database);
    if (!app.isEmpty() && !db.isEmpty() && app != db)
        entry_ = StartupEntry{QStringLiteral("WorkBox.Cpp.Startup.v1"), app, {QStringLiteral("--background"), db}};
}

StartupState StartupPreference::classify(const StartupRead& read) const
{
    if (!read.readable || !entry_) return StartupState::Unavailable;
    if (!read.entry) return StartupState::Off;
    if (read.entry->owner != entry_->owner) return StartupState::Conflict;
    if (read.entry != entry_) return StartupState::Stale;
    if (stableLocalFile(entry_->executable) != entry_->executable ||
        stableLocalFile(entry_->arguments.at(1)) != entry_->arguments.at(1)) return StartupState::Stale;
    return StartupState::On;
}

StartupState StartupPreference::state()
{
    return entry_ ? classify(store_.read()) : StartupState::Unavailable;
}

StartupState StartupPreference::setEnabled(bool enabled)
{
    if (!entry_) return StartupState::Unavailable;
    const auto read = store_.read();
    const auto current = classify(read);
    const auto desired = enabled ? StartupState::On : StartupState::Off;
    if (current == desired || (current != StartupState::On && current != StartupState::Off)) return current;
    if (enabled && (stableLocalFile(entry_->executable) != entry_->executable ||
        stableLocalFile(entry_->arguments.at(1)) != entry_->arguments.at(1))) return StartupState::Unavailable;

    switch (store_.replace(read.entry, enabled ? entry_ : std::nullopt)) {
    case StartupStore::Write::Failed: return StartupState::Unavailable;
    case StartupStore::Write::Changed: {
        const auto after = classify(store_.read());
        return after == current ? StartupState::VerificationFailed : after;
    }
    case StartupStore::Write::Applied:
        return classify(store_.read()) == desired ? desired : StartupState::VerificationFailed;
    }
    return StartupState::VerificationFailed;
}
}  // namespace workbox::prototype
