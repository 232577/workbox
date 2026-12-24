#define NOMINMAX
#include <windows.h>
#include <winsqlite/winsqlite3.h>
#include "anonymous_word_drop_widget.hpp"
#include <QApplication>
#include <QDragEnterEvent>
#include <QDropEvent>
#include <QElapsedTimer>
#include <QLabel>
#include <QListWidget>
#include <QMimeData>
#include <QPushButton>
#include <QSemaphore>
#include <QTest>
#include <QTimer>
#include <QUrl>
#include <atomic>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <fstream>
#include <thread>
#include <chrono>
#include <cstring>
#include <iterator>
#include <utility>

using namespace workbox::prototype;
using P=AnonymousDropPhase;
namespace fs=std::filesystem;
#define CHECK(x) do { if(!(x))throw std::runtime_error(#x); } while(0)

static std::atomic_bool holdCopy=false,enteredCopy=false,loseReadback=false;
static QSemaphore resumeCopy;
namespace workbox::prototype {
bool ordinaryStageTestFalseRenameReceipt() noexcept { return false; }
bool anonymousQtDropTestLoseReadback() noexcept{return loseReadback.exchange(false);}
bool ordinaryStageTestCopyProgress() noexcept {
    if(!holdCopy.exchange(false))return true;
    enteredCopy.store(true);
    return resumeCopy.tryAcquire(1,20000); // actual stage hash/copy pauses only in test
}
}

struct Db {
    sqlite3* db{};
    Db() { CHECK(sqlite3_open_v2("fixture.sqlite",&db,SQLITE_OPEN_READWRITE|SQLITE_OPEN_PRIVATECACHE,nullptr)==SQLITE_OK); }
    ~Db(){sqlite3_close(db);}
    void sql(const char* s){CHECK(sqlite3_exec(db,s,nullptr,nullptr,nullptr)==SQLITE_OK);}
    int scalar(const char* s){
        sqlite3_stmt* raw=nullptr;
        CHECK(sqlite3_prepare_v2(db,s,-1,&raw,nullptr)==SQLITE_OK);
        std::unique_ptr<sqlite3_stmt,decltype(&sqlite3_finalize)> q(raw,sqlite3_finalize);
        CHECK(sqlite3_step(q.get())==SQLITE_ROW);
        return sqlite3_column_int(q.get(),0);
    }
};
template<class F> void until(F&& test,int max=12000) {
    QElapsedTimer t;t.start();
    while(!test()&&t.elapsed()<max)QTest::qWait(10);
    CHECK(test());
}
bool drop(AnonymousWordDropWidget& w,const QList<QUrl>& urls) {
    QMimeData mime;mime.setUrls(urls);
    const auto actions=Qt::CopyAction|Qt::MoveAction;
    QDragEnterEvent enter(QPoint(8,8),actions,&mime,Qt::LeftButton,Qt::NoModifier);
    QApplication::sendEvent(&w,&enter);
    QDropEvent event(QPointF(8,8),actions,&mime,Qt::LeftButton,Qt::NoModifier);
    QApplication::sendEvent(&w,&event);
    if(event.isAccepted()) CHECK(enter.isAccepted() && event.dropAction()==Qt::CopyAction);
    return event.isAccepted();
}
QUrl url(const fs::path& path){return QUrl::fromLocalFile(QString::fromStdWString(path.wstring()));}

static std::string bytes(const fs::path& p) {
    std::ifstream f(p,std::ios::binary);CHECK(f);
    return {std::istreambuf_iterator<char>(f),std::istreambuf_iterator<char>()};
}
static void put(const fs::path& p,const std::string& b) {
    std::ofstream f(p,std::ios::binary);f<<b;f.close();CHECK(f);
}
static FILETIME mtime(const fs::path& p) {
    HANDLE h=CreateFileW(p.c_str(),FILE_READ_ATTRIBUTES,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr);
    CHECK(h!=INVALID_HANDLE_VALUE);
    FILETIME t{};const bool ok=GetFileTime(h,nullptr,nullptr,&t)!=0;CloseHandle(h);CHECK(ok);return t;
}
static void mtime(const fs::path& p,FILETIME t) {
    HANDLE h=CreateFileW(p.c_str(),FILE_WRITE_ATTRIBUTES,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr);
    CHECK(h!=INVALID_HANDLE_VALUE);const bool ok=SetFileTime(h,nullptr,nullptr,&t)!=0;CloseHandle(h);CHECK(ok);
}
static bool sameTime(FILETIME a,FILETIME b) {return a.dwLowDateTime==b.dwLowDateTime && a.dwHighDateTime==b.dwHighDateTime;}

