// Disposable contract oracle: no live Office session, credentials, uploads or website updates.
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QNetworkAccessManager>
#include <QNetworkProxy>
#include <QNetworkReply>
#include <QRegularExpression>
#include <QTimer>

#include <functional>
#include <iostream>
#include <memory>
#include <utility>

namespace {
constexpr auto token = "Bearer anonymous-office-reader-2026";
constexpr auto documentMime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
constexpr auto business = "2165c503-fd58-4cc9-bc8b-64e743995ef3";
constexpr auto material = "3ba7f560-5fbc-4d18-899e-326dde26397b";
constexpr auto viewer = "anonymous-code-reader";
constexpr auto title = "Anonymous manual 27";
constexpr qsizetype maxDocument = 256 * 1024;

QByteArray loadFixture(const QString& path)
{
    const QFileInfo info(path);
    if (!info.isFile() || info.isSymLink() || info.isJunction() ||
        info.canonicalFilePath()!=info.absoluteFilePath() || info.size()<4 || info.size()>maxDocument) return {};
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) return {};
    const auto bytes=file.read(maxDocument+1);
    if (bytes.size()!=info.size() || !bytes.startsWith("PK\x03\x04")) return {};
    return bytes;
}

QNetworkRequest request(const QUrl& origin, const QString& path, const QByteArray& accept)
{
    QUrl url(origin);
    url.setPath(path);
    QNetworkRequest out(url);
    out.setAttribute(QNetworkRequest::RedirectPolicyAttribute,QNetworkRequest::ManualRedirectPolicy);
    out.setAttribute(QNetworkRequest::CacheLoadControlAttribute,QNetworkRequest::AlwaysNetwork);
    out.setAttribute(QNetworkRequest::CacheSaveControlAttribute,false);
    out.setRawHeader("Authorization",token);
    out.setRawHeader("Accept",accept);
    return out;
}

// Keep the response bounded even without a Content-Length header; never follow a redirect.
void getBytes(QNetworkReply* reply, qsizetype limit, const char* mime,
              std::function<void(QByteArray)> done)
{
    auto buffer=std::make_shared<QByteArray>();
    reply->setReadBufferSize(limit+1);
    QTimer::singleShot(2500,reply,[reply]{if(!reply->isFinished())reply->abort();});
    auto append=[reply,buffer,limit] {
        if (buffer->size()<=limit) buffer->append(reply->read(limit+1-buffer->size()));
        if (buffer->size()>limit && !reply->isFinished()) reply->abort();
    };
    QObject::connect(reply,&QIODevice::readyRead,reply,append);
    QObject::connect(reply,&QNetworkReply::finished,reply,
        [reply,buffer,append,limit,mime,done=std::move(done)] {
            append();
            const auto mimeType=reply->rawHeader("Content-Type").split(';').value(0).trimmed();
            const bool valid=reply->error()==QNetworkReply::NoError &&
                reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt()==200 &&
                !reply->attribute(QNetworkRequest::RedirectionTargetAttribute).isValid() &&
                mimeType==mime && buffer->size()<=limit;
            reply->deleteLater();
            done(valid ? *buffer : QByteArray{});
        });
}
}

int main(int argc,char** argv)
{
    QCoreApplication app(argc,argv);
    const auto args=app.arguments();
    if(args.size()!=4)return 2;
    const QUrl origin(args[1]);
    const QFileInfo root(args[2]);
    if(!origin.isValid()||origin.scheme()!="http"||origin.host()!="127.0.0.1"||origin.port(0)<1024||
        !origin.userInfo().isEmpty()||!origin.path().isEmpty()||origin.hasQuery()||origin.hasFragment()||
        !root.isDir()||root.isSymLink()||root.isJunction()||root.canonicalFilePath()!=root.absoluteFilePath()||
        root.dir().canonicalPath()!=QDir(QDir::tempPath()).canonicalPath()||
        !QRegularExpression(QStringLiteral("^wb-office-proof-[a-z0-9_]{8}$")).match(root.fileName()).hasMatch())return 2;
    const auto archive=QDir(root.absoluteFilePath()).filePath("archived-27.docx");
    const auto source=loadFixture(archive);
    const auto digest=QCryptographicHash::hash(source,QCryptographicHash::Sha256).toHex();
    if(source.isEmpty()||digest!=args[3].toLatin1())return 2;
    auto finish=[&app](bool verified) {
        std::cout<<(verified?"verified":"review")<<'\n';
        app.quit();
    };
    QNetworkAccessManager manager;
    manager.setProxy(QNetworkProxy::NoProxy);
    const auto statusPath=QStringLiteral("/fixture/code-receipt/")+QLatin1StringView(business);
    const QJsonObject exact{{"viewer",viewer},{"business",business},{"title",title},{"material",material},
        {"event",27},{"ready",true}};
    const auto matchesReceipt=[&exact](const QByteArray& bytes) {
        return QJsonDocument::fromJson(bytes).object()==exact;
    };
    getBytes(manager.get(request(origin,statusPath,"application/json")),4096,"application/json",
        [&](QByteArray bytes) {
            if (!matchesReceipt(bytes) || loadFixture(archive)!=source) {
                finish(false);return;
            }
            const auto filePath=QStringLiteral("/fixture/manual-copy/")+QLatin1StringView(business)+
                '/'+QLatin1StringView(material);
            getBytes(manager.get(request(origin,filePath,documentMime)),source.size(),documentMime,
                [&](QByteArray downloaded) {
                    if (downloaded!=source || source!=loadFixture(archive)) {
                        finish(false);return;
                    }
                    // A correct copy does not prove the recipient is still authorized.
                    // Fetch the exact receipt again before considering it usable.
                    getBytes(manager.get(request(origin,statusPath,"application/json")),4096,"application/json",
                        [&](QByteArray fresh) {
                            finish(matchesReceipt(fresh) && source==loadFixture(archive));
                        });
                });
        });
    QTimer::singleShot(8100,&app,[&app]{app.exit(3);});
    return app.exec();
}
