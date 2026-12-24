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
#include <string_view>

namespace workbox::prototype {
namespace {
void require(bool ok){if(!ok)throw std::runtime_error("local delivery history unavailable");}
struct ReadTransaction {
    sqlite3* db;
    explicit ReadTransaction(sqlite3* connection):db(connection){
        require(db&&sqlite3_get_autocommit(db)!=0);
        // ProjectStore owns an existing private memory copy, never open a
        // source file or use a different connection for this operation.
        const auto* file=sqlite3_db_filename(db,"main");
        require(file&&!*file&&sqlite3_exec(db,"BEGIN",nullptr,nullptr,nullptr)==SQLITE_OK);
    }
    ~ReadTransaction(){sqlite3_exec(db,"ROLLBACK",nullptr,nullptr,nullptr);}
};
struct Query {
    std::unique_ptr<sqlite3_stmt,decltype(&sqlite3_finalize)> stmt{nullptr,sqlite3_finalize};
    Query(sqlite3* db,const std::string& sql){
        sqlite3_stmt* raw=nullptr;
        const auto result=sqlite3_prepare_v2(db,sql.c_str(),-1,&raw,nullptr);
        stmt.reset(raw);
        require(result==SQLITE_OK&&stmt&&sqlite3_stmt_readonly(stmt.get()));
    }
    bool next(){
        const auto result=sqlite3_step(stmt.get());
        require(result==SQLITE_ROW||result==SQLITE_DONE);
        return result==SQLITE_ROW;
    }
    void id(std::int64_t value){require(sqlite3_bind_int64(stmt.get(),1,value)==SQLITE_OK);}
    void day(const std::optional<std::string>& value){
        require((value?sqlite3_bind_text(stmt.get(),2,value->data(),static_cast<int>(value->size()),SQLITE_TRANSIENT)
                      :sqlite3_bind_null(stmt.get(),2))==SQLITE_OK);
    }
    int type(int column) const{return sqlite3_column_type(stmt.get(),column);}
    std::int64_t integer(int column) const{
        require(type(column)==SQLITE_INTEGER);
        return sqlite3_column_int64(stmt.get(),column);
    }
    std::string text(int column,int max=32768) const{
        require(type(column)==SQLITE_TEXT);
        const auto* data=sqlite3_column_text(stmt.get(),column);
        const auto n=sqlite3_column_bytes(stmt.get(),column);
        require(data&&n>=0&&n<=max);
        return {reinterpret_cast<const char*>(data),static_cast<std::size_t>(n)};
    }
};
// Reverse traversal from the visible canonical root only. UNION terminates a
// damaged merge graph; a bounded family may never silently hide ownership.
const std::string family=R"sql(WITH RECURSIVE family(id) AS (
    SELECT ?1 UNION SELECT m.source_id FROM project_merges m JOIN family f ON m.target_id=f.id LIMIT 10001
) )sql";
constexpr std::size_t rowLimit=1000;
} // namespace

