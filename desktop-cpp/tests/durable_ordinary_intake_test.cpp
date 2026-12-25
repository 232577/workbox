#define NOMINMAX
#include <windows.h>
#include <winsqlite/winsqlite3.h>
#include "durable_ordinary_intake.hpp"
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <string_view>
#include <stdexcept>
#include <cstring>
#include <functional>
#include <utility>

using namespace workbox::prototype;
namespace fs = std::filesystem;
using S = DurableIntakeState;
#define CHECK(x) do { if (!(x)) throw std::runtime_error(#x); } while (0)
static std::stop_source* cancelAtActualRename=nullptr;
static std::function<void()> duringCopy;
namespace workbox::prototype {
bool ordinaryStageTestCopyProgress() noexcept {
    if (!duringCopy) return true;
    // one-shot: nested intake on another connection copies real bytes too
    auto once=std::exchange(duringCopy,std::function<void()>{});
    try { once(); return true; } catch(...) { return false; }
}
bool ordinaryStageTestFalseRenameReceipt() noexcept {
    if (cancelAtActualRename) cancelAtActualRename->request_stop();
    return false;
}
}
static int refuseRollback(void*, int action,const char* detail,const char*,const char*,const char*) {
    return action==SQLITE_TRANSACTION && detail && !std::strcmp(detail,"ROLLBACK") ? SQLITE_DENY : SQLITE_OK;
}
struct Database {
    sqlite3* db{};
    Database() {
        CHECK(sqlite3_open_v2("fixture.sqlite",&db,SQLITE_OPEN_READWRITE|SQLITE_OPEN_FULLMUTEX,nullptr)==SQLITE_OK);
        sql("PRAGMA foreign_keys=ON;PRAGMA synchronous=FULL");
    }
    ~Database() { if(db) sqlite3_close(db); }
    void close() { CHECK(sqlite3_close(db)==SQLITE_OK); db=nullptr; }
    void sql(const char* s) { CHECK(sqlite3_exec(db,s,nullptr,nullptr,nullptr)==SQLITE_OK); }
    void denied(const char* s) { CHECK(sqlite3_exec(db,s,nullptr,nullptr,nullptr)==SQLITE_CONSTRAINT); }
};
std::string id(unsigned n) {
    constexpr char hex[]="0123456789abcdef";
    std::string s(32,'0');
    for (auto i=s.size();n&&i;n>>=4) s[--i]=hex[n&15];
    return s;
}
AnonymousIntakeChoice choice(int n) {
    return {n,"fixture-material","task-"+std::to_string(n),"fixture project "+std::to_string(n),"r1",1,7,1,1};
}
std::string data(const fs::path& p) {
    std::ifstream in(p,std::ios::binary); CHECK(in);
    return {std::istreambuf_iterator<char>(in),std::istreambuf_iterator<char>()};
}

// Helpers act only on files whose anonymous test directory is checked below.
static FILETIME filetime(const fs::path& p) {
    HANDLE h=CreateFileW(p.c_str(),FILE_READ_ATTRIBUTES,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr);
    CHECK(h!=INVALID_HANDLE_VALUE);
    FILETIME t{}; const bool ok=GetFileTime(h,nullptr,nullptr,&t)!=0; CloseHandle(h); CHECK(ok); return t;
}
static void setFiletime(const fs::path& p,FILETIME t) {
    HANDLE h=CreateFileW(p.c_str(),FILE_WRITE_ATTRIBUTES,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr);
    CHECK(h!=INVALID_HANDLE_VALUE); const bool ok=SetFileTime(h,nullptr,nullptr,&t)!=0; CloseHandle(h); CHECK(ok);
}
static FILE_ID_INFO fixtureIdentity(const fs::path& p) {
    HANDLE h=CreateFileW(p.c_str(),FILE_READ_ATTRIBUTES,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr);
    CHECK(h!=INVALID_HANDLE_VALUE); FILE_ID_INFO i{};
    const bool ok=GetFileInformationByHandleEx(h,FileIdInfo,&i,sizeof i)!=0; CloseHandle(h); CHECK(ok); return i;
}
static void fixtureWrite(const fs::path& p,const std::string& bytes) {
    std::ofstream out(p,std::ios::binary); out<<bytes; out.close(); CHECK(out);
}
static bool sameTime(FILETIME a,FILETIME b) {
    return a.dwLowDateTime==b.dwLowDateTime && a.dwHighDateTime==b.dwHighDateTime;
}
// This independent stream opener is deliberate fault injection on the
// private anonymous fixture. It does not assume a default-stream read lease
// and its sharing flags prevent creation of another NTFS named stream.
static bool fixtureAddAds(const fs::path& stream) noexcept {
    HANDLE h=CreateFileW(stream.c_str(),GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
                         nullptr,CREATE_NEW,FILE_ATTRIBUTE_NORMAL,nullptr);
    if (h==INVALID_HANDLE_VALUE) return false;
    DWORD written{};
    const bool ok=WriteFile(h,"late",4,&written,nullptr)!=0 && written==4;
    CloseHandle(h); return ok;
}
struct LateAdsFixture {
    fs::path sourceStream,targetStream;
    bool invoked=false,ok=false;
};
static void afterDuplicateEvent(sqlite3_context* context,int,sqlite3_value**) noexcept {
    auto* fault=static_cast<LateAdsFixture*>(sqlite3_user_data(context));
    fault->invoked=true;
    fault->ok=fixtureAddAds(fault->sourceStream) && fixtureAddAds(fault->targetStream);
    if (fault->ok) sqlite3_result_int(context,1);
    else sqlite3_result_error(context,"anonymous ADS injection failed",-1);
}

