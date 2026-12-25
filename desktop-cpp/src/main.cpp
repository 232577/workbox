#include "prototype_window.hpp"
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
#include "fluent_workspace_bootstrap.hpp"
#include <QDebug>
#endif
#include "tray_session.hpp"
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
