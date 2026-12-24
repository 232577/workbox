#pragma once
#include <QByteArray>
#include <QString>
#include <filesystem>
#include <memory>
#include <utility>

namespace workbox::prototype {

class ProjectStore;

// Only built into the independently isolated Windows QA configuration. Its
// root is fixed at configure time; no caller-supplied root is authoritative.
class RegisteredWorkspaceWinUi {
public:
    static std::unique_ptr<RegisteredWorkspaceWinUi> prepare();
    ~RegisteredWorkspaceWinUi();
    QString chooseManifest() const;
    bool acceptsFreshProbe(const QString& path) const;
    bool writeFreshProbe(const QString& path,const QByteArray& data) const;
private:
    RegisteredWorkspaceWinUi();
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

class RegisteredWorkspaceWin {
public:
    enum class Result { ready,refused,busy };
    static bool requiresRegistration(const QString& positional);
    static std::pair<Result,std::unique_ptr<RegisteredWorkspaceWin>> open(
        const QString& selectedRegistration,const QString& trustedExternalPin);
    ~RegisteredWorkspaceWin();
    const std::filesystem::path& databasePath() const;
    std::unique_ptr<ProjectStore> readOnlyStore() const;
private:
    RegisteredWorkspaceWin();
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace workbox::prototype
