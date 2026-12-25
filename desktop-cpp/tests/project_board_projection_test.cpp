#include "board_projection_reference.hpp"
#if __has_include("project_board_projection.hpp")
#include "project_board_projection.hpp"
#define HAS_PRODUCTION_BOARD_PROJECTION 1
#endif

#include <algorithm>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <stdexcept>

namespace {
using namespace workbox::prototype;
using namespace workbox::prototype::board_reference;

void check(bool condition, const char* message)
{
    if (!condition) throw std::runtime_error(message);
}

void exercise(const std::vector<Project>& projects, std::optional<std::int64_t> selected)
{
    const int n = static_cast<int>(projects.size());
    std::size_t referenceReads=0, candidateReads=0;
    const auto expected = threePassProjection(n,selected,[&](int row)->const Project& {
        ++referenceReads;
        return projects.at(static_cast<std::size_t>(row));
    });
    Projection actual;
#ifdef HAS_PRODUCTION_BOARD_PROJECTION
    const auto built = buildBoardProjection(n,selected,[&](int row)->const Project& {
        ++candidateReads;
        return projects.at(static_cast<std::size_t>(row));
    });
    for (std::size_t lane=0;lane<actual.size();++lane) {
        const auto& plan=built.lanes[lane];
        for (const auto& ref:plan.rows) actual[lane].push_back({ref.sourceRow,ref.header});
        check(plan.projectCount==std::count_if(actual[lane].begin(),actual[lane].end(),
            [](const Row& row){return !row.header;}),"incorrect lane count");
    }
    for (const auto& p:projects) {
        const auto old=group(p,selected);
        const auto current=boardGroup(p,selected);
        check(static_cast<int>(current.kind)==old.kind &&
            boardGroupIdentity(current)==std::to_string(old.kind)+":"+old.key &&
            current.receipt==old.receipt,"group priority/identity changed");
    }
#else
    // Before production implementation exists, execute the frozen three-pass
    // algorithm as the baseline. This deliberately fails the work invariant.
    actual = threePassProjection(n,selected,[&](int row)->const Project& {
        ++candidateReads;
        return projects.at(static_cast<std::size_t>(row));
    });
#endif
    check(actual==expected,"header/card order or source row mapping differs");
    std::vector<int> seen(projects.size(),0);
    for (const auto& lane:actual)
        for (const auto& row:lane)
            if (!row.header) ++seen.at(static_cast<std::size_t>(row.sourceRow));
    check(std::all_of(seen.begin(),seen.end(),[](int n){return n==1;}),"lost or duplicate project");
    check(referenceReads==projects.size()*3,"reference work mismatch");
    std::cout << "rows=" << n << " selected=" << selected.value_or(0)
              << " source reads old=" << referenceReads << " actual=" << candidateReads << '\n';
    check(candidateReads==projects.size(),"board projection must classify each source row exactly once");
}

std::vector<Project> noisyProjects()
{
    std::vector<Project> values;
    for (int i=0;i<192;++i) {
        Project p{};
        p.id=30000+i;
        p.name=i%2 ? "同名" : "匿名";
        p.status=static_cast<Status>(i%4);
        p.websiteCompleted=i%17==0;
        p.intakeBatchId=i%9-3;
        p.intakeBatchTotal=17;
        p.batchName="相同批次";
        if (i%5==0) p.originalSiteBatch=OriginalSiteBatch{i%10==0?"2":"orig","同名批次",11,1,2};
        if (i%7==0) p.originalSiteBinding=OriginalSiteBinding{"id","fixture",true};
        if (i%3==0) p.receiptBatches={{1,4,0,0,"one"},{2,6,0,0,"two"}};
        if (i%11==0) p.receiptBatches.push_back({3,4,0,0,"three"});
        if (i%13==0) p.originalSiteBatch=OriginalSiteBatch{"","空字串",1,0,0};
        values.push_back(std::move(p));
    }
    return values;
}

// Read optional exact P0-derived projection rows (anonymous only). This
// portable check cannot claim Qt or native ProjectStore runtime coverage.
std::vector<Project> loadProjection(const char* path)
{
    std::ifstream in(path);
    check(static_cast<bool>(in),"missing projection input");
    std::vector<Project> values;
    std::size_t n{};
    in >> n;
    check(n==5000 || n==20000,"unexpected projection count");
    for(std::size_t i=0;i<n;++i) {
        Project p{};
        int status, website, site, binding;
        std::size_t receipts{};
        in>>p.id>>status>>website>>p.intakeBatchId>>p.intakeBatchTotal
          >>std::quoted(p.name)>>std::quoted(p.batchName)>>site;
        if(site) {
            OriginalSiteBatch b{};
            in>>std::quoted(b.id)>>std::quoted(b.label)>>b.total>>b.delivered>>b.pendingDelivery;
            p.originalSiteBatch=std::move(b);
        }
        in>>binding;
        if(binding) p.originalSiteBinding=OriginalSiteBinding{"fixture","p0-anonymous",{}};
        in>>receipts;
        check(status>=0 && status<=3 && (website==0 || website==1) && receipts<=100,"bad projection row");
        p.status=static_cast<Status>(status);
        p.websiteCompleted=website==1;
        for(std::size_t j=0;j<receipts;++j) {
            IntakeReceiptBatch receipt{};
            in>>receipt.id>>receipt.total>>receipt.delivered>>receipt.pendingDelivery>>std::quoted(receipt.label);
            p.receiptBatches.push_back(std::move(receipt));
        }
        check(static_cast<bool>(in),"truncated projection");
        values.push_back(std::move(p));
    }
    in>>std::ws;
    check(in.eof(),"trailing projection rows");
    return values;
}
}

int main(int argc,char** argv)
{
    try {
        const auto noisy=noisyProjects();
        for (const auto selected:{std::optional<std::int64_t>{},std::optional<std::int64_t>{1},
                                  std::optional<std::int64_t>{2},std::optional<std::int64_t>{999}})
            exercise(noisy,selected);
        auto changed=noisy;
        std::reverse(changed.begin(),changed.end());
        changed.erase(changed.begin()+3,changed.begin()+12);
        changed[5].status=Status::delivered;
        changed[10].websiteCompleted=!changed[10].websiteCompleted;
        exercise(changed,2);
        exercise({},2);
        for(int i=1;i<argc;++i) {
            const auto source=loadProjection(argv[i]);
            exercise(source,std::nullopt);
            exercise(source,1);
        }
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<e.what()<<'\n';
        return 1;
    }
}
