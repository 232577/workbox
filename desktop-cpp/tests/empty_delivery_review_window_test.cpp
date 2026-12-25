#include "prototype_window.hpp"
#include <QApplication>
#include <QMessageBox>
#include <QPushButton>
#include <QTableView>
#include <QLabel>
#include <QSettings>
#include <QTest>
#include <QTimer>
#include <QFile>
#include <QCryptographicHash>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#ifdef _WIN32
#include <winsqlite/winsqlite3.h>
#else
#include <sqlite3.h>
#endif
using namespace workbox::prototype;
namespace fs=std::filesystem;
#define CHECK(x) do { if(!(x)) throw std::runtime_error(#x); } while(0)
QString qpath(const fs::path& path){auto s=path.u8string();return QString::fromUtf8(reinterpret_cast<const char*>(s.data()),static_cast<qsizetype>(s.size()));}
QByteArray digest(const fs::path& file){
    QFile f(qpath(file));CHECK(f.open(QIODevice::ReadOnly));
    return QCryptographicHash::hash(f.readAll(),QCryptographicHash::Sha256);
}
void changeFixtureAccount(const fs::path& file){
    sqlite3* db=nullptr;auto path=file.u8string();
    CHECK(sqlite3_open_v2(reinterpret_cast<const char*>(path.c_str()),&db,SQLITE_OPEN_READWRITE|SQLITE_OPEN_PRIVATECACHE,nullptr)==SQLITE_OK);
    const int r=sqlite3_exec(db,"INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage) VALUES('fixture-injected','new-assignment',8,'anonymous','r1','待制作')",nullptr,nullptr,nullptr);
    sqlite3_close(db);CHECK(r==SQLITE_OK);
}
int main(int argc,char** argv) try {
    QApplication app(argc,argv);app.setQuitOnLastWindowClosed(false);
    CHECK(argc==3);
    auto root=fs::u8path(argv[1]);root.make_preferred();
    CHECK(root.is_absolute()&&root.filename().string().starts_with("cpp-material-check-fixture-")&&fs::is_directory(root/"settings"));
    const QString mode=QString::fromLatin1(argv[2]); const auto source=root/"fixture.sqlite";
    QSettings::setDefaultFormat(QSettings::IniFormat);
    QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,qpath(root/"settings"));
    QSettings::setPath(QSettings::IniFormat,QSettings::SystemScope,qpath(root/"settings"));
    auto window=createPrototypeWindow(source);window->show();QApplication::processEvents();
    QTableView* list=nullptr;
    for(auto* w:window->findChildren<QTableView*>())if(w->accessibleName()==QStringLiteral("项目清单"))list=w;
    CHECK(list);
    auto* action=window->findChild<QPushButton*>("projectEmptyDeliveryReviewAction");
    CHECK(action); // RED: the ordinary C++ product has no no-file review entry.
    auto* status=window->findChild<QLabel*>("emptyDeliveryReviewStatus");
    CHECK(status);
    const auto select=[&](QString title,QString stage=QString{}){
        for(int r=0;r<list->model()->rowCount();++r)if(list->model()->index(r,0).data().toString()==title&&
          (stage.isEmpty()||list->model()->index(r,1).data().toString()==stage)){list->selectRow(r);QApplication::processEvents();return;}
        throw std::runtime_error("stable fixture row absent");
    };
    const auto reject=[&](QString title,QString expected,QString stage=QString{}){
        select(title,stage);CHECK(action->isVisible()&&action->isEnabled());
        bool unexpectedlyOffered=false;
        QTimer guard;guard.setSingleShot(true);
        QObject::connect(&guard,&QTimer::timeout,[&]{
            if(auto* box=qobject_cast<QMessageBox*>(QApplication::activeModalWidget())){
                unexpectedlyOffered=true;box->reject();
            }
        });
        guard.start(0);action->click();guard.stop();QApplication::processEvents();
        if(unexpectedlyOffered)throw std::runtime_error("refusal opened confirmation for "+title.toStdString());
        CHECK(!window->findChild<QMessageBox*>("emptyDeliveryReviewDialog"));CHECK(status->text().contains(expected));CHECK(status->text().contains(QStringLiteral("未交付")));
    };
    QByteArray before=digest(source),afterInjected;
    const auto confirm=[&](QString title,int key, bool approve, int injection=0){
        select(title,QStringLiteral("待开发"));CHECK(action->isVisible()&&action->isEnabled());
        bool ran=false,valid=false;QString caught;
        QTimer::singleShot(0,[&]{
            auto* message=qobject_cast<QMessageBox*>(QApplication::activeModalWidget());
            if(!message){caught="actual native confirmation absent";return;}
            ran=true;
            try{
                CHECK(message->objectName()=="emptyDeliveryReviewDialog");
                CHECK(message->defaultButton()==message->button(QMessageBox::Cancel));
                CHECK(message->escapeButton()==message->button(QMessageBox::Cancel));
                CHECK(message->button(QMessageBox::Yes)->text()==QStringLiteral("再次核查"));
                CHECK(message->button(QMessageBox::Cancel)->text()==QStringLiteral("取消"));
                CHECK(message->text().contains(QStringLiteral("未交付"))&&message->text().contains(QStringLiteral("只读")));
                // The test fixture deliberately injects changes; never the application.
                if(injection==1){std::ofstream out(root/"work"/"WB-7"/"new.docx",std::ios::binary);out<<"anonymous late material";out.close();}
                if(injection==2){changeFixtureAccount(source);afterInjected=digest(source);}
                valid=true;
                if(approve)message->button(QMessageBox::Yes)->click();
                else QTest::keyClick(message,static_cast<Qt::Key>(key));
            }catch(const std::exception& e){caught=QString::fromUtf8(e.what());message->reject();}
        });
        action->click();QApplication::processEvents();
        if(!caught.isEmpty())throw std::runtime_error(caught.toStdString());
        CHECK(ran&&valid);
        CHECK(status->text().contains(QStringLiteral("未交付")));
    };
    if(mode=="first"){
        const auto stable=QStringLiteral("匿名同名");
        confirm(stable,Qt::Key_Return,false);CHECK(status->text().contains(QStringLiteral("取消")));
        confirm(stable,Qt::Key_Escape,false);CHECK(status->text().contains(QStringLiteral("取消")));
        confirm(stable,0,true);CHECK(status->text().contains(QStringLiteral("观察为空")));
        select(stable,QStringLiteral("开发中"));CHECK(!status->text().contains(QStringLiteral("观察为空")));
        reject(stable,QStringLiteral("已有登记"),QStringLiteral("开发中"));
        reject(QStringLiteral("匿名丢失ZIP"),QStringLiteral("已有登记"));
        reject(QStringLiteral("匿名关联ZIP"),QStringLiteral("已有登记"));
        reject(QStringLiteral("匿名ZIP旧审批"),QStringLiteral("已有登记"));
        reject(QStringLiteral("匿名已有文件"),QStringLiteral("当前目录有文件"));
        reject(QStringLiteral("匿名无目录"),QStringLiteral("无法核对"));
        select(QStringLiteral("匿名外账号"));CHECK(action->isHidden());
        confirm(QStringLiteral("匿名晚到材料"),0,true,1);CHECK(status->text().contains(QStringLiteral("当前目录有文件")));
        CHECK(digest(source)==before);
    }else if(mode=="reopen"){
        reject(QStringLiteral("匿名晚到材料"),QStringLiteral("当前目录有文件"));
        confirm(QStringLiteral("匿名同名"),0,true);CHECK(status->text().contains(QStringLiteral("观察为空")));
        reject(QStringLiteral("匿名旧确认"),QStringLiteral("已有登记"));
        select(QStringLiteral("匿名外账号"));CHECK(action->isHidden());
        CHECK(digest(source)==before);
    }else if(mode=="old-round"){
        reject(QStringLiteral("匿名旧轮"),QStringLiteral("范围"));
        reject(QStringLiteral("匿名后继"),QStringLiteral("范围"));
        CHECK(digest(source)==before);
    }else if(mode=="assignment"){
        confirm(QStringLiteral("匿名改派"),0,true,2);
        CHECK(status->text().contains(QStringLiteral("范围")));
        CHECK(!afterInjected.isEmpty()&&digest(source)==afterInjected&&afterInjected!=before);
    }else CHECK(false);
    std::cout<<"actual ordinary no-file review: "<<mode.toStdString()<<" verified, not delivered\n";
    return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
