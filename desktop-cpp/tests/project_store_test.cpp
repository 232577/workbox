#include "project_store.hpp"
#include "project_name_comparison.hpp"
#include "../experiments/verified_login_lifecycle.hpp"
#include "zip_source_integrity.hpp"

#include <algorithm>
#include <array>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <utility>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace {

using workbox::prototype::ProjectListing;
using workbox::prototype::ProjectStore;
using workbox::prototype::Status;
using Id = std::int64_t;

void check(bool condition, const char* message) {
    if (!condition) {
        throw std::runtime_error(message);
    }
}

std::vector<Id> projectIds(const ProjectListing& listing) {
    std::vector<Id> ids;
    for (const auto& project : listing.projects) {
        ids.push_back(project.id);
    }
    return ids;
}

void expectRejected(ProjectStore& store, std::span<const Id> ids, Status status) {
    try {
        store.setProjectStatus(ids, status);
    } catch (const std::exception&) {
        return;
    }
    throw std::runtime_error("The store accepted a disallowed change.");
}

void expectUnreadable(const std::filesystem::path& source) {
    try {
        const ProjectStore denied(source);
    } catch (const std::exception&) {
        return;
    }
    throw std::runtime_error("The store opened a missing or incompatible source.");
}

int run(const std::filesystem::path& source, const std::filesystem::path& incompatible,
        const std::filesystem::path& legacy, const std::filesystem::path& broken,
        const std::filesystem::path& unversioned, const std::filesystem::path& future,
        const std::filesystem::path& readySite) {
    ProjectStore store(source);
    {
        using workbox::prototype::SiteBoardScope;
        const auto exact = store.listExactProjectNameCandidates(2, "不存在的项目");
        check(exact && exact->empty(), "No exact spelling is not a rename approval.");
        check(!store.listExactProjectNameCandidates(5, "不存在的项目") &&
                  !store.listExactProjectNameCandidates(999, "不存在的项目") &&
                  !store.listExactProjectNameCandidates(3, "不存在的项目"),
              "Archived, missing, and unverified remote sources cannot be previewed.");
        const std::array<std::string_view, 1> tasks{"202"};
        const SiteBoardScope visible{"fixture-material", true, tasks};
        check(store.listExactProjectNameCandidates(3, "不存在的项目", &visible).has_value(),
              "A verified current account exposes its own source.");
        const auto nameFor = [&](Id id) {
            const auto listing = store.listProjects({}, std::nullopt, id == 5);
            const auto it = std::find_if(listing.projects.begin(), listing.projects.end(),
                [id](const auto& row) { return row.id == id; });
            if (it == listing.projects.end()) throw std::runtime_error("Missing fixture name.");
            return it->name;
        };
        const auto matches = store.listExactProjectNameCandidates(2, nameFor(5));
        check(matches && matches->size() == 1 && matches->front().id == 5 && matches->front().blocked,
              "An archived same-name candidate must not be reported as actionable.");
        const auto hidden = store.listExactProjectNameCandidates(2, nameFor(3));
        const auto remote = store.listExactProjectNameCandidates(2, nameFor(3), &visible);
        const auto self = store.listExactProjectNameCandidates(2, nameFor(2));
        check(hidden && hidden->empty() && remote && remote->size() == 1 && remote->front().id == 3 &&
                  self && self->empty(),
              "Lookup must exclude self, hide other accounts, and resolve only verified remote IDs.");
        const auto paddedRemote = "  " + nameFor(3) + "  ";
        const auto normalized = store.previewNormalizedProjectName(2, paddedRemote, &visible);
        const auto hiddenNormalized = store.previewNormalizedProjectName(2, paddedRemote);
        const auto invalid = store.previewNormalizedProjectName(2, "\xf0\x80\x80\x80", &visible);
        const auto archived = store.previewNormalizedProjectName(2, "  " + nameFor(5) + "  ");
        check(normalized && hiddenNormalized && invalid && archived,
              "Visible editable sources need a preview, including an explicit unknown result.");
#ifdef _WIN32
        using workbox::prototype::comparisonProjectName;
        check(comparisonProjectName("ＡＩ 资料系统") == std::optional<std::string>("ai 资料系统") &&
                  comparisonProjectName("ai   资料系统") == comparisonProjectName("ＡＩ 资料系统") &&
                  comparisonProjectName("Straße") == std::optional<std::string>("strasse"),
              "Match full-width and case-folded names using the released Python spelling rules.");
        check(comparisonProjectName("设备（1）") != comparisonProjectName("设备（2）") &&
                  !comparisonProjectName("设备\U0001e030"),
              "Retain semantic numbers and stop on unsupported newer characters.");
        check(normalized->complete && normalized->candidates.size() == 1 &&
                  normalized->candidates.front().id == 3 && normalized->candidates.front().name == nameFor(3),
              "Normalized candidate uses the original account, ID and display spelling.");
        check(hiddenNormalized->complete && hiddenNormalized->candidates.empty() &&
                  !invalid->complete && invalid->candidates.empty(),
              "Never treat malformed input or a hidden account as an actionable match.");
        check(archived->complete && archived->candidates.size() == 1 && archived->candidates.front().blocked,
              "Matching an archived project remains blocked.");
        const auto uncertain = ProjectStore(readySite).previewNormalizedProjectName(2, nameFor(5));
        check(uncertain && !uncertain->complete && uncertain->candidates.size() == 1 &&
                  uncertain->candidates.front().id == 5 && uncertain->candidates.front().blocked,
              "An unsupported visible stored title makes the scan incomplete even with a known match.");
        ProjectStore mergeTrial(source);
        const SiteBoardScope session{"fixture-material", true, tasks, 7};
        const auto pair = mergeTrial.freezeProjectMergePair(2, 3, paddedRemote, session);
        check(pair && mergeTrial.recheckProjectMergePair(*pair, session),
              "Keep the chosen source and target under the same verified login.");
        check(!mergeTrial.freezeProjectMergePair(2, 3, paddedRemote, visible) &&
              !mergeTrial.freezeProjectMergePair(2, 2, paddedRemote, session) &&
              !mergeTrial.freezeProjectMergePair(2, 5, nameFor(5), session),
              "Do not freeze without login proof, for self, or for an archived destination.");
        const SiteBoardScope loginChanged{"fixture-material", true, tasks, 8};
        const SiteBoardScope switched{"fixture-office", true, tasks, 7};
        const SiteBoardScope unverified{"fixture-material", false, tasks, 7};
        const std::array<std::string_view, 1> changedTasks{"201"};
        const SiteBoardScope differentSnapshot{"fixture-material", true, changedTasks, 7};
        check(!mergeTrial.recheckProjectMergePair(*pair, loginChanged) &&
              !mergeTrial.recheckProjectMergePair(*pair, switched) &&
              !mergeTrial.recheckProjectMergePair(*pair, unverified) &&
              !mergeTrial.recheckProjectMergePair(*pair, differentSnapshot),
              "A stale login or task snapshot invalidates the chosen pair.");
        auto updated = mergeTrial.readProjectDetails(2);
        updated.notes += "new local note";
        mergeTrial.updateProjectDetails(2, updated);
        check(!mergeTrial.recheckProjectMergePair(*pair, session),
              "Changing local metadata requires a new preview.");
#else
        check(!normalized->complete && normalized->candidates.empty(),
              "Missing normalization backend must not imply a unique name.");
#endif
    }
    {
        ProjectStore detailTrial(source);
        const auto before = detailTrial.readProjectDetails(1);
        check(before.notes == "review note" && before.dueDate == "2026-12-20",
              "Exact project details must return saved notes and optional due date.");
        check(detailTrial.readProjectDetails(2).notes.empty() && !detailTrial.readProjectDetails(2).dueDate,
              "An existing project without a details row needs empty defaults.");
        const std::string note = "  原样备注\n100% _  ";
        detailTrial.updateProjectDetails(1, {note, "2028-02-29"});
        auto after = detailTrial.readProjectDetails(1);
        check(after.notes == note && after.dueDate == "2028-02-29" &&
                  ProjectStore(source).readProjectDetails(1).notes == before.notes,
              "Exact notes must round-trip only in the private draft.");
        const auto savedDetails = detailTrial.saveTrialCopy(source.parent_path() / "native-trial-details");
        const ProjectStore reopenedDetails(savedDetails);
        const auto saved = reopenedDetails.readProjectDetails(1);
        const auto original = ProjectStore(source).readProjectDetails(1);
        check(saved.notes == note && saved.dueDate == "2028-02-29" &&
                  reopenedDetails.listProjects().statusCounts == store.listProjects().statusCounts &&
                  reopenedDetails.readProjectDetails(2).notes.empty() &&
                  !reopenedDetails.readProjectDetails(2).dueDate &&
                  original.notes == before.notes && original.dueDate == before.dueDate,
              "Explicit trial save and reopen must keep the edited fields without touching the source or another project.");
        detailTrial.updateProjectDetails(1, {"", ""});
        check(detailTrial.readProjectDetails(1).notes.empty() && !detailTrial.readProjectDetails(1).dueDate,
              "An empty optional date removes the existing deadline.");
        const auto rejects = [](auto&& edit) {
            try { edit(); } catch (const std::exception&) { return true; }
            return false;
        };
        for (const Id id : {0, 5, 6, 7, 8, 999}) {
            check(rejects([&] { detailTrial.updateProjectDetails(id, {note, std::nullopt}); }),
                  "Archived, deleted, merged, blocked, missing, and invalid IDs must not be edited.");
        }
        check(rejects([&] { (void)detailTrial.readProjectDetails(999); }),
              "An unknown exact ID must not produce a blank project.");
        check(rejects([&] { ProjectStore(unversioned).updateProjectDetails(1, {note, std::nullopt}); }),
              "Unversioned snapshots must not accept detail edits.");
        for (const auto* date : {"2026-02-29", "2026-2-03", "0000-01-01", "2026-11-01T00:00:00Z", " 2026-08-09"}) {
            check(rejects([&] { detailTrial.updateProjectDetails(1, {note, date}); }),
                  "Date validation must reject non-ISO and impossible dates before writing.");
        }
        std::string limit;
        for (int i = 0; i < 10000; ++i) limit += "𠀀";
        detailTrial.updateProjectDetails(1, {limit, std::nullopt});
        check(detailTrial.readProjectDetails(1).notes == limit &&
                  rejects([&] { detailTrial.updateProjectDetails(1, {limit + "𠀀", std::nullopt}); }) &&
                  rejects([&] { detailTrial.updateProjectDetails(1, {"\xED\xA0\x80", std::nullopt}); }) &&
                  detailTrial.readProjectDetails(1).notes == limit,
              "The note limit counts Unicode code points and malformed UTF-8 cannot silently corrupt storage.");
        check(detailTrial.readProjectDetails(7).notes.empty(),
              "An exact read cannot remap a merged project.");
        auto visible = projectIds(detailTrial.listProjects());
        std::sort(visible.begin(), visible.end());
        check(visible == std::vector<Id>{1, 2, 3, 4, 8} &&
                  detailTrial.listProjects().statusCounts == store.listProjects().statusCounts,
              "Changing a deadline may reorder rows, not change visibility or state.");
    }
    const auto projects = store.listProjects();
    check(projectIds(projects) == std::vector<Id>{2, 3, 1, 8, 4},
          "The list must filter archive/delete/merge and keep priority ordering.");
    const auto haveFullBatch = [](const ProjectListing& listing) {
        return !listing.projects.empty() &&
            std::all_of(listing.projects.begin(), listing.projects.end(), [](const auto& project) {
                return project.intakeBatchTotal == 6;
            });
    };
    check(haveFullBatch(projects) && haveFullBatch(store.listProjects("Alpha", Status::pending)) &&
              haveFullBatch(store.listProjects({}, Status::active)) &&
              haveFullBatch(store.listProjects({}, std::nullopt, true)),
          "Intake totals include archived and canonical members, without search narrowing or duplicates.");
    const auto& directBinding = projects.projects[1].originalSiteBinding;
    check(directBinding && directBinding->taskId == "202" && directBinding->accountUsername == "fixture-material",
          "The directly linked project must display the saved task and account.");
    const auto& mergedBinding = projects.projects[2].originalSiteBinding;
    check(mergedBinding && mergedBinding->taskId == "207" && mergedBinding->accountUsername == "fixture-merged",
          "The canonical project must inherit its one unambiguous source binding.");
    check(!projects.projects[0].originalSiteBinding && !projects.projects[4].originalSiteBinding,
          "An unbound project or a project with a conflicting legacy link must show no binding.");
    using SiteBoardVisibility = workbox::prototype::SiteBoardVisibility;
    const std::array<std::string_view, 1> currentTasks{"202"};
    check(store.siteBoardVisibility(2,"fixture-material",true,currentTasks)==SiteBoardVisibility::local,
          "A local-only project must remain outside remote-account filtering.");
    check(store.siteBoardVisibility(3,"fixture-material",true,currentTasks)==SiteBoardVisibility::currentTask,
          "The current verified account and exact task should reveal its own row.");
    check(store.siteBoardVisibility(3,"fixture-merged",true,currentTasks)==SiteBoardVisibility::otherAccount,
          "IDs shared or supplied by another account may never reveal the old account's row.");
    check(store.siteBoardVisibility(3,"fixture-material",false,{})==SiteBoardVisibility::noVerifiedList &&
          store.siteBoardVisibility(3,"fixture-material",true,{})==SiteBoardVisibility::missingTask,
          "A partial or failed list must not be reported as a deleted task.");
    check(store.siteBoardVisibility(4,"fixture-material",true,currentTasks)==SiteBoardVisibility::unresolvedBinding,
          "Conflicting source links must not be reclassified as local projects.");
    const auto legacyProjects = ProjectStore(legacy).listProjects();
    check(projectIds(legacyProjects) == projectIds(projects) &&
              std::none_of(legacyProjects.projects.begin(), legacyProjects.projects.end(),
                           [](const auto& row) { return row.originalSiteBinding.has_value(); }),
          "An older database without the binding view must retain rows without implying any binding.");
    check(ProjectStore(legacy).siteBoardVisibility(3,"fixture-material",true,currentTasks)==
              SiteBoardVisibility::unresolvedBinding,
          "A legacy site-origin row without a verified binding is not a local-only project.");
    const auto validateBatch = [](const ProjectStore& sample, std::string_view account, bool complete,
                                  std::span<const std::string_view> tasks) {
        std::vector<Id> expected;
        for (const auto& row : sample.listProjects().projects) {
            const auto visibility = sample.siteBoardVisibility(row.id, account, complete, tasks);
            if (visibility == SiteBoardVisibility::local || visibility == SiteBoardVisibility::currentTask)
                expected.push_back(row.id);
        }
        std::sort(expected.begin(), expected.end());
        const auto eligible = sample.siteBoardEligibleProjectIds(account, complete, tasks);
        std::vector<Id> actual;
        for (const auto& row : sample.listProjects().projects)
            if (std::binary_search(eligible.begin(), eligible.end(), row.id)) actual.push_back(row.id);
        std::sort(actual.begin(), actual.end());
        check(std::is_sorted(eligible.begin(), eligible.end()) && actual == expected,
              "The batched reader must preserve the known visibility rules without per-card reads.");
    };
    validateBatch(store, "fixture-material", true, currentTasks);
    validateBatch(store, "fixture-merged", true, currentTasks);
    validateBatch(store, "fixture-material", false, currentTasks);
    validateBatch(store, "", true, currentTasks);
    validateBatch(ProjectStore(legacy), "fixture-material", true, currentTasks);
    using workbox::prototype::SiteBoardScope;
    using workbox::prototype::ProjectExportMode;
    const SiteBoardScope exportScope{"fixture-material", true, currentTasks, 41};
    const std::array<std::string_view, 1> switchedTasks{"207"};
    const SiteBoardScope switchedExportScope{"fixture-merged", true, switchedTasks, 42};
    const SiteBoardScope offlineExportScope{"fixture-material", false, currentTasks};
    check(store.scopedProjectExportIds(exportScope, ProjectExportMode::allPending) == std::vector<Id>{8} &&
          store.scopedProjectExportIds(switchedExportScope, ProjectExportMode::allPending) == std::vector<Id>{1, 8},
          "Pending export must preserve ordinary pending order and not include the other account's canonical row.");
    const auto orderedSelection = std::array<Id, 3>{3, 2, 3};
    using workbox::prototype::projectExportBeijingDate;
    check(projectExportBeijingDate("2026-12-08 15:59:59") == "2026-12-08" &&
          projectExportBeijingDate("2026-12-08 16:00:00") == "2026-12-09" &&
          projectExportBeijingDate("2028-02-29T16:00:00.123456Z") == "2028-03-01" &&
          projectExportBeijingDate("2026-12-09T00:15:00+09:00") == "2026-12-08" &&
          projectExportBeijingDate("2026-12-31T15:00-0200") == "2027-01-01" &&
          projectExportBeijingDate("0001-01-01T00:00Z") == "0001-01-01" &&
          projectExportBeijingDate("9999-12-31T15:59:59Z") == "9999-12-31",
          "Export dates must use UTC+8, including day, leap-month and year rollover.");
    for (const auto value : {"", "2026-12-08", "2026-02-29T16:00:00Z", "2026-12-08T24:00Z",
                             "2026-12-08T12:00:00+25:00", "2026-12-08T12:00:00Zextra",
                             "9999-12-31T23:59:00Z", "0000-01-01T00:00Z",
                             "0001-01-01T00:00+09:00"}) {
        const auto unexpectedDate = projectExportBeijingDate(value);
        if (unexpectedDate) std::cerr << "Unexpected export date for [" << value << "]: " << *unexpectedDate << '\n';
        check(!unexpectedDate, "Unknown or invalid timestamps must not become guessed export dates.");
    }
    const auto exportRows = store.scopedProjectExportSourceRows(
        exportScope, ProjectExportMode::selectedRows, orderedSelection);
    const auto frozen = store.freezeProjectExportSelection(exportScope, ProjectExportMode::selectedRows, orderedSelection);
    check(frozen.has_value(), "Visible selection must be captured from a complete verified scope.");
    if (frozen) {
        const auto frozenRows = store.readFrozenProjectExportSelection(*frozen, exportScope);
        check(frozenRows && frozenRows->size() == 2 && (*frozenRows)[0].id == 3 && (*frozenRows)[1].id == 2,
              "Preflight and execution must use the captured ordered selection.");
        check(!store.readFrozenProjectExportSelection(*frozen, switchedExportScope) &&
              !store.readFrozenProjectExportSelection(*frozen, SiteBoardScope{exportScope.account, false, exportScope.taskIds, 41}) &&
              !store.readFrozenProjectExportSelection(*frozen, SiteBoardScope{exportScope.account, true, {}, 41}) &&
              !store.readFrozenProjectExportSelection(*frozen, SiteBoardScope{exportScope.account, true, exportScope.taskIds}) &&
              !store.readFrozenProjectExportSelection(*frozen, SiteBoardScope{exportScope.account, true, exportScope.taskIds, 43}),
              "A switch, incomplete refresh or changed task set must invalidate frozen selection.");
    }
    check(!store.freezeProjectExportSelection(exportScope, ProjectExportMode::allPending, {}),
          "All pending must stay an explicit command, not a fallback for a stale selection.");
    check(!store.freezeProjectExportSelection({exportScope.account, true, exportScope.taskIds},
              ProjectExportMode::selectedRows, orderedSelection) &&
          !store.freezeProjectExportSelection({exportScope.account, true, exportScope.taskIds, 0},
              ProjectExportMode::selectedRows, orderedSelection),
          "A missing or invalid session generation must not mint a selection.");
    check(exportRows && exportRows->size() == 2 &&
          (*exportRows)[0].id == 3 && (*exportRows)[0].status == Status::ready &&
          (*exportRows)[0].dueDate == "2026-12-10" && !(*exportRows)[0].createdAt.empty() &&
          (*exportRows)[0].createdOnBeijing.has_value() &&
          !(*exportRows)[0].urgent &&
          (*exportRows)[1].id == 2 && (*exportRows)[1].urgent,
          "The raw export snapshot must retain selection order and the original typed fields.");
    const auto pendingRows = store.scopedProjectExportSourceRows(switchedExportScope, ProjectExportMode::allPending);
    check(pendingRows && pendingRows->size() == 2 && (*pendingRows)[0].id == 1 &&
          (*pendingRows)[0].notes == "review note" && (*pendingRows)[1].id == 8,
          "The raw pending export reads records and notes in the verified scope.");
    check(!store.scopedProjectExportSourceRows(switchedExportScope, ProjectExportMode::selectedRows, orderedSelection) &&
          !store.scopedProjectExportSourceRows(exportScope, ProjectExportMode::filteredRows),
          "Raw export must reject stale and empty selections without returning a partial table.");
    for (const auto mode : {ProjectExportMode::filteredRows, ProjectExportMode::selectedRows}) {
        check(store.scopedProjectExportIds(exportScope, mode, orderedSelection) == std::vector<Id>{3, 2},
              "Explicit export must preserve frozen visible or selected order without adding rows.");
        check(!store.scopedProjectExportIds(exportScope, mode),
              "Empty filtered results or selection must never fall back to pending export.");
    }
    check(!store.scopedProjectExportIds(exportScope, ProjectExportMode::allPending, orderedSelection),
          "Pending export must reject IDs that conflict with the caller's intent.");
    const auto mixedWithRemote = std::array<Id, 2>{2, 3};
    const auto mixedWithForeign = std::array<Id, 2>{2, 1};
    const auto mixedWithInvalid = std::array<Id, 2>{2, 0};
    check(!store.scopedProjectExportIds(switchedExportScope, ProjectExportMode::filteredRows, mixedWithRemote) &&
          !store.scopedProjectExportIds(offlineExportScope, ProjectExportMode::selectedRows, mixedWithRemote) &&
          !store.scopedProjectExportIds(exportScope, ProjectExportMode::selectedRows, mixedWithForeign) &&
          !store.scopedProjectExportIds(exportScope, ProjectExportMode::selectedRows, mixedWithInvalid),
          "A stale, unconfirmed or empty selection must fail closed rather than exporting any subset.");
    for (const auto unavailable : {Id{5}, Id{6}, Id{7}, Id{9999}}) {
        const auto mixed = std::array<Id, 2>{2, unavailable};
        check(!store.scopedProjectExportIds(exportScope, ProjectExportMode::selectedRows, mixed),
              "The ordinary view cannot silently replace or include an archived, deleted, merged or missing selection.");
    }
    check(projectIds(store.listProjects("  aLpHa  ")) == std::vector<Id>{1},
          "Project-name search must trim and ignore ASCII case.");
    check(projectIds(store.listProjects("%")) == std::vector<Id>{2},
          "SQL wildcard characters must be literal.");
    check(projectIds(store.listProjects(" ' OR 1=1 -- ")).empty(),
          "Search text must be bound as data.");
    check(projectIds(store.listProjects("review note")) == std::vector<Id>{1},
          "Search must include notes.");
    check(projectIds(store.listProjects("测试批次")).size() == 5,
          "Search must include original batch names and accept Chinese.");
    check(projectIds(store.listProjects("shared.zip")) == std::vector<Id>{4},
          "Two matching ZIPs must not duplicate the project.");
    const auto active = store.listProjects({}, Status::active);
    check(projectIds(active) == std::vector<Id>{2}, "Status filter chose the wrong row.");
    check(active.statusCounts == std::array<int, 4>{2, 1, 1, 1},
          "Status counts must include all matching rows before the status filter.");

    ProjectStore copyTrial(source);
    check(copyTrial.startCopiedProjects(std::array<Id, 2>{1, 0}).empty() &&
              projectIds(copyTrial.listProjects({}, Status::pending)) == std::vector<Id>{1, 8},
          "An invalid copied ID must leave the selection untouched.");
    const std::array<Id, 9> copySelection{8, 4, 2, 3, 6, 7, 99, 1, 1};
    check(copyTrial.startCopiedProjects(copySelection) == std::vector<Id>{1},
          "Only the eligible pending row in an exact copied selection may start.");
    check(projectIds(copyTrial.listProjects({}, Status::active)) == std::vector<Id>{2, 1} &&
              projectIds(copyTrial.listProjects({}, Status::pending)) == std::vector<Id>{8} &&
              projectIds(copyTrial.listProjects({}, Status::delivered)) == std::vector<Id>{4} &&
              projectIds(copyTrial.listProjects({}, Status::ready)) == std::vector<Id>{3} &&
              copyTrial.startCopiedProjects(copySelection).empty(),
          "Copy-start must be idempotent and preserve unrelated statuses.");
    check(projectIds(ProjectStore(source).listProjects({}, Status::pending)) == std::vector<Id>{1, 8},
          "Copy-start must not update the original database.");
    ProjectStore archivedCopy(source);
    archivedCopy.setProjectArchived(std::array<Id, 1>{1}, true);
    const auto archivedPending = projectIds(archivedCopy.listProjects({}, Status::pending, true));
    check(archivedCopy.startCopiedProjects(std::array<Id, 1>{1}).empty() &&
              std::find(archivedPending.begin(), archivedPending.end(), 1) != archivedPending.end() &&
              projectIds(archivedCopy.listProjects({}, Status::pending, true)) == archivedPending,
          "Copy-start must not change a project archived after selection.");
    check(ProjectStore(unversioned).startCopiedProjects(std::array<Id, 1>{1}).empty(),
          "An unversioned source cannot be made writable by copying.");

    const workbox::prototype::CopiedSiteTaskIdentity exact{"fixture-material", "202",
        projects.projects[1].name, "fixture-r2"};
    ProjectStore alreadyWorking(source);
    alreadyWorking.setProjectStatus(std::array<Id,1>{3}, Status::active);
    check(!alreadyWorking.verifiesCopiedSiteStart(3, exact),
          "An original task already working must not authorize another start request.");
    ProjectStore websitePreflight(readySite);
    check(!websitePreflight.verifiesCopiedSiteStart(3, exact),
          "A project that has not started locally is not eligible.");
    websitePreflight.setProjectStatus(std::array<Id,1>{3}, Status::active);
    check(websitePreflight.verifiesCopiedSiteStart(3, exact), "An exact active project and ready binding must match.");
    for (const auto id : std::array<Id,5>{0, 1, 4, 7, 99}) {
        check(!websitePreflight.verifiesCopiedSiteStart(id, exact), "A different project cannot borrow this binding.");
    }
    auto mismatch = exact;
    mismatch.account = "different-account";
    check(!websitePreflight.verifiesCopiedSiteStart(3, mismatch), "Wrong account must not match.");
    mismatch = exact; mismatch.task = "207";
    check(!websitePreflight.verifiesCopiedSiteStart(3, mismatch), "Wrong original task ID must not match.");
    mismatch = exact; mismatch.title = "Same title not proved";
    check(!websitePreflight.verifiesCopiedSiteStart(3, mismatch), "The displayed name alone never authorizes binding.");
    mismatch = exact; mismatch.revision = "fixture-r3";
    check(!websitePreflight.verifiesCopiedSiteStart(3, mismatch), "Stale revision must not match.");
    websitePreflight.setProjectArchived(std::array<Id,1>{3}, true);
    check(!websitePreflight.verifiesCopiedSiteStart(3, exact),
          "Archived local projects must fail preflight even with the same ready binding.");

    for (const Id invalid : {4, 5, 6, 7, 8, 404}) {
        expectRejected(store, std::array<Id, 2>{1, invalid}, Status::ready);
        check(projectIds(store.listProjects({}, Status::pending)) == std::vector<Id>{1, 8},
              "An invalid member must roll back the entire batch.");
    }
    expectRejected(store, {}, Status::ready);
    expectRejected(store, std::vector<Id>(501, 1), Status::active);
    expectRejected(store, std::array<Id, 2>{1, 1}, Status::ready);
    expectRejected(store, std::array<Id, 1>{0}, Status::ready);
    expectRejected(store, std::array<Id, 1>{1}, Status::delivered);

    store.setProjectStatus(std::array<Id, 2>{1, 3}, Status::active);
    check(projectIds(store.listProjects({}, Status::active)) == std::vector<Id>{2, 3, 1},
          "All selected eligible rows must change in the same batch.");
    store.setProjectStatus(std::array<Id, 2>{1, 4}, Status::ready, std::array<Id, 1>{4});
    check(projectIds(store.listProjects({}, Status::ready)) == std::vector<Id>{1, 4},
          "A specifically confirmed delivered project may return to ready.");

    const auto checkpointDirectory = source.parent_path() / "native-trial-checkpoint";
    const auto saved = store.saveTrialCopy(checkpointDirectory);
    check(saved.filename() == "workbox-trial.db" && std::filesystem::is_regular_file(saved),
          "The checkpoint must have a completed name.");
    const ProjectStore savedSession(saved);
    check(projectIds(savedSession.listProjects({}, Status::ready)) == std::vector<Id>{1, 4},
          "The committed changes must survive reopening a trial copy.");
    expectRejected(store, std::array<Id, 2>{1, 8}, Status::active);
    const auto rollback = store.saveTrialCopy(source.parent_path() / "native-trial-rollback");
    check(projectIds(ProjectStore(rollback).listProjects({}, Status::ready)) == std::vector<Id>{1, 4},
          "A rejected batch must not be persisted in a trial copy.");
    bool refusedExisting = false;
    try {
        store.saveTrialCopy(checkpointDirectory);
    } catch (const std::invalid_argument&) {
        refusedExisting = true;
    }
    check(refusedExisting, "A trial checkpoint must never replace an existing directory.");
    check(projectIds(ProjectStore(saved).listProjects({}, Status::ready)) == std::vector<Id>{1, 4},
          "A refusal must preserve the earlier completed checkpoint.");

    // quick_check alone accepts this structure; publishing would lose a project link.
    const auto brokenOutput = source.parent_path() / "native-trial-broken-link";
    bool refusedBrokenLink = false;
    try {
        ProjectStore(broken).saveTrialCopy(brokenOutput);
    } catch (const std::runtime_error&) {
        refusedBrokenLink = true;
    }
    check(refusedBrokenLink && !std::filesystem::exists(brokenOutput / "workbox-trial.db"),
          "A checkpoint with a broken association must not be published.");

    ProjectStore readOnly(unversioned);
    check(!readOnly.canEdit() && projectIds(readOnly.listProjects()) == projectIds(projects),
          "A supported unversioned schema must allow inspection but not edits.");
    expectRejected(readOnly, std::array<Id, 1>{1}, Status::ready);
    const auto readOnlyOutput = source.parent_path() / "native-trial-read-only";
    bool refusedUnversioned = false;
    try {
        readOnly.saveTrialCopy(readOnlyOutput);
    } catch (const std::invalid_argument&) {
        refusedUnversioned = true;
    }
    check(refusedUnversioned && !std::filesystem::exists(readOnlyOutput),
          "Unversioned data must not gain a writable checkpoint or create its folder.");
    expectUnreadable(future);
    check(store.canEdit(), "The current-format prototype remains editable.");

    ProjectStore archiveTrial(source);
    archiveTrial.setProjectArchived(std::array<Id, 3>{2, 4, 5}, true);
    check(projectIds(archiveTrial.listProjects()) == std::vector<Id>{3, 1, 8},
          "Archive hides both an active and a delivered project.");
    for (auto invalid : std::array<Id, 4>{6, 7, 8, 99}) {
        bool refused = false;
        try {
            archiveTrial.setProjectArchived(std::array<Id, 2>{2, invalid}, false);
        } catch (const std::runtime_error&) {
            refused = true;
        }
        check(refused && projectIds(archiveTrial.listProjects()) == std::vector<Id>{3, 1, 8},
              "Archive restore must roll back when any member is ineligible.");
    }
    archiveTrial.setProjectArchived(std::array<Id, 1>{4}, false);
    check(projectIds(archiveTrial.listProjects()) == std::vector<Id>{3, 1, 8, 4},
          "Restore returns the delivered row without changing its delivery status.");
    archiveTrial.saveTrialCopy(source.parent_path() / "native-trial-archive");

    const ProjectStore reopened(source);
    check(projectIds(reopened.listProjects({}, Status::delivered)) == std::vector<Id>{4},
          "Changes must never be written back to the source.");
    expectUnreadable(incompatible);
    const auto missing = source.parent_path() / "missing.db";
    expectUnreadable(missing);
    check(!std::filesystem::exists(missing), "Opening a missing source created a file.");
    return 0;
}

