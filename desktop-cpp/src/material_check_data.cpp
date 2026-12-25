#include "project_store.hpp"
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <winsqlite/winsqlite3.h>
#else
#include <sqlite3.h>
#endif
#include <memory>
#include <stdexcept>
namespace workbox::prototype {
namespace {
void require(bool ok){if(!ok)throw std::runtime_error("material check metadata unavailable");}
struct ReadSnapshot{
    sqlite3* db;
    explicit ReadSnapshot(sqlite3* c):db(c){
        const auto* path=c?sqlite3_db_filename(c,"main"):nullptr;
        require(c&&path&&!*path&&sqlite3_get_autocommit(c)!=0&&sqlite3_exec(c,"BEGIN",nullptr,nullptr,nullptr)==SQLITE_OK);
    }
    ~ReadSnapshot(){sqlite3_exec(db,"ROLLBACK",nullptr,nullptr,nullptr);}
};
class Query{
    std::unique_ptr<sqlite3_stmt,decltype(&sqlite3_finalize)> statement_{nullptr,sqlite3_finalize};
public:
    Query(sqlite3* db,const std::string& sql){
        sqlite3_stmt* raw=nullptr;
        const auto result=sqlite3_prepare_v2(db,sql.c_str(),-1,&raw,nullptr);
        statement_.reset(raw);require(result==SQLITE_OK&&raw&&sqlite3_stmt_readonly(raw));
    }
    void number(int at,std::int64_t n){require(sqlite3_bind_int64(statement_.get(),at,n)==SQLITE_OK);}
    void bind(int at,std::string_view value){require(value.size()<=32768&&sqlite3_bind_text(statement_.get(),at,value.data(),static_cast<int>(value.size()),SQLITE_TRANSIENT)==SQLITE_OK);}
    bool next(){const auto r=sqlite3_step(statement_.get());require(r==SQLITE_ROW||r==SQLITE_DONE);return r==SQLITE_ROW;}
    std::int64_t integer(int at)const{require(sqlite3_column_type(statement_.get(),at)==SQLITE_INTEGER);return sqlite3_column_int64(statement_.get(),at);}
    std::string text(int at,int limit=32768)const{
        require(sqlite3_column_type(statement_.get(),at)==SQLITE_TEXT);
        const auto* value=sqlite3_column_text(statement_.get(),at);const auto bytes=sqlite3_column_bytes(statement_.get(),at);
        require(value&&bytes>=0&&bytes<=limit);
        std::string text(reinterpret_cast<const char*>(value),static_cast<std::size_t>(bytes));
        require(text.find('\0')==text.npos);return text;
    }
};
bool table(sqlite3* db,std::string_view name){
    Query q(db,"SELECT 1 FROM sqlite_master WHERE name=? AND type IN ('table','view')");q.bind(1,name);
    return q.next();
}
}
MaterialCheckPlan ProjectStore::readLocalMaterialCheckPlan(std::int64_t id,std::string_view anonymousRoot) const try{
    if(id<=0||anonymousRoot.empty())return {MaterialPlanState::restricted};
    auto* db=connection_.get();ReadSnapshot snapshot(db);
    {
        // Explicit anonymous QA marker; absent production schema is never authorization.
        if(!table(db,"wb_cpp_material_check_fixture_scope"))return {MaterialPlanState::restricted};
        Query marker(db,"SELECT 1 FROM wb_cpp_material_check_fixture_scope WHERE singleton=1 AND kind='anonymous-material-check-v1' AND complete=1 AND root=? COLLATE BINARY");
        marker.bind(1,anonymousRoot);if(!marker.next()||marker.next())return {MaterialPlanState::restricted};
    }
    MaterialCheckPlan plan;plan.projectId=id;
    {
        // The bounded local-only slice accepts no merged family, remote or old
        // assignment evidence, archived/deleted or change-blocked project.
        Query owner(db,R"sql(SELECT p.name FROM projects p WHERE p.id=?1
          AND NOT EXISTS(SELECT 1 FROM project_merges m WHERE m.source_id=p.id OR m.target_id=p.id)
          AND NOT EXISTS(SELECT 1 FROM project_deletions d WHERE d.project_id=p.id)
          AND NOT EXISTS(SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
          AND NOT EXISTS(SELECT 1 FROM project_change_blocks c WHERE c.project_id=p.id)
          AND NOT EXISTS(SELECT 1 FROM original_site_bindings b WHERE b.project_id=p.id)
          AND NOT EXISTS(SELECT 1 FROM site_task_project_links b WHERE b.project_id=p.id)
          AND NOT EXISTS(SELECT 1 FROM original_site_reworks r WHERE r.old_id=p.id OR r.new_id=p.id)
          AND NOT EXISTS(SELECT 1 FROM original_site_deliveries d LEFT JOIN delivery_events e ON e.id=d.event_id
                         WHERE d.project_id=p.id OR e.project_id=p.id))sql");
        owner.number(1,id);if(!owner.next())return {MaterialPlanState::restricted};
        plan.projectName=owner.text(0,4096);require(!owner.next()&&!plan.projectName.empty());
    }
    {
        Query roots(db,"SELECT project_id,path FROM project_workspaces ORDER BY project_id LIMIT 10001");
        std::size_t n=0;while(roots.next()){
            require(++n<=10000);
            if(roots.integer(0)==id){require(plan.workspace.empty());plan.workspace=roots.text(1);}
            else plan.boundaries.push_back(roots.text(1)); // lexical only; never open another project's path
        }
    }
    if(table(db,"desktop_settings")){
        Query rule(db,"SELECT value FROM desktop_settings WHERE key=? COLLATE BINARY");
        rule.bind(1,"material_check_v1:"+std::to_string(id));
        if(rule.next()){plan.rules=rule.text(0,128*1024);require(!rule.next());}
    }
    if(table(db,"workflow_settings")){
        Query setting(db,"SELECT value FROM workflow_settings WHERE key='archive_root'");
        if(setting.next()){plan.archiveRoot=setting.text(0,32768);require(!setting.next());}
    }
    const bool history=table(db,"work_file_supersessions");
    if(history){
        Query conflict(db,R"sql(SELECT 1 FROM work_file_supersessions s
            JOIN work_files old ON old.id=s.old_file_id LEFT JOIN work_files newer ON newer.id=s.new_file_id
            WHERE old.project_id=? AND s.new_file_id IS NOT NULL
              AND (newer.id IS NULL OR newer.project_id!=old.project_id) LIMIT 1)sql");
        conflict.number(1,id);require(!conflict.next());
    }
    {
        Query files(db,std::string("SELECT f.id,f.path,f.filename,f.size,")+
            (history?"EXISTS(SELECT 1 FROM work_file_supersessions s WHERE s.old_file_id=f.id)":"0")+
            " FROM work_files f WHERE project_id=? ORDER BY id DESC LIMIT 501");
        files.number(1,id);std::size_t n=0;
        while(files.next()){
            require(++n<=500);auto bytes=files.integer(3);require(bytes>=0);
            auto path=files.text(1),filename=files.text(2,4096);
            const auto kind=files.integer(4)?MaterialRegistrationKind::history:MaterialRegistrationKind::current;
            if(kind==MaterialRegistrationKind::history)plan.excludedPaths.push_back(path);
            plan.registrations.push_back({files.integer(0),std::move(path),std::move(filename),bytes,kind});
        }
    }
    {
        Query zips(db,"SELECT z.id,z.path,z.filename,z.size FROM zips z JOIN zip_project_links l ON l.zip_id=z.id WHERE l.project_id=? ORDER BY z.id DESC LIMIT 501");
        zips.number(1,id);std::size_t n=0;while(zips.next()){
            require(++n<=500);plan.registrations.push_back({zips.integer(0),zips.text(1),zips.text(2,4096),zips.integer(3),MaterialRegistrationKind::archive});
        }
    }
    auto paths=[&](const char* name,const char* sql,std::vector<std::string>& output){
        if(!table(db,name))return;
        Query q(db,sql);std::size_t n=0;while(q.next()){require(++n<=10000);output.push_back(q.text(0));}
    };
    paths("zips","SELECT path FROM zips ORDER BY id LIMIT 10001",plan.excludedPaths);
    paths("workflow_archive_roots","SELECT path FROM workflow_archive_roots ORDER BY path LIMIT 10001",plan.boundaries);
    paths("document_history_roots","SELECT path FROM document_history_roots ORDER BY id LIMIT 10001",plan.boundaries);
    paths("project_delivery_archives","SELECT path FROM project_delivery_archives ORDER BY id LIMIT 10001",plan.boundaries);
    if(table(db,"project_delivery_archives")){
        Query archives(db,"SELECT id,path FROM project_delivery_archives WHERE project_id=? ORDER BY id DESC LIMIT 501");
        archives.number(1,id);std::size_t n=0;while(archives.next()){
            require(++n<=500);plan.registrations.push_back({archives.integer(0),archives.text(1),{},std::nullopt,MaterialRegistrationKind::archive});
        }
    }
    plan.state=MaterialPlanState::ready;return plan;
}catch(...){return {};}
EmptyDeliveryPlan ProjectStore::readLocalEmptyDeliveryPlan(std::int64_t id,std::string_view anonymousRoot) const try {
    // readLocalMaterialCheckPlan already owns the stable-ID, strictly anonymous
    // ownership and registered directory proof. This private memory snapshot
    // is never a business writer or a durable delivery authorization.
    auto materials=readLocalMaterialCheckPlan(id,anonymousRoot);
    if(materials.state==MaterialPlanState::restricted)return {EmptyDeliveryPlanState::restricted};
    if(materials.state!=MaterialPlanState::ready||!canEdit())return {};
    auto* db=connection_.get();ReadSnapshot read(db);
    Query row(db,R"sql(
        SELECT p.status,p.updated_at,
          p.delivered_at IS NOT NULL OR p.delivered_zip_id IS NOT NULL
          OR EXISTS(SELECT 1 FROM work_files f WHERE f.project_id=p.id)
          OR EXISTS(SELECT 1 FROM zips z WHERE z.project_id=p.id)
          OR EXISTS(SELECT 1 FROM zip_project_links l WHERE l.project_id=p.id)
          OR EXISTS(SELECT 1 FROM zip_project_approvals a WHERE a.project_id=p.id)
          OR EXISTS(SELECT 1 FROM zip_project_file_counts c WHERE c.project_id=p.id)
          OR EXISTS(SELECT 1 FROM zip_file_count_policies c WHERE c.project_id=p.id)
          OR EXISTS(SELECT 1 FROM project_delivery_archives a WHERE a.project_id=p.id)
          OR EXISTS(SELECT 1 FROM project_delivery_archive_attempts a WHERE a.project_id=p.id)
          OR EXISTS(SELECT 1 FROM local_empty_deliveries e WHERE e.project_id=p.id)
          OR EXISTS(SELECT 1 FROM delivery_events e WHERE e.project_id=p.id)
          OR EXISTS(SELECT 1 FROM project_delivery_history_markers e WHERE e.project_id=p.id)
          OR EXISTS(SELECT 1 FROM project_delivery_count_actions a WHERE a.project_id=p.id)
        FROM projects p WHERE p.id=?)sql");
    row.number(1,id);
    if(!row.next())return {EmptyDeliveryPlanState::restricted};
    auto status=row.text(0,32), updated=row.text(1,128);
    const bool recorded=row.integer(2)!=0||!materials.registrations.empty();
    require(!row.next()&&!updated.empty());
    if(recorded)return {EmptyDeliveryPlanState::recorded};
    if(status!="待开发"&&status!="开发中"&&status!="待交付")return {EmptyDeliveryPlanState::restricted};
    return {EmptyDeliveryPlanState::ready,std::move(materials),std::move(status),std::move(updated)};
}catch(...){return {};}
}
