#include "prototype_window.hpp"
#include "original_site_snapshot.hpp"
#include "project_store.hpp"

#include <QApplication>
#include <QComboBox>
#include <QCoreApplication>
#include <QDir>
#include <QEventLoop>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QProcess>
#include <QPushButton>
#include <QSettings>
#include <QTableView>
#include <QTableWidget>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>
#include <QVBoxLayout>

#include <filesystem>
#include <array>
#include <iostream>
#include <stdexcept>

namespace {
std::filesystem::path nativePath(const QString& path)
{
#ifdef _WIN32
    return std::filesystem::path(path.toStdWString());
#else
    return std::filesystem::path(path.toStdString());
#endif
}

bool showsStatus(QWidget& window, const QString& status)
{
    for (auto* view : window.findChildren<QTableView*>()) {
        if (view->accessibleName()!=QStringLiteral("项目清单")) continue;
        for (int i=0;i<view->model()->rowCount();++i) {
            if (view->model()->index(i,0).data().toString()==QStringLiteral("匿名测试百分比%") &&
                view->model()->index(i,1).data().toString()==status) return true;
        }
    }
    return false;
}

int runCompletionFixture(const QStringList& args)
{
    using namespace workbox::prototype;
    using namespace workbox::original_site;
    try {
        const auto mode=args.value(1);
        const bool returned=mode==QStringLiteral("--return-fixture") || mode==QStringLiteral("--return-readback");
        const bool readback=mode==QStringLiteral("--completion-readback") || mode==QStringLiteral("--return-readback");
        const auto completedStatus=QStringLiteral("网页已完成");
        const auto pendingStatus=QStringLiteral("待开发");
        const auto resultStatus=returned?pendingStatus:completedStatus;
        if (args.size() != (readback ? 3 : 5)) return 11;
        const auto db = std::filesystem::canonical(nativePath(args[2]));
        const auto dir = readback ? db.parent_path().parent_path() : db.parent_path();
        if (!std::filesystem::is_regular_file(db) ||
            !std::filesystem::equivalent(dir.parent_path(), nativePath(QDir::tempPath())) ||
            !dir.filename().string().starts_with("wb-native-completion-")) return 12;
        const auto account = std::string("fixture-a");
        const std::array<std::string_view,1> ids{"203"};
        SiteBoardScope scope{account,true,ids,1};
        if (readback) {
            if (db.filename()!="workbox-trial.db" || db.parent_path().filename()!="completed-trial") return 13;
            auto window = createSiteBoardScopeTrialWindow(db,{account,true,{"203"},1});
            window->show();
            if (!showsStatus(*window,resultStatus)) return 14;
            std::cout << "reopened\n";
            return 0;
        }
        const auto config=std::filesystem::canonical(nativePath(args[3]));
        if (db.filename()!="anonymous-browser-completion.db" ||
            config.parent_path()!=dir || config.filename()!="profile.json") return 15;
        bool portOk=false;
        const auto port=args[4].toInt(&portOk);
        if (!portOk || port<1024 || port>65535) return 16;
        auto binary=QStringLiteral("native_webengine_loopback");
#ifdef _WIN32
        binary+=QStringLiteral(".exe");
#endif
        auto window = createSiteBoardScopeTrialWindow(db,{account,true,{"203"},1});
        window->show();
        if (!showsStatus(*window,returned?completedStatus:pendingStatus)) return 24;
        QProcess browser;
        QEventLoop waiting;
        QTimer deadline;
        deadline.setSingleShot(true);
        QObject::connect(&deadline,&QTimer::timeout,&waiting,&QEventLoop::quit);
        QObject::connect(&browser,&QProcess::finished,&waiting,&QEventLoop::quit);
        QObject::connect(&browser,&QProcess::errorOccurred,&waiting,&QEventLoop::quit);
        browser.start(QDir(QCoreApplication::applicationDirPath()).filePath(binary),
                      {args[3],QString::number(port)});
        deadline.start(15000);
        waiting.exec();
        if (browser.state()!=QProcess::NotRunning) {
            browser.kill();
            browser.waitForFinished(2000);
            return 17;
        }
        if (!deadline.isActive() || browser.error()==QProcess::FailedToStart ||
            browser.exitStatus()!=QProcess::NormalExit || browser.exitCode()!=0)
            return 17;
        const auto packet=QJsonDocument::fromJson(browser.readAllStandardOutput()).object();
        const auto key=returned?QStringLiteral("returnSnapshot"):QStringLiteral("completionSnapshot");
        if (packet.value("listed")!=QJsonValue(true) || packet.value("account")!=QJsonValue("fixture-a") ||
            !packet.value(key).isObject()) return 18;
        const auto wire=packet.value(key).toObject();
        const auto verified=decodeSnapshot(wire);
        if (!verified.account || canonicalUsername(verified.account->username)!=QStringLiteral("fixture-a") ||
            verified.account->role!=Role::material || verified.account->version!=1) return 19;
        ProjectStore store(db);
        const auto before=returned?std::vector<std::int64_t>{2}:std::vector<std::int64_t>{};
        const auto after=returned?std::vector<std::int64_t>{}:std::vector<std::int64_t>{2};
        if (store.websiteCompletedProjectIds(scope)!=before) return 20;
        for (qsizetype i=0;i<verified.tasks.size();++i) {
            const auto& row=verified.tasks.at(i);
            if (row.id!=QStringLiteral("203") || row.stage!=(returned?Stage::returned:Stage::completed)) continue;
            const auto timestamp=wire.value("rows").toArray().at(i).toObject().value("observedAt").toString();
            if (!store.applyOrderedSiteObservation(scope,{row.id.toStdString(),row.title.toStdString(),
                  row.revision.toStdString(),timestamp.toStdString(),returned?"预审退回":"材料完成"}) ||
                store.websiteCompletedProjectIds(scope)!=after) return 21;
            const auto saved=store.saveTrialCopy(dir/"completed-trial");
            if (!refreshVerifiedCompletionFixtureWindow(*window,saved,!returned) || !showsStatus(*window,resultStatus)) return 25;
            std::cout << "updated-same-window\n";
            return 0;
        }
        return 22;
    } catch (const std::exception&) {
        return 23;
    }
}
}

