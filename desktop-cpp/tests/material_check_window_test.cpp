#include "prototype_window.hpp"
#include <QApplication>
#include <QDialog>
#include <QLabel>
#include <QPointer>
#include <QPushButton>
#include <QSettings>
#include <QTableView>
#include <QTableWidget>
#include <QTest>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
using namespace workbox::prototype;
namespace fs=std::filesystem;
#define CHECK(x) do{if(!(x))throw std::runtime_error(#x);}while(0)
template<class F>void until(F predicate){
    const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(8);
    while(!predicate()&&std::chrono::steady_clock::now()<deadline){QApplication::processEvents();QTest::qWait(10);}
    CHECK(predicate());
}
template<class T>T* named(QWidget& obj,const char* name){auto* w=obj.findChild<T*>(name);CHECK(w);return w;}
bool contains(QTableWidget& table,QString name,QString state){
    for(int r=0;r<table.rowCount();++r)
        if(table.item(r,0)&&table.item(r,1)&&table.item(r,0)->text()==name&&table.item(r,1)->text().contains(state))return true;
    return false;
}
int main(int argc,char** argv)try{
    QApplication app(argc,argv);app.setQuitOnLastWindowClosed(false);CHECK(argc==2);
    auto root=fs::u8path(argv[1]);root.make_preferred();
    CHECK(root.is_absolute()&&root.filename().string().starts_with("cpp-material-check-fixture-")&&fs::is_directory(root/"settings"));
    const auto x=(root/"settings").u8string();
    const auto settings=QString::fromUtf8(reinterpret_cast<const char*>(x.data()),static_cast<qsizetype>(x.size()));
    QSettings::setDefaultFormat(QSettings::IniFormat);
    QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,settings);
    QSettings::setPath(QSettings::IniFormat,QSettings::SystemScope,settings);
    auto window=createPrototypeWindow(root/"fixture.sqlite");window->show();
    QTableView* list=nullptr;
    for(auto* item:window->findChildren<QTableView*>())if(item->accessibleName()==QStringLiteral("项目清单"))list=item;
    CHECK(list);
    auto* action=window->findChild<QPushButton*>("projectMaterialCheckAction");
    CHECK(action); // RED: current FL01 registered metadata has no FL05 ordinary entry
    const auto select=[&](QString title,QString status=QString{}){
        for(int r=0;r<list->model()->rowCount();++r)if(list->model()->index(r,0).data().toString()==title&&
            (status.isEmpty()||list->model()->index(r,1).data().toString()==status)){
            list->selectRow(r);return;
        }
        throw std::runtime_error("anonymous stable project not visible");
    };
    const auto open=[&](QString title,QString status=QString{}){
        select(title,status);until([&]{return action->isVisible()&&action->isEnabled();});
        QTest::mouseClick(action,Qt::LeftButton);
        QPointer<QDialog> dialog=window->findChild<QDialog*>("projectMaterialCheckDialog");
        CHECK(dialog&&dialog->isVisible());return dialog;
    };
    const auto check=[&](QDialog* dialog,QString status){
        auto* button=named<QPushButton>(*dialog,"materialCheckRefresh");
        QTest::mouseClick(button,Qt::LeftButton);
        until([&]{return button->isEnabled();});
        CHECK(named<QLabel>(*dialog,"materialCheckStatus")->text().contains(status));
    };
    const auto close=[&](QPointer<QDialog> dialog){
        QTest::mouseClick(named<QPushButton>(*dialog,"materialCheckClose"),Qt::LeftButton);
        until([&]{return dialog.isNull();});
    };
    auto d=open(QStringLiteral("匿名材料甲"),QStringLiteral("待开发"));check(d,QStringLiteral("材料不齐"));
    auto* files=named<QTableWidget>(*d,"materialCheckFiles");
    auto* rules=named<QTableWidget>(*d,"materialCheckRules");
    CHECK(rules->rowCount()==2&&rules->item(0,2)->text()=="1"&&rules->item(0,3)->text()=="1");
    CHECK(contains(*files,QStringLiteral("说明书.docx"),QStringLiteral("已登记")));
    CHECK(contains(*files,QStringLiteral("说明书.pdf"),QStringLiteral("未登记")));
    CHECK(contains(*files,QStringLiteral("缺失说明书.docx"),QStringLiteral("缺失")));
    CHECK(contains(*files,QStringLiteral("旧说明书.docx"),QStringLiteral("历史")));
    CHECK(contains(*files,QStringLiteral("材料归档.zip"),QStringLiteral("归档")));
    close(d);
    d=open(QStringLiteral("匿名材料甲"),QStringLiteral("开发中"));check(d,QStringLiteral("未配置规则"));
    CHECK(named<QTableWidget>(*d,"materialCheckRules")->rowCount()==0);close(d);
    d=open(QStringLiteral("匿名归属冲突"));check(d,QStringLiteral("归属待确认"));
    auto* ambiguousRules=named<QTableWidget>(*d,"materialCheckRules");
    CHECK(ambiguousRules->rowCount()==2&&ambiguousRules->item(0,2)->text()=="0"&&ambiguousRules->item(1,2)->text()=="0");close(d);
    d=open(QStringLiteral("匿名目录缺失"));check(d,QStringLiteral("读取不完整"));close(d);
    d=open(QStringLiteral("匿名损坏规则"));check(d,QStringLiteral("规则"));CHECK(!named<QLabel>(*d,"materialCheckStatus")->text().contains(QStringLiteral("已收齐")));close(d);
    d=open(QStringLiteral("匿名可收齐"));check(d,QStringLiteral("已按名称规则收齐"));close(d);
    d=open(QStringLiteral("匿名路径异常"));check(d,QStringLiteral("读取不完整"));
    auto* anomalous=named<QTableWidget>(*d,"materialCheckFiles");
    CHECK(contains(*anomalous,QStringLiteral("异常链接.docx"),QStringLiteral("待核查")));
#ifndef _WIN32
    CHECK(contains(*anomalous,QStringLiteral("符号链接.docx"),QStringLiteral("待核查")));
#endif
    close(d);
    d=open(QStringLiteral("匿名复杂子目录"));check(d,QStringLiteral("读取不完整"));
    CHECK(contains(*named<QTableWidget>(*d,"materialCheckFiles"),QStringLiteral("nested"),QStringLiteral("待核查")));close(d);
    d=open(QStringLiteral("匿名材料甲"),QStringLiteral("待开发"));
    QTest::mouseClick(named<QPushButton>(*d,"materialCheckRefresh"),Qt::LeftButton);
    QTest::mouseClick(named<QPushButton>(*d,"materialCheckClose"),Qt::LeftButton);
    until([&]{return d.isNull();});
    // Current account-bound record is not this anonymous local authority.
    select(QStringLiteral("匿名外账号"));CHECK(action->isHidden());
    window.reset();
    std::cout<<"actual ordinary Qt material check verified\n";return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
