#include "collaboration_http.hpp"

#include <QCryptographicHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QPointer>
#include <QRegularExpression>
#include <QSet>
#include <QTimer>
#include <QVariant>
#include <limits>
#include <memory>
#include <utility>

namespace workbox::prototype {
namespace {
constexpr qsizetype maxReceipt = 4096;
constexpr qsizetype maxMaterial = 4 * 1024 * 1024;

bool validIntent(const DeliveryIntent& intent)
{
    static const QRegularExpression digest(QStringLiteral("\\A[a-f0-9]{64}\\z"));
    return !intent.project.isNull() && !intent.request.isNull() && intent.expectedRevision > 0 &&
        intent.expectedRevision < std::numeric_limits<qint64>::max() &&
        digest.match(QString::fromLatin1(intent.digest)).hasMatch();
}

DeliveryResult decode(const QByteArray& bytes, const DeliveryIntent& intent)
{
    const auto object = QJsonDocument::fromJson(bytes).object();
    if (object.size() != 5 ||
        object.value("request").toString() != intent.request.toString(QUuid::WithoutBraces) ||
        object.value("project").toString() != intent.project.toString(QUuid::WithoutBraces))
        return {RemoteDisposition::unverified, {}, {}};
    const auto state = object.value("state").toString();
    const auto revision = object.value("revision");
    const auto event = object.value("event");
    if (state == "applied" && revision.toInteger(-1) == intent.expectedRevision + 1 &&
            event.toInteger(-1) > 0)
        return {RemoteDisposition::applied, revision.toInteger(), event.toInteger()};
    if (state == "conflict" && revision.toInteger(-1) > 0 && event.isNull())
        return {RemoteDisposition::conflict, revision.toInteger(), {}};
    if (state == "missing" && revision.isNull() && event.isNull())
        return {RemoteDisposition::missing, {}, {}};
    return {RemoteDisposition::unverified, {}, {}};
}

bool validDestination(const QUrl& base, const QByteArray& token, bool allowTestLoopback)
{
    const bool allowed = base.scheme() == "https" ||
        (allowTestLoopback && base.scheme() == "http" && base.host() == "127.0.0.1" && base.port(0) > 0);
    static const QRegularExpression credential(QStringLiteral("\\A[A-Za-z0-9._~-]{16,512}\\z"));
    return base.isValid() && allowed && !base.host().isEmpty() && base.userInfo().isEmpty() &&
        (base.path() == "/" || base.path().isEmpty()) && !base.hasQuery() && !base.hasFragment() &&
        credential.match(QString::fromLatin1(token)).hasMatch();
}

QNetworkRequest authorized(const QUrl& base, const QByteArray& token, const QString& route, const QString& mime)
{
    auto url = base;
    url.setPath(route);
    QNetworkRequest request(url);
    request.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::ManualRedirectPolicy);
    request.setHeader(QNetworkRequest::ContentTypeHeader, mime);
    request.setRawHeader("Authorization", "Bearer " + token);
    return request;
}

void receive(QNetworkReply* reply, std::function<void(int, bool, const QByteArray&)> completed)
{
    reply->setReadBufferSize(maxReceipt + 1);
    QTimer::singleShot(5000, reply, [reply] { if (!reply->isFinished()) reply->abort(); });
    const auto buffer = std::make_shared<QByteArray>();
    QObject::connect(reply, &QNetworkReply::readyRead, reply, [reply, buffer] {
        if (buffer->size() <= maxReceipt) buffer->append(reply->read(maxReceipt + 1 - buffer->size()));
        if (buffer->size() > maxReceipt) reply->abort();
    });
    QObject::connect(reply, &QNetworkReply::finished, reply, [reply, buffer, completed = std::move(completed)] {
        const auto status = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
        bool valid = status == 200 && reply->error() == QNetworkReply::NoError &&
            reply->header(QNetworkRequest::ContentTypeHeader).toString().section(';', 0, 0).trimmed()
                == "application/json" && buffer->size() <= maxReceipt;
        if (valid) {
            buffer->append(reply->read(maxReceipt + 1 - buffer->size()));
            valid = buffer->size() <= maxReceipt;
        }
        reply->deleteLater();
        completed(status, valid, *buffer);
    });
}
}

