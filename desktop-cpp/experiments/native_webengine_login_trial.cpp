#include "saved_login_trial.hpp"

#include <QApplication>
#include <QTimer>
#include <QWebEngineDownloadRequest>
#include <QWebEnginePage>
#include <QWebEngineProfile>
#include <QWebEngineScript>
#include <QWebEngineSettings>
#include <QWebEngineUrlRequestInfo>
#include <QWebEngineUrlRequestInterceptor>

#include <atomic>
#include <iostream>
#include <utility>

namespace {
using namespace workbox::qa;
const auto startPath = QStringLiteral("/fixture-saved-login");
const auto sessionPath = QStringLiteral("/fixture-established");
const auto submitPath = QStringLiteral("/fixture-login-submit");

class FixtureRequests final : public QWebEngineUrlRequestInterceptor {
public:
    explicit FixtureRequests(QUrl origin) : origin_(std::move(origin)) {}

    bool sameOrigin(const QUrl& url) const {
        return url.scheme() == origin_.scheme() && url.host() == origin_.host() &&
               url.port() == origin_.port() && url.userInfo().isEmpty() &&
               !url.hasQuery() && !url.hasFragment();
    }

    void interceptRequest(QWebEngineUrlRequestInfo& request) override {
        const auto url = request.requestUrl();
        const auto path = url.path();
        const auto method = request.requestMethod();
        const auto mainFrame = request.resourceType() == QWebEngineUrlRequestInfo::ResourceTypeMainFrame;
        if (sameOrigin(url) && mainFrame &&
            ((method == "GET" && (path == startPath || path == sessionPath)) ||
             (method == "POST" && path == submitPath && allowed.exchange(false))))
            return;
        request.block(true);
    }
    std::atomic_bool allowed{false};

private:
    QUrl origin_;
};

class FixtureLoginPage final : public QWebEnginePage {
public:
    FixtureLoginPage(QWebEngineProfile* profile, const FixtureRequests& requests)
        : QWebEnginePage(profile), requests_(requests) {}

    QWebEnginePage* createWindow(WebWindowType) override { return nullptr; }

    bool acceptNavigationRequest(const QUrl& url, NavigationType, bool mainFrame) override {
        return mainFrame && requests_.sameOrigin(url) &&
               (url.path() == startPath || url.path() == submitPath || url.path() == sessionPath);
    }

private:
    const FixtureRequests& requests_;
};

LoginPage classify(const QString& value) {
    if (value == QStringLiteral("expected")) return LoginPage::signedInAsExpected;
    if (value == QStringLiteral("other")) return LoginPage::signedInAsOther;
    if (value == QStringLiteral("clean")) return LoginPage::cleanSignIn;
    return LoginPage::draftOrUnknown;
}

const auto pageState = QStringLiteral(R"JS(() => {
    const account = document.getElementById('fixture-verified-account')?.textContent;
    if (account) return account === 'fixture-material' ? 'expected' : 'other';
    const matching = document.querySelectorAll('form#fixture-form');
    if (matching.length !== 1) return 'unknown';
    const [form] = matching, user = form.elements.namedItem('fixture_user'),
          pass = form.elements.namedItem('fixture_pass');
    if (form.getAttribute('action') !== '/fixture-login-submit' ||
        form.method !== 'post' || form.target || !user || !pass ||
        user.tagName !== 'INPUT' || pass.tagName !== 'INPUT' ||
        user.readOnly || pass.readOnly || user.disabled || pass.disabled) return 'unknown';
    return user.value || pass.value ? 'draft' : 'clean';
})JS");
} // namespace

