#include "collaboration_http.hpp"
#include "../experiments/delivery_attempt_journal.hpp"
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QEventLoop>
#include <QNetworkAccessManager>
#include <QNetworkProxy>
#include <QTimer>
#include <array>

using namespace workbox::prototype;

int main(int argc, char** argv)
{
    QCoreApplication app(argc, argv);
    const auto args = app.arguments();
    if (args.size() != 2 && args.size() != 3 && args.size() != 5) return 2;
    const auto destination = QUrl(args[1]);
    const QByteArray token("anonymous-fixture-token-2026");
    const bool folder = args.size() == 5 && args[2] == "--folder-journal";
    const DeliveryIntent intent{QUuid(folder ? "00000000-0000-0000-0000-000000000011"
                                           : "00000000-0000-0000-0000-000000000001"),
        QUuid(folder ? "00000000-0000-0000-0000-000000000012" : "00000000-0000-0000-0000-000000000002"),
        4, QByteArray(64, folder ? 'b' : 'a')};
    QNetworkAccessManager manager;
    manager.setProxy(QNetworkProxy(QNetworkProxy::NoProxy));
    const auto noop = [](DeliveryResult) {};
    if (submitDelivery(manager, destination, token, intent, noop) ||
        submitDelivery(manager, QUrl("http://192.0.2.1:7890"), token, intent, noop, true) ||
        submitDelivery(manager, QUrl("https://test.invalid/path"), token, intent, noop, true)) return 3;
    if (args.size() == 3) {
        if (args[2] == "--admission") {
            const auto workspace = QUuid("00000000-0000-0000-0000-000000000090");
            const auto ignored = [](bool) {};
            if (checkCollaborationService(manager, destination, token, workspace, ignored) ||
                checkCollaborationService(manager, destination, token, {}, ignored, true)) return 19;
            for (const bool expected : {false, false, false, true}) {
                QEventLoop loop;
                QTimer::singleShot(6800, &loop, &QEventLoop::quit);
                std::optional<bool> admitted;
                if (!checkCollaborationService(manager, destination, token, workspace, [&](bool allowed) {
                    admitted = allowed;
                    loop.quit();
                }, true)) return 20;
                loop.exec();
                if (admitted != expected) return 21;
            }
            return 0;
        }
        return 2;
    }
    if (folder) {
        if (args[4] != "first" && args[4] != "second") return 2;
        const auto path = std::filesystem::u8path(args[3].toUtf8().constData());
        if (path.filename() != "anonymous-folder-attempts.db") return 2;
        const bool first = args[4] == "first";
        workbox::experiment::Journal journal(path);
        const workbox::experiment::Attempt key{
            "00000000-0000-0000-0000-000000000011", "00000000-0000-0000-0000-000000000090",
            "00000000-0000-0000-0000-000000000012",
            "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", 2};
        if (first) journal.remember(key);
        if (journal.event(key) != 0) return 23;
        const auto confirm = [&](RemoteDisposition expected) {
            QEventLoop loop;
            QTimer::singleShot(6800, &loop, &QEventLoop::quit);
            std::optional<DeliveryResult> received;
            if (!submitDelivery(manager, destination, token, intent, [&](DeliveryResult result) {
                received = result;
                loop.quit();
            }, true, true)) return false;
            loop.exec();
            return received && received->disposition == expected;
        };
        if (first && !confirm(RemoteDisposition::review)) return 14;
        const auto workspace = QUuid("00000000-0000-0000-0000-000000000090");
        std::vector<VerifiedMaterialBlob> files;
        for (const auto& body : {QByteArray("anonymous file 1"), QByteArray("anonymous file 2")})
            files.push_back({QCryptographicHash::hash(body, QCryptographicHash::Sha256).toHex(), body});
        auto invalid = files;
        invalid[1].contents.replace("file", "fake");
        if (submitAdmittedFolderDelivery(manager, destination, token, workspace, intent, invalid, noop, true) ||
            submitAdmittedFolderDelivery(manager, destination, token, workspace, intent, {}, noop, true))
            return 15;
        const auto expectedStates = first ?
            std::vector{RemoteDisposition::review, RemoteDisposition::unverified,
                        RemoteDisposition::unverified, RemoteDisposition::unverified} :
            std::vector{RemoteDisposition::applied};
        for (const auto expected : expectedStates) {
            QEventLoop loop;
            QTimer::singleShot(21000, &loop, &QEventLoop::quit);
            std::optional<DeliveryResult> received;
            if (!submitAdmittedFolderDelivery(manager, destination, token, workspace, intent, files,
                                              [&](DeliveryResult result) {
                received = result;
                loop.quit();
            }, true)) return 16;
            loop.exec();
            if (!received || received->disposition != expected) return 17;
            if (expected == RemoteDisposition::applied) {
                if (received->revision != 5 || !received->event ||
                    !journal.confirm(key, key, *received->event) || journal.event(key) != *received->event) return 18;
            } else if (journal.event(key) != 0) return 24;
        }
        return 0;
    }
    if (args.size() == 5) {
        if (args[2] != "--journal-roundtrip") return 2;
        const auto path = std::filesystem::u8path(args[3].toUtf8().constData());
        if (path.filename() != "anonymous-attempts.db") return 2;
        workbox::experiment::Journal journal(path);
        const workbox::experiment::Attempt key{
            "00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000090",
            "00000000-0000-0000-0000-000000000002",
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", 2};
        const bool denied = args[4] == "denied";
        const bool unavailable = args[4] == "unavailable";
        const bool first = args[4] == "first";
        if (!denied && !unavailable && !first && args[4] != "second") return 2;
        if (denied) journal.remember(key);
        if (journal.event(key) != 0) return 8;
        QEventLoop loop;
        QTimer::singleShot(11200, &loop, &QEventLoop::quit);
        std::optional<DeliveryResult> answer;
        if (!submitAdmittedZipDelivery(manager, destination, token, QUuid("00000000-0000-0000-0000-000000000090"),
                                      intent, [&](DeliveryResult result) {
            answer = result;
            loop.quit();
        }, true)) return 9;
        loop.exec();
        if (!answer) return 10;
        if (denied) return answer->disposition == RemoteDisposition::review && journal.event(key) == 0 ? 0 : 22;
        if (first || unavailable) return answer->disposition == RemoteDisposition::unverified && journal.event(key) == 0 ? 0 : 11;
        if (answer->disposition != RemoteDisposition::applied || answer->event != 99 || answer->revision != 5)
            return 12;
        return journal.confirm(key, key, *answer->event) && journal.event(key) == 99 ? 0 : 13;
    }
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
