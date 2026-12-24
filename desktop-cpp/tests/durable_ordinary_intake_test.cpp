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

using namespace workbox::prototype;
namespace fs = std::filesystem;
using S = DurableIntakeState;
#define CHECK(x) do { if (!(x)) throw std::runtime_error(#x); } while (0)
static std::stop_source* cancelAtActualRename=nullptr;
namespace workbox::prototype {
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

int main(int argc, char** argv) try {
    CHECK(argc==4);
    const bool repeat=std::string_view(argv[1])=="replay";
    CHECK(repeat || std::string_view(argv[1])=="exercise");
    const std::string digest=argv[2];
    const auto bytes=std::stoll(argv[3]);
    const auto root=fs::current_path();
    CHECK(root.filename().wstring().starts_with(L"cpp-intake-fixture-"));
    const auto src=root/"incoming"/"anonymous.docx";
    const auto original=data(src);
    auto req=[&](int n,unsigned operation) {
        return OrdinaryStageRequest{src,root/"work"/("WB-"+std::to_string(n)),bytes,digest,id(operation)};
    };
    auto intake=[&](Database& db,int project,unsigned op) {
        return intakeAnonymousRegisteredWord(db.db,choice(project),req(project,op));
    };
    {
        Database db;
        auto first=intake(db,1,1);
        CHECK(first.state==(repeat?S::replayed_receipt:S::committed));
        CHECK(first.workFileId==1 && first.intakeEventId==1);
        CHECK(data(req(1,1).directory/src.filename())==original);
        if (repeat) return 0; // separate process reopens persistent store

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
        CHECK(intake(db,1,42).state==S::refused); // distinct ID, same material: no second row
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
    // Reopen immediately before separate process replay, no reliance on memory.
    Database db;
    auto receipt=intake(db,1,1);
    CHECK(receipt.state==S::replayed_receipt && receipt.workFileId==1 && receipt.intakeEventId==1);
    std::cout<<"durable ordinary Word fixture succeeded\n";
    return 0;
} catch(const std::exception& e) {
    std::cerr<<e.what()<<'\n'; return 1;
}
