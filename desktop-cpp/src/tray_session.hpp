#pragma once

#include <QMenu>
#include <QObject>
#include <QSystemTrayIcon>
#include <functional>

namespace workbox::prototype {

// Owns one session's tray actions, not OS login/startup registration.
class TraySession final : public QObject {
public:
    TraySession(QWidget& window, std::function<void()> quit);
    bool showTrayIcon();
    void closeToTray();
    QMenu& menu() { return menu_; }

private:
    bool eventFilter(QObject* watched, QEvent* event) override;
    void showWindow();
    QWidget& window_;
    QMenu menu_;
    QSystemTrayIcon icon_;
    bool closeToTray_ = false;
};

}  // namespace workbox::prototype
