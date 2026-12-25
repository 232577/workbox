#include "prototype_window.hpp"
#include <QApplication>
#include <QComboBox>
#include <QDialogButtonBox>
#include <QFileDialog>
#include <QItemSelectionModel>
#include <QLabel>
#include <QLineEdit>
#include <QPointer>
#include <QPushButton>
#include <QSettings>
#include <QTableWidget>
#include <QTest>
#include <chrono>
#include <filesystem>
#include <iostream>
#include <stdexcept>
using namespace workbox::prototype;
namespace fs=std::filesystem;
#define CHECK(x) do{if(!(x))throw std::runtime_error(#x);}while(0)
template<class Check>void until(Check check){
    const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(5);
    while(!check()&&std::chrono::steady_clock::now()<deadline){QApplication::processEvents();QTest::qWait(5);}
    CHECK(check());
}
int main(int argc,char** argv)try{
    QApplication app(argc,argv);app.setQuitOnLastWindowClosed(false);CHECK(argc==2);
    auto root=fs::u8path(argv[1]);root.make_preferred();
    CHECK(root.is_absolute()&&root.filename().string().starts_with("cpp-project-export-fixture-")&&
          fs::is_directory(root/"settings")&&fs::is_directory(root/"exports"));
    const auto settingsDir=QString::fromStdWString((root/"settings").wstring());
    QSettings::setDefaultFormat(QSettings::IniFormat);
    QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,settingsDir);
    QSettings::setPath(QSettings::IniFormat,QSettings::SystemScope,settingsDir);
    const auto source=root/"fixture.sqlite";
    auto closed=createPrototypeWindow(source);closed->show();
    CHECK(closed->findChild<QPushButton*>("projectTableExportAction")->isHidden());closed.reset();
    const auto scope=[](std::uint64_t generation){return SiteBoardScopeTrial{
        "fixture-export-a",true,{"task-1","task-long","task-6","task-7","task-9"},generation};};
    auto window=createSiteBoardScopeTrialWindow(source,scope(1));window->show();
    QComboBox* layout=nullptr;
    for(auto* selector:window->findChildren<QComboBox*>())
        if(selector->accessibleName()==QStringLiteral("项目视图"))layout=selector;
    CHECK(layout);layout->setCurrentIndex(0); // Actual selected-project table entry belongs to the ordinary list.
    auto* action=window->findChild<QPushButton*>("projectTableExportAction");CHECK(action);
    QTableView* list=nullptr;
    for(auto* view:window->findChildren<QTableView*>())if(view->accessibleName()==QStringLiteral("项目清单"))list=view;
    CHECK(list&&action->isHidden());
    auto select=[&]{
        list->clearSelection();
        for(int row=0;row<list->model()->rowCount();++row)
            if(list->model()->index(row,0).data().toString()==QStringLiteral("匿名同名项目"))
                list->selectionModel()->select(list->model()->index(row,0),QItemSelectionModel::Select|QItemSelectionModel::Rows);
        CHECK(list->selectionModel()->selectedRows().size()==2);
        until([&]{return action->isVisible();});
    };
    auto preview=[&]{
        QTest::mouseClick(action,Qt::LeftButton);
        QPointer<QDialog> dialog=window->findChild<QDialog*>("projectTableExportDialog");
        CHECK(dialog&&dialog->isVisible());
        auto* grid=dialog->findChild<QTableWidget*>("projectExportTable");
        CHECK(grid&&grid->rowCount()==2&&grid->columnCount()==10&&
              grid->item(0,9)->text()=="9007199254740993"&&grid->item(1,9)->text()=="1");
        return dialog;
    };
    auto picker=[&](QDialog* dialog){
        auto* save=dialog->findChild<QPushButton*>("projectExportSave");CHECK(save&&save->isEnabled());
        QTest::mouseClick(save,Qt::LeftButton);
        QPointer<QFileDialog> file=dialog->findChild<QFileDialog*>("projectExportFileDialog");CHECK(file&&file->isVisible());
        return file;
    };
    auto saveAs=[&](QPointer<QFileDialog> file,const fs::path& target){
        auto* edit=file->findChild<QLineEdit*>("fileNameEdit");
        auto* box=file->findChild<QDialogButtonBox*>("buttonBox");CHECK(edit&&box);
        auto* save=box->button(QDialogButtonBox::Save);CHECK(save);
        edit->setText(QString::fromStdWString(target.wstring()));
        until([&]{return save->isEnabled();});QTest::mouseClick(save,Qt::LeftButton);
        until([&]{return file.isNull();});
    };
    select();auto dialog=preview();auto file=picker(dialog);
    auto* cancel=file->findChild<QDialogButtonBox*>("buttonBox")->button(QDialogButtonBox::Cancel);CHECK(cancel);
    QTest::mouseClick(cancel,Qt::LeftButton);until([&]{return file.isNull();});
    CHECK(!fs::exists(root/"exports"/"selected.xlsx"));
    saveAs(picker(dialog),root/"exports"/"existing.xlsx");
    CHECK(dialog->findChild<QLabel*>("projectExportMessage")->text().contains(QStringLiteral("不会覆盖")));
    file=picker(dialog);
    CHECK(refreshSiteBoardScopeTrialWindow(*window,{"fixture-export-b",true,{"task-3"},2}));
    until([&]{return file.isNull()&&dialog.isNull();});
    CHECK(!fs::exists(root/"exports"/"selected.xlsx"));
    CHECK(refreshSiteBoardScopeTrialWindow(*window,scope(3)));select();dialog=preview();
    saveAs(picker(dialog),root/"exports"/"selected.xlsx");
    CHECK(dialog->findChild<QLabel*>("projectExportMessage")->text().startsWith(QStringLiteral("已导出 2 个项目")));
    CHECK(fs::exists(root/"exports"/"selected.xlsx"));
    dialog->reject();until([&]{return dialog.isNull();});
    std::cout<<"actual ordinary Qt selected XLSX published once\n";
    return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
