#include "project_store.hpp"
#include <array>
#include <filesystem>
#include <iostream>
#include <stdexcept>

using namespace workbox::prototype;
using namespace std::literals;

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    try {
        ProjectStore store{std::filesystem::u8path(argv[1])};
        ProjectStore old{std::filesystem::u8path(argv[2])};
        const std::array ids{"t"sv, "x"sv, "x2"sv};
        SiteBoardScope scope{"actor", true, ids, 31};
        const std::array packet{
            CopiedSiteTaskIdentity{"actor", "t", "current", "r7"},
            CopiedSiteTaskIdentity{"actor", "x", "shadow", "r2"},
            CopiedSiteTaskIdentity{"actor", "x2", "shadow2", "r55"}};
        auto expect = [](bool ok, const char* which) { if (!ok) throw std::runtime_error(which); };
        auto view = [&](const ProjectStore& s, auto names, const SiteBoardScope& now,
                        std::uint64_t generation, auto& obs) {
            return s.projectIntakeReview(now, generation, obs, names);
        };
        auto same = [](const auto& result, std::vector<IntakeReviewId> wanted, bool other) {
            return result && result->visible == wanted && result->needsDisambiguation == other;
        };
        const std::array current{"current"sv}, alias{"prior spelling"sv};
        const std::array pair{"current"sv,"also recorded"sv};
        const std::array oldOnly{"past-only"sv};
        const std::array foreign{"other-private"sv}, blocked{"shadow"sv}, conflict{"shadow2"sv};
        expect(same(view(store,current,scope,31,packet),{{102,2}},true),"superseded namesake remains ambiguous");
        expect(same(view(store,alias,scope,31,packet),{{102,2}},false),"sole visible stored alias/round");
        expect(same(view(store,pair,scope,31,packet),{{102,2}},true),"unbound local evidence cannot be promoted");
        expect(same(view(store,oldOnly,scope,31,packet),{},true),"historical only");
        expect(same(view(store,foreign,scope,31,packet),{},true),"hidden-only reveals no identity");
        expect(same(view(store,blocked,scope,31,packet),{},true),"blocked target");
        expect(same(view(store,conflict,scope,31,packet),{},true),"multiply bound merged target");
        expect(same(view(store,std::array{"missing"sv},scope,31,packet),{},true),"absent and hidden indistinguishable");
        expect(!view(old,current,scope,31,packet),"old schema");
        expect(!view(store,current,scope,30,packet),"stale generation");
        const std::array twoIds{"t"sv,"x"sv};
        SiteBoardScope two{"actor",true,twoIds,31};
        const std::array oneObservation{packet[0]};
        expect(!view(store,alias,two,31,oneObservation),"complete scope T/U, only T observed");
        auto partial=scope; partial.complete=false;
        expect(!view(store,current,partial,31,packet),"partial scope");
        auto stale=packet; stale[0].revision="r6";
        expect(same(view(store,alias,scope,31,stale),{},true),"stale revision");
        auto renamed=packet; renamed[0].title="previous";
        expect(same(view(store,alias,scope,31,renamed),{},true),"stale title");
        auto duplicate=packet; duplicate[1]=duplicate[0];
        expect(!view(store,alias,scope,31,duplicate),"nonunique observed identity");
        auto wrong=packet; wrong[0].account="another";
        expect(!view(store,alias,scope,31,wrong),"wrong account packet");
        auto changed=scope; changed.sessionGeneration.reset();
        expect(!view(store,alias,changed,31,packet),"unknown session");
        expect(!view(store,std::array{"current"sv,""sv},scope,31,packet),"partial spellings");

        const auto fileCase=[&](std::string_view account,const auto& os,auto names) {
            std::vector<std::string_view> tids;
            for(const auto& o:os)tids.push_back(o.task);
            const SiteBoardScope verified{account,true,tids,31};
            return store.projectFileIntakeReview(verified,31,os,names);
        };
        const auto blockedOrdinal=[](const auto& r){return r&&r->ordinalNeedsProof&&r->needsDisambiguation&&
            r->visible.empty()&&r->bindings.empty();};
        const std::array missingAlias{
            CopiedSiteTaskIdentity{"ord-absent","a","3.24-pulse","r1"},
            CopiedSiteTaskIdentity{"ord-absent","b","24-pulse","r1"}};
        expect(blockedOrdinal(fileCase("ord-absent",missingAlias,std::array{"24-pulse"sv})),"unconfirmed ordinal blocks exact namesake");
        expect(blockedOrdinal(fileCase("ord-absent",missingAlias,std::array{"24-pulse(1)"sv,"24-pulse"sv})),"download variants cannot bypass");
        expect(same(fileCase("ord-absent",missingAlias,std::array{"3.24-pulse"sv}),{{201,1}},false),"full title stays literal");
        auto staleOrdinal=missingAlias;staleOrdinal[0].revision="stale";
        expect(blockedOrdinal(fileCase("ord-absent",staleOrdinal,std::array{"24-pulse"sv})),"stale potential cannot favor exact");
        const std::array idsOrdinal{"a"sv,"b"sv};
        SiteBoardScope verifiedOrdinal{"ord-absent",true,idsOrdinal,31};
        expect(same(store.projectIntakeReview(verifiedOrdinal,31,missingAlias,std::array{"3.24-pulse"sv,"24-pulse"sv}),
                    {{201,1},{202,1}},true),"exact full-board identity unaffected");
        const std::array known{
            CopiedSiteTaskIdentity{"ord-known","a","3.24-confirmed","r1"},
            CopiedSiteTaskIdentity{"ord-known","b","24-confirmed","r1"}};
        auto knownResult=fileCase("ord-known",known,std::array{"24-confirmed"sv});
        expect(same(knownResult,{{203,1},{204,1}},true)&&!knownResult->ordinalNeedsProof,"stored alias still manual");
        const std::array decimal{CopiedSiteTaskIdentity{"ord-decimal","a","3.24-decimal","r1"}};
        expect(same(fileCase("ord-decimal",decimal,std::array{"3.24-decimal"sv}),{{205,1}},false),"true decimal literal preserved");
        expect(blockedOrdinal(fileCase("ord-decimal",decimal,std::array{"24-decimal"sv})),"decimal suffix unproven; no invented alias");
        const std::array own{CopiedSiteTaskIdentity{"ord-own","a","25-hidden","r1"}};
        auto ownResult=fileCase("ord-own",own,std::array{"25-hidden"sv});
        expect(same(ownResult,{{207,1}},false)&&!ownResult->ordinalNeedsProof,"foreign ordinal cannot leak");
        const std::array wide{
            CopiedSiteTaskIdentity{"ord-wide","a","３．26-wide","r1"},CopiedSiteTaskIdentity{"ord-wide","b","26-wide","r1"}};
        expect(blockedOrdinal(fileCase("ord-wide",wide,std::array{"26-wide"sv})),"fullwidth explicit marker guarded");
        const std::array marker{
            CopiedSiteTaskIdentity{"ord-marker","a","3、27-marker","r1"},CopiedSiteTaskIdentity{"ord-marker","b","27-marker","r1"}};
        expect(blockedOrdinal(fileCase("ord-marker",marker,std::array{"27-marker"sv})),"list punctuation guarded");
        const std::array bare{CopiedSiteTaskIdentity{"ord-bare","a","24-bare","r1"}};
        auto bareResult=fileCase("ord-bare",bare,std::array{"bare"sv});
        expect(same(bareResult,{},true)&&!bareResult->ordinalNeedsProof,"never strip a bare numeric title");
        const std::array history{
            CopiedSiteTaskIdentity{"ord-history","a","4.25-history","r1"},CopiedSiteTaskIdentity{"ord-history","b","25-history","r1"}};
        expect(blockedOrdinal(fileCase("ord-history",history,std::array{"25-history"sv})),"potential different round cannot favor exact");
        const std::array sole{CopiedSiteTaskIdentity{"ord-only","a","3.24-only","r1"}};
        expect(blockedOrdinal(fileCase("ord-only",sole,std::array{"24-only"sv})),"unconfirmed solitary title not returned as candidate");

        const std::array oldHidden{
            CopiedSiteTaskIdentity{"ord-old","old-task","new-history-name","r2"},
            CopiedSiteTaskIdentity{"ord-old","p217","24-old-shadow","r1"}};
        expect(blockedOrdinal(fileCase("ord-old",oldHidden,std::array{"24-old-shadow"sv})),
               "immutable old title absent from current packet cannot preselect exact namesake");
        expect(same(fileCase("ord-old",oldHidden,std::array{"new-history-name"sv}),{{218,2}},false),
               "replacement literal remains existing exact projection; picker separately rejects round2");
        const std::array unavailable{CopiedSiteTaskIdentity{"ord-unavailable","p220","24-unavailable","r1"}};
        expect(blockedOrdinal(fileCase("ord-unavailable",unavailable,std::array{"24-unavailable"sv})),
               "unavailable same-account binding absent from packet blocks preselection");
        const std::array foreignHistory{CopiedSiteTaskIdentity{"ord-own-history","p225","25-foreign-history","r1"}};
        auto foreignHistoryResult=fileCase("ord-own-history",foreignHistory,std::array{"25-foreign-history"sv});
        expect(same(foreignHistoryResult,{{225,1}},false)&&!foreignHistoryResult->ordinalNeedsProof,
               "foreign immutable ordinal history cannot disclose existence");
        const std::array truncated{missingAlias[1]};
        expect(blockedOrdinal(fileCase("ord-absent",truncated,std::array{"24-pulse"sv})),
               "same-account missing potential despite asserted complete packet blocks");
        for(int limit:{16,17}){
            const std::string actor="ord-cap"+std::to_string(limit);
            std::vector<std::string> tasks,titles;
            tasks.reserve(limit);titles.reserve(limit);
            for(int k=1;k<=limit;++k){tasks.push_back("t"+std::to_string(k));titles.push_back(std::to_string(k)+".24-limit");}
            std::vector<CopiedSiteTaskIdentity> scopePacket;
            for(int k=0;k<limit;++k)scopePacket.push_back({actor,tasks[k],titles[k],"r1"});
            const auto r=fileCase(actor,scopePacket,std::array{"24-limit"sv});
            if(limit==16){
                std::vector<IntakeReviewId> wanted;
                for(int k=1;k<=16;++k)wanted.push_back({500+k,1});
                expect(same(r,wanted,true)&&!r->ordinalNeedsProof,"16 stored ordinal aliases remain all explicit choices");
            }else expect(blockedOrdinal(r),"17 stored ordinal aliases fail closed, no truncated list");
        }

        const std::array roundAlias{
            CopiedSiteTaskIdentity{"ord-round-alias","a","3.24-round-alias","r1"},
            CopiedSiteTaskIdentity{"ord-round-alias","b","24-round-alias","r1"}};
        expect(blockedOrdinal(fileCase("ord-round-alias",roundAlias,std::array{"24-round-alias"sv})),
               "old-round intake alias cannot leave another exact project as sole writable choice");
        const std::array copyAlias{
            CopiedSiteTaskIdentity{"ord-copy-only","a","3.24-copy-only","r1"},
            CopiedSiteTaskIdentity{"ord-copy-only","b","24-copy-only","r1"}};
        expect(blockedOrdinal(fileCase("ord-copy-only",copyAlias,std::array{"24-copy-only"sv})),
               "source_copy_alias is not current source_intake_alias evidence");
        const std::array localAlias{
            CopiedSiteTaskIdentity{"ord-local-alias","a","3.24-local","r1"},
            CopiedSiteTaskIdentity{"ord-local-alias","b","24-local","r1"}};
        expect(blockedOrdinal(fileCase("ord-local-alias",localAlias,std::array{"24-local"sv})),
               "local name alias not a current original-site intake proof");
#ifdef _WIN32
        const std::array casePair{
            CopiedSiteTaskIdentity{"ord-case","a","3.24-Case","r1"},CopiedSiteTaskIdentity{"ord-case","b","24-case","r1"}};
        expect(blockedOrdinal(fileCase("ord-case",casePair,std::array{"24-case"sv})),"casefold only blocks");
        const std::array spacePair{
            CopiedSiteTaskIdentity{"ord-space","a","3.  24-space","r1"},CopiedSiteTaskIdentity{"ord-space","b","24-space","r1"}};
        expect(blockedOrdinal(fileCase("ord-space",spacePair,std::array{"24-space"sv})),"repeated whitespace only blocks");
#endif
        const std::array fenceOnly{CopiedSiteTaskIdentity{"ord-fence","t","24-account-fence","r1"}};
        expect(same(fileCase("ord-fence",fenceOnly,std::array{"24-account-fence"sv}),{{236,1}},false),
               "17 foreign rows do not consume own SQL budget");
        std::vector<std::string> supersetTasks,supersetTitles;
        supersetTasks.reserve(17);supersetTitles.reserve(17);
        for(int k=1;k<=17;++k){supersetTasks.push_back("t"+std::to_string(k));supersetTitles.push_back(std::to_string(k)+"x24-budget");}
        std::vector<CopiedSiteTaskIdentity> supersetPacket{{"ord-superset","t","24-budget","r1"}};
        for(int k=0;k<17;++k)supersetPacket.push_back({"ord-superset",supersetTasks[k],supersetTitles[k],"r1"});
        expect(blockedOrdinal(fileCase("ord-superset",supersetPacket,std::array{"24-budget"sv})),
               "actual ownSql LIMIT17 rejects conservative superset without earlier observed cap");

#ifdef _WIN32
        const std::array hiddenCase{CopiedSiteTaskIdentity{"ord-hidden-case","b","24-case","r1"}};
        expect(blockedOrdinal(fileCase("ord-hidden-case",hiddenCase,std::array{"24-case"sv})),
               "unavailable same-account normalized-only title blocks false exact preselection");
        const std::array hiddenSpaces{
            CopiedSiteTaskIdentity{"ord-hidden-space","b","25-code","r1"},
            CopiedSiteTaskIdentity{"ord-hidden-space","old-task","new-hidden-name","r2"}};
        expect(blockedOrdinal(fileCase("ord-hidden-space",hiddenSpaces,std::array{"25-code"sv})),
               "immutable old title with repeated spaces, absent current title, blocks exact namesake");
        const std::array hiddenWide{CopiedSiteTaskIdentity{"ord-hidden-wide","b","26-wide","r1"}};
        expect(blockedOrdinal(fileCase("ord-hidden-wide",hiddenWide,std::array{"26-wide"sv})),
               "hidden fullwidth normalized-only title blocks");
        const std::array foreignNormalized{CopiedSiteTaskIdentity{"ord-own-norm","a","24-foreign","r1"}};
        expect(same(fileCase("ord-own-norm",foreignNormalized,std::array{"24-foreign"sv}),{{244,1}},false),
               "foreign normalized-only title not disclosed");
        const std::array decimalLiteral{CopiedSiteTaskIdentity{"ord-decimal-norm","a","3.24-real","r1"}};
        expect(same(fileCase("ord-decimal-norm",decimalLiteral,std::array{"3.24-real"sv}),{{245,1}},false),
               "full decimal literal is not its possible remainder");
        const std::array largeScope{CopiedSiteTaskIdentity{"ord-large","current","large-literal","r1"}};
        const std::array largeIds{"current"sv};SiteBoardScope largeVerified{"ord-large",true,largeIds,31};
        OrdinalRiskCache largeMemo;
        expect(same(store.projectFileIntakeReview(largeVerified,31,largeScope,std::array{"large-literal"sv},{},&largeMemo),{{9000,1}},false),
               "1100 unrelated hidden shaped rows do not globally block ordinary file");
        expect(same(store.projectFileIntakeReview(largeVerified,31,largeScope,std::array{"large-literal"sv},{},&largeMemo),{{9000,1}},false),
               "per-operation memo is comparison-only, still requires fresh projection");
#endif
        std::cout << "review-only native intake projection OK\n";
        return 0;
    } catch (const std::exception& error) { std::cerr << error.what() << '\n'; return 1; }
}
