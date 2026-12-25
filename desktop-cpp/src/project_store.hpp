#pragma once

#include "zip_source_integrity.hpp"
#include "delivery_history.hpp"
#ifdef WORKBOX_CPP_MATERIAL_CHECK_TRIAL
#include "material_check_data.hpp"
#endif
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
#include "durable_ordinary_intake.hpp"
#endif

#include <array>
#include <cstdint>
#include <filesystem>
#include <functional>
#include <memory>
#include <optional>
#include <span>
#include <stop_token>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>
#include <utility>

struct sqlite3;

namespace workbox::prototype {

enum class Status { pending, active, ready, delivered };
enum class SyncState { absent, pending, applied, review };
enum class SiteBoardVisibility { local, currentTask, otherAccount, noVerifiedList, missingTask, unresolvedBinding };
enum class ProjectExportMode { allPending, filteredRows, selectedRows };

// Ordinary-view metadata from one snapshot. The normalized date is absent
// when the persisted timestamp has no recognized valid calendar value.
struct ProjectExportSourceRow {
    std::int64_t id;
    std::string name;
    Status status;
    std::string typeName;
    std::string createdAt;
    bool urgent;
    std::string dueDate;
    std::string notes;
    std::optional<std::string> createdOnBeijing;
    // Read-only export snapshot, canonical projects in the verified scope only.
    // Ordered full receipt, task-group and creation-batch codes (not display labels).
    std::vector<std::string> batchCodes;
};

std::optional<std::string> projectExportBeijingDate(std::string_view timestamp);

struct OriginalSiteBinding {
    std::string taskId;
    std::string accountUsername;
    std::optional<bool> workspaceRegistered{};
};

struct VerifiedSiteDelivery {
    std::int64_t eventId;
    std::int64_t round;
    std::string account;
    std::string task;
    std::string title;
    std::string revision;
    std::string returnRevision;
};

// Untrusted observed identity; a positive proof is not permission to dispatch.
struct CopiedSiteTaskIdentity {
    std::string_view account;
    std::string_view task;
    std::string_view title;
    std::string_view revision;
};

struct OriginalSiteBatch {
    std::string id;
    std::string label;
    std::int64_t total;
    std::int64_t delivered;
    std::int64_t pendingDelivery;
};

struct IntakeReceiptBatch {
    std::int64_t id;
    std::int64_t total;
    std::int64_t delivered;
    std::int64_t pendingDelivery;
    std::string label;
};

struct Project {
    std::int64_t id;
    std::string name;
    Status status;
    bool urgent;
    std::string dueDate;
    std::string batchName;
    bool blocked;
    std::optional<OriginalSiteBinding> originalSiteBinding;
    std::int64_t intakeBatchTotal{};
    std::optional<OriginalSiteBatch> originalSiteBatch;
    std::int64_t intakeBatchId{};
    std::vector<IntakeReceiptBatch> receiptBatches;
    SyncState collaboration{SyncState::absent};
    std::string originalUrgency{};
    std::string createdAt{};
    std::string notePreview{};
    // Scoped display classification only, never a local delivery state.
    bool websiteCompleted = false;
};

struct ProjectListing {
    std::vector<Project> projects;
    std::array<int, 4> statusCounts{};
    std::size_t receiptWarnings{};
    std::vector<IntakeReceiptBatch> receiptOptions;
    std::size_t websiteCompletedCount{};
};

struct ProjectCreatedDateRange {
    std::string first;
    std::string last;
    bool unknownOnly = false;
};

// Python's ordinary deadline filters apply to local, not yet delivered rows.
// The caller supplies its local-calendar date; the store validates it.
enum class ProjectDueKind { overdue, today, week, unscheduled };
struct ProjectDueFilter {
    ProjectDueKind kind;
    std::string today;
};

// Only a caller with an independently verified account and work-list snapshot may provide this.
struct SiteBoardScope {
    std::string_view account;
    bool complete;
    std::span<const std::string_view> taskIds;
    // A verified login lifecycle ID, not a user ID or schema version.
    // Trial board scopes and unverified transports leave this absent.
    std::optional<std::uint64_t> sessionGeneration{};
};

// Owned values, not string_views into the web worker's replaceable snapshot.
class FrozenProjectExportSelection {
    friend class ProjectStore;
    FrozenProjectExportSelection() = default;
    std::string account_;
    std::uint64_t sessionGeneration_{};
    std::vector<std::string> taskIds_;
    ProjectExportMode mode_{};
    std::vector<std::int64_t> projectIds_;
};

struct RegisteredMaterial {
    std::string filename;
    std::int64_t bytes{};
    bool zipArchive{};
};

struct RegisteredMaterials {
    std::vector<RegisteredMaterial> files;
    bool incomplete{};
    bool unavailable{};
};

enum class ZipDeliverySourceState { notReady, workspaceNeedsReview, noFiles, ambiguous, unsafe, singleZip };

struct ZipDeliverySource {
    ZipDeliverySourceState state;
    std::optional<std::int64_t> zipId;
};

struct ProjectDetails {
    std::string notes;
    std::optional<std::string> dueDate;
};

struct ExactProjectNameCandidate {
    std::int64_t id;
    bool blocked;
};

struct NormalizedProjectNameCandidate {
    std::int64_t id;
    bool blocked;
    std::string name;
    bool operator==(const NormalizedProjectNameCandidate&) const = default;
};

// Evidence for a project picker only. No outcome authorizes a write, automatic
// selection, or creation of a project. Foreign and historical ids never leave the store.
struct IntakeReviewId {
    std::int64_t projectId, localReworkRound;
    bool operator==(const IntakeReviewId&) const = default;
};
// Actual same-statement binding evidence for visible candidates only.
struct IntakeReviewBinding {
    IntakeReviewId id;
    std::string account,task,title,revision;
    std::int64_t remoteRound{};
};
struct IntakeReviewProjection {
    std::vector<IntakeReviewId> visible;
    bool needsDisambiguation{true};
    std::vector<IntakeReviewBinding> bindings;
    // Filename review only: unresolved ordinal-looking evidence never adds a candidate.
    bool ordinalNeedsProof{};
    // Only actual current, visible source_intake_alias proofs; no hidden records.
    std::vector<std::pair<IntakeReviewId,std::string>> ordinalAliases;
};
enum class FileIntakeNameMode { existingSpellings, orderedKnownWordMaterialTail, orderedOpenWordAnnotation };

// Pure ICU comparison memo, owned by one serialized review worker. Exact
// raw suffix bytes are the key, never an access decision. Bound retained text
// and entries; on cache saturation compute rather than widening permission.
class OrdinalRiskCache {
public:
    std::optional<std::string> compare(std::string_view suffix);
private:
    std::unordered_map<std::string,std::optional<std::string>> entries_;
    std::size_t bytes_{};
};

// Anonymous fixture only. Same read-only kernel, exact active connection;
// refuses autocommit and requires holder's current marker and complete packet.
std::optional<IntakeReviewProjection> projectFileIntakeReviewInTransaction(
    sqlite3*,const SiteBoardScope&,std::uint64_t,std::int64_t,
    std::span<const CopiedSiteTaskIdentity>,std::span<const std::string_view>,
    std::span<const IntakeReviewBinding>,OrdinalRiskCache* = nullptr,
    FileIntakeNameMode = FileIntakeNameMode::existingSpellings);

struct ProjectNamePreview {
    // False means one or more visible names could not be compared. Not a uniqueness check.
    bool complete{};
    std::vector<NormalizedProjectNameCandidate> candidates;
};

// An owned, read-only preview, not permission to change or merge either project.
class FrozenProjectMergePair {
    friend class ProjectStore;
    FrozenProjectMergePair() = default;
    struct Entry {
        std::int64_t id{};
        std::string name, status, notes, dueDate;
        bool operator==(const Entry&) const = default;
    };
    Entry source_, target_;
    std::string proposedName_, account_;
    std::uint64_t generation_{};
    std::vector<std::string> taskIds_;
    std::vector<NormalizedProjectNameCandidate> candidates_;
    std::string registeredEvidence_; // Private, bounded snapshot; never written to a receipt or log.
};

struct VerifiedMergeWorkMove {
    std::int64_t fileId, sourceProjectId, targetProjectId, size;
    std::filesystem::path source, destination;
    std::string sha256;
};

// Read-only, short-lived preview: holds ordinary file handles, not destination
// reservations or authority to change a project or any files.
class VerifiedMergeWorkPlan {
public:
    VerifiedMergeWorkPlan(VerifiedMergeWorkPlan&&) noexcept = default;
    VerifiedMergeWorkPlan& operator=(VerifiedMergeWorkPlan&&) noexcept = default;
    std::span<const VerifiedMergeWorkMove> moves() const noexcept { return moves_; }

private:
    friend class ProjectStore;
    VerifiedMergeWorkPlan() = default;
    std::vector<VerifiedMergeWorkMove> moves_;
    std::vector<VerifiedMergeWorkFileLease> leases_;
};

// The source is opened read-only. Edits apply to this process's private snapshot.
class ProjectStore {
public:
#ifdef WORKBOX_CPP_MATERIAL_CHECK_TRIAL
    MaterialCheckPlan readLocalMaterialCheckPlan(std::int64_t project,std::string_view anonymousRoot) const;
    EmptyDeliveryPlan readLocalEmptyDeliveryPlan(std::int64_t project,std::string_view anonymousRoot) const;
#endif
    std::optional<FrozenProjectExportSelection> freezeProjectExportSelection(
        const SiteBoardScope& scope, ProjectExportMode mode, std::span<const std::int64_t> visibleIds) const;
    std::optional<std::vector<ProjectExportSourceRow>> readFrozenProjectExportSelection(
        const FrozenProjectExportSelection& selection, const SiteBoardScope& current,
        bool directCurrentBindingsOnly = false) const;
    explicit ProjectStore(const std::filesystem::path& source);
    bool canEdit() const noexcept { return editable_; }
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
    bool verifiesAnonymousWordReceipt(const AnonymousIntakeChoice&,const OrdinaryStageRequest&,
        const DurableIntakeReceipt&,const OrdinarySourceFingerprint&,
        std::span<const RetainedOrdinaryMaterial> siblings={}) const;
    // Failure injection only: deny actual SQLite reads of projects in the
    // private fixture copy; no source writes. Causes real reload exception.
    void denyAnonymousBoardProjectReadForTest();
#endif
    ProjectDetails readProjectDetails(std::int64_t id) const;
    void updateProjectDetails(std::int64_t id, const ProjectDetails& details);
    // Persisted Python completion evidence only. No local delivery or site write.
    std::vector<std::int64_t> websiteCompletedProjectIds(const SiteBoardScope& scope) const;
    struct OrderedSiteObservation {
        std::string_view task, title, revision, observedAt, stage;
    };
    // Prototype in-memory database only. Caller must supply observations from
    // an authenticated scope; this method cannot fetch or dispatch to a site.
    bool applyOrderedSiteObservation(const SiteBoardScope&, const OrderedSiteObservation&);

