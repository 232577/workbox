#include "tray_session.hpp"

#include <QAction>
#include <QApplication>
#include <QTest>
#include <QTimer>
#include <QWidget>
#include <iostream>

int main(int argc, char* argv[])
{
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    QWidget window;
    bool quitting = false;
    const bool native = app.arguments().contains("--native-tray");
    workbox::prototype::TraySession session(window, [&] {
        quitting = true;
        app.quit();
    });
    if (native) {
        if (!session.showTrayIcon()) return 77;
    } else {
        session.closeToTray();
    }
    auto* open = session.menu().findChild<QAction*>("workboxTrayOpen");
    auto* quit = session.menu().findChild<QAction*>("workboxTrayQuit");
    if (!open || !quit || window.isVisible()) return 1;
    open->trigger();
    if (!window.isVisible()) return 2;
    if (native && !QTest::qWaitForWindowExposed(&window)) return 3;
    if (window.close() || window.isVisible() || quitting) return 4;
    bool backgroundTick = false;
    QTimer::singleShot(0, &window, [&] { backgroundTick = true; });
    QCoreApplication::processEvents();
    if (!backgroundTick || window.isVisible()) return 5;
    open->trigger();
    if (!window.isVisible() || quitting) return 6;
    QTimer::singleShot(1000, &app, [&] { app.exit(8); });
    QTimer::singleShot(0, quit, &QAction::trigger);
    const auto code = app.exec();
    if (!quitting || code) return 7;
    std::cout << "tray_lifecycle platform=" << QGuiApplication::platformName().toStdString() << '\n';
    return 0;
}
