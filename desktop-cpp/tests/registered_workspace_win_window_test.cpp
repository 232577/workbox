#include "registered_workspace_win.hpp"
#include "prototype_window.hpp"
#include <QApplication>
#include <QDialog>
#include <QFileDialog>
#include <QLineEdit>
#include <QListView>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QTableView>
#include <QTest>
#include <QTimer>
#include <iostream>
#include <stdexcept>

using namespace workbox::prototype;
namespace {void check(bool yes,const char* what){if(!yes)throw std::runtime_error(what);}}
int main(int argc,char** argv) try {
    QApplication app(argc,argv);
    check(argc==3,"expected independently pinned real Windows registration");
    const auto options=QCoreApplication::arguments();
    const auto record=options[1],pin=options[2];
    auto ui=RegisteredWorkspaceWinUi::prepare();
    check(static_cast<bool>(ui),"private QA chooser settings could not be admitted");
    bool dismissed=false;QTimer poll;
    QObject::connect(&poll,&QTimer::timeout,[&]{
        for(auto* widget:QApplication::topLevelWidgets())
            if(auto* dialog=qobject_cast<QFileDialog*>(widget);dialog&&dialog->isVisible()){
                dismissed=true;dialog->reject();
            }
    });
    poll.start(20);
    check(ui->chooseManifest().isEmpty()&&dismissed,"actual Qt picker cancel did not return empty");
    poll.stop();
    auto [result,owner]=RegisteredWorkspaceWin::open(record,pin);
    check(result==RegisteredWorkspaceWin::Result::ready&&owner,"actual Windows registered owner refused fixture");
    auto window=createRegisteredWinReadOnlyWorkspaceWindow(*owner,PrototypeLayout::boardFirst);
    window->show();QTest::qWait(120);
    auto* table=window->findChild<QTableView*>();
    check(table&&table->model()&&table->model()->rowCount()==5,"actual registered full project table missing rows");
    QListView* lane=nullptr;QModelIndex selected;
    for(auto* candidate:window->findChildren<QListView*>()){
        if(!candidate->isVisible()||!candidate->model())continue;
        for(int row=0;row<candidate->model()->rowCount();++row){
            const auto index=candidate->model()->index(row,0);
            if(index.flags().testFlag(Qt::ItemIsSelectable)&&
               index.data().toString().contains(QStringLiteral("匿名测试_Alpha"))){
                lane=candidate;selected=index;
            }
        }
    }
    check(lane&&selected.isValid(),"actual board lacks selected original project");
    lane->scrollTo(selected);QTest::qWait(30);
    check(!lane->visualRect(selected).isEmpty(),"actual project not in viewport");
    QTest::mouseClick(lane->viewport(),Qt::LeftButton,Qt::NoModifier,lane->visualRect(selected).center());
    QTest::qWait(30);
    const auto rows=table->selectionModel()->selectedRows();
    check(rows.size()==1&&table->model()->index(rows.front().row(),0).data()==QStringLiteral("匿名测试_Alpha")&&
          table->model()->index(rows.front().row(),1).data()==QStringLiteral("待开发"),"original board selection mapping changed");
    const auto apply=window->findChild<QPushButton*>("applyProjectStatus");
    check(apply&&!apply->isEnabled(),"registered read-only status write permitted");
    QPushButton* archive=nullptr;
    for(auto* p:window->findChildren<QPushButton*>())
        if(p->accessibleName()==QStringLiteral("归档或恢复所选项目"))archive=p;
    check(archive&&!archive->isEnabled(),"registered archive permitted");
    auto* detail=window->findChild<QPushButton*>("projectDetailsAction");
    check(detail,"actual detail action missing");
    bool readonly=false;
    QTimer::singleShot(100,[&]{
        for(auto* widget:QApplication::topLevelWidgets()){
            auto* dialog=qobject_cast<QDialog*>(widget);
            if(!dialog||dialog->windowTitle()!=QStringLiteral("备注与截止日期"))continue;
            auto* notes=dialog->findChild<QPlainTextEdit*>("projectDetailsNotes");
            auto* due=dialog->findChild<QLineEdit*>("projectDetailsDueDate");
            readonly=notes&&notes->isReadOnly()&&notes->toPlainText()==QStringLiteral("review note")&&
                due&&due->isReadOnly()&&due->text()==QStringLiteral("2026-12-20")&&
                !dialog->findChild<QPushButton*>("projectDetailsSave");
            dialog->reject();
        }
    });
    detail->click();
    check(readonly,"actual note/date read-only contract changed");
    check(!window->findChild<QPushButton*>("trialDeliveryAction")&&
          !window->findChild<QPushButton*>("trialSupplementalAction"),"registered owner exposed delivery commands");
    window->close();window.reset();owner.reset();
    std::cout<<"PASS actual Windows registered native Qt board rows, selection/details, read-only controls, chooser cancel\n";
    return 0;
} catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