void checkOriginalBatch(const std::filesystem::path& source,
                        const std::filesystem::path& deleted,
                        const std::filesystem::path& restored)
{
    const auto expect = [](const ProjectListing& list, Id id, const std::string& batchId,
                           Id total, Id delivered, Id pending) {
        const auto selected = std::find_if(list.projects.begin(), list.projects.end(), [id](const auto& row) {
            return row.id == id;
        });
        check(selected != list.projects.end() && selected->originalSiteBatch.has_value(),
              "Missing verified original-site batch membership.");
        const auto& batch = *selected->originalSiteBatch;
        check(batch.id == batchId && batch.label == "同名批次" && batch.total == total &&
                  batch.delivered == delivered && batch.pendingDelivery == pending,
              "Original-site totals must follow verified identity across filters.");
    };
    const ProjectStore store(source);
    const auto all = store.listProjects();
    expect(all, 1, "orig-61", 3, 1, 1);
    expect(all, 3, "orig-61", 3, 1, 1);
    expect(all, 8, "orig-64", 1, 0, 0);
    const auto nameOnly = std::find_if(all.projects.begin(), all.projects.end(), [](const auto& row) {
        return row.id == 2;
    });
    check(nameOnly != all.projects.end() && !nameOnly->originalSiteBatch,
          "An original-site display name cannot create membership without its verified ID.");
    expect(store.listProjects("Alpha", Status::pending), 1, "orig-61", 3, 1, 1);
    expect(store.listProjects({}, std::nullopt, true), 5, "orig-61", 3, 1, 1);
    expect(ProjectStore(deleted).listProjects(), 1, "orig-61", 2, 1, 0);
    expect(ProjectStore(restored).listProjects(), 1, "orig-61", 3, 1, 1);
    const std::array<std::string_view, 3> tasks{"202","207","205"};
    using workbox::prototype::SiteBoardScope;
    const SiteBoardScope material{"fixture-material", true, tasks};
    const auto scoped = store.listProjects({}, std::nullopt, false, std::nullopt, &material);
    check(projectIds(scoped) == std::vector<Id>{3} &&
          scoped.statusCounts == std::array<int, 4>{0, 0, 1, 0},
          "Foreign and unresolved rows must not appear in either the scoped list or the counts.");
    expect(scoped, 3, "orig-61", 1, 0, 1);
    expect(store.listProjects("测试批次", Status::ready, false, std::nullopt, &material),
           3, "orig-61", 1, 0, 1);
    check(store.listProjects("Alpha", std::nullopt, false, std::nullopt, &material).projects.empty(),
          "Search must not return another account by title.");
    check(scoped.receiptOptions.empty() && scoped.projects[0].receiptBatches.empty() &&
          scoped.projects[0].intakeBatchTotal == 0 && scoped.projects[0].intakeBatchId == 0,
          "A scoped list must not expose unverified cross-account receipt or intake totals.");
    const SiteBoardScope offline{"fixture-material", false, tasks};
    const auto disconnected = store.listProjects({}, std::nullopt, false, std::nullopt, &offline);
    check(disconnected.projects.empty() && disconnected.statusCounts == std::array<int, 4>{},
          "A partial snapshot cannot reveal old remote projects.");
}

