#include "tray_session.hpp"

#include <QAction>
#include <QEvent>
#include <QStyle>
#include <utility>

namespace workbox::prototype {

TraySession::TraySession(QWidget& window, std::function<void()> quit) : window_(window)
{
    auto* open = menu_.addAction(QStringLiteral("打开 WorkBox"));
    open->setObjectName(QStringLiteral("workboxTrayOpen"));
    connect(open, &QAction::triggered, this, [this] { showWindow(); });
    auto* exit = menu_.addAction(QStringLiteral("退出 WorkBox"));
    exit->setObjectName(QStringLiteral("workboxTrayQuit"));
    connect(exit, &QAction::triggered, this, std::move(quit));
    menu_.setDefaultAction(open);
    icon_.setContextMenu(&menu_);
    icon_.setToolTip(QStringLiteral("WorkBox C++ 原型"));
    auto icon = window_.windowIcon();
    if (icon.isNull()) icon = window_.style()->standardIcon(QStyle::SP_ComputerIcon);
    icon_.setIcon(icon);
    connect(&icon_, &QSystemTrayIcon::activated, this, [this](QSystemTrayIcon::ActivationReason reason) {
        if (reason == QSystemTrayIcon::Trigger || reason == QSystemTrayIcon::DoubleClick) showWindow();
    });
}

bool TraySession::showTrayIcon()
{
    if (!QSystemTrayIcon::isSystemTrayAvailable() || icon_.icon().isNull()) return false;
    icon_.show();
    closeToTray();
    return true;
}

void TraySession::closeToTray()
{
    if (closeToTray_) return;
    closeToTray_ = true;
    window_.installEventFilter(this);
}

bool TraySession::eventFilter(QObject* watched, QEvent* event)
{
    if (watched == &window_ && event->type() == QEvent::Close) {
        event->ignore();
        window_.hide();
        return true;
    }
    return QObject::eventFilter(watched, event);
}

void TraySession::showWindow()
{
    if (window_.isMinimized()) window_.showNormal();
    else window_.show();
    window_.raise();
    window_.activateWindow();
}

}  // namespace workbox::prototype
