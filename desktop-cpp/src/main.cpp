#include "prototype_window.hpp"
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
#include "fluent_workspace_bootstrap.hpp"
#include <QDebug>
#endif
#include "tray_session.hpp"
#ifdef WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA
#include "registered_workspace_win.hpp"
#include "registered_workspace_manifest.hpp"
#include <QDebug>
#endif
#ifdef WORKBOX_CPP_NATIVE_BOARD_FIXTURE
#include "native_board_fixture.hpp"
#include <QSettings>
#include <QTemporaryDir>
#endif

#include <QApplication>
#include <QCommandLineParser>
#include <QEvent>
#include <QSaveFile>
#include <QTableView>
#include <QTimer>

#include <chrono>
#include <QFileDialog>
#include <QFileInfo>
#include <QMessageBox>
#include <QWidget>

#include <exception>
#include <utility>

namespace {

std::filesystem::path filePath(const QString& path)
{
#ifdef _WIN32
    return std::filesystem::path(path.toStdWString());
#else
    return std::filesystem::path(path.toStdString());
#endif
}

using Clock = std::chrono::steady_clock;
using Nanoseconds = std::chrono::nanoseconds;

qint64 elapsed(Clock::time_point from, Clock::time_point until)
{
    return std::chrono::duration_cast<Nanoseconds>(until - from).count();
}

class StartupProbe final : public QObject {
public:
    StartupProbe(QApplication& app, QTableView& table, QString path,
                 Clock::time_point entered, Clock::time_point qtReady,
                 Clock::time_point windowReady)
        : app_(app), table_(table), path_(std::move(path)), entered_(entered),
          qtReady_(qtReady), windowReady_(windowReady)
    {
        table_.viewport()->installEventFilter(this);
        QTimer::singleShot(10000, this, [this] { app_.exit(3); });
    }

protected:
    bool eventFilter(QObject* object, QEvent* event) override
    {
        if (!queued_ && object == table_.viewport() && event->type() == QEvent::Paint) {
            queued_ = true;
            QTimer::singleShot(0, this, [this] {
                const auto ready = Clock::now();
                const auto rows = table_.model() ? table_.model()->rowCount() : 0;
                if (!table_.isVisible() || rows <= 0) {
                    app_.exit(4);
                    return;
                }
                QSaveFile file(path_);
                QByteArray data = QByteArray::number(elapsed(entered_, qtReady_)) + ' ' +
                    QByteArray::number(elapsed(qtReady_, windowReady_)) + ' ' +
                    QByteArray::number(elapsed(windowReady_, ready)) + ' ' +
                    QByteArray::number(rows) + '\n';
                if (!file.open(QIODevice::WriteOnly) || file.write(data) != data.size() ||
                        !file.commit()) {
                    app_.exit(5);
                    return;
                }
                app_.exit(0);
            });
        }
        return false;
    }

private:
    QApplication& app_;
    QTableView& table_;
    QString path_;
    Clock::time_point entered_, qtReady_, windowReady_;
    bool queued_ = false;
};

#ifdef WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA
// Ordinary real project table paint, with a probe receipt written only to
// the admitted private QA results path. This is not a production timer or fake frame.
class RegisteredWorkspaceProbe final : public QObject {
public:
    RegisteredWorkspaceProbe(QApplication& app,QTableView& table,
        const workbox::prototype::RegisteredWorkspaceWinUi& ui,QString path,bool hold,
        Clock::time_point entered,Clock::time_point qtReady,Clock::time_point windowReady)
        :app_(app),table_(table),ui_(ui),path_(std::move(path)),hold_(hold),
         entered_(entered),qtReady_(qtReady),windowReady_(windowReady)
    {
        table_.viewport()->installEventFilter(this);
        QTimer::singleShot(10000,this,[this]{if(!ready_)app_.exit(3);});
        if(hold_)QTimer::singleShot(30000,this,[this]{app_.exit(3);});
    }
protected:
    bool eventFilter(QObject* object,QEvent* event) override
    {
        if(!queued_&&object==table_.viewport()&&event->type()==QEvent::Paint){
            queued_=true;
            QTimer::singleShot(0,this,[this]{
                const auto painted=Clock::now();
                const auto rows=table_.model()?table_.model()->rowCount():0;
                if(!table_.isVisible()||rows<=0){app_.exit(4);return;}
                QByteArray data=QByteArray::number(elapsed(entered_,qtReady_))+' '+
                    QByteArray::number(elapsed(qtReady_,windowReady_))+' '+
                    QByteArray::number(elapsed(windowReady_,painted))+' '+QByteArray::number(rows)+'\n';
                if(!ui_.writeFreshProbe(path_,data)){app_.exit(5);return;}
                ready_=true;
                if(!hold_)app_.exit(0);
            });
        }
        return false;
    }
private:
    QApplication& app_;
    QTableView& table_;
    const workbox::prototype::RegisteredWorkspaceWinUi& ui_;
    QString path_;
    bool hold_=false,queued_=false,ready_=false;
    Clock::time_point entered_,qtReady_,windowReady_;
};
#endif

}

