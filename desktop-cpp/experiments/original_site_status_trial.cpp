// WS07: an anonymous loopback-only transport and protected read-back trial.
#include "original_site_status_fixture.hpp"
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QEventLoop>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLockFile>
#include <QNetworkAccessManager>
#include <QNetworkProxy>
#include <QNetworkReply>
#include <QNetworkRequest>
#include <QRegularExpression>
#include <QSaveFile>
#include <QTimer>
#include <iostream>
#include <optional>

namespace {
constexpr auto task = "201";
constexpr auto account = "fixture-a";
constexpr auto title = "Shared title";
constexpr auto revision = "fixture-r7";
constexpr auto event = 73;

std::optional<QByteArray> bounded(const QFileInfo& info, qint64 limit)
{
    if (!info.isFile() || info.isSymLink() || info.isJunction() || info.size() <= 0 || info.size() > limit)
        return std::nullopt;
    QFile file(info.absoluteFilePath());
    if (!file.open(QIODevice::ReadOnly)) return std::nullopt;
    const auto bytes = file.read(limit + 1);
    return bytes.size() == info.size() ? std::optional(bytes) : std::nullopt;
}

bool validArchive(const QDir& root)
{
    const auto proof = bounded(QFileInfo(root.filePath("archive-proof.json")), 1024);
    const auto data = bounded(QFileInfo(root.filePath("archive-fixture.txt")), 2048);
    if (!proof || !data) return false;
    const auto row = QJsonDocument::fromJson(*proof).object();
    return row.size() == 6 && row.value("project") == 17 && row.value("event") == event &&
        row.value("task") == task && row.value("account") == account && row.value("revision") == revision &&
        row.value("sha256").toString().toLatin1() == QCryptographicHash::hash(*data,QCryptographicHash::Sha256).toHex();
}

std::optional<QJsonObject> fetch(QNetworkAccessManager& manager, const QUrl& origin, bool submit = false)
{
    auto url = origin;
    url.setPath(submit ? "/fixture/complete-material" : "/fixture/current-task");
    QNetworkRequest request(url);
    request.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::ManualRedirectPolicy);
    request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json");
    request.setRawHeader("X-WorkBox-Test-Scope", "anonymous-status-v1");
    const QByteArray data = QJsonDocument(QJsonObject{{"id",task},{"account",account},{"revision",revision},{"event",event}})
        .toJson(QJsonDocument::Compact);
    auto* reply = submit ? manager.post(request, data) : manager.get(request);
    reply->setReadBufferSize(4097);
    QEventLoop loop;
    QObject::connect(reply, &QNetworkReply::finished, &loop, &QEventLoop::quit);
    QTimer::singleShot(2000, reply, [reply]{ if (!reply->isFinished()) reply->abort(); });
    QByteArray body;
    QObject::connect(reply, &QNetworkReply::readyRead, &loop, [&] {
        body.append(reply->read(4097-body.size()));
        if (body.size() > 4096) reply->abort();
    });
    if (!reply->isFinished()) loop.exec();
    if (body.size() <= 4096) body.append(reply->read(4097-body.size()));
    const bool valid = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt() == 200 &&
        reply->error() == QNetworkReply::NoError && body.size() <= 4096;
    reply->deleteLater();
    if (!valid) return std::nullopt;
    auto result = QJsonDocument::fromJson(body);
    if (!result.isObject()) return std::nullopt;
    return result.object();
}

QString status(const std::optional<QJsonObject>& snapshot)
{
    if (!snapshot || snapshot->size() != 6 || snapshot->value("id") != task ||
        snapshot->value("account") != account || snapshot->value("owner") != account ||
        snapshot->value("title") != title || snapshot->value("revision") != revision) return {};
    return snapshot->value("stage").toString();
}

}

const char* workboxStatusTrial(const QDir& root, int port, const std::function<void()>& browserSubmit)
{
    if (!validArchive(root)) return "refused";
    QLockFile lock(root.filePath("status-trial.lock"));
    lock.setStaleLockTime(0);
    if (!lock.tryLock()) return "pending";
    QNetworkAccessManager manager;
    manager.setProxy(QNetworkProxy::NoProxy);
    const QUrl origin("http://127.0.0.1:" + QString::number(port));
    const auto before = status(fetch(manager, origin));
    if (before == "completed") return "verified";
    if (before != "working") return QFileInfo::exists(root.filePath("attempt.json")) ? "pending" : "refused";
    const QFileInfo attempt(root.filePath("attempt.json"));
    if (attempt.exists() || attempt.isSymLink()) return "pending";
    if (!validArchive(root)) return "refused";
    QSaveFile marker(attempt.absoluteFilePath());
    const QByteArray record = R"json({"task":"201","event":73,"revision":"fixture-r7","state":"attempted"})json";
    if (!marker.open(QIODevice::WriteOnly) || marker.write(record) != record.size() || !marker.commit()) return "pending";
    if (browserSubmit) browserSubmit();
    else (void)fetch(manager, origin, true);
    // A response, including a timeout, never confirms the status.
    return status(fetch(manager, origin)) == "completed" ? "verified" : "pending";
}

std::optional<QDir> workboxStatusFixtureRoot(const QString& path)
{
    const QFileInfo directory(path);
    if (!directory.isDir() || directory.isSymLink() || directory.isJunction() ||
        directory.dir().canonicalPath() != QDir(QDir::tempPath()).canonicalPath()) return std::nullopt;
    const QDir root(directory.canonicalFilePath());
    if (!QRegularExpression(QStringLiteral("^wb-status-[a-z0-9_]{8}$")).match(root.dirName()).hasMatch())
        return std::nullopt;
    return root;
}

#ifndef WORKBOX_STATUS_FIXTURE_LIBRARY
int main(int argc, char** argv)
{
    QCoreApplication app(argc, argv);
    const auto args = app.arguments();
    bool validPort = false;
    const int port = args.size() == 3 ? args[2].toInt(&validPort) : 0;
    if (!validPort || port < 1024 || port > 65535) return 2;
    const auto root = workboxStatusFixtureRoot(args[1]);
    if (!root) return 2;
    std::cout << workboxStatusTrial(*root, port) << '\n';
}
#endif
