#include "project_store.hpp"
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <vector>

using namespace workbox::prototype;
namespace {
void check(bool ok,const char* problem){if(!ok)throw std::runtime_error(problem);}
std::vector<std::int64_t> ids(const ProjectDeliveryHistory& value){
    std::vector<std::int64_t> out;
    for(const auto& row:value.events)out.push_back(row.id);
    return out;
}
}
int main(int argc,char** argv) try{
    check(argc==4,"expected current, old and broken anonymous database");
    ProjectStore store(std::filesystem::u8path(argv[1]));
    const auto all=store.readLocalDeliveryHistory(1);
    check(all.state==DeliveryHistoryState::ready&&ids(all)==std::vector<std::int64_t>({103,102,101,104}),"canonical exact project history / event ordering");
    check(all.events[0].originalProjectId==4&&all.events[0].originalProjectName=="旧名称"&&
          all.events[0].disposition==DeliveryHistoryDisposition::restored&&!all.events[0].archiveLocation&&
          all.events[0].actionReason=="已恢复","merged identity / last correction / unknown archive");
    check(all.events[1].disposition==DeliveryHistoryDisposition::voided&&all.events[1].actionReason=="已撤销","voided event retained");
    check(all.events[2].disposition==DeliveryHistoryDisposition::recorded&&all.events[2].archiveLocation=="fixture-old.zip","raw registered location");
    check(!all.events[3].beijingDay&&all.events[3].occurredAt=="not-recorded","unknown date retained unclassified");
    const auto day=store.readLocalDeliveryHistory(1,"2026-12-24");
    check(day.state==DeliveryHistoryState::ready&&ids(day)==std::vector<std::int64_t>({103,102}),"Beijing day boundary");
    check(ids(store.readLocalDeliveryHistory(1,"2026-12-23"))==std::vector<std::int64_t>({101}),"previous day");
    check(ids(store.readLocalDeliveryHistory(2))==std::vector<std::int64_t>({105}),"same name separate ID");
    const auto empty=store.readLocalDeliveryHistory(3);
    check(empty.state==DeliveryHistoryState::ready&&empty.events.empty(),"empty local history");
    check(store.readLocalDeliveryHistory(1,"2026-02-30").state==DeliveryHistoryState::unavailable,"invalid date");
    for(auto id:{4,5,6,7,999}) {
        const auto refused=store.readLocalDeliveryHistory(id);
        check(refused.state==DeliveryHistoryState::restricted&&refused.events.empty(),"unverified local/foreign/merged target");
    }
    ProjectStore old(std::filesystem::u8path(argv[2]));
    const auto historical=old.readLocalDeliveryHistory(1);
    check(historical.state==DeliveryHistoryState::ready&&ids(historical)==ids(all),"legacy raw history");
    for(const auto& row:historical.events)check(row.disposition==DeliveryHistoryDisposition::unknown,"no corrections schema is unknown, not effective");
    ProjectStore broken(std::filesystem::u8path(argv[3]));
    const auto bad=broken.readLocalDeliveryHistory(1);
    check(bad.state==DeliveryHistoryState::unavailable&&bad.events.empty(),"broken schema not empty/success");
    std::cout<<"actual local project delivery history contract passed\n";return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