int main(int argc,char** argv) try {
    QApplication app(argc,argv);
    const auto root=fs::current_path();
    CHECK(root.filename().wstring().starts_with(L"cpp-intake-fixture-"));
    AnonymousDropScope scope{true,{}};
    auto task=[&](int n,const char* title){
        scope.tasks.push_back({n,"fixture-material","task-"+std::to_string(n),title,"r1",1,7,1,1});
    };
    task(1,"压测材料");task(2,"同名材料");task(3,"同名材料");task(5,"过期材料");
    task(7,"回执恢复");task(8,"独立材料");task(9,"候选集合变动");task(10,"别名候选");
    task(11,"原样替换");task(12,"内容变更");task(13,"取消材料");task(14,"后台换号");task(15,"关闭界面");task(16,"退出排空");
    task(17,"并行外层");task(18,"并行内层");
    task(19,"3.24脉匿名项目");task(20,"24脉匿名项目");task(21,"3.24千瓦匿名项目");task(22,"3.24独立编号");
    task(23,"3.24轮次材料");scope.tasks.back().remoteRound=2;task(24,"24轮次材料");
    // Foreign tasks 4 and 6 are intentionally not in the trusted packet.
    AnonymousDropWorkers workers;
    auto provider=[&]()->std::optional<AnonymousDropScope>{return scope;};
    AnonymousWordDropWidget panel(root,provider,workers);
    panel.resize(550,370);panel.show();
    QTest::qWait(50);
    auto* list=panel.findChild<QListWidget*>("intakeCandidates");
    auto* confirm=panel.findChild<QPushButton*>("intakeConfirm");
    auto* cancel=panel.findChild<QPushButton*>("intakeCancel");
    auto* status=panel.findChild<QLabel*>("intakeStatus");
    CHECK(list&&confirm&&cancel&&status);
    const auto incoming=root/"incoming";
    const auto large=incoming/L"压测材料(1).docx",ambiguous=incoming/L"同名材料.docx";
    CHECK(fs::file_size(large)>2*65536);
    Db checker;
    auto untouched=[&] {
        CHECK(checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops")==0);
        CHECK(checker.scalar("SELECT count(*) FROM work_files")==0);
        CHECK(checker.scalar("SELECT count(*) FROM file_intake_events")==0);
    };
    // Non-supported drag paths have no writes, even when the URL is real.
    CHECK(!drop(panel,{url(incoming/"unsupported.zip")}));
    CHECK(!drop(panel,{QUrl("https://example.invalid/file.docx")}));
    CHECK(!drop(panel,{url(large),url(ambiguous)}));
    untouched();
    CHECK(drop(panel,{url(incoming/L"压测材料.docx")})); // fixture directory with docx suffix
    until([&]{return panel.phase()==P::refused;});
    untouched();
    CHECK(drop(panel,{url(incoming/L"无权项目.docx")}));
    until([&]{return panel.phase()==P::refused;});
    CHECK(list->count()==0);untouched();

    // Missing ordinal proof cannot preselect the separate exact namesake.
    const auto numbered=incoming/L"24脉匿名项目(1).docx";
    for(const auto& ordinalFile:{numbered,incoming/L"24脉匿名项目.docx",incoming/L"24独立编号.docx"}) {
        CHECK(drop(panel,{url(ordinalFile)}));until([&]{return panel.phase()!=P::reviewing;});
        CHECK(panel.phase()==P::refused&&list->count()==0&&!confirm->isEnabled()&&!panel.visibleReceipt());
        CHECK(status->text().contains(QStringLiteral("编号待核对")));untouched();
    }
    CHECK(drop(panel,{url(incoming/L"24轮次材料.docx")}));until([&]{return panel.phase()!=P::reviewing;});
    CHECK(panel.phase()==P::refused&&list->count()==0&&!confirm->isEnabled());untouched();
    checker.sql("UPDATE original_site_bindings SET source_copy_alias='24脉匿名项目' WHERE project_id=19");
    CHECK(drop(panel,{url(numbered)}));until([&]{return panel.phase()!=P::reviewing;});
    CHECK(panel.phase()==P::refused&&list->count()==0);untouched();
    checker.sql("UPDATE original_site_bindings SET source_copy_alias=NULL WHERE project_id=19");
    checker.sql("INSERT INTO project_name_aliases(project_id,name,normalized_name,operation_id) VALUES(19,'24脉匿名项目','24脉匿名项目','old-local')");
    CHECK(drop(panel,{url(numbered)}));until([&]{return panel.phase()!=P::reviewing;});
    CHECK(panel.phase()==P::refused&&list->count()==0);untouched();
    checker.sql("DELETE FROM project_name_aliases WHERE project_id=19 AND operation_id='old-local'");
    // Literal decimal and full tagged title remain unchanged.
    CHECK(drop(panel,{url(incoming/L"3.24千瓦匿名项目.docx")}));
    until([&]{return panel.phase()==P::choosing;});
    CHECK(list->count()==1&&list->item(0)->text().contains(QStringLiteral("项目 21")));
    QTest::mouseClick(cancel,Qt::LeftButton);untouched();
    CHECK(drop(panel,{url(incoming/L"3.24脉匿名项目.docx")}));
    until([&]{return panel.phase()==P::choosing;});
    CHECK(list->count()==1&&list->item(0)->text().contains(QStringLiteral("项目 19")));
    QTest::mouseClick(cancel,Qt::LeftButton);untouched();
    // Explicit stored alias allows both IDs only as manual choices.
    // Withdrawing the alias before confirmation invalidates the earlier picker.
    checker.sql("UPDATE original_site_bindings SET source_intake_alias='24脉匿名项目' WHERE project_id=19");
    CHECK(drop(panel,{url(numbered)}));until([&]{return panel.phase()==P::choosing;});
    CHECK(list->count()==2&&list->currentRow()==-1&&!confirm->isEnabled());
    CHECK(list->item(0)->text().contains(QStringLiteral("项目 19"))&&list->item(1)->text().contains(QStringLiteral("项目 20")));
    list->setCurrentRow(0);CHECK(confirm->isEnabled());
    checker.sql("UPDATE original_site_bindings SET source_intake_alias='' WHERE project_id=19");
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()!=P::writing;});
    CHECK(panel.phase()==P::refused&&!panel.visibleReceipt());untouched();
    checker.sql("UPDATE original_site_bindings SET source_intake_alias='24脉匿名项目' WHERE project_id=19");

    CHECK(drop(panel,{url(ambiguous)}));
    until([&]{return panel.phase()==P::choosing;});
    CHECK(list->count()==2 && list->currentRow()==-1 && !confirm->isEnabled());
    CHECK(list->item(0)->text().contains(QStringLiteral("项目 2")) &&
          list->item(1)->text().contains(QStringLiteral("项目 3")));
    CHECK(!list->item(0)->text().contains(QStringLiteral("项目 4")) &&
          !list->item(1)->text().contains(QStringLiteral("项目 4")));
    CHECK(status->text().contains(QStringLiteral("歧义")));
    QTest::mouseClick(cancel,Qt::LeftButton);
    CHECK(panel.phase()==P::cancelled);untouched();

    // Real drag event with the WeChat download suffix. A test-only semaphore
    // pauses the real backend at its copy chunk while the GUI timer keeps firing.
    CHECK(drop(panel,{url(large)}));
    until([&]{return panel.phase()==P::choosing;});
    CHECK(list->count()==1 && confirm->isEnabled());
    holdCopy=true; enteredCopy=false;
    int pulses=0; QTimer timer; timer.setInterval(5);
    QObject::connect(&timer,&QTimer::timeout,&panel,[&]{++pulses;});
    timer.start(); QTest::mouseClick(confirm,Qt::LeftButton);
    until([&]{return enteredCopy.load();});
    CHECK(panel.phase()==P::writing && cancel->isEnabled());
    const int prior=pulses;
    until([&]{return pulses>prior+2;},3000);
    CHECK(panel.phase()==P::writing && !panel.visibleReceipt());
    // Reservation is durable but no copied work file or success status yet.
    CHECK(checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE phase='reserved'")==1);
    CHECK(checker.scalar("SELECT count(*) FROM work_files")==0);
    resumeCopy.release();timer.stop();
    until([&]{return panel.phase()==P::completed || panel.phase()==P::pending || panel.phase()==P::refused;});
    CHECK(panel.phase()==P::completed);
    auto first=panel.visibleReceipt(); CHECK(first && first->kind==IntakeReceiptKind::copied && first->workFileId==1 && first->intakeEventId==1);
    CHECK(status->text().contains(QStringLiteral("收件成功")) && status->text().contains(QStringLiteral("待交付")) &&
          status->text().contains(QStringLiteral("材料 1")));
    CHECK(checker.scalar("SELECT count(*) FROM work_files WHERE project_id=1")==1);
    CHECK(checker.scalar("SELECT count(*) FROM projects WHERE id=1 AND status='待交付'")==1);

    CHECK(drop(panel,{url(large)}));
    until([&]{return panel.phase()==P::choosing;});QTest::mouseClick(confirm,Qt::LeftButton);
    until([&]{return panel.phase()==P::completed || panel.phase()==P::pending || panel.phase()==P::refused;});
    CHECK(panel.phase()==P::completed && status->text().contains(QStringLiteral("重复材料已识别")));
    const auto duplicate=panel.visibleReceipt();CHECK(duplicate && duplicate->kind==IntakeReceiptKind::duplicate &&
        duplicate->workFileId==first->workFileId && duplicate->intakeEventId!=first->intakeEventId);
    CHECK(checker.scalar("SELECT count(*) FROM work_files WHERE project_id=1")==1);
    CHECK(checker.scalar("SELECT count(*) FROM file_intake_events WHERE status='duplicate' AND project_id=1")==1);

    CHECK(drop(panel,{url(ambiguous)}));
    until([&]{return panel.phase()==P::choosing;});
    CHECK(list->count()==2 && !confirm->isEnabled());
    QTest::mouseClick(list->viewport(),Qt::LeftButton,Qt::NoModifier,list->visualItemRect(list->item(1)).center());
    CHECK(list->currentRow()==1&&confirm->isEnabled());
    QTest::mouseClick(confirm,Qt::LeftButton);
    until([&]{return panel.phase()==P::completed || panel.phase()==P::pending || panel.phase()==P::refused;});
    CHECK(panel.phase()==P::completed && checker.scalar("SELECT count(*) FROM work_files WHERE project_id=3")==1);
    CHECK(checker.scalar("SELECT count(*) FROM work_files WHERE project_id IN(2,4)")==0);

    // No selection survives a change to the trusted packet and fixture authority.
    CHECK(drop(panel,{url(incoming/L"过期材料.docx")}));
    until([&]{return panel.phase()==P::choosing;});
    checker.sql("UPDATE wb_cpp_intake_fixture_scope SET serial=8 WHERE singleton=1");
    for(auto& t:scope.tasks)t.observationSerial=8;
    QTest::mouseClick(confirm,Qt::LeftButton);
    CHECK(panel.phase()==P::refused);
    CHECK(checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id=5")==0);
    CHECK(list->count()==0 && !panel.visibleReceipt());
    auto decide=[&](const fs::path& file){
        CHECK(drop(panel,{url(file)}));until([&]{return panel.phase()==P::choosing;});
        CHECK(confirm->isEnabled());QTest::mouseClick(confirm,Qt::LeftButton);
        until([&]{return panel.phase()!=P::writing;});
    };

    // Actual commit followed by unavailable board readback: another project
    // can proceed, but same-project redrop queries the original operation ID.
    loseReadback=true;
    decide(incoming/L"回执恢复.docx");
    CHECK(panel.phase()==P::pending && !panel.visibleReceipt());
    auto recovery=workers.pendingFor(7);
    CHECK(recovery && recovery->receipt.state==DurableIntakeState::committed &&
          recovery->receipt.workFileId==3 && recovery->receipt.intakeEventId==4);
    CHECK(recovery->request.operationId.size()==32);
    // A different drop source with byte-identical content is NOT this pending
    // original request; checking an old receipt must never claim new intake.
    decide(root/"incoming-redrop"/L"回执恢复.docx");
    CHECK(panel.phase()==P::pending && !panel.visibleReceipt() &&
          status->text().contains(QStringLiteral("未接收新文件")));
    CHECK(checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id=7")==1);

    // The committed historical receipt does not establish actual physical
    // target bytes. Simulate loss, preserving the original file elsewhere.
    const auto target7=root/"work"/"WB-7"/L"回执恢复.docx";
    const auto saved7=target7.parent_path()/"old-target.saved";
    const auto oldProof=fingerprintOrdinaryWord(target7);CHECK(oldProof);
    const auto oldBytes7=bytes(target7);const auto oldTime7=mtime(target7);
    auto lookupBlocked=[&]{
        decide(incoming/L"回执恢复.docx");
        CHECK(panel.phase()==P::pending && !panel.visibleReceipt() && workers.pendingFor(7));
        CHECK(status->text().contains(QStringLiteral("本地材料字节待核对")));
        CHECK(checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id=7")==1);
        CHECK(checker.scalar("SELECT count(*) FROM file_intake_events WHERE project_id=7")==1);
    };
    fs::rename(target7,saved7);
    CHECK(!fs::exists(target7)&&bytes(saved7)==oldBytes7);
    lookupBlocked();
    decide(incoming/L"独立材料.docx");
    CHECK(panel.phase()==P::completed && workers.pendingFor(7));
    fs::rename(saved7,target7);
    // Equal size+mtime, preserved file ID but wrong actual hash.
    auto corrupt7=oldBytes7;corrupt7.back()^=1;
    put(target7,corrupt7);mtime(target7,oldTime7);
    const auto corruptProof=fingerprintOrdinaryWord(target7);
    CHECK(corruptProof&&corruptProof->identity==oldProof->identity&&corruptProof->mtimeNs==oldProof->mtimeNs&&
          corruptProof->bytes==oldProof->bytes&&corruptProof->sha256!=oldProof->sha256);
    lookupBlocked();
    // Equal bytes+mtime, new file ID while old file is preserved.
    put(target7,oldBytes7);mtime(target7,oldTime7);
    fs::rename(target7,saved7);put(target7,oldBytes7);mtime(target7,oldTime7);
    const auto replacementProof=fingerprintOrdinaryWord(target7);
    CHECK(replacementProof&&replacementProof->identity!=oldProof->identity&&replacementProof->sha256==oldProof->sha256&&
          replacementProof->mtimeNs==oldProof->mtimeNs);
    lookupBlocked();CHECK(bytes(saved7)==oldBytes7 && bytes(target7)==oldBytes7);
    CHECK(fs::remove(target7));fs::rename(saved7,target7);
    // Unknown ADS is not a valid receipt payload and must not be deleted by lookup.
    const auto ads7=fs::path(target7.native()+L":fixture-receipt-ads");
    put(ads7,"keep");mtime(target7,oldTime7);lookupBlocked();
    CHECK(bytes(ads7)=="keep"&&bytes(target7)==oldBytes7);
    CHECK(DeleteFileW(ads7.c_str()));mtime(target7,oldTime7); // test-owned ADS cleanup only
    CHECK(fingerprintOrdinaryWord(target7)==oldProof);
    decide(incoming/L"回执恢复.docx");
    CHECK(panel.phase()==P::completed && status->text().contains(QStringLiteral("原收件回执已核对")));
    const auto recovered=panel.visibleReceipt();
    CHECK(recovered && recovered->state==DurableIntakeState::replayed_receipt &&
          recovered->workFileId==3 && recovered->intakeEventId==4);
    CHECK(!workers.pendingFor(7) && checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id=7")==1);
    CHECK(checker.scalar("SELECT count(*) FROM file_intake_events WHERE project_id=7")==1);

    // Explicit host authority refresh also clears completed IDs/status.
    checker.sql("UPDATE wb_cpp_intake_fixture_scope SET serial=9 WHERE singleton=1");
    for(auto& t:scope.tasks)t.observationSerial=9;
    panel.refreshTrustedScope();
    CHECK(panel.phase()==P::refused && !panel.visibleReceipt() && list->count()==0 &&
          !status->text().contains(QStringLiteral("回执已核对")));

    // Alter actual candidate data without updating observationSerial.
    // First a hidden name changes only ambiguity; then an added visible match
    // changes the complete set. Neither can reuse the original approval.
    const auto changing=incoming/L"候选集合变动.docx";
    CHECK(drop(panel,{url(changing)}));until([&]{return panel.phase()==P::choosing;});
    CHECK(list->count()==1 && confirm->isEnabled());
    checker.sql("INSERT INTO project_name_aliases(project_id,name,normalized_name,operation_id) VALUES(6,'候选集合变动','候选集合变动','fixture-hidden')");
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()!=P::writing;});
    CHECK(panel.phase()==P::refused && status->text().contains(QStringLiteral("已变化")));
    CHECK(drop(panel,{url(changing)}));until([&]{return panel.phase()==P::choosing;});
    CHECK(list->count()==1 && !confirm->isEnabled());list->setCurrentRow(0);
    checker.sql("INSERT INTO project_name_aliases(project_id,name,normalized_name,operation_id) VALUES(10,'候选集合变动','候选集合变动','fixture-visible')");
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()!=P::writing;});
    CHECK(panel.phase()==P::refused && checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id IN(9,10)")==0);

    // A packet with swapped project IDs must not show the other actual
    // authenticated task's title as a candidate. Restore the fixture packet.
    auto findId=[&](int n)->AnonymousIntakeChoice&{for(auto& t:scope.tasks)if(t.projectId==n)return t;throw std::runtime_error("task absent");};
    auto& a=findId(11);auto& b=findId(12);
    std::swap(a.projectId,b.projectId);
    CHECK(drop(panel,{url(incoming/L"原样替换.docx")}));
    until([&]{return panel.phase()!=P::reviewing;});
    CHECK(panel.phase()==P::refused && list->count()==0);std::swap(a.projectId,b.projectId);

    // Original dropped source is physically displaced during approval.
    // Preserve both old and new same-byte files, preserve mtime, detect ID.
    const auto replaced=incoming/L"原样替换.docx";
    const auto oldFile=incoming/L"原样替换.saved",newFile=incoming/L"原样替换.new";
    const auto originalFingerprint=fingerprintOrdinaryWord(replaced);
    CHECK(originalFingerprint);
    CHECK(drop(panel,{url(replaced)}));until([&]{return panel.phase()==P::choosing;});
    const auto before=bytes(replaced);const auto t=mtime(replaced);
    put(newFile,before);mtime(newFile,t);fs::rename(replaced,oldFile);fs::rename(newFile,replaced);
    const auto newFingerprint=fingerprintOrdinaryWord(replaced);
    CHECK(newFingerprint && newFingerprint->identity!=originalFingerprint->identity &&
        newFingerprint->sha256==originalFingerprint->sha256 && sameTime(mtime(replaced),t));
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()!=P::writing;});
    CHECK(panel.phase()==P::refused && bytes(oldFile)==before && bytes(replaced)==before);
    // The core layer also rejects that approved identity if a caller's second
    // preflight and its eventual held-stage open are separated by a swap.
    OrdinaryFileStage probe;
    OrdinaryStageRequest staleSourceRequest{replaced,root/"work"/"WB-11",originalFingerprint->bytes,
        originalFingerprint->sha256,"10000000000000000000000000000111",originalFingerprint};
    CHECK(probe.prepare(staleSourceRequest,[](const auto&){return true;})==OrdinaryStageResult::bad_evidence_or_read);
    CHECK(fs::is_empty(staleSourceRequest.directory));

    const auto modified=incoming/L"内容变更.docx",backup=incoming/L"内容变更.saved";
    CHECK(drop(panel,{url(modified)}));until([&]{return panel.phase()==P::choosing;});
    auto oldBytes=bytes(modified);const auto oldTime=mtime(modified);
    put(backup,oldBytes);auto wrongBytes=oldBytes;wrongBytes.back()^=1;put(modified,wrongBytes);mtime(modified,oldTime);
    CHECK(sameTime(mtime(modified),oldTime)&&fs::file_size(modified)==oldBytes.size());
    QTest::mouseClick(confirm,Qt::LeftButton);until([&]{return panel.phase()!=P::writing;});
    CHECK(panel.phase()==P::refused&&bytes(backup)==oldBytes&&bytes(modified)==wrongBytes);
    CHECK(checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id IN(11,12)")==0);

    // User cancellation while COPY hook is blocked leaves the reserved op,
    // not a false successful/cancelled-with-no-state receipt.
    const auto cancellable=incoming/L"取消材料.docx";
    CHECK(drop(panel,{url(cancellable)}));until([&]{return panel.phase()==P::choosing;});
    holdCopy=true;enteredCopy=false;QTest::mouseClick(confirm,Qt::LeftButton);
    until([&]{return enteredCopy.load();});
    QTest::mouseClick(cancel,Qt::LeftButton);CHECK(panel.phase()==P::writing);
    resumeCopy.release();until([&]{return panel.phase()!=P::writing;});
    CHECK(panel.phase()==P::pending && workers.pendingFor(13) && !panel.visibleReceipt());
    CHECK(checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id=13 AND phase='reserved'")==1);
    decide(cancellable);CHECK(panel.phase()==P::pending);
    CHECK(checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id=13")==1);

    const auto switched=incoming/L"后台换号.docx";
    CHECK(drop(panel,{url(switched)}));until([&]{return panel.phase()==P::choosing;});
    holdCopy=true;enteredCopy=false;QTest::mouseClick(confirm,Qt::LeftButton);
    until([&]{return enteredCopy.load();});
    checker.sql("UPDATE wb_cpp_intake_fixture_scope SET serial=10 WHERE singleton=1");
    for(auto& x:scope.tasks)x.observationSerial=10;
    panel.refreshTrustedScope();
    CHECK(panel.phase()==P::writing && !panel.visibleReceipt() && list->count()==0);
    resumeCopy.release();until([&]{return panel.phase()!=P::writing;});
    CHECK(panel.phase()==P::pending && workers.pendingFor(14) && !panel.visibleReceipt());
    decide(switched);CHECK(panel.phase()==P::pending);
    CHECK(checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id=14 AND phase='reserved'")==1);

    // Two live widgets share the host active-project gate. A second same
    // project is rejected without reserving while a real copy is paused; a
    // different project really commits before that paused copy can resume.
    {
        AnonymousWordDropWidget outer(root,provider,workers),inner(root,provider,workers);
        outer.resize(450,350);inner.resize(450,350);outer.show();inner.show();QTest::qWait(30);
        const auto a=incoming/L"并行外层.docx",b=incoming/L"并行内层.docx";
        CHECK(drop(outer,{url(a)}));until([&]{return outer.phase()==P::choosing;});
        holdCopy=true;enteredCopy=false;
        QTest::mouseClick(outer.findChild<QPushButton*>("intakeConfirm"),Qt::LeftButton);
        until([&]{return enteredCopy.load();});
        CHECK(workers.hasActive(17)&&outer.phase()==P::writing);
        CHECK(drop(inner,{url(a)}));until([&]{return inner.phase()==P::choosing;});
        QTest::mouseClick(inner.findChild<QPushButton*>("intakeConfirm"),Qt::LeftButton);
        CHECK(inner.phase()==P::pending && checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id=17")==1);
        CHECK(checker.scalar("SELECT count(*) FROM work_files WHERE project_id=17")==0);
        CHECK(drop(inner,{url(b)}));until([&]{return inner.phase()==P::choosing;});
        QTest::mouseClick(inner.findChild<QPushButton*>("intakeConfirm"),Qt::LeftButton);
        until([&]{return inner.phase()!=P::writing;},12000);
        CHECK(inner.phase()==P::completed && outer.phase()==P::writing && workers.hasActive(17));
        CHECK(inner.visibleReceipt()&&inner.visibleReceipt()->workFileId==5);
        CHECK(checker.scalar("SELECT count(*) FROM work_files WHERE project_id=17")==0);
        resumeCopy.release();until([&]{return outer.phase()!=P::writing;});
        CHECK(outer.phase()==P::completed&&outer.visibleReceipt()&&outer.visibleReceipt()->workFileId==6);
    }

    // Known stored spelling is still deliberate confirmation. Held bytes and
    // durable receipt identify project 19, not the literal namesake 20.
    for(int attempt=0;attempt<2;++attempt) {
        CHECK(drop(panel,{url(numbered)}));until([&]{return panel.phase()==P::choosing;});
        CHECK(list->count()==2&&list->currentRow()==-1&&!confirm->isEnabled());
        list->setCurrentRow(0);QTest::mouseClick(confirm,Qt::LeftButton);
        until([&]{return panel.phase()!=P::writing;});
        CHECK(panel.phase()==P::completed&&panel.visibleReceipt()&&panel.visibleReceipt()->workFileId==7);
        CHECK(panel.visibleReceipt()->kind==(attempt==0?IntakeReceiptKind::copied:IntakeReceiptKind::duplicate));
        CHECK(checker.scalar("SELECT count(*) FROM work_files WHERE project_id=19")==1);
        CHECK(checker.scalar("SELECT count(*) FROM work_files WHERE project_id IN(20,21,22)")==0);
        CHECK(bytes(root/"work"/"WB-19"/numbered.filename())==bytes(numbered));
    }

    // Explicit exact candidate 20 was approved while the other alias was
    // current. The same actual held copy now loses that other evidence.
    // No business receipt or new material, original source and previous target
    // survive; restore of alias still cannot silently replay the reserved op.
    CHECK(drop(panel,{url(numbered)}));until([&]{return panel.phase()==P::choosing;});
    CHECK(list->count()==2&&list->currentRow()==-1);list->setCurrentRow(1);
    holdCopy=true;enteredCopy=false;QTest::mouseClick(confirm,Qt::LeftButton);
    until([&]{return enteredCopy.load();});
    CHECK(checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id=20 AND phase='reserved'")==1);
    const auto ordinalOriginal=bytes(numbered);
    checker.sql("UPDATE original_site_bindings SET source_intake_alias='' WHERE project_id=19");
    resumeCopy.release();until([&]{return panel.phase()!=P::writing;});
    CHECK(panel.phase()==P::pending&&!panel.visibleReceipt()&&workers.pendingFor(20));
    CHECK(checker.scalar("SELECT count(*) FROM work_files WHERE project_id=20")==0);
    CHECK(checker.scalar("SELECT count(*) FROM file_intake_events WHERE project_id=20")==0);
    CHECK(bytes(numbered)==ordinalOriginal&&bytes(root/"work"/"WB-19"/numbered.filename())==ordinalOriginal);
    CHECK(fs::is_empty(root/"work"/"WB-20"));
    // Pending operation cannot be replayed through a stale approval while
    // the alias is withdrawn; no new op and no erroneous visible success.
    CHECK(drop(panel,{url(numbered)}));until([&]{return panel.phase()!=P::reviewing;});
    CHECK(panel.phase()==P::refused&&!panel.visibleReceipt()&&workers.pendingFor(20));
    CHECK(checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id=20")==1);
    checker.sql("UPDATE original_site_bindings SET source_intake_alias='24脉匿名项目' WHERE project_id=19");
    CHECK(drop(panel,{url(numbered)}));until([&]{return panel.phase()==P::choosing;});
    list->setCurrentRow(1);QTest::mouseClick(confirm,Qt::LeftButton);
    until([&]{return panel.phase()!=P::writing;});
    CHECK(panel.phase()==P::pending&&!panel.visibleReceipt());
    CHECK(checker.scalar("SELECT count(*) FROM wb_cpp_ordinary_intake_ops WHERE project_id=20")==1);
    CHECK(checker.scalar("SELECT count(*) FROM file_intake_events WHERE project_id=20")==0);

    // Destroy a QWidget during real copying. Host owns the worker/results;
    // no main-thread join in the widget destructor.
    until([&]{return workers.activeCount()==0;});
    {
        auto another=std::make_unique<AnonymousWordDropWidget>(root,provider,workers);
        another->resize(400,300);another->show();QTest::qWait(30);
        CHECK(drop(*another,{url(incoming/L"关闭界面.docx")}));
        until([&]{return another->phase()==P::choosing;});
        holdCopy=true;enteredCopy=false;
        QTest::mouseClick(another->findChild<QPushButton*>("intakeConfirm"),Qt::LeftButton);
        until([&]{return enteredCopy.load();});
        QElapsedTimer destroy;destroy.start();another.reset();
        CHECK(destroy.elapsed()<3000 && workers.activeCount()>0);
        resumeCopy.release();until([&]{return workers.activeCount()==0;});
        CHECK(workers.pendingFor(15) && workers.pendingFor(15)->receipt.state==DurableIntakeState::pending);
    }
    // A second live worker is drained only at the host's explicit shutdown.
    {
        auto another=std::make_unique<AnonymousWordDropWidget>(root,provider,workers);
        another->resize(400,300);another->show();QTest::qWait(30);
        CHECK(drop(*another,{url(incoming/L"退出排空.docx")}));
        until([&]{return another->phase()==P::choosing;});
        holdCopy=true;enteredCopy=false;
        QTest::mouseClick(another->findChild<QPushButton*>("intakeConfirm"),Qt::LeftButton);
        until([&]{return enteredCopy.load();});
        another.reset();
        std::thread release([]{std::this_thread::sleep_for(std::chrono::milliseconds(100));resumeCopy.release();});
        workers.drain();release.join();
        CHECK(workers.activeCount()==0 && workers.pendingFor(16) &&
              workers.pendingFor(16)->receipt.state==DurableIntakeState::pending);
    }
    scope.complete=false;panel.refreshTrustedScope();
    CHECK(!drop(panel,{url(incoming/L"过期材料.docx")}));
    CHECK(checker.scalar("SELECT count(*) FROM work_files")==7);
    CHECK(checker.scalar("SELECT count(*) FROM file_intake_events")==9);
    std::cout<<"anonymous Qt real drag/drop, choice, background copy, duplicate and board readback passed\n";
    return 0;
} catch(const std::exception& e) {
    resumeCopy.release(); std::cerr<<e.what()<<'\n';return 1;
}
