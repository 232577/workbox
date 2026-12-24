#pragma once
#include <QByteArray>
#include <QString>
#include <optional>

namespace workbox::prototype {

// Syntax and external digest checking only. The Windows owner gate must
// independently verify every named object's real identity, owner and DACL.
struct RegisteredWorkspaceManifest {
    QString workspaceId, workspacePath, ownerSid, qaRootIdentity, workspaceIdentity;
    QString databaseIdentity, databaseDigest, leaseIdentity, leaseDigest;
};
bool isRegisteredWorkspaceSha256(const QString& value);
bool isRegisteredWorkspaceId(const QString& value);
bool isRegisteredWorkspaceCanonicalPath(const QString& path);
// Pure lexical dispatch only, not authorization or proof of physical identity.
bool isRegisteredWorkspaceReservedRoute(const QString& path,const QString& fixedRoot,const QString& currentLocalDirectory);
std::optional<RegisteredWorkspaceManifest> parseRegisteredWorkspaceManifest(
    const QByteArray& bytes,const QString& trustedExternalSha256);

} // namespace workbox::prototype
