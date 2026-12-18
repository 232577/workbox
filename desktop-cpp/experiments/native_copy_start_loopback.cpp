// Anonymous loopback C++ proof. Not an application entry point.
#include "delivery_attempt_journal.hpp"
#include "original_site_snapshot.hpp"
#include "project_store.hpp"

#include <QCoreApplication>
#include <QDir>
#include <QEventLoop>
#include <QFileInfo>
#include <QJsonDocument>
#include <QNetworkAccessManager>
#include <QNetworkProxy>
#include <QNetworkReply>
#include <QRegularExpression>
#include <QTimer>
#include <iostream>
#ifdef WORKBOX_COPY_START_WEBENGINE_FIXTURE
#include <QApplication>
#include "native_copy_start_fixture_page.hpp"
#endif

using namespace workbox::original_site;

namespace {
constexpr auto fixtureAccount = "fixture-a";
constexpr auto fixtureTask = "201";
constexpr auto fixtureTitle = "Anonymous facade survey";

std::filesystem::path nativePath(const QString& value)
{
#ifdef _WIN32
    return std::filesystem::path(value.toStdWString());
#else
    return std::filesystem::path(value.toStdString());
#endif
}

QJsonObject exchange(QNetworkAccessManager& manager, int port, bool sendsStart)
{
    const auto endpoint = sendsStart ? QStringLiteral("/fixture/start-material") : QStringLiteral("/fixture/copy-snapshot");
    QNetworkRequest request(QUrl(QStringLiteral("http://127.0.0.1:%1").arg(port) + endpoint));
    request.setAttribute(QNetworkRequest::RedirectPolicyAttribute,QNetworkRequest::ManualRedirectPolicy);
    request.setRawHeader("X-WorkBox-Test-Scope","anonymous-copy-start-v1");
    if (!sendsStart) {
        request.setAttribute(QNetworkRequest::CacheLoadControlAttribute,QNetworkRequest::AlwaysNetwork);
        request.setAttribute(QNetworkRequest::CacheSaveControlAttribute,false);
        request.setRawHeader("Cache-Control","no-cache, no-store");
    }
    request.setHeader(QNetworkRequest::ContentTypeHeader,"application/json");
    const auto payload = QJsonDocument(QJsonObject{{"task", fixtureTask}, {"account", fixtureAccount}})
            .toJson(QJsonDocument::Compact);
    auto* reply = sendsStart ? manager.post(request,payload) : manager.get(request);
    reply->setReadBufferSize(4097);
    QEventLoop wait;
    QObject::connect(reply,&QNetworkReply::finished,&wait,&QEventLoop::quit);
    QObject::connect(reply,&QIODevice::readyRead,&wait,[reply]{if(reply->bytesAvailable()>4096)reply->abort();});
    QTimer::singleShot(1600,reply,[reply]{if(!reply->isFinished())reply->abort();});
    if(!reply->isFinished()) wait.exec();
    const auto result = reply->error()==QNetworkReply::NoError &&
            reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt()==200
            ? QJsonDocument::fromJson(reply->read(4097)).object() : QJsonObject{};
    reply->deleteLater();
    return result;
}

bool trustedFixture(const Snapshot& snapshot)
{
    return snapshot.account && canonicalUsername(snapshot.account->username)==QLatin1String(fixtureAccount) &&
            snapshot.account->role==Role::material && snapshot.tasks.size()==1 &&
            snapshot.tasks.front().id==QLatin1String(fixtureTask) &&
            snapshot.tasks.front().title==QLatin1String(fixtureTitle) &&
            snapshot.tasks.front().owner==QLatin1String(fixtureAccount);
}
}

int main(int argc,char** argv)
{
#ifdef WORKBOX_COPY_START_WEBENGINE_FIXTURE
    QApplication app(argc,argv);
#else
    QCoreApplication app(argc,argv);
#endif
    const auto args=app.arguments();
    bool valid=false;
    int port=args.size()==3 ? args[2].toInt(&valid):0;
    if(!valid || port<1024 || port>65535)return 2;
    const QFileInfo fixture(args[1]);
    if(!fixture.isDir() || fixture.isSymLink() || fixture.isJunction() ||
            fixture.dir().canonicalPath()!=QDir(QDir::tempPath()).canonicalPath() ||
            !QRegularExpression(QStringLiteral("^wb-copystart-[a-z0-9_]{8}$")).match(fixture.fileName()).hasMatch())return 2;
    const QDir root(fixture.canonicalFilePath());
    const QFileInfo database(root.filePath("fixture.sqlite3"));
    const QFileInfo marker(root.filePath("anonymous-copy-start.db"));
    if(!database.isFile()||database.isSymLink()||database.isJunction()||
            database.absoluteFilePath()!=database.canonicalFilePath()||marker.isSymLink()||marker.isJunction()||
            (marker.exists() && !marker.isFile()))return 2;
    try {
        workbox::prototype::ProjectStore local(nativePath(database.absoluteFilePath()));
        QNetworkAccessManager manager;
        manager.setProxy(QNetworkProxy::NoProxy);
        const auto before = decodeSnapshot(exchange(manager,port,false));
        if(!trustedFixture(before)) { std::cout<<"refused"<<std::endl; return 0; }
        if(before.tasks.front().stage==Stage::working) { std::cout<<"already-working"<<std::endl; return 0; }
#ifdef WORKBOX_COPY_START_WEBENGINE_FIXTURE
        CopyStartFixtureBrowser browser(port);
        if(!browser.prepare(before.tasks.front().revision)) { std::cout<<"refused"<<std::endl; return 0; }
#endif
        CopiedStartTrial trial;
        const auto verify = [&](const Account& account,const Task& task){
            return local.verifiesCopiedSiteStart(2,{canonicalUsername(account.username).toStdString(),
                task.id.toStdString(),task.title.toStdString(),task.revision.toStdString()});
        };
        const auto reserve=[&](const Account&,const Task& row){
            try {
                workbox::experiment::Journal journal(nativePath(marker.absoluteFilePath()));
                const auto revision=row.revision.toStdString();
                journal.remember({"fixture-copy-start","anonymous-copy-fixture",fixtureTask,revision,1});
                return true;
            } catch(const std::runtime_error&) {return false;}
        };
        if(!trial.begin(before, QString::fromLatin1(fixtureTask), verify, reserve)){
            std::cout<<(QFileInfo(marker.absoluteFilePath()).exists()?"pending":"refused")<<std::endl;
            return 0;
        }
#ifdef WORKBOX_COPY_START_WEBENGINE_FIXTURE
        browser.dispatch();
#else
        (void)exchange(manager,port,true); // Its status cannot establish the outcome.
#endif
        const auto after = decodeSnapshot(exchange(manager,port,false));
        std::cout<<(trustedFixture(after)&&trial.observe(after)?"verified":"pending")<<std::endl;
        return 0;
    } catch(const std::exception&) {
        std::cout<<(QFileInfo(marker.absoluteFilePath()).exists()?"pending":"refused")<<std::endl;
        return 0;
    }
}
