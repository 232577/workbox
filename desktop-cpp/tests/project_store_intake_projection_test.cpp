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
        std::cout << "review-only native intake projection OK\n";
        return 0;
    } catch (const std::exception& error) { std::cerr << error.what() << '\n'; return 1; }
}
