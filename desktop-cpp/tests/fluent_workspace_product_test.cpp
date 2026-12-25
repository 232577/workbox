#include "prototype_window.hpp"
#include "fluent_workspace_bootstrap.hpp"
#include "components/basicinput/Button.h"
#include "components/basicinput/ComboBox.h"
#include "components/textfields/LineEdit.h"
#include "design/Spacing.h"
#include <QApplication>
#include <QFile>
#include <QFontMetrics>
#include <QGlyphRun>
#include <QListView>
#include <QPushButton>
#include <QRawFont>
#include <QSettings>
#include <QSlider>
#include <QTableView>
#include <QTemporaryDir>
#include <QTest>
#include <QTextLayout>
#include <QToolButton>
#include <iostream>
#include <stdexcept>

namespace {
void check(bool ok,const char* message) {
    if(!ok) throw std::runtime_error(message);
    std::cout << "PASS " << message << std::endl;
}
template<class T> T& control(QWidget& w,const QString& label)
{
    for(auto* ptr:w.findChildren<T*>())if(ptr->accessibleName()==label)return *ptr;
    throw std::runtime_error("Missing accessible product control");
}
std::filesystem::path filePath(const QString& s) {
#ifdef _WIN32
    return std::filesystem::path(s.toStdWString());
#else
    return std::filesystem::path(s.toStdString());
#endif
}
void shape(const QFont& font,const QString& text)
{
    if(text.isEmpty())return;
    QTextLayout layout(text,font);
    layout.beginLayout();auto line=layout.createLine();
    check(line.isValid(),"Actual Qt text layout");
    line.setLineWidth(10000);layout.endLayout();
    int glyphs=0,noto=0;
    bool han=false;
    for(auto c:text) if(c.unicode()>=0x3400 && c.unicode()<=0x9fff) han=true;
    for(const auto& run:layout.glyphRuns()){
        const auto ids=run.glyphIndexes();glyphs+=ids.size();
        for(auto id:ids) if(id==0)throw std::runtime_error("Application text has a missing glyph");
        if(run.rawFont().familyName()==QStringLiteral("Noto Sans SC"))noto+=ids.size();
    }
    check(glyphs>0 && (!han || noto>0),"Real Chinese fallback reaches actual glyph runs");
}
QList<QWidget*> styledControls(QWidget& window)
{
    QList<QWidget*> controls;
    controls.append(&control<fluent::textfields::LineEdit>(window,QStringLiteral("搜索项目")));
    const auto combos=window.findChildren<fluent::basicinput::ComboBox*>();
    check(combos.size()==6,"Five original upstream ComboBox controls plus the actual deadline filter present");
    for(const auto& label:{QStringLiteral("按状态筛选"),QStringLiteral("归档范围"),
                          QStringLiteral("收件回执筛选"),QStringLiteral("项目视图"),
                          QStringLiteral("设置选中项目的状态"),QStringLiteral("截止日期筛选")}) {
        int matches=0;
        for(auto* c:combos)if(c->accessibleName()==label)++matches;
        check(matches==1,"Each of the five original plus deadline source controls remains present exactly once");
    }
    for(auto* c:combos)controls.append(c);
    int buttons=0;
    for(auto* b:window.findChildren<fluent::basicinput::Button*>()) if(!b->text().isEmpty()){
        ++buttons;controls.append(b);
    }
    check(buttons==4,"Four actual upstream text buttons present");
    return controls;
}
void validateText(QWidget& window)
{
    for(auto* widget:styledControls(window)) {
        check(QRawFont::fromFont(widget->font()).familyName()==QStringLiteral("FluentQt UI Text"),
              "Actual control keeps source semantic Inter font");
        if(auto* combo=qobject_cast<fluent::basicinput::ComboBox*>(widget)){
            for(int i=0;i<combo->count();++i)shape(combo->font(),combo->itemText(i));
        } else if(auto* button=qobject_cast<fluent::basicinput::Button*>(widget)){
            shape(button->font(),button->text());
        } else {
            auto* line=qobject_cast<fluent::textfields::LineEdit*>(widget);
            check(line!=nullptr,"Actual source search class");
            shape(line->font(),line->placeholderText());
        }
    }
}
QList<int> sizes(const QList<QWidget*>& controls)
{
    QList<int> result;
    for(auto* w:controls){check(w->font().pixelSize()>0,"Actual semantic pixel font");result.append(w->font().pixelSize());}
    return result;
}
void validateBoardWidth(QWidget& window)
{
    check(window.width()==660,"Original compact board width unchanged");
    for(auto* w:window.findChildren<fluent::basicinput::ComboBox*>()) {
        if(!w->isVisible())continue;
        const int slot=w->width()-w->contentPaddingH()-w->chevronOffset().x()-w->chevronSize()-Spacing::Gap::Tight;
        check(slot>=QFontMetrics(w->font()).horizontalAdvance(w->currentText()),"Visible compact Fluent combo current label fits upstream text slot");
    }
    for(auto* w:window.findChildren<QToolButton*>()) {
        if(!w->isVisible() || w->text().isEmpty())continue;
        check(w->width()>=QFontMetrics(w->font()).horizontalAdvance(w->text()),"Visible compact native navigation label fits width");
    }
}
}

