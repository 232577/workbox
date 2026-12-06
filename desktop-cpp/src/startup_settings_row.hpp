#pragma once
#include <memory>

class QString;
class QWidget;

namespace workbox::prototype {
class StartupStore;
QWidget* createStartupSettingsRow(QWidget* parent, std::unique_ptr<StartupStore> store,
                                   const QString& executable, const QString& database);
}
