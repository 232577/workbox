#pragma once

#include <QByteArray>
#include <QUuid>
#include <QUrl>
#include <functional>
#include <optional>
#include <vector>

class QNetworkAccessManager;

namespace workbox::prototype {

struct DeliveryIntent {
    QUuid request;
    QUuid project;
    qint64 expectedRevision;
    QByteArray digest;
};

enum class RemoteDisposition { applied, conflict, missing, review, unverified };

struct DeliveryResult {
    RemoteDisposition disposition;
    std::optional<qint64> revision;
    std::optional<qint64> event;
};

// Read-only, in-session preflight. A foreign workspace or incomplete service
// never authorizes sending locally retained work.
bool checkCollaborationService(QNetworkAccessManager& manager, const QUrl& base, const QByteArray& token,
                               const QUuid& workspace, std::function<void(bool)> completed,
                               bool allowTestLoopback = false);

// The caller owns the network manager and cert policy. UI use is asynchronous.
// Bad configuration or invalid request is rejected without making a request.
bool submitDelivery(QNetworkAccessManager& manager, const QUrl& base, const QByteArray& token,
                    const DeliveryIntent& intent, std::function<void(DeliveryResult)> completed,
                    bool allowTestLoopback = false, bool ordinaryMaterials = false);

bool submitAdmittedZipDelivery(QNetworkAccessManager& manager, const QUrl& base, const QByteArray& token,
                              const QUuid& workspace, const DeliveryIntent& intent,
                              std::function<void(DeliveryResult)> completed, bool allowTestLoopback = false);

struct VerifiedMaterialBlob {
    QByteArray digest;
    QByteArray contents;
};

// Call with a worker-owned network manager: validation hashes the whole batch
// before asynchronous transfer. No bytes leave until the authenticated
// workspace is admitted; an ambiguous upload stays retryable.
bool submitAdmittedFolderDelivery(QNetworkAccessManager& manager, const QUrl& base, const QByteArray& token,
                                  const QUuid& workspace, const DeliveryIntent& intent,
                                  std::vector<VerifiedMaterialBlob> files,
                                  std::function<void(DeliveryResult)> completed, bool allowTestLoopback = false);

// Upload exactly one verified small blob without using a client-supplied filename.
bool uploadMaterialBlob(QNetworkAccessManager& manager, const QUrl& base, const QByteArray& token,
                        const QByteArray& digest, const QByteArray& contents, std::function<void(bool)> completed,
                        bool allowTestLoopback = false);

} // namespace workbox::prototype
