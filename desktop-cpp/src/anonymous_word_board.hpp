#pragma once

#ifndef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
#error AnonymousWordBoard is only built in the dedicated fixture variant.
#endif

#include "anonymous_word_drop_widget.hpp"
#include <QObject>
#include <QPointer>

class QWidget;
class QToolButton;

namespace workbox::prototype {

// Test-only adapter for the real existing PrototypeWindow, not a second board.
// External owner must immediately notify authority changes. No production
// authentication/assignment guarantees, and no normal-main entry.
class AnonymousWordBoard final : public QObject {
public:
    using ScopeProvider=AnonymousWordDropWidget::ScopeProvider;
    static std::unique_ptr<AnonymousWordBoard> create(
        std::filesystem::path fixtureRoot,ScopeProvider,AnonymousDropWorkers&);
    ~AnonymousWordBoard() override;
    QWidget& window() const {return *board_;}
    AnonymousWordDropWidget& intakePanel() const {return *panel_;}
    // Second real fixture-only controller shares this exact window/adopter
    // and workers. Test owner destroys it before this board. No product path.
    std::unique_ptr<AnonymousWordDropWidget> peerIntakeForTest();
    // Authorized complete packet. A pending presentation can keep this
    // authority while the board is suspended, allowing only genuine receipt
    // lookup or another independently verified receipt through the controller.
    bool scopeReady() const;
    void refreshTrustedScope();
protected:
    bool eventFilter(QObject*,QEvent*) override;
private:
    struct Refresh {AnonymousDropScope scope;std::uint64_t epoch;bool recoverMasked{};unsigned staleRetries{};};
    AnonymousWordBoard(std::filesystem::path,ScopeProvider,AnonymousDropWorkers&,
        const AnonymousDropScope&);
    std::optional<AnonymousDropScope> suppliedScope() const;
    std::optional<AnonymousDropScope> activeScope() const;
    bool admitScope(const AnonymousDropScope&);
    std::vector<std::int64_t> blocked(const AnonymousDropScope&,std::int64_t exactVerifiedProject=0) const;
    bool exactPending(const AnonymousDropScope&,const AnonymousIntakeChoice&,const OrdinaryStageRequest&,
                      const DurableIntakeReceipt&) const;
    void announceBlocked(std::size_t,bool suspended=false);
    void suspend(const std::optional<AnonymousDropScope>&);
    void deferSuspend(std::optional<AnonymousDropScope>);
    void finishTransition();
    void pump();
    void rejectRecovery(const Refresh&,bool staleObserver);
    bool install(const AnonymousDropScope&,ProjectStore&&,std::uint64_t epoch,
                 const std::vector<std::int64_t>& masked,
                 const VerifiedOrdinaryWord* held=nullptr,const OrdinarySourceFingerprint* proof=nullptr,
                 const std::function<bool()>* observer=nullptr);
    bool adopt(const AnonymousDropScope&,const AnonymousIntakeChoice&,const OrdinaryStageRequest&,
        const DurableIntakeReceipt&,ProjectStore&&,const VerifiedOrdinaryWord&,const OrdinarySourceFingerprint&,
        std::span<const RetainedOrdinaryMaterial>);
    void invalidate(const AnonymousDropScope&,bool recoverSafeOthers=false);
    std::filesystem::path root_,db_;
    ScopeProvider provider_;
    AnonymousDropWorkers& workers_;
    std::unique_ptr<QWidget> board_;
    QPointer<AnonymousWordDropWidget> panel_;
    QPointer<QToolButton> button_;
    std::vector<QPointer<QWidget>> viewports_;
    std::optional<AnonymousDropScope> active_,highWater_;
    bool revoked_{};
    std::uint64_t epoch_{};
    std::shared_ptr<std::stop_source> snapshotStop_;
    std::optional<Refresh> latest_,recovery_;
    // A recovery's exact scope is in recovery_; this epoch also covers
    // its queued GUI delivery, including synchronous render callbacks.
    std::optional<std::uint64_t> runningRecoveryEpoch_;
    bool snapshotRunning_{},transitioning_{},suspendDeferred_{},restoreVisible_{},deferredPosted_{};
    std::optional<AnonymousDropScope> deferredScope_;
    bool fatalSuspension_{},restoreInteractivity_{};
    bool enabledBeforeDeferral_{};
    std::optional<bool> enabledBeforeInstall_;
};

} // namespace workbox::prototype
