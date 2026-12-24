#include "project_store.hpp"
#include <algorithm>
#include <iostream>
#include <sstream>
#include <string_view>
#ifdef __linux__
#include <sqlite3.h>
#endif

namespace {
void check(bool answer,const char* reason) { if(!answer) throw std::runtime_error(reason); }

#ifdef __linux__
std::size_t openDescriptors()
{
    return static_cast<std::size_t>(std::distance(std::filesystem::directory_iterator("/proc/self/fd"),
                                                 std::filesystem::directory_iterator{}));
}
#endif

void emitProjection(const workbox::prototype::ProjectListing& listing)
{
    auto receipt=[](const workbox::prototype::IntakeReceiptBatch& batch) {
        std::cout<<'|'<<batch.id<<':'<<batch.total<<':'<<batch.delivered<<':'<<batch.pendingDelivery<<':'<<batch.label;
    };
    std::cout<<"COUNTS";
    for(auto n:listing.statusCounts) std::cout<<'|'<<n;
    std::cout<<'|'<<listing.receiptWarnings<<'|'<<listing.websiteCompletedCount<<'|'<<listing.receiptOptions.size();
    for(const auto& batch:listing.receiptOptions)receipt(batch);
    std::cout<<'\n';
    for(const auto& p:listing.projects) {
        std::cout<<"P:"<<p.id<<'|'<<p.name<<'|'<<static_cast<int>(p.status)<<'|'<<p.urgent<<'|'<<p.dueDate
            <<'|'<<p.batchName<<'|'<<p.blocked<<'|'<<p.intakeBatchTotal<<'|'<<p.intakeBatchId
            <<'|'<<static_cast<int>(p.collaboration)<<'|'<<p.originalUrgency<<'|'<<p.createdAt
            <<'|'<<p.notePreview<<'|'<<p.websiteCompleted;
        if(p.originalSiteBinding) {
            const auto& b=*p.originalSiteBinding;
            std::cout<<"|bind:"<<b.taskId<<':'<<b.accountUsername<<':'
                     <<(b.workspaceRegistered?(*b.workspaceRegistered?1:0):-1);
        } else std::cout<<"|no-bind";
        if(p.originalSiteBatch) {
            const auto& b=*p.originalSiteBatch;
            std::cout<<"|site:"<<b.id<<':'<<b.label<<':'<<b.total<<':'<<b.delivered<<':'<<b.pendingDelivery;
        } else std::cout<<"|no-site";
        for(const auto& batch:p.receiptBatches)receipt(batch);
        std::cout<<'\n';
    }
}
}

int main(int argc,char* argv[]) try {
    check(argc==3,"expected isolated database and expected IDs or rejection");
    const auto path=std::filesystem::u8path(argv[1]);
    const std::string_view expected=argv[2];
    const bool cycle=expected=="cycle";
    const bool shape=expected=="invalid-source";
    const bool rejection=cycle||shape;
    const auto attempts=rejection?12:1;
#ifdef __linux__
    check(sqlite3_initialize()==SQLITE_OK,"SQLite initialization failed");
    const auto memory=sqlite3_memory_used();
    auto* tracking=sqlite3_malloc(4096);
    check(tracking && sqlite3_memory_used()>memory,"SQLite memory accounting unavailable");
    sqlite3_free(tracking);
    check(sqlite3_memory_used()==memory,"SQLite memory accounting probe not released");
    const auto descriptors=openDescriptors();
#endif
    for(int i=0;i<attempts;++i) {
        bool rejected=false;
        try {
            workbox::prototype::ProjectStore store(path);
            check(!rejection,"unsafe merge graph admitted");
            const auto listing=store.listProjects();
            std::vector<std::int64_t> actual;
            for(const auto& p:listing.projects)actual.push_back(p.id);
            std::sort(actual.begin(),actual.end());
            std::vector<std::int64_t> want;
            std::istringstream values{std::string(expected)};
            std::string id;
            while(std::getline(values,id,','))want.push_back(std::stoll(id));
            check(actual==want,"normal merge project IDs changed");
            emitProjection(listing);
        } catch(const std::exception& error) {
            const std::string_view message=error.what();
            if(cycle && message.find("项目合并关系存在循环")!=std::string_view::npos)rejected=true;
            else if(shape && message.find("项目合并关系含无法核对的编号")!=std::string_view::npos)rejected=true;
            else throw;
        }
        check(rejected==rejection,"expected diagnostic did not occur");
#ifdef __linux__
        check(openDescriptors()==descriptors,"project store leaked native file descriptor");
        check(sqlite3_memory_used()==memory,"project store leaked SQLite heap on close/rejection");
#endif
    }
    std::cout<<"PASS attempts="<<attempts;
#ifdef __linux__
    std::cout<<" sqlite_heap_baseline="<<memory<<" fd_baseline="<<descriptors;
#endif
    std::cout<<'\n';
    return 0;
} catch(const std::exception& error) {
    std::cerr<<error.what()<<'\n';return 1;
}
