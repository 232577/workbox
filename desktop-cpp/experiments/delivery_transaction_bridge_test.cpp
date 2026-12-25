#include "delivery_queue.hpp"
#include "project_store.hpp"
#include "prototype_window.hpp"

#include <QApplication>
#include <QComboBox>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QListView>
#include <QMessageBox>
#include <QPixmap>
#include <QProcess>
#include <QRegularExpression>
#include <QTimer>
#include <QPushButton>
#include <QSettings>
#include <QSlider>
#include <QTemporaryDir>
#include <QTest>
#include <QWidget>

#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <future>
#include <iostream>
#include <stdexcept>
#include <type_traits>

#ifdef WORKBOX_DELIVERY_TRIAL_LOGS
#include "diagnostic_log_event.hpp"
#include <spdlog/async.h>
#include <spdlog/sinks/rotating_file_sink.h>
#endif

using workbox::prototype::DeliveryQueue;
using namespace std::chrono_literals;

namespace {
std::filesystem::path fixturePath(const QStringList& args)
{
    const auto path = args[3] + QStringLiteral("/fixture.sqlite3");
#ifdef _WIN32
    return std::filesystem::path(path.toStdWString());
#else
    return std::filesystem::path(path.toStdString());
#endif
}

int exerciseQuit(const QStringList& args, std::atomic_bool& start, const DeliveryQueue::Archive& archive,
                 bool afterCommit)
{
    using namespace workbox::prototype;
    const auto source = fixturePath(args);
    const ProjectStore initial(source);
    const auto zip = initial.previewZipDelivery(3, source.parent_path()).zipId;
    if (!zip) return 30;
    const auto preceding = initial.latestDeliveryEventId(3);
    std::promise<void> atBoundary;
    auto reached = atBoundary.get_future();
    int receipts = 0;
    auto window = createDeliveryTrialWindow(source,
        [&](auto id, std::stop_token stop) -> std::optional<DeliveryQueue::Id> {
            if (!afterCommit) atBoundary.set_value();
            try {
                return archive(id, stop);
            } catch (const DeliveryQueue::ReceiptUnavailable&) {
                if (afterCommit) atBoundary.set_value();
                throw;
            }
        }, [&](DeliveryProbeSample metric) { if (metric.stage == DeliveryProbeStage::receipt) ++receipts; },
        DeliveryTrialWake::queued);
    window->show();
    if (QGuiApplication::platformName() == "windows" && !QTest::qWaitForWindowExposed(window.get())) return 31;
    auto* view = window->findChild<QPushButton*>("trialDeliveryAction");
    if (!view) return 32;
    QListView* lane = nullptr;
    for (const auto combo : window->findChildren<QComboBox*>())
        if (combo->accessibleName() == QStringLiteral("项目视图")) combo->setCurrentIndex(1);
    for (const auto list : window->findChildren<QListView*>())
        if (list->accessibleName() == QStringLiteral("待交付列")) lane = list;
    if (!lane) return 33;
    QTest::qWait(30);
    QModelIndex index;
    for (int row = 0; row < lane->model()->rowCount(); ++row) {
        const auto candidate = lane->model()->index(row, 0);
        if (candidate.data(Qt::DisplayRole).toString().startsWith(QStringLiteral("Anonymous reference ZIP 3")))
            index = candidate;
    }
    if (!index.isValid()) return 34;
    QTest::mouseClick(lane->viewport(), Qt::LeftButton, Qt::NoModifier, lane->visualRect(index).center());
    if (!view->isEnabled()) return 35;
    QTest::mouseClick(view, Qt::LeftButton);
    if (view->isEnabled()) return 36;
    if (afterCommit) start.store(true);
    // Wait without pumping Qt: a committed DB result cannot be consumed by the window.
    if (reached.wait_for(12s) != std::future_status::ready || receipts != 0) return 37;
    const auto stopping = DeliveryQueue::Clock::now();
    window.reset();
    const auto quitUs = std::chrono::duration_cast<std::chrono::microseconds>(
        DeliveryQueue::Clock::now() - stopping).count();
    QCoreApplication::processEvents();
    if (receipts != 0) return 38;
    const ProjectStore reopened(source);
    const auto result = reopened.currentZipDeliveryEvent(3, *zip, preceding);
    if (result.has_value() != afterCommit) return 39;
    std::cout << "quit_us=" << quitUs << " platform=" << QGuiApplication::platformName().toStdString() << '\n';
    return 0;
}

int exercisePerItemProof(const QStringList& args, std::atomic_bool& start, const DeliveryQueue::Archive& archive,
                         const QByteArray& mode)
{
    using namespace workbox::prototype;
    const bool mismatch = mode == "mismatch";
    const bool delayedEvidence = mode == "deferred";
    const auto source = fixturePath(args);
    std::promise<void> committed;
    auto readyToProbe = committed.get_future();
    std::atomic_bool releaseSecond{false};
    bool firstProbeHadBothCommits = false;
    auto window = createDeliveryTrialWindow(source,
        [&](auto id, std::stop_token stop) -> std::optional<DeliveryQueue::Id> {
            try {
                if (id == 3 && delayedEvidence) throw DeliveryQueue::ReceiptUnavailable{};
                return archive(id, stop);
            } catch (const DeliveryQueue::ReceiptUnavailable&) {
                if (id != 3) throw;
                committed.set_value();
                while (!releaseSecond.load() && !stop.stop_requested()) std::this_thread::sleep_for(2ms);
                if (mismatch) return 900000000;
                throw;
            }
        }, [&](DeliveryProbeSample metric) {
            if (metric.attempt == 1 && metric.stage == DeliveryProbeStage::resultPoll)
                firstProbeHadBothCommits = readyToProbe.wait_for(10s) == std::future_status::ready;
        }, DeliveryTrialWake::queued);
    window->show();
    if (QGuiApplication::platformName() == "windows" && !QTest::qWaitForWindowExposed(window.get())) return 40;
    auto* action = window->findChild<QPushButton*>("trialDeliveryAction");
    auto* notice = window->findChild<QLabel*>("trialDeliveryResult");
    auto* recheck = window->findChild<QPushButton*>("trialDeliveryRecheck");
    if (!action || !notice || !recheck) return 41;
    QListView* waiting = nullptr;
    QListView* done = nullptr;
    QComboBox* statusFilter = nullptr;
    for (const auto combo : window->findChildren<QComboBox*>()) {
        if (combo->accessibleName() == QStringLiteral("项目视图")) combo->setCurrentIndex(1);
        if (combo->accessibleName() == QStringLiteral("按状态筛选")) statusFilter = combo;
    }
    for (const auto list : window->findChildren<QListView*>()) {
        if (list->accessibleName() == QStringLiteral("待交付列")) waiting = list;
        if (list->accessibleName() == QStringLiteral("已完成列")) done = list;
    }
    if (!waiting || !done || !statusFilter) return 42;
    QTest::qWait(30);
    const auto card = [](QListView* lane, int id) {
        const auto label = QStringLiteral("Anonymous reference ZIP %1").arg(id);
        for (int row = 0; row < lane->model()->rowCount(); ++row) {
            const auto index = lane->model()->index(row, 0);
            if (index.data(Qt::DisplayRole).toString().startsWith(label)) return index;
        }
        return QModelIndex{};
    };
    const auto select = [&](int id) {
        const auto index = card(waiting, id);
        if (!index.isValid()) return false;
        QTest::mouseClick(waiting->viewport(), Qt::LeftButton, Qt::NoModifier, waiting->visualRect(index).center());
        return true;
    };
    for (const auto id : {1, 3}) {
        if (!select(id) || !action->isEnabled()) return 43;
        QTest::mouseClick(action, Qt::LeftButton);
        if (action->isEnabled()) return 44;
    }
    const auto originalRow = card(waiting, 3).row();
    start.store(true);
    const auto firstDeadline = std::chrono::steady_clock::now() + 15s;
    while (!card(done, 1).isValid() && std::chrono::steady_clock::now() < firstDeadline) QTest::qWait(10);
    if (!firstProbeHadBothCommits || !card(done, 1).isValid()) return 45;
    // The second transaction exists, but its result has not been returned to the queue.
    if (card(done, 3).isValid() || card(waiting, 3).row() != originalRow ||
        !select(3) || action->isEnabled()) return 46;
    statusFilter->setCurrentIndex(4); // Delivered only.
    if (!card(done, 1).isValid() || card(done, 3).isValid() || card(waiting, 3).isValid()) return 49;
    statusFilter->setCurrentIndex(3); // Ready only.
    if (!card(waiting, 3).isValid() || card(done, 1).isValid()) return 50;
    statusFilter->setCurrentIndex(0);
    releaseSecond.store(true);
    const auto lastDeadline = std::chrono::steady_clock::now() + 5s;
    while (!notice->text().contains(QStringLiteral("处理中 0，")) &&
           std::chrono::steady_clock::now() < lastDeadline) QTest::qWait(10);
    if (mismatch || delayedEvidence) {
        if (card(done, 3).isValid() || !select(3) || action->isEnabled() ||
            !recheck->isEnabled() || !notice->text().contains(QStringLiteral("待核对 1"))) return 47;
        const auto checkOnce = [&] {
            QTest::mouseClick(recheck, Qt::LeftButton);
            if (recheck->isEnabled() || !select(2) || !action->isEnabled() || !select(3)) return false;
            const auto deadline = std::chrono::steady_clock::now() + 10s;
            while (!recheck->isEnabled() && !card(done, 3).isValid() &&
                   std::chrono::steady_clock::now() < deadline) QTest::qWait(10);
            return recheck->isEnabled() || card(done, 3).isValid();
        };
        if (!checkOnce() || card(done, 3).isValid() || action->isEnabled() ||
            !notice->text().contains(QStringLiteral("仍待核对"))) return 51;
        if (delayedEvidence) {
            // The original operation becomes readable in the disposable oracle.
            // The UI itself never enqueues another archive or performs this write.
            QProcess publish;
            publish.setProgram(args[1]);
            publish.setArguments({args[2], QStringLiteral("--worker"), args[3], args[4], QStringLiteral("3")});
            publish.setWorkingDirectory(args[3]);
            publish.start();
            if (!publish.waitForFinished(5000) || publish.exitStatus() != QProcess::NormalExit ||
                publish.exitCode() != 0) return 52;
            if (!checkOnce() || !card(done, 3).isValid() || card(waiting, 3).isValid() ||
                !notice->text().contains(QStringLiteral("待核对 0"))) return 53;
        }
    } else if (!card(done, 3).isValid() || card(waiting, 3).isValid() ||
               !notice->text().contains(QStringLiteral("已核对 2"))) return 48;
    std::cout << "proof=" << mode.constData()
              << " platform=" << QGuiApplication::platformName().toStdString() << '\n';
    return 0;
}

int exerciseSupplemental(const QStringList& args, int port, qlonglong zip, qlonglong event)
{
    using namespace workbox::prototype;
    const auto source = fixturePath(args);
    int changed = 0;
    std::vector<SupplementalTrialPreview> dispatches;
    QProcess browser;
    auto window = createSupplementalTrialWindow(source, {
        [&](std::int64_t project) -> std::optional<SupplementalTrialPreview> {
            const ProjectStore fresh(source);
            const auto proof = fresh.verifyPendingZipSiteDelivery(project, zip, event, source.parent_path());
            if (!proof) return {};
            return SupplementalTrialPreview{project, zip, event, changed == 3 ? 2 : proof->round,
                changed == 1 ? "other-account" : proof->account, proof->task,
                changed == 2 ? "new-revision" : proof->revision};
        },
        [&](const SupplementalTrialPreview& proof) {
            dispatches.push_back(proof);
            browser.setProgram(QCoreApplication::applicationDirPath()+"/native_webengine_status_trial.exe");
            browser.setWorkingDirectory(QCoreApplication::applicationDirPath());
            browser.setArguments({args[3], QString::number(port), QStringLiteral("--actual-zip"),
                                  QString::number(proof.zip), QString::number(proof.event)});
            browser.start();
        }
    });
    window->show();
    if (!QTest::qWaitForWindowExposed(window.get())) return 81;
    QListView* done = nullptr;
    for (auto* lane : window->findChildren<QListView*>())
        if (lane->accessibleName() == QStringLiteral("已完成列")) done = lane;
    auto* button = window->findChild<QPushButton*>("trialSupplementalAction");
    if (!done || !button || done->model()->rowCount() != 1) return 82;
    const auto card = done->model()->index(0, 0);
    if (!card.data().toString().startsWith(QStringLiteral("Anonymous reference ZIP 3"))) return 83;
    QTest::mouseDClick(done->viewport(), Qt::LeftButton, Qt::NoModifier, done->visualRect(card).center());
    if (!button->isVisible() || !button->isEnabled()) return 84;
    for (int mode=0; mode<5; ++mode) {
        changed = 0;
        bool inspected = false;
        QTimer modal;
        modal.setSingleShot(true);
        QObject::connect(&modal, &QTimer::timeout, window.get(), [&] {
            auto* box = window->findChild<QMessageBox*>("trialSupplementalConfirm");
            if (!box) return;
            inspected = box->defaultButton() == box->button(QMessageBox::No) &&
                box->text().contains(QStringLiteral("#301")) && box->text().contains(QStringLiteral("fixture-account"));
            if (mode==4)
                inspected = inspected && box->grab().save(args[3]+QStringLiteral("/supplemental-confirmation.png"));
            if (mode>0 && mode<4) changed = mode;
            if (mode == 0) QTest::keyClick(box, Qt::Key_Return);
            else QTest::mouseClick(box->button(QMessageBox::Yes), Qt::LeftButton);
        });
        modal.start(35);
        QTest::mouseClick(button, Qt::LeftButton);
        QTest::qWait(35);
        if (!inspected || dispatches.size()!=(mode==4 ? 1U : 0U)) return 85+mode;
    }
    if (browser.state() != QProcess::NotRunning && !browser.waitForFinished(10000)) return 90;
    if (browser.exitStatus() != QProcess::NormalExit || browser.exitCode() != 0 ||
            browser.readAllStandardOutput().trimmed() != "verified" || dispatches.front().event!=event) return 91;
    std::cout << "proof=supplemental-ui platform=windows\n";
    return 0;
}

int exerciseInlineBoard(const QStringList& args, std::atomic_bool& start, const DeliveryQueue::Archive& archive,
                        int fixturePort = 0, bool office = false)
{
    using namespace workbox::prototype;
    const auto source = fixturePath(args);
    QProcess browser;
    std::vector<VerifiedTrialDelivery> dispatches;
    QWidget* activeWindow=nullptr;
    DeliveryTrialContinuation continuation;
    if (fixturePort > 0) {
        continuation = [&](VerifiedTrialDelivery proof){
            if (proof.project != 3) return;
            dispatches.push_back(proof);
            if (dispatches.size()!=1 || proof.zip<=0 || proof.event<=0) return;
            if (!activeWindow || !setDeliveryTrialSiteState(*activeWindow,proof,TrialSiteState::pending)) return;
            browser.setProgram(QCoreApplication::applicationDirPath()+(office ?
                "/office_material_readback_trial.exe" : "/native_webengine_status_trial.exe"));
            // Chromium's short-lived helpers must not keep the disposable data directory as their CWD.
            browser.setWorkingDirectory(QCoreApplication::applicationDirPath());
            if (office) {
                if(proof.event != 2) return; // Exact anonymous board fixture round, not a production binding.
                browser.setArguments({QStringLiteral("http://127.0.0.1:%1").arg(fixturePort),
                                      args[7],args[8],QStringLiteral("--fixture-handoff")});
            } else {
                browser.setArguments({args[3],QString::number(fixturePort),QStringLiteral("--actual-zip"),
                                      QString::number(proof.zip),QString::number(proof.event)});
            }
            browser.start();
        };
    }
    auto window = createDeliveryTrialWindow(source, archive, {}, DeliveryTrialWake::queued, PrototypeLayout::boardFirst,
                                             continuation);
    activeWindow=window.get();
    window->resize(660, 480);
    window->show();
    if (QGuiApplication::platformName() == "windows" && !QTest::qWaitForWindowExposed(window.get())) return 60;
    QListView* waiting = nullptr;
    QListView* done = nullptr;
    for (auto* lane : window->findChildren<QListView*>()) {
        if (lane->accessibleName() == QStringLiteral("待交付列")) waiting = lane;
        if (lane->accessibleName() == QStringLiteral("已完成列")) done = lane;
    }
    const auto* notice = window->findChild<QLabel*>("trialDeliveryResult");
    auto* details = window->findChild<QWidget*>("projectDetailsPane");
    auto* scale = window->findChild<QSlider*>();
    if (!waiting || !done || !notice || !notice->isVisible() || !details || !scale) return 61;
    const auto card = [](QListView* lane, int id) {
        const auto label = QStringLiteral("Anonymous reference ZIP %1").arg(id);
        for (int row = 0; row < lane->model()->rowCount(); ++row) {
            const auto index = lane->model()->index(row, 0);
            if (index.data().toString().startsWith(label)) return index;
        }
        return QModelIndex{};
    };
    const auto button = [&](int id) -> QPushButton* {
        for (auto* control : waiting->findChildren<QPushButton*>("cardDeliveryAction"))
            if (control->isVisible() && control->property("projectId").toLongLong() == id) return control;
        return nullptr;
    };
    const auto selectedA = [&] {
        for (const auto* label : details->findChildren<QLabel*>())
            if (label->text().startsWith(QStringLiteral("Anonymous reference ZIP 2\n"))) return true;
        return false;
    };
    const auto until = [](auto ready, auto duration) {
        const auto deadline = std::chrono::steady_clock::now() + duration;
        while (!ready() && std::chrono::steady_clock::now() < deadline) QTest::qWait(20);
        return ready();
    };
    if (!until([&] { return button(1) && button(3); }, 3s)) return 62;
    const auto a = card(waiting, 2);
    auto* b = button(1);
    if (!a.isValid() || !b || !b->isEnabled()) return 63;
    QTest::mouseDClick(waiting->viewport(), Qt::LeftButton, Qt::NoModifier, waiting->visualRect(a).center());
    if (!details->isVisible() || !selectedA()) return 64;
    scale->setValue(85);
    QTest::qWait(130);
    if (!b->isVisible() || !b->isEnabled() || b->focusPolicy() != Qt::StrongFocus) return 65;
    QTest::mouseClick(b, Qt::LeftButton);
    if (!until([&] { return button(1) && !button(1)->isEnabled(); }, 2s) || !selectedA()) return 66;
    QTest::mouseClick(button(1), Qt::LeftButton);
    if (!notice->text().contains(QStringLiteral("处理中 1"))) return 67;
    start.store(true);
    if (!until([&] { return card(done, 1).isValid() && !card(waiting, 1).isValid() &&
                           notice->text().contains(QStringLiteral("处理中 0")); }, 15s) || !selectedA()) return 68;
    scale->setValue(110);
    QTest::qWait(130);
    if (!until([&] { return button(3) && button(3)->isEnabled(); }, 2s) || !selectedA()) return 69;
    auto* c = button(3);
    c->setFocus(Qt::TabFocusReason);
    if (!c->hasFocus()) return 70;
    QTest::keyClick(c, Qt::Key_Space);
    if (!until([&] { return card(done, 3).isValid() && !card(waiting, 3).isValid() &&
                           notice->text().contains(QStringLiteral("处理中 0")); }, 15s)) return 71;
    if (!card(waiting, 2).isValid() || card(done, 2).isValid() || !selectedA()) return 72;
    if (fixturePort > 0) {
        int pulses=0;
        QTimer pulse;
        pulse.setInterval(20);
        QObject::connect(&pulse,&QTimer::timeout,&pulse,[&]{++pulses;});
        pulse.start();
        if (!until([&]{return dispatches.size()==1 && browser.state()==QProcess::NotRunning &&
                           browser.bytesAvailable()>0;},10s)) return 73;
        const auto outcome=browser.readAllStandardOutput().trimmed();
        if (browser.exitStatus()!=QProcess::NormalExit || browser.exitCode()!=0 ||
            (!office && outcome!="verified") || dispatches.size()!=1 ||
            !selectedA() || pulses<2) return 74;
        const auto receipt=dispatches.front();
        const auto path=args[3]+"/archive-status-result.json";
        const auto loadReceipt=[&]() -> bool {
            const QFileInfo info(path);
            if (!info.isFile() || info.isSymLink() || info.isJunction() || info.size()<1 || info.size()>4096) return false;
            QFile input(path);
            if (!input.open(QIODevice::ReadOnly)) return false;
            const auto row=QJsonDocument::fromJson(input.read(4097)).object();
            const ProjectStore fresh(source);
            const auto proof=fresh.verifyPendingZipSiteDelivery(receipt.project,receipt.zip,receipt.event,source.parent_path());
            if (!proof || row.size()!=6 || row.value("project").toInteger()!=receipt.project ||
                row.value("event").toString()!=QString::number(receipt.event) ||
                row.value("zip").toString()!=QString::number(receipt.zip) ||
                row.value("round").toString()!=QString::number(proof->round)) return false;
            const QJsonObject identity{{"id",QString::fromStdString(proof->task)},{"account",QString::fromStdString(proof->account)},
                {"owner",QString::fromStdString(proof->account)},{"revision",QString::fromStdString(proof->revision)},
                {"title",QString::fromStdString(proof->title)}};
            return row.value("identity").toObject()==identity && row.value("state").toString()=="verified";
        };
        const auto contains=[&](const QString& label) {
            for(const auto* item:details->findChildren<QLabel*>()) if(item->text().contains(label)) return true;
            return false;
        };
        const auto own=card(done,3);
        QTest::mouseClick(done->viewport(),Qt::LeftButton,Qt::NoModifier,done->visualRect(own).center());
        if(office) {
            if(!contains(QStringLiteral("本机已交付，原站待确认")))return 81;
            const auto wanted=args[9].toLatin1();
            if(outcome!=wanted || (wanted!="confirmed" && wanted!="review"))return 82;
            const ProjectStore fresh(source);
            if(!fresh.verifyPendingZipSiteDelivery(receipt.project,receipt.zip,receipt.event,source.parent_path()))return 83;
            auto stale=receipt;
            ++stale.event;
            const auto state=outcome=="confirmed" ? TrialSiteState::verified : TrialSiteState::review;
            if(setDeliveryTrialSiteState(*window,stale,state) ||
               !setDeliveryTrialSiteState(*window,receipt,state))return 84;
            const auto label=outcome=="confirmed" ? QStringLiteral("原站已读回确认") : QStringLiteral("原站结果待核对");
            if(!contains(label))return 85;
            QTest::mouseClick(waiting->viewport(),Qt::LeftButton,Qt::NoModifier,waiting->visualRect(card(waiting,2)).center());
            if(!selectedA()||contains(label))return 86;
            std::cout<<"proof=office-ui outcome="<<outcome.constData()<<" platform="<<QGuiApplication::platformName().toStdString()<<'\n';
            return 0;
        }
        if (!contains(QStringLiteral("本机已交付，原站待确认")) || !loadReceipt()) return 75;
        auto stale=receipt;
        ++stale.event;
        if (setDeliveryTrialSiteState(*window,stale,TrialSiteState::verified) ||
                !setDeliveryTrialSiteState(*window,receipt,TrialSiteState::verified)) return 77;
        const auto confirmed=QStringLiteral("原站已读回确认");
        if (!contains(confirmed)) return 78;
        QTest::mouseClick(waiting->viewport(),Qt::LeftButton,Qt::NoModifier,waiting->visualRect(card(waiting,2)).center());
        if (!selectedA() || contains(confirmed)) return 79;
        const auto reopened=createDeliveryTrialWindow(source,archive,{},DeliveryTrialWake::queued,PrototypeLayout::boardFirst,
                                                       [](VerifiedTrialDelivery){});
        if (!loadReceipt() || !setDeliveryTrialSiteState(*reopened,receipt,TrialSiteState::verified)) return 80;
    }
    std::cout << (fixturePort>0 ? "proof=inline-site platform=" : "proof=inline-id platform=")
              << QGuiApplication::platformName().toStdString() << '\n';
    return 0;
}

// Test-only failure witness: fixed anonymous IDs, no paths or receipt contents.
enum class BoardWorkerPhase { notEntered, waitingGate, stoppedBeforeStart, starting, startFailed,
    running, stopped, timedOut, processFailed, receiptInvalid, noEvent, intentionallyDropped, returnedEvent };
using BoardWorkerPhases = std::array<std::atomic<BoardWorkerPhase>,3>;
const char* boardWorkerPhaseName(BoardWorkerPhase phase)
{
    switch (phase) {
    case BoardWorkerPhase::notEntered: return "not-entered";
    case BoardWorkerPhase::waitingGate: return "waiting-gate";
    case BoardWorkerPhase::stoppedBeforeStart: return "stopped-before-start";
    case BoardWorkerPhase::starting: return "starting";
    case BoardWorkerPhase::startFailed: return "start-failed";
    case BoardWorkerPhase::running: return "running";
    case BoardWorkerPhase::stopped: return "stopped";
    case BoardWorkerPhase::timedOut: return "timed-out";
    case BoardWorkerPhase::processFailed: return "process-failed";
    case BoardWorkerPhase::receiptInvalid: return "receipt-invalid";
    case BoardWorkerPhase::noEvent: return "no-event";
    case BoardWorkerPhase::intentionallyDropped: return "intentional-receipt-drop";
    case BoardWorkerPhase::returnedEvent: return "returned-event";
    }
    return "unknown";
}

int exerciseBoard(const QStringList& args, std::atomic_bool& start, const DeliveryQueue::Archive& archive,
                  workbox::prototype::DeliveryTrialObserver observer = {}, QJsonArray* clicks = nullptr,
                  const BoardWorkerPhases* workerPhases = nullptr)
{
    using workbox::prototype::DeliveryTrialWake;
    const auto mode = qgetenv("WORKBOX_CPP_DELIVERY_WAKE_TRIAL");
    const auto wake = mode == "queued" ? DeliveryTrialWake::queued
        : mode == "fallback" ? DeliveryTrialWake::fallbackOnly : DeliveryTrialWake::poll;
    const auto source = fixturePath(args);
    const workbox::prototype::ProjectStore before(source);
    const auto pendingZip = before.previewZipDelivery(3, source.parent_path()).zipId;
    const auto precedingEvent = before.latestDeliveryEventId(3);
    if (!pendingZip) return 22;
    if (workbox::prototype::createPrototypeWindow(source)->findChild<QPushButton*>("trialDeliveryAction")) return 10;
    auto window = workbox::prototype::createDeliveryTrialWindow(source, archive, std::move(observer), wake);
    window->show();
    if (QGuiApplication::platformName() == "windows" && !QTest::qWaitForWindowExposed(window.get()))
        return 24;
    const auto find = [&](const auto& widgets, const QString& name) {
        using Pointer = typename std::decay_t<decltype(widgets)>::value_type;
        for (const auto widget : widgets)
            if (widget->accessibleName() == name) return widget;
        return Pointer{};
    };
    auto* view = find(window->findChildren<QComboBox*>(), QStringLiteral("项目视图"));
    auto* action = window->findChild<QPushButton*>("trialDeliveryAction");
    const auto* notice = window->findChild<QLabel*>("trialDeliveryResult");
    if (!view || !action || !notice) return 11;
    const auto click = [&] {
        const auto begin = std::chrono::steady_clock::now();
        QTest::mouseClick(action, Qt::LeftButton);
        if (clicks)
            clicks->append(static_cast<qint64>(std::chrono::duration_cast<std::chrono::microseconds>(
                std::chrono::steady_clock::now() - begin).count()));
    };
    view->setCurrentIndex(1);
    QTest::qWait(30);
    auto* ready = find(window->findChildren<QListView*>(), QStringLiteral("待交付列"));
    auto* done = find(window->findChildren<QListView*>(), QStringLiteral("已完成列"));
    if (!ready || !done) return 12;
    const auto card = [](QListView* lane, int id) {
        const auto name = QStringLiteral("Anonymous reference ZIP %1").arg(id);
        for (int row = 0; row < lane->model()->rowCount(); ++row) {
            const auto index = lane->model()->index(row, 0);
            if (index.data(Qt::DisplayRole).toString().startsWith(name)) return index;
        }
        return QModelIndex{};
    };
    for (const int id : {1, 2, 3}) {
        const auto index = card(ready, id);
        if (!index.isValid()) return 13;
        QTest::mouseClick(ready->viewport(), Qt::LeftButton, Qt::NoModifier, ready->visualRect(index).center());
        if (!action->isEnabled()) return 14;
        click();
        if (action->isEnabled()) return 15;
    }
    if (card(done, 1).isValid() || card(done, 3).isValid()) return 16;
    // The gate still holds the worker: closing must hide, not stop pending deliveries.
    if (window->close() || window->isVisible()) return 27;
    start.store(true);
    const auto deadline = std::chrono::steady_clock::now() + 25s;
    // A store refresh can reveal another committed item before its own result is drained.
    const auto pendingCleared = [&] { return notice->text().contains(QStringLiteral("处理中 0，")); };
    while ((!card(done, 1).isValid() || !card(done, 3).isValid() || !pendingCleared()) &&
            std::chrono::steady_clock::now() < deadline) QTest::qWait(20);
    if (window->isVisible()) return 28;
    window->show();
    if (QGuiApplication::platformName() == "windows" && !QTest::qWaitForWindowExposed(window.get())) return 29;
    const auto failed = card(ready, 2);
    if (!card(done, 1).isValid() || !card(done, 3).isValid() || !failed.isValid() || card(done, 2).isValid()) {
        // Reach the original failure first, with the original clock and assertions.
        if (workerPhases) {
            std::cerr << "fallback failure witness: done1=" << card(done, 1).isValid()
                      << " done3=" << card(done, 3).isValid() << " ready2=" << failed.isValid()
                      << " done2=" << card(done, 2).isValid() << " ready1=" << card(ready, 1).isValid()
                      << " ready3=" << card(ready, 3).isValid() << " pendingCleared=" << pendingCleared()
                      << " deadlineExpired=" << (std::chrono::steady_clock::now() >= deadline);
            const QRegularExpression counters(QStringLiteral(
                "^后台交付：处理中 ([0-9]+)，已核对 ([0-9]+)，失败 ([0-9]+)，待核对 ([0-9]+)。$"));
            const auto summary=counters.match(notice->text());
            if (summary.hasMatch())
                std::cerr << " pending=" << summary.captured(1).toULongLong()
                          << " verified=" << summary.captured(2).toULongLong()
                          << " failed=" << summary.captured(3).toULongLong()
                          << " review=" << summary.captured(4).toULongLong();
            else
                std::cerr << " counters=not-background-summary";
            for (std::size_t i=0;i<workerPhases->size();++i)
                std::cerr << " project" << i+1 << "_worker=" << boardWorkerPhaseName(
                    (*workerPhases)[i].load(std::memory_order_relaxed));
            std::cerr << '\n';
        }
        return 17;
    }
    const workbox::prototype::ProjectStore after(source);
    const auto event = after.currentZipDeliveryEvent(3, *pendingZip, precedingEvent);
    if (!event || after.currentZipDeliveryEvent(3, *pendingZip, *event) ||
        after.currentZipDeliveryEvent(1, *pendingZip, 0)) return 23;
    QTest::mouseClick(ready->viewport(), Qt::LeftButton, Qt::NoModifier, ready->visualRect(failed).center());
    if (!action->isEnabled() || !notice->text().contains(QStringLiteral("已核对 2，失败 1"))) return 18;
    QProcess restore;
    restore.setProgram(args[1]);
    restore.setArguments({args[2], QStringLiteral("--restore-fixture"), args[3], args[4]});
    restore.setWorkingDirectory(args[3]);
    restore.start();
    if (!restore.waitForFinished(5000) || restore.exitStatus() != QProcess::NormalExit || restore.exitCode() != 0) {
        std::cerr << restore.readAllStandardError().constData();
        return 19;
    }
    click();
    if (action->isEnabled()) return 20;
    const auto retryDeadline = std::chrono::steady_clock::now() + 10s;
    while ((!card(done, 2).isValid() || !pendingCleared()) &&
           std::chrono::steady_clock::now() < retryDeadline) QTest::qWait(20);
    return card(done, 2).isValid() && !card(ready, 2).isValid() &&
           notice->text().contains(QStringLiteral("已核对 1，失败 0")) ? 0 : 21;
}

#ifdef WORKBOX_DELIVERY_TRIAL_LOGS
int exerciseLoggedBoard(const QStringList& values, std::atomic_bool& start, const DeliveryQueue::Archive& archive)
{
    using namespace workbox::diagnostics_trial;
    using namespace workbox::prototype;
    const QTemporaryDir directory;
    if (!directory.isValid()) return 25;
    const auto path = directory.filePath("delivery.jsonl");
    auto setting = std::async(std::launch::async, [&] {
        return std::make_shared<spdlog::sinks::rotating_file_sink_mt>(
#ifdef SPDLOG_WCHAR_FILENAMES
            path.toStdWString(),
#else
            path.toStdString(),
#endif
            65536, 2);
    });
    auto pool = std::make_shared<spdlog::details::thread_pool>(32, 1);
    auto log = std::make_shared<spdlog::async_logger>("isolated-delivery", setting.get(), pool,
        spdlog::async_overflow_policy::discard_new);
    log->set_pattern("%v");
    QJsonArray clicks;
    const auto code = exerciseBoard(values, start, archive, [&](DeliveryProbeSample metric) {
        auto event = Event::deliveryReceipt;
        switch (metric.stage) {
        case DeliveryProbeStage::preflight: event = Event::deliveryPreflight; break;
        case DeliveryProbeStage::admitted: event = Event::deliveryAdmitted; break;
        case DeliveryProbeStage::queueWait: event = Event::deliveryQueueWait; break;
        case DeliveryProbeStage::worker: event = Event::deliveryWorker; break;
        case DeliveryProbeStage::resultPoll: event = Event::deliveryResultPoll; break;
        case DeliveryProbeStage::readback: event = Event::deliveryReadback; break;
        case DeliveryProbeStage::refresh: event = Event::deliveryRefresh; break;
        case DeliveryProbeStage::receipt: break;
        }
        const auto outcome = metric.outcome == DeliveryProbeOutcome::verified ? Outcome::verified
            : metric.outcome == DeliveryProbeOutcome::failed ? Outcome::failed
            : metric.outcome == DeliveryProbeOutcome::review ? Outcome::review : Outcome::ok;
        const auto line = encode(event, metric.attempt, metric.elapsedUs, outcome);
        log->info(spdlog::string_view_t(line.constData(), static_cast<std::size_t>(line.size())));
    }, &clicks);
    if (code) return code;
    const auto dropped = static_cast<qint64>(pool->discard_counter());
    log->flush();
    pool.reset();
    log.reset();
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) return 26;
    QJsonArray metrics;
    while (!file.atEnd())
        metrics.append(QJsonDocument::fromJson(file.readLine()).object());
    const QJsonObject result{{"platform", QGuiApplication::platformName()}, {"dropped", dropped},
                             {"click_us", clicks}, {"metrics", metrics}};
    std::cout << QJsonDocument(result).toJson(QJsonDocument::Compact).constData() << '\n';
    return 0;
}
#endif
}

