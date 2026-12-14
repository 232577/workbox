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
          requests_(port), page_(&profile_)
    {
        profile_.setUrlRequestInterceptor(&requests_);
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
            if (expected_.path() == "/board" && next_) {
                if (QThread::currentThread()->loopLevel() != 1) return;
                ++uiTicks_;
            }
        });
        connect(&page_, &QWebEnginePage::loadFinished, this, [this](bool ok) {
            if (!next_) return;
            if (!ok || page_.url() != expected_) { deliver({}); return; }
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
        expected_ = QUrl(base_ + QString::fromLatin1(route));
        next_ = std::move(callback);
        deadline_.start(4000);
        page_.load(expected_);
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

    void startRound()
    {
        read("/account", [this](const QJsonObject& json) {
            try {
                before_ = account(json);
                if (!before_ || !selectNativeSiteBoardAccount(window_, 1, *before_)) { revoke(); return; }
                ticket_ = beginNativeSiteBoardRead(window_);
                read("/board", [this](QJsonObject listing) {
                    read("/account", [this, listing = std::move(listing)](const QJsonObject& after) {
                        accept(listing, after);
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
    LocalReadOnlyRequests requests_;
    QWebEngineProfile profile_;
    QWebEnginePage page_;
    QTimer deadline_, heartbeat_;
    QUrl expected_;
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
        (file.fileName() == "anonymous-browser-board.db" || file.fileName() == "anonymous-browser-board-refresh.db") &&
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
