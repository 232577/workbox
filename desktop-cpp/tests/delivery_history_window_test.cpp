#include "prototype_window.hpp"
#include <QApplication>
#include <QComboBox>
#include <QDateEdit>
#include <QDateTime>
#include <QDialog>
#include <QDialogButtonBox>
#include <QElapsedTimer>
#include <QFrame>
#include <QLabel>
#include <QListView>
#include <QPointer>
#include <QPushButton>
#include <QSettings>
#include <QTableView>
#include <QTableWidget>
#include <QTemporaryDir>
#include <QTest>
#include <QStringList>
#include <utility>
#include <iostream>
#include <stdexcept>
using namespace workbox::prototype;
namespace {
#define CHECK(x) do{if(!(x))throw std::runtime_error(#x);}while(0)
template<class F>void until(F condition){
    QElapsedTimer timer;timer.start();
    while(!condition()&&timer.elapsed()<3000)QTest::qWait(10);
    CHECK(condition());
}
template<class T>T* named(QWidget& w,const char* name){
    auto* widget=w.findChild<T*>(QString::fromLatin1(name));CHECK(widget);return widget;
}
QPointer<QDialog> showHistory(QWidget& window,QTableView& table,int row){
    table.selectRow(row);
    auto* button=named<QPushButton>(window,"projectDeliveryHistoryAction");
    CHECK(button->isVisible()&&button->isEnabled());QTest::mouseClick(button,Qt::LeftButton);
    auto* dialog=named<QDialog>(window,"projectDeliveryHistoryDialog");
    CHECK(dialog->isVisible());return QPointer<QDialog>(dialog);
}
QStringList ids(QDialog& dialog){
    auto* events=named<QTableWidget>(dialog,"projectDeliveryHistoryTable");QStringList out;
    for(int i=0;i<events->rowCount();++i){CHECK(events->item(i,0));out<<events->item(i,0)->text();}
    return out;
}
int rowNamed(QTableView& table,const QString& name,int after=-1){
    for(int row=after+1;row<table.model()->rowCount();++row)
        if(table.model()->index(row,0).data().toString()==name)return row;
    throw std::runtime_error("anonymous project missing");
}
void closeHistory(QPointer<QDialog> dialog){
    auto* close=named<QDialogButtonBox>(*dialog,"projectDeliveryHistoryButtons")->button(QDialogButtonBox::Close);
    CHECK(close);QTest::mouseClick(close,Qt::LeftButton);until([&]{return dialog.isNull();});
}
}
int main(int argc,char** argv) try{
    QApplication app(argc,argv);CHECK(app.arguments().size()==4);
    QTemporaryDir settings;CHECK(settings.isValid());
    QSettings::setDefaultFormat(QSettings::IniFormat);
    QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,settings.path());
    QSettings::setPath(QSettings::IniFormat,QSettings::SystemScope,settings.path());
    QCoreApplication::setOrganizationName("WorkBoxHistoryFixture");
    QCoreApplication::setApplicationName("WorkBoxHistoryFixture");
    auto makeWindow=[&](int variant){
        auto w=createPrototypeWindow(std::filesystem::path(app.arguments()[variant].toStdWString()),PrototypeLayout::projectList);
        w->resize(1100,750);w->show();return w;
    };
    auto window=makeWindow(1);
    auto* table=window->findChild<QTableView*>();CHECK(table&&table->isVisible());
    int mainRow=rowNamed(*table,QStringLiteral("同名项目"));
    int otherRow=rowNamed(*table,QStringLiteral("同名项目"),mainRow);
    auto dialog=showHistory(*window,*table,mainRow);
    if(ids(*dialog)==QStringList{"105"}){closeHistory(dialog);std::swap(mainRow,otherRow);dialog=showHistory(*window,*table,mainRow);}
    CHECK(ids(*dialog)==QStringList({"103","102","101","104"}));
    auto* events=named<QTableWidget>(*dialog,"projectDeliveryHistoryTable");
    CHECK(events->item(0,5)->text().contains(QStringLiteral("已恢复"))&&
          events->item(1,5)->text().contains(QStringLiteral("已撤销"))&&
          events->item(0,6)->text().contains(QStringLiteral("未记录")));
    auto* range=named<QComboBox>(*dialog,"projectDeliveryHistoryRange");
    auto* date=named<QDateEdit>(*dialog,"projectDeliveryHistoryDate");
    range->setCurrentIndex(1);
    const auto today=QDateTime::currentDateTimeUtc().toOffsetFromUtc(8*3600).date();
    const auto expectedToday=today==QDate(2026,12,24)?QStringList({"103","102"}):
        today==QDate(2026,12,23)?QStringList{"101"}:QStringList{};
    CHECK(ids(*dialog)==expectedToday);
    range->setCurrentIndex(2);date->setDate(QDate(2026,12,24));
    CHECK(ids(*dialog)==QStringList({"103","102"}));
    date->setDate(QDate(2026,12,25));
    CHECK(ids(*dialog).empty()&&named<QLabel>(*dialog,"projectDeliveryHistoryStatus")->text().contains(QStringLiteral("暂无")));
    closeHistory(dialog);
    dialog=showHistory(*window,*table,otherRow);CHECK(ids(*dialog)==QStringList{"105"});closeHistory(dialog);
    dialog=showHistory(*window,*table,rowNamed(*table,QStringLiteral("无历史")));
    CHECK(ids(*dialog).empty()&&named<QLabel>(*dialog,"projectDeliveryHistoryStatus")->text().contains(QStringLiteral("暂无")));closeHistory(dialog);
    table->selectRow(rowNamed(*table,QStringLiteral("原站绑定")));
    CHECK(!named<QPushButton>(*window,"projectDeliveryHistoryAction")->isVisible());
    dialog=showHistory(*window,*table,mainRow);CHECK(ids(*dialog).size()==4);
    const workbox::original_site::Account actor{QStringLiteral("fixture-other"),QStringLiteral("匿名"),workbox::original_site::Role::material,1};
    CHECK(selectNativeSiteBoardAccount(*window,1,actor));until([&]{return dialog.isNull();});
    CHECK(!named<QPushButton>(*window,"projectDeliveryHistoryAction")->isVisible());
    CHECK(revokeNativeSiteBoardAccount(*window));
    CHECK(!named<QPushButton>(*window,"projectDeliveryHistoryAction")->isVisible());window.reset();
    // The shipping main uses boardFirst. Open the actual existing card,
    // not a separate imitation board or direct history-controller invocation.
    {
        auto board=createPrototypeWindow(std::filesystem::path(app.arguments()[1].toStdWString()),PrototypeLayout::boardFirst);
        board->resize(1250,800);board->show();
        QListView* lane=nullptr;QModelIndex match;
        for(auto* frame:board->findChildren<QFrame*>("workspaceBoardLane")){
            auto* view=frame->findChild<QListView*>();CHECK(view);
            for(int row=0;row<view->model()->rowCount();++row){
                const auto index=view->model()->index(row,0);
                if((index.flags()&Qt::ItemIsSelectable)&&index.data().toString()==QStringLiteral("同名项目")){
                    lane=view;match=index;break;
                }
            }
            if(lane)break;
        }
        CHECK(lane&&match.isValid());lane->scrollTo(match);QTest::qWait(20);
        const auto rect=lane->visualRect(match);CHECK(rect.isValid());
        QTest::mouseDClick(lane->viewport(),Qt::LeftButton,Qt::NoModifier,rect.center());
        auto* button=named<QPushButton>(*board,"projectDeliveryHistoryAction");
        until([&]{return button->isVisible()&&button->isEnabled();});
        QTest::mouseClick(button,Qt::LeftButton);
        QPointer<QDialog> shown=named<QDialog>(*board,"projectDeliveryHistoryDialog");
        const auto actual=ids(*shown);
        CHECK(actual==QStringList({"103","102","101","104"})||actual==QStringList{"105"});
        closeHistory(shown);
    }
    for(int variant:{2,3}){
        auto view=makeWindow(variant);auto* list=view->findChild<QTableView*>();CHECK(list);
        auto local=showHistory(*view,*list,rowNamed(*list,QStringLiteral("同名项目")));
        if(variant==2){
            CHECK(!ids(*local).empty());
            auto* rows=named<QTableWidget>(*local,"projectDeliveryHistoryTable");
            for(int i=0;i<rows->rowCount();++i)CHECK(rows->item(i,5)->text().contains(QStringLiteral("未知")));
        }else CHECK(ids(*local).empty()&&named<QLabel>(*local,"projectDeliveryHistoryStatus")->text().contains(QStringLiteral("无法")));
        closeHistory(local);
    }
    std::cout<<"actual ordinary Qt delivery history passed\n";return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