int main(int argc, char** argv)
{
    QApplication app(argc, argv);
    const auto values = app.arguments();
    const bool logged = values.size() == 6 && values[5] == "--ui-logged";
    const bool site = values.size() == 7 && values[5] == "--ui-site";
    const bool office = values.size() == 10 && values[5] == "--ui-office";
    const bool supplement = values.size() == 9 && values[5] == "--ui-supplement";
    const bool ui = (values.size() == 6 && values[5] == "--ui") || logged || site || supplement || office;
    if (values.size() != 5 && !ui) return 2;
    const QTemporaryDir preferences;
    if (!preferences.isValid()) return 25;
    QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, preferences.path());
    if (supplement) {
        bool portOk=false, zipOk=false, eventOk=false;
        const auto port=values[6].toInt(&portOk);
        const auto zip=values[7].toLongLong(&zipOk);
        const auto event=values[8].toLongLong(&eventOk);
        if (!portOk || port<1024 || port>65535 || !zipOk || zip<1 || !eventOk || event<1) return 2;
        return exerciseSupplemental(values,port,zip,event);
    }
    std::atomic_bool start{!ui};
    const bool witnessFallback = ui && qgetenv("WORKBOX_CPP_DELIVERY_WAKE_TRIAL") == "fallback";
    BoardWorkerPhases workerPhases{};
    const auto archive = [&](std::int64_t id, std::stop_token stop) -> std::optional<std::int64_t> {
        const auto mark = [&](BoardWorkerPhase phase) {
            if (witnessFallback && id >= 1 && id <= 3)
                workerPhases[static_cast<std::size_t>(id-1)].store(phase,std::memory_order_relaxed);
        };
        mark(BoardWorkerPhase::waitingGate);
        while (!start.load() && !stop.stop_requested()) std::this_thread::sleep_for(5ms);
        if (stop.stop_requested()) {
            mark(BoardWorkerPhase::stoppedBeforeStart);
            return std::nullopt;
        }
        mark(BoardWorkerPhase::starting);
        QProcess process;
        process.setProgram(values[1]);
        process.setArguments({values[2], QStringLiteral("--worker"), values[3], values[4],
                              QString::number(static_cast<qlonglong>(id))});
        process.setWorkingDirectory(values[3]);
        process.start();
        if (!process.waitForStarted(3000)) {
            mark(BoardWorkerPhase::startFailed);
            return std::nullopt;
        }
        mark(BoardWorkerPhase::running);
        const auto deadline = std::chrono::steady_clock::now() + 10s;
        while (process.state() != QProcess::NotRunning) {
            if (stop.stop_requested() || std::chrono::steady_clock::now() >= deadline) {
                mark(stop.stop_requested() ? BoardWorkerPhase::stopped : BoardWorkerPhase::timedOut);
                process.kill();
                process.waitForFinished(1000);
                throw DeliveryQueue::ReceiptUnavailable{};
            }
            process.waitForFinished(40);
        }
        if (process.exitStatus() != QProcess::NormalExit || process.exitCode() != 0) {
            mark(BoardWorkerPhase::processFailed);
            std::cerr << process.readAllStandardError().constData();
            throw DeliveryQueue::ReceiptUnavailable{};
        }
        const auto receipt = QJsonDocument::fromJson(process.readAllStandardOutput()).object();
        if (receipt.value(QStringLiteral("project")).toInteger() != id) {
            mark(BoardWorkerPhase::receiptInvalid);
            throw DeliveryQueue::ReceiptUnavailable{};
        }
        if (receipt.value(QStringLiteral("event")).isNull()) {
            mark(BoardWorkerPhase::noEvent);
            return std::nullopt;
        }
        const auto event = receipt.value(QStringLiteral("event")).toInteger();
        // The test drops project 3's valid receipt after the actual worker commit.
        if (event <= 0 || id == 3) {
            mark(event <= 0 ? BoardWorkerPhase::receiptInvalid : BoardWorkerPhase::intentionallyDropped);
            throw DeliveryQueue::ReceiptUnavailable{};
        }
        mark(BoardWorkerPhase::returnedEvent);
        return event;
    };
    if (logged) {
#ifdef WORKBOX_DELIVERY_TRIAL_LOGS
        return exerciseLoggedBoard(values, start, archive);
#else
        return 2;
#endif
    }
    if (site || office) {
        bool valid=false;
        const auto port=values[6].toInt(&valid);
        if (!valid || port<1024 || port>65535) return 2;
        return exerciseInlineBoard(values,start,archive,port,office);
    }
    const auto exitTrial = qgetenv("WORKBOX_CPP_DELIVERY_EXIT_TRIAL");
    if (ui && (exitTrial == "before" || exitTrial == "after"))
        return exerciseQuit(values, start, archive, exitTrial == "after");
    const auto proofTrial = qgetenv("WORKBOX_CPP_DELIVERY_PROOF_TRIAL");
    if (ui && proofTrial == "inline-id") return exerciseInlineBoard(values, start, archive);
    if (ui && (proofTrial == "verified" || proofTrial == "mismatch" || proofTrial == "deferred"))
        return exercisePerItemProof(values, start, archive, proofTrial);
    if (ui)
        return exerciseBoard(values, start, archive, {}, nullptr, witnessFallback ? &workerPhases : nullptr);
    DeliveryQueue queue(archive);
    using E = DeliveryQueue::Enqueue;
    using O = DeliveryQueue::Outcome;
    if (queue.enqueue(1) != E::accepted || queue.enqueue(2) != E::accepted ||
            queue.enqueue(3) != E::accepted || queue.enqueue(3) != E::duplicate) return 3;
    std::vector<DeliveryQueue::Result> results;
    const auto deadline = std::chrono::steady_clock::now() + 25s;
    while (results.size() < 3 && std::chrono::steady_clock::now() < deadline) {
        auto next = queue.takeResults();
        results.insert(results.end(), next.begin(), next.end());
        if (results.size() < 3) std::this_thread::sleep_for(5ms);
    }
    if (results.size() != 3 || results[0].project != 1 || results[0].outcome != O::committed ||
            results[1].project != 2 || results[1].outcome != O::failed || results[1].event ||
            results[2].project != 3 || results[2].outcome != O::awaitingVerification ||
            results[2].event || queue.enqueue(3) != E::awaitingVerification) return 4;
    QProcess readback;
    readback.setProgram(values[1]);
    readback.setArguments({values[2], QStringLiteral("--readback"), values[3], values[4], QStringLiteral("3")});
    readback.setWorkingDirectory(values[3]);
    readback.start();
    if (!readback.waitForFinished(6000) || readback.exitStatus() != QProcess::NormalExit ||
            readback.exitCode() != 0) {
        std::cerr << readback.readAllStandardError().constData();
        return 5;
    }
    const auto verified = QJsonDocument::fromJson(readback.readAllStandardOutput()).object();
    const auto event = verified.value(QStringLiteral("event")).toInteger();
    if (verified.value(QStringLiteral("project")).toInteger() != 3 || event <= 0 ||
            results[0].event == event || !verified.value(QStringLiteral("site_pending")).toBool()) return 6;
    return 0;
}
