// Visible, disposable WS07 loopback page; no profiles or credentials.
#include "original_site_status_fixture.hpp"

#include <QApplication>
#include <QEventLoop>
#include <QTimer>
#include <QWebEngineDownloadRequest>
#include <QWebEnginePage>
#include <QWebEngineProfile>
#include <QWebEngineSettings>
#include <QWebEngineUrlRequestInfo>
#include <QWebEngineUrlRequestInterceptor>
#include <QWebEngineView>
#include <iostream>

namespace {
class LocalStatusRequests final : public QWebEngineUrlRequestInterceptor {
public:
    explicit LocalStatusRequests(int port) : port_(port) {}
    void interceptRequest(QWebEngineUrlRequestInfo& info) override {
        const auto url = info.requestUrl();
        const auto method = info.requestMethod();
        if (url.scheme() != QStringLiteral("http") || url.host() != QStringLiteral("127.0.0.1") ||
            url.port() != port_ || !url.userInfo().isEmpty() || url.hasQuery() || url.hasFragment() ||
            !((method == "GET" && url.path() == QStringLiteral("/fixture/page")) ||
              (method == "POST" && url.path() == QStringLiteral("/fixture/complete-material") &&
               info.firstPartyUrl() == QUrl(QStringLiteral("http://127.0.0.1:%1/fixture/page").arg(port_)))))
            info.block(true);
    }
private:
    int port_;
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
}

int main(int argc, char** argv)
{
    QApplication app(argc, argv);
    const auto args = app.arguments();
    bool valid = false;
    const int port = args.size() == 3 ? args[2].toInt(&valid) : 0;
    if (!valid || port < 1024 || port > 65535) return 2;
    const auto root = workboxStatusFixtureRoot(args[1]);
    if (!root) return 2;

    const QUrl entry(QStringLiteral("http://127.0.0.1:%1/fixture/page").arg(port));
    LocalStatusRequests interceptor(port);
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
        std::cout << workboxStatusTrial(*root, port, [&]{clickFixture(page,entry);}) << '\n';
        app.exit(0);
    },Qt::SingleShotConnection);
    page.load(entry);
    return app.exec();
}
