// Visible, disposable WS07 loopback page; no profiles or credentials.
#include "original_site_status_fixture.hpp"
#include "project_store.hpp"
#include "zip_source_integrity.hpp"

#include <QApplication>
#include <QCryptographicHash>
#include <QEventLoop>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLockFile>
#include <QNetworkAccessManager>
#include <QNetworkProxy>
#include <QNetworkReply>
#include <QRegularExpression>
#include <QSaveFile>
#include <QTimer>
#include <QWebEngineDownloadRequest>
#include <QWebEnginePage>
#include <QWebEngineProfile>
#include <QWebEngineSettings>
#include <QWebEngineUrlRequestInfo>
#include <QWebEngineUrlRequestInterceptor>
#include <QWebEngineView>
#include <iostream>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace {
class LocalStatusRequests final : public QWebEngineUrlRequestInterceptor {
public:
    LocalStatusRequests(int port, bool actual) : port_(port), actual_(actual) {}
    void interceptRequest(QWebEngineUrlRequestInfo& info) override {
        const auto url = info.requestUrl();
        const auto method = info.requestMethod();
        if (url.scheme() != QStringLiteral("http") || url.host() != QStringLiteral("127.0.0.1") ||
            url.port() != port_ || !url.userInfo().isEmpty() || url.hasQuery() || url.hasFragment() ||
            !((method == "GET" && url.path() == QStringLiteral("/fixture/page")) ||
              (method == "POST" && (url.path() == QStringLiteral("/fixture/complete-material") ||
                (actual_ && url.path() == QStringLiteral("/fixture/start-material"))) &&
               info.firstPartyUrl() == QUrl(QStringLiteral("http://127.0.0.1:%1/fixture/page").arg(port_)))))
            info.block(true);
    }
private:
    int port_;
    bool actual_;
};

class StatusPage final : public QWebEnginePage {
public:
    StatusPage(QWebEngineProfile* profile, const QUrl& entry) : QWebEnginePage(profile), entry_(entry) {}
protected:
    bool acceptNavigationRequest(const QUrl& url, NavigationType, bool mainFrame) override {
        return mainFrame && url == entry_;
    }
    QWebEnginePage* createWindow(WebWindowType) override { return nullptr; }
private:
    QUrl entry_;
};

void clickFixture(QWebEnginePage& page, const QUrl& entry)
{
    if (page.url() != entry) return;
    page.runJavaScript(QStringLiteral(R"JS((()=>{
        const matches=[...document.querySelectorAll('#task-201')];
        if(matches.length!==1)return;
        const row=matches[0];
        const button=row.querySelector('button');
        if(row.dataset.id==='201'&&row.dataset.account==='fixture-a'&&row.dataset.owner==='fixture-a'
          &&row.dataset.revision==='fixture-r7'&&row.dataset.stage==='working'&&button&&!button.disabled
          &&row.querySelector('.title')?.textContent==='Shared title')button.click();
    })())JS"));
    QEventLoop loop;
    QTimer::singleShot(700, &loop, &QEventLoop::quit);
    loop.exec();
}

std::filesystem::path nativePath(const QString& input)
{
#ifdef _WIN32
    return std::filesystem::path(input.toStdWString());
#else
    return std::filesystem::path(input.toStdString());
#endif
}

using workbox::prototype::VerifiedSiteDelivery;
QJsonObject siteIdentity(const VerifiedSiteDelivery& proof)
{
    return {{"id",QString::fromStdString(proof.task)},{"account",QString::fromStdString(proof.account)},
            {"owner",QString::fromStdString(proof.account)},{"title",QString::fromStdString(proof.title)},
            {"revision",QString::fromStdString(proof.revision)}};
}

QString readStage(int port, const QJsonObject& identity)
{
    QNetworkAccessManager transport;
    transport.setProxy(QNetworkProxy::NoProxy);
    QNetworkRequest input(QUrl(QStringLiteral("http://127.0.0.1:%1/fixture/current-task").arg(port)));
    input.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::ManualRedirectPolicy);
    input.setRawHeader("X-WorkBox-Test-Scope", "anonymous-status-v1");
    auto* reply=transport.get(input);
    reply->setReadBufferSize(4097);
    QEventLoop loop;
    QObject::connect(reply,&QNetworkReply::finished,&loop,&QEventLoop::quit);
    QObject::connect(reply,&QIODevice::readyRead,&loop,[reply]{if(reply->bytesAvailable()>4096)reply->abort();});
    QTimer::singleShot(1500,reply,[reply]{if(!reply->isFinished())reply->abort();});
    if (!reply->isFinished()) loop.exec();
    if (reply->error()!=QNetworkReply::NoError ||
            reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt()!=200) return {};
    auto object=QJsonDocument::fromJson(reply->read(4097)).object();
    const auto stage=object.take("stage").toString();
    return object == identity ? stage : QString{};
}

