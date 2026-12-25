#include "anonymous_word_board.hpp"
#include "project_store.hpp"
#include "prototype_window.hpp"
#include <QDragEnterEvent>
#include <QDragMoveEvent>
#include <QDropEvent>
#include <QFrame>
#include <QHBoxLayout>
#include <QListView>
#include <QMimeData>
#include <QThread>
#include <QToolButton>
#include <QTimer>
#include <algorithm>
#include <stdexcept>
#include <utility>

namespace workbox::prototype {
bool anonymousWordBoardTestHoldRecoveryGui(QObject* context,std::function<void()> deliver);
namespace {
SiteBoardScopeTrial boardScope(const AnonymousDropScope& packet,bool complete) {
    const auto& first=packet.tasks.front();
    SiteBoardScopeTrial out{first.account,complete,{},static_cast<std::uint64_t>(first.sessionGeneration)};
    if(complete)for(const auto& task:packet.tasks)out.taskIds.push_back(task.task);
    return out;
}
bool sameChoice(const AnonymousIntakeChoice& a,const AnonymousIntakeChoice& b) {
    return a.projectId==b.projectId&&a.account==b.account&&a.task==b.task&&a.title==b.title&&
        a.revision==b.revision&&a.sessionGeneration==b.sessionGeneration&&a.observationSerial==b.observationSerial&&
        a.remoteRound==b.remoteRound&&a.localRound==b.localRound;
}
bool sameRequest(const OrdinaryStageRequest& a,const OrdinaryStageRequest& b) {
    return a.source==b.source&&a.directory==b.directory&&a.bytes==b.bytes&&a.sha256==b.sha256&&
        a.operationId==b.operationId&&a.approvedSource==b.approvedSource&&a.reviewFenceKey==b.reviewFenceKey;
}
bool sameReceipt(const DurableIntakeReceipt& a,const DurableIntakeReceipt& b) {
    return a.state==b.state&&a.kind==b.kind&&a.workFileId==b.workFileId&&a.intakeEventId==b.intakeEventId&&
        !a.connectionMustClose&&!b.connectionMustClose;
}
}

std::unique_ptr<AnonymousWordBoard> AnonymousWordBoard::create(
    std::filesystem::path root,ScopeProvider provider,AnonymousDropWorkers& workers) try {
    root.make_preferred();
    const auto current=provider?provider():std::nullopt;
    if(!current || !validAnonymousWordFixture(root,*current))return {};
    return std::unique_ptr<AnonymousWordBoard>(
        new AnonymousWordBoard(std::move(root),std::move(provider),workers,*current));
} catch(...) {return {};}

AnonymousWordBoard::AnonymousWordBoard(std::filesystem::path root,ScopeProvider provider,
    AnonymousDropWorkers& workers,const AnonymousDropScope& initial)
    :root_(std::move(root)),db_(root_/"fixture.sqlite"),provider_(std::move(provider)),workers_(workers),
     board_(createSiteBoardScopeTrialWindow(db_,boardScope(initial,false))) {
    if(suspendAnonymousWordBoardWindow(*board_,db_,boardScope(initial,false))!=AnonymousWordBoardSuspend::cleared)
        throw std::runtime_error("anonymous board suspension unavailable");
    const auto lanes=board_->findChildren<QFrame*>(QStringLiteral("workspaceBoardLane"));
    if(lanes.size()!=3)throw std::runtime_error("anonymous board lanes unavailable");
    for(auto* lane:lanes) {
        auto* view=lane->findChild<QListView*>();
        if(!view||!view->viewport())throw std::runtime_error("anonymous board viewport unavailable");
        auto* viewport=view->viewport();
        viewport->setAcceptDrops(true);viewport->installEventFilter(this);viewports_.push_back(viewport);
    }
    panel_=new AnonymousWordDropWidget(root_,[this]{return activeScope();},workers_,board_.get(),
        [this](const auto& packet,const auto& selected,const auto& request,const auto& receipt,
               ProjectStore&& snapshot,const VerifiedOrdinaryWord& held,const OrdinarySourceFingerprint& proof,
               std::span<const RetainedOrdinaryMaterial> siblings){
            return adopt(packet,selected,request,receipt,std::move(snapshot),held,proof,siblings);
        },[this](const auto& packet,bool recover){invalidate(packet,recover);});
    panel_->setWindowFlag(Qt::Tool,true);
    panel_->setWindowTitle(QStringLiteral("匿名材料收件"));
    panel_->setAttribute(Qt::WA_DeleteOnClose,false);
    panel_->resize(480,300);
    auto* header=board_->findChild<QFrame*>(QStringLiteral("workspaceNavigation"));
    auto* navigation=header?qobject_cast<QHBoxLayout*>(header->layout()):nullptr;
    if(!navigation)throw std::runtime_error("anonymous board navigation unavailable");
    button_=new QToolButton(header);
    button_->setObjectName(QStringLiteral("anonymousWordIntakeAction"));
    button_->setText(QStringLiteral("匿名收件"));
    button_->setAutoRaise(true);
    navigation->addWidget(button_);
    connect(button_.data(),&QToolButton::clicked,panel_.data(),[this]{panel_->show();panel_->raise();});
    if(!attachBoardWordFilePicker(*board_,[this]()->std::optional<BoardWordFileReview>{
        const auto opened=activeScope();
        if(!opened || transitioning_ || suspendDeferred_ || !panel_->canChooseWord())return std::nullopt;
        return BoardWordFileReview{root_/"incoming",[this,scope=*opened](const QUrl& url){
            const auto now=activeScope();
            if(!now || !sameAnonymousDropScope(*now,scope) || transitioning_ || suspendDeferred_)return;
            panel_->show();panel_->raise();
            panel_->reviewChosenFile(url,scope);
        }};
    }))throw std::runtime_error("board file picker unavailable");
    refreshTrustedScope();
}
std::unique_ptr<AnonymousWordDropWidget> AnonymousWordBoard::peerIntakeForTest() {
    QPointer<AnonymousWordBoard> owner(this);
    return std::make_unique<AnonymousWordDropWidget>(root_,[owner]{
            return owner?owner->activeScope():std::optional<AnonymousDropScope>{};
        },workers_,nullptr,
        [owner](const auto& scope,const auto& selected,const auto& request,const auto& receipt,
               ProjectStore&& snapshot,const VerifiedOrdinaryWord& held,const OrdinarySourceFingerprint& proof,
               std::span<const RetainedOrdinaryMaterial> siblings){
            return owner&&owner->adopt(scope,selected,request,receipt,std::move(snapshot),held,proof,siblings);
        },[owner](const auto& scope,bool recover){if(owner)owner->invalidate(scope,recover);});
}
AnonymousWordBoard::~AnonymousWordBoard() {
    if(snapshotStop_)snapshotStop_->request_stop();
    latest_.reset();
    if(panel_)delete panel_.data();
    board_.reset();
    // The owner still drains outstanding actual work on app shutdown. No join
    // occurs on closing this window or cancelling a coalesced snapshot.
}
std::optional<AnonymousDropScope> AnonymousWordBoard::suppliedScope() const try {
    const auto scope=provider_?provider_():std::nullopt;
    return scope&&validAnonymousDropScope(*scope)?scope:std::nullopt;
} catch(...) {return {};}
std::optional<AnonymousDropScope> AnonymousWordBoard::activeScope() const {
    const auto now=suppliedScope();
    return now&&active_&&sameAnonymousDropScope(*now,*active_)?active_:std::nullopt;
}
bool AnonymousWordBoard::scopeReady() const {return activeScope().has_value();}
bool AnonymousWordBoard::admitScope(const AnonymousDropScope& s) {
    if(highWater_) {
        const auto& previous=highWater_->tasks.front();
        const auto& next=s.tasks.front();
        if(next.sessionGeneration<previous.sessionGeneration)return false;
        if(next.sessionGeneration==previous.sessionGeneration) {
            if(revoked_||next.account!=previous.account||next.observationSerial<previous.observationSerial ||
              (next.observationSerial==previous.observationSerial&&!sameAnonymousDropScope(s,*highWater_)))return false;
        }
    }
    highWater_=s;revoked_=false;
    return true;
}
std::vector<std::int64_t> AnonymousWordBoard::blocked(const AnonymousDropScope& s,std::int64_t verified) const {
    std::vector<std::int64_t> ids;
    for(const auto& task:s.tasks) {
        if(task.projectId!=verified &&
           (workers_.hasActive(task.projectId)||workers_.pendingFor(task.projectId)))ids.push_back(task.projectId);
    }
    return ids;
}
bool AnonymousWordBoard::exactPending(const AnonymousDropScope& scope,const AnonymousIntakeChoice& choice,
    const OrdinaryStageRequest& request,const DurableIntakeReceipt& receipt) const {
    const auto pending=workers_.pendingFor(choice.projectId);
    return pending&&sameAnonymousDropScope(pending->scope,scope)&&sameChoice(pending->selected,choice)&&
        sameRequest(pending->request,request)&&sameReceipt(pending->receipt,receipt);
}
void AnonymousWordBoard::announceBlocked(std::size_t count,bool suspended) {
    button_->setText(count||suspended?QStringLiteral("匿名收件 · 待核对"):QStringLiteral("匿名收件"));
    button_->setToolTip(suspended?QStringLiteral("看板暂时隐藏，原收件回执仍须核对，可重新拖入原文件查询"):
        count?QStringLiteral("有 %1 个收件待核对。保留已核视图，或明确隐藏未核卡片。").arg(count):
              QStringLiteral("拖入一份本地 Word"));
}
void AnonymousWordBoard::deferSuspend(std::optional<AnonymousDropScope> target) {
    suspendDeferred_=true;
    deferredScope_=std::move(target);
    // This can be invoked either during our install or during an entirely
    // ordinary existing search/filter modelReset. Neither may nest a reset
    // or leave previous scope cards, file paths, or dialogs accessible.
    if(!restoreInteractivity_){
        restoreInteractivity_=true;
        enabledBeforeDeferral_=enabledBeforeInstall_.value_or(board_->isEnabled());
    }
    board_->setEnabled(false);
    if(board_->isVisible()){restoreVisible_=true;board_->hide();}
    (void)closeAnonymousWordBoardDialogs(*board_,db_);
}
void AnonymousWordBoard::suspend(const std::optional<AnonymousDropScope>& target) {
    if(transitioning_){deferSuspend(target);return;}
    if(suspendDeferred_){
        // A newer request arrived before the posted busy-render retry.
        // Replace the queued target, never clear/render an older scope first.
        deferSuspend(target);finishTransition();return;
    }
    transitioning_=true;
    auto result=AnonymousWordBoardSuspend::invalid;
    try {
        result=suspendAnonymousWordBoardWindow(*board_,db_,
            target?boardScope(*target,false):SiteBoardScopeTrial{"",false,{},std::nullopt});
    } catch(...) {}
    if(result==AnonymousWordBoardSuspend::busyRendering) {
        // A direct modelReset callback from a normal board search is NOT
        // wrapped by our transitioning_ flag. The native hook explicitly says
        // render is still busy: hide immediately, queue actual suspension.
        deferSuspend(target);
    } else if(result==AnonymousWordBoardSuspend::invalid) {
        active_.reset();latest_.reset();fatalSuspension_=true;
        // Keep original visibility/interactivity for a later successful clear,
        // but never restore after an invalid/failed suspension.
        if(!restoreInteractivity_){restoreInteractivity_=true;enabledBeforeDeferral_=enabledBeforeInstall_.value_or(board_->isEnabled());}
        board_->setEnabled(false);
        if(board_->isVisible()){restoreVisible_=true;board_->hide();}
        (void)closeAnonymousWordBoardDialogs(*board_,db_);
    } else fatalSuspension_=false;
    transitioning_=false;
    finishTransition();
}
void AnonymousWordBoard::finishTransition() {
    if(transitioning_)return;
    // Latest requested scope only. A reentrant request while any genuine
    // model reset is in progress never nests another reset. Always retry on
    // an event turn; busyRendering hides the board again and defers if needed.
    if(suspendDeferred_) {
        if(deferredPosted_)return;
        deferredPosted_=true;
        QTimer::singleShot(10,this,[this]{
            deferredPosted_=false;
            if(transitioning_||!suspendDeferred_)return;
            auto target=std::move(deferredScope_);deferredScope_.reset();suspendDeferred_=false;
            suspend(target);
        });
        return;
    }
    if(fatalSuspension_)return;
    if(restoreInteractivity_){restoreInteractivity_=false;board_->setEnabled(enabledBeforeDeferral_);}
    if(restoreVisible_){restoreVisible_=false;board_->show();}
    pump();
}
void AnonymousWordBoard::refreshTrustedScope() {
    const auto scope=suppliedScope();
    const bool unchanged=scope&&active_&&sameAnonymousDropScope(*scope,*active_);
    const bool sameRecovery=scope&&recovery_&&recovery_->epoch==epoch_&&
        sameAnonymousDropScope(recovery_->scope,*scope)&&(!active_||unchanged);
    if(sameRecovery) {
        if(!validAnonymousWordFixture(root_,*scope)) {
            // Keep the recovery identity, but never retain an older packet
            // as active authority while the actual marker disagrees.
            if(snapshotStop_)snapshotStop_->request_stop();
            latest_.reset();
            const bool hadAuthority=active_.has_value();
            active_.reset();panel_->refreshTrustedScope();
            if(hadAuthority)suspend(*scope);
            announceBlocked(0,true);return;
        }
        // This includes an explicit retry after marker restoration, while
        // the previous authority is still inactive and its board suspended.
        if(!active_&&!admitScope(*scope))return;
        const auto unresolved=blocked(*scope);
        const bool queued=latest_&&latest_->recoverMasked&&latest_->epoch==epoch_&&
            sameAnonymousDropScope(latest_->scope,*scope);
        // A stopped old reader can still be finishing (or delivery
        // queued). Preserve a newly requested retry for that exact epoch.
        const bool running=runningRecoveryEpoch_==epoch_&&
            (!snapshotStop_||!snapshotStop_->stop_requested());
        if(!running&&(!queued||fatalSuspension_)) {
            if(fatalSuspension_)suspend(*scope);
            const auto now=suppliedScope();
            if(!recovery_||recovery_->epoch!=epoch_||!now||!sameAnonymousDropScope(*now,*scope))return;
            latest_=*recovery_;
            finishTransition();
        }
        announceBlocked(unresolved.size(),true);return;
    }
    const bool currentMarker=!unchanged||validAnonymousWordFixture(root_,*scope);
    if(unchanged&&currentMarker) {
        const auto unresolved=blocked(*scope);
        // Ordinary refresh cannot expose any unresolved intake. A dedicated
        // recovery (handled above) is the only masked reconstruction route.
        if(!unresolved.empty()) {
            if(snapshotStop_)snapshotStop_->request_stop();
            latest_.reset();announceBlocked(unresolved.size());return;
        }
    }
    const auto request=++epoch_;
    if(snapshotStop_)snapshotStop_->request_stop();
    latest_.reset();recovery_.reset();
    if(!scope||!admitScope(*scope)) {
        revoked_=true;active_.reset();panel_->refreshTrustedScope();
        suspend(std::nullopt);announceBlocked(0,true);return;
    }
    if(!unchanged||!currentMarker||transitioning_) {
        active_.reset();panel_->refreshTrustedScope();
        suspend(*scope);
        if(request!=epoch_)return; // a synchronous new scope superseded us
    }
    latest_=Refresh{*scope,request};
    pump();
}
void AnonymousWordBoard::rejectRecovery(const Refresh& request,bool staleObserver) {
    const auto now=suppliedScope();
    if(request.epoch!=epoch_||!now||!sameAnonymousDropScope(*now,request.scope))return;
    // Marker can have changed even if the provider notification has not
    // arrived. Do not preserve the older packet as usable authority.
    if(!validAnonymousWordFixture(root_,request.scope)) {
        active_.reset();latest_.reset();recovery_=request;recovery_->staleRetries=0;
        panel_->refreshTrustedScope();
        suspend(request.scope);
        if(request.epoch==epoch_)announceBlocked(0,true);
        return;
    }
    suspend(request.scope);
    const auto after=suppliedScope();
    if(request.epoch!=epoch_||!after||!sameAnonymousDropScope(*after,request.scope))return;
    announceBlocked(blocked(request.scope).size(),true);
    recovery_=request;
    // One bounded fresh retry for an intervening commit. A failed listing,
    // invalid marker, busy/error, or exhausted budget can await explicit
    // same-scope refresh. Never repeatedly hide/reload while other writes run.
    if(staleObserver&&request.staleRetries) {
        --recovery_->staleRetries;
        latest_=*recovery_;
    }
}
void AnonymousWordBoard::pump() {
    if(snapshotRunning_||transitioning_||suspendDeferred_||fatalSuspension_||!latest_)return;
    const auto request=*latest_;latest_.reset();
    auto stop=std::make_shared<std::stop_source>();snapshotStop_=stop;
    struct ReadResult {
        std::unique_ptr<ProjectStore> snapshot;
        std::function<bool()> observer;
        bool stale{};
    };
    auto result=std::make_shared<ReadResult>();
    auto* thread=workers_.create([root=root_,request,stop,result]{
        if(request.recoverMasked) {
            result->observer=beginAnonymousWordBoardObservation(root,request.scope);
            if(!result->observer){result->stale=true;return;}
        }
        result->snapshot=readAnonymousWordBoardSnapshot(root,request.scope,stop->get_token());
        if(result->observer&&!result->observer()){
            result->stale=true;result->snapshot.reset();
        }
    },stop);
    if(!thread){snapshotStop_.reset();return;}
    snapshotRunning_=true;
    if(request.recoverMasked)runningRecoveryEpoch_=request.epoch;
    auto deliver=[this,request,stop,result]{
        snapshotRunning_=false;snapshotStop_.reset();
        const auto now=suppliedScope();
        if(request.epoch==epoch_&&!stop->stop_requested()&&now&&sameAnonymousDropScope(*now,request.scope)) {
            const bool staleRecovery=request.recoverMasked&&
                (result->stale||!result->observer||!result->observer());
            if(staleRecovery)rejectRecovery(request,true);
            else if(result->snapshot) {
                const auto unresolved=blocked(request.scope);
                // An intake may have become pending while the read worker was
                // running. For unchanged scope preserve the prior verified board.
                // New scope must mask those IDs, never use stale old-account rows.
                if(active_&&sameAnonymousDropScope(*active_,request.scope)&&!unresolved.empty()&&!request.recoverMasked)
                    announceBlocked(unresolved.size());
                else if(install(request.scope,std::move(*result->snapshot),request.epoch,unresolved,
                                nullptr,nullptr,request.recoverMasked?&result->observer:nullptr)) {
                    active_=request.scope;announceBlocked(unresolved.size());
                    if(request.recoverMasked&&recovery_&&recovery_->epoch==request.epoch)recovery_.reset();
                }else if(request.recoverMasked) {
                    // install checks again after real model signals and before
                    // releasing painting. Never present an old authorization.
                    rejectRecovery(request,!result->observer||!result->observer());
                }
            } else if(request.recoverMasked)rejectRecovery(request,false);
            else {
                active_.reset();panel_->refreshTrustedScope();
                suspend(request.scope);announceBlocked(0,true);
            }
        }
        if(runningRecoveryEpoch_==request.epoch)runningRecoveryEpoch_.reset();
        pump();
    };
    connect(thread,&QThread::finished,this,[this,request,stop,result,deliver=std::move(deliver)]() mutable {
        // Fixture-only: real worker has finished, actual private DB backup
        // and observer are held in the GUI callback for a late-marker test.
        if(request.recoverMasked&&!stop->stop_requested()&&result->snapshot&&result->observer&&
           anonymousWordBoardTestHoldRecoveryGui(this,deliver))return;
        deliver();
    },Qt::QueuedConnection);
    thread->start();
}
bool AnonymousWordBoard::install(const AnonymousDropScope& scope,ProjectStore&& snapshot,std::uint64_t expectedEpoch,
    const std::vector<std::int64_t>& masked,const VerifiedOrdinaryWord* held,const OrdinarySourceFingerprint* proof,
    const std::function<bool()>* observer) {
    const auto now=suppliedScope();
    if(transitioning_||suspendDeferred_||epoch_!=expectedEpoch||!now||!sameAnonymousDropScope(*now,scope)||
        (held&&(!proof||!held->matches(*proof)))||(observer&&(!*observer||!(*observer)())))return false;
    transitioning_=true;
    // No unacknowledged snapshot may paint or accept UI operations while
    // synchronous model signals are running. Reentry hides the top-level
    // board until a safe suspension has completed.
    const bool updates=board_->updatesEnabled(),enabled=board_->isEnabled();
    enabledBeforeInstall_=enabled;
    board_->setUpdatesEnabled(false);board_->setEnabled(false);
    bool installed=false;
    try{
        installed=adoptAnonymousWordBoardSnapshot(*board_,db_,boardScope(scope,true),std::move(snapshot),masked);
    }catch(...){}
    transitioning_=false;
    const auto after=suppliedScope();
    const bool current=expectedEpoch==epoch_&&after&&sameAnonymousDropScope(*after,scope);
    const bool verified=installed&&current&&!suspendDeferred_&&(!held||held->matches(*proof))&&
                        (!observer||(*observer)());
    if(!verified) {
        if(current) {
            // The adopted store can already contain the unacknowledged file.
            // Suspend even search/filter until proof can be recovered. Keep
            // same trusted authority so original pending receipt can be looked up.
            suspend(scope);announceBlocked(blocked(scope).size(),true);
        } else {
            active_.reset();
            if(!suspendDeferred_)suspend(after);
        }
    }
    enabledBeforeInstall_.reset();
    if(!suspendDeferred_&&!fatalSuspension_&&!restoreInteractivity_)board_->setEnabled(enabled);
    board_->setUpdatesEnabled(updates);
    finishTransition();
    return verified;
}
bool AnonymousWordBoard::adopt(const AnonymousDropScope& scope,const AnonymousIntakeChoice& choice,
    const OrdinaryStageRequest& request,const DurableIntakeReceipt& receipt,ProjectStore&& snapshot,
    const VerifiedOrdinaryWord& held,const OrdinarySourceFingerprint& proof,
    std::span<const RetainedOrdinaryMaterial> siblings) {
    const auto current=activeScope();
    if(!current||!sameAnonymousDropScope(*current,scope)||!exactPending(scope,choice,request,receipt)||
        !held.matches(proof)||!retainedOrdinaryMaterialsMatch(siblings))return false;
    // Only this exact pending op can be exempted. All other unresolved projects
    // are masked from the fresh board and its material/details/filter views.
    const auto masked=blocked(scope,choice.projectId);
    // A normal refresh may already hold an older *private SQLite copy*.
    // Receipt adoption is a new presentation epoch even under the same
    // authority packet: stop the old reader and discard queued refreshes.
    // Its late callback must never undo a newly acknowledged ready card.
    const auto requestEpoch=++epoch_;
    if(snapshotStop_)snapshotStop_->request_stop();
    latest_.reset();recovery_.reset();
    // The install checks this observer both before and after synchronous
    // model changes, while painting is still suspended. All physical siblings
    // must remain held before the newly verified full list can be presented.
    const std::function<bool()> allSiblingProofs=[siblings]{return retainedOrdinaryMaterialsMatch(siblings);};
    if(!install(scope,std::move(snapshot),requestEpoch,masked,&held,&proof,&allSiblingProofs))return false;
    if(epoch_!=requestEpoch||!scopeReady()||!held.matches(proof)||
       !retainedOrdinaryMaterialsMatch(siblings)||!exactPending(scope,choice,request,receipt)) {
        invalidate(scope);return false;
    }
    announceBlocked(masked.size());return true;
}
void AnonymousWordBoard::invalidate(const AnonymousDropScope& scope,bool recoverSafeOthers) {
    // Only the matching authority may have just presented a failed receipt.
    // A stale result from a previous scope must not hide/alter the new board.
    const auto current=activeScope();
    if(!current||!sameAnonymousDropScope(*current,scope))return;
    if(!recoverSafeOthers){suspend(scope);announceBlocked(blocked(scope).size(),true);return;}
    // The rejected store may already be painted. Clear it synchronously;
    // use an actual fresh private snapshot, never exempt the rejected op.
    // No disk/hash or SQLite writer lock is held in this GUI code.
    const auto recoveryEpoch=++epoch_;
    if(snapshotStop_)snapshotStop_->request_stop();
    latest_.reset();recovery_.reset();
    suspend(scope);
    const auto after=activeScope();
    if(epoch_!=recoveryEpoch||!after||!sameAnonymousDropScope(*after,scope))return;
    announceBlocked(blocked(scope).size(),true);
    recovery_=Refresh{scope,recoveryEpoch,true,1};
    latest_=*recovery_;
    finishTransition();
}
bool AnonymousWordBoard::eventFilter(QObject* watched,QEvent* event) {
    const auto known=std::any_of(viewports_.begin(),viewports_.end(),[watched](const auto& p){return p.data()==watched;});
    if(!known||!panel_)return false;
    if(event->type()==QEvent::DragEnter||event->type()==QEvent::DragMove) {
        auto* move=static_cast<QDragMoveEvent*>(event);
        if(scopeReady()&&!transitioning_&&!suspendDeferred_&&panel_->acceptsDrop(move->mimeData(),move->possibleActions())){
            move->setDropAction(Qt::CopyAction);move->accept();
        }else move->ignore();
        return true;
    }
    if(event->type()==QEvent::Drop) {
        auto* drop=static_cast<QDropEvent*>(event);
        if(!scopeReady()||transitioning_||suspendDeferred_||!panel_->acceptsDrop(drop->mimeData(),drop->possibleActions())){
            drop->ignore();return true;
        }
        panel_->receiveDrop(*drop);
        if(drop->isAccepted()){panel_->show();panel_->raise();}
        return true;
    }
    return false;
}

} // namespace workbox::prototype