int main(int argc, char* argv[])
{
    const auto entered = Clock::now();
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
    workbox::prototype::prepareFluentWorkspace();
#endif
    QApplication app(argc, argv);
    const auto qtReady = Clock::now();
    QCoreApplication::setApplicationName(QStringLiteral("WorkBoxCppPrototype"));
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
    try {
        workbox::prototype::initializeFluentWorkspace();
    } catch (const std::exception& error) {
        qCritical("Required Fluent workspace resources unavailable: %s",error.what());
        return 6; // No silent native/blank-font fallback.
    }
#endif
    QCommandLineParser parser;
    parser.setApplicationDescription(QStringLiteral("使用匿名 SQLite 数据副本体验 WorkBox C++ 原型"));
    parser.addHelpOption();
    const QCommandLineOption startupProbe(QStringLiteral("startup-probe"),
        QStringLiteral("Measure first project-table paint with an anonymous fixture, then exit."),
        QStringLiteral("result-file"));
    parser.addOption(startupProbe);
    const QCommandLineOption background(QStringLiteral("background"),
        QStringLiteral("Start the prototype in the Windows tray with an explicit database."));
    parser.addOption(background);
#ifdef WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA
    const QCommandLineOption registeredWorkspace(QStringLiteral("anonymous-workspace-win"),
        QStringLiteral("Explicit isolated Windows QA registered read-only workspace only."),
        QStringLiteral("trusted-registration-sha256"));
    const QCommandLineOption ownerHold(QStringLiteral("registered-owner-hold"),
        QStringLiteral("QA only: hold real owner after first project-table paint for bounded process contention."));
    parser.addOption(registeredWorkspace);
    parser.addOption(ownerHold);
#endif
#ifdef WORKBOX_CPP_NATIVE_BOARD_FIXTURE
    const QCommandLineOption nativeBoardFixture(QStringLiteral("native-board-fixture"),
        QStringLiteral("Read an anonymous board from a local-only fixture."), QStringLiteral("port"));
    parser.addOption(nativeBoardFixture);
#endif
    parser.addPositionalArgument(QStringLiteral("database"), QStringLiteral("匿名 SQLite 数据库路径"),
                                 QStringLiteral("[database]"));
    parser.process(app);
    const auto arguments = parser.positionalArguments();
    const auto probePath = parser.value(startupProbe);
#ifdef WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA
    // This is the same ordinary executable and window implementation. An
    // explicit/implicit registered request must never fall back to old source
    // handling; completely unrelated old ordinary fixture CLI remains intact.
    bool registeredRoute=parser.isSet(registeredWorkspace)||parser.isSet(ownerHold)||
        (!probePath.isEmpty()&&workbox::prototype::RegisteredWorkspaceWin::requiresRegistration(probePath));
    if(!registeredRoute)
        for(const auto& argument:arguments)
            if(workbox::prototype::RegisteredWorkspaceWin::requiresRegistration(argument)){
                registeredRoute=true;break;
            }
    if(registeredRoute) {
        if(!parser.isSet(registeredWorkspace)||parser.values(registeredWorkspace).size()!=1||
           !workbox::prototype::isRegisteredWorkspaceSha256(parser.value(registeredWorkspace))||
           parser.isSet(background)||arguments.size()>1||
           parser.optionNames().count(QStringLiteral("registered-owner-hold"))>1||
           parser.values(startupProbe).size()>1||
           (parser.isSet(ownerHold)&&!parser.isSet(startupProbe))||
           (parser.isSet(startupProbe)&&(arguments.size()!=1||probePath.isEmpty())))return 2;
        try {
            auto ui=workbox::prototype::RegisteredWorkspaceWinUi::prepare();
            if(!ui){qWarning("Registered Windows QA root or ACL refused.");return 2;}
            if(parser.isSet(startupProbe)&&!ui->acceptsFreshProbe(probePath))return 2;
            const auto selected=arguments.isEmpty()?ui->chooseManifest():arguments.first();
            if(selected.isEmpty())return 0;
            auto [result,owner]=workbox::prototype::RegisteredWorkspaceWin::open(selected,parser.value(registeredWorkspace));
            using Result=workbox::prototype::RegisteredWorkspaceWin::Result;
            if(result!=Result::ready||!owner){
                qWarning("Registered Windows anonymous workspace refused; no source database changed.");
                return result==Result::busy?73:2;
            }
            const auto layout=probePath.isEmpty()?workbox::prototype::PrototypeLayout::boardFirst:
                                                 workbox::prototype::PrototypeLayout::projectList;
            // Owner and pinned source outlive the actual window/store/event loop.
            const auto window=workbox::prototype::createRegisteredWinReadOnlyWorkspaceWindow(*owner,layout);
            const auto windowReady=Clock::now();
            if(!probePath.isEmpty()){
                auto* table=window->findChild<QTableView*>();
                if(!table)return 4;
                RegisteredWorkspaceProbe probe(app,*table,*ui,probePath,parser.isSet(ownerHold),
                                                entered,qtReady,windowReady);
                window->show();return app.exec();
            }
            window->show();return app.exec();
        }catch(const std::exception&){
            qWarning("Registered Windows anonymous workspace could not open the verified read-only snapshot.");
            return 1;
        }
    }
#endif
    if (parser.isSet(background) && (arguments.size() != 1 || parser.isSet(startupProbe))) return 2;
    if (parser.isSet(background) && !QSystemTrayIcon::isSystemTrayAvailable()) return 5;
    if (parser.isSet(startupProbe) && (arguments.size() != 1 || probePath.isEmpty() ||
            QFileInfo::exists(probePath))) {
        return 2;
    }
    if (arguments.size() > 1) {
        parser.showHelp(2);
    }
#ifdef WORKBOX_CPP_NATIVE_BOARD_FIXTURE
    std::unique_ptr<QTemporaryDir> fixtureSettings;
    if (parser.isSet(nativeBoardFixture)) {
        if (arguments.size() != 1 || parser.isSet(background) || parser.isSet(startupProbe) ||
            !workbox::prototype::validateNativeBoardFixture(arguments.first(), parser.value(nativeBoardFixture))) return 2;
        fixtureSettings = std::make_unique<QTemporaryDir>();
        if (!fixtureSettings->isValid()) return 2;
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, fixtureSettings->path());
        QSettings::setPath(QSettings::IniFormat, QSettings::SystemScope, fixtureSettings->path());
    }