bool verifyOrdinaryFixture(const QDir& root, const std::filesystem::path& archive,
                           std::string_view signature, std::string_view serialized)
{
    const auto utf8=archive.generic_u8string();
    const QString folder=QString::fromUtf8(reinterpret_cast<const char*>(utf8.data()),qsizetype(utf8.size()));
    const QFileInfo dir(folder);
    if (!dir.isDir() || dir.isSymLink() || dir.isJunction() || dir.canonicalFilePath()!=folder ||
            !folder.startsWith(root.canonicalPath()+'/')) return false;
    const QStringList names{QStringLiteral("guide.txt"),QStringLiteral("notes.txt")};
    const auto inventory=[&] {
        if (QDir(folder).entryList(QDir::AllEntries|QDir::NoDotAndDotDot|QDir::System|QDir::Hidden,QDir::Name)!=names)
            return false;
#ifdef _WIN32
        for (const auto& name:names) {
            WIN32_FIND_STREAM_DATA stream{};
            const auto path=QDir::toNativeSeparators(QDir(folder).filePath(name)).toStdWString();
            const auto it=FindFirstStreamW(path.c_str(),FindStreamInfoStandard,&stream,0);
            if (it==INVALID_HANDLE_VALUE) return false;
            const bool plain=std::wstring_view(stream.cStreamName)==L"::$DATA" &&
                !FindNextStreamW(it,&stream) && GetLastError()==ERROR_HANDLE_EOF;
            FindClose(it);
            if (!plain) return false;
        }
        return true;
#else
        return false;
#endif
    };
    if (!inventory()) return false;
    const auto manifest=QJsonDocument::fromJson(QByteArray(serialized.data(),qsizetype(serialized.size()))).array();
    if (manifest.size()!=names.size()) return false;
    QJsonArray binding;
    std::array<std::int64_t,2> sizes{};
    std::array<std::string,2> digests;
    for (qsizetype i=0;i<names.size();++i) {
        const auto row=manifest[i].toObject();
        const auto name=row.value("path").toString();
        const auto bytes=row.value("size").toInteger(-1);
        const auto digest=row.value("sha256").toString();
        if (row.size()!=3 || name!=names[i] || bytes<1 || bytes>4096 || digest.size()!=64) return false;
        const QFileInfo file(QDir(folder).filePath(name));
        if (!file.isFile() || file.isSymLink() || file.isJunction() || file.canonicalFilePath()!=file.absoluteFilePath())
            return false;
        const auto slot=static_cast<std::size_t>(i);
        sizes[slot]=bytes; digests[slot]=digest.toStdString();
        binding.append(QJsonArray{name,digest});
    }
    if (QCryptographicHash::hash(QJsonDocument(binding).toJson(QJsonDocument::Compact),
                                QCryptographicHash::Sha256).toHex().toStdString()!=signature) return false;
    // Use the established Windows locked byte reader for both known fixture files.
    // This accepts only the fixture's two small plain files, not a general folder upload.
    const auto one=nativePath(QDir::toNativeSeparators(QDir(folder).filePath(names[0])));
    const auto two=nativePath(QDir::toNativeSeparators(QDir(folder).filePath(names[1])));
    return workbox::prototype::withVerifiedZipSourceForTrial(one,sizes[0],digests[0],{},[&]{
        return workbox::prototype::withVerifiedZipSourceForTrial(two,sizes[1],digests[1],{},inventory);
    });
}

