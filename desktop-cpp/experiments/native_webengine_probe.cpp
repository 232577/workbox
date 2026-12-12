// Offline Qt WebEngine experiment. No product window, account, or external URL.
#include "original_site_profile.hpp"

#include <QApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QTimer>
#include <QWebEnginePage>
#include <QWebEngineProfile>
#include <QWebEngineScript>
#include <QWebEngineUrlRequestInfo>
#include <QWebEngineUrlRequestInterceptor>
#include <iostream>

namespace {
class OfflineRequests final : public QWebEngineUrlRequestInterceptor {
public:
    void interceptRequest(QWebEngineUrlRequestInfo& request) override {
        const auto url = request.requestUrl();
        if (request.resourceType() != QWebEngineUrlRequestInfo::ResourceTypeMainFrame ||
            url.scheme() != QStringLiteral("data") ||
            !url.toEncoded().startsWith("data:text/html"))
            request.block(true);
    }
};

class OfflinePage final : public QWebEnginePage {
public:
    using QWebEnginePage::QWebEnginePage;
protected:
    bool acceptNavigationRequest(const QUrl& url, NavigationType, bool isMainFrame) override {
        return isMainFrame && url.scheme() == QStringLiteral("data") &&
            url.toEncoded().startsWith("data:text/html");
    }
};
}

int main(int argc, char** argv) {
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    const auto args = app.arguments();
    if (args.size() != 2)
        return 2;
#ifdef _WIN32
    const auto path = std::filesystem::path(args[1].toStdWString());
#else
    const auto path = std::filesystem::path(args[1].toStdString());
#endif
    const auto config = workbox::original_site::loadLocalProfile(path);
    if (!config.permits("snapshot"))
        return 3;
    const auto listId = QString::fromStdString(config.profile->locators.at("materialList"));
    const auto encodedId = QString::fromUtf8(QJsonDocument(QJsonArray{listId}).toJson(QJsonDocument::Compact));
    OfflineRequests interceptor;
    QWebEngineProfile profile;
    profile.setUrlRequestInterceptor(&interceptor);
    profile.setHttpCacheType(QWebEngineProfile::NoCache);
    profile.setPersistentCookiesPolicy(QWebEngineProfile::NoPersistentCookies);
    OfflinePage page(&profile);
    bool printed = false;
    const auto query = QStringLiteral(R"JS((() => {
        const [id] = %1;
        const lists = Array.from(document.querySelectorAll('[id]')).filter(e => e.id === id);
        if (lists.length !== 1) return '';
        return lists[0].querySelector('[data-task-id]')?.dataset.taskId ?? '';
    })())JS").arg(encodedId);
    QObject::connect(&page, &QWebEnginePage::loadFinished, &app, [&](bool ok) {
        if (!ok) {
            app.exit(4);
            return;
        }
        page.runJavaScript(query, QWebEngineScript::ApplicationWorld, [&](const QVariant& result) {
            const auto id = result.toString();
            if (id.isEmpty()) {
                app.exit(5);
                return;
            }
            std::cout << id.toStdString() << std::endl;
            printed = true;
            app.exit(id == QStringLiteral("201") ? 0 : 6);
        });
    });
    QTimer::singleShot(12000, &app, [&] { app.exit(7); });
    page.setHtml(QStringLiteral(R"HTML(<!doctype html><meta charset="utf-8">
        <meta http-equiv="Content-Security-Policy" content="default-src 'none'">
        <section id="work-items-v2"><span data-task-id="201">Anonymous fixture</span></section>
        )HTML"));
    const auto status = app.exec();
    return status == 0 && !printed ? 8 : status;
}