ProjectDeliveryHistory ProjectStore::readLocalDeliveryHistory(std::int64_t projectId,
    std::optional<std::string> day) const try {
    if(projectId<=0)return {DeliveryHistoryState::restricted,{}};
    if(day&&(day->size()!=10||projectExportBeijingDate(*day+"T00:00Z")!=day))return {};
    auto* db=connection_.get();
    const ReadTransaction reading(db);
    // Prove the whole canonical family is local before reading even one event.
    // Missing link/history tables fail closed through SQL preparation. An
    // absent signed-in account or local name match is NOT identity evidence.
    {
        Query allowed(db,family+R"sql(
          SELECT 1 FROM projects p
          WHERE p.id=?1 AND NOT EXISTS(SELECT 1 FROM project_merges WHERE source_id=p.id)
            AND NOT EXISTS(SELECT 1 FROM project_deletions WHERE project_id=p.id AND deleted_at IS NOT NULL)
            AND (SELECT count(*) FROM family)<=10000
            AND NOT EXISTS(SELECT 1 FROM family f LEFT JOIN projects x ON x.id=f.id WHERE x.id IS NULL)
            AND NOT EXISTS(SELECT 1 FROM original_site_bindings b JOIN family f ON f.id=b.project_id)
            AND NOT EXISTS(SELECT 1 FROM site_task_project_links b JOIN family f ON f.id=b.project_id)
            AND NOT EXISTS(SELECT 1 FROM original_site_reworks r JOIN family f ON f.id=r.old_id OR f.id=r.new_id)
            AND NOT EXISTS(SELECT 1 FROM original_site_deliveries d
                LEFT JOIN delivery_events e ON e.id=d.event_id
                JOIN family f ON f.id=d.project_id OR f.id=e.project_id)
        )sql");
        allowed.id(projectId);
        if(!allowed.next())return {DeliveryHistoryState::restricted,{}};
        require(!allowed.next());
    }
    bool hasActions=false;
    {
        Query actionSchema(db,"SELECT 1 FROM sqlite_master WHERE type='table' AND name='delivery_event_actions'");
        hasActions=actionSchema.next();
        if(hasActions)require(!actionSchema.next());
    }
    // Same date interval and SQL chronological ordering as published Python.
    // A database without correction history can expose the recorded facts,
    // never assert that those events are still effective.
    const std::string actionCols=hasActions?",a.id,a.voided,a.reason":",NULL,NULL,NULL";
    const std::string actionJoin=hasActions?R"sql(
        LEFT JOIN delivery_event_actions a ON a.id=(
            SELECT max(id) FROM delivery_event_actions WHERE event_id=e.id)
    )sql":"";
    Query rows(db,family+R"sql(
        SELECT e.id,e.project_id,e.project_name,e.batch_name,e.kind,e.occurred_at,e.archive_path,
               julianday(e.occurred_at)
    )sql"+actionCols+R"sql( FROM delivery_events e JOIN family f ON f.id=e.project_id )sql"+actionJoin+R"sql(
        WHERE (?2 IS NULL OR
              (julianday(e.occurred_at)>=julianday(?2||'T00:00:00+08:00') AND
               julianday(e.occurred_at)<julianday(?2||'T00:00:00+08:00')+1))
        ORDER BY julianday(e.occurred_at) DESC,e.id DESC LIMIT 1001
    )sql");
    rows.id(projectId);rows.day(day);
    ProjectDeliveryHistory result{DeliveryHistoryState::ready,{}};
    std::size_t read=0;
    while(rows.next()){
        if(++read>rowLimit)return {DeliveryHistoryState::tooMany,{}};
        ProjectDeliveryRecord event;
        event.id=rows.integer(0);event.originalProjectId=rows.integer(1);
        require(event.id>0&&event.originalProjectId>0);
        event.originalProjectName=rows.text(2,8192);event.batchName=rows.text(3,8192);
        event.kind=rows.text(4,128);
        if(rows.type(5)==SQLITE_TEXT)event.occurredAt=rows.text(5,256);
        // SQLite and our strict calendar parser must both recognize a date.
        if(rows.type(7)!=SQLITE_NULL)event.beijingDay=projectExportBeijingDate(event.occurredAt);
        if(day&&event.beijingDay!=day)continue;
        if(rows.type(6)==SQLITE_TEXT){
            auto location=rows.text(6);
            if(!location.empty())event.archiveLocation=std::move(location);
        }
        if(hasActions){
            if(rows.type(8)==SQLITE_NULL)event.disposition=DeliveryHistoryDisposition::recorded;
            else if(rows.type(8)==SQLITE_INTEGER&&rows.integer(8)>0&&rows.type(9)==SQLITE_INTEGER){
                const auto voided=rows.integer(9);
                if(voided==0||voided==1)event.disposition=voided==1?DeliveryHistoryDisposition::voided:
                    DeliveryHistoryDisposition::restored;
                if(rows.type(10)==SQLITE_TEXT)event.actionReason=rows.text(10,8192);
            }
        }
        result.events.push_back(std::move(event));
    }
    return result;
} catch(...) {return {};}

} // namespace workbox::prototype
