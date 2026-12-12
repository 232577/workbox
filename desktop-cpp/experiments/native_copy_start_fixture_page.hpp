#pragma once
// Only an anonymous loopback fixture page, never a production browser profile.
#include <QEventLoop>
#include <QJsonArray>
#include <QJsonDocument>
#include <QTimer>
#include <QWebEnginePage>
#include <QWebEngineProfile>
#include <QWebEngineSettings>
#include <QWebEngineUrlRequestInfo>
#include <QWebEngineUrlRequestInterceptor>
#include <memory>
#include <utility>

class CopyStartFixtureRequests final : public QWebEngineUrlRequestInterceptor {
public:
    explicit CopyStartFixtureRequests(QUrl entry) : entry_(std::move(entry)) {}
    void interceptRequest(QWebEngineUrlRequestInfo& info) override {
        const auto url = info.requestUrl();
        const auto method = info.requestMethod();
        auto start = entry_;
        start.setPath(QStringLiteral("/fixture/start-material"));
        if (!((method == "GET" && url == entry_) ||
              (method == "POST" && url == start && info.firstPartyUrl() == entry_))) info.block(true);
    }
private:
    QUrl entry_;
};

class CopyStartFixturePage final : public QWebEnginePage {
public:
    CopyStartFixturePage(QWebEngineProfile* profile, QUrl entry) : QWebEnginePage(profile), entry_(std::move(entry)) {}
protected:
    bool acceptNavigationRequest(const QUrl& url, NavigationType, bool mainFrame) override {
        return mainFrame && url == entry_;
    }
    QWebEnginePage* createWindow(WebWindowType) override { return nullptr; }
private:
    QUrl entry_;
};

class CopyStartFixtureBrowser final {
public:
    explicit CopyStartFixtureBrowser(int port) :
        entry_(QStringLiteral("http://127.0.0.1:%1/fixture/copy-board").arg(port)),
        requests_(entry_), page_(&profile_,entry_) {
        profile_.setUrlRequestInterceptor(&requests_);
        profile_.setHttpCacheType(QWebEngineProfile::NoCache);
        profile_.setPersistentCookiesPolicy(QWebEngineProfile::NoPersistentCookies);
        page_.settings()->setAttribute(QWebEngineSettings::JavascriptCanOpenWindows,false);
    }

    bool prepare(const QString& revision) {
        revision_ = revision;
        QEventLoop ready;
        bool loaded = false;
        auto connection = QObject::connect(&page_,&QWebEnginePage::loadFinished,&ready,[&](bool ok){
            loaded = ok;
            ready.quit();
        });
        QTimer::singleShot(3500,&ready,&QEventLoop::quit);
        page_.load(entry_);
        ready.exec();
        QObject::disconnect(connection);
        return loaded && page_.url()==entry_ && checkButton(false);
    }

    void dispatch() {
        if (page_.url()!=entry_ || !checkButton(true)) return;
        // Wait for the fixture click handler, not for the POST's claim of success.
        for (int i=0; i<12; ++i) {
            if (evaluate(QStringLiteral("document.body.dataset.settled==='1'"))) return;
            QEventLoop wait;
            QTimer::singleShot(40,&wait,&QEventLoop::quit);
            wait.exec();
        }
    }

private:
    bool checkButton(bool click) {
        const auto valued = QJsonDocument(QJsonArray{revision_,click}).toJson(QJsonDocument::Compact);
        return evaluate(QStringLiteral(R"JS((([revision,click])=>{
          const rows=document.querySelectorAll('[data-copy-task]');
          if(rows.length!==1)return false;
          const row=rows[0], buttons=row.querySelectorAll('button[data-copy-start]');
          if(buttons.length!==1)return false;
          const button=buttons[0];
          if(row.dataset.copyTask!=='201'||row.dataset.account!=='fixture-a'||row.dataset.owner!=='fixture-a'
             ||row.dataset.stage!=='ready'||row.dataset.revision!==revision
             ||row.querySelector('.title')?.textContent!=='Anonymous facade survey'
             ||button.disabled||!button.getClientRects().length)return false;
          if(click)button.click();
          return true;
        })(%1))JS").arg(QString::fromUtf8(valued)));
    }

    bool evaluate(const QString& script) {
        QEventLoop ready;
        bool value = false;
        // The callback cannot access stack storage after the bounded wait.
        auto context = std::make_shared<std::pair<QEventLoop*,bool*>>(&ready,&value);
        page_.runJavaScript(script,[context](const QVariant& result){
            if (!context->first) return;
            *context->second = result.toBool();
            context->first->quit();
        });
        QTimer::singleShot(700,&ready,&QEventLoop::quit);
        ready.exec();
        context->first = nullptr;
        return value;
    }
    const QUrl entry_;
    CopyStartFixtureRequests requests_;
    QWebEngineProfile profile_;
    CopyStartFixturePage page_;
    QString revision_;
};
