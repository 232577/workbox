#include "native_board_fixture.hpp"
#include "prototype_window.hpp"

#include <QDir>
#include <QCoreApplication>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QListView>
#include <QPointer>
#include <QSaveFile>
#include <QTimer>
#include <QThread>
#include <QWebEngineLoadingInfo>
#include <QWebEnginePage>
#include <QWebEngineProfile>
#include <QWebEngineSettings>
#include <QWebEngineUrlRequestInfo>
#include <QWebEngineUrlRequestInterceptor>

#include <functional>
#include <memory>
#include <utility>

namespace workbox::prototype {
namespace {
class LocalReadOnlyRequests final : public QWebEngineUrlRequestInterceptor {
public:
    LocalReadOnlyRequests(const QString& port, bool api) : port_(port.toInt()), api_(api) {}
    void interceptRequest(QWebEngineUrlRequestInfo& request) override
    {
        const auto url = request.requestUrl();
        const bool route = url.path() == "/account" ||
            (api_ ? url.path() == "/api/me" || url.path() == "/api/state" : url.path() == "/board");
        if (api_) request.setHttpHeader("Cache-Control", "no-store");
        request.block(request.requestMethod() != "GET" || url.scheme() != "http" ||
            url.host() != "127.0.0.1" || url.port() != port_ || !url.userInfo().isEmpty() ||
            url.hasQuery() || url.hasFragment() || !route ||
            request.resourceType() != QWebEngineUrlRequestInfo::ResourceTypeMainFrame ||
            request.navigationType() == QWebEngineUrlRequestInfo::NavigationTypeRedirect);
    }
private:
    int port_;
    bool api_;
};

class LocalPage final : public QWebEnginePage {
public:
    using QWebEnginePage::QWebEnginePage;
    QUrl expected;
protected:
    bool acceptNavigationRequest(const QUrl& url, NavigationType type, bool mainFrame) override
    {
        return mainFrame && url == expected && type != NavigationTypeRedirect;
    }
};

bool isJsonResponse(const QWebEngineLoadingInfo& info)
{
    if (info.status() != QWebEngineLoadingInfo::LoadSucceededStatus || info.errorCode() != 200 ||
        info.isErrorPage()) return false;
    const auto headers = info.responseHeaders();
    int types = 0;
    for (auto it = headers.cbegin(); it != headers.cend(); ++it) {
        const auto key = it.key().toLower();
        if (key == "content-range") return false;
        if (key != "content-type") continue;
        if (it.value().split(';').first().trimmed().toLower() != "application/json") return false;
        ++types;
    }
    return types == 1;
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
// Only used by the explicit local-only probe. It runs on the ordinary GUI
// event loop with one outstanding browser operation and a native deadline.
class BoardFixtureRunner final : public QObject {
public:
    BoardFixtureRunner(QWidget& window, QString database, const QString& port)
        : window_(window), database_(std::move(database)), base_(QStringLiteral("http://127.0.0.1:") + port),
          count_(QFileInfo(database_).fileName() == "anonymous-browser-board-refresh.db" ? 4 : 1),
          api_(QFileInfo(database_).fileName() == "anonymous-browser-board-api.db"),
          requests_(port, api_), page_(&profile_)
    {
        profile_.setUrlRequestInterceptor(&requests_);
        if (api_) profile_.setHttpCacheType(QWebEngineProfile::NoCache);
        page_.settings()->setAttribute(QWebEngineSettings::JavascriptEnabled, false);
        deadline_.setSingleShot(true);
        connect(&deadline_, &QTimer::timeout, this, [this] {
            const auto expired = sequence_++;
            next_ = {};
            page_.triggerAction(QWebEnginePage::Stop);
            (void)revokeNativeSiteBoardAccount(window_);
            finish(false, false, "timeout", expired);
        });
        connect(&heartbeat_, &QTimer::timeout, this, [this] {
            if ((page_.expected.path() == "/board" || page_.expected.path() == "/api/state") && next_) {
                if (QThread::currentThread()->loopLevel() != 1) return;
                ++uiTicks_;
            }
        });
        connect(&page_, &QWebEnginePage::loadingChanged, this, [this](const QWebEngineLoadingInfo& info) {
            if (!next_ || info.status() == QWebEngineLoadingInfo::LoadStartedStatus) return;
            if (api_ && (!isJsonResponse(info) || info.url() != page_.expected)) { revoke(); return; }
            if (info.status() != QWebEngineLoadingInfo::LoadSucceededStatus ||
                page_.url() != page_.expected) { deliver({}); return; }
            const auto read = sequence_;
            const QPointer<BoardFixtureRunner> owner(this);
            page_.toPlainText([owner, read, live = live_](const QString& data) {
                if (!*live || !owner || owner->sequence_ != read || !owner->next_) return;
                owner->deliver(data.size() <= 262144 ? QJsonDocument::fromJson(data.toUtf8()).object()
                                                       : QJsonObject{});
            });
        });
    }

    ~BoardFixtureRunner() override
    {
        *live_ = false;
        disconnect(&page_, nullptr, this, nullptr);
    }

    void start()
    {
        heartbeat_.start(20);
        startRound();
    }

private:
    using Account = original_site::Account;
    using Ticket = original_site::ReadOnlySnapshotSession::Ticket;
    using Callback = std::function<void(QJsonObject)>;

    void read(const char* route, Callback callback)
    {
        ++sequence_;
        page_.expected = QUrl(base_ + QString::fromLatin1(route));
        next_ = std::move(callback);
        deadline_.start(4000);
        page_.load(page_.expected);
    }

    void deliver(QJsonObject json)
    {
        deadline_.stop();
        auto callback = std::exchange(next_, {});
        if (callback) callback(std::move(json));
    }

    static std::optional<Account> account(const QJsonObject& json)
    {
        return original_site::decodeSnapshot({{"account", json}, {"rows", QJsonArray{}}}).account;
    }

    void verifyApiIdentity(std::function<void()> next)
    {
        if (!api_) { next(); return; }
        read("/api/me", [this, next = std::move(next)](const QJsonObject& me) {
            if (!original_site::matchesSiteIdentity(*before_, me)) { revoke("identity"); return; }
            next();
        });
    }

    void startRound()
    {
        read("/account", [this](const QJsonObject& json) {
            try {
                before_ = account(json);
                if (!before_ || !selectNativeSiteBoardAccount(window_, 1, *before_)) { revoke(); return; }
                ticket_ = beginNativeSiteBoardRead(window_);
                if (!ticket_) { revoke(); return; }
                // /account is the fixture's independent native identity, not
                // a user selected by the untrusted list or its owner labels.
                verifyApiIdentity([this] {
                    read(api_ ? "/api/state" : "/board", [this](QJsonObject listing) {
                        verifyApiIdentity([this, listing = std::move(listing)] {
                            read("/account", [this, listing](const QJsonObject& after) { accept(listing, after); });
                        });
                    });
                });
            } catch (const std::exception&) { revoke(); }
        });
    }

    void accept(const QJsonObject& listing, const QJsonObject& last)
    {
        using namespace original_site;
        try {
            const auto after = account(last);
            const auto username = canonicalUsername(before_->username);
            if (!after || after->name != before_->name || after->role != before_->role ||
                after->version != before_->version ||
                canonicalUsername(after->username) != username) { revoke("identity"); return; }
            if (api_) {
                const auto decoded = listing.value("projects").toArray().size() <= 200
                    ? decodeCompleteSiteState(*before_, listing) : std::nullopt;
                if (!decoded) { finish(false, true, "incomplete", sequence_); return; }
                const bool accepted = ticket_ &&
                    finishNativeSiteBoardRead(window_, *ticket_, *before_, *decoded, *after, true);
                finish(accepted, true, "snapshot", sequence_);
                return;
            }
            const auto rows = listing.value("rows").toArray();
            const auto total = listing.value("total");
            const bool complete = listing.value("rows").isArray() && rows.size() <= 200 &&
                total.isDouble() && total.toDouble() == static_cast<double>(rows.size()) &&
                hasUniqueRawSiteIds(rows);
            if (!complete) {
                finish(false, true, listing.isEmpty() ? "invalid" : "incomplete", sequence_);
                return;
            }
            for (const auto& row : rows) {
                const auto owner = row.toObject().value("ownerAccount");
                if (!owner.isString() || canonicalUsername(owner.toString()) != username) {
                    finish(false, true, "owner", sequence_);
                    return;
                }
            }
            const auto accepted = ticket_ &&
                finishNativeSiteBoardRead(window_, *ticket_, *before_, decodeSnapshot(listing), *after, true);
            finish(accepted, true, "snapshot", sequence_);
        } catch (const std::exception&) { revoke(); }
    }

    void revoke(const char* reason = "invalid")
    {
        deadline_.stop();
        next_ = {};
        (void)revokeNativeSiteBoardAccount(window_);
        finish(false, false, reason, sequence_);
    }

    void finish(bool accepted, bool canContinue, const char* reason, std::uint64_t readNumber)
    {
        rounds_.append(QJsonObject{{"accepted", accepted}, {"cards", completedCards(window_)}});
        if (canContinue && rounds_.size() < count_) {
            QTimer::singleShot(0, this, [this] { startRound(); });
            return;
        }
        heartbeat_.stop();
        QSaveFile report(QDir(QFileInfo(database_).absolutePath()).filePath("result.json"));
        QJsonObject summary{{"websiteCompletedCards", completedCards(window_)}};
        if (!accepted) {
            summary.insert("rejection", QString::fromLatin1(reason));
            summary.insert("read", static_cast<qint64>(readNumber));
        }
        if (count_ > 1) {
            summary.insert("rounds", rounds_);
            summary.insert("uiTicksWhileReading", uiTicks_);
        }
        const auto bytes = QJsonDocument(summary).toJson(QJsonDocument::Compact);
        const bool saved = report.open(QIODevice::WriteOnly) && report.write(bytes) == bytes.size() && report.commit();
        QCoreApplication::exit(saved ? (accepted ? 0 : 9) : 8);
    }

    QWidget& window_;
    QString database_;
    QString base_;
    int count_;
    bool api_;
    LocalReadOnlyRequests requests_;
    QWebEngineProfile profile_;
    LocalPage page_;
    QTimer deadline_, heartbeat_;
    Callback next_;
    std::shared_ptr<bool> live_ = std::make_shared<bool>(true);
    std::uint64_t sequence_{};
    int uiTicks_{};
    QJsonArray rounds_;
    std::optional<Account> before_;
    std::optional<Ticket> ticket_;
};

}

bool validateNativeBoardFixture(const QString& database, const QString& port)
{
    bool numeric = false;
    const auto parsed = port.toInt(&numeric);
    const QFileInfo file(database);
    const QDir owner(file.absolutePath());
    return numeric && parsed >= 1024 && parsed <= 65535 && QString::number(parsed) == port &&
        file.isFile() && !file.isSymLink() &&
        (file.fileName() == "anonymous-browser-board.db" || file.fileName() == "anonymous-browser-board-refresh.db" ||
         file.fileName() == "anonymous-browser-board-api.db") &&
        owner.dirName().startsWith("wb-main-board-") &&
        file.canonicalPath() == owner.absolutePath() &&
        QFileInfo(owner.absolutePath()).canonicalPath() == QDir(QDir::tempPath()).canonicalPath() &&
        !QFileInfo::exists(owner.filePath("result.json"));
}

int readOnlyNativeBoardFixture(QWidget& window, const QString& database, const QString& port)
{
    BoardFixtureRunner runner(window, database, port);
    QTimer::singleShot(0, &runner, [&runner] { runner.start(); });
    return QCoreApplication::exec();
}
}
