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
class QThread;

namespace workbox::prototype {

// A trusted anonymous harness packet, supplied separately from the SQLite
// project list. NOT authenticated website input. Its fixture authority row
// must be updated whenever the generation/observation changes.
struct AnonymousDropScope {
    bool complete{};
    std::vector<AnonymousIntakeChoice> tasks;
};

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
    AnonymousWordDropWidget(std::filesystem::path fixtureRoot,ScopeProvider,AnonymousDropWorkers&,QWidget* parent=nullptr);
    ~AnonymousWordDropWidget() override;
    void refreshTrustedScope();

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
    std::optional<AnonymousDropScope> currentScope() const;
    void setPhase(AnonymousDropPhase,const QString&);

    std::filesystem::path root_,source_;
    ScopeProvider provider_;
    AnonymousDropWorkers& workers_;
    std::optional<AnonymousDropScope> proposedScope_;
    std::vector<AnonymousIntakeChoice> candidates_;
    std::optional<OrdinarySourceFingerprint> approvedSource_;
    bool approvedAmbiguous_{};
    std::shared_ptr<std::stop_source> stop_;
    std::optional<DurableIntakeReceipt> visibleReceipt_;
    AnonymousDropPhase phase_=AnonymousDropPhase::idle;
    QLabel* status_{};
    QListWidget* candidateList_{};
    QPushButton* confirm_{};
    QPushButton* cancel_{};
};

} // namespace workbox::prototype