void checkZipPreflight(const std::filesystem::path& source, const std::filesystem::path& allowed,
                       const std::string& sourceSha)
{
    using State = workbox::prototype::ZipDeliverySourceState;
    const ProjectStore store(source);
    const auto yes = store.previewZipDelivery(1, allowed);
    check(yes.state == State::singleZip && yes.zipId == 11,
          "A single available ZIP should not count missing or unreviewed alternatives.");
    const auto expect = [&](Id id, State state) {
        const auto result = store.previewZipDelivery(id, allowed);
        check(result.state == state && !result.zipId, "ZIP delivery preflight returned an unsafe choice.");
    };
    expect(2, State::ambiguous);
    expect(3, State::unsafe);
    expect(4, State::notReady);
    expect(5, State::notReady);
    expect(8, State::notReady);
    expect(10, State::workspaceNeedsReview);
    expect(13, State::noFiles);
    expect(14, State::unsafe);
    expect(999, State::notReady);
#ifdef _WIN32
    check(store.verifyZipDeliverySource(1, 11, allowed), "Original ZIP must match its recorded bytes.");
    const auto read = [](const std::filesystem::path& file) {
        std::ifstream stream(file, std::ios::binary);
        return std::string(std::istreambuf_iterator<char>(stream), {});
    };
    const auto write = [](const std::filesystem::path& file, const std::string& raw) {
        std::ofstream stream(file, std::ios::binary | std::ios::trunc);
        stream.write(raw.data(), static_cast<std::streamsize>(raw.size()));
        return stream.good();
    };
    const auto path = allowed / "valid.zip";
    const auto original = read(path);
    const auto replacement = read(allowed / "same-size-replacement.zip");
    check(!original.empty() && original.size() == replacement.size() && original != replacement,
          "The replacement must be a different ZIP with an identical byte count.");
    check(write(path, replacement), "Could not substitute the anonymous ZIP.");
    const auto selectedBySize = store.previewZipDelivery(1, allowed);
    const auto wronglyVerified = store.verifyZipDeliverySource(1, 11, allowed);
    check(write(path, original), "Could not reset the anonymous fixture.");
    check(selectedBySize.state == State::singleZip && !wronglyVerified &&
          store.verifyZipDeliverySource(1, 11, allowed), "Queued same-size content replacement was not detected.");
    std::stop_source stop;
    stop.request_stop();
    check(!store.verifyZipDeliverySource(1, 11, allowed, stop.get_token()), "A cancelled verification must not succeed.");
    const auto archive = allowed.parent_path() / "archive-trial-output";
    check(std::filesystem::create_directory(archive), "Expected a fresh anonymous archive directory");
    check(write(archive / "existing.zip", "keep older copy"), "Could not prepare collision fixture.");
    const auto copy = [&](const std::filesystem::path& from, const std::filesystem::path& name, std::stop_token token = {}) {
        return workbox::prototype::copyRecordedZipForTrial(
            from, static_cast<std::int64_t>(original.size()), sourceSha, archive, name, token);
    };
    check(!copy(path, "existing.zip") && read(archive / "existing.zip") == "keep older copy",
          "An existing destination must never be overwritten.");
    check(!copy(allowed / "same-size-replacement.zip", "rejected.zip") &&
          !copy(path, "cancelled.zip", stop.get_token()) &&
          !copy(path, "../escape.zip"), "Unsafe and stale copies must not publish.");
    check(copy(path, "valid.zip") && read(archive / "valid.zip") == original,
          "A validated archive copy must exactly match its locked source.");
    const auto count = std::distance(std::filesystem::directory_iterator(archive), std::filesystem::directory_iterator());
    check(count == 2, "A refused copy left a partial or temporary file in the archive.");
    int calls = 0;
    const auto verifyAndGuard = [&](const std::filesystem::path& file, std::stop_token token = {}) {
        return workbox::prototype::withVerifiedZipSourceForTrial(
            file, static_cast<std::int64_t>(original.size()), sourceSha, token, [&] {
                ++calls;
                std::fstream concurrent(file, std::ios::binary | std::ios::in | std::ios::out);
                return !concurrent.is_open();
            });
    };
    check(verifyAndGuard(path) && calls == 1, "Verified commit callback must hold the source against writes.");
    check(!verifyAndGuard(allowed / "same-size-replacement.zip") &&
          !verifyAndGuard(path, stop.get_token()) && calls == 1,
          "Stale or cancelled source must not reach the guarded callback.");
    { std::fstream released(path, std::ios::binary | std::ios::in | std::ios::out);
      check(released.is_open(), "The guarded read leaked its source lock."); }
#else
    (void)sourceSha;
#endif
}

