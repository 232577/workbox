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
        a.operationId==b.operationId&&a.approvedSource==b.approvedSource;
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
               ProjectStore&& snapshot,const VerifiedOrdinaryWord& held,const OrdinarySourceFingerprint& proof){
            return adopt(packet,selected,request,receipt,std::move(snapshot),held,proof);
        },[this](const auto& packet){invalidate(packet);});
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
    refreshTrustedScope();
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
    const bool currentMarker=!unchanged||validAnonymousWordFixture(root_,*scope);
    if(unchanged&&currentMarker) {
        const auto unresolved=blocked(*scope);
        // A committed-but-unpresented receipt can already be in SQLite. The
        // ordinary same-scope refresh may NOT promote it, cancel its recovery
        // or invalidate its current rendering epoch.
        if(!unresolved.empty()) {
            if(snapshotStop_)snapshotStop_->request_stop();
            latest_.reset();announceBlocked(unresolved.size());return;
        }
    }
    const auto request=++epoch_;
    if(snapshotStop_)snapshotStop_->request_stop();
    latest_.reset();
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
void AnonymousWordBoard::pump() {
    if(snapshotRunning_||transitioning_||suspendDeferred_||fatalSuspension_||!latest_)return;
    const auto request=*latest_;latest_.reset();
    auto stop=std::make_shared<std::stop_source>();snapshotStop_=stop;
    auto result=std::make_shared<std::unique_ptr<ProjectStore>>();
    auto* thread=workers_.create([root=root_,scope=request.scope,stop,result]{
        *result=readAnonymousWordBoardSnapshot(root,scope,stop->get_token());
    },stop);
    if(!thread){snapshotStop_.reset();return;}
    snapshotRunning_=true;
    connect(thread,&QThread::finished,this,[this,request,stop,result]{
        snapshotRunning_=false;snapshotStop_.reset();
        const auto now=suppliedScope();
        if(request.epoch==epoch_&&!stop->stop_requested()&&now&&sameAnonymousDropScope(*now,request.scope)) {
            if(*result) {
                const auto unresolved=blocked(request.scope);
                // An intake may have become pending while the read worker was
                // running. For unchanged scope preserve the prior verified board.
                // New scope must mask those IDs, never use stale old-account rows.
                if(active_&&sameAnonymousDropScope(*active_,request.scope)&&!unresolved.empty())
                    announceBlocked(unresolved.size());
                else if(install(request.scope,std::move(**result),request.epoch,unresolved)) {
                    active_=request.scope;announceBlocked(unresolved.size());
                }
            } else {
                active_.reset();panel_->refreshTrustedScope();
                suspend(request.scope);announceBlocked(0,true);
            }
        }
        pump();
    },Qt::QueuedConnection);
    thread->start();
}
bool AnonymousWordBoard::install(const AnonymousDropScope& scope,ProjectStore&& snapshot,std::uint64_t expectedEpoch,
    const std::vector<std::int64_t>& masked,const VerifiedOrdinaryWord* held,const OrdinarySourceFingerprint* proof) {
    const auto now=suppliedScope();
    if(transitioning_||suspendDeferred_||epoch_!=expectedEpoch||!now||!sameAnonymousDropScope(*now,scope)||
       (held&&(!proof||!held->matches(*proof))))return false;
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
    const bool verified=installed&&current&&!suspendDeferred_&&(!held||held->matches(*proof));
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
    const VerifiedOrdinaryWord& held,const OrdinarySourceFingerprint& proof) {
    const auto current=activeScope();
    if(!current||!sameAnonymousDropScope(*current,scope)||!exactPending(scope,choice,request,receipt)||
        !held.matches(proof))return false;
    // Only this exact pending op can be exempted. All other unresolved projects
    // are masked from the fresh board and its material/details/filter views.
    const auto masked=blocked(scope,choice.projectId);
    // A normal refresh may already hold an older *private SQLite copy*.
    // Receipt adoption is a new presentation epoch even under the same
    // authority packet: stop the old reader and discard queued refreshes.
    // Its late callback must never undo a newly acknowledged ready card.
    const auto requestEpoch=++epoch_;
    if(snapshotStop_)snapshotStop_->request_stop();
    latest_.reset();
    if(!install(scope,std::move(snapshot),requestEpoch,masked,&held,&proof))return false;
    if(epoch_!=requestEpoch||!scopeReady()||!held.matches(proof)||!exactPending(scope,choice,request,receipt)) {
        invalidate(scope);return false;
    }
    announceBlocked(masked.size());return true;
}
void AnonymousWordBoard::invalidate(const AnonymousDropScope& scope) {
    // Only the matching authority may have just presented a failed receipt.
    // A stale result from a previous scope must not hide/alter the new board.
    const auto current=activeScope();
    if(!current||!sameAnonymousDropScope(*current,scope))return;
    suspend(scope);announceBlocked(blocked(scope).size(),true);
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
