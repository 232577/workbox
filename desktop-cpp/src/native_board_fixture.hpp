#pragma once

class QString;
class QWidget;

namespace workbox::prototype {
bool validateNativeBoardFixture(const QString& database, const QString& port);
int readOnlyNativeBoardFixture(QWidget& window, const QString& database, const QString& port);
}
