#include "prototype_window.hpp"
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
#include "fluent_workspace_bootstrap.hpp"
#endif
#include <QApplication>
#include <QCryptographicHash>
#include <QFontDatabase>
#include <QRawFont>
#include <QTextLayout>
#include <QGlyphRun>
#include <QTableView>
#include <QHeaderView>
#include <QScrollBar>
#include <QTemporaryDir>
#include <QSettings>
#include <QTest>
#include <QDir>
#include <QJsonDocument>
#include <QJsonObject>
#include <QFile>
#include <stdexcept>
#include <cstdio>

namespace {
void check(bool ok,const char* message){if(!ok)throw std::runtime_error(message);}
std::filesystem::path fixturePath(const QString& value) {
#ifdef _WIN32
    return std::filesystem::path(value.toStdWString());
#else
    return std::filesystem::path(value.toStdString());
#endif
}
void shape(const QString& text,const QFont& font) {
    QTextLayout layout(text,font);
    layout.beginLayout();auto line=layout.createLine();
    check(line.isValid(),"Actual visible viewport text layout");
    line.setLineWidth(10000);layout.endLayout();
    bool han=false,knownHan=false;int glyphs=0;
    for(auto c:text)if(c.unicode()>=0x3400 && c.unicode()<=0x9fff)han=true;
    for(const auto& run:layout.glyphRuns()){
        if(run.rawFont().familyName()==QStringLiteral("Noto Sans SC"))knownHan=true;
        for(const auto glyph:run.glyphIndexes()){check(glyph!=0,"Actual visible text misses glyph");++glyphs;}
    }
    check(glyphs>0 && (!han || knownHan),"Actual Han text must shape with pinned Chinese face");
}
}
int main(int argc,char**argv) {
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
    workbox::prototype::prepareFluentWorkspace();
#endif
    QApplication app(argc,argv);
    try {
        check(app.arguments().size()==3,"Anonymous input and private proof directory only");
        const QTemporaryDir pref;
        check(pref.isValid(),"Private test preferences");
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,pref.path());
        QSettings::setPath(QSettings::IniFormat,QSettings::SystemScope,pref.path());
        QFile font(qEnvironmentVariable("WORKBOX_PRODUCT_VISUAL_REFERENCE_FONT"));
        check(font.open(QIODevice::ReadOnly),"Pinned actual Chinese reference unavailable");
        const auto bytes=font.readAll();
        check(QCryptographicHash::hash(bytes,QCryptographicHash::Sha256).toHex()==
              QByteArrayLiteral("faa6c9df652116dde789d351359f3d7e5d2285a2b2a1f04a2d7244df706d5ea9"),"Pinned font bytes differ");
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
        check(qEnvironmentVariableIsEmpty("WORKBOX_CPP_TEST_FONT"),"Fluent product requires its actual embedded font, not a QA override");
        workbox::prototype::initializeFluentWorkspace();
#else
        const int id=QFontDatabase::addApplicationFontFromData(bytes);
        check(id>=0 && QFontDatabase::applicationFontFamilies(id).contains(QStringLiteral("Noto Sans SC")),"Plain capture font registration failed");
        QApplication::setFont(QFont(QStringLiteral("Noto Sans SC"),9));
#endif
        auto w=workbox::prototype::createPrototypeWindow(fixturePath(app.arguments()[1]));
        const QRawFont expected(bytes,12.0);
        const auto actual=QRawFont::fromFont(w->font());
        check(expected.isValid() && actual.isValid() && actual.familyName()==QStringLiteral("Noto Sans SC") &&
              !expected.fontTable("cmap").isEmpty() && expected.fontTable("cmap")==actual.fontTable("cmap") &&
              expected.fontTable("name")==actual.fontTable("name"),"Actual window font does not resolve to pinned face");
        w->show();
        if(QGuiApplication::platformName()==QStringLiteral("windows"))
            check(QTest::qWaitForWindowExposed(w.get()),"Requested real Windows window was not exposed");
        QTest::qWait(160);
        QTableView* table=nullptr;
        for(auto* child:w->findChildren<QTableView*>())if(child->accessibleName()==QStringLiteral("项目清单"))table=child;
        check(table && table->model()->rowCount()==700 && table->model()->columnCount()==6,"Actual original project table");
        for(int i=0;i<6;++i)shape(table->model()->headerData(i,Qt::Horizontal).toString(),table->horizontalHeader()->font());
        for(int i=0;i<3;++i)shape(table->model()->index(i,0).data().toString(),table->font());
        shape(table->model()->index(0,2).data().toString(),table->font());
        const auto title=QStringLiteral("匿名基准项目 0691");
        QModelIndex selected;
        for(int i=0;i<table->model()->rowCount();++i)if(table->model()->index(i,0).data().toString()==title){selected=table->model()->index(i,0);break;}
        check(selected.isValid(),"Actual selected fixture project");
        table->selectionModel()->setCurrentIndex(selected,QItemSelectionModel::ClearAndSelect|QItemSelectionModel::Rows);
        w->resize(660,480);QTest::qWait(180);
        table->scrollTo(table->model()->index(220,0),QAbstractItemView::PositionAtTop);QTest::qWait(150);
        const int top=table->rowAt(0); const int offset=table->rowViewportPosition(top);
        check(top>=0 && offset<=0,"Reading anchor is actually visible");
        const QDir out(app.arguments()[2]);auto* bar=table->horizontalScrollBar();
        check(bar->maximum()>bar->minimum(),"Actual compact native horizontal overflow");
        bar->setValue(bar->minimum());QTest::qWait(100);
        const auto first=table->visualRect(table->model()->index(top,0));
        check(first.intersects(table->viewport()->rect()),"First original column reachable");
        check(w->grab().save(out.filePath(QStringLiteral("compact-first.png")),"PNG"),"Actual compact capture");
        bar->setValue(bar->maximum());QTest::qWait(100);
        const auto last=table->visualRect(table->model()->index(top,5));
        check(last.intersects(table->viewport()->rect()) && last.right()<table->viewport()->width(),"Last original column reachable");
        check(table->rowAt(0)==top && table->rowViewportPosition(top)==offset,"Horizontal scroll disturbed original vertical anchor");
        check(table->selectionModel()->selectedRows().size()==1 && table->selectionModel()->selectedRows().first().data().toString()==title,"Actual original selection preserved");
        check(w->grab().save(out.filePath(QStringLiteral("compact-last.png")),"PNG"),"Actual last-column capture");
        const QJsonObject result{
            {QStringLiteral("scope"),QStringLiteral("Actual ordinary product QWidget; not a desktop capture")},
            {QStringLiteral("requested_width"),660},{QStringLiteral("requested_height"),480},
            {QStringLiteral("actual_width"),w->width()},{QStringLiteral("actual_height"),w->height()},
            {QStringLiteral("minimum_size_width"),w->minimumSize().width()},
            {QStringLiteral("minimum_hint_width"),w->minimumSizeHint().width()},
            {QStringLiteral("table_class"),QString::fromLatin1(table->metaObject()->className())},
            {QStringLiteral("table_width"),table->width()},{QStringLiteral("viewport_width"),table->viewport()->width()},
            {QStringLiteral("native_scroll_range"),bar->maximum()-bar->minimum()},
            {QStringLiteral("first_visual_row"),top},{QStringLiteral("first_visual_offset"),offset},
            {QStringLiteral("selected_title"),title},
            {QStringLiteral("last_header"),table->model()->headerData(5,Qt::Horizontal).toString()},
            {QStringLiteral("last_cell"),table->model()->index(top,5).data().toInt()},
            {QStringLiteral("last_rect_right"),last.right()},
            {QStringLiteral("font_family"),actual.familyName()},
            {QStringLiteral("font_sha256"),QString::fromLatin1(QCryptographicHash::hash(bytes,QCryptographicHash::Sha256).toHex())},
            {QStringLiteral("han_glyph_coverage"),true},
            {QStringLiteral("logical_dpi_x"),w->logicalDpiX()},
            {QStringLiteral("logical_dpi_y"),w->logicalDpiY()},
            {QStringLiteral("device_pixel_ratio"),w->devicePixelRatioF()},
            {QStringLiteral("qt"),QString::fromLatin1(qVersion())},
            {QStringLiteral("platform"),QGuiApplication::platformName()}
        };
        const auto receipt=QJsonDocument(result).toJson(QJsonDocument::Indented);
        QFile output(out.filePath(QStringLiteral("compact-width.json")));
        check(output.open(QIODevice::WriteOnly)&&output.write(receipt)==receipt.size(),"Write genuine native proof receipt");
        std::fputs(receipt.constData(),stdout);
        return 0;
    }catch(const std::exception& e){std::fprintf(stderr,"FAIL %s\n",e.what());return 1;}
}