int main(int argc, char** argv) try {
    CHECK(argc==8);
    const auto mode=std::string_view(argv[1]);
    const bool two=mode=="two-exercise" || mode=="two-replay";
    const bool repeat=mode=="replay" || mode=="two-replay";
    CHECK(repeat || two || mode=="exercise");
    const std::string digest=argv[2];
    const auto bytes=std::stoll(argv[3]);
    const auto root=fs::current_path();
    CHECK(root.filename().wstring().starts_with(L"cpp-intake-fixture-"));
    const auto src=root/"incoming"/"anonymous.docx";
    const auto original=data(src);
    const auto longSource=root/"incoming"/"long-copy.docx";
    const auto longOriginal=data(longSource);
    CHECK(longOriginal.size()>2*64*1024);
    const std::string longDigest=argv[4];
    const auto longBytes=std::stoll(argv[5]);
    const auto redrop=root/"incoming-redrop"/src.filename();
    const auto conflict=root/"incoming-conflict"/src.filename();
    const std::string conflictDigest=argv[6];
    const auto conflictBytes=std::stoll(argv[7]);
    CHECK(data(redrop)==original && data(conflict)!=original);
    CHECK(longOriginal.size()==static_cast<std::size_t>(longBytes));
    auto longReq=[&](int n,unsigned operation) {
        return OrdinaryStageRequest{longSource,root/"work"/("WB-"+std::to_string(n)),longBytes,longDigest,id(operation)};
    };
    auto req=[&](int n,unsigned operation) {
        return OrdinaryStageRequest{src,root/"work"/("WB-"+std::to_string(n)),bytes,digest,id(operation)};
    };
    auto redropReq=[&](int n,unsigned operation) {
        auto r=req(n,operation); r.source=redrop; return r;
    };
    auto intake=[&](Database& db,int project,unsigned op) {
        return intakeAnonymousRegisteredWord(db.db,choice(project),req(project,op));
    };
    if(two){
        // Separate actual NTFS fixture mode; do not alter any old scenarios.
        Database db;
        const auto a=req(1,1), b=longReq(1,2);
        auto c=req(1,3);c.source=root/"incoming"/L"Änonyme.docx";
        const auto targetA=a.directory/a.source.filename(),targetB=b.directory/b.source.filename(),
                   targetC=c.directory/c.source.filename();
        const auto checkHeld=[&](const OrdinaryStageRequest& request,const DurableIntakeReceipt& receipt,
                                std::int64_t firstSibling,std::int64_t secondSibling){
            std::vector<RetainedOrdinaryMaterial> others;
            auto held=retainAnonymousWordReceiptPayload(db.db,choice(1),request,receipt,{},&others);
            CHECK(held&&others.size()==2&&others[0].workFileId==firstSibling&&others[1].workFileId==secondSibling);
            const auto proof=held->fingerprint();CHECK(proof&&held->matches(*proof)&&retainedOrdinaryMaterialsMatch(others));
            const auto reread=lookupAnonymousRegisteredWord(db.db,choice(1),request,{},&*proof,others);
            CHECK(reread.state==S::replayed_receipt&&reread.workFileId==receipt.workFileId&&reread.intakeEventId==receipt.intakeEventId);
            CHECK(!retainAnonymousWordReceiptPayload(db.db,choice(1),request,receipt)); // cannot silently forget siblings
        };
        const auto first=intakeAnonymousRegisteredWord(db.db,choice(1),a);
        CHECK(first.state==(repeat?S::replayed_receipt:S::committed)&&first.workFileId==1&&first.intakeEventId==1);
        if(!repeat){
            std::stop_source cancel;cancel.request_stop();
            CHECK(intakeAnonymousRegisteredWord(db.db,choice(1),b,cancel.get_token()).state==S::refused&&!fs::exists(targetB));
            auto wrong=choice(1);wrong.remoteRound=2;CHECK(intakeAnonymousRegisteredWord(db.db,wrong,b).state==S::refused);
            wrong=choice(1);wrong.account="fixture-other";CHECK(intakeAnonymousRegisteredWord(db.db,wrong,b).state==S::refused);
            auto conflictReq=a;conflictReq.source=conflict;conflictReq.sha256=conflictDigest;
            conflictReq.bytes=conflictBytes;conflictReq.operationId=id(30);
            CHECK(intakeAnonymousRegisteredWord(db.db,choice(1),conflictReq).state==S::refused);
            db.sql("INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns) "
                   "SELECT 2,source_path,path,filename,size,sha256,mtime_ns FROM work_files WHERE id=1");
            CHECK(intakeAnonymousRegisteredWord(db.db,choice(1),b).state==S::refused);
            db.sql("DELETE FROM work_files WHERE project_id=2"); // explicit anonymous fixture metadata only
        }
        Database other;
        bool copyHook=false;
        if(!repeat)duringCopy=[&]{
            copyHook=true;
            CHECK(sqlite3_get_autocommit(db.db)&&sqlite3_get_autocommit(other.db));
            CHECK(intakeAnonymousRegisteredWord(other.db,choice(1),c).state==S::pending);
            HANDLE forbidden=CreateFileW(targetA.c_str(),GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
                                         nullptr,OPEN_EXISTING,0,nullptr);
            const auto result=GetLastError();
            if(forbidden!=INVALID_HANDLE_VALUE)CloseHandle(forbidden);
            CHECK(forbidden==INVALID_HANDLE_VALUE&&result==ERROR_SHARING_VIOLATION);
        };
        const auto second=intakeAnonymousRegisteredWord(db.db,choice(1),b);duringCopy={};
        CHECK((repeat||copyHook)&&second.state==(repeat?S::replayed_receipt:S::committed)&&
              second.workFileId==2&&second.intakeEventId==2);
        const auto third=intakeAnonymousRegisteredWord(db.db,choice(1),c);
        CHECK(third.state==(repeat?S::replayed_receipt:S::committed)&&third.workFileId==3&&third.intakeEventId==3);
        CHECK(data(targetA)==original&&data(targetB)==longOriginal&&data(targetC)==original);
        const auto p1=fixtureIdentity(targetA),p2=fixtureIdentity(targetB),p3=fixtureIdentity(targetC);
        CHECK(std::memcmp(p1.FileId.Identifier,p2.FileId.Identifier,16)!=0&&
              std::memcmp(p1.FileId.Identifier,p3.FileId.Identifier,16)!=0&&
              std::memcmp(p2.FileId.Identifier,p3.FileId.Identifier,16)!=0);
        if(!repeat){
            // SQLite NOCASE does not equate Ä/ä; actual NTFS ordinal case
            // comparison must nevertheless block this foreign path collision.
            db.sql("INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns) "
                   "SELECT 2,source_path,replace(path,'Ä','ä'),filename,size,sha256,mtime_ns FROM work_files WHERE id=3");
            CHECK(intakeAnonymousRegisteredWord(db.db,choice(1),redropReq(1,41)).state==S::refused);
            db.sql("DELETE FROM work_files WHERE project_id=2");
        }
        const auto dupA=intakeAnonymousRegisteredWord(db.db,choice(1),redropReq(1,42));
        const auto dupB=intakeAnonymousRegisteredWord(db.db,choice(1),longReq(1,43));
        CHECK(dupA.state==(repeat?S::replayed_receipt:S::committed)&&dupA.kind==IntakeReceiptKind::duplicate&&
              dupA.workFileId==1&&dupA.intakeEventId==4);
        CHECK(dupB.state==(repeat?S::replayed_receipt:S::committed)&&dupB.kind==IntakeReceiptKind::duplicate&&
              dupB.workFileId==2&&dupB.intakeEventId==5);
        checkHeld(a,first,2,3);checkHeld(b,second,1,3);checkHeld(c,third,1,2);
        checkHeld(redropReq(1,42),dupA,2,3);checkHeld(longReq(1,43),dupB,1,3);
        if(repeat)return 0;
        // Fault after second publication: first receipt/material stays intact,
        // second exact prepared intent blocks every retry; no fake rollback of rename.
        CHECK(intake(db,7,70).state==S::committed);
        db.sql("CREATE TRIGGER second_fault BEFORE INSERT ON file_intake_events "
               "WHEN NEW.project_id=7 AND NEW.filename='long-copy.docx' "
               "BEGIN SELECT RAISE(ABORT,'second filename fault'); END");
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(7),longReq(7,71)).state==S::pending);
        CHECK(data(req(7,70).directory/src.filename())==original&&data(longReq(7,71).directory/longSource.filename())==longOriginal);
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(7),longReq(7,72)).state==S::pending);
        auto old=intake(db,7,70);CHECK(old.state==S::replayed_receipt);
        CHECK(!retainAnonymousWordReceiptPayload(db.db,choice(7),req(7,70),old)); // unresolved sibling masks presentation
        // Current scope changes during actual second file copy; no stale publish.
        CHECK(intake(db,16,160).state==S::committed);
        duringCopy=[&]{other.sql("UPDATE wb_cpp_intake_fixture_scope SET serial=8 WHERE singleton=1");};
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(16),longReq(16,161)).state==S::pending);
        duringCopy={};other.sql("UPDATE wb_cpp_intake_fixture_scope SET serial=7 WHERE singleton=1");
        CHECK(!fs::exists(longReq(16,161).directory/longSource.filename()));
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(16),longReq(16,162)).state==S::pending);
        // Existing sibling's actual bytes differ despite same ID/size/mtime.
        CHECK(intake(db,17,170).state==S::committed);
        const auto damaged=req(17,170).directory/src.filename();
        auto corrupt=original;corrupt.back()^=1;
        const auto time=filetime(damaged);fixtureWrite(damaged,corrupt);setFiletime(damaged,time);
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(17),longReq(17,171)).state==S::pending);
        CHECK(!fs::exists(longReq(17,171).directory/longSource.filename())&&data(damaged)==corrupt);
        // Same bytes/mtime but replacement identity cannot satisfy sibling anchor.
        CHECK(intake(db,18,180).state==S::committed);
        const auto replaced=req(18,180).directory/src.filename(),replacement=replaced.parent_path()/"replacement.tmp";
        const auto oldTime=filetime(replaced);fixtureWrite(replacement,original);setFiletime(replacement,oldTime);
        CHECK(fs::remove(replaced));fs::rename(replacement,replaced);
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(18),longReq(18,181)).state==S::pending);
        CHECK(!fs::exists(longReq(18,181).directory/longSource.filename())&&data(replaced)==original);
        // A late ADS on a sibling during the *new* real copy must fail the
        // held-sibling recheck, even if the source and new target are perfect.
        CHECK(intake(db,19,190).state==S::committed);
        const auto sibling=req(19,190).directory/src.filename();
        const auto ads=fs::path(sibling.native()+L":late_sibling");
        bool adsCreated=false;duringCopy=[&]{adsCreated=fixtureAddAds(ads);CHECK(adsCreated);};
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(19),longReq(19,191)).state==S::pending);
        duringCopy={};
        CHECK(adsCreated&&data(ads)=="late"&&data(sibling)==original&&!fs::exists(longReq(19,191).directory/longSource.filename()));
        CHECK(data(src)==original&&data(redrop)==original&&data(longSource)==longOriginal&&data(c.source)==original);
        std::cout<<"independent NTFS material anchors, copies, duplicates, late faults and unresolved fence exercised\n";
        return 0;
    }
    {
        Database db;
        auto first=intake(db,1,1);
        CHECK(first.state==(repeat?S::replayed_receipt:S::committed));
        CHECK(first.workFileId==1 && first.intakeEventId==1);
        CHECK(data(req(1,1).directory/src.filename())==original);
        if (repeat) {
            const auto outer=intakeAnonymousRegisteredWord(db.db,choice(14),longReq(14,14));
            const auto inner=intakeAnonymousRegisteredWord(db.db,choice(15),longReq(15,15));
            CHECK(outer.state==S::replayed_receipt && outer.workFileId==4 && outer.intakeEventId==4);
            CHECK(inner.state==S::replayed_receipt && inner.workFileId==3 && inner.intakeEventId==3);
            const auto duplicate=intakeAnonymousRegisteredWord(db.db,choice(1),redropReq(1,42));
            CHECK(duplicate.state==S::replayed_receipt && duplicate.kind==IntakeReceiptKind::duplicate &&
                  duplicate.workFileId==1 && duplicate.intakeEventId==5);
            const auto longDuplicate=intakeAnonymousRegisteredWord(db.db,choice(14),longReq(14,1401));
            CHECK(longDuplicate.state==S::replayed_receipt && longDuplicate.kind==IntakeReceiptKind::duplicate &&
                  longDuplicate.workFileId==4 && longDuplicate.intakeEventId==10);
            return 0; // separate process reopens persistent store
        }

        auto second=intake(db,1,1);
        CHECK(second.state==S::replayed_receipt && second.workFileId==first.workFileId && second.intakeEventId==first.intakeEventId);
        db.denied("DELETE FROM wb_cpp_ordinary_intake_ops WHERE project_id=1");
        db.denied("UPDATE wb_cpp_ordinary_intake_ops SET title='changed' WHERE project_id=1");
        db.denied("UPDATE wb_cpp_ordinary_intake_ops SET phase='reserved' WHERE project_id=1");
        // A valid journal alone does not make a missing/mismatched log receipt OK.
        db.sql("UPDATE file_intake_events SET target_path='wrong-receipt' WHERE id=1");
        CHECK(intake(db,1,1).state==S::pending);
        db.sql("UPDATE file_intake_events SET target_path=(SELECT final_path FROM wb_cpp_ordinary_intake_ops WHERE project_id=1) WHERE id=1");
        CHECK(intake(db,1,1).state==S::replayed_receipt);
        db.sql("UPDATE wb_cpp_intake_fixture_scope SET complete=0 WHERE singleton=1");
        CHECK(intake(db,1,1).state==S::refused);
        db.sql("UPDATE wb_cpp_intake_fixture_scope SET complete=1 WHERE singleton=1;PRAGMA user_version=99");
        CHECK(intake(db,1,1).state==S::refused);
        db.sql("PRAGMA user_version=1");
        // Distinct-ID duplicate is exercised below with another real source
        // path, after existing first-copy/rollback/concurrency assertions.
        auto changed=req(1,1); changed.sha256[0]=(changed.sha256[0]=='0'?'1':'0');
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(1),changed).state==S::refused);
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(2),req(2,1)).state==S::refused); // same opId changed project

        // Existing unregistered physical file cannot be overwritten.
        const auto collision=req(2,2).directory/src.filename();
        CHECK(data(collision)=="unowned sentinel");
        CHECK(intake(db,2,2).state==S::pending && data(collision)=="unowned sentinel");
        CHECK(intake(db,2,2).state==S::pending && intake(db,2,22).state==S::pending);

        // Fixture trigger raises on real event insertion after actual rename.
        // Metadata must roll back, durable prepared intent and original/payload survive.
        CHECK(intake(db,3,3).state==S::pending);
        CHECK(data(req(3,3).directory/src.filename())==original);
        CHECK(intake(db,3,3).state==S::pending && intake(db,3,33).state==S::pending);

        // Fixture changes generation when prepared intent commits. The final
        // BEGIN IMMEDIATE must see a stale account fence and not publish.
        CHECK(intake(db,4,4).state==S::pending && !fs::exists(req(4,4).directory/src.filename()));
        CHECK(intake(db,1,1).state==S::refused); // stale generation cannot expose old receipt
        db.sql("UPDATE wb_cpp_intake_fixture_scope SET generation=1 WHERE singleton=1");
        CHECK(intake(db,4,4).state==S::pending); // never auto re-run unresolved op

        CHECK(intake(db,5,5).state==S::refused); // site completed/not available
        auto badDigest=req(6,6); badDigest.sha256[0]=(digest[0]=='0'?'1':'0');
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(6),badDigest).state==S::pending);
        CHECK(!fs::exists(req(6,6).directory/src.filename()));
        CHECK(intake(db,6,66).state==S::pending);

        std::stop_source cancelled; cancelled.request_stop();
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(7),req(7,7),cancelled.get_token()).state==S::refused);
        auto wrong=choice(7); wrong.sessionGeneration=2;
        CHECK(intakeAnonymousRegisteredWord(db.db,wrong,req(7,7)).state==S::refused);
        wrong=choice(7); ++wrong.observationSerial;
        CHECK(intakeAnonymousRegisteredWord(db.db,wrong,req(7,7)).state==S::refused);
        wrong=choice(7); wrong.task="task-other";
        CHECK(intakeAnonymousRegisteredWord(db.db,wrong,req(7,7)).state==S::refused);
        wrong=choice(7); wrong.revision="r2";
        CHECK(intakeAnonymousRegisteredWord(db.db,wrong,req(7,7)).state==S::refused);
        wrong=choice(7); ++wrong.localRound;
        CHECK(intakeAnonymousRegisteredWord(db.db,wrong,req(7,7)).state==S::refused);
        wrong=choice(7); wrong.title="wrong title";
        CHECK(intakeAnonymousRegisteredWord(db.db,wrong,req(7,7)).state==S::refused);
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(7),req(8,7)).state==S::refused); // incorrect directory
        CHECK(intake(db,8,8).state==S::refused); // deleted
        CHECK(intake(db,9,9).state==S::refused); // archived
        CHECK(intake(db,10,10).state==S::refused); // recovery block
        // Fixture trigger ignores the project status change. Verify the entire
        // receipt transaction is refused instead of reporting copied while stale.
        CHECK(intake(db,11,11).state==S::pending);
        CHECK(data(req(11,11).directory/src.filename())==original);
        CHECK(intake(db,11,11).state==S::pending);
        // Backend fires this hook only after a genuine same-volume rename.
        // Late cancellation must not silently leave a valid copy unregistered.
        std::stop_source lateCancel;
        cancelAtActualRename=&lateCancel;
        const auto lateReceipt=intakeAnonymousRegisteredWord(db.db,choice(12),req(12,12),lateCancel.get_token());
        cancelAtActualRename=nullptr;
        CHECK(lateCancel.stop_requested() && lateReceipt.state==S::committed);
        CHECK(lateReceipt.workFileId==2 && lateReceipt.intakeEventId==2);
        CHECK(data(req(12,12).directory/src.filename())==original);
        CHECK(intake(db,12,12).state==S::replayed_receipt);
        CHECK(data(src)==original);
    }
    {
        // A real SQLite authorizer denies ROLLBACK on failure after rename.
        // The returned poison flag obligates the caller to discard its connection.
        Database broken;
        CHECK(sqlite3_set_authorizer(broken.db,refuseRollback,nullptr)==SQLITE_OK);
        const auto result=intake(broken,13,13);
        CHECK(result.state==S::pending && result.connectionMustClose);
        CHECK(!sqlite3_get_autocommit(broken.db));
        CHECK(intake(broken,13,13).state==S::refused); // never reuse poisoned transaction
        broken.close(); // sqlite3_close performs rollback, doesn't use SQL authorizer
        CHECK(data(req(13,13).directory/src.filename())==original);
        Database check;
        CHECK(intake(check,13,13).state==S::pending);
    }
    {
        // Distinct real SQLite handles, simultaneous logical operations.
        // Hook fires inside the actual hash/copy loop after ReadFile and hashing.
        // Nested writer on the second handle must not wait for the whole copy.
        Database first,second;
        bool entered=false;
        duringCopy=[&] {
            entered=true;
            CHECK(sqlite3_get_autocommit(first.db));
            CHECK(sqlite3_get_autocommit(second.db));
            CHECK(intakeAnonymousRegisteredWord(second.db,choice(14),longReq(14,14)).state==S::pending);
            CHECK(intakeAnonymousRegisteredWord(second.db,choice(14),longReq(14,140)).state==S::pending);

            // REPLACE's implicit DELETE need not execute DELETE triggers with
            // recursive_triggers=OFF. A BEFORE INSERT guard must still reject.
            second.sql("PRAGMA recursive_triggers=OFF");
            const std::string columns="(op_id,project_id,request_key,account,generation,serial,task,title,revision,"
                "remote_round,local_round,source_path,workspace,final_path,stage_path,bytes,sha256,phase)";
            const std::string facts=",project_id,request_key,account,generation,serial,task,title,revision,"
                "remote_round,local_round,source_path,workspace,final_path,stage_path,bytes,sha256,'reserved' "
                "FROM wb_cpp_ordinary_intake_ops WHERE project_id=";
            second.denied(("INSERT OR REPLACE INTO wb_cpp_ordinary_intake_ops"+columns+
                " SELECT op_id"+facts+"14").c_str());
            second.denied(("INSERT OR REPLACE INTO wb_cpp_ordinary_intake_ops"+columns+
                " SELECT '00000000000000000000000000000140'"+facts+"14").c_str());
            second.denied(("INSERT OR REPLACE INTO wb_cpp_ordinary_intake_ops"+columns+
                " SELECT op_id"+facts+"1").c_str()); // committed prior operation

            const auto disjoint=intakeAnonymousRegisteredWord(second.db,choice(15),longReq(15,15));
            CHECK(disjoint.state==S::committed && disjoint.workFileId==3 && disjoint.intakeEventId==3);
            CHECK(data(longReq(15,15).directory/longSource.filename())==longOriginal);
        };
        const auto outer=intakeAnonymousRegisteredWord(first.db,choice(14),longReq(14,14));
        duringCopy={};
        CHECK(entered && outer.state==S::committed && outer.workFileId==4 && outer.intakeEventId==4);
        CHECK(data(longReq(14,14).directory/longSource.filename())==longOriginal);
        CHECK(data(longSource)==longOriginal);
    }
    {
        Database first,second;
        bool entered=false;
        duringCopy=[&] {
            entered=true;
            CHECK(sqlite3_get_autocommit(first.db));
            second.sql("UPDATE wb_cpp_intake_fixture_scope SET serial=8 WHERE singleton=1");
        };
        // Scope changed while the held handles were copying, NOT after the
        // prepared receipt. A stale reservation can neither publish nor retry.
        const auto stale=intakeAnonymousRegisteredWord(first.db,choice(16),longReq(16,16));
        duringCopy={};
        CHECK(entered && stale.state==S::pending && !fs::exists(longReq(16,16).directory/longSource.filename()));
        auto newer=choice(16); newer.observationSerial=8;
        CHECK(intakeAnonymousRegisteredWord(second.db,newer,longReq(16,160)).state==S::pending);
        second.sql("UPDATE wb_cpp_intake_fixture_scope SET serial=7 WHERE singleton=1");
        CHECK(intakeAnonymousRegisteredWord(second.db,choice(16),longReq(16,16)).state==S::pending);
        CHECK(data(longSource)==longOriginal);
    }
    {
        Database db;
        // A live caller-owned SELECT creates an implicit read context even
        // when sqlite3_get_autocommit reports true. Do not touch/reset it.
        sqlite3_stmt* busy=nullptr;
        CHECK(sqlite3_prepare_v2(db.db,"SELECT id FROM projects ORDER BY id",-1,&busy,nullptr)==SQLITE_OK);
        CHECK(sqlite3_step(busy)==SQLITE_ROW && sqlite3_stmt_busy(busy) && sqlite3_get_autocommit(db.db));
        CHECK(intake(db,20,20).state==S::refused);
        CHECK(sqlite3_stmt_busy(busy) && sqlite3_step(busy)==SQLITE_ROW);
        CHECK(sqlite3_finalize(busy)==SQLITE_OK);

        // Same basename and actual bytes at a different source path. New
        // event is a genuine duplicate receipt, original work file is untouched.
        auto duplicate=intakeAnonymousRegisteredWord(db.db,choice(1),redropReq(1,42));
        CHECK(duplicate.state==S::committed && duplicate.kind==IntakeReceiptKind::duplicate &&
              duplicate.workFileId==1 && duplicate.intakeEventId==5);
        auto replay=intakeAnonymousRegisteredWord(db.db,choice(1),redropReq(1,42));
        CHECK(replay.state==S::replayed_receipt && replay.kind==IntakeReceiptKind::duplicate &&
              replay.workFileId==1 && replay.intakeEventId==5);
        CHECK(intake(db,1,42).state==S::refused); // same opId, different source path
        auto mismatch=req(1,43); mismatch.source=conflict; mismatch.sha256=conflictDigest; mismatch.bytes=conflictBytes;
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(1),mismatch).state==S::refused);
        CHECK(data(req(1,1).directory/src.filename())==original && data(redrop)==original);

        // Actual remote round changed: first-round registered materials cannot
        // be selected by a stale request (the fixture is restored afterwards).
        db.sql("UPDATE original_site_bindings SET round=2 WHERE project_id=1");
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(1),redropReq(1,44)).state==S::refused);
        auto later=choice(1); later.remoteRound=2; later.localRound=2;
        CHECK(intakeAnonymousRegisteredWord(db.db,later,redropReq(1,44)).state==S::refused);
        db.sql("UPDATE original_site_bindings SET round=1 WHERE project_id=1");

        // An ambiguous second real file/metadata row in this anonymous project
        // must not make it pick a candidate based only on basename/hash.
        const auto ambiguous=fs::path((req(1,1).directory/src.filename()).native()+L".ambiguous");
        fixtureWrite(ambiguous,original);
        db.sql("INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns) "
               "SELECT project_id,source_path,path||'.ambiguous',filename,size,sha256,mtime_ns FROM work_files WHERE id=1");
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(1),redropReq(1,45)).state==S::refused);
        db.sql("DELETE FROM work_files WHERE project_id=1 AND path LIKE '%.ambiguous'");
        CHECK(fs::remove(ambiguous)); // explicit test-owned fixture cleanup, not recovery policy

        // Target same path, same length, same identity, and preserved mtime,
        // but actual bytes changed. Metadata/mtime alone must never deduplicate.
        auto copy17=intake(db,17,17);
        CHECK(copy17.state==S::committed && copy17.kind==IntakeReceiptKind::copied && copy17.workFileId==5);
        auto damaged=req(17,17).directory/src.filename();
        auto tm=filetime(damaged);
        auto before=fixtureIdentity(damaged);
        auto corrupt=original; corrupt.back()^=1;
        fixtureWrite(damaged,corrupt); setFiletime(damaged,tm);
        auto after=fixtureIdentity(damaged);
        CHECK(before.VolumeSerialNumber==after.VolumeSerialNumber &&
              !std::memcmp(before.FileId.Identifier,after.FileId.Identifier,16));
        CHECK(sameTime(filetime(damaged),tm) && fs::file_size(damaged)==original.size());
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(17),redropReq(17,1701)).state==S::pending);
        CHECK(data(damaged)==corrupt && data(redrop)==original);

        // Replacement with the same bytes and timestamp is STILL not the
        // prior registered file identity. Create replacement before removing
        // the old file so Windows cannot recycle its ID for our replacement.
        CHECK(intake(db,18,18).state==S::committed);
        const auto replaced=req(18,18).directory/src.filename();
        const auto replacement=replaced.parent_path()/"replacement.tmp";
        tm=filetime(replaced); before=fixtureIdentity(replaced);
        fixtureWrite(replacement,original); setFiletime(replacement,tm);
        CHECK(fs::remove(replaced)); fs::rename(replacement,replaced);
        after=fixtureIdentity(replaced);
        CHECK(std::memcmp(before.FileId.Identifier,after.FileId.Identifier,16)!=0);
        CHECK(sameTime(filetime(replaced),tm) && fs::file_size(replaced)==original.size());
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(18),redropReq(18,1801)).state==S::pending);
        CHECK(data(replaced)==original);

        CHECK(intake(db,19,19).state==S::committed);
        const auto streamTarget=req(19,19).directory/src.filename();
        const fs::path stream(streamTarget.native()+L":external");
        fixtureWrite(stream,"keep");
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(19),redropReq(19,1901)).state==S::pending);
        CHECK(data(stream)=="keep" && data(streamTarget)==original);
    }
    {
        Database first,second;
        bool entered=false;
        duringCopy=[&] {
            entered=true;
            CHECK(sqlite3_get_autocommit(first.db));
            CHECK(intakeAnonymousRegisteredWord(second.db,choice(14),longReq(14,1401)).state==S::pending);
            CHECK(intakeAnonymousRegisteredWord(second.db,choice(14),longReq(14,1402)).state==S::pending);
            const auto other=intake(second,20,20);
            CHECK(other.state==S::committed && other.kind==IntakeReceiptKind::copied &&
                  other.workFileId==8 && other.intakeEventId==9);
        };
        // The read-only pair verifier also runs its source/target hashing
        // outside the writer lock, using the two original held files.
        const auto duplicate=intakeAnonymousRegisteredWord(first.db,choice(14),longReq(14,1401));
        duringCopy={};
        CHECK(entered && duplicate.state==S::committed && duplicate.kind==IntakeReceiptKind::duplicate &&
              duplicate.workFileId==4 && duplicate.intakeEventId==10);
        CHECK(data(longReq(14,14).directory/longSource.filename())==longOriginal);
        CHECK(data(longReq(15,15).directory/longSource.filename())==longOriginal);
    }
    {
        Database first,second;
        bool entered=false;
        duringCopy=[&] {
            entered=true;
            CHECK(sqlite3_get_autocommit(first.db));
            second.sql("UPDATE wb_cpp_intake_fixture_scope SET serial=8 WHERE singleton=1");
        };
        const auto stale=intakeAnonymousRegisteredWord(first.db,choice(15),longReq(15,1501));
        duringCopy={};
        CHECK(entered && stale.state==S::pending);
        second.sql("UPDATE wb_cpp_intake_fixture_scope SET serial=7 WHERE singleton=1");
        CHECK(data(longReq(15,15).directory/longSource.filename())==longOriginal);
    }
    {
        Database db;
        bool entered=false;
        const auto target=req(20,20).directory/src.filename();
        const auto late=fs::path(target.native()+L":during_hash");
        duringCopy=[&] {
            entered=true;
            CHECK(sqlite3_get_autocommit(db.db));
            CHECK(fixtureAddAds(late));
        };
        const auto blocked=intakeAnonymousRegisteredWord(db.db,choice(20),redropReq(20,2001));
        duringCopy={};
        CHECK(entered && blocked.state==S::pending);
        CHECK(data(target)==original && data(late)=="late" && data(redrop)==original);
    }
    {
        // Separate Word pair allows the fault injection to preserve both
        // named streams without contaminating any earlier source scenario.
        Database db;
        auto first=req(21,21); first.source=root/"incoming"/"late-event.docx";
        auto second=redropReq(21,2101); second.source=root/"incoming-redrop"/"late-event.docx";
        CHECK(data(first.source)==original && data(second.source)==original);
        const auto created=intakeAnonymousRegisteredWord(db.db,choice(21),first);
        CHECK(created.state==S::committed && created.kind==IntakeReceiptKind::copied &&
              created.workFileId==9 && created.intakeEventId==11);
        const auto target=first.directory/first.source.filename();
        LateAdsFixture fault{fs::path(second.source.native()+L":after_event"),
                             fs::path(target.native()+L":after_event")};
        CHECK(sqlite3_create_function_v2(db.db,"fixture_late_pair_ads",0,SQLITE_UTF8,
                  &fault,afterDuplicateEvent,nullptr,nullptr,nullptr)==SQLITE_OK);
        db.sql("CREATE TRIGGER fixture_late_pair_event AFTER INSERT ON file_intake_events "
               "WHEN NEW.project_id=21 AND NEW.status='duplicate' BEGIN SELECT fixture_late_pair_ads(); END;");
        const auto blocked=intakeAnonymousRegisteredWord(db.db,choice(21),second);
        db.sql("DROP TRIGGER fixture_late_pair_event");
        CHECK(sqlite3_create_function_v2(db.db,"fixture_late_pair_ads",0,SQLITE_UTF8,
                  nullptr,nullptr,nullptr,nullptr,nullptr)==SQLITE_OK);
        CHECK(fault.invoked && fault.ok && blocked.state==S::pending && !blocked.connectionMustClose);
        CHECK(data(second.source)==original && data(target)==original &&
              data(fault.sourceStream)=="late" && data(fault.targetStream)=="late");
        CHECK(intakeAnonymousRegisteredWord(db.db,choice(21),second).state==S::pending);
        // As with INSERT OR REPLACE, UPDATE OR REPLACE can otherwise delete
        // immutable old operation rows via UNIQUE conflict resolution even
        // without DELETE triggers when recursive_triggers is OFF.
        db.sql("PRAGMA recursive_triggers=OFF");
        db.denied("UPDATE OR REPLACE wb_cpp_ordinary_intake_ops SET phase='committed',file_id=9,event_id=1 "
                  "WHERE project_id=21 AND kind='duplicate'");
        db.sql("INSERT INTO file_intake_events(status,source_path,filename) "
               "VALUES('failed','fixture-isolated-guard-event','fixture-isolated-guard-event')");
        const auto disposableEvent=sqlite3_last_insert_rowid(db.db);
        db.denied(("UPDATE OR REPLACE wb_cpp_ordinary_intake_ops SET phase='committed',file_id=1,event_id="+
                   std::to_string(disposableEvent)+" WHERE project_id=2").c_str());
        db.sql(("DELETE FROM file_intake_events WHERE id="+std::to_string(disposableEvent)+
                " AND source_path='fixture-isolated-guard-event'").c_str());
        const auto untouched=intake(db,1,1);
        CHECK(untouched.state==S::replayed_receipt && untouched.kind==IntakeReceiptKind::copied &&
              untouched.intakeEventId==1 && untouched.workFileId==1);
        CHECK(intake(db,2,2).state==S::pending);
    }
    // Reopen immediately before separate process replay, no reliance on memory.
    Database db;
    auto receipt=intake(db,1,1);
    CHECK(receipt.state==S::replayed_receipt && receipt.workFileId==1 && receipt.intakeEventId==1);
    std::cout<<"durable ordinary Word fixture succeeded\n";
    return 0;
} catch(const std::exception& e) {
    std::cerr<<e.what()<<'\n'; return 1;
}