namespace {
// true/false reflects an authoritative capability check; null means retry later.
bool checkAdmission(QNetworkAccessManager& manager, const QUrl& base, const QByteArray& token,
                    const QUuid& workspace, std::function<void(std::optional<bool>)> completed, bool allowTestLoopback)
{
    if (!validDestination(base, token, allowTestLoopback) || workspace.isNull() || !completed)
        return false;
    auto request = authorized(base, token, QStringLiteral("/v1/capabilities"), QStringLiteral("application/json"));
    request.setAttribute(QNetworkRequest::CacheLoadControlAttribute, QNetworkRequest::AlwaysNetwork);
    request.setAttribute(QNetworkRequest::CacheSaveControlAttribute, false);
    receive(manager.get(request), [workspace, completed = std::move(completed)](int status, bool valid, const QByteArray& body) {
        if (!valid) {
            completed(status == 401 || status == 403 ? std::optional<bool>{false} : std::optional<bool>{});
            return;
        }
        const auto object = QJsonDocument::fromJson(body).object();
        if (object.value("protocol").toInteger(-1) != 1 ||
            object.value("workspace").toString() != workspace.toString(QUuid::WithoutBraces) ||
            !object.value("features").isArray()) {
            completed(false);
            return;
        }
        const auto features = object.value("features").toArray();
        QSet<QString> known;
        for (const auto& feature : features) {
            if (!feature.isString()) {
                completed(false);
                return;
            }
            known.insert(feature.toString());
        }
        completed(known.contains(QStringLiteral("delivery-read")) && known.contains(QStringLiteral("request-replay")) &&
                  known.contains(QStringLiteral("zip-delivery")) && known.contains(QStringLiteral("folder-delivery")));
    });
    return true;
}

} // namespace

bool checkCollaborationService(QNetworkAccessManager& manager, const QUrl& base, const QByteArray& token,
                               const QUuid& workspace, std::function<void(bool)> completed, bool allowTestLoopback)
{
    if (!completed) return false;
    return checkAdmission(manager, base, token, workspace, [completed = std::move(completed)](std::optional<bool> result) {
        completed(result.value_or(false));
    }, allowTestLoopback);
}

bool submitDelivery(QNetworkAccessManager& manager, const QUrl& base, const QByteArray& token,
                    const DeliveryIntent& intent, std::function<void(DeliveryResult)> completed,
                    bool allowTestLoopback, bool ordinaryMaterials)
{
    if (!validDestination(base, token, allowTestLoopback) || !validIntent(intent) || !completed)
        return false;

    const auto route = ordinaryMaterials ? QStringLiteral("/v1/folder-deliveries") : QStringLiteral("/v1/deliveries");
    const auto request = authorized(base, token, route, QStringLiteral("application/json"));
    const QJsonObject payload{{"request", intent.request.toString(QUuid::WithoutBraces)},
        {"project", intent.project.toString(QUuid::WithoutBraces)}, {"revision", intent.expectedRevision},
        {"digest", QString::fromLatin1(intent.digest)}};
    receive(manager.post(request, QJsonDocument(payload).toJson(QJsonDocument::Compact)),
            [intent, completed = std::move(completed)](int status, bool valid, const QByteArray& body) {
        DeliveryResult result{RemoteDisposition::unverified, {}, {}};
        if (status == 403 || status == 409) {
            result.disposition = RemoteDisposition::review;
        } else if (valid) result = decode(body, intent);
        completed(result);
    });
    return true;
}

