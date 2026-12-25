#pragma once

#include "durable_ordinary_intake.hpp"
#include <QWidget>
#include <filesystem>
#include <functional>
#include <memory>
#include <optional>
#include <vector>
#include <mutex>
#include <string_view>

class QLabel;
class QListWidget;
class QPushButton;
class QDragEnterEvent;
class QDropEvent;
class QMimeData;
class QUrl;
class QThread;
namespace workbox::prototype { class ProjectStore; }

namespace workbox::prototype {

// A trusted anonymous harness packet, supplied separately from the SQLite
// project list. NOT authenticated website input. Its fixture authority row
// must be updated whenever the generation/observation changes.
struct AnonymousDropScope {
    bool complete{};
    std::vector<AnonymousIntakeChoice> tasks;
};

// Anonymous fixture boundary, not a production identity provider. The full
// scope is supplied independently by the host, never derived from the DB.
// Load and validate the whole private board snapshot on a worker. Deliberately
// conservative: every active visible card must match the complete packet and
// no out-of-packet local or archived project may leak through this trial.
bool sameAnonymousDropScope(const AnonymousDropScope&,const AnonymousDropScope&);
bool validAnonymousDropScope(const AnonymousDropScope&);
bool validAnonymousWordFixture(const std::filesystem::path&,const AnonymousDropScope&);
std::unique_ptr<ProjectStore> readAnonymousWordBoardSnapshot(
    const std::filesystem::path&,const AnonymousDropScope&,std::stop_token stop={});
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
// Read-only DB marker/version observer, same dedicated FULLMUTEX connection
// across snapshot/GUI. No source write or production authority assertion.
std::function<bool()> beginAnonymousWordBoardObservation(
    const std::filesystem::path&,const AnonymousDropScope&);
#endif

// Host-level owner of running QThreads and unacknowledged operation outcomes.
// Construct after QApplication and keep it alive beyond any drop widgets.
// Destruction of a widget never waits or silently drops the worker result.
// Explicit drain() is a shutdown-only boundary (requests stop, joins workers).
// The durable journal, not this in-memory index, remains the recovery authority
// across process restarts; production startup reconciliation is not implemented.
class AnonymousDropWorkers {
public:
    struct Pending {
        AnonymousDropScope scope;
        AnonymousIntakeChoice selected;
        OrdinaryStageRequest request;
        DurableIntakeReceipt receipt;
    };
    AnonymousDropWorkers()=default;
    ~AnonymousDropWorkers();
    AnonymousDropWorkers(const AnonymousDropWorkers&)=delete;
    AnonymousDropWorkers& operator=(const AnonymousDropWorkers&)=delete;
    QThread* create(std::function<void()>,std::shared_ptr<std::stop_source>,std::int64_t projectId=0);
    bool hasActive(std::int64_t projectId) const noexcept;
    std::size_t activeCount() const noexcept {return active_.size();}
    void remember(Pending);
    std::optional<Pending> pendingFor(std::int64_t projectId) const;
    void acknowledge(std::string_view operationId);
    void drain();
private:
    struct Running { QThread* thread; std::shared_ptr<std::stop_source> stop; std::int64_t projectId; };
    QObject owner_;
    std::vector<Running> active_; // GUI thread only
    bool draining_{};
    mutable std::mutex mutex_;
    std::vector<Pending> unresolved_;
};

enum class AnonymousDropPhase {
    idle, reviewing, choosing, writing, completed, cancelled, refused, pending
};

// An independent Qt drop/assignment widget for a deliberately provisioned
// cpp-intake-fixture-* directory. No production app/profile or DB entry point,
// no automatic project creation, no ZIP, and no automatic ambiguous selection.
// This is manual selection of an explicit stable ID. Full candidate evidence
// is compared again before the durable intake, but is not itself an atomic
// production authorization fence across all competing database/site updates.
// A production automatic router would require a monotonic trusted observation
// serial and approval evidence fenced with the actual transaction/provider.
// The host provides the complete current anonymous scope on the GUI thread
// and calls refreshTrustedScope() on any scope change. The host owns the
// application-level workers supervisor; it must outlive this widget.
// Worker jobs own their immutable values and cancellation state; destruction
// requests stop without waiting on disk operations or touching a dead widget.
// The harness must keep its QApplication alive until outstanding workers end.
class AnonymousWordDropWidget final : public QWidget {
public:
    using ScopeProvider=std::function<std::optional<AnonymousDropScope>()>;
    using BoardAdopter=std::function<bool(const AnonymousDropScope&,const AnonymousIntakeChoice&,
        const OrdinaryStageRequest&,const DurableIntakeReceipt&,ProjectStore&&,
        const VerifiedOrdinaryWord&,const OrdinarySourceFingerprint&,std::span<const RetainedOrdinaryMaterial>)>;
    // On failed post-render ACK, rebuild only from a fresh trusted snapshot
    // with all unresolved receipts masked, never display the rejected store.
    using BoardInvalidator=std::function<void(const AnonymousDropScope&,bool recoverSafeOthers)>;
    AnonymousWordDropWidget(std::filesystem::path fixtureRoot,ScopeProvider,AnonymousDropWorkers&,
        QWidget* parent=nullptr,BoardAdopter boardAdopter={},BoardInvalidator boardInvalidator={});
    ~AnonymousWordDropWidget() override;
    void refreshTrustedScope();
    // A board viewport may call the very same drop path. The position is not
    // evidence of ownership; only the explicit subsequently confirmed ID is.
    bool acceptsDrop(const QMimeData*,Qt::DropActions) const;
    void receiveDrop(QDropEvent&);
    bool canChooseWord() const { return !busy() && currentScope().has_value(); }
    bool reviewChosenFile(const QUrl&,const AnonymousDropScope& openedScope);

    AnonymousDropPhase phase() const noexcept { return phase_; }
    std::optional<DurableIntakeReceipt> visibleReceipt() const { return visibleReceipt_; }

protected:
    void dragEnterEvent(QDragEnterEvent*) override;
    void dropEvent(QDropEvent*) override;

private:
    void selectCurrent();
    void cancel();
    bool busy() const noexcept;
    std::optional<std::filesystem::path> sourceForMime(const QMimeData*,Qt::DropActions) const;
    std::optional<std::filesystem::path> sourceForUrl(const QUrl&,bool allowFolder=false) const;
    void beginReview(const std::filesystem::path&,const AnonymousDropScope&);
    std::optional<AnonymousDropScope> currentScope() const;
    void setPhase(AnonymousDropPhase,const QString&);

    std::filesystem::path root_,source_,approvedSourcePath_;
    ScopeProvider provider_;
    BoardAdopter boardAdopter_;
    BoardInvalidator boardInvalidator_;
    AnonymousDropWorkers& workers_;
    std::optional<AnonymousDropScope> proposedScope_;
    std::vector<AnonymousIntakeChoice> candidates_;
    std::optional<OrdinarySourceFingerprint> approvedSource_;
    bool approvedAmbiguous_{};
    std::string approvedReviewFence_;
    std::shared_ptr<std::stop_source> stop_;
    std::optional<DurableIntakeReceipt> visibleReceipt_;
    AnonymousDropPhase phase_=AnonymousDropPhase::idle;
    QLabel* status_{};
    QListWidget* candidateList_{};
    QPushButton* confirm_{};
    QPushButton* cancel_{};
};

} // namespace workbox::prototype