int main(int argc,char**argv)
{
    workbox::prototype::prepareFluentWorkspace();
    QApplication app(argc,argv);
    try{
        check(app.arguments().size()==2,"Anonymous fixture-only test");
        const QTemporaryDir settings;
        check(settings.isValid(),"Private test settings");
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,settings.path());
        QSettings::setPath(QSettings::IniFormat,QSettings::SystemScope,settings.path());
        workbox::prototype::initializeFluentWorkspace();
        check(QFile::exists(QStringLiteral(":/workbox/fluent/fonts/NotoSansSC-Regular.otf")),"Real product locked CJK resource");
        check(QFile::exists(QStringLiteral(":/res/fonts/FluentQtUIText-Regular.ttf")) &&
              QFile::exists(QStringLiteral(":/res/icons/FluentQtIcons.ttf")),"Real upstream semantic font and icon resources");
        const auto path=filePath(app.arguments().at(1));
        auto list=workbox::prototype::createPrototypeWindow(path);
        list->show();QTest::qWait(120);
        validateText(*list);
        auto& table=control<QTableView>(*list,QStringLiteral("项目清单"));
        check(table.isVisible() && table.model()->rowCount()>100,"Original table projection visible");
        auto& slider=control<QSlider>(*list,QStringLiteral("界面字号"));
        auto controls=styledControls(*list);
        const auto baseline=sizes(controls);
        slider.setSliderDown(true);slider.setValue(85);QTest::qWait(160);
        check(sizes(controls)==baseline,"Drag does not restyle upstream controls before release");
        slider.setSliderDown(false);QTest::qWait(100);
        const auto compact=sizes(controls);
        for(int i=0;i<baseline.size();++i)check(compact[i]<baseline[i],"85 percent shrinks each upstream control");
        slider.setValue(110);QTest::qWait(170);
        const auto expanded=sizes(controls);
        for(int i=0;i<baseline.size();++i)check(expanded[i]>baseline[i],"110 percent enlarges each upstream control");
        slider.setValue(100);QTest::qWait(170);
        check(sizes(controls)==baseline,"100 percent restores semantic fonts");
        validateText(*list);
        list.reset();
        auto board=workbox::prototype::createPrototypeWindow(path,workbox::prototype::PrototypeLayout::boardFirst);
        board->show();QTest::qWait(150);board->resize(660,480);QTest::qWait(100);
        validateText(*board);validateBoardWidth(*board);
        for(const auto& name:{QStringLiteral("待开发列"),QStringLiteral("待交付列"),QStringLiteral("已完成列")})
            check(control<QListView>(*board,name).isVisible(),"Original lane preserved at compact width");
        auto& search=control<fluent::textfields::LineEdit>(*board,QStringLiteral("搜索项目"));
        auto* clear=search.findChild<fluent::basicinput::Button*>(QStringLiteral("fluentLineEditClearButton"));
        check(clear && !search.QLineEdit::isClearButtonEnabled(),"Real upstream clear control; no duplicate");
        QTest::mouseClick(&search,Qt::LeftButton);search.setText(QStringLiteral("匿名测试"));QTest::qWait(80);
        check(clear->isVisible(),"Actual clear control visible");QTest::mouseClick(clear,Qt::LeftButton);
        check(search.text().isEmpty(),"Clicking actual clear resets filter");
        return 0;
    } catch(const std::exception& ex){std::cerr<<ex.what()<<std::endl;return 1;}
}
