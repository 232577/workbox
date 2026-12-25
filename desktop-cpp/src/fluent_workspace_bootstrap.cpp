#include "fluent_workspace_bootstrap.hpp"
#include <FluentQt/FluentQt.h>
#include "components/basicinput/Button.h"
#include "components/basicinput/ComboBox.h"
#include "components/foundation/FluentElement.h"
#include <QApplication>
#include <QCryptographicHash>
#include <QFile>
#include <QFontDatabase>
#include <QJsonObject>
#include <QPointer>
#include <QRawFont>
#include <QResource>
#include <QStyleHints>
#include <QThread>
#include <stdexcept>

namespace {
void ensure(bool condition,const char* message) {
    if(!condition) throw std::runtime_error(message);
}
}
// Q_INIT_RESOURCE deliberately outside a namespace for a static Qt library.
static void registerWorkBoxFluentFontResource() { Q_INIT_RESOURCE(workbox_fluent_font); }

namespace workbox::prototype {
void prepareFluentWorkspace()
{
    fluent::prepareHighDpiApplication();
}
void initializeFluentWorkspace()
{
    auto* app=qobject_cast<QApplication*>(QCoreApplication::instance());
    ensure(app && QThread::currentThread()==app->thread(),"Fluent workspace requires the application UI thread");
    static bool initialized=false;
    if(initialized) return;
    registerWorkBoxFluentFontResource();
    QFile resource(QStringLiteral(":/workbox/fluent/fonts/NotoSansSC-Regular.otf"));
    ensure(resource.open(QIODevice::ReadOnly),"Locked WorkBox Chinese font resource is missing");
    const QByteArray bytes=resource.readAll();
    ensure(QCryptographicHash::hash(bytes,QCryptographicHash::Sha256).toHex()==
           QByteArrayLiteral("faa6c9df652116dde789d351359f3d7e5d2285a2b2a1f04a2d7244df706d5ea9"),
           "Locked WorkBox Chinese font bytes differ");
    // Admit an actual font before querying default/raw faces, including on
    // fontless Qt offscreen platforms. This is process-local registration.
    const auto family=QStringLiteral("Noto Sans SC");
    const int fontId=QFontDatabase::addApplicationFontFromData(bytes);
    ensure(fontId>=0 && QFontDatabase::applicationFontFamilies(fontId).contains(family),
           "WorkBox Chinese font registration failed");
    ensure(fluent::initializeResources(),"FluentQt resources and licensed fonts failed to register");
    QFontDatabase::addApplicationFallbackFontFamily(QChar::Script_Han,family);
    QFontDatabase::addApplicationFallbackFontFamily(QChar::Script_Common,family);
    for(const auto& name:{QStringLiteral("FluentQt UI Text"),QStringLiteral("FluentQt UI Heading"),
                          QStringLiteral("FluentQt UI Display")})
        QFont::insertSubstitution(name,family);
    QApplication::setFont(QFont(family,9));
    const QRawFont expected(bytes,12.0);
    const auto resolved=QRawFont::fromFont(QApplication::font());
    ensure(expected.isValid() && resolved.isValid() && resolved.familyName()==family &&
           !expected.fontTable("cmap").isEmpty() && resolved.fontTable("cmap")==expected.fontTable("cmap") &&
           resolved.fontTable("name")==expected.fontTable("name"),
           "WorkBox application font does not resolve to its locked face");
    for(const auto ch:QStringLiteral("项目待开发待交付已完成搜索更新归档"))
        ensure(resolved.supportsCharacter(ch),"WorkBox application font misses required Chinese text");
    const auto applyTheme=[](Qt::ColorScheme scheme) {
        fluent::FluentElement::setTheme(scheme==Qt::ColorScheme::Dark ?
            fluent::FluentElement::Dark : fluent::FluentElement::Light);
    };
    applyTheme(app->styleHints()->colorScheme());
    QObject::connect(app->styleHints(),&QStyleHints::colorSchemeChanged,app,applyTheme);
    initialized=true;
}

void scaleFluentWorkspace(QWidget& window,int percent)
{
    ensure(percent>=85 && percent<=110,"WorkBox unexpected Fluent font scale");
    // Keep the application's existing font/scroll transaction, and apply the
    // upstream local typography token rather than repainting or hand-sizing text.
    // A local override does not resize other windows with different saved scale.
    QList<QPointer<QWidget>> guarded;
    for(auto* widget:window.findChildren<QWidget*>()) guarded.append(QPointer<QWidget>(widget));
    for(const auto& guard:guarded) {
        if(!guard) continue;
        auto* element=dynamic_cast<fluent::FluentElement*>(guard.data());
        if(!element) continue;
        auto spec=element->themeOverrides();
        auto font=spec.value(QStringLiteral("font")).toObject();
        font.insert(QStringLiteral("scale"),qreal(percent)/100.0);
        spec.insert(QStringLiteral("font"),font);
        element->setThemeOverrides(spec);
        // Theme callbacks may destroy their widget; respect the upstream
        // contract and never access a dangling object after a callback.
        if(!guard) continue;
        // Qt parent font inheritance may make these classes record an explicit
        // font. Their actual public API returns them to semantic typography.
        if(auto* combo=qobject_cast<fluent::basicinput::ComboBox*>(guard.data()))
            combo->setFontRole(combo->fontRole());
        else if(auto* button=qobject_cast<fluent::basicinput::Button*>(guard.data()))
            button->setFontRole(button->fontRole());
    }
}
} // namespace workbox::prototype