void checkIntakeReceipts(const std::filesystem::path& source)
{
    const ProjectStore store(source);
    const auto list = store.listProjects();
    const auto project = [](const ProjectListing& listing, Id id) -> const auto& {
        const auto row = std::find_if(listing.projects.begin(), listing.projects.end(),
                                      [id](const auto& value) { return value.id == id; });
        check(row != listing.projects.end(), "Missing project in the receipt fixture.");
        return *row;
    };
    const auto& canonical = project(list, 1);
    check(canonical.receiptBatches.size() == 2 && canonical.receiptBatches[0].id == 1 &&
              canonical.receiptBatches[0].total == 1 && canonical.receiptBatches[1].id == 2 &&
              canonical.receiptBatches[1].total == 2 && canonical.receiptBatches[1].pendingDelivery == 1,
          "Each committed receipt must count the canonical project once without collapsing other receipts.");
    const auto filtered = store.listProjects("Alpha", Status::pending);
    check(project(filtered, 1).receiptBatches[1].total == 2,
          "Project filters must not narrow the receipt batch total.");
    const auto& safeFallback = project(list, 2);
    check(safeFallback.receiptBatches.empty() && safeFallback.intakeBatchTotal == 6 &&
              list.receiptWarnings == 3 && filtered.receiptWarnings == 3,
          "Malformed or dismissed receipts must not invent membership or change the local fallback.");
    const auto& partial = project(list, 3);
    check(partial.receiptBatches.size() == 2 && partial.receiptBatches[1].id == 6 &&
              partial.receiptBatches[1].total == 1,
          "A missing ID must not hide the other verified members of a valid receipt.");
}

}  // namespace

