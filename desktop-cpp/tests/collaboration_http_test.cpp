#include "collaboration_http.hpp"
#include <QCoreApplication>
#include <QEventLoop>
#include <QNetworkAccessManager>
#include <QNetworkProxy>
#include <QTimer>
#include <array>

using namespace workbox::prototype;

int main(int argc, char** argv)
{
    QCoreApplication app(argc, argv);
    if (app.arguments().size() != 2) return 2;
    const auto destination = QUrl(app.arguments()[1]);
    const QByteArray token("anonymous-fixture-token-2026");
    const DeliveryIntent intent{QUuid("00000000-0000-0000-0000-000000000001"),
        QUuid("00000000-0000-0000-0000-000000000002"), 4, QByteArray(64, 'a')};
    QNetworkAccessManager manager;
    manager.setProxy(QNetworkProxy(QNetworkProxy::NoProxy));
    const auto noop = [](DeliveryResult) {};
    if (submitDelivery(manager, destination, token, intent, noop) ||
        submitDelivery(manager, QUrl("http://192.0.2.1:7890"), token, intent, noop, true) ||
        submitDelivery(manager, QUrl("https://test.invalid/path"), token, intent, noop, true)) return 3;
    for (const auto state : {RemoteDisposition::applied, RemoteDisposition::unverified,
            RemoteDisposition::review, RemoteDisposition::unverified, RemoteDisposition::unverified,
            RemoteDisposition::missing}) {
        QEventLoop loop;
        QTimer::singleShot(6800, &loop, &QEventLoop::quit);
        std::optional<DeliveryResult> answer;
        if (!submitDelivery(manager, destination, token, intent, [&](DeliveryResult result) {
            answer = result;
            loop.quit();
        }, true)) return 4;
        loop.exec();
        if (!answer || answer->disposition != state) return 5;
        if (state == RemoteDisposition::applied && (answer->event != 99 || answer->revision != 5)) return 6;
        if (state != RemoteDisposition::applied && (answer->event || answer->revision)) return 7;
    }
    return 0;
}