int main(int argc, char** argv) {
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    const auto args = app.arguments();
    bool portOk = false;
    const auto port = args.size() == 3 ? args[1].toInt(&portOk) : 0;
    const auto mode = args.size() == 3 ? args[2] : QString{};
    if (!portOk || port < 1024 || port > 65535 ||
        (mode != QStringLiteral("saved") && mode != QStringLiteral("not-saved") &&
         mode != QStringLiteral("deadline")))
        return 2;

    SavedLoginTrial decision;
    const auto ticket = decision.begin(mode != QStringLiteral("not-saved"));
    const QUrl root(QStringLiteral("http://127.0.0.1:%1").arg(port));
    FixtureRequests requests(root);
    QWebEngineProfile profile;
    profile.setUrlRequestInterceptor(&requests);
    profile.setHttpCacheType(QWebEngineProfile::NoCache);
    profile.setPersistentCookiesPolicy(QWebEngineProfile::NoPersistentCookies);
    QObject::connect(&profile, &QWebEngineProfile::downloadRequested, &app,
                     [](QWebEngineDownloadRequest* request) { request->cancel(); });
    FixtureLoginPage page(&profile, requests);
    page.settings()->setAttribute(QWebEngineSettings::ErrorPageEnabled, false);
    page.settings()->setAttribute(QWebEngineSettings::AutoLoadIconsForPage, false);
    bool reported = false;

    const auto report = [&](const QString& suffix = {}) {
        if (reported) return;
        const auto phase = decision.phase();
        if (phase != LoginPhase::ready && phase != LoginPhase::manual && phase != LoginPhase::unavailable)
            return;
        reported = true;
        requests.allowed = false;
        std::cout << (phase == LoginPhase::ready ? "ready" :
                      phase == LoginPhase::manual ? "manual" : "unavailable")
                  << suffix.toStdString() << std::endl;
        if (mode != QStringLiteral("deadline")) app.exit(0);
        else QTimer::singleShot(300, &app, [] { QApplication::quit(); });
    };

    QObject::connect(&page, &QWebEnginePage::loadFinished, &app, [&](bool ok) {
        if (!ok || !requests.sameOrigin(page.url())) {
            decision.expire(ticket);
            report();
            return;
        }
        if (page.url().path() == sessionPath || page.url().path() == submitPath) {
            if (decision.phase() != LoginPhase::verifying) return;
            page.runJavaScript(QStringLiteral("(%1)()").arg(pageState), QWebEngineScript::ApplicationWorld,
                [&](const QVariant& result) {
                    const auto state = classify(result.toString());
                    decision.finished(ticket, state == LoginPage::signedInAsExpected && page.url().path() != sessionPath
                                              ? LoginPage::untrusted : state);
                    report();
                });
            return;
        }

        page.runJavaScript(QStringLiteral("(%1)()").arg(pageState), QWebEngineScript::ApplicationWorld,
            [&](const QVariant& result) {
                const auto observed = result.toString();
                decision.observed(ticket, classify(observed));
                if (decision.phase() != LoginPhase::awaitingDispatch) {
                    report(observed == QStringLiteral("draft") ? QStringLiteral(":draft-preserved") : QString{});
                    return;
                }
                const auto dispatch = [&] {
                    if (reported || page.url() != root.resolved(QUrl(startPath))) return;
                    if (!decision.permitOnce(ticket, LoginPage::cleanSignIn)) return;
                    requests.allowed = true;
                    const auto submit = QStringLiteral(R"JS((() => {
                        if ((%1)() !== 'clean') return false;
                        const form = document.getElementById('fixture-form');
                        form.elements.namedItem('fixture_user').value = 'fixture-material';
                        form.elements.namedItem('fixture_pass').value = 'fixture-password-not-real';
                        form.requestSubmit();
                        return true;
                    })())JS").arg(pageState);
                    page.runJavaScript(submit, QWebEngineScript::ApplicationWorld, [&](const QVariant& sent) {
                        if (sent.isValid() && sent.toBool()) return;
                        requests.allowed = false;
                        decision.handOver(ticket);
                        report(QStringLiteral(":draft-preserved"));
                    });
                };
                if (mode == QStringLiteral("deadline")) {
                    QTimer::singleShot(30, &app, [&] { decision.expire(ticket); report(); });
                    QTimer::singleShot(130, &app, dispatch);
                } else {
                    dispatch();
                }
            });
    });
    QTimer::singleShot(10000, &app, [&] { decision.expire(ticket); report(); if (!reported) app.exit(7); });
    page.load(root.resolved(QUrl(startPath)));
    const auto result = app.exec();
    return reported ? result : 8;
}
