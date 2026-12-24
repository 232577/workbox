#pragma once

#include "delivery_queue.hpp"
#include "original_site_snapshot.hpp"
#include <cstdint>
#include <filesystem>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <vector>

class QWidget;
class QUrl;

namespace workbox::prototype {

enum class PrototypeLayout { projectList, boardFirst };
// An owner with independent current authority may offer one file for review.
// The callback is tied to the authority at picker-open, must recheck it at
// acceptance, and must not interpret choosing a path as approving a target.
struct BoardWordFileReview {
    std::filesystem::path initialDirectory;
    std::function<void(const QUrl&)> offer;
};
using BoardWordFileProvider = std::function<std::optional<BoardWordFileReview>()>;
bool attachBoardWordFilePicker(QWidget&,BoardWordFileProvider);
std::unique_ptr<QWidget> createPrototypeWindow(const std::filesystem::path& source,
                                              PrototypeLayout layout = PrototypeLayout::projectList,
                                              BoardWordFileProvider wordFiles = {});
#ifdef WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA
class RegisteredWorkspaceWin;
std::unique_ptr<QWidget> createRegisteredWinReadOnlyWorkspaceWindow(
    RegisteredWorkspaceWin& owner,PrototypeLayout layout=PrototypeLayout::boardFirst);
#endif
// Fixture windows follow committed snapshots without permitting local edits.
std::unique_ptr<QWidget> createImportTrialWindow(const std::filesystem::path& source);
bool refreshImportTrialWindow(QWidget& window, std::int64_t expectedProject);
// Native-only read bridge for the ordinary board. No webpage commands or
// live database writes; a verified transport must call these on the UI thread.
bool selectNativeSiteBoardAccount(QWidget&, std::uint64_t generation, const original_site::Account&);
std::optional<original_site::ReadOnlySnapshotSession::Ticket> beginNativeSiteBoardRead(QWidget&);
bool finishNativeSiteBoardRead(QWidget&, original_site::ReadOnlySnapshotSession::Ticket,
    const original_site::Account& before, const original_site::Snapshot&, const original_site::Account& after,
    bool completeListing);
bool revokeNativeSiteBoardAccount(QWidget&);

// Read-only anonymous acceptance fixture; not a source of authenticated account data.
struct SiteBoardScopeTrial {
    std::string account;
    bool complete{};
    std::vector<std::string> taskIds;
    std::optional<std::uint64_t> sessionGeneration{};
};
std::unique_ptr<QWidget> createSiteBoardScopeTrialWindow(const std::filesystem::path& source,
                                                         SiteBoardScopeTrial scope);
bool refreshSiteBoardScopeTrialWindow(QWidget& window, SiteBoardScopeTrial scope);

#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
// Anonymous same-window intake only. The harness validates the fixture,
// complete trusted packet and receipt before supplying this worker-owned
// snapshot. The current production main has no caller. Suspension empties the
// actual board even on later search/filter events, rather than relying on the
// ordinary board's local-project fallback for incomplete site scope.
class ProjectStore;
enum class AnonymousWordBoardSuspend { cleared, busyRendering, invalid };
AnonymousWordBoardSuspend suspendAnonymousWordBoardWindow(
    QWidget&,const std::filesystem::path&,SiteBoardScopeTrial restrictedScope);
bool closeAnonymousWordBoardDialogs(QWidget&,const std::filesystem::path&);
bool adoptAnonymousWordBoardSnapshot(QWidget&,const std::filesystem::path&,SiteBoardScopeTrial,
                                     ProjectStore&& snapshot,const std::vector<std::int64_t>& maskedProjects);
#endif
bool refreshVerifiedCompletionFixtureWindow(QWidget& window, const std::filesystem::path& snapshot, bool expectCompleted = true);
class StartupStore;
std::unique_ptr<QWidget> createStartupTrialWindow(const std::filesystem::path& source,
                                                 std::unique_ptr<StartupStore> store);

// Only the isolated acceptance harness supplies a storage backend and observer.
enum class DeliveryProbeStage { preflight, admitted, queueWait, worker, resultPoll, readback, refresh, receipt };
enum class DeliveryProbeOutcome { measured, verified, failed, review };
struct DeliveryProbeSample {
    int attempt; // A window-local counter, not the project/receipt ID.
    DeliveryProbeStage stage;
    DeliveryProbeOutcome outcome;
    std::int64_t elapsedUs;
};
using DeliveryTrialObserver = std::function<void(DeliveryProbeSample)>;
struct VerifiedTrialDelivery {
    std::int64_t project;
    std::int64_t zip;
    std::int64_t event;
};
// Optional continuation for isolated fixture windows only. It must not block the UI.
using DeliveryTrialContinuation = std::function<void(VerifiedTrialDelivery)>;
struct SupplementalTrialPreview {
    std::int64_t project, zip, event, round;
    std::string account, task, revision;
    bool operator==(const SupplementalTrialPreview&) const = default;
};
// No production caller supplies these fixture capabilities; lookup reads a fresh snapshot.
struct SupplementalTrialActions {
    std::function<std::optional<SupplementalTrialPreview>(std::int64_t)> lookup;
    std::function<void(const SupplementalTrialPreview&)> submit;
};
std::unique_ptr<QWidget> createSupplementalTrialWindow(const std::filesystem::path& source,
                                                        SupplementalTrialActions actions);
enum class TrialSiteState { pending, verified, review };
bool setDeliveryTrialSiteState(QWidget& window, VerifiedTrialDelivery receipt, TrialSiteState state);
enum class DeliveryTrialWake { poll, queued, fallbackOnly };
std::unique_ptr<QWidget> createDeliveryTrialWindow(const std::filesystem::path& source, DeliveryQueue::Archive archive,
                                                   DeliveryTrialObserver observer = {},
                                                   DeliveryTrialWake wake = DeliveryTrialWake::poll,
                                                   PrototypeLayout layout = PrototypeLayout::projectList,
                                                   DeliveryTrialContinuation afterVerified = {});

}  // namespace workbox::prototype
