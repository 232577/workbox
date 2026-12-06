// Local-only logging experiment; not linked into WorkBox and no user data.
#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>
#include <QTemporaryDir>
#include <QTimer>

#include <spdlog/async.h>
#include <spdlog/sinks/rotating_file_sink.h>
#include <spdlog/version.h>

#include <atomic>
#include <chrono>
#include <future>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <utility>

static_assert(SPDLOG_VERSION == SPDLOG_TO_VERSION(1, 17, 0), "Only the verified logging release was tested");

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
using Pool = spdlog::details::thread_pool;

void check(bool valid, const char* message) {
    if (!valid) throw std::runtime_error(message);
}

spdlog::filename_t filename(const QString& path) {
#ifdef SPDLOG_WCHAR_FILENAMES
    return path.toStdWString();
#else
    return path.toStdString();
#endif
}

void post(spdlog::logger& log, int operation, qint64 elapsedUs) {
    const QJsonObject data{{"v", 1}, {"event", "board.refresh"}, {"operation", operation},
                           {"elapsed_us", elapsedUs}, {"outcome", "ok"}};
    const auto bytes = QJsonDocument(data).toJson(QJsonDocument::Compact);
    log.info(spdlog::string_view_t(bytes.constData(), static_cast<std::size_t>(bytes.size())));
}

class HeldSink final : public spdlog::sinks::sink {
public:
    explicit HeldSink(std::shared_future<void> release) : release_(std::move(release)) {}
    std::future<void> entered() { return entered_.get_future(); }
    void log(const spdlog::details::log_msg&) override {
        if (calls.fetch_add(1) == 0) {
            entered_.set_value();
            release_.wait_for(4s);
        }
    }
    void flush() override {}
    void set_pattern(const std::string&) override {}
    void set_formatter(std::unique_ptr<spdlog::formatter>) override {}
    std::atomic<int> calls{};
private:
    std::promise<void> entered_;
    std::shared_future<void> release_;
};

class FaultSink final : public spdlog::sinks::sink {
public:
    void log(const spdlog::details::log_msg&) override { throw spdlog::spdlog_ex("fixture write fault"); }
    void flush() override {}
    void set_pattern(const std::string&) override {}
    void set_formatter(std::unique_ptr<spdlog::formatter>) override {}
};

void exerciseSaturation() {
    std::promise<void> release;
    auto sink = std::make_shared<HeldSink>(release.get_future().share());
    auto entered = sink->entered();
    auto pool = std::make_shared<Pool>(8, 1);
    auto log = std::make_shared<spdlog::async_logger>("fixture", sink, pool, spdlog::async_overflow_policy::discard_new);
    post(*log, 0, 0);
    check(entered.wait_for(2s) == std::future_status::ready, "Background sink was not reached");
    constexpr int samples = 1000;
    qint64 us = 0;
    std::size_t dropped = 0;
    bool eventLoopAdvanced = false;
    QTimer::singleShot(0, [&] {
        const auto start = Clock::now();
        for (int id = 1; id <= samples; ++id) post(*log, id, 10);
        us = std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - start).count();
        dropped = pool->discard_counter();
        QTimer::singleShot(0, [&] {
            eventLoopAdvanced = true;
            QCoreApplication::quit();
        });
    });
    QCoreApplication::exec();
    release.set_value();
    pool.reset();  // Deliberately outside the QCoreApplication event loop.
    check(eventLoopAdvanced && dropped == samples - 8 && sink->calls == 9,
          "Event-loop path waited on an occupied sink or did not count every drop");
    std::cout << "saturation: " << samples << " enqueue attempts, " << dropped
              << " drops, " << us << " us total; event loop advanced while sink held\n";
}

void exerciseFile(const QTemporaryDir& scratch) {
    auto ready = std::async(std::launch::async, [&] {
        return std::make_shared<spdlog::sinks::rotating_file_sink_mt>(
            filename(scratch.filePath("events.jsonl")), 2048, 2);
    });
    auto sink = ready.get();
    auto pool = std::make_shared<Pool>(128, 1);
    auto log = std::make_shared<spdlog::async_logger>("fixture-file", sink, pool, spdlog::async_overflow_policy::discard_new);
    log->set_pattern("%v");
    for (int id = 0; id < 100; ++id) post(*log, id, 10);
    log->flush();
    pool.reset();
    log.reset();
    sink.reset();
    const auto names = QDir(scratch.path()).entryList({"events*.jsonl"}, QDir::Files);
    check(names.size() == 3, "The disk-size/rotation limit did not take effect");
    bool hasTail = false;
    for (const auto& name : names) {
        QFile file(scratch.filePath(name));
        check(file.open(QIODevice::ReadOnly) && file.size() <= 2048, "Rotated log is unreadable or oversized");
        while (!file.atEnd()) {
            const auto record = QJsonDocument::fromJson(file.readLine()).object();
            check(record.size() == 5 && record.value("event") == QJsonValue("board.refresh") &&
                  record.value("v").toInt(-1) == 1 && record.value("elapsed_us").toInt(-1) == 10 &&
                  record.value("operation").toInt(-1) >= 0 && record.value("outcome") == QJsonValue("ok"),
                  "The log did not contain only the expected structured fields");
            hasTail |= record.value("operation").toInt() == 99;
        }
    }
    check(hasTail, "The last event did not survive the normal drain");

    QFile obstacle(scratch.filePath("blocked"));
    check(obstacle.open(QIODevice::WriteOnly) && obstacle.write("keep") == 4, "Cannot prepare fixture");
    obstacle.close();
    auto failed = std::async(std::launch::async, [&] {
        try {
            spdlog::sinks::rotating_file_sink_mt blocked(filename(scratch.filePath("blocked/events.jsonl")), 2048, 2);
        } catch (const spdlog::spdlog_ex&) {
            return true;
        }
        return false;
    });
    check(failed.get() && obstacle.open(QIODevice::ReadOnly) && obstacle.readAll() == "keep",
          "Logging initialization did not preserve the obstructing file");

    std::atomic<int> writeFaults{0};
    auto faultPool = std::make_shared<Pool>(8, 1);
    auto failLog = std::make_shared<spdlog::async_logger>("fixture-fault", std::make_shared<FaultSink>(),
        faultPool, spdlog::async_overflow_policy::discard_new);
    failLog->set_error_handler([&](const std::string&) { writeFaults.fetch_add(1, std::memory_order_relaxed); });
    post(*failLog, 0, 10);
    faultPool.reset();
    check(writeFaults == 1, "A failed background write was not counted outside the logger");
    std::cout << "file: 3 bounded JSONL files, final record retained; init obstruction preserved; background write fault counted\n";
}
} // namespace

int main(int argc, char** argv) {
    QCoreApplication app(argc, argv);
    try {
        QTemporaryDir scratch;
        check(scratch.isValid(), "Cannot create anonymous logging workspace");
        exerciseSaturation();
        exerciseFile(scratch);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