const char* realArchiveTrial(QWebEnginePage& page, const QUrl& entry, const QDir& root,
                             qint64 zip, qint64 event)
{
    const QFileInfo db(root.filePath("fixture.sqlite3"));
    if (!db.isFile() || db.isSymLink() || db.isJunction() || db.canonicalFilePath()!=db.absoluteFilePath()) return "refused";
    const auto read = [&] {
        using workbox::prototype::ProjectStore;
        return ProjectStore(nativePath(db.absoluteFilePath()))
            .verifyPendingZipSiteDelivery(3,zip,event,nativePath(root.absolutePath()));
    };
    const auto first = read();
    // This executable has no path to authorize production data or task routing.
    if (!first || first->account!="fixture-account" || first->task!="301" ||
            first->title!="Anonymous reference ZIP 3" || first->revision!="fixture-revision") return "refused";
    const auto identity=siteIdentity(*first);
    QLockFile lock(root.filePath("archive-status-trial.lock"));
    lock.setStaleLockTime(0);
    if (!lock.tryLock()) return "pending";
    const auto authorization=QJsonDocument(QJsonArray{identity,QString::number(event)}).toJson(QJsonDocument::Compact);
    const auto freshMatches = [&] {
        const auto fresh=read();
        return fresh && siteIdentity(*fresh)==identity && fresh->round==first->round &&
            fresh->returnRevision==first->returnRevision;
    };
    const auto rememberResult = [&](const char* outcome) {
        if (!freshMatches()) return false;
        const QFileInfo target(root.filePath("archive-status-result.json"));
        if (target.isSymLink() || target.isJunction() || (target.exists() && !target.isFile())) return false;
        QSaveFile file(target.absoluteFilePath());
        const auto bytes = QJsonDocument(QJsonObject{
            {"identity",identity},{"project",3},{"event",QString::number(event)},{"zip",QString::number(zip)},
            {"round",QString::number(first->round)},{"state",QString::fromLatin1(outcome)}}).toJson(QJsonDocument::Compact);
        return file.open(QIODevice::WriteOnly) && file.write(bytes)==bytes.size() && file.commit();
    };
    const auto dispatch = [&](const char* key, const QString& previous, const QString& action) {
        const QFileInfo marker(root.filePath(QLatin1StringView(key)));
        if (marker.exists() || marker.isSymLink() || page.url()!=entry || !freshMatches()) return false;
        QSaveFile attempt(marker.absoluteFilePath());
        if (!attempt.open(QIODevice::WriteOnly) || attempt.write(authorization)!=authorization.size() || !attempt.commit())
            return false;
        const auto args=QJsonDocument(QJsonArray{identity,QString::number(event),previous,action}).toJson(QJsonDocument::Compact);
        page.runJavaScript(QStringLiteral(R"JS((()=>{
          const [want,event,stage,action]=%1
          const rows=[...document.querySelectorAll('[data-bound-task]')].filter(row=>row.dataset.id===want.id)
          if(rows.length!==1)return
          const row=rows[0], button=row.querySelector('button')
          if(row.dataset.account===want.account && row.dataset.owner===want.owner && row.dataset.revision===want.revision
              && row.dataset.event===event && row.dataset.stage===stage && button && button.dataset.action===action &&
              !button.disabled && row.querySelector('.title')?.textContent===want.title)button.click()
        })())JS").arg(QString::fromUtf8(args)));
        QEventLoop loop;
        QTimer::singleShot(650,&loop,&QEventLoop::quit);
        loop.exec();
        return true;
    };
    auto stage=readStage(entry.port(),identity);
    if (stage=="completed") return rememberResult("verified") ? "verified" : "pending";
    if (stage=="ready" || stage=="returned") {
        // A returned task can only start against its own new local round, never a prior ZIP event.
        if (stage=="returned" && (first->round<2 || first->returnRevision!=first->revision)) return "refused";
        if (!dispatch("archive-status-start.json",stage,QStringLiteral("start"))) return "pending";
        stage=readStage(entry.port(),identity);
        if (stage!="working" || !freshMatches()) return "pending";
        // Force a fresh same-origin DOM so the next button is never the stale 'start' control.
        bool loaded=false;
        QEventLoop reload;
        QObject::connect(&page,&QWebEnginePage::loadFinished,&reload,[&](bool ok){loaded=ok;reload.quit();},Qt::SingleShotConnection);
        QTimer::singleShot(1500,&reload,&QEventLoop::quit);
        page.load(entry);
        reload.exec();
        if (!loaded || page.url()!=entry || readStage(entry.port(),identity)!="working" || !freshMatches()) return "pending";
    } else if (stage!="working") return "refused";
    if (!freshMatches()) return "refused";
    if (!dispatch("archive-status-attempt.json",QStringLiteral("working"),QStringLiteral("complete"))) {
        (void)rememberResult("review");
        return "pending";
    }
    if (readStage(entry.port(),identity)=="completed" && rememberResult("verified")) return "verified";
    (void)rememberResult("review");
    return "pending";
}
}