#endif
    const auto source = arguments.isEmpty() ? QFileDialog::getOpenFileName(nullptr,
        QStringLiteral("打开匿名 WorkBox 数据库"), {},
        QStringLiteral("SQLite 数据库 (*.db *.sqlite *.sqlite3);;所有文件 (*)")) : arguments.first();
    if (source.isEmpty()) {
        return 0;
    }
#ifdef WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA
    // The legacy chooser cannot serve as a missing-PIN path into this root.
    if(workbox::prototype::RegisteredWorkspaceWin::requiresRegistration(source))return 2;
#endif

    try {
        const auto window = workbox::prototype::createPrototypeWindow(filePath(source),
            probePath.isEmpty() ? workbox::prototype::PrototypeLayout::boardFirst
                                : workbox::prototype::PrototypeLayout::projectList);
        const auto windowReady = Clock::now();
        if (!probePath.isEmpty()) {
            auto* table = window->findChild<QTableView*>();
            if (!table) {
                return 4;
            }
            StartupProbe probe(app, *table, probePath, entered, qtReady, windowReady);
            window->show();
            return app.exec();
        }
        if (parser.isSet(background)) {
            app.setQuitOnLastWindowClosed(false);
            workbox::prototype::TraySession tray(*window, [] { QCoreApplication::quit(); });
            if (!tray.showTrayIcon()) return 5;
            return app.exec();
        }
        window->show();
#ifdef WORKBOX_CPP_NATIVE_BOARD_FIXTURE
        if (parser.isSet(nativeBoardFixture))
            return workbox::prototype::readOnlyNativeBoardFixture(*window, source, parser.value(nativeBoardFixture));
#endif
        return app.exec();
    } catch (const std::exception& error) {
        if (!probePath.isEmpty() || parser.isSet(background)) {
            return 1;
        }
        QMessageBox box(QMessageBox::Warning, QStringLiteral("无法打开项目数据库"),
                        QString::fromUtf8(error.what()), QMessageBox::Ok);
        box.setTextFormat(Qt::PlainText);
        box.exec();
        return 1;
    }
}
