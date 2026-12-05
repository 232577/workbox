#include "delivery_queue.hpp"

#include <QCoreApplication>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>

#include <chrono>
#include <cstdint>
#include <iostream>
#include <stdexcept>

using workbox::prototype::DeliveryQueue;
using namespace std::chrono_literals;

int main(int argc, char** argv)
{
    QCoreApplication app(argc, argv);
    const auto values = app.arguments();
    if (values.size() != 5) return 2;
    const auto archive = [&](std::int64_t id, std::stop_token stop) -> std::optional<std::int64_t> {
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
