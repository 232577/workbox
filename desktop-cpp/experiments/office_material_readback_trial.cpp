// Disposable contract oracle: no live Office session, credentials, uploads or website updates.
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLockFile>
#include <QNetworkAccessManager>
#include <QNetworkProxy>
#include <QNetworkReply>
#include <QRegularExpression>
#include <QSaveFile>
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
    const bool handoff=args.size()==5 && args[4]==QStringLiteral("--fixture-handoff");
    if(args.size()!=4 && !handoff)return 2;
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
    auto finish=[&app](const char* state) {
        std::cout<<state<<'\n';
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
    const auto statePath=QStringLiteral("/fixture/origin/task/301");
    const auto updatePath=QStringLiteral("/fixture/origin/task/301/complete");
    const QJsonObject binding{{"task",301},{"account","anonymous-site-worker"},{"revision","fixture-round-1"},
        {"business",business},{"event",27},{"material",material},{"digest",QString::fromLatin1(digest)}};
    const auto boundState=[&binding](const char* state) {
        auto copy=binding;
        copy.insert("state",state);
        return copy;
    };
    const auto marker=QDir(root.absoluteFilePath()).filePath(QStringLiteral("attempt-27.json"));
    const auto attemptBytes=QJsonDocument(binding).toJson(QJsonDocument::Compact);
    QLockFile lock(marker+QStringLiteral(".lock"));
    if(handoff && !lock.tryLock(0)) {
        if(lock.error()!=QLockFile::LockFailedError)return 2;
        std::cout<<"busy"<<'\n';  // Contention is not a failed delivery or an unknown egress.
        return 0;
    }
    const auto siteRequest=[&origin](const QString& path) {
        auto req=request(origin,path,"application/json");
        req.setRawHeader("Authorization","Bearer anonymous-origin-fixture-2026");
        return req;
    };
    const auto observe=[&] {
        getBytes(manager.get(siteRequest(statePath)),4096,"application/json",[&](QByteArray bytes) {
            finish(QJsonDocument::fromJson(bytes).object()==boundState("done") &&
                source==loadFixture(archive) ? "confirmed" : "review");
        });
    };
    const auto advance=[&] {
        const QFileInfo previous(marker);
        if(previous.exists() || previous.isSymLink()) {
            QFile f(marker);
            if(!previous.isFile()||previous.isSymLink()||previous.size()!=attemptBytes.size()||
                !f.open(QIODevice::ReadOnly)||f.read(attemptBytes.size()+1)!=attemptBytes) {
                finish("review");return;
            }
            observe();  // A prior attempt can be observed, never sent again.
            return;
        }
        getBytes(manager.get(siteRequest(statePath)),4096,"application/json",[&](QByteArray bytes) {
            if(QJsonDocument::fromJson(bytes).object()!=boundState("working")) {
                finish("review");return;
            }
            getBytes(manager.get(request(origin,statusPath,"application/json")),4096,"application/json",
                [&](QByteArray fresh) {
                    if(!matchesReceipt(fresh) || source!=loadFixture(archive)) {
                        finish("review");return;
                    }
                    QSaveFile record(marker);
                    record.setDirectWriteFallback(false);
                    if(!record.open(QIODevice::WriteOnly)||record.write(attemptBytes)!=attemptBytes.size()||
                        !record.commit()||source!=loadFixture(archive)) {
                        finish("review");return;
                    }
                    auto req=siteRequest(updatePath);
                    req.setHeader(QNetworkRequest::ContentTypeHeader,"application/json");
                    getBytes(manager.post(req,attemptBytes),4096,"application/json",
                        [&](QByteArray) { observe(); }); // An HTTP error does not establish failure or success.
                });
        });
    };
    getBytes(manager.get(request(origin,statusPath,"application/json")),4096,"application/json",
        [&](QByteArray bytes) {
            if (!matchesReceipt(bytes) || loadFixture(archive)!=source) {
                finish("review");return;
            }
            const auto filePath=QStringLiteral("/fixture/manual-copy/")+QLatin1StringView(business)+
                '/'+QLatin1StringView(material);
            getBytes(manager.get(request(origin,filePath,documentMime)),source.size(),documentMime,
                [&](QByteArray downloaded) {
                    if (downloaded!=source || source!=loadFixture(archive)) {
                        finish("review");return;
                    }
                    // A correct copy does not prove the recipient is still authorized.
                    // Fetch the exact receipt again before considering it usable.
                    getBytes(manager.get(request(origin,statusPath,"application/json")),4096,"application/json",
                        [&](QByteArray fresh) {
                            if(!matchesReceipt(fresh) || source!=loadFixture(archive)) finish("review");
                            else if(handoff) advance();
                            else finish("verified");
                        });
                });
        });
    QTimer::singleShot(handoff ? 16000 : 8100,&app,[&app]{app.exit(3);});
    return app.exec();
}
