#include "delivery_queue.hpp"
#include "project_store.hpp"
#include "prototype_window.hpp"

#include <QApplication>
#include <QComboBox>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QListView>
#include <QProcess>
#include <QPushButton>
#include <QTest>
#include <QWidget>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <type_traits>

using workbox::prototype::DeliveryQueue;
using namespace std::chrono_literals;

namespace {
int exerciseBoard(const QStringList& args, std::atomic_bool& start, const DeliveryQueue::Archive& archive)
{
    const auto path = args[3] + QStringLiteral("/fixture.sqlite3");
#ifdef _WIN32
    const std::filesystem::path source(path.toStdWString());
#else
    const std::filesystem::path source(path.toStdString());
#endif
    const workbox::prototype::ProjectStore before(source);
    const auto pendingZip = before.previewZipDelivery(3, source.parent_path()).zipId;
    const auto precedingEvent = before.latestDeliveryEventId(3);
    if (!pendingZip) return 22;
    if (workbox::prototype::createPrototypeWindow(source)->findChild<QPushButton*>("trialDeliveryAction")) return 10;
    auto window = workbox::prototype::createDeliveryTrialWindow(source, archive);
    window->show();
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
        QTest::mouseClick(action, Qt::LeftButton);
        if (action->isEnabled()) return 15;
    }
    if (card(done, 1).isValid() || card(done, 3).isValid()) return 16;
    start.store(true);
    const auto deadline = std::chrono::steady_clock::now() + 25s;
    while ((!card(done, 1).isValid() || !card(done, 3).isValid()) &&
            std::chrono::steady_clock::now() < deadline) QTest::qWait(20);
    const auto failed = card(ready, 2);
    if (!card(done, 1).isValid() || !card(done, 3).isValid() || !failed.isValid() || card(done, 2).isValid())
        return 17;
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
    QTest::mouseClick(action, Qt::LeftButton);
    if (action->isEnabled()) return 20;
    const auto retryDeadline = std::chrono::steady_clock::now() + 10s;
    while (!card(done, 2).isValid() && std::chrono::steady_clock::now() < retryDeadline) QTest::qWait(20);
    return card(done, 2).isValid() && !card(ready, 2).isValid() &&
           notice->text().contains(QStringLiteral("已核对 1，失败 0")) ? 0 : 21;
}
}

int main(int argc, char** argv)
{
    QApplication app(argc, argv);
    const auto values = app.arguments();
    const bool ui = values.size() == 6 && values[5] == "--ui";
    if (values.size() != 5 && !ui) return 2;
    std::atomic_bool start{!ui};
    const auto archive = [&](std::int64_t id, std::stop_token stop) -> std::optional<std::int64_t> {
        while (!start.load() && !stop.stop_requested()) std::this_thread::sleep_for(5ms);
        if (stop.stop_requested()) return std::nullopt;
        QProcess process;
        process.setProgram(values[1]);
        process.setArguments({values[2], QStringLiteral("--worker"), values[3], values[4],
                              QString::number(static_cast<qlonglong>(id))});
        process.setWorkingDirectory(values[3]);
        process.start();
        if (!process.waitForStarted(3000)) return std::nullopt;
        const auto deadline = std::chrono::steady_clock::now() + 10s;
        while (process.state() != QProcess::NotRunning) {
            if (stop.stop_requested() || std::chrono::steady_clock::now() >= deadline) {
                process.kill();
                process.waitForFinished(1000);
                throw DeliveryQueue::ReceiptUnavailable{};
            }
            process.waitForFinished(40);
        }
        if (process.exitStatus() != QProcess::NormalExit || process.exitCode() != 0) {
            std::cerr << process.readAllStandardError().constData();
            throw DeliveryQueue::ReceiptUnavailable{};
        }
        const auto receipt = QJsonDocument::fromJson(process.readAllStandardOutput()).object();
        if (receipt.value(QStringLiteral("project")).toInteger() != id)
            throw DeliveryQueue::ReceiptUnavailable{};
        if (receipt.value(QStringLiteral("event")).isNull()) return std::nullopt;
        const auto event = receipt.value(QStringLiteral("event")).toInteger();
        // The test drops project 3's valid receipt after the actual worker commit.
        if (event <= 0 || id == 3) throw DeliveryQueue::ReceiptUnavailable{};
        return event;
    };
    if (ui)
        return exerciseBoard(values, start, archive);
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