int main(int argc, char** argv)
{
    QApplication app(argc, argv);
    const auto args = app.arguments();
    QTemporaryDir settings;
    if (!settings.isValid())
        return 2;
    QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, settings.path());
    QSettings::setPath(QSettings::IniFormat, QSettings::SystemScope, settings.path());
    if (args.value(1)==QStringLiteral("--completion-fixture") || args.value(1)==QStringLiteral("--completion-readback") ||
        args.value(1)==QStringLiteral("--return-fixture") || args.value(1)==QStringLiteral("--return-readback"))
        return runCompletionFixture(args);
    bool portOk = false;
    const auto port = (args.size() == 4 || args.size() == 5) ? args[3].toInt(&portOk) : 0;
    if (!portOk || port < 1024 || port > 65535)
        return 2;
#ifdef _WIN32
    const auto source = std::filesystem::path(args[1].toStdWString());
    const auto program = QStringLiteral("native_webengine_loopback.exe");
#else
    const auto source = std::filesystem::path(args[1].toStdString());
    const auto program = QStringLiteral("native_webengine_loopback");
#endif
    auto window = workbox::prototype::createPrototypeWindow(source);
    auto* layout = qobject_cast<QVBoxLayout*>(window->layout());
    if (!layout)
        return 3;
    auto* panel = new QHBoxLayout;
    auto* status = new QLabel;
    auto* retry = new QPushButton(QStringLiteral("重新同步测试站"));
    auto* online = new QTableWidget(0, 3);
    online->setAccessibleName(QStringLiteral("测试站待办（只读）"));
    online->setHorizontalHeaderLabels({QStringLiteral("测试站编号"), QStringLiteral("项目名称"),
                                       QStringLiteral("状态")});
    online->setMinimumHeight(100);
    online->setEditTriggers(QAbstractItemView::NoEditTriggers);
    online->setSelectionBehavior(QAbstractItemView::SelectRows);
    panel->addWidget(status);
    panel->addWidget(retry);
    panel->addStretch();
    layout->insertLayout(0, panel);
    layout->insertWidget(1, online);
    QProcess browser;
    browser.setProgram(QDir(QCoreApplication::applicationDirPath()).filePath(program));
    QStringList browserArguments{args[2], QString::number(port)};
    if (args.size() == 5)
        browserArguments.append(args[4]); // Validated by the fixture-only browser helper.
    browser.setArguments(browserArguments);
    const auto failed = [&] {
        status->setText(QStringLiteral("测试站不可用"));
        online->setRowCount(0);
        retry->setEnabled(true);
    };
    const auto start = [&] {
        if (browser.state() != QProcess::NotRunning)
            return;
        online->setRowCount(0);
        status->setText(QStringLiteral("正在同步测试站"));
        retry->setEnabled(false);
        browser.start();
    };
    QObject::connect(retry, &QPushButton::clicked, window.get(), start);
    QObject::connect(&browser, &QProcess::errorOccurred, window.get(), [&](QProcess::ProcessError error) {
        if (error == QProcess::FailedToStart)
            failed();
    });
    QObject::connect(&browser, &QProcess::finished, window.get(), [&](int code, QProcess::ExitStatus exit) {
        const auto packet = QJsonDocument::fromJson(browser.readAllStandardOutput()).object();
        browser.readAllStandardError();
        if (exit != QProcess::NormalExit || code != 0 || packet.value("listed") != QJsonValue(true)) {
            failed();
            return;
        }
        try {
            using namespace workbox::original_site;
            const auto snapshot = decodeSnapshot(packet.value("snapshot").toObject());
            if (!snapshot.account || snapshot.account->role != Role::material ||
                canonicalUsername(snapshot.account->username) != QStringLiteral("fixture-a") ||
                packet.value("account") != QJsonValue(QStringLiteral("fixture-a")))
                throw std::invalid_argument("unexpected fixture account");
            const auto verified = activeTasks(snapshot);
            QJsonArray ids;
            for (const auto& task : verified)
                ids.append(task.id);
            if (QJsonValue(ids) != packet.value("tasks") || verified.size() != snapshot.tasks.size() ||
                verified.size() > 200)
                throw std::invalid_argument("unexpected fixture rows");
            online->setRowCount(static_cast<int>(verified.size()));
            int row = 0;
            for (const auto& task : verified) {
                online->setItem(row, 0, new QTableWidgetItem(task.id));
                online->setItem(row, 1, new QTableWidgetItem(task.title));
                online->setItem(row, 2, new QTableWidgetItem(task.rawStatus));
                ++row;
            }
        } catch (const std::invalid_argument&) {
            failed();
            return;
        }
        status->setText(QStringLiteral("测试站已同步"));
        retry->setEnabled(true);
    });
    QTableView* table = nullptr;
    for (auto* view : window->findChildren<QTableView*>())
        if (view->accessibleName() == QStringLiteral("项目清单"))
            table = view;
    window->show();
    if (!table || !table->model() || table->model()->rowCount() < 1)
        return 3;
    const auto rowCount = table->model()->rowCount();
    const auto localStates = [&] {
        QStringList states;
        for (int row = 0; row < table->model()->rowCount(); ++row)
            states.append(table->model()->index(row, 1).data().toString());
        return states;
    };
    const auto initialLocalStates = localStates();
    if (args.size() == 5 && !initialLocalStates.contains(QStringLiteral("待交付")))
        return 10;
    const auto first = table->model()->index(0, 0);
    const auto firstTitle = first.data();
    if (firstTitle != QStringLiteral("Shared title"))
        return 8;
    table->setCurrentIndex(first);
    const auto matchesLocalSelection = [&] {
        return table->model()->rowCount() == rowCount && table->currentIndex() == first &&
               table->currentIndex().data() == firstTitle && localStates() == initialLocalStates;
    };
    const auto expectedOnline = [&] {
        if (online->rowCount() != 2)
            return false;
        for (int row = 0; row < 2; ++row) {
            const auto* id = online->item(row, 0);
            const auto* title = online->item(row, 1);
            if (!id || !title || id->text() != QString::number(row == 0 ? 201 : 204) ||
                title->text() != firstTitle.toString())
                return false;
        }
        return true;
    };
    bool heartbeat = false;
    start();
    QTimer::singleShot(0, &app, [&] { heartbeat = !retry->isEnabled() && browser.state() != QProcess::NotRunning; });
    if (!QTest::qWaitFor([&] { return retry->isEnabled(); }, 15000) || !heartbeat ||
        status->text() != QStringLiteral("测试站不可用") || online->rowCount() != 0 || !matchesLocalSelection())
        return 4;
    QTest::mouseClick(retry, Qt::LeftButton);
    if (retry->isEnabled() || !QTest::qWaitFor([&] { return retry->isEnabled(); }, 15000) ||
        status->text() != QStringLiteral("测试站已同步") ||
        !expectedOnline() || !matchesLocalSelection())
        return 5;
    QTest::mouseClick(retry, Qt::LeftButton);
    if (!QTest::qWaitFor([&] { return retry->isEnabled(); }, 15000) ||
        !expectedOnline() || !matchesLocalSelection())
        return 6;
    QTest::mouseClick(retry, Qt::LeftButton);
    if (!QTest::qWaitFor([&] { return retry->isEnabled(); }, 15000) ||
        status->text() != QStringLiteral("测试站不可用") || online->rowCount() != 0 ||
        !matchesLocalSelection())
        return 7;
    QTest::mouseClick(retry, Qt::LeftButton);
    if (!QTest::qWaitFor([&] { return retry->isEnabled(); }, 15000) ||
        status->text() != QStringLiteral("测试站已同步") || online->rowCount() != 0 ||
        !matchesLocalSelection())
        return 9;
    std::cout << "unavailable, same-window retry, same titles distinct, repeated snapshot, account switched, verified empty, local selection unchanged\n";
    return 0;
}
