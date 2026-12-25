#include "prototype_window.hpp"
#include "fluent_workspace_bootstrap.hpp"
#include "components/collections/DataGrid.h"
#include "components/scrolling/ScrollBar.h"
#include "design/Spacing.h"
#include <QApplication>
#include <QClipboard>
#include <QHeaderView>
#include <QFontMetrics>
#include <QListView>
#include <QLineEdit>
#include <QRawFont>
#include <QSettings>
#include <QSlider>
#include <QStyleOptionSlider>
#include <QWheelEvent>
#include <QDir>
#include <QTemporaryDir>
#include <QTest>
#include <QTextLayout>
#include <iostream>
#include <stdexcept>
#include <algorithm>
#include <cmath>

using fluent::collections::DataGrid;
using fluent::scrolling::ScrollBar;
namespace {
void require(bool value,const char* message) {
    if (!value) throw std::runtime_error(message);
    std::cout<<"PASS "<<message<<std::endl;
}
template<class T> T& control(QWidget& widget,const QString& name) {
    for(auto* w:widget.findChildren<T*>()) if(w->accessibleName()==name)return *w;
    throw std::runtime_error("Missing accessible actual product control");
}
std::filesystem::path fixturePath(const QString& text) {
#ifdef _WIN32
    return std::filesystem::path(text.toStdWString());
#else
    return std::filesystem::path(text.toStdString());
#endif
}
void settle() { QTest::qWait(120); QApplication::processEvents(); }
QStringList selectedTitles(QTableView& view) {
    QStringList result;
    for(const auto& idx:view.selectionModel()->selectedRows())result.append(idx.data().toString());
    result.sort();
    return result;
}
void clickRow(QTableView& view,int row,Qt::KeyboardModifiers modifiers=Qt::NoModifier) {
    auto index=view.model()->index(row,0);
    view.scrollTo(index);
    QApplication::processEvents();
    const auto rect=view.visualRect(index);
    require(rect.isValid() && view.viewport()->rect().contains(rect.center()),"Real row is inside viewport");
    QTest::mouseClick(view.viewport(),Qt::LeftButton,modifiers,rect.center());
}
void shapeText(const QString& text,const QFont& font) {
    QTextLayout layout(text,font);
    layout.beginLayout();auto line=layout.createLine();
    require(line.isValid(),"Actual header text lays out");
    line.setLineWidth(10000);layout.endLayout();
    int glyphs=0;
    for(const auto& run:layout.glyphRuns())for(const auto glyph:run.glyphIndexes()) {
        require(glyph!=0,"Actual header has no missing glyph");
        ++glyphs;
    }
    require(glyphs>0,"Header has actual font glyphs");
}
void verifyRequiredText(DataGrid& grid) {
    // The actual upstream delegate uses Spacing::Medium on each side before
    // passing the content rectangle to Qt's existing text painter.
    for(const auto [row,column]:{std::pair{0,2},std::pair{1,3}}) {
        const auto value=grid.model()->index(row,column).data().toString();
        require(!value.isEmpty(),"Actual fixture batch/date is present");
        const QFontMetrics metric(grid.font());
        const int margin=grid.style()->pixelMetric(QStyle::PM_FocusFrameHMargin,nullptr,&grid)+1;
        const int slot=grid.columnWidth(column)-2*Spacing::Medium-2*margin;
        std::cout<<"TEXT_DIAG column="<<column<<" available="<<slot<<" required="
                 <<metric.horizontalAdvance(value)<<" full_width="<<grid.columnWidth(column)<<std::endl;
        require(slot>=metric.horizontalAdvance(value),"Actual upstream cell has full batch/date text slot");
    }
}
void verifyMirrored(ScrollBar& bar,QScrollBar& native) {
    require(bar.isVisible() && !native.isVisible() && bar.minimum()==native.minimum() &&
            bar.maximum()==native.maximum() && bar.pageStep()==native.pageStep() &&
            bar.value()==native.value(),"Fluent overlay mirrors actual Qt scrollbar model");
}
void dragVisibleThumb(ScrollBar& bar,QScrollBar& native,bool vertical) {
    const int range=bar.maximum()-bar.minimum();
    require(range>0,"Actual scrollbar can scroll");
    // Derive the midpoint of the actual upstream painted thumb, not a manufactured
    // widget, nor the hidden native-style slider rectangle. Validate the pointer
    // can grab the visibly painted object at both extrema and in the middle.
    for(const double fraction:{0.0,0.25,0.75,1.0}) {
        const int target=native.minimum()+qRound(range*fraction);
        if(native.value()==target)
            native.setValue(target==native.minimum()?target+1:target-1);
        native.setValue(target);
        settle();verifyMirrored(bar,native);
        QTest::mouseMove(&bar,bar.rect().center());QTest::qWait(150);
        require(bar.opacity()>0.5,"Actual upstream overlay becomes visible on motion");
        const double length=static_cast<double>(vertical?bar.height():bar.width())-3.0;
        const double page=std::max(1,bar.pageStep());
        const double thumb=std::clamp(length*page/(range+page),std::min(16.0,length),length);
        const auto ratio=static_cast<double>(bar.value()-bar.minimum())/range;
        const auto pos=qRound(1.5+(length-thumb)*ratio+thumb/2);
        const QPoint start=vertical?QPoint(bar.width()/2,pos):QPoint(pos,bar.height()/2);
        require(bar.rect().contains(start),"Visible upstream thumb midpoint is in bar");
        require(bar.rect().contains(start) && bar.isEnabled(),"Actual scrollbar is interactable");
        const int before=native.value();
        QStyleOptionSlider nativeStyle;
        nativeStyle.initFrom(&bar);
        nativeStyle.orientation=bar.orientation();
        nativeStyle.minimum=bar.minimum();
        nativeStyle.maximum=bar.maximum();
        nativeStyle.pageStep=bar.pageStep();
        nativeStyle.sliderValue=bar.value();
        nativeStyle.sliderPosition=bar.sliderPosition();
        nativeStyle.upsideDown=bar.invertedAppearance();
        const auto nativeThumb=bar.style()->subControlRect(QStyle::CC_ScrollBar,&nativeStyle,QStyle::SC_ScrollBarSlider,&bar);
        std::cout<<"THUMB_DIAG axis="<<(vertical?"vertical":"horizontal")<<" fraction="<<fraction
                 <<" range="<<range<<" page="<<bar.pageStep()<<" length="<<length<<" opacity="<<bar.opacity()
                 <<" painted_mid="<<start.x()<<","<<start.y()<<" native_thumb="
                 <<nativeThumb.x()<<","<<nativeThumb.y()<<","<<nativeThumb.width()<<","<<nativeThumb.height()
                 <<" native_contains="<<nativeThumb.contains(start)<<" style="<<bar.style()->objectName().toStdString()<<std::endl;
        const auto proof=qEnvironmentVariable("WORKBOX_CPP_DATAGRID_DIAG_DIRECTORY");
        if(!proof.isEmpty()) {
            const auto label=QStringLiteral("%1-%2.png").arg(vertical?QStringLiteral("vertical"):QStringLiteral("horizontal")).arg(qRound(fraction*100));
            require(bar.window()->grab().save(QDir(proof).filePath(label),"PNG"),"Original actual full-window scrollbar diagnostic saved");
        }
        QTest::mousePress(&bar,Qt::LeftButton,Qt::NoModifier,start);
        require(bar.isSliderDown(),"Actual visibly painted thumb can be grabbed");
        const int direction=fraction<0.9?1:-1;
        const int shift=direction*std::max(3,static_cast<int>(length/9));
        const QPoint moved=start+(vertical?QPoint(0, shift):QPoint(shift,0));
        QTest::mouseMove(&bar,moved,30);
        QTest::mouseRelease(&bar,Qt::LeftButton,Qt::NoModifier,moved);
        settle();
        require(!bar.isSliderDown() && direction*(native.value()-before)>0 &&
                native.value()==bar.value(),"Actual thumb pointer drag updates native project scroll");
    }
}
void verifyTrackClick(ScrollBar& bar,QScrollBar& native,bool vertical) {
    const int mid=(native.minimum()+native.maximum())/2;
    native.setValue(mid);settle();verifyMirrored(bar,native);
    const auto extent=vertical?bar.height():bar.width();
    const auto cross=vertical?bar.width()/2:bar.height()/2;
    const auto point=[&](int axis){return vertical?QPoint(cross,axis):QPoint(axis,cross);};
    QTest::mouseClick(&bar,Qt::LeftButton,Qt::NoModifier,point(extent-3));settle();
    require(native.value()>mid && native.value()==bar.value(),"Actual overlay forward track click scrolls native view");
    native.setValue(mid);settle();
    QTest::mouseClick(&bar,Qt::LeftButton,Qt::NoModifier,point(2));settle();
    require(native.value()<mid && native.value()==bar.value(),"Actual overlay backward track click scrolls native view");
}
void verifyWheelAndKeyboard(DataGrid& grid,ScrollBar& vertical) {
    grid.verticalScrollBar()->setValue(grid.verticalScrollBar()->minimum());settle();
    const QPoint local(30,30);
    QWheelEvent event(QPointF(local),QPointF(grid.viewport()->mapToGlobal(local)),QPoint(),QPoint(0,-120),
                      Qt::NoButton,Qt::NoModifier,Qt::NoScrollPhase,false);
    QApplication::sendEvent(grid.viewport(),&event);settle();
    require(grid.verticalScrollBar()->value()>grid.verticalScrollBar()->minimum(),"Actual native viewport wheel scrolls project list");
    verifyMirrored(vertical,*grid.verticalScrollBar());
    grid.setFocus();QTest::keyClick(&grid,Qt::Key_Home,Qt::ControlModifier);settle();
    require(grid.currentIndex().row()==0 && grid.verticalScrollBar()->value()==grid.verticalScrollBar()->minimum(),
            "Actual Ctrl+Home reaches start through Qt native keyboard");
    QTest::keyClick(&grid,Qt::Key_PageDown);settle();
    require(grid.currentIndex().row()>0 && grid.verticalScrollBar()->value()>grid.verticalScrollBar()->minimum(),
            "Actual PageDown scrolls and moves native row selection");
    QTest::keyClick(&grid,Qt::Key_End,Qt::ControlModifier);settle();
    require(grid.currentIndex().row()==grid.model()->rowCount()-1 &&
            grid.verticalScrollBar()->value()==grid.verticalScrollBar()->maximum(),
            "Actual Ctrl+End reaches final row and native maximum");
    verifyMirrored(vertical,*grid.verticalScrollBar());
}
}
int main(int argc,char**argv) {
    workbox::prototype::prepareFluentWorkspace();
    QApplication app(argc,argv);
    try {
        require(app.arguments().size()==2,"Anonymous fixture-only test");
        const QTemporaryDir pref;
        require(pref.isValid(),"Private preferences");
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,pref.path());
        QSettings::setPath(QSettings::IniFormat,QSettings::SystemScope,pref.path());
        workbox::prototype::initializeFluentWorkspace();
        const auto path=fixturePath(app.arguments().at(1));
        auto window=workbox::prototype::createPrototypeWindow(path);
        window->show();settle();
        auto& native=control<QTableView>(*window,QStringLiteral("项目清单"));
        auto* grid=qobject_cast<DataGrid*>(&native);
        require(grid!=nullptr,"Ordinary product uses actual upstream DataGrid");
        auto* model=grid->model();
        require(model && model->rowCount()==700 && model->columnCount()==6 &&
                grid->selectionModel()->model()==model,"Original ProjectModel and Qt selection model preserved");
        require(grid->selectionBehavior()==QAbstractItemView::SelectRows &&
                grid->QTableView::selectionMode()==QAbstractItemView::ExtendedSelection &&
                grid->selectionMode()==fluent::collections::SelectionMode::Extended &&
                grid->editTriggers()==QAbstractItemView::NoEditTriggers &&
                grid->dragDropMode()==QAbstractItemView::NoDragDrop &&
                !grid->horizontalHeader()->sectionsMovable() && !grid->isSortingEnabled(),
                "Original row selection, read-only, fixed order and no drag reorder");
        require(grid->verticalScrollMode()==QAbstractItemView::ScrollPerPixel,"Native project pixel scroll preserved");
        const QStringList expected{QStringLiteral("项目名称"),QStringLiteral("状态"),QStringLiteral("建项批次"),
            QStringLiteral("截止日期"),QStringLiteral("加急"),QStringLiteral("建项批次总数")};
        for(int i=0;i<expected.size();++i){
            require(model->headerData(i,Qt::Horizontal).toString()==expected[i] &&
                    grid->horizontalHeader()->visualIndex(i)==i,"Actual original column order and labels");
            shapeText(expected[i],grid->horizontalHeader()->font());
        }
        verifyRequiredText(*grid);
        clickRow(*grid,0);clickRow(*grid,1,Qt::ControlModifier);
        require(selectedTitles(*grid).size()==2,"Actual Ctrl row selection");
        clickRow(*grid,0);clickRow(*grid,2,Qt::ShiftModifier);
        const auto chosen=selectedTitles(*grid);
        require(chosen.size()==3,"Actual Shift range selection");
        grid->setFocus();QTest::keyClick(grid,Qt::Key_C,Qt::ControlModifier);
        auto copied=QApplication::clipboard()->text().split(u'\n');copied.sort();
        require(copied==chosen,"Actual original clipboard copies exactly selected titles");
        auto* vertical=grid->verticalFluentScrollBar();
        auto* horizontal=grid->horizontalFluentScrollBar();
        require(vertical && horizontal,"Actual upstream overlay controls are present");
        dragVisibleThumb(*vertical,*grid->verticalScrollBar(),true);
        verifyTrackClick(*vertical,*grid->verticalScrollBar(),true);
        // A native pixel scroll and font reflow must not alter the selected rows
        // or the first visible model item. The original complete tests enforce
        // the precise offset, compact density and persistence constraints.
        auto& slider=control<QSlider>(*window,QStringLiteral("界面字号"));
        grid->scrollTo(model->index(220,0),QAbstractItemView::PositionAtTop);
        grid->verticalScrollBar()->setValue(grid->verticalScrollBar()->value()+2);settle();
        const int top=grid->rowAt(0),offset=grid->rowViewportPosition(top);
        require(top>=0 && offset<=0,"Actual original reading anchor established");
        slider.setValue(85);settle();
        require(grid->rowAt(0)==top && grid->rowViewportPosition(top)==offset &&
                selectedTitles(*grid)==chosen,"Real DataGrid preserves pixel anchor and selection during scale");
        slider.setValue(110);settle();verifyRequiredText(*grid);
        slider.setValue(100);settle();
        require(grid->rowAt(0)==top && grid->rowViewportPosition(top)==offset,"100 percent restores same reading anchor");
        verifyRequiredText(*grid);
        verifyWheelAndKeyboard(*grid,*vertical);
        window->resize(660,480);settle();
        require(grid->horizontalScrollBar()->maximum()>grid->horizontalScrollBar()->minimum(),"Compact list has native horizontal overflow");
        dragVisibleThumb(*horizontal,*grid->horizontalScrollBar(),false);
        verifyTrackClick(*horizontal,*grid->horizontalScrollBar(),false);
        grid->horizontalScrollBar()->setValue(grid->horizontalScrollBar()->maximum());settle();
        const auto lastRect=grid->visualRect(model->index(grid->rowAt(0),5));
        require(lastRect.right()<grid->viewport()->width() && lastRect.intersects(grid->viewport()->rect()),
                "Actual compact list can reach original final column");
        auto& search=control<QLineEdit>(*window,QStringLiteral("搜索项目"));
        search.setText(QStringLiteral("aLpHa"));QTest::qWait(280);
        require(grid->model()==model && model->rowCount()==1 &&
                model->index(0,5).data().toLongLong()==701 &&
                !vertical->isVisible(),"Actual search resets original model, count intact, empty scroll overflow removed");
        search.clear();QTest::qWait(280);
        require(model->rowCount()==700 && vertical->isVisible(),"Restoring projection restores real scrolling");
        window.reset();
        auto board=workbox::prototype::createPrototypeWindow(path,workbox::prototype::PrototypeLayout::boardFirst);
        board->show();settle();board->resize(660,480);settle();
        require(board->width()==660,"Actual board remains compact");
        for(const auto& name:{QStringLiteral("待开发列"),QStringLiteral("待交付列"),QStringLiteral("已完成列")}) {
            auto& lane=control<QListView>(*board,name);
            require(lane.isVisible() && lane.width()>=146 && lane.verticalScrollMode()==QAbstractItemView::ScrollPerPixel &&
                    lane.verticalScrollBar()->width()==16,"Original lane and fixed scroll geometry untouched");
        }
        return 0;
    } catch(const std::exception& e) {std::cerr<<"FAIL "<<e.what()<<std::endl;return 1;}
}
