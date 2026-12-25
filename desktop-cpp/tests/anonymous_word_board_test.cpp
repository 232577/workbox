#define NOMINMAX
#include <windows.h>
#include <winsqlite/winsqlite3.h>
#include "anonymous_word_board.hpp"
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
#include "fluent_workspace_bootstrap.hpp"
#endif
#include "prototype_window.hpp"
#include <QFileDialog>
#include <QDialogButtonBox>
#include <QToolButton>
#include <QApplication>
#include <QAbstractItemModel>
#include <QDialog>
#include <QPlainTextEdit>
#include <QTableView>
#include <fstream>
#include <iterator>
#include <QDragEnterEvent>
#include <QDragMoveEvent>
#include <QDropEvent>
#include <QElapsedTimer>
#include <QFrame>
#include <QLabel>
#include <QLineEdit>
#include <QListView>
#include <QListWidget>
#include <QMimeData>
#include <QPushButton>
#include <QSemaphore>
#include <QSettings>
#include <QTest>
#include <QTimer>
#include <QTreeWidget>
#include <QUrl>
#include <algorithm>
#include <atomic>
#include <filesystem>
#include <iostream>
#include <memory>
#include <stdexcept>

using namespace workbox::prototype;
using P=AnonymousDropPhase;
namespace fs=std::filesystem;
#define CHECK(x) do{if(!(x))throw std::runtime_error(#x);}while(0)
static std::atomic_bool holdCopy=false,enteredCopy=false,loseReadback=false;
static QSemaphore resumeCopy;
static QSemaphore resumeSnapshot;
static std::atomic_bool holdSnapshot=false,enteredSnapshot=false,denyReloadQuery=false;
static std::atomic_int snapshotCalls=0,conflictMode=0,conflictApplied=0;
// GUI-thread only: delay the *actual* completed worker's GUI receipt.
static std::int64_t holdGuiProject=0;
static QPointer<QWidget> heldGuiContext;
static std::function<void()> heldGuiReceipt;
static bool holdRecoveryGui=false;
static QPointer<QObject> heldRecoveryContext;
static std::function<void()> heldRecoveryGui;
namespace workbox::prototype {
bool ordinaryStageTestFalseRenameReceipt() noexcept{return false;}
bool anonymousQtDropTestLoseReadback() noexcept{return loseReadback.exchange(false);}
bool anonymousWordBoardTestBreakReloadQuery() noexcept{return denyReloadQuery.exchange(false);}
bool anonymousWordBoardTestHoldGuiReceipt(std::int64_t project,QWidget* context,std::function<void()> deliver){
    if(project!=holdGuiProject)return false;
    CHECK(!heldGuiReceipt&&context);
    holdGuiProject=0;heldGuiContext=context;heldGuiReceipt=std::move(deliver);return true;
}
bool anonymousWordBoardTestHoldRecoveryGui(QObject* context,std::function<void()> deliver){
    if(!holdRecoveryGui)return false;
    CHECK(!heldRecoveryGui&&context);
    holdRecoveryGui=false;heldRecoveryContext=context;heldRecoveryGui=std::move(deliver);return true;
}
void anonymousWordBoardTestSnapshotRead(std::stop_token) noexcept{
    ++snapshotCalls;
    if(holdSnapshot.exchange(false)){
        enteredSnapshot=true;
        // Real private SQLite copy already exists. Intentionally hold even
        // when stopped to prove scope refresh is coalesced, and close is not join.
        (void)resumeSnapshot.tryAcquire(1,40000);
    }
}
void anonymousWordBoardTestBeforeSnapshot(std::int64_t project) noexcept{
    const auto mode=conflictMode.exchange(0);
    if(!mode)return;
    if(project!=7){conflictApplied=-1;return;}
    sqlite3* db=nullptr;
    if(sqlite3_open_v2("fixture.sqlite",&db,SQLITE_OPEN_READWRITE|SQLITE_OPEN_PRIVATECACHE,nullptr)!=SQLITE_OK){
        if(db)sqlite3_close(db);conflictApplied=-1;return;
    }
    // Real same-name, same-size corrupted registry facts, after the actual
    // held target bytes/identity have been checked. ID fault intentionally
    // disables the fixture's FK guard on this connection only, then test
    // restores it before final integrity checks.
    const char* sql=mode==1?"PRAGMA foreign_keys=ON; UPDATE work_files SET path=path||'.forged' WHERE project_id=7":
        mode==2?"PRAGMA foreign_keys=ON; UPDATE work_files SET sha256=lower(hex(zeroblob(32))) WHERE project_id=7":
                "PRAGMA foreign_keys=OFF; UPDATE work_files SET id=id+100 WHERE project_id=7";
    const bool ok=sqlite3_exec(db,sql,nullptr,nullptr,nullptr)==SQLITE_OK&&sqlite3_changes(db)==1;
    sqlite3_close(db);conflictApplied=ok?mode:-1;
}
bool ordinaryStageTestCopyProgress() noexcept{
    if(!holdCopy.exchange(false))return true;
    enteredCopy.store(true);
    return resumeCopy.tryAcquire(1,20000);
}
}
struct Db {
    sqlite3* db{};
    Db(){CHECK(sqlite3_open_v2("fixture.sqlite",&db,SQLITE_OPEN_READWRITE|SQLITE_OPEN_PRIVATECACHE,nullptr)==SQLITE_OK);}
    ~Db(){sqlite3_close(db);}
    void sql(const char* s){CHECK(sqlite3_exec(db,s,nullptr,nullptr,nullptr)==SQLITE_OK);}
    int scalar(const char* s){
        sqlite3_stmt* raw=nullptr;CHECK(sqlite3_prepare_v2(db,s,-1,&raw,nullptr)==SQLITE_OK);
        std::unique_ptr<sqlite3_stmt,decltype(&sqlite3_finalize)> q(raw,sqlite3_finalize);
        CHECK(sqlite3_step(q.get())==SQLITE_ROW);return sqlite3_column_int(q.get(),0);
    }
};
template<class F> void until(F&& condition,int max=12000){
    QElapsedTimer timer;timer.start();
    while(!condition()&&timer.elapsed()<max)QTest::qWait(10);
    CHECK(condition());
}
QUrl url(const fs::path& path){return QUrl::fromLocalFile(QString::fromStdWString(path.wstring()));}
bool drop(QListView& lane,const QList<QUrl>& sources){
    // Actual Qt viewport entry, not a direct call to the controller's
    // receive(), nor an Explorer mouse/OS shell registration claim.
    QMimeData mime;mime.setUrls(sources);
    const auto actions=Qt::CopyAction|Qt::MoveAction;
    QDragEnterEvent enter(QPoint(8,8),actions,&mime,Qt::LeftButton,Qt::NoModifier);
    QApplication::sendEvent(lane.viewport(),&enter);
    QDragMoveEvent move(QPoint(8,8),actions,&mime,Qt::LeftButton,Qt::NoModifier);
    QApplication::sendEvent(lane.viewport(),&move);
    QDropEvent event(QPointF(8,8),actions,&mime,Qt::LeftButton,Qt::NoModifier);
    QApplication::sendEvent(lane.viewport(),&event);
    if(event.isAccepted())CHECK(enter.isAccepted()&&move.isAccepted()&&event.dropAction()==Qt::CopyAction);
    return event.isAccepted();
}
bool peerDrop(AnonymousWordDropWidget& panel,const QUrl& source) {
    QMimeData mime;mime.setUrls({source});const auto actions=Qt::CopyAction|Qt::MoveAction;
    QDragEnterEvent enter(QPoint(8,8),actions,&mime,Qt::LeftButton,Qt::NoModifier);
    QApplication::sendEvent(&panel,&enter);
    QDropEvent event(QPointF(8,8),actions,&mime,Qt::LeftButton,Qt::NoModifier);
    QApplication::sendEvent(&panel,&event);
    if(event.isAccepted())CHECK(enter.isAccepted()&&event.dropAction()==Qt::CopyAction);
    return event.isAccepted();
}
QList<QListView*> lanes(QWidget& window) {
    QList<QListView*> out;
    for(auto* frame:window.findChildren<QFrame*>(QStringLiteral("workspaceBoardLane"))){
        auto* view=frame->findChild<QListView*>();CHECK(view);
        out.push_back(view);
    }
    std::sort(out.begin(),out.end(),[](auto* a,auto* b){return a->mapToGlobal(QPoint()).x()<b->mapToGlobal(QPoint()).x();});
    CHECK(out.size()==3);
    return out;
}
QStringList cards(QListView& lane){
    QStringList out;
    for(int row=0;row<lane.model()->rowCount();++row){
        const auto index=lane.model()->index(row,0);
        if(index.flags()&Qt::ItemIsSelectable)out.push_back(index.data(Qt::DisplayRole).toString());
    }
    return out;
}
FILETIME mtime(const fs::path& path) {
    HANDLE h=CreateFileW(path.c_str(),FILE_READ_ATTRIBUTES,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr);
    CHECK(h!=INVALID_HANDLE_VALUE);
    FILETIME out{};const bool ok=GetFileTime(h,nullptr,nullptr,&out)!=0;CloseHandle(h);CHECK(ok);return out;
}
void restoreMtime(const fs::path& path,FILETIME time){
    HANDLE h=CreateFileW(path.c_str(),FILE_WRITE_ATTRIBUTES,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr);
    CHECK(h!=INVALID_HANDLE_VALUE);
    const bool ok=SetFileTime(h,nullptr,nullptr,&time)!=0;CloseHandle(h);CHECK(ok);
}
std::string bytes(const fs::path& path){
    std::ifstream stream(path,std::ios::binary);CHECK(stream);
    return {std::istreambuf_iterator<char>(stream),std::istreambuf_iterator<char>()};
}
int count(const QList<QListView*>& views){
    int total=0;for(auto* v:views)total+=static_cast<int>(cards(*v).size());return total;
}
QModelIndex card(QListView& lane,const QString& title){
    for(int row=0;row<lane.model()->rowCount();++row){
        const auto index=lane.model()->index(row,0);
        if((index.flags()&Qt::ItemIsSelectable)&&index.data().toString()==title)return index;
    }
    return {};
}
void openCard(QListView& lane,const QString& title){
    const auto index=card(lane,title);CHECK(index.isValid());
    lane.scrollTo(index);QTest::qWait(20);
    const auto rect=lane.visualRect(index);CHECK(rect.isValid());
    QTest::mouseDClick(lane.viewport(),Qt::LeftButton,Qt::NoModifier,rect.center());
}
void choose(QListWidget& list,int id){
    const auto suffix=QStringLiteral("[项目 %1]").arg(id);
    for(int i=0;i<list.count();++i){
        if(list.item(i)->text().endsWith(suffix)){list.setCurrentRow(i);return;}
    }
    CHECK(false);
}
AnonymousIntakeChoice choice(int id,const char* account,const char* title,int generation=1,int serial=7){
    return {id,account,"task-"+std::to_string(id),title,"r1",generation,serial,1,1};
}
AnonymousDropScope material(int generation,int serial) {
    return {true,{choice(1,"fixture-material","长材料",generation,serial),
        choice(2,"fixture-material","同名材料",generation,serial),
        choice(3,"fixture-material","同名材料",generation,serial),
        choice(5,"fixture-material","换号材料",generation,serial),
        choice(6,"fixture-material","待查回执",generation,serial),
        choice(7,"fixture-material","未收件",generation,serial)}};
}
AnonymousDropScope other(int generation,int serial) {
    return {true,{choice(4,"fixture-other","外部项目",generation,serial),
                  choice(8,"fixture-other","同名材料",generation,serial)}};
}
int main(int argc,char** argv) try {
    // Drive Qt's actual cross-platform file dialog (no Windows shell UI automation).
    if(argc==2)QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
    workbox::prototype::prepareFluentWorkspace();
#endif
    QApplication app(argc,argv);
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
    workbox::prototype::initializeFluentWorkspace();
#endif
    const auto root=fs::current_path();
    CHECK(root.filename().wstring().starts_with(L"cpp-intake-fixture-"));
    // Actual prototype settings must be isolated before its constructor.
    const QString settingsDir=QString::fromStdWString((root/"settings").wstring());
    QSettings::setDefaultFormat(QSettings::IniFormat);
    QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,settingsDir);
    QSettings::setPath(QSettings::IniFormat,QSettings::SystemScope,settingsDir);
    QCoreApplication::setApplicationName("AnonymousWordBoardFixture");
    QCoreApplication::setOrganizationName("AnonymousWorkBoxFixture");
    std::optional<AnonymousDropScope> trusted=AnonymousDropScope{true,{
        choice(1,"fixture-material","长材料"),choice(2,"fixture-material","同名材料"),
        choice(3,"fixture-material","同名材料"),choice(5,"fixture-material","换号材料"),
        choice(6,"fixture-material","待查回执"),choice(7,"fixture-material","未收件")}};
    const bool materialMode=argc==2&&(QString::fromLocal8Bit(argv[1])=="--material-write"||
                                     QString::fromLocal8Bit(argv[1])=="--material-reopen");
    const bool annotationMode=argc==2&&(QString::fromLocal8Bit(argv[1])=="--annotation-write"||
                                       QString::fromLocal8Bit(argv[1])=="--annotation-reopen");
    if(materialMode||annotationMode){
        trusted->tasks.push_back(choice(12,"fixture-material","长材料_操作手册"));
        trusted->tasks.push_back(choice(13,"fixture-material","版本系统 V1.0"));
        trusted->tasks.push_back(choice(14,"fixture-material","版本系统 V2.0"));
        trusted->tasks.push_back(choice(15,"fixture-material","版本系统 V1.0（2）"));
    }
    if(annotationMode){
        trusted->tasks.push_back(choice(17,"fixture-material","长材料_移动端"));
        trusted->tasks.push_back(choice(19,"fixture-material","长材料_客户备注"));
    }
    AnonymousDropWorkers workers;
    auto provider=[&]{return trusted;};
    auto board=AnonymousWordBoard::create(root,provider,workers);CHECK(board);
    auto* window=&board->window();window->resize(1250,800);window->show();
    CHECK(!board->scopeReady()&&count(lanes(*window))==0);
    until([&]{return board->scopeReady();});
    if(argc==2) {
        const auto mode=QString::fromLocal8Bit(argv[1]);
        const bool folderMode=mode=="--folder-write" || mode=="--folder-reopen";
        const bool twoMode=mode=="--two-write" || mode=="--two-reopen";
        CHECK(twoMode || folderMode || materialMode || annotationMode || mode=="--picker-write" || mode=="--picker-reopen");
        Db db;
        auto closed=createPrototypeWindow(root/"fixture.sqlite",PrototypeLayout::boardFirst);
        CHECK(!closed->findChild<QToolButton*>("boardWordFilePicker"));
        closed.reset();
        auto* pick=window->findChild<QToolButton*>("boardWordFilePicker");CHECK(pick);
        auto& panel=board->intakePanel();
        auto* list=panel.findChild<QListWidget*>("intakeCandidates");
        auto* confirm=panel.findChild<QPushButton*>("intakeConfirm");
        auto* cancel=panel.findChild<QPushButton*>("intakeCancel");
        CHECK(list && confirm && cancel);
        auto verifyEmpty=[&] {
            CHECK(db.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops")==0);
            CHECK(db.scalar("SELECT count(*) FROM file_intake_events")==0);
            CHECK(db.scalar("SELECT count(*) FROM work_files")==0);
            CHECK(db.scalar("SELECT count(*) FROM projects")== (annotationMode?18:materialMode?15:10));
            CHECK(fs::is_empty(root/"work"/"WB-2") && fs::is_empty(root/"work"/"WB-3"));
        };
        const auto folder=root/"incoming-folders"/L"同名材料";
        const auto source=(folderMode?folder:root/"incoming")/(annotationMode?L"同名材料_任意附注.docx":
            materialMode?L"同名材料_用户手册.docx":L"同名材料.docx");
        if(twoMode){
            auto views=lanes(*window);
            const auto first=root/"incoming"/L"同名材料.docx",
                       second=root/"incoming"/L"同名材料_用户手册.docx",
                       third=root/"incoming"/L"同名材料_申请表.docx";
            auto review=[&](const fs::path& path){
                CHECK(drop(*views[0],{url(path)}));until([&]{return panel.phase()==P::choosing;});
                CHECK(list->count()==2&&list->currentRow()==-1&&!confirm->isEnabled());
                CHECK(!list->item(0)->text().contains("[项目 8]")&&!list->item(1)->text().contains("[项目 8]"));
                choose(*list,3);
            };
            auto complete=[&](const fs::path& path,int file,int event,IntakeReceiptKind kind,bool replay=false){
                review(path);QTest::mouseClick(confirm,Qt::LeftButton);
                until([&]{return panel.phase()==P::completed;});
                const auto receipt=panel.visibleReceipt();
                CHECK(receipt&&receipt->kind==kind&&receipt->workFileId==file&&receipt->intakeEventId==event&&
                      receipt->state==(replay?DurableIntakeState::replayed_receipt:DurableIntakeState::committed));
            };
            const auto expectedFiles=[&](std::initializer_list<fs::path> paths){
                CHECK(cards(*views[1])==QStringList{QStringLiteral("同名材料")});
                CHECK(cards(*views[0]).count(QStringLiteral("同名材料"))==1);
                openCard(*views[1],QStringLiteral("同名材料"));
                auto* files=window->findChild<QTreeWidget*>("registeredMaterials");
                until([&]{return files&&files->isVisible()&&files->topLevelItemCount()==static_cast<int>(paths.size());});
                QStringList actual,expected;
                for(int i=0;i<files->topLevelItemCount();++i)actual.push_back(files->topLevelItem(i)->text(0));
                for(const auto& path:paths){
                    expected.push_back(QString::fromStdWString(path.filename().wstring()));
                    CHECK(bytes(path)==bytes(root/"work"/"WB-3"/path.filename()));
                }
                actual.sort();expected.sort();CHECK(actual==expected);
            };
            if(mode=="--two-write"){
                verifyEmpty();
                complete(first,1,1,IntakeReceiptKind::copied);expectedFiles({first});
                review(second);QTest::mouseClick(cancel,Qt::LeftButton);CHECK(panel.phase()==P::cancelled);
                CHECK(db.scalar("SELECT count(*) FROM work_files")==1&&db.scalar("SELECT count(*) FROM file_intake_events")==1);
                // Actual second durable commit, lost readback: the original
                // ready card/one-row detail remains until exact replay adoption.
                loseReadback=true;review(second);QTest::mouseClick(confirm,Qt::LeftButton);
                until([&]{return panel.phase()==P::pending;});
                CHECK(!panel.visibleReceipt()&&db.scalar("SELECT count(*) FROM work_files")==2&&
                      db.scalar("SELECT count(*) FROM file_intake_events")==2);
                complete(second,2,2,IntakeReceiptKind::copied,true);expectedFiles({first,second});
                complete(third,3,3,IntakeReceiptKind::copied);expectedFiles({first,second,third});
                complete(first,1,4,IntakeReceiptKind::duplicate);expectedFiles({first,second,third});
                complete(second,2,5,IntakeReceiptKind::duplicate);expectedFiles({first,second,third});
            }else{
                CHECK(!panel.visibleReceipt());expectedFiles({first,second,third});
            }
            CHECK(db.scalar("SELECT count(*) FROM work_files WHERE project_id=3")==3&&
                  db.scalar("SELECT count(*) FROM work_files")==3&&
                  db.scalar("SELECT count(*) FROM file_intake_events")==5&&
                  db.scalar("SELECT count(*) FROM projects")==10&&fs::is_empty(root/"work"/"WB-2"));
            board.reset();workers.drain();return 0;
        }else if(mode=="--annotation-write"){
            auto views=lanes(*window);auto* lane=views[0];
            // Existing literal full title remains its old ordinary route.
            CHECK(drop(*lane,{url(root/"incoming"/L"长材料_客户备注.docx")}));
            until([&]{return panel.phase()==P::choosing;});
            CHECK(list->count()==1&&list->item(0)->text().endsWith(QStringLiteral("[项目 19]")));
            QTest::mouseClick(cancel,Qt::LeftButton);CHECK(panel.phase()==P::cancelled);verifyEmpty();
            // These file names have no previous material label match.
            for(const auto& pair:std::vector<std::pair<fs::path,int>>{
                {L"长材料_移动端_任意附注.docx",17},
                {L"版本系统 V1.0_备注_代码（C#+Python）_v2.0 (2).docx",13},
                {L"版本系统 V2.0＿全角下划线.docx",14},
                {L"版本系统 V1.0（2）_客户备注.docx",15}}){
                CHECK(drop(*lane,{url(root/"incoming"/pair.first)}));
                until([&]{return panel.phase()==P::choosing;});
                CHECK(list->count()==1&&list->currentRow()==-1&&!confirm->isEnabled());
                CHECK(list->item(0)->text().endsWith(QStringLiteral("[项目 %1]").arg(pair.second)));
                QTest::mouseClick(cancel,Qt::LeftButton);CHECK(panel.phase()==P::cancelled);verifyEmpty();
            }
            for(const auto* name:{L"未收件_移动端_客户备注.docx",L"未收件_申请书_随意附注.docx"}){
                CHECK(drop(*lane,{url(root/"incoming"/name)}));
                until([&]{return panel.phase()==P::refused;});
                CHECK(list->count()==0&&!panel.visibleReceipt());verifyEmpty();
            }
            auto reviewAnnotation=[&]{
                CHECK(drop(*lane,{url(source)}));until([&]{return panel.phase()==P::choosing;});
                CHECK(list->count()==2&&list->currentRow()==-1&&!confirm->isEnabled());
            };
            reviewAnnotation();QTest::mouseClick(cancel,Qt::LeftButton);
            CHECK(panel.phase()==P::cancelled);verifyEmpty();
            // A changed trusted scope cannot commit the old choice.
            const auto savedScope=*trusted;
            reviewAnnotation();choose(*list,3);trusted.reset();
            QTest::mouseClick(confirm,Qt::LeftButton);CHECK(panel.phase()==P::refused);verifyEmpty();
            trusted=savedScope;
            // A competing exact registered old-name appears while confirmation
            // was visible. The real durable boundary must reject the old fence.
            reviewAnnotation();choose(*list,3);
            db.sql("INSERT INTO project_name_aliases(project_id,name,normalized_name,operation_id) "
                   "VALUES(17,'同名材料_任意附注','同名材料_任意附注','annotation-late')");
            QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()==P::refused;});
            db.sql("DELETE FROM project_name_aliases WHERE operation_id='annotation-late'");verifyEmpty();
            // The original actual native file picker uses the very same route.
            QTest::mouseClick(pick,Qt::LeftButton);
            QPointer<QFileDialog> file=window->findChild<QFileDialog*>("boardWordFileDialog");
            CHECK(file&&file->isVisible());
            auto* edit=file->findChild<QLineEdit*>("fileNameEdit");
            auto* buttons=file->findChild<QDialogButtonBox*>("buttonBox");CHECK(edit&&buttons);
            auto* open=buttons->button(QDialogButtonBox::Open);CHECK(open);
            edit->setText(QString::fromStdWString(source.wstring()));
            until([&]{return open->isEnabled();});QTest::mouseClick(open,Qt::LeftButton);
            until([&]{return file.isNull()&&panel.phase()==P::choosing;});
            CHECK(list->count()==2&&list->currentRow()==-1&&!confirm->isEnabled());
            choose(*list,3);QTest::mouseClick(confirm,Qt::LeftButton);
            until([&]{return panel.phase()==P::completed;});
            const auto receipt=panel.visibleReceipt();
            CHECK(receipt&&receipt->kind==IntakeReceiptKind::copied&&receipt->workFileId==1&&receipt->intakeEventId==1);
            CHECK(drop(*views[1],{url(source)}));until([&]{return panel.phase()==P::choosing;});
            choose(*list,3);QTest::mouseClick(confirm,Qt::LeftButton);
            until([&]{return panel.phase()==P::completed;});
            CHECK(panel.visibleReceipt()&&panel.visibleReceipt()->kind==IntakeReceiptKind::duplicate&&
                  panel.visibleReceipt()->workFileId==1&&panel.visibleReceipt()->intakeEventId==2);
        }else if(mode=="--material-write"){
            auto views=lanes(*window);auto* lane=views[0];
            for(const auto& pair:std::vector<std::pair<fs::path,int>>{
                {L"长材料_操作手册.docx",12},{L"长材料_操作手册(1).docx",12},
                {L"版本系统 V1.0_操作手册(1).docx",13},
                {L"版本系统 V1.0（2）_申请表（1）.docx",15}}){
                CHECK(drop(*lane,{url(root/"incoming"/pair.first)}));
                until([&]{return panel.phase()==P::choosing;});
                CHECK(list->count()==1&&list->currentRow()==-1&&!confirm->isEnabled());
                CHECK(list->item(0)->text().endsWith(QStringLiteral("[项目 %1]").arg(pair.second)));
                QTest::mouseClick(cancel,Qt::LeftButton);CHECK(panel.phase()==P::cancelled);verifyEmpty();
            }
            CHECK(drop(*lane,{url(root/"incoming"/L"未收件_申请书.docx")}));
            until([&]{return panel.phase()==P::refused;});
            CHECK(list->count()==0&&!panel.visibleReceipt());verifyEmpty();
            CHECK(drop(*lane,{url(source)}));until([&]{return panel.phase()==P::choosing;});
            CHECK(list->count()==2&&list->currentRow()==-1&&!confirm->isEnabled());
            QTest::mouseClick(cancel,Qt::LeftButton);CHECK(panel.phase()==P::cancelled);verifyEmpty();
            // Explicit native file chooser and the same existing review widget.
            QTest::mouseClick(pick,Qt::LeftButton);
            QPointer<QFileDialog> file=window->findChild<QFileDialog*>("boardWordFileDialog");
            CHECK(file&&file->isVisible());
            auto* edit=file->findChild<QLineEdit*>("fileNameEdit");
            auto* buttons=file->findChild<QDialogButtonBox*>("buttonBox");CHECK(edit&&buttons);
            auto* open=buttons->button(QDialogButtonBox::Open);CHECK(open);
            edit->setText(QString::fromStdWString(source.wstring()));
            until([&]{return open->isEnabled();});QTest::mouseClick(open,Qt::LeftButton);
            until([&]{return file.isNull()&&panel.phase()==P::choosing;});
            CHECK(list->count()==2&&list->currentRow()==-1&&!confirm->isEnabled());
            choose(*list,3);QTest::mouseClick(confirm,Qt::LeftButton);
            until([&]{return panel.phase()==P::completed;});
            const auto receipt=panel.visibleReceipt();
            CHECK(receipt&&receipt->kind==IntakeReceiptKind::copied&&receipt->workFileId==1&&receipt->intakeEventId==1);
            CHECK(drop(*views[1],{url(source)}));until([&]{return panel.phase()==P::choosing;});
            choose(*list,3);QTest::mouseClick(confirm,Qt::LeftButton);
            until([&]{return panel.phase()==P::completed;});
            CHECK(panel.visibleReceipt()&&panel.visibleReceipt()->kind==IntakeReceiptKind::duplicate&&
                  panel.visibleReceipt()->workFileId==1&&panel.visibleReceipt()->intakeEventId==2);
        }else if(mode=="--folder-write"){
            auto views=lanes(*window);
            auto* lane=views[0];
            CHECK(!drop(*lane,{url(source)})); // cannot bypass whole-folder review
            const auto member=inspectSingleFolderWord(folder);
            CHECK(member && member->path==source);
            CHECK(!inspectSingleFolderWord(root/"incoming-folders"/L"链接目录"));
            CHECK(!inspectSingleFolderWord(root/"incoming-folders"/L"换号材料"));
            CHECK(!inspectSingleFolderWord(root/"incoming-folders"/L"未收件"));
            // A caller using the older explicitly-selected durable API cannot
            // bypass the folder review merely by naming the real nested file.
            const auto evidence=fingerprintOrdinaryWord(source);
            CHECK(evidence && evidence->directoryIdentity==member->directoryIdentity);
            db.sql("PRAGMA foreign_keys=ON;PRAGMA synchronous=FULL");
            const OrdinaryStageRequest unreviewed{source,root/"work"/"WB-3",evidence->bytes,evidence->sha256,
                std::string(32,'7'),evidence,{}};
            const auto denied=intakeAnonymousRegisteredWord(db.db,choice(3,"fixture-material","同名材料"),unreviewed);
            CHECK(denied.state==DurableIntakeState::refused);verifyEmpty();
            for(const auto* name:{L"长材料",L"换号材料",L"待查回执",L"未收件",L"外部项目",L"链接目录"}){
                CHECK(drop(*lane,{url(root/"incoming-folders"/name)}));
                until([&]{return panel.phase()==P::refused;});
                CHECK(!panel.visibleReceipt());verifyEmpty();
            }
            auto reviewFolder=[&]{
                CHECK(drop(*lane,{url(folder)}));until([&]{return panel.phase()==P::choosing;});
                CHECK(list->count()==2 && list->currentRow()==-1 && !confirm->isEnabled());
                CHECK(!list->item(0)->text().contains("[项目 8]")&&!list->item(1)->text().contains("[项目 8]"));
            };
            reviewFolder();
            QTest::mouseClick(cancel,Qt::LeftButton);CHECK(panel.phase()==P::cancelled);verifyEmpty();
            reviewFolder();choose(*list,3);trusted.reset();
            QTest::mouseClick(confirm,Qt::LeftButton);CHECK(panel.phase()==P::refused);verifyEmpty();
            trusted=material(1,7);
            reviewFolder();choose(*list,3);
            {std::ofstream late(folder/"unexpected.txt");CHECK(late);late<<"late unsupported sibling";}
            QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()==P::refused;});
            CHECK(fs::remove(folder/"unexpected.txt"));verifyEmpty();
            reviewFolder();choose(*list,3);QTest::mouseClick(confirm,Qt::LeftButton);
            until([&]{return panel.phase()==P::completed;});
            const auto receipt=panel.visibleReceipt();
            CHECK(receipt && receipt->kind==IntakeReceiptKind::copied && receipt->workFileId==1 && receipt->intakeEventId==1);
        } else if(mode=="--picker-write") {
            auto dialog=[&] {
                QTest::mouseClick(pick,Qt::LeftButton);
                auto* file=window->findChild<QFileDialog*>("boardWordFileDialog");CHECK(file && file->isVisible());
                return QPointer<QFileDialog>(file);
            };
            auto select=[&](QPointer<QFileDialog> file){
                // Qt 6.8's selectFile() intentionally leaves a visible focused
                // filename edit unchanged. Drive the actual existing controls
                // instead of relying on selectFile() or invoking accept().
                auto* edit=file->findChild<QLineEdit*>("fileNameEdit");
                auto* buttons=file->findChild<QDialogButtonBox*>("buttonBox");
                CHECK(edit && buttons);
                auto* open=buttons->button(QDialogButtonBox::Open);CHECK(open);
                edit->setText(QString::fromStdWString(source.wstring()));
                until([&]{return open->isEnabled();});
                QTest::mouseClick(open,Qt::LeftButton);
                until([&]{return file.isNull();});
            };
            auto dismissed=dialog();
            auto* dismissBox=dismissed->findChild<QDialogButtonBox*>("buttonBox");CHECK(dismissBox);
            auto* dismiss=dismissBox->button(QDialogButtonBox::Cancel);CHECK(dismiss);
            QTest::mouseClick(dismiss,Qt::LeftButton);
            until([&]{return dismissed.isNull();});
            verifyEmpty();
            // Scope changed before native picker completion; no review or fallback to the new account.
            auto stale=dialog();trusted.reset();select(stale);verifyEmpty();
            CHECK(panel.phase()!=P::choosing && workers.activeCount()==0);
            trusted=material(1,7);
            select(dialog());until([&]{return panel.phase()==P::choosing;});
            CHECK(list->count()==2 && list->currentRow()==-1 && !confirm->isEnabled());
            QTest::mouseClick(cancel,Qt::LeftButton);CHECK(panel.phase()==P::cancelled);verifyEmpty();
            select(dialog());until([&]{return panel.phase()==P::choosing;});
            choose(*list,3);QTest::mouseClick(confirm,Qt::LeftButton);
            until([&]{return panel.phase()==P::completed;});
            const auto receipt=panel.visibleReceipt();
            CHECK(receipt && receipt->kind==IntakeReceiptKind::copied && receipt->workFileId==1 && receipt->intakeEventId==1);
        } else {
            CHECK(!panel.visibleReceipt());
        }
        const auto views=lanes(*window);
        CHECK(cards(*views[1])==QStringList{QStringLiteral("同名材料")});
        CHECK(cards(*views[0]).count(QStringLiteral("同名材料"))==1);
        openCard(*views[1],QStringLiteral("同名材料"));
        auto* files=window->findChild<QTreeWidget*>("registeredMaterials");
        until([&]{return files && files->isVisible() && files->topLevelItemCount()==1;});
        CHECK(files->topLevelItem(0)->text(0)==QString::fromStdWString(source.filename().wstring()));
        CHECK(db.scalar("SELECT count(*) FROM file_intake_events e JOIN work_files f ON f.id=e.work_file_id AND f.project_id=e.project_id JOIN wb_cpp_ordinary_intake_ops o ON o.file_id=f.id AND o.event_id=e.id AND o.project_id=f.project_id WHERE f.project_id=3 AND e.status='copied' AND o.phase='committed'")==1);
        CHECK(db.scalar("SELECT count(*) FROM projects")== (annotationMode?18:materialMode?15:10) && db.scalar("SELECT count(*) FROM work_files")==1);
        CHECK(fs::is_empty(root/"work"/"WB-2") && bytes(source)==bytes(root/"work"/"WB-3"/source.filename()));
        board.reset();workers.drain();return 0;
    }
    CHECK(argc==1);
    const auto views=lanes(*window);auto* pending=views.at(0);auto* ready=views.at(1);auto* delivered=views.at(2);
    const auto* initialModel=pending->model();const auto* readyModel=ready->model();
    CHECK(count(views)==6&&cards(*pending).size()==6&&cards(*ready).empty()&&cards(*delivered).empty());
    CHECK(cards(*pending).contains(QStringLiteral("长材料"))&&!cards(*pending).contains(QStringLiteral("外部项目")));
    auto& panel=board->intakePanel();
    auto* list=panel.findChild<QListWidget*>("intakeCandidates");
    auto* confirm=panel.findChild<QPushButton*>("intakeConfirm");
    auto* cancel=panel.findChild<QPushButton*>("intakeCancel");
    auto* documents=window->findChild<QTreeWidget*>("registeredMaterials");
    CHECK(list&&confirm&&cancel&&documents);
    Db db;
    const auto incoming=root/"incoming";
    const auto source=incoming/L"长材料(1).docx",same=incoming/L"同名材料.docx";
    CHECK(fs::file_size(source)>2*65536);
    CHECK(!drop(*pending,{url(incoming/"unsupported.zip")}));
    CHECK(drop(*pending,{url(incoming/"folder.docx")}));until([&]{return panel.phase()==P::refused;});
    CHECK(!drop(*pending,{QUrl("https://example.invalid/a.docx")}));
    CHECK(!drop(*pending,{url(source),url(same)}));
    CHECK(db.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops")==0);
    openCard(*pending,QStringLiteral("长材料"));
    until([&]{return window->findChild<QWidget*>("projectDetailsPane")->isVisible();});
    CHECK(documents->topLevelItemCount()==0);
    const auto topBefore=pending->mapTo(window,QPoint()).y();
    const auto heightBefore=pending->height();
    // Same-scope ordinary refresh has already copied the actual old database.
    // Its worker stays held while a real Word copy commits and is ACKed.
    // No extra refresh during copy may accidentally cancel the stale reader.
    holdSnapshot=true;enteredSnapshot=false;board->refreshTrustedScope();
    until([&]{return enteredSnapshot.load();});
    CHECK(board->scopeReady()&&count(views)==6&&cards(*ready).empty()&&workers.activeCount()==1);
    CHECK(drop(*pending,{url(source)}));
    until([&]{return panel.phase()==P::choosing;});
    CHECK(list->count()==1&&confirm->isEnabled()&&list->item(0)->text().endsWith("[项目 1]"));
    holdCopy=true;enteredCopy=false;
    int pulses=0;QTimer timer;timer.setInterval(5);QObject::connect(&timer,&QTimer::timeout,[&]{++pulses;});
    timer.start();QTest::mouseClick(confirm,Qt::LeftButton);
    until([&]{return enteredCopy.load();});
    CHECK(panel.phase()==P::writing);
    const int before=pulses;QTest::qWait(90);
    CHECK(pulses>before+2&&db.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE phase='reserved'")==1);
    CHECK(count(views)==6&&cards(*pending).contains(QStringLiteral("长材料"))&&cards(*ready).empty());
    CHECK(pending->mapTo(window,QPoint()).y()==topBefore&&pending->height()==heightBefore);
    resumeCopy.release();until([&]{return panel.phase()==P::completed;});timer.stop();
    const auto first=panel.visibleReceipt();CHECK(first&&first->kind==IntakeReceiptKind::copied);
    CHECK(&board->window()==window&&pending->model()==initialModel&&ready->model()==readyModel);
    CHECK(count(views)==6&&cards(*pending).size()==5&&cards(*ready)==QStringList{QStringLiteral("长材料")});
    CHECK(!cards(*pending).contains(QStringLiteral("长材料"))&&cards(*delivered).empty());
    CHECK(pending->mapTo(window,QPoint()).y()==topBefore&&pending->height()==heightBefore);
    // Existing right-pane model updates on the same selected project.
    CHECK(documents->isVisible()&&documents->topLevelItemCount()==1);
    CHECK(documents->topLevelItem(0)->text(0)==QStringLiteral("长材料(1).docx"));
    CHECK(db.scalar("SELECT count(*) FROM work_files")==1&&db.scalar("SELECT count(*) FROM file_intake_events")==1);
    // This actual old memory copy cannot regress the presentation after ACK.
    // Snapshot hold ignores stop until explicitly released by the test.
    until([&]{return workers.activeCount()==1;});resumeSnapshot.release();
    until([&]{return workers.activeCount()==0;});QTest::qWait(30);
    CHECK(panel.visibleReceipt()&&panel.visibleReceipt()->intakeEventId==first->intakeEventId);
    CHECK(cards(*ready)==QStringList{QStringLiteral("长材料")}&&!cards(*pending).contains(QStringLiteral("长材料"))&&count(views)==6);
    CHECK(documents->isVisible()&&documents->topLevelItemCount()==1&&documents->topLevelItem(0)->text(0)==QStringLiteral("长材料(1).docx"));
    CHECK(db.scalar("SELECT count(*) FROM work_files")==1&&db.scalar("SELECT count(*) FROM file_intake_events")==1);
    CHECK(drop(*ready,{url(source)}));until([&]{return panel.phase()==P::choosing;});
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()==P::completed;});
    const auto duplicate=panel.visibleReceipt();
    CHECK(duplicate&&duplicate->kind==IntakeReceiptKind::duplicate&&duplicate->workFileId==first->workFileId&&
        duplicate->intakeEventId!=first->intakeEventId);
    CHECK(cards(*ready).size()==1&&count(views)==6&&documents->topLevelItemCount()==1);
    CHECK(db.scalar("SELECT count(*) FROM work_files")==1&&db.scalar("SELECT count(*) FROM file_intake_events")==2);
    // Drop position is not an authorization: drop onto the ready lane, then
    // cancel explicit same-name resolution. No project is created or moved.
    CHECK(drop(*ready,{url(same)}));until([&]{return panel.phase()==P::choosing;});
    CHECK(list->count()==2&&list->currentRow()==-1&&!confirm->isEnabled());
    CHECK(!list->item(0)->text().contains("[项目 8]")&&!list->item(1)->text().contains("[项目 8]"));
    QTest::mouseClick(cancel,Qt::LeftButton);CHECK(panel.phase()==P::cancelled);
    CHECK(db.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops")==2&&count(views)==6);
    CHECK(drop(*ready,{url(same)}));until([&]{return panel.phase()==P::choosing;});choose(*list,3);
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()==P::completed;});
    CHECK(cards(*pending).count(QStringLiteral("同名材料"))==1&&cards(*ready).count(QStringLiteral("同名材料"))==1);
    CHECK(db.scalar("SELECT count(*) FROM work_files WHERE project_id=3")==1&&db.scalar("SELECT count(*) FROM work_files WHERE project_id=2")==0);
    // The selected file's own row is unchanged; a *different* task in the
    // complete trusted scope changes revision while the picker is open.
    // Revalidate the full scope before reserving or copying, not only after.
    CHECK(drop(*pending,{url(incoming/L"未收件.docx")}));until([&]{return panel.phase()==P::choosing;});
    const auto beforeStale=db.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops");
    db.sql("UPDATE original_site_bindings SET revision='r2' WHERE project_id=2");
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()==P::refused;});
    CHECK(!panel.visibleReceipt()&&count(views)==6&&db.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops")==beforeStale);
    CHECK(db.scalar("SELECT count(*) FROM work_files WHERE project_id=7")==0);
    db.sql("UPDATE original_site_bindings SET revision='r1' WHERE project_id=2");
    // Real commit, but failed readback: no fake board movement/ack. The exact
    // original request recovers its prior receipt without a second event.
    const auto lost=incoming/L"待查回执.docx";
    loseReadback=true;CHECK(drop(*pending,{url(lost)}));until([&]{return panel.phase()==P::choosing;});
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()==P::pending;});
    CHECK(!panel.visibleReceipt()&&cards(*pending).contains(QStringLiteral("待查回执"))&&
        db.scalar("SELECT count(*) FROM work_files WHERE project_id=6")==1);
    const auto lastEvent=db.scalar("SELECT max(id) FROM file_intake_events");
    const auto callsBeforeRefresh=snapshotCalls.load();
    board->refreshTrustedScope();QTest::qWait(50);
    CHECK(panel.phase()==P::pending&&board->scopeReady()&&snapshotCalls.load()==callsBeforeRefresh);
    CHECK(cards(*pending).contains(QStringLiteral("待查回执"))&&!cards(*ready).contains(QStringLiteral("待查回执")));
    // A different project's claimed same filename/size metadata is forged
    // after the real held payload verification, but before board snapshot.
    const auto uncertain=incoming/L"未收件.docx";
    const auto uncertainProof=fingerprintOrdinaryWord(uncertain);CHECK(uncertainProof);
    conflictMode=1;conflictApplied=0;CHECK(drop(*pending,{url(uncertain)}));
    until([&]{return panel.phase()==P::choosing;});
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()==P::pending;});
    CHECK(conflictApplied==1&&!panel.visibleReceipt()&&cards(*pending).contains(QStringLiteral("未收件")));
    CHECK(db.scalar("SELECT count(*) FROM work_files WHERE project_id=7 AND path LIKE '%.forged'")==1);
    db.sql("UPDATE work_files SET path=substr(path,1,length(path)-7) WHERE project_id=7");
    const auto otherEvent=db.scalar("SELECT max(id) FROM file_intake_events");
    CHECK(otherEvent!=lastEvent);
    // Recover first op while another real commit is still pending. No new
    // event; other pending material MUST NOT become a ready card through it.
    CHECK(drop(*pending,{url(lost)}));until([&]{return panel.phase()==P::choosing;});
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()==P::completed;});
    CHECK(panel.visibleReceipt()&&panel.visibleReceipt()->state==DurableIntakeState::replayed_receipt&&
        panel.visibleReceipt()->intakeEventId==lastEvent&&cards(*ready).contains(QStringLiteral("待查回执")));
    CHECK(db.scalar("SELECT max(id) FROM file_intake_events")==otherEvent&&count(views)==5);
    CHECK(!cards(*pending).contains(QStringLiteral("未收件"))&&!cards(*ready).contains(QStringLiteral("未收件")));
    // Two more real binding faults: same filename/length but wrong hash, then
    // wrong file id. They occur in the copied snapshot, not before held-open.
    auto retryUncertain=[&]{
        CHECK(drop(*pending,{url(uncertain)}));until([&]{return panel.phase()==P::choosing;});
        QTest::mouseClick(confirm,Qt::LeftButton);
    };
    conflictMode=2;conflictApplied=0;retryUncertain();until([&]{return panel.phase()==P::pending;});
    CHECK(conflictApplied==2&&!panel.visibleReceipt()&&count(views)==5);
    const std::string restoreHash="UPDATE work_files SET sha256='"+uncertainProof->sha256+"' WHERE project_id=7";
    db.sql(restoreHash.c_str());
    conflictMode=3;conflictApplied=0;retryUncertain();until([&]{return panel.phase()==P::pending;});
    CHECK(conflictApplied==3&&!panel.visibleReceipt()&&count(views)==5);
    db.sql("UPDATE work_files SET id=id-100 WHERE project_id=7");
    CHECK(db.scalar("SELECT max(id) FROM file_intake_events")==otherEvent);
    // Actual store moved, but presentation rejected. Clearing/changing the
    // existing search/filter must never reveal the unacknowledged snapshot.
    int unexpectedModals=0;QTimer modalWatch;modalWatch.setInterval(5);
    QObject::connect(&modalWatch,&QTimer::timeout,[&]{
        if(auto* dlg=qobject_cast<QDialog*>(QApplication::activeModalWidget())){
            ++unexpectedModals;dlg->done(QDialog::Rejected);
        }
    });
    modalWatch.start();denyReloadQuery=true;retryUncertain();until([&]{return panel.phase()==P::pending;});
    modalWatch.stop();CHECK(unexpectedModals==0);
    CHECK(!panel.visibleReceipt()&&board->scopeReady()&&count(views)==0);
    QLineEdit* search=nullptr;
    for(auto* field:window->findChildren<QLineEdit*>())
        if(field->accessibleName()==QStringLiteral("搜索项目")){search=field;break;}
    CHECK(search);
    search->setText(QStringLiteral("未收件"));QTest::qWait(200);CHECK(count(views)==0&&documents->topLevelItemCount()==0);
    search->clear();QTest::qWait(200);CHECK(count(views)==0);
    // Model reset during actual adoption introduces a late ADS after the
    // worker's held proof. Final same lease verification must reject ACK;
    // original bytes and the injected named stream are left intact.
    auto* table=window->findChild<QTableView*>();CHECK(table&&table->model());
    const auto target=root/"work"/"WB-7"/L"未收件.docx";
    const auto oldTargetTime=mtime(target);
    const auto ads=target.wstring()+L":lateBoard";
    bool injectAds=true,adsCreated=false;
    const auto adsConnection=QObject::connect(table->model(),&QAbstractItemModel::modelReset,window,[&]{
        if(!injectAds||table->model()->rowCount()==0)return;
        injectAds=false;
        HANDLE stream=CreateFileW(ads.c_str(),GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
                                 nullptr,CREATE_NEW,FILE_ATTRIBUTE_NORMAL,nullptr);
        if(stream==INVALID_HANDLE_VALUE)return;
        DWORD wrote=0;const char data[]="late-after-board";
        adsCreated=WriteFile(stream,data,sizeof(data)-1,&wrote,nullptr)&&wrote==sizeof(data)-1;
        CloseHandle(stream);
    });
    retryUncertain();until([&]{return panel.phase()==P::pending;});
    QObject::disconnect(adsConnection);
    CHECK(adsCreated&&!panel.visibleReceipt()&&count(views)==0&&db.scalar("SELECT max(id) FROM file_intake_events")==otherEvent);
    {std::ifstream stream(fs::path(ads),std::ios::binary);
     CHECK(stream&&std::string(std::istreambuf_iterator<char>(stream),std::istreambuf_iterator<char>())=="late-after-board");}
    CHECK(fs::file_size(target)==static_cast<std::uintmax_t>(uncertainProof->bytes)&&bytes(target)==bytes(uncertain));
    until([&]{return workers.activeCount()==0;});QTest::qWait(30);
    CHECK(DeleteFileW(ads.c_str()));restoreMtime(target,oldTargetTime);
    retryUncertain();until([&]{return panel.phase()==P::completed;});
    CHECK(panel.visibleReceipt()&&panel.visibleReceipt()->intakeEventId==otherEvent&&count(views)==6&&
        cards(*ready).contains(QStringLiteral("未收件"))&&db.scalar("SELECT max(id) FROM file_intake_events")==otherEvent);
    // Actual copy paused, current trusted identity and independent fixture
    // marker change. Empty the old model immediately, then new scope only.
    CHECK(drop(*pending,{url(incoming/L"换号材料.docx")}));until([&]{return panel.phase()==P::choosing;});
    holdCopy=true;enteredCopy=false;QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return enteredCopy.load();});
    board->refreshTrustedScope();CHECK(board->scopeReady()&&panel.phase()==P::writing);
    // Actual read-only project-details dialog enters its nested modal loop
    // while a different project's real copy is held. The account switch must
    // immediately close that old-title/notes dialog, not only clear the lanes.
    openCard(*ready,QStringLiteral("长材料"));
    auto* detailsAction=window->findChild<QPushButton*>("projectDetailsAction");CHECK(detailsAction&&detailsAction->isVisible());
    bool modalSeen=false,modalClosed=false,oldUiCleared=false,switchOk=false;
    QTimer::singleShot(30,window,[&]{
        auto* dialog=qobject_cast<QDialog*>(QApplication::activeModalWidget());
        auto* notes=dialog?dialog->findChild<QPlainTextEdit*>("projectDetailsNotes"):nullptr;
        modalSeen=dialog&&notes&&notes->isReadOnly()&&notes->toPlainText()=="anonymous old account notes";
        try {
            db.sql("UPDATE wb_cpp_intake_fixture_scope SET account='fixture-other',generation=2,serial=8");
            trusted=other(2,8);board->refreshTrustedScope();
            oldUiCleared=!board->scopeReady()&&count(views)==0&&documents->topLevelItemCount()==0&&!panel.visibleReceipt();
            modalClosed=dialog&&!dialog->isVisible();
            switchOk=true;
        } catch(...) {}
        if(dialog&&dialog->isVisible())dialog->done(QDialog::Rejected); // failure cannot wedge the test modal
    });
    QTest::mouseClick(detailsAction,Qt::LeftButton);
    CHECK(modalSeen&&modalClosed&&oldUiCleared&&switchOk);
    until([&]{return board->scopeReady();});
    CHECK(count(views)==2&&cards(*pending).contains(QStringLiteral("外部项目"))&&cards(*ready).empty());
    resumeCopy.release();until([&]{return panel.phase()==P::pending;});
    CHECK(!panel.visibleReceipt()&&count(views)==2&&db.scalar("SELECT count(*) FROM work_files WHERE project_id=5")==0);
    // Hold a real ProjectStore snapshot copy, supersede it with several newer
    // complete scope observations. At most current + latest request, never
    // launch a pile of cancelled workers, never restore an older scope.
    until([&]{return workers.activeCount()==0;});
    const auto callsBefore=snapshotCalls.load();
    holdSnapshot=true;enteredSnapshot=false;
    db.sql("UPDATE wb_cpp_intake_fixture_scope SET serial=9");trusted=other(2,9);board->refreshTrustedScope();
    until([&]{return enteredSnapshot.load();});
    for(int serial=10;serial<=14;++serial) {
        const std::string update="UPDATE wb_cpp_intake_fixture_scope SET serial="+std::to_string(serial);
        db.sql(update.c_str());trusted=other(2,serial);board->refreshTrustedScope();
        CHECK(!board->scopeReady()&&count(views)==0&&workers.activeCount()==1);
    }
    CHECK(snapshotCalls.load()==callsBefore+1);
    resumeSnapshot.release();until([&]{return board->scopeReady();});
    CHECK(count(views)==2&&snapshotCalls.load()==callsBefore+2);
    until([&]{return workers.activeCount()==0;});
    // Revocation during another real private snapshot. The held worker cannot
    // restore the just-revoked board, and an old generation cannot relogin.
    holdSnapshot=true;enteredSnapshot=false;board->refreshTrustedScope();
    until([&]{return enteredSnapshot.load();});
    trusted.reset();board->refreshTrustedScope();
    CHECK(count(views)==0&&!board->scopeReady()&&!drop(*pending,{url(source)}));
    resumeSnapshot.release();until([&]{return workers.activeCount()==0;});
    CHECK(count(views)==0&&!board->scopeReady());
    trusted=other(2,14);board->refreshTrustedScope();CHECK(count(views)==0&&!board->scopeReady());
    db.sql("UPDATE wb_cpp_intake_fixture_scope SET generation=3,serial=15");
    trusted=other(3,15);std::swap(trusted->tasks.at(0).projectId,trusted->tasks.at(1).projectId);
    board->refreshTrustedScope();until([&]{return workers.activeCount()==0;});
    CHECK(count(views)==0&&!board->scopeReady()&&!drop(*pending,{url(source)}));
    // Force a genuine synchronous modelReset callback to change authority
    // DURING scope snapshot adoption. No recursive model reset/old scope
    // restoration. Only the newest generation can subsequently be installed.
    int depth=0,maxDepth=0;bool reentryArmed=true,reentered=false,reentryOk=false;
    const auto beginReset=QObject::connect(table->model(),&QAbstractItemModel::modelAboutToBeReset,window,[&]{
        ++depth;maxDepth=std::max(maxDepth,depth);
    });
    const auto endReset=QObject::connect(table->model(),&QAbstractItemModel::modelReset,window,[&]{
        if(reentryArmed&&table->model()->rowCount()>0){
            reentryArmed=false;reentered=true;
            try{
                db.sql("UPDATE wb_cpp_intake_fixture_scope SET generation=5,serial=17");
                trusted=other(5,17);board->refreshTrustedScope();
                reentryOk=!board->scopeReady()&&!window->isVisible();
            }catch(...){}
        }
        --depth;
    });
    db.sql("UPDATE wb_cpp_intake_fixture_scope SET generation=4,serial=16");
    trusted=other(4,16);board->refreshTrustedScope();until([&]{return reentered&&board->scopeReady()&&window->isVisible();});
    QObject::disconnect(beginReset);QObject::disconnect(endReset);
    CHECK(reentryOk&&depth==0&&maxDepth==1&&count(views)==2);
    until([&]{return workers.activeCount()==0;});
    // Separate direct-reentry path. Existing search timer invokes normal
    // PrototypeWindow::reload, not adapter install. Scope changes inside that
    // modelReset; native hook explicitly reports busyRendering. It must hide
    // and disable before returning, then actually clear before new worker runs.
    bool searchResetArmed=true,ordinaryResetSeen=false,ordinaryHidden=false;
    depth=0;maxDepth=0;
    const auto ordinaryBegin=QObject::connect(table->model(),&QAbstractItemModel::modelAboutToBeReset,window,[&]{
        ++depth;maxDepth=std::max(maxDepth,depth);
    });
    const auto ordinaryEnd=QObject::connect(table->model(),&QAbstractItemModel::modelReset,window,[&]{
        if(searchResetArmed&&table->model()->rowCount()==1) {
            searchResetArmed=false;ordinaryResetSeen=true;
            try{
                db.sql("UPDATE wb_cpp_intake_fixture_scope SET account='fixture-material',generation=6,serial=18");
                trusted=material(6,18);board->refreshTrustedScope();
                ordinaryHidden=!board->scopeReady()&&!window->isVisible()&&!window->isEnabled();
            }catch(...){}
        }
        --depth;
    });
    holdSnapshot=true;enteredSnapshot=false;
    search->setText(QStringLiteral("外部项目")); // real existing search timer
    until([&]{return ordinaryResetSeen&&enteredSnapshot.load();});
    CHECK(ordinaryHidden&&depth==0&&maxDepth==1&&!board->scopeReady());
    CHECK(count(views)==0&&documents->topLevelItemCount()==0&&!panel.visibleReceipt());
    CHECK(!drop(*pending,{url(source)}));search->clear();QTest::qWait(200);CHECK(count(views)==0);
    resumeSnapshot.release();until([&]{return board->scopeReady();});
    QObject::disconnect(ordinaryBegin);QObject::disconnect(ordinaryEnd);
    CHECK(depth==0&&maxDepth==1&&window->isEnabled()&&window->isVisible()&&count(views)==5);
    CHECK(cards(*ready).contains(QStringLiteral("长材料"))&&!cards(*pending).contains(QStringLiteral("外部项目")));
    CHECK(!cards(*pending).contains(QStringLiteral("换号材料"))&&!cards(*ready).contains(QStringLiteral("换号材料")));
    // Same actual board, two independent controllers and disjoint durable
    // files. A commits and copies its private board, then pauses. B commits
    // and is ACKed on that *same* actual window. A's old board cannot regress B.
    const auto concurrentScope=[&](int generation,int serial){
        return AnonymousDropScope{true,{choice(10,"fixture-concurrent","并行甲材料",generation,serial),
            choice(11,"fixture-concurrent","并行乙材料",generation,serial)}};
    };
    db.sql("UPDATE wb_cpp_intake_fixture_scope SET account='fixture-concurrent',generation=7,serial=19");
    trusted=concurrentScope(7,19);board->refreshTrustedScope();until([&]{return board->scopeReady();});
    until([&]{return workers.activeCount()==0;});CHECK(count(views)==2&&cards(*ready).empty());
    const auto aSource=incoming/L"并行甲材料.docx",bSource=incoming/L"并行乙材料.docx";
    auto peer=board->peerIntakeForTest();CHECK(peer);
    peer->resize(480,300);peer->show();
    auto* peerConfirm=peer->findChild<QPushButton*>("intakeConfirm");CHECK(peerConfirm);
    CHECK(drop(*pending,{url(aSource)}));until([&]{return panel.phase()==P::choosing;});
    holdSnapshot=true;enteredSnapshot=false;QTest::mouseClick(confirm,Qt::LeftButton);
    until([&]{return enteredSnapshot.load();});
    CHECK(panel.phase()==P::writing&&db.scalar("SELECT count(*) FROM work_files WHERE project_id=10")==1);
    CHECK(peerDrop(*peer,url(bSource)));until([&]{return peer->phase()==P::choosing;});
    QTest::mouseClick(peerConfirm,Qt::LeftButton);until([&]{return peer->phase()!=P::writing;});
    CHECK(peer->phase()==P::completed&&peer->visibleReceipt()&&peer->visibleReceipt()->intakeEventId==7);
    CHECK(cards(*ready)==QStringList{QStringLiteral("并行乙材料")}&&board->scopeReady());
    CHECK(!workers.pendingFor(11)&&db.scalar("SELECT count(*) FROM work_files WHERE project_id=11")==1);
    resumeSnapshot.release();until([&]{return panel.phase()!=P::writing;});
    CHECK(panel.phase()==P::pending&&!panel.visibleReceipt()&&workers.pendingFor(10));
    CHECK(peer->visibleReceipt()&&peer->visibleReceipt()->intakeEventId==7&&board->scopeReady());
    CHECK(cards(*ready)==QStringList{QStringLiteral("并行乙材料")});
    CHECK(db.scalar("SELECT max(id) FROM file_intake_events")==7);
    CHECK(bytes(root/"work"/"WB-10"/aSource.filename())==bytes(aSource)&&bytes(root/"work"/"WB-11"/bSource.filename())==bytes(bSource));
    peer.reset();
    // Exact original committed receipt is queried, not recopied. A new
    // whole-board snapshot now includes B and presents both ready cards.
    CHECK(drop(*ready,{url(aSource)}));until([&]{return panel.phase()==P::choosing;});
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()==P::completed;});
    CHECK(panel.visibleReceipt()&&panel.visibleReceipt()->state==DurableIntakeState::replayed_receipt&&
          panel.visibleReceipt()->intakeEventId==6&&!workers.pendingFor(10));
    CHECK(cards(*ready).size()==2&&cards(*ready).contains(QStringLiteral("并行甲材料"))&&cards(*ready).contains(QStringLiteral("并行乙材料")));
    CHECK(db.scalar("SELECT max(id) FROM file_intake_events")==7);
    // Second timing point: A's actual worker has finished and its already
    // queued GUI callback is held via the fixture-only gate. B's actual
    // duplicate receipt changes the database, then ACKs on the same window.
    // Even before entering adopt, the stale A token must fail locally.
    peer=board->peerIntakeForTest();peer->resize(480,300);peer->show();
    peerConfirm=peer->findChild<QPushButton*>("intakeConfirm");CHECK(peerConfirm);
    CHECK(drop(*ready,{url(aSource)}));until([&]{return panel.phase()==P::choosing;});
    holdGuiProject=10;QTest::mouseClick(confirm,Qt::LeftButton);
    until([&]{return static_cast<bool>(heldGuiReceipt);});
    CHECK(panel.phase()==P::writing&&heldGuiContext==&panel&&workers.pendingFor(10));
    until([&]{return workers.activeCount()==0;});
    CHECK(db.scalar("SELECT max(id) FROM file_intake_events")==8);
    CHECK(peerDrop(*peer,url(bSource)));until([&]{return peer->phase()==P::choosing;});
    QTest::mouseClick(peerConfirm,Qt::LeftButton);until([&]{return peer->phase()==P::completed;});
    CHECK(peer->visibleReceipt()&&peer->visibleReceipt()->intakeEventId==9&&!workers.pendingFor(11));
    CHECK(cards(*ready).contains(QStringLiteral("并行乙材料")));
    auto delayed=std::move(heldGuiReceipt);heldGuiReceipt={};heldGuiContext.clear();
    CHECK(QMetaObject::invokeMethod(&panel,[delayed=std::move(delayed)]() mutable {delayed();},Qt::QueuedConnection));
    until([&]{return panel.phase()==P::pending;});
    CHECK(!panel.visibleReceipt()&&workers.pendingFor(10)&&board->scopeReady());
    CHECK(peer->visibleReceipt()&&peer->visibleReceipt()->intakeEventId==9&&
          cards(*ready).contains(QStringLiteral("并行乙材料")));
    CHECK(db.scalar("SELECT max(id) FROM file_intake_events")==9);
    peer.reset();
    // Re-query the exact already committed duplicate receipt, no new event.
    CHECK(drop(*ready,{url(aSource)}));until([&]{return panel.phase()==P::choosing;});
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()==P::completed;});
    CHECK(panel.visibleReceipt()&&panel.visibleReceipt()->state==DurableIntakeState::replayed_receipt&&
          panel.visibleReceipt()->intakeEventId==8&&!workers.pendingFor(10));
    CHECK(cards(*ready).size()==2&&db.scalar("SELECT max(id) FROM file_intake_events")==9);
    // Real commit/worker snapshot succeeds, then another SQLite connection
    // revokes the OTHER numbered alias during actual GUI modelReset. Preserve
    // legitimate receipt and physical payload; no old-scope success/ACK.
    db.sql("UPDATE projects SET name='3.24回执序号' WHERE id=4");
    db.sql("UPDATE original_site_bindings SET account_username='fixture-concurrent',title='3.24回执序号',source_intake_alias='24回执序号' WHERE project_id=4");
    db.sql("UPDATE projects SET name='24回执序号' WHERE id=8");
    db.sql("UPDATE original_site_bindings SET account_username='fixture-concurrent',title='24回执序号' WHERE project_id=8");
    const auto ordinalOther=[&](int generation,int serial){
        return AnonymousDropScope{true,{choice(4,"fixture-concurrent","3.24回执序号",generation,serial),
            choice(8,"fixture-concurrent","24回执序号",generation,serial),
            choice(10,"fixture-concurrent","并行甲材料",generation,serial),
            choice(11,"fixture-concurrent","并行乙材料",generation,serial)}};
    };
    db.sql("UPDATE wb_cpp_intake_fixture_scope SET account='fixture-concurrent',generation=8,serial=20");
    trusted=ordinalOther(8,20);board->refreshTrustedScope();until([&]{return board->scopeReady();});
    until([&]{return workers.activeCount()==0;});CHECK(count(views)==4&&cards(*ready).size()==2);
    const auto ackSource=incoming/L"24回执序号.docx";
    CHECK(drop(*pending,{url(ackSource)}));until([&]{return panel.phase()==P::choosing;});
    CHECK(list->count()==2&&list->currentRow()==-1);choose(*list,8);
    bool ackInjected=false;
    const auto ackHook=QObject::connect(table->model(),&QAbstractItemModel::modelReset,window,[&]{
        if(!ackInjected&&table->model()->rowCount()>0&&db.scalar("SELECT count(*) FROM work_files WHERE project_id=8")==1){
            db.sql("UPDATE original_site_bindings SET source_intake_alias='' WHERE project_id=4");
            // Hold the actual recovery private backup, not the intake
            // snapshot that already passed and entered this modelReset.
            holdSnapshot=true;enteredSnapshot=false;
            ackInjected=true;
        }
    });
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()==P::pending||panel.phase()==P::completed;});
    QObject::disconnect(ackHook);
    CHECK(ackInjected&&panel.phase()==P::pending&&!panel.visibleReceipt()&&workers.pendingFor(8));
    // A rejected rendered store is immediately suspended. The real
    // recovery snapshot has copied the DB; ordinary same-scope polling
    // must coalesce rather than stop this blocked but useful fresh read.
    until([&]{return enteredSnapshot.load();});
    const auto recoveryCalls=snapshotCalls.load();
    CHECK(count(views)==0&&workers.pendingFor(8));
    board->refreshTrustedScope();board->refreshTrustedScope();
    CHECK(snapshotCalls.load()==recoveryCalls&&workers.pendingFor(8));
    // Hold the genuinely finished recovery's GUI callback as well. Its
    // result must exist (would not if ordinary refresh cancelled it).
    holdRecoveryGui=true;resumeSnapshot.release();
    until([&]{return static_cast<bool>(heldRecoveryGui);});
    CHECK(heldRecoveryContext.data()==board.get()&&workers.pendingFor(8));
    until([&]{return workers.activeCount()==0;});
    // Another connection changes marker before the late GUI delivery;
    // host still supplies the old packet. Never adopt/display those cards.
    db.sql("UPDATE wb_cpp_intake_fixture_scope SET serial=21");
    auto oldRecovery=std::move(heldRecoveryGui);heldRecoveryGui={};heldRecoveryContext.clear();
    CHECK(QMetaObject::invokeMethod(board.get(),[oldRecovery=std::move(oldRecovery)]() mutable {oldRecovery();},Qt::QueuedConnection));
    until([&]{return !board->scopeReady();});
    CHECK(count(views)==0&&!panel.visibleReceipt()&&workers.pendingFor(8));
    CHECK(db.scalar("SELECT max(id) FROM file_intake_events")==10);
    // Restore the exact fixture marker then explicitly refresh. The
    // anonymous provider remains unchanged; only a fresh trusted masked
    // snapshot may restore other valid cards, never repeat A's receipt.
    db.sql("UPDATE wb_cpp_intake_fixture_scope SET serial=20");
    holdRecoveryGui=true;board->refreshTrustedScope();
    // Explicit retry cannot use the generic reader after authority was
    // cleared. It must deliver a new actual observer-backed recovery.
    until([&]{return static_cast<bool>(heldRecoveryGui);});
    CHECK(heldRecoveryContext.data()==board.get()&&!board->scopeReady()&&count(views)==0);
    auto freshRecovery=std::move(heldRecoveryGui);heldRecoveryGui={};heldRecoveryContext.clear();
    CHECK(QMetaObject::invokeMethod(board.get(),[freshRecovery=std::move(freshRecovery)]() mutable {freshRecovery();},Qt::QueuedConnection));
    until([&]{return board->scopeReady()&&count(views)==3&&cards(*ready).size()==2;});
    CHECK(cards(*ready).contains(QStringLiteral("并行甲材料"))&&cards(*ready).contains(QStringLiteral("并行乙材料")));
    CHECK(!cards(*ready).contains(QStringLiteral("24回执序号"))&&workers.pendingFor(8)&&!panel.visibleReceipt());
    const auto ackEvent=db.scalar("SELECT max(id) FROM file_intake_events");
    CHECK(ackEvent==10&&db.scalar("SELECT count(*) FROM work_files WHERE project_id=8")==1);
    CHECK(bytes(root/"work"/"WB-8"/ackSource.filename())==bytes(ackSource));
    // Restore exact evidence and explicitly recover the original committed
    // op. No second copy, event, or status write.
    db.sql("UPDATE original_site_bindings SET source_intake_alias='24回执序号' WHERE project_id=4");
    CHECK(drop(*pending,{url(ackSource)}));until([&]{return panel.phase()==P::choosing;});
    choose(*list,8);QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()==P::completed;});
    CHECK(panel.visibleReceipt()&&panel.visibleReceipt()->state==DurableIntakeState::replayed_receipt&&
          panel.visibleReceipt()->intakeEventId==ackEvent&&!workers.pendingFor(8));
    CHECK(db.scalar("SELECT max(id) FROM file_intake_events")==ackEvent&&db.scalar("SELECT count(*) FROM work_files WHERE project_id=8")==1);
    // The original generic board may retain local rows. New snapshot cannot
    // expose the local/archived fallback even when search is changed.
    db.sql("INSERT INTO projects(id,message_id,batch_id,name) VALUES(9,1,1,'anonymous-local-not-authorized')");
    db.sql("UPDATE wb_cpp_intake_fixture_scope SET account='fixture-concurrent',generation=9,serial=21");
    trusted=ordinalOther(9,21);board->refreshTrustedScope();until([&]{return workers.activeCount()==0;});
    CHECK(count(views)==0&&!board->scopeReady()&&!panel.visibleReceipt());
    search->setText("anonymous-local");QTest::qWait(200);
    CHECK(count(views)==0&&documents->topLevelItemCount()==0);
    CHECK(db.scalar("SELECT count(*) FROM file_intake_events")==10&&db.scalar("SELECT count(*) FROM work_files")==7);
    CHECK(db.scalar("SELECT count(*) FROM delivery_events")==0&&db.scalar("SELECT count(*) FROM original_site_deliveries")==0);
    CHECK(db.scalar("SELECT count(*) FROM projects")==11); // 10 original (two concurrent) + 1 deliberate local-leak fault
    // The wrapper can be destroyed while an actual private snapshot is held.
    // No GUI close waits for it; explicit app-level drain after release.
    holdSnapshot=true;enteredSnapshot=false;
    db.sql("UPDATE wb_cpp_intake_fixture_scope SET generation=10,serial=22");
    trusted=ordinalOther(10,22);board->refreshTrustedScope();until([&]{return enteredSnapshot.load();});
    QElapsedTimer closeTime;closeTime.start();board.reset();
    CHECK(closeTime.elapsed()<5000&&workers.activeCount()>0);
    resumeSnapshot.release();workers.drain();
    std::cout<<"same actual native board viewport: copy, duplicate, explicit ambiguity, lost receipt, scope revoke/swap and local exclusion passed\n";
    return 0;
} catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