bool submitAdmittedZipDelivery(QNetworkAccessManager& manager, const QUrl& base, const QByteArray& token,
                              const QUuid& workspace, const DeliveryIntent& intent,
                              std::function<void(DeliveryResult)> completed, bool allowTestLoopback)
{
    if (!completed || !validIntent(intent)) return false;
    return checkAdmission(manager, base, token, workspace,
        [guard = QPointer<QNetworkAccessManager>(&manager), base, token, intent, completed = std::move(completed),
         allowTestLoopback](std::optional<bool> admission) {
            if (!admission.value_or(false)) {
                completed({admission.has_value() ? RemoteDisposition::review : RemoteDisposition::unverified, {}, {}});
                return;
            }
            if (!guard || !submitDelivery(*guard.data(), base, token, intent, completed, allowTestLoopback))
                completed({RemoteDisposition::unverified, {}, {}});
        }, allowTestLoopback);
}

bool uploadMaterialBlob(QNetworkAccessManager& manager, const QUrl& base, const QByteArray& token,
                        const QByteArray& digest, const QByteArray& contents, std::function<void(bool)> completed,
                        bool allowTestLoopback)
{
    if (!validDestination(base, token, allowTestLoopback) || !completed || contents.size() > maxMaterial ||
        QCryptographicHash::hash(contents, QCryptographicHash::Sha256).toHex() != digest)
        return false;
    const auto request = authorized(base, token, QStringLiteral("/v1/folder-blobs/") + QString::fromLatin1(digest),
                                    QStringLiteral("application/octet-stream"));
    receive(manager.put(request, contents), [digest, completed = std::move(completed)](int, bool valid, const QByteArray& body) {
        const auto object = valid ? QJsonDocument::fromJson(body).object() : QJsonObject{};
        completed(object.size() == 1 && object.value("sha256").toString().toLatin1() == digest);
    });
    return true;
}
namespace {
struct FolderSubmission {
    QPointer<QNetworkAccessManager> manager;
    QUrl base;
    QByteArray token;
    DeliveryIntent intent;
    std::vector<VerifiedMaterialBlob> files;
    std::function<void(DeliveryResult)> completed;
    bool allowTestLoopback;
    std::size_t next = 0;
};

void sendNextBlob(const std::shared_ptr<FolderSubmission>& state)
{
    auto* manager = state->manager.data();
    if (manager) {
        if (state->next == state->files.size()) {
            if (submitDelivery(*manager, state->base, state->token, state->intent, state->completed,
                               state->allowTestLoopback, true))
                return;
        } else {
            const auto& blob = state->files[state->next++];
            if (uploadMaterialBlob(*manager, state->base, state->token, blob.digest, blob.contents,
                                   [state](bool verified) {
                if (verified) sendNextBlob(state);
                else state->completed({RemoteDisposition::unverified, {}, {}});
            }, state->allowTestLoopback))
                return;
        }
    }
    state->completed({RemoteDisposition::unverified, {}, {}});
}
}

bool submitAdmittedFolderDelivery(QNetworkAccessManager& manager, const QUrl& base, const QByteArray& token,
                                  const QUuid& workspace, const DeliveryIntent& intent,
                                  std::vector<VerifiedMaterialBlob> files,
                                  std::function<void(DeliveryResult)> completed, bool allowTestLoopback)
{
    if (!completed || !validIntent(intent) || files.empty() || files.size() > 32)
        return false;
    for (const auto& blob : files) {
        if (blob.contents.size() > maxMaterial ||
                QCryptographicHash::hash(blob.contents, QCryptographicHash::Sha256).toHex() != blob.digest)
            return false;
    }
    const auto state = std::make_shared<FolderSubmission>(FolderSubmission{
        QPointer<QNetworkAccessManager>(&manager), base, token, intent, std::move(files),
        std::move(completed), allowTestLoopback});
    return checkAdmission(manager, base, token, workspace, [state](std::optional<bool> admission) {
        if (admission.value_or(false))
            sendNextBlob(state);
        else
            state->completed({admission.has_value() ? RemoteDisposition::review : RemoteDisposition::unverified,
                              {}, {}});
    }, allowTestLoopback);
}
} // namespace workbox::prototype
