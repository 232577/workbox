// Isolated acceptance fixture. This target cannot navigate to the original site.
#include "original_site_profile.hpp"
#include "original_site_snapshot.hpp"
#include "verified_login_lifecycle.hpp"

#include <QApplication>
#include <QDateTime>
#include <QDir>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLibraryInfo>
#include <QRegularExpression>
#include <QTimer>
#include <QWebEngineDownloadRequest>
#include <QWebEnginePage>
#include <QWebEngineProfile>
#include <QWebEngineScript>
#include <QWebEngineSettings>
#include <QWebEngineUrlRequestInfo>
#include <QWebEngineUrlRequestInterceptor>
#include <iostream>
#include <memory>
#include <stdexcept>

namespace {
constexpr auto pagePath = "/material-fixture";
using namespace workbox::original_site;

class LocalRequests final : public QWebEngineUrlRequestInterceptor {
public:
    explicit LocalRequests(int port) : port_(port) {}

    void interceptRequest(QWebEngineUrlRequestInfo& request) override {
        const auto u = request.requestUrl();
        const auto path = u.path();
        if (request.requestMethod() != "GET" || u.scheme() != QStringLiteral("http") ||
            u.host() != QStringLiteral("127.0.0.1") || u.port() != port_ ||
            !u.userInfo().isEmpty() || u.hasQuery() || u.hasFragment() ||
            (path != QLatin1StringView(pagePath) && path != QStringLiteral("/api/me") &&
             path != QStringLiteral("/api/state"))) {
            request.block(true);
        }
    }
private:
    int port_;
};

class FixturePage final : public QWebEnginePage {
public:
    FixturePage(QWebEngineProfile* profile, QUrl entry) : QWebEnginePage(profile), entry_(std::move(entry)) {}
protected:
    bool acceptNavigationRequest(const QUrl& url, NavigationType, bool isMainFrame) override {
        return isMainFrame && url == entry_;
    }
    QWebEnginePage* createWindow(WebWindowType) override { return nullptr; }
private:
    QUrl entry_;
};

QJsonObject accountOf(const QJsonValue& entry) {
    const auto user = entry.toObject();
    if (user.value("mustChange") != QJsonValue(false))
        throw std::invalid_argument("unverified account");
    return {{"username", user.value("account")}, {"name", user.value("name")},
            {"role", user.value("role")}, {"version", user.value("version")}};
}

QString orderedObservation(const QString& value) {
    // Match the released store's fixed-width UTC text format without rounding
    // away sub-millisecond order. Unzoned input cannot establish an order.
    static const QRegularExpression format(QStringLiteral(
        R"(\A([0-9]{4}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9])(?:\.([0-9]{1,6}))?(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])\z)"));
    const auto fields = format.match(value);
    if (!fields.hasMatch()) return {};
    const auto utc = QDateTime::fromString(fields.captured(1) + fields.captured(3), Qt::ISODate).toUTC();
    if (!utc.isValid() || utc.date().year() < 1 || utc.date().year() > 9999) return {};
    return utc.toString(QStringLiteral("yyyy-MM-dd'T'HH:mm:ss")) + QLatin1Char('.') +
           fields.captured(2).leftJustified(6, QLatin1Char('0')) + QStringLiteral("+00:00");
}

QJsonObject verifiedReply(const QString& payload) {
    const auto packet = QJsonDocument::fromJson(payload.toUtf8()).object();
    const auto first = accountOf(packet.value("first"));
    const auto last = accountOf(packet.value("last"));
    if (first != last || !packet.value("projects").isArray() ||
        !packet.value("listed").isBool() || !packet.value("label").isString())
        throw std::invalid_argument("identity changed or packet invalid");
    const auto empty = decodeSnapshot({{"account", first}, {"rows", QJsonArray{}}});
    const auto& signedIn = empty.account.value();
    if (signedIn.role != Role::material || signedIn.name + QStringLiteral(" · 材料") != packet.value("label").toString())
        throw std::invalid_argument("unverified display or role");
    const auto username = canonicalUsername(signedIn.username);
    const auto projects = packet.value("projects").toArray();
    const bool completeRead = hasUniqueRawSiteIds(projects);
    QJsonArray inputs;
    for (const auto& value : projects) {
        const auto item = value.toObject();
        if (!item.value("matOwner").isString())
            throw std::invalid_argument("invalid owner");
        const auto owner = item.value("matOwner").toString();
        if (canonicalUsername(owner) != username)
            continue;
        inputs.append(QJsonObject{{"id", item.value("id")}, {"title", item.value("name")},
                                  {"owner", item.value("matOwnerName")}, {"updated", item.value("updated")},
                                  {"status", item.value("matStatus")}});
    }
    const auto snapshot = decodeSnapshot({{"account", first}, {"rows", inputs}});
    QJsonArray ids;
    QJsonArray active;
    const auto rowOf = [](const Task& task) {
        return QJsonObject{{"id", task.id}, {"title", task.title}, {"owner", task.owner},
                           {"updated", task.updated}, {"status", task.rawStatus}};
    };
    for (const auto& task : activeTasks(snapshot)) {
        ids.append(task.id);
        active.append(rowOf(task));
    }
    QJsonObject result{{"account", username}, {"tasks", ids}, {"listed", packet.value("listed")},
                       {"snapshot", QJsonObject{{"account", first}, {"rows", active}}}};
    // Positive completion evidence is separate from tasks eligible for import.
    // An absent/unverified list is not evidence, even when the account responds.
    // Duplicate IDs outside our projection invalidate both kinds of status evidence.
    if (completeRead && packet.value("listed").toBool()) {
        QJsonArray completed, returned;
        for (const auto& task : snapshot.tasks) {
            if (task.stage != Stage::completed && task.stage != Stage::returned) continue;
            const auto observedAt = orderedObservation(task.updated);
            if (observedAt.isEmpty()) continue;
            auto row = rowOf(task);
            row.insert("observedAt", observedAt);
            if (task.stage == Stage::completed) completed.append(row);
            else returned.append(row);
        }
        result.insert("completionSnapshot", QJsonObject{{"account", first}, {"rows", completed}});
        if (!returned.isEmpty())
            result.insert("returnSnapshot", QJsonObject{{"account", first}, {"rows", returned}});
    }
    return result;
}
} // namespace

