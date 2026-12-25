#include "project_store.hpp"
#include "word_material_name.hpp"
#include <algorithm>
#include <filesystem>
#include <iostream>
#include <stdexcept>
using namespace workbox::prototype;
using namespace std::literals;
#define CHECK(x) do{if(!(x))throw std::runtime_error(#x);}while(0)
struct Task {std::int64_t id; const char* title; std::int64_t local=1,remote=1;};
int main(int argc,char** argv)try{
    CHECK(argc==2);
    ProjectStore store(std::filesystem::u8path(argv[1]));
    const std::vector<Task> actor{{1,"匿名巡检 V1.0"},{2,"匿名巡检 V2.0"},{3,"完整项目"},
        {4,"完整项目_操作手册"},{5,"完整项目_操作手册(2)"},{6,"同名材料"},{7,"同名材料"},
        {8,"外部全名"},{10,"历史项目"},{12,"匿名新轮",2,2},{14,"外部短名"},
        {17,"匿名巡检 V1.0（2）"},{18,"隐藏项目"},{20,"全宽项目"}};
    std::vector<std::string> taskNames;taskNames.reserve(actor.size());
    std::vector<std::string_view> ids;
    std::vector<CopiedSiteTaskIdentity> observed;
    std::vector<IntakeReviewBinding> packet;
    for(const auto& t:actor)taskNames.push_back("task-"+std::to_string(t.id));
    for(std::size_t i=0;i<actor.size();++i){
        const auto& t=actor[i];
        ids.push_back(taskNames[i]);observed.push_back({"fixture-material",taskNames[i],t.title,"r1"});
        packet.push_back({{t.id,t.local},"fixture-material",taskNames[i],t.title,"r1",t.remote});
    }
    const SiteBoardScope scope{"fixture-material",true,ids,7};
    auto probe=[&](std::string stem){
        auto tiers=orderedManualWordTiers(stem);CHECK(tiers);
        std::vector<std::string_view> views;
        for(const auto& n:*tiers)views.push_back(n);
        return store.projectFileIntakeReview(scope,7,observed,views,packet,nullptr,
                   FileIntakeNameMode::orderedKnownWordMaterialTail);
    };
    auto expect=[&](std::string stem,std::vector<IntakeReviewId> wanted){
        const auto r=probe(stem);
        if(!r||r->visible!=wanted||!r->needsDisambiguation||r->bindings.size()!=wanted.size())
            throw std::runtime_error("wrong tier/authority/confirmation: "+stem);
    };
    CHECK(orderedManualWordTiers("匿名巡检 V1.0_操作手册（２）")==std::optional(std::vector<std::string>{"匿名巡检 V1.0_操作手册（２）","匿名巡检 V1.0_操作手册","匿名巡检 V1.0"}));
    CHECK(!orderedManualWordTiers("任意项目_修正版")&&!orderedManualWordTiers("任意项目_操作手册(0)")&&
          !orderedManualWordTiers("任意项目_操作手册(2）")&&!orderedManualWordTiers("任意项目V2.0")&&
          !orderedManualWordTiers("任意项目_操作手册_未知尾缀"));
    expect("完整项目_操作手册",{{4,1}}); // old union gave both 3 and 4
    expect("完整项目_操作手册(2)",{{5,1}});
    expect("完整项目_操作手册（3）",{{4,1}});
    expect("匿名巡检 V1.0_操作手册(1)",{{1,1}});
    expect("匿名巡检 V2.0-用户手册",{{2,1}});
    expect("匿名巡检 V1.0_操作手册下载链接(2)",{{1,1}});
    expect("匿名巡检 V2.0_申请表-重新下载",{{2,1}});
    expect("匿名巡检 V1.0（2）_申请书",{{17,1}});
    expect("同名材料_申请表",{{6,1},{7,1}});
    expect("外部全名_操作手册",{});
    expect("历史项目_申请书",{});
    expect("隐藏项目_申请表",{});
    expect("外部短名_操作手册",{});
    expect("匿名新轮_操作手册",{});
#ifdef _WIN32
    expect("全宽项目_操作手册",{}); // UTF-8 fullwidth hidden literal is a blocker, never a candidate
#endif
    const std::array bad{"完整项目_操作手册"sv,"同名材料"sv};
    CHECK(!store.projectFileIntakeReview(scope,7,observed,bad,packet,nullptr,FileIntakeNameMode::orderedKnownWordMaterialTail));
    const std::array ordered{"完整项目_操作手册"sv,"完整项目"sv};
    CHECK(!store.projectFileIntakeReview(scope,7,observed,ordered,{},nullptr,FileIntakeNameMode::orderedKnownWordMaterialTail));
    CHECK(!store.projectFileIntakeReview(scope,6,observed,ordered,packet,nullptr,FileIntakeNameMode::orderedKnownWordMaterialTail));
    std::cout<<"actual SQLite ordered material tails passed\n";return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
