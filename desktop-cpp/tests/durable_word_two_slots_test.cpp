// Test-only TU, exercises the exact private durable selector and receipt query;
// no filesystem backend or production seam is substituted.
#include "../src/durable_ordinary_intake.cpp"
#include <iostream>
#include <fstream>
#include <iterator>

using namespace workbox::prototype;
namespace fs=std::filesystem;
#define CHECK(x) do{if(!(x))throw std::runtime_error(#x);}while(0)
std::string script(const fs::path& path) {
    std::ifstream in(path,std::ios::binary);CHECK(in);
    return {std::istreambuf_iterator<char>(in),std::istreambuf_iterator<char>()};
}
static void anchor(sqlite3* db,const AnonymousIntakeChoice& c,const OrdinaryStageRequest& r,std::int64_t id,
                   std::string payload="74:11111111111111111111111111111111") {
    const auto p=paths(c,r);
    Query op(db,R"sql(INSERT INTO wb_cpp_ordinary_intake_ops(op_id,project_id,request_key,account,generation,serial,
      task,title,revision,remote_round,local_round,source_path,workspace,final_path,stage_path,bytes,sha256,phase)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'reserved'))sql");
    op.bind(r.operationId,c.projectId,p.key,c.account,c.sessionGeneration,c.observationSerial,c.task,c.title,c.revision,
            c.remoteRound,c.localRound,p.source,p.workspace,p.final,p.stage,r.bytes,r.sha256).done();
    const auto proof=encode({r.operationId,p.source,p.stage,p.final,"74:22222222222222222222222222222222",
       "74:33333333333333333333333333333333",payload,std::to_string(r.bytes),r.sha256,"100"});
    Query prepare(db,"UPDATE wb_cpp_ordinary_intake_ops SET phase='prepared',evidence=?,mtime_ns=100 WHERE op_id=?");
    prepare.bind(proof,r.operationId).done();
    Query file(db,R"sql(INSERT INTO work_files(id,project_id,source_path,path,filename,size,sha256,mtime_ns)
       VALUES(?,?,?,?,?,?,?,100))sql");
    file.bind(id,c.projectId,p.source,p.final,p.filename,r.bytes,r.sha256).done();
    Query event(db,R"sql(INSERT INTO file_intake_events(id,status,source_path,filename,target_path,project_id,project_name,
       basis,candidate_ids,manual,message,sha256,work_file_id) VALUES(?,'copied',?,?,?,?,?,?,?,1,'',?,?))sql");
    event.bind(id,p.source,p.filename,p.final,c.projectId,c.title,basis,"["+std::to_string(c.projectId)+"]",r.sha256,id).done();
    Query commit(db,"UPDATE wb_cpp_ordinary_intake_ops SET phase='committed',file_id=?,event_id=? WHERE op_id=?");
    commit.bind(id,id,r.operationId).done();
}
int main(int argc,char**argv) try {
    CHECK(argc==2);
    sqlite3* db{};CHECK(sqlite3_open(":memory:",&db)==SQLITE_OK);
    execute(db,"PRAGMA foreign_keys=ON");
    const auto dir=fs::path(argv[1]);
    execute(db,script(dir/"native_intake_python_5c4e2897.sql").c_str());
    execute(db,script(dir/"native_intake_fixture_journal.sql").c_str());
    execute(db,"INSERT INTO batches(id,name)VALUES(1,'anonymous');INSERT INTO messages(id,batch_id,raw_text)VALUES(1,1,'anonymous');"
               "INSERT INTO projects(id,message_id,batch_id,name,status)VALUES(1,1,1,'current', '待交付'),(2,1,1,'foreign','待交付')");
    const auto root=fs::absolute(dir/"anonymous-durable-test").lexically_normal();
    const auto folder=root/"work"/"WB-1";
    const AnonymousIntakeChoice c{1,"account","task","current","r1",1,7,1,1};
    OrdinaryStageRequest a{root/"incoming"/"first.docx",folder,100,std::string(64,'a'),std::string(31,'1')+"1"};
    auto b=a;b.source=root/"incoming"/"second.docx";b.operationId=std::string(32,'2');b.bytes=200;b.sha256=std::string(64,'b');
    auto query=[&](const auto& req){return selectSlot(db,c,req,paths(c,req));};
    CHECK(query(a)&&!query(a)->duplicate);
    anchor(db,c,a,11);
    CHECK(query(a)&&query(a)->duplicate&&query(a)->fileId==11);
    // RED on the original real selector: project-level cardinality=1 is
    // incorrectly treated as a path collision even though no requested path exists.
    CHECK(query(b)&&!query(b)->duplicate);
    auto sameBytes=b;sameBytes.bytes=a.bytes;sameBytes.sha256=a.sha256;
    CHECK(query(sameBytes)&&!query(sameBytes)->duplicate);
    auto mismatch=a;mismatch.sha256=b.sha256;
    CHECK(!query(mismatch));
    auto caseAlias=a;caseAlias.source=root/"incoming"/"FIRST.docx";
    CHECK(!query(caseAlias));
    execute(db,"SAVEPOINT foreign_path;"
               "INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns)"
               " SELECT 2,source_path,path,filename,size,sha256,mtime_ns FROM work_files WHERE id=11");
    CHECK(!query(a)&&!query(b));
    execute(db,"ROLLBACK TO foreign_path;RELEASE foreign_path");
    execute(db,"SAVEPOINT unanchored;"
               "INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns)"
               " SELECT 1,source_path,path||'.bad',filename,size,sha256,mtime_ns FROM work_files WHERE id=11");
    CHECK(!query(a)&&!query(b));
    execute(db,"ROLLBACK TO unanchored;RELEASE unanchored");
    execute(db,"SAVEPOINT bad_event;UPDATE file_intake_events SET status='failed' WHERE id=11");
    CHECK(!query(a)&&!query(b));
    execute(db,"ROLLBACK TO bad_event;RELEASE bad_event");
    auto wrong=c;wrong.remoteRound=2;
    CHECK(!selectSlot(db,wrong,b,paths(wrong,b)));
    wrong=c;wrong.revision="r2";CHECK(!selectSlot(db,wrong,b,paths(wrong,b)));
    wrong=c;wrong.account="other";CHECK(!selectSlot(db,wrong,b,paths(wrong,b)));
    anchor(db,c,b,12,"74:44444444444444444444444444444444");
    CHECK(query(a)&&query(a)->duplicate&&query(a)->fileId==11&&query(a)->siblings.size()==1&&query(a)->siblings[0].fileId==12);
    CHECK(query(b)&&query(b)->duplicate&&query(b)->fileId==12&&query(b)->siblings.size()==1&&query(b)->siblings[0].fileId==11);
    CHECK(readReceipt(db,c,a,paths(c,a),State::replayed_receipt).workFileId==11);
    CHECK(readReceipt(db,c,b,paths(c,b),State::replayed_receipt).workFileId==12);
    auto third=b;third.source=root/"incoming"/"third.docx";third.operationId=std::string(32,'3');
    CHECK(query(third)&&!query(third)->duplicate&&query(third)->siblings.size()==2);
    execute(db,"SAVEPOINT wrong_identity");
    anchor(db,c,third,13); // same recorded payload identity as first: not an independent material
    CHECK(!query(a)&&!query(b)&&!query(third));
    execute(db,"ROLLBACK TO wrong_identity;RELEASE wrong_identity");
    execute(db,"SAVEPOINT malformed_identity");
    anchor(db,c,third,13,"not-an-identity");
    CHECK(!query(a)&&!query(b)&&!query(third));
    execute(db,"ROLLBACK TO malformed_identity;RELEASE malformed_identity");
    // General N, with the native board's established full-list bound.
    // SQL validates every row; no silently truncated physical material list.
    execute(db,"SAVEPOINT capacity");
    for(int n=3;n<=128;++n){
        auto next=b;next.source=root/"incoming"/(std::to_string(n)+".docx");
        auto suffix=std::to_string(n); next.operationId=std::string(32-suffix.size(),'d')+suffix;
        CHECK(query(next)&&!query(next)->duplicate);
        anchor(db,c,next,100+n,"74:"+std::string(32-suffix.size(),'a')+suffix);
    }
    CHECK(!query(third));
    CHECK(query(a)&&query(a)->duplicate&&query(a)->fileId==11&&query(a)->siblings.size()==127);
    CHECK(query(b)&&query(b)->duplicate&&query(b)->fileId==12&&query(b)->siblings.size()==127);
    execute(db,"ROLLBACK TO capacity;RELEASE capacity");
    execute(db,"SAVEPOINT corrupt;UPDATE work_files SET size=size+1 WHERE id=12");
    CHECK(!query(a)&&!query(b));
    execute(db,"ROLLBACK TO corrupt;RELEASE corrupt");
    CHECK(sqlite3_close(db)==SQLITE_OK);
    std::cout<<"actual durable SQLite slots: separate filenames, two independent anchors, per-file replay, collisions, stale authority and unproven siblings\n";
    return 0;
} catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