int main(int argc, char** argv) {
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    const auto args = app.arguments();
    if (qEnvironmentVariableIntValue("WORKBOX_QA_PORTABLE") == 1) {
        const QDir appDir(QCoreApplication::applicationDirPath());
        const auto fromBundle = [&](QLibraryInfo::LibraryPath path, const QString& folder) {
            return QDir(QLibraryInfo::path(path)).canonicalPath() == QDir(appDir.filePath(folder)).canonicalPath();
        };
#ifdef _WIN32
        const auto helper = QStringLiteral("QtWebEngineProcess.exe");
#else
        const auto helper = QStringLiteral("QtWebEngineProcess");
#endif
        if (!fromBundle(QLibraryInfo::LibraryExecutablesPath, QStringLiteral(".")) ||
            !fromBundle(QLibraryInfo::DataPath, QStringLiteral(".")) ||
            !fromBundle(QLibraryInfo::PluginsPath, QStringLiteral("plugins")) ||
            !fromBundle(QLibraryInfo::TranslationsPath, QStringLiteral("translations")) ||
            !QFileInfo(appDir.filePath(helper)).isFile()) {
            std::cerr << "Fixture bundle does not contain its own QtWebEngineProcess or data paths.\n";
            return 10;
        }
    }
    bool portOk = false;
    const auto sessionCookieParity = args.size() == 5 && args[4] == QStringLiteral("--fixture-session-cookie-parity");
    const auto port = (args.size() == 3 || args.size() == 4 || sessionCookieParity) ? args[2].toInt(&portOk) : 0;
    if (!portOk || port < 1024 || port > 65535)
        return 2;
    QString isolatedStorage;
    if (args.size() >= 4) {
        // Persistent sessions are allowed only in a disposable fixture folder, isolated per server port.
        const QFileInfo root(args[3]);
        const QRegularExpression temporaryName(QStringLiteral("^wb-native-session-[a-z0-9_]{8}$"));
        if (!root.isDir() || root.isSymLink() || root.isJunction() ||
            !temporaryName.match(root.fileName()).hasMatch() ||
            root.dir().canonicalPath() != QDir(QDir::tempPath()).canonicalPath())
            return 2;
        isolatedStorage = root.canonicalFilePath() + QStringLiteral("/site-%1").arg(port);
        if (sessionCookieParity)
            isolatedStorage += QStringLiteral("-session-cookie");
        const QFileInfo data(isolatedStorage);
        if (data.isSymLink() || data.isJunction() || (data.exists() && !data.isDir()))
            return 2;
    }
#ifdef _WIN32
    const auto path = std::filesystem::path(args[1].toStdWString());
#else
    const auto path = std::filesystem::path(args[1].toStdString());
#endif
    const auto config = loadLocalProfile(path);
    if (!config.permits("snapshot"))
        return 3;
    const auto control = QString::fromStdString(config.profile->locators.at("materialList"));
    const auto encoded = QString::fromUtf8(QJsonDocument(QJsonArray{control}).toJson(QJsonDocument::Compact));
    const QUrl entry(QStringLiteral("http://127.0.0.1:%1%2").arg(port).arg(QLatin1StringView(pagePath)));
    LocalRequests requests(port);
    auto ownedProfile = isolatedStorage.isEmpty()
        ? std::make_unique<QWebEngineProfile>()
        : std::make_unique<QWebEngineProfile>(QStringLiteral("WorkBoxAnonymousSessionTrial"));
    auto& profile = *ownedProfile;
    if (!isolatedStorage.isEmpty()) {
        profile.setPersistentStoragePath(isolatedStorage);
        profile.setCachePath(isolatedStorage + QStringLiteral("/cache"));
    }
    profile.setUrlRequestInterceptor(&requests);
    profile.setHttpCacheType(QWebEngineProfile::NoCache);
    profile.setPersistentCookiesPolicy(isolatedStorage.isEmpty()
        ? QWebEngineProfile::NoPersistentCookies
        : sessionCookieParity ? QWebEngineProfile::ForcePersistentCookies
                              : QWebEngineProfile::AllowPersistentCookies);
    QObject::connect(&profile, &QWebEngineProfile::downloadRequested, &app,
                     [](QWebEngineDownloadRequest* request) { request->cancel(); });
    workbox::experiment::VerifiedLoginLifecycle login;
    FixturePage page(&profile, entry);
    page.settings()->setAttribute(QWebEngineSettings::ErrorPageEnabled, false);
    const auto read = QStringLiteral(R"JS((() => {
        const [requestedId] = %1;
        const holdOldRequest = %2;
        const label = () => document.getElementById('who')?.textContent?.trim() ?? '';
        const get = async path => {
            const reply = await fetch(path, {method: 'GET', mode: 'same-origin',
                credentials: 'same-origin', cache: 'no-store', redirect: 'error'});
            const size = Number(reply.headers.get('Content-Length') ?? 0);
            if (!reply.ok || !reply.headers.get('Content-Type')?.startsWith('application/json') ||
                !Number.isSafeInteger(size) || size < 1 || size > 65536) throw Error('response');
            return reply.json();
        };
        globalThis.fixturePacket = '';
        void (async () => {
            try {
                const originalLabel = label();
                if (!originalLabel) throw Error('label');
                const {user: first} = await get('/api/me');
                if (!first || first.mustChange !== false || first.role !== '材料' ||
                    originalLabel !== first.name + ' · 材料') throw Error('account');
                if (holdOldRequest) {
                    // The fixture answers this second identity request only
                    // after observing the older state request waiting on its barrier.
                    void get('/api/state').catch(() => {});
                    await get('/api/me');
                    globalThis.fixturePacket = 'reload-after-network-barrier';
                    return;
                }
                const {projects} = await get('/api/state');
                const {user: last} = await get('/api/me');
                if (originalLabel !== label()) throw Error('changed label');
                const listed = Array.from(document.querySelectorAll('[id]'))
                    .filter(e => e.id === requestedId).length === 1;
                globalThis.fixturePacket = JSON.stringify({first, last, projects, listed, label: originalLabel});
            } catch (_) { globalThis.fixturePacket = '!'; }
        })();
    })())JS");
    QTimer poll;
    bool printed = false;
    // Anonymous fixture only: hold the first WebEngine callback until the
    // same page has really reloaded and supplied a second verified response.
    const bool reloadRace = qEnvironmentVariableIntValue("WORKBOX_ANONYMOUS_RELOAD_RACE") == 1;
    const bool lateNetwork = qEnvironmentVariableIntValue("WORKBOX_ANONYMOUS_LATE_NETWORK") == 1;
    bool networkReloaded = false;
    struct HeldRead {
        workbox::experiment::VerifiedLoginLifecycle::Ticket ticket;
        std::string account;
        std::uint64_t generation;
    };
    std::optional<HeldRead> held;
    poll.setSingleShot(true);
    QObject::connect(&poll, &QTimer::timeout, &app, [&] {
        const auto ticket = login.beginRead();
        page.runJavaScript(QStringLiteral("globalThis.fixturePacket"), QWebEngineScript::ApplicationWorld,
            [&, ticket](const QVariant& reply) {
                if (!reply.isValid() || !login.isCurrent(ticket))
                    return;
                const auto packet = reply.toString();
                if (packet.isEmpty()) {
                    poll.start(20);
                    return;
                }
                if (lateNetwork && !networkReloaded && packet == QStringLiteral("reload-after-network-barrier")) {
                    networkReloaded = true;
                    page.triggerAction(QWebEnginePage::Reload);
                    return;
                }
                try {
                    if (packet == QStringLiteral("!") || page.url() != entry)
                        throw std::invalid_argument("unverified page");
                    const auto verified = verifiedReply(packet);
                    const auto account = verified.value("account").toString().toStdString();
                    const auto generation = login.accept(ticket, account);
                    if (!generation)
                        throw std::invalid_argument("unverified authentication lifecycle");
                    if (reloadRace && !held) {
                        const auto pending = login.beginRead();
                        page.runJavaScript(QStringLiteral("globalThis.fixturePacket"), QWebEngineScript::ApplicationWorld,
                            [&, pending, generation](const QVariant& delayed) {
                                if (!delayed.isValid() || !login.isCurrent(pending))
                                    return;
                                try {
                                    const auto packet = verifiedReply(delayed.toString());
                                    held = HeldRead{pending, packet.value("account").toString().toStdString(), *generation};
                                    page.triggerAction(QWebEnginePage::Reload);
                                } catch (const std::invalid_argument&) {
                                    login.invalidate();
                                    app.exit(5);
                                }
                            });
                        return;
                    }
                    if (held && (held->account != account || held->generation == *generation ||
                                 login.isCurrent(held->ticket) || login.accept(held->ticket, held->account))) {
                        throw std::invalid_argument("stale WebEngine result survived reload");
                    }
                    std::cout << QJsonDocument(verified).toJson(QJsonDocument::Compact).constData() << std::endl;
                    printed = true;
                    app.exit(0);
                } catch (const std::invalid_argument&) {
                    login.invalidate();
                    app.exit(5);
                }
            });
    });
    QObject::connect(&page, &QWebEnginePage::loadStarted, &app, [&] {
        poll.stop();
        login.invalidate();
    });
    QObject::connect(&page, &QWebEnginePage::loadFinished, &app, [&](bool ok) {
        if (!ok || page.url() != entry) {
            app.exit(4);
            return;
        }
        page.runJavaScript(read.arg(encoded, lateNetwork && !networkReloaded ? QStringLiteral("true")
                                                                           : QStringLiteral("false")),
                           QWebEngineScript::ApplicationWorld);
        poll.start(20);
    });
    QTimer::singleShot(12000, &app, [&] { app.exit(7); });
    page.load(entry);
    const auto status = app.exec();
    return status == 0 && !printed ? 8 : status;
}
