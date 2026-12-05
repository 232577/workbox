#include "collaboration_http.hpp"

#include <QJsonDocument>
#include <QJsonObject>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QRegularExpression>
#include <QTimer>
#include <QVariant>
#include <limits>
#include <memory>
#include <utility>

namespace workbox::prototype {
namespace {
constexpr qsizetype maxReceipt = 4096;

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
}

bool submitDelivery(QNetworkAccessManager& manager, const QUrl& base, const QByteArray& token,
                    const DeliveryIntent& intent, std::function<void(DeliveryResult)> completed,
                    bool allowTestLoopback)
{
    const auto allowedScheme = base.scheme() == "https" ||
        (allowTestLoopback && base.scheme() == "http" && base.host() == "127.0.0.1" && base.port(0) > 0);
    static const QRegularExpression credential(QStringLiteral("\\A[A-Za-z0-9._~-]{16,512}\\z"));
    static const QRegularExpression digest(QStringLiteral("\\A[a-f0-9]{64}\\z"));
    if (!base.isValid() || !allowedScheme || base.host().isEmpty() || !base.userInfo().isEmpty() ||
            (base.path() != "/" && !base.path().isEmpty()) || base.hasQuery() || base.hasFragment() ||
            intent.project.isNull() || intent.request.isNull() || intent.expectedRevision < 1 ||
            intent.expectedRevision == std::numeric_limits<qint64>::max() || !completed ||
            !credential.match(QString::fromLatin1(token)).hasMatch() ||
            !digest.match(QString::fromLatin1(intent.digest)).hasMatch())
        return false;

    auto url = base;
    url.setPath(QStringLiteral("/v1/deliveries"));
    QNetworkRequest request(url);
    request.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::ManualRedirectPolicy);
    request.setHeader(QNetworkRequest::ContentTypeHeader, QStringLiteral("application/json"));
    request.setRawHeader("Authorization", "Bearer " + token);
    const QJsonObject payload{{"request", intent.request.toString(QUuid::WithoutBraces)},
        {"project", intent.project.toString(QUuid::WithoutBraces)}, {"revision", intent.expectedRevision},
        {"digest", QString::fromLatin1(intent.digest)}};
    auto* reply = manager.post(request, QJsonDocument(payload).toJson(QJsonDocument::Compact));
    reply->setReadBufferSize(maxReceipt + 1);
    QTimer::singleShot(5000, reply, [reply] { if (!reply->isFinished()) reply->abort(); });
    const auto buffer = std::make_shared<QByteArray>();
    QObject::connect(reply, &QNetworkReply::readyRead, reply, [reply, buffer] {
        if (buffer->size() <= maxReceipt) buffer->append(reply->read(maxReceipt + 1 - buffer->size()));
        if (buffer->size() > maxReceipt) reply->abort();
    });
    QObject::connect(reply, &QNetworkReply::finished, reply,
                     [reply, buffer, intent, completed = std::move(completed)] {
        DeliveryResult result{RemoteDisposition::unverified, {}, {}};
        const auto status = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
        if (status == 403 || status == 409) {
            result.disposition = RemoteDisposition::review;
        } else if (status == 200 && reply->error() == QNetworkReply::NoError &&
                reply->header(QNetworkRequest::ContentTypeHeader).toString().section(';', 0, 0).trimmed()
                    == "application/json" && buffer->size() <= maxReceipt) {
            buffer->append(reply->read(maxReceipt + 1 - buffer->size()));
            if (buffer->size() <= maxReceipt) result = decode(*buffer, intent);
        }
        reply->deleteLater();
        completed(result);
    });
    return true;
}
} // namespace workbox::prototype
