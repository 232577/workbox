#include "native_board_fixture.hpp"
#include "prototype_window.hpp"

#include <QDir>
#include <QEventLoop>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QListView>
#include <QSaveFile>
#include <QTimer>
#include <QWebEnginePage>
#include <QWebEngineProfile>
#include <QWebEngineSettings>
#include <QWebEngineUrlRequestInfo>
#include <QWebEngineUrlRequestInterceptor>

#include <memory>

namespace workbox::prototype {
namespace {
class LocalReadOnlyRequests final : public QWebEngineUrlRequestInterceptor {
public:
    explicit LocalReadOnlyRequests(QString port) : port_(port.toInt()) {}
    void interceptRequest(QWebEngineUrlRequestInfo& request) override
    {
        const auto url = request.requestUrl();
        request.block(request.requestMethod() != "GET" || url.scheme() != "http" ||
            url.host() != "127.0.0.1" || url.port() != port_ || !url.userInfo().isEmpty() ||
            url.hasQuery() || url.hasFragment() || (url.path() != "/account" && url.path() != "/board"));
    }
private:
    int port_;
};

QJsonObject readObject(QWebEnginePage& page, const QUrl& url)
{
    // This fixture exercises Chromium's native transport and cookies, not a JS
    // completeness bit supplied by the loaded page. No page script is needed.
    QEventLoop waiting;
    QTimer deadline;
    deadline.setSingleShot(true);
    struct Answer { QJsonObject json; bool closed{}; };
    const auto result = std::make_shared<Answer>();
    const auto loaded = QObject::connect(&page, &QWebEnginePage::loadFinished, &waiting,
        [&page, &waiting, result, url](bool ok) {
            if (!ok || page.url() != url) {
                waiting.quit();
                return;
            }
            page.toPlainText([result, &waiting](const QString& data) {
                if (result->closed) return;
                if (data.size() <= 262144)
                    result->json = QJsonDocument::fromJson(data.toUtf8()).object();
                waiting.quit();
            });
        });
    QObject::connect(&deadline, &QTimer::timeout, &waiting, &QEventLoop::quit);
    deadline.start(4000);
    page.load(url);
    waiting.exec();
    result->closed = true;
    QObject::disconnect(loaded);
    if (!deadline.isActive()) page.triggerAction(QWebEnginePage::Stop);
    return result->json;
}

int completedCards(QWidget& window)
{
    int cards = 0;
    for (auto* list : window.findChildren<QListView*>()) {
        if (list->accessibleName() != QStringLiteral("已完成列") || !list->model()) continue;
        for (int i = 0; i < list->model()->rowCount(); ++i)
            if (list->model()->index(i,0).data().toString().contains(QStringLiteral("网页已完成"))) ++cards;
    }
    return cards;
}
}

bool validateNativeBoardFixture(const QString& database, const QString& port)
{
    bool numeric = false;
    const auto parsed = port.toInt(&numeric);
    const QFileInfo file(database);
    const QDir owner(file.absolutePath());
    return numeric && parsed >= 1024 && parsed <= 65535 && QString::number(parsed) == port &&
        file.isFile() && !file.isSymLink() &&
        (file.fileName() == "anonymous-browser-board.db" || file.fileName() == "anonymous-browser-board-refresh.db") &&
        owner.dirName().startsWith("wb-main-board-") &&
        file.canonicalPath() == owner.absolutePath() &&
        QFileInfo(owner.absolutePath()).canonicalPath() == QDir(QDir::tempPath()).canonicalPath() &&
        !QFileInfo::exists(owner.filePath("result.json"));
}

int readOnlyNativeBoardFixture(QWidget& window, const QString& database, const QString& port)
{
    using namespace workbox::original_site;
    const auto base = QStringLiteral("http://127.0.0.1:") + port;
    LocalReadOnlyRequests requests(port);
    QWebEngineProfile profile;
    profile.setUrlRequestInterceptor(&requests);
    QWebEnginePage page(&profile);
    page.settings()->setAttribute(QWebEngineSettings::JavascriptEnabled, false);
    const auto fixtureAccount = [&] {
        return decodeSnapshot({{"account", readObject(page, QUrl(base + "/account"))},
                               {"rows", QJsonArray{}}}).account;
    };
    const auto revoked = [&] {
        (void)revokeNativeSiteBoardAccount(window);
        return false;
    };
    const auto refresh = [&] {
      try {
        const auto before = fixtureAccount();
        if (before && selectNativeSiteBoardAccount(window, 1, *before)) {
            const auto ticket = beginNativeSiteBoardRead(window);
            const auto listing = readObject(page, QUrl(base + "/board"));
            const auto after = fixtureAccount();
            const auto account = canonicalUsername(before->username);
            if (!after || after->role != before->role || after->version != before->version ||
                canonicalUsername(after->username) != account) return revoked();
            const auto rows = listing.value("rows").toArray();
            const auto total = listing.value("total");
            bool complete = listing.value("rows").isArray() && rows.size() <= 200 &&
                total.isDouble() && total.toDouble() == static_cast<double>(rows.size());
            for (const auto& row : rows) {
                const auto owner = row.toObject().value("ownerAccount");
                complete = complete && owner.isString() && canonicalUsername(owner.toString()) == account;
            }
            if (!ticket || !complete) return false;
            return finishNativeSiteBoardRead(window, *ticket, *before, decodeSnapshot(listing), *after, true);
        }
      } catch (const std::exception&) {}
      return revoked();
    };
    bool accepted = false;
    QJsonArray rounds;
    const int count = QFileInfo(database).fileName() == "anonymous-browser-board-refresh.db" ? 4 : 1;
    for (int i = 0; i < count; ++i) {
        accepted = refresh();
        rounds.append(QJsonObject{{"accepted", accepted}, {"cards", completedCards(window)}});
    }
    QSaveFile report(QDir(QFileInfo(database).absolutePath()).filePath("result.json"));
    QJsonObject summary{{"websiteCompletedCards", completedCards(window)}};
    if (count > 1) summary.insert("rounds", rounds);
    const auto bytes = QJsonDocument(summary).toJson(QJsonDocument::Compact);
    if (!report.open(QIODevice::WriteOnly) || report.write(bytes) != bytes.size() || !report.commit()) return 8;
    return accepted ? 0 : 9;
}
}
