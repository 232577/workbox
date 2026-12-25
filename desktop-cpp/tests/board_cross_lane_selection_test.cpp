#include "prototype_window.hpp"
#include <QApplication>
#include <QClipboard>
#include <QComboBox>
#include <QItemSelectionModel>
#include <QLineEdit>
#include <QListView>
#include <QScrollBar>
#include <QSettings>
#include <QTableView>
#include <QTest>
#include <QToolButton>
#include <algorithm>
#include <chrono>
#include <filesystem>
#include <iostream>
#include <stdexcept>
using namespace workbox::prototype;
namespace fs=std::filesystem;
#define CHECK(x) do{if(!(x))throw std::runtime_error(#x);}while(0)
template<class Predicate>void until(Predicate predicate){
    const auto end=std::chrono::steady_clock::now()+std::chrono::seconds(4);
    while(!predicate()&&std::chrono::steady_clock::now()<end){QApplication::processEvents();QTest::qWait(5);}
    CHECK(predicate());
}
template<class T>T& control(QWidget& window,const QString& name){
    for(auto* item:window.findChildren<T*>())if(item->accessibleName()==name)return *item;
    throw std::runtime_error("ordinary control not found");
}
QModelIndex card(QListView& lane,const QString& title){
    for(int row=0;row<lane.model()->rowCount();++row){
        auto index=lane.model()->index(row,0);
        if((index.flags()&Qt::ItemIsSelectable)&&index.data().toString()==title)return index;
    }
    throw std::runtime_error("actual project row not found");
}
void click(QListView& lane,QModelIndex row,Qt::KeyboardModifiers modifiers=Qt::NoModifier){
    lane.scrollTo(row);QTest::qWait(30);
    const auto rect=lane.visualRect(row);CHECK(rect.isValid());
    QTest::mouseClick(lane.viewport(),Qt::LeftButton,modifiers,rect.center());
}
QStringList selectedNames(QTableView& table){
    QStringList values;for(const auto& row:table.selectionModel()->selectedRows())values.append(row.data().toString());
    values.sort();return values;
}
QStringList visibleNames(QTableView& table){
    QStringList values;for(int row=0;row<table.model()->rowCount();++row)values.append(table.model()->index(row,0).data().toString());
    values.sort();return values;
}
QStringList clipboardNames(){auto values=QApplication::clipboard()->text().split(u'\n');values.sort();return values;}
int main(int argc,char** argv)try{
    QApplication app(argc,argv);app.setQuitOnLastWindowClosed(false);CHECK(argc==2);
    auto root=fs::u8path(argv[1]);root.make_preferred();
    CHECK(root.is_absolute()&&root.filename().string().starts_with("cpp-board-selection-fixture-")&&fs::is_directory(root/"settings"));
    const auto settingPath=(root/"settings").u8string();
    const auto settings=QString::fromUtf8(reinterpret_cast<const char*>(settingPath.data()),static_cast<qsizetype>(settingPath.size()));
    QSettings::setDefaultFormat(QSettings::IniFormat);
    QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,settings);
    QSettings::setPath(QSettings::IniFormat,QSettings::SystemScope,settings);
    auto scope=[](std::uint64_t generation){
        SiteBoardScopeTrial value{"fixture-select-a",true,{"task-1","task-2","task-3","task-4"},generation};
        for(int n=10;n<90;++n)value.taskIds.push_back("task-"+std::to_string(n));
        return value;
    };
    auto window=createSiteBoardScopeTrialWindow(root/"fixture.sqlite",scope(1));
    window->resize(1060,580);window->show();QTest::qWait(100);
    auto& pending=control<QListView>(*window,QStringLiteral("待开发列"));
    auto& ready=control<QListView>(*window,QStringLiteral("待交付列"));
    auto& done=control<QListView>(*window,QStringLiteral("已完成列"));
    auto& table=control<QTableView>(*window,QStringLiteral("项目清单"));
    auto& search=control<QLineEdit>(*window,QStringLiteral("搜索项目"));
    auto& view=control<QComboBox>(*window,QStringLiteral("项目视图"));
    CHECK(table.model()->rowCount()==84);
    const auto expected=visibleNames(table);
    CHECK(expected.count(QStringLiteral("匿名同名材料"))==2&&!expected.contains(QStringLiteral("外账号材料")));
    auto first=card(pending,QStringLiteral("匿名甲材料"));click(pending,first);
    until([&]{return done.verticalScrollBar()->maximum()>0;});
    done.verticalScrollBar()->setValue(done.verticalScrollBar()->maximum()/2);
    const int position=done.verticalScrollBar()->value();CHECK(position>0);
    QTest::keyClick(&pending,Qt::Key_A,Qt::ControlModifier);
    CHECK(selectedNames(table)==expected); // RED: old QListView selects only its own lane
    CHECK(done.verticalScrollBar()->value()==position);
    for(auto* lane:{&pending,&ready,&done})for(const auto& row:lane->selectionModel()->selectedIndexes())
        CHECK(row.flags()&Qt::ItemIsSelectable); // never a batch heading
    QTest::keyClick(&pending,Qt::Key_C,Qt::ControlModifier);
    CHECK(clipboardNames()==expected&&selectedNames(table)==expected);
    for(int row=0;row<table.model()->rowCount();++row){
        const auto name=table.model()->index(row,0).data().toString();
        const auto state=table.model()->index(row,1).data().toString();
        if(name==QStringLiteral("匿名甲材料"))CHECK(state==QStringLiteral("待开发"));
        if(name==QStringLiteral("匿名乙材料"))CHECK(state==QStringLiteral("开发中"));
    }
    click(ready,card(ready,QStringLiteral("匿名同名材料")),Qt::ControlModifier);
    CHECK(table.selectionModel()->selectedRows().size()==83&&selectedNames(table).count(QStringLiteral("匿名同名材料"))==1);
    for(const auto& row:table.selectionModel()->selectedRows())
        if(row.data().toString()==QStringLiteral("匿名同名材料"))
            CHECK(row.siblingAtColumn(1).data().toString()==QStringLiteral("已交付"));
    QTest::keyClick(&ready,Qt::Key_A,Qt::ControlModifier);CHECK(selectedNames(table)==expected);
    search.setText(QStringLiteral("匿名甲"));
    QApplication::clipboard()->setText(QStringLiteral("保留"));
    QTest::keyClick(&pending,Qt::Key_C,Qt::ControlModifier);
    CHECK(QApplication::clipboard()->text()==QStringLiteral("保留")); // no old-scope copy during debounce
    until([&]{return table.model()->rowCount()==1;});
    QTest::keyClick(&pending,Qt::Key_A,Qt::ControlModifier);
    CHECK(selectedNames(table)==QStringList{QStringLiteral("匿名甲材料")});
    search.clear();until([&]{return table.model()->rowCount()==84;});
    first=card(pending,QStringLiteral("匿名甲材料"));click(pending,first);
    QTest::mouseDClick(pending.viewport(),Qt::LeftButton,Qt::NoModifier,pending.visualRect(first).center());
    auto* details=window->findChild<QWidget*>("projectDetailsPane");CHECK(details&&details->isVisible());
    QTest::keyClick(&pending,Qt::Key_A,Qt::ControlModifier);
    CHECK(selectedNames(table)==(QStringList{QStringLiteral("匿名乙材料"),QStringLiteral("匿名甲材料")}));
    auto* close=window->findChild<QToolButton*>("closeProjectDetails");CHECK(close);
    QTest::mouseClick(close,Qt::LeftButton);CHECK(details->isHidden());
    QModelIndex leading;
    for(int i=0;i<pending.model()->rowCount();++i){const auto index=pending.model()->index(i,0);
        if(index.flags()&Qt::ItemIsSelectable){leading=index;break;}}
    CHECK(leading.isValid());click(pending,leading);
    QTest::keyClick(&pending,Qt::Key_Down,Qt::ShiftModifier);
    CHECK(table.selectionModel()->selectedRows().size()==2);
    QTest::keyClick(&pending,Qt::Key_A,Qt::ControlModifier);CHECK(selectedNames(table)==expected);
    CHECK(refreshSiteBoardScopeTrialWindow(*window,{"fixture-select-b",true,{"task-5"},2}));
    CHECK(table.model()->rowCount()==1&&table.selectionModel()->selectedRows().isEmpty());
    click(pending,card(pending,QStringLiteral("外账号材料")));
    QTest::keyClick(&pending,Qt::Key_A,Qt::ControlModifier);
    QTest::keyClick(&pending,Qt::Key_C,Qt::ControlModifier);
    CHECK(clipboardNames()==QStringList{QStringLiteral("外账号材料")});
    CHECK(refreshSiteBoardScopeTrialWindow(*window,{"",false,{},3}));
    CHECK(table.model()->rowCount()==0&&table.selectionModel()->selectedRows().isEmpty());
    CHECK(refreshSiteBoardScopeTrialWindow(*window,scope(4)));
    view.setCurrentIndex(0);QTest::qWait(30);table.setFocus();
    QTest::keyClick(&table,Qt::Key_A,Qt::ControlModifier);CHECK(selectedNames(table)==expected);
    QTest::keyClick(&table,Qt::Key_C,Qt::ControlModifier);CHECK(clipboardNames()==expected);
    search.setText(QStringLiteral("普通文本"));search.setFocus();QTest::keyClick(&search,Qt::Key_A,Qt::ControlModifier);
    CHECK(search.selectedText()==QStringLiteral("普通文本"));
    window.reset();
    std::cout<<"actual ordinary Qt board cross-lane selection verified\n";
    return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