std::optional<QDir> isolatedDeliveryRoot(const QString& path)
{
    const QFileInfo fixture(path);
    if (fixture.isDir() && !fixture.isSymLink() && !fixture.isJunction() &&
        fixture.dir().canonicalPath() == QDir(QDir::tempPath()).canonicalPath() &&
        QRegularExpression(QStringLiteral("^wb-native-delivery-oracle-[a-z0-9_]{8}$")).match(fixture.fileName()).hasMatch())
        return QDir(fixture.canonicalFilePath());
    return {};
}

int main(int argc, char** argv)
{
    if (argc==4 && std::string_view(argv[1])=="--proof-files") {
        QCoreApplication app(argc,argv);
        const auto args=app.arguments();
        const auto root=isolatedDeliveryRoot(args[2]);
        bool valid=false;
        const auto event=args[3].toLongLong(&valid);
        if (!root || !valid || event<=0) return 2;
        const QFileInfo db(root->filePath("fixture.sqlite3"));
        if (!db.isFile() || db.isSymLink() || db.isJunction() || db.canonicalFilePath()!=db.absoluteFilePath()) return 2;
        const workbox::prototype::ProjectStore snapshot(nativePath(db.absoluteFilePath()));
        const auto proof=snapshot.verifyPendingFileSiteDelivery(3,event,[&](const auto& dir,auto sha,auto manifest) {
            return verifyOrdinaryFixture(*root,dir,sha,manifest);
        });
        const bool match=proof && proof->account=="fixture-account" && proof->task=="301" &&
            proof->title=="Anonymous reference ZIP 3" && proof->revision=="fixture-revision";
        std::cout<<(match?"verified":"refused")<<'\n';
        return 0;
    }
    QApplication app(argc, argv);
    const auto args = app.arguments();
    bool valid = false;
    const bool actual = args.size()==6 && args[3]==QStringLiteral("--actual-zip");
    const int port = (args.size()==3 || actual) ? args[2].toInt(&valid) : 0;
    if (!valid || port < 1024 || port > 65535) return 2;
    auto root = actual ? std::optional<QDir>{} : workboxStatusFixtureRoot(args[1]);
    bool zipOk=false,eventOk=false;
    const auto zip = actual ? args[4].toLongLong(&zipOk) : 0;
    const auto event = actual ? args[5].toLongLong(&eventOk) : 0;
    if (actual && zipOk && eventOk && zip>0 && event>0) root=isolatedDeliveryRoot(args[1]);
    if (!root) return 2;

    const QUrl entry(QStringLiteral("http://127.0.0.1:%1/fixture/page").arg(port));
    LocalStatusRequests interceptor(port,actual);
    QWebEngineProfile profile;
    profile.setUrlRequestInterceptor(&interceptor);
    profile.setHttpCacheType(QWebEngineProfile::NoCache);
    profile.setPersistentCookiesPolicy(QWebEngineProfile::NoPersistentCookies);
    QObject::connect(&profile,&QWebEngineProfile::downloadRequested,&app,[](auto* request){request->cancel();});
    StatusPage page(&profile, entry);
    page.settings()->setAttribute(QWebEngineSettings::ErrorPageEnabled,false);
    QWebEngineView view;
    view.setPage(&page);
    view.resize(780,460);
    view.show();
    QTimer::singleShot(5500, &app, [&app]{app.exit(4);});
    QObject::connect(&page,&QWebEnginePage::loadFinished,&app,[&](bool ok){
        if (!ok || page.url() != entry) { app.exit(3); return; }
        try {
            std::cout << (actual ? realArchiveTrial(page,entry,*root,zip,event)
                : workboxStatusTrial(*root, port, [&]{clickFixture(page,entry);})) << '\n';
        } catch (const std::exception&) { app.exit(5); return; }
        app.exit(0);
    },Qt::SingleShotConnection);
    page.load(entry);
    return app.exec();
}
