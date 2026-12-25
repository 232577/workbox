#pragma once
class QWidget;
namespace workbox::prototype {
// Only linked in the explicit Fluent-style product build. No runtime external
// font path, install, browser engine, or silent downgrade.
void prepareFluentWorkspace();
void initializeFluentWorkspace();
void scaleFluentWorkspace(QWidget& window, int percent);
}