    // Query one tier of exact stored spellings, not a filename parser. The caller
    // supplies the current verified account/list and in-process generation of
    // its separately verified task/title/revision packet, not values from disk.
    // Every task in the complete scope must have exactly one observation.
    // Session generation is caller-supplied; the local rework round is not a
    // separately authenticated remote assignment epoch.
    // An unsupported schema or inconsistent packet returns nullopt; no fallback
    // to the local project list. A fresh store and authorization are still
    // required if a later intake operation is implemented.
    std::optional<IntakeReviewProjection> projectIntakeReview(
        const SiteBoardScope& current, std::uint64_t observationGeneration,
        std::span<const CopiedSiteTaskIdentity> observed,
        std::span<const std::string_view> storedSpellings) const;
    // Filename review only; do not infer a new alias or rewrite a title.
    // The exact full-board identity projection above is unchanged.
    std::optional<IntakeReviewProjection> projectFileIntakeReview(
        const SiteBoardScope& current, std::uint64_t observationGeneration,
        std::span<const CopiedSiteTaskIdentity> observed,
        std::span<const std::string_view> storedSpellings,
        std::span<const IntakeReviewBinding> completePacket={},OrdinalRiskCache* = nullptr,
        FileIntakeNameMode = FileIntakeNameMode::existingSpellings) const;
    // Read-only first stage: exact stored spelling and verified scope only.
    // No match does not imply uniqueness, and a candidate never authorizes a change.
    std::optional<std::vector<ExactProjectNameCandidate>> listExactProjectNameCandidates(
        std::int64_t sourceId, std::string_view name, const SiteBoardScope* scope = nullptr) const;
    // Read-only; names and aliases are not changed, and candidates are never merged here.
    std::optional<ProjectNamePreview> previewNormalizedProjectName(
        std::int64_t sourceId, std::string_view name, const SiteBoardScope* scope = nullptr) const;
    std::optional<FrozenProjectMergePair> freezeProjectMergePair(
        std::int64_t sourceId, std::int64_t targetId, std::string_view name, const SiteBoardScope& scope) const;
    bool recheckProjectMergePair(const FrozenProjectMergePair& pair, const SiteBoardScope& scope) const;
    // Explicit read-only check of selected projects' registered working files.
    // This does not validate histories, archives, destination conflicts, or authorize a merge.
    bool verifyRegisteredMergeWorkFiles(const FrozenProjectMergePair& pair, const SiteBoardScope& scope,
                                        const std::filesystem::path& allowedRoot, std::stop_token stop = {}) const;
    // Windows prototype: direct files only, no overwrite, fallback rename, or merging.
    std::optional<VerifiedMergeWorkPlan> planRegisteredMergeWorkFiles(
        const FrozenProjectMergePair& pair, const SiteBoardScope& scope,
        const std::filesystem::path& allowedRoot, std::stop_token stop = {}) const;

