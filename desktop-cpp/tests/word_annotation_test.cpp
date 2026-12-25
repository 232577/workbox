#include "project_store.hpp"
#include "word_material_name.hpp"
#ifdef _WIN32
#include <winsqlite/winsqlite3.h>
#else
#include <sqlite3.h>
#endif
#include <algorithm>
#include <array>
#include <filesystem>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>
using namespace workbox::prototype;
using namespace std::literals;
#define CHECK(x) do{if(!(x))throw std::runtime_error(#x);}while(0)
struct Task {std::int64_t id; const char* title; std::int64_t local=1,remote=1;};
int main(int argc,char** argv)try{
    CHECK(argc==2);
    ProjectStore store(std::filesystem::u8path(argv[1]));
    const std::vector<Task> actor{{1,"匿名资料系统"},{2,"匿名资料系统_移动端"},{3,"匿名资料系统_移动端_甲组"},
        {4,"匿名资料系统_移动端_甲组"},{5,"匿名资料系统_客户备注"},{6,"匿名版本 V1.0"},{7,"匿名版本 V2.0"},
        {8,"历史项目"},{10,"外部项目"},{12,"隐藏项目"},{14,"轮次项目"},{15,"轮次项目_新轮",2,2},
        {17,"匿名其他系统"},{18,"冲突短名"},{20,"归档项目"},{21,"归档项目_移动端"},{22,"已删项目"},{23,"已删项目_移动端"},
        {24,"全宽项目"},{26,"版本基座"},{27,"版本基座_V1.0"},{28,"版本基座_V2.0"}};
    std::vector<std::string> taskNames;taskNames.reserve(actor.size());
    std::vector<std::string_view> ids;std::vector<CopiedSiteTaskIdentity> observed;std::vector<IntakeReviewBinding> packet;
    for(const auto& t:actor)taskNames.push_back("task-"+std::to_string(t.id));
    for(std::size_t i=0;i<actor.size();++i){
        const auto& t=actor[i];ids.push_back(taskNames[i]);observed.push_back({"fixture-annotation",taskNames[i],t.title,"r1"});
        packet.push_back({{t.id,t.local},"fixture-annotation",taskNames[i],t.title,"r1",t.remote});
    }
    const SiteBoardScope scope{"fixture-annotation",true,ids,7};
    constexpr auto mode=FileIntakeNameMode::orderedOpenWordAnnotation;
    auto viewsFor=[](const std::vector<std::string>& v){
        std::vector<std::string_view> out;for(const auto& x:v)out.push_back(x);return out;
    };
    auto probe=[&](std::string_view stem){
        auto tiers=orderedOpenWordAnnotationTiers(stem);CHECK(tiers);
        const auto names=viewsFor(*tiers);
        return store.projectFileIntakeReview(scope,7,observed,names,packet,nullptr,mode);
    };
    unsigned cases=0;
    auto verify=[&](const std::optional<IntakeReviewProjection>& r,std::vector<IntakeReviewId> wanted,std::string_view stem){
        if(!r||r->visible!=wanted||r->bindings.size()!=wanted.size()||!r->needsDisambiguation||!r->ordinalAliases.empty())
            throw std::runtime_error("wrong annotation/authority: "+std::string(stem));
        for(std::size_t i=0;i<wanted.size();++i){
            const auto b=std::find_if(packet.begin(),packet.end(),[&](const auto& x){return x.id==wanted[i];});
            CHECK(b!=packet.end()&&r->bindings[i].id==b->id&&r->bindings[i].title==b->title&&
                  r->bindings[i].account==b->account&&r->bindings[i].task==b->task&&
                  r->bindings[i].revision==b->revision&&r->bindings[i].remoteRound==1);
        }
        ++cases;
    };
    auto expect=[&](std::string_view stem,std::vector<IntakeReviewId> wanted){verify(probe(stem),std::move(wanted),stem);};
    CHECK(orderedOpenWordAnnotationTiers("匿名资料系统_移动端_客户备注")==
          std::optional(std::vector<std::string>{"匿名资料系统_移动端_客户备注","匿名资料系统_移动端","匿名资料系统"}));
    CHECK(orderedOpenWordAnnotationTiers("匿名资料系统_客户备注（２）")==
          std::optional(std::vector<std::string>{"匿名资料系统_客户备注（２）","匿名资料系统_客户备注","匿名资料系统"}));
    CHECK(!orderedOpenWordAnnotationTiers("匿名资料系统备注")&&!orderedOpenWordAnnotationTiers("匿名资料系统_　＿")&&
          !orderedOpenWordAnnotationTiers("匿名资料系统_备注(0)")&&!orderedOpenWordAnnotationTiers("匿名资料系统_备注(2）")&&
          !orderedOpenWordAnnotationTiers("匿名资料系统/附注")&&!orderedOpenWordAnnotationTiers("匿名资料系统_附注\n"));
    std::string excessive="匿名资料系统";for(int i=0;i<18;++i)excessive+="_段";CHECK(!orderedOpenWordAnnotationTiers(excessive));
    expect("匿名资料系统_任意附注",{{1,1}});
    expect("匿名资料系统＿全角下划线",{{1,1}});
    expect("匿名资料系统_任意英文(note)-附注17",{{1,1}});
    expect("匿名资料系统_草稿待核对",{{1,1}});
    expect("匿名资料系统_备注_代码（C#+Python）_v2.0 (2)",{{1,1}});
    expect("匿名资料系统_客户备注",{{5,1}}); // complete registered title first
    expect("匿名资料系统_客户备注（２）",{{5,1}}); // exact existing numbered copy spelling before annotation
    expect("匿名资料系统_移动端_客户备注",{{2,1}});
    expect("匿名资料系统_移动端_甲组_客户备注",{{3,1},{4,1}});
    expect("匿名版本 V1.0_任意附注",{{6,1}});
    expect("匿名版本 V2.0_任意附注",{{7,1}});
    expect("版本基座_V1.0_草稿",{{27,1}});
    expect("版本基座_V2.0_草稿",{{28,1}});
    expect("版本基座_V9.0_草稿",{}); // do not erase an unknown version to a shorter existing identity
    expect("版本基座_备注_v9.0 (2)",{{26,1}}); // version later within explicit annotation, not identity
    expect("匿名资料系统2_备注",{});expect("匿名资料系统-2_备注",{});expect("匿名资料系统(2)_备注",{});expect("匿名资料_备注",{});
    expect("历史项目_移动端_客户备注",{});
    expect("外部项目_移动端_客户备注",{});
    expect("隐藏项目_移动端_客户备注",{});
    expect("归档项目_移动端_客户备注",{});
    expect("已删项目_移动端_客户备注",{});
    expect("轮次项目_新轮_客户备注",{});
    expect("冲突短名_客户备注",{});expect("冲突短名_客户备注(2)",{}); // foreign full or copy literal blocks shorter
    expect("匿名资料系统_旧别名_客户备注",{}); // existing old/historical alias is a blocker, not current authorization
#ifdef _WIN32
    expect("全宽项目_客户备注",{}); // normalized foreign complete spelling blocks; never a normalized route
#endif
    const auto tiers=orderedOpenWordAnnotationTiers("匿名资料系统_任意附注");CHECK(tiers);
    const auto names=viewsFor(*tiers);
    const std::array tamper{"匿名资料系统_任意附注"sv,"匿名其他系统"sv};
    CHECK(!store.projectFileIntakeReview(scope,7,observed,tamper,packet,nullptr,mode));
    CHECK(!store.projectFileIntakeReview(scope,7,observed,names,{},nullptr,mode));
    CHECK(!store.projectFileIntakeReview(scope,6,observed,names,packet,nullptr,mode));
    auto incomplete=packet;incomplete.pop_back();
    CHECK(!store.projectFileIntakeReview(scope,7,observed,names,incomplete,nullptr,mode));
    // Use the actual shared transaction kernel on the exact disposable fixture.
    sqlite3* raw=nullptr;CHECK(sqlite3_open_v2(argv[1],&raw,SQLITE_OPEN_READWRITE|SQLITE_OPEN_PRIVATECACHE,nullptr)==SQLITE_OK);
    std::unique_ptr<sqlite3,decltype(&sqlite3_close)> db(raw,sqlite3_close);
    auto sql=[&](const char* query){CHECK(sqlite3_exec(db.get(),query,nullptr,nullptr,nullptr)==SQLITE_OK);};
    auto tx=[&](std::string_view stem,std::int64_t serial=19) {
        auto a=orderedOpenWordAnnotationTiers(stem);CHECK(a);auto v=viewsFor(*a);
        return projectFileIntakeReviewInTransaction(db.get(),scope,7,serial,observed,v,packet,nullptr,mode);
    };
    CHECK(!tx("匿名资料系统_任意附注")); // no autocommit bypass
    sql("BEGIN IMMEDIATE");
    verify(tx("匿名资料系统_任意附注"),{{1,1}},"tx current");
    verify(tx("匿名资料系统_移动端_甲组_客户备注"),{{3,1},{4,1}},"tx longest ambiguity");
    verify(tx("外部项目_移动端_客户备注"),{},"tx foreign");
    CHECK(!tx("匿名资料系统_任意附注",20));
    // Same trusted packet can become insufficient if new historical evidence
    // appears after review; actual transaction must reject, not route shorter.
    verify(tx("匿名资料系统_临时附注"),{{1,1}},"tx prechange");
    sql("INSERT INTO project_name_aliases(project_id,name,normalized_name,operation_id) VALUES(17,'匿名资料系统_临时附注','匿名资料系统_临时附注','anonymous-late-alias')");
    verify(tx("匿名资料系统_临时附注"),{},"tx late competing recorded full name");
    sql("ROLLBACK");
    sql("BEGIN IMMEDIATE");
    verify(tx("匿名资料系统_临时附注"),{{1,1}},"tx rollback recheck");
    sql("ROLLBACK");
    std::cout<<"actual SQLite open annotation projection passed ("<<cases<<" exact scope/recheck cases)\n";return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