#ifdef _WIN32
int wmain(int argc, wchar_t* argv[]) {
#else
int main(int argc, char* argv[]) {
    {
        workbox::experiment::VerifiedLoginLifecycle login;
        const auto first = login.accept(login.beginRead(), "fixture");
        check(first && login.accept(login.beginRead(), "fixture") == first,
              "Verified refresh should preserve the active login generation.");
        const auto delayed = login.beginRead();
        login.invalidate();
        const auto other = login.accept(login.beginRead(), "other");
        const auto restored = login.accept(login.beginRead(), "fixture");
        check(first && other && restored && first != restored && other != restored &&
              !login.accept(delayed, "") && !login.accept(delayed, "fixture") &&
              login.accept(login.beginRead(), "fixture") == restored,
              "Invalidate stale successes and failures across logout and verified A-B-A recovery.");
    }
#endif
    try {
        if (argc == 5 && std::filesystem::path(argv[1]) == "--merge-file-evidence") {
            const ProjectStore store(argv[2]);
            const std::array<std::string_view, 1> tasks{"202"};
            const workbox::prototype::SiteBoardScope scope{"fixture-material", true, tasks, 9};
            const auto pair = store.freezeProjectMergePair(2, 3, "匿名测试待交件", scope);
            check(pair && store.recheckProjectMergePair(*pair, scope), "Database-only evidence must be unchanged.");
            check(store.verifyRegisteredMergeWorkFiles(*pair, scope, argv[3]) ==
                      (std::filesystem::path(argv[4]) == "same"),
                  "Physical file verification did not match the expected result.");
            if (std::filesystem::path(argv[4]) == "same") {
                const auto volume = std::filesystem::path(argv[3]).root_path();
                check(!store.verifyRegisteredMergeWorkFiles(*pair, scope, volume),
                      "A whole volume is not an authorized materials directory.");
#ifdef _WIN32
                const auto file = std::filesystem::path(argv[3]) / L"2" / L"anonymous.docx";
                constexpr std::string_view digest = "0682c5f2076f099c34cfdd15a9e063849ed437a49677e6fcc5b4198c76575be5";
                const auto access = [&](DWORD requested, bool permitted) {
                    const auto handle = CreateFileW(file.c_str(), requested,
                        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, 0, nullptr);
                    const auto error = GetLastError();
                    const bool opened = handle != INVALID_HANDLE_VALUE;
                    if (opened) CloseHandle(handle);
                    return permitted ? opened : !opened && error == ERROR_SHARING_VIOLATION;
                };
                check(access(GENERIC_WRITE | DELETE, true), "Fixture was unexpectedly locked before validation.");
                {
                    auto lease = workbox::prototype::retainVerifiedMergeWorkFile(file, 8, digest);
                    check(static_cast<bool>(lease), "A verified ordinary file should return an active lease.");
                    auto moved = std::move(lease);
                    check(!lease && moved && access(GENERIC_READ, true) &&
                          access(GENERIC_WRITE, false) && access(DELETE, false),
                          "A moved lease must allow reads and deny both writes and deletes.");
                }
                check(access(GENERIC_WRITE | DELETE, true), "The last lease owner did not release the file.");
                check(!store.planRegisteredMergeWorkFiles(*pair, scope, argv[3]),
                      "Same-name target files must not be silently overwritten.");
#endif
            }
            return 0;
        }
        if (argc == 5 && std::filesystem::path(argv[1]) == "--merge-work-plan") {
            const ProjectStore store(argv[2]);
            const std::filesystem::path workspace(argv[3]);
            const std::array<std::string_view, 1> tasks{"202"};
            const workbox::prototype::SiteBoardScope scope{"fixture-material", true, tasks, 9};
            const auto pair = store.freezeProjectMergePair(2, 3, "匿名测试待交件", scope);
            check(pair.has_value(), "The fixture must identify both projects.");
            const auto expected = std::filesystem::path(argv[4]);
            const auto plan = store.planRegisteredMergeWorkFiles(*pair, scope, workspace);
            if (expected != "same") {
                check(!plan, "An ambiguous or occupied destination must be refused.");
                return 0;
            }
            check(plan && plan->moves().size() == 1, "Only the source's current file belongs in the plan.");
            const auto& entry = plan->moves().front();
            check(entry.fileId > 0 && entry.sourceProjectId == 2 && entry.targetProjectId == 3 &&
                      entry.source == workspace / "2" / "anonymous.docx" &&
                      entry.destination == workspace / "3" / "anonymous.docx" && entry.size == 8 &&
                      entry.sha256 == "0682c5f2076f099c34cfdd15a9e063849ed437a49677e6fcc5b4198c76575be5",
                  "The plan must bind the source file identity to its exact destination.");
#ifdef _WIN32
            const auto handle = CreateFileW(entry.source.c_str(), GENERIC_WRITE | DELETE,
                FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, 0, nullptr);
            const auto error = GetLastError();
            if (handle != INVALID_HANDLE_VALUE) CloseHandle(handle);
            check(handle == INVALID_HANDLE_VALUE && error == ERROR_SHARING_VIOLATION,
                  "Planned sources must stay read-locked for the plan lifetime.");
            std::stop_source cancelled;
            cancelled.request_stop();
            check(!store.planRegisteredMergeWorkFiles(*pair, scope, workspace, cancelled.get_token()),
                  "Cancellation must refuse a plan.");
            const workbox::prototype::SiteBoardScope staleScope{"fixture-material", true, tasks, 10};
            check(!store.planRegisteredMergeWorkFiles(*pair, staleScope, workspace),
                  "An old project-pair proof must not survive a new login generation.");
#endif
            return 0;
        }
        if (argc == 5 && std::filesystem::path(argv[1]) == "--merge-evidence") {
            const ProjectStore original(argv[2]), refreshed(argv[3]);
            const std::array<std::string_view, 1> tasks{"202"};
            const workbox::prototype::SiteBoardScope scope{"fixture-material", true, tasks, 9};
            const auto pair = original.freezeProjectMergePair(2, 3, "匿名测试待交件", scope);
            check(pair && original.recheckProjectMergePair(*pair, scope), "Baseline must be ready.");
            check(refreshed.recheckProjectMergePair(*pair, scope) == (std::filesystem::path(argv[4]) == "same"),
                  "Canonical registered material or delivery evidence changed without invalidating preview.");
            return 0;
        }
        if (argc == 5 && std::filesystem::path(argv[1]) == "--zip-preflight-contract") {
            checkZipPreflight(argv[2], argv[3], std::filesystem::path(argv[4]).string());
            return 0;
        }
        if (argc == 3 && std::filesystem::path(argv[1]) == "--receipt-batch-contract") {
            checkIntakeReceipts(argv[2]);
            return 0;
        }
        if (argc == 5 && std::filesystem::path(argv[1]) == "--website-transition-contract") {
            using namespace workbox::prototype;
            ProjectStore store(argv[2]);
            const std::array<std::string_view,1> tasks{"202"};
            const SiteBoardScope scope{"fixture-complete",true,tasks,1};
            const auto revision=[](char c){return "observed-" + std::string(64,c);};
            const auto complete=revision('a'), reopened=revision('b');
            const auto first="2026-12-01T09:00:00.000000+00:00";
            const auto later="2026-12-01T10:00:00.000000+00:00";
            const auto apply=[&](auto state,const auto& rev,auto time) {
                return store.applyOrderedSiteObservation(scope, {"202","same title",rev,time,state});
            };
            if (std::filesystem::path(argv[4]) == "complete") {
                check(!store.applyOrderedSiteObservation(scope,{"202","other title",complete,first,"材料完成"}),
                      "A same-account task under the wrong title cannot complete.");
                check(apply("材料完成",complete,first) && store.websiteCompletedProjectIds(scope)==std::vector<Id>{2},
                      "A newer verified completion must flag only the existing task.");
            } else {
                check(store.websiteCompletedProjectIds(scope)==std::vector<Id>{2},
                      "A second process must reopen the same completion.");
                check(!apply("预审退回",reopened,first) && !apply("预审退回",reopened,"2026-12-01T08:30:00.000000+00:00"),
                      "Equal or older return must not change completion.");
                check(apply("预审退回",reopened,later) && store.websiteCompletedProjectIds(scope).empty(),
                      "A newer verified return must clear completion on the same card.");
                check(!apply("材料完成",complete,first) && !apply("材料完成",complete,later),
                      "A delayed or equal-time conflicting completion must not re-close a card.");
            }
            (void)store.saveTrialCopy(argv[3]);
            return 0;
        }
        if (argc == 4 && std::filesystem::path(argv[1]) == "--website-completion-contract") {
            using namespace workbox::prototype;
            const ProjectStore store(argv[2]);
            const std::array<std::string_view,5> tasks{"202","203","204","205","206"};
            const std::array<std::string_view,1> noMatch{"999"};
            const SiteBoardScope active{"fixture-complete",true,tasks,1};
            if (std::filesystem::path(argv[3]) == "legacy") {
                check(store.websiteCompletedProjectIds({"fixture-material",true,tasks,1}).empty(),
                      "An older schema cannot manufacture website completion evidence.");
                return 0;
            }
            check(store.websiteCompletedProjectIds(active) == std::vector<Id>{2},
                  "Only an exact, unambiguous current-revision completion should be projected.");
            check(store.websiteCompletedProjectIds({"fixture-other",true,tasks,2}) == std::vector<Id>{9},
                  "A different account's same-number task must stay isolated.");
            check(store.websiteCompletedProjectIds({"fixture-complete",false,tasks,1}).empty() &&
                  store.websiteCompletedProjectIds({"fixture-complete",true,tasks}).empty() &&
                  store.websiteCompletedProjectIds({"fixture-complete",true,noMatch,1}).empty(),
                  "A missing task, unverified list, or missing login generation cannot project completion.");
            const auto pending=store.listProjects({},Status::pending);
            check(std::any_of(pending.projects.begin(),pending.projects.end(),
                         [](const auto& p){return p.id==2 && p.status==Status::pending;}) &&
                  store.latestDeliveryEventId(2)==0,
                  "A website observation cannot create a local delivery or change the base project's state.");
            return 0;
        }
        if (argc == 3 && std::filesystem::path(argv[1]) == "--export-cross-account-alias-contract") {
            using namespace workbox::prototype;
            const ProjectStore store(argv[2]);
            const std::array<std::string_view,1> tasks{"207"};
            const std::array<Id,1> conflicted{1};
            for (const auto account : {"fixture-merged", "fixture-material"}) {
                const SiteBoardScope scope{account,true,tasks};
                check(!store.scopedProjectExportIds(scope,ProjectExportMode::selectedRows,conflicted) &&
                      !store.scopedProjectExportSourceRows(scope,ProjectExportMode::selectedRows,conflicted),
                      "Cross-account merged scope must fail before reading batch metadata");
            }
            return 0;
        }
        if (argc == 6 && std::filesystem::path(argv[1]) == "--export-batch-contract") {
            using namespace workbox::prototype;
            const ProjectStore store(argv[2]);
            const std::array<std::string_view,1> tasks{"207"};
            const SiteBoardScope scope{"fixture-merged",true,tasks};
            const std::array<Id,3> ids{1,2,8};
            const auto rows = store.scopedProjectExportSourceRows(scope,ProjectExportMode::selectedRows,ids);
            check(rows && rows->size()==ids.size(),"Missing scoped export rows");
            const std::array<Id,2> mixed{1,3}; // 3 belongs to the other account.
            const std::array<Id,1> rawAlias{7}; // Canonical 1 is visible; raw alias 7 is not selectable.
            check(!store.scopedProjectExportSourceRows(scope,ProjectExportMode::selectedRows,mixed) &&
                  !store.scopedProjectExportSourceRows(scope,ProjectExportMode::selectedRows,rawAlias),
                  "A hidden canonical or raw alias must never expand an export selection");
            for (std::size_t i=0; i<ids.size(); ++i) {
                std::string joined;
                for (const auto& code: rows->at(i).batchCodes) { if (!joined.empty()) joined += '|'; joined += code; }
                check(rows->at(i).id==ids[i] && std::filesystem::u8path(joined)==std::filesystem::path(argv[3+i]),
                      "Batch source or order differs from Python");
            }
            return 0;
        }
        if (argc == 5 && std::filesystem::path(argv[1]) == "--original-site-batch-contract") {
            checkOriginalBatch(argv[2], argv[3], argv[4]);
            return 0;
        }
        if (argc == 3 && std::filesystem::path(argv[1]) == "--historical-checkpoint") {
            const std::filesystem::path source(argv[2]);
            ProjectStore historical(source);
            check(projectIds(historical.listProjects()) == std::vector<Id>{2, 1},
                  "The previous release sample must show both projects.");
            historical.setProjectStatus(std::array<Id, 1>{2}, Status::active);
            historical.saveTrialCopy(source.parent_path() / "historical-output");
            return 0;
        }
        if (argc != 8) {
            throw std::runtime_error("Pass the current, invalid, legacy-view, broken-link, unversioned, and future fixtures.");
        }
        return run(argv[1], argv[2], argv[3], argv[4], argv[5], argv[6], argv[7]);
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