    // Opt-in checkpoint of the prototype state; never updates or overwrites the source.
    std::filesystem::path saveTrialCopy(const std::filesystem::path& newDirectory) const;

    ProjectListing listProjects(std::string_view search = {},
                                std::optional<Status> status = std::nullopt,
                                bool archivedOnly = false,
                                std::optional<std::int64_t> receiptId = std::nullopt,
                                const SiteBoardScope* scope = nullptr,
                                const ProjectCreatedDateRange* created = nullptr,
                                const ProjectDueFilter* due = nullptr) const;
    // Read-only preflight. Filtered and selected modes require the caller's frozen
    // visible IDs. Only the explicit all-pending command can omit them.
    std::optional<std::vector<std::int64_t>> scopedProjectExportIds(
        const SiteBoardScope& scope, ProjectExportMode mode,
        std::span<const std::int64_t> frozenIds = {}) const;
    std::optional<std::vector<ProjectExportSourceRow>> scopedProjectExportSourceRows(
        const SiteBoardScope& scope, ProjectExportMode mode,
        std::span<const std::int64_t> frozenIds = {}, bool directCurrentBindingsOnly = false) const;
    // Diagnostic classification only. The caller must have independently verified the account
    // and whether its snapshot covers the entire relevant work list.
    SiteBoardVisibility siteBoardVisibility(std::int64_t projectId, std::string_view account,
                                            bool complete, std::span<const std::string_view> taskIds) const;
    // Source eligibility, before view search/archive/status filters. A blank or incomplete
    // verified scope admits local projects only. The caller remains responsible for scope proof.
    std::vector<std::int64_t> siteBoardEligibleProjectIds(std::string_view account, bool complete,
                                                        std::span<const std::string_view> taskIds) const;
    // Registered metadata only; no directory discovery, file open or extraction.
    RegisteredMaterials listRegisteredMaterials(std::int64_t projectId) const;
    // Only a local, unbound canonical project family in this private snapshot.
    // Account/site history is not authorized by selecting a row in an anonymous
    // window. Missing authority tables are unavailable, not an empty history.
    ProjectDeliveryHistory readLocalDeliveryHistory(std::int64_t projectId,
        std::optional<std::string> beijingDay=std::nullopt) const;
    // Read-only preflight inside an explicitly allowed folder; never extracts nor confirms a delivery.
    ZipDeliverySource previewZipDelivery(std::int64_t projectId,
                                         const std::filesystem::path& allowedRoot) const;
    bool verifyZipDeliverySource(std::int64_t projectId, std::int64_t selectedZip,
                                 const std::filesystem::path& allowedRoot,
                                 std::stop_token stop = {}) const;
    std::int64_t latestDeliveryEventId(std::int64_t projectId) const;
    std::optional<std::int64_t> currentZipDeliveryEvent(std::int64_t projectId, std::int64_t zipId,
                                                        std::int64_t afterEvent) const;
    // Conservative read-only proof from this snapshot, not a site claim.
    // Use a fresh ProjectStore immediately before each separately authorized phase.
    std::optional<VerifiedSiteDelivery> verifyPendingZipSiteDelivery(
        std::int64_t projectId, std::int64_t zipId, std::int64_t eventId,
        const std::filesystem::path& archiveRoot) const;
    // Ordinary archive verifier supplied by the disposable browser acceptance harness.
    using TrialArchiveVerifier = std::function<bool(const std::filesystem::path&, std::string_view, std::string_view)>;
    std::optional<VerifiedSiteDelivery> verifyPendingFileSiteDelivery(
        std::int64_t projectId, std::int64_t eventId, const TrialArchiveVerifier& verify) const;
    void setProjectArchived(std::span<const std::int64_t> ids, bool archived);
    // Start only eligible copied rows, in the trial snapshot; never perform site writes.
    std::vector<std::int64_t> startCopiedProjects(std::span<const std::int64_t> ids);
    bool verifiesCopiedSiteStart(std::int64_t projectId, const CopiedSiteTaskIdentity& observed) const;
    void setProjectStatus(std::span<const std::int64_t> ids, Status target,
                          std::span<const std::int64_t> confirmedDelivered = {});

private:
    struct CloseDatabase {
        void operator()(sqlite3* connection) const noexcept;
    };
    std::unique_ptr<sqlite3, CloseDatabase> connection_;
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
    std::filesystem::path anonymousFixtureOrigin_;
#endif
    bool editable_ = false;
    bool originalSiteBatchColumns_ = false;
    std::unordered_map<std::int64_t, OriginalSiteBinding> originalSiteBindings_;
    std::unordered_map<std::int64_t, std::string> originalUrgencyByProject_;
    std::unordered_map<std::int64_t, SyncState> collaborationByProject_;
};

}  // namespace workbox::prototype
