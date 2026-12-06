// Real Qt Widgets prototype with an isolated anonymous fixture; no product logging.
#include "diagnostic_log_event.hpp"
#include "prototype_window.hpp"

#include <QApplication>
#include <QDir>
#include <QFile>
#include <QLabel>
#include <QSettings>
#include <QSlider>
#include <QTableView>
#include <QTemporaryDir>
#include <QTest>

#include <spdlog/async.h>
#include <spdlog/sinks/callback_sink.h>
#include <spdlog/sinks/rotating_file_sink.h>
#include <spdlog/version.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <future>
#include <iostream>
#include <stdexcept>

static_assert(SPDLOG_VERSION == SPDLOG_TO_VERSION(1, 17, 0));

namespace {
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using workbox::diagnostics_trial::Event;
constexpr std::size_t sampleCount = 48;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

template <class T>
T& control(QWidget& window, const QString& name) {
    for (auto* element : window.findChildren<T*>())
        if (element->accessibleName() == name) return *element;
    throw std::runtime_error("Missing prototype control");
}

qint64 micros(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - start).count();
}

auto nativePath(const QString& path) {
#ifdef _WIN32
    return path.toStdWString();
#else
    return path.toStdString();
#endif
}

auto logPath(const QString& path) {
#ifdef SPDLOG_WCHAR_FILENAMES
    return path.toStdWString();
#else
    return path.toStdString();
#endif
}

qint64 completePairs(const QString& path) {
    QFile file(path);
    check(file.open(QIODevice::ReadOnly), "Normal logging output is unreadable");
    std::array<unsigned, sampleCount> masks{};
    while (!file.atEnd()) {
        const auto row = QJsonDocument::fromJson(file.readLine()).object();
        const auto id = row.value("operation").toInt(-1);
        check(row.size() == 5 && id >= 0 && id < static_cast<int>(sampleCount) &&
              row.value("elapsed_us").toInteger(-1) >= 0, "Unexpected diagnostic fields");
        const auto name = row.value("event").toString();
        const unsigned flag = name == "font.release.handler" ? 1U : name == "font.release.paint" ? 2U : 0U;
        const auto index = static_cast<std::size_t>(id);
        check(flag && !(masks[index] & flag), "Diagnostic event was duplicated or not whitelisted");
        masks[index] |= flag;
    }
    return std::count(masks.begin(), masks.end(), 3U);
}

QJsonObject run(const QString& source, const QString& mode) {
    check(mode == "off" || mode == "normal" || mode == "saturated", "Unknown benchmark mode");
    QTemporaryDir scratch;
    check(scratch.isValid(), "Temporary profile could not be created");
    QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, scratch.path());
    auto window = workbox::prototype::createPrototypeWindow(std::filesystem::path(nativePath(source)));
    window->show();
    if (QGuiApplication::platformName() == "windows")
        check(QTest::qWaitForWindowExposed(window.get()), "Native window was not exposed");
    QApplication::processEvents();
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    auto& slider = control<QSlider>(*window, QStringLiteral("界面字号"));
    check(table.model()->rowCount() == 876, "Expected 876 anonymous projects");
    table.selectRow(19);

    const auto path = scratch.filePath("timing.jsonl");
    std::promise<void> entered, release;
    auto gate = release.get_future().share();
    auto reached = entered.get_future();
    std::shared_ptr<spdlog::details::thread_pool> pool;
    std::shared_ptr<spdlog::async_logger> log;
    if (mode != "off") {
        const bool saturated = mode == "saturated";
        // Open the file away from the widget callbacks and start measuring only after setup.
        auto setup = std::async(std::launch::async, [&]() -> spdlog::sink_ptr {
            if (!saturated)
                return std::make_shared<spdlog::sinks::rotating_file_sink_mt>(logPath(path), 65536, 2);
            return std::make_shared<spdlog::sinks::callback_sink_mt>([&, first = true](const auto&) mutable {
                if (first) {
                    first = false;
                    entered.set_value();
                    gate.wait_for(10s);
                }
            });
        });
        pool = std::make_shared<spdlog::details::thread_pool>(saturated ? 8 : 256, 1);
        log = std::make_shared<spdlog::async_logger>("window-fixture", setup.get(),
                  pool, spdlog::async_overflow_policy::discard_new);
        log->set_pattern("%v");
        if (saturated) {
            log->info("fixture disk gate");
            check(reached.wait_for(2s) == std::future_status::ready, "No conclusive blocked-sink state");
        }
    }

    const auto post = [&](Event event, int id, qint64 us) {
        if (!log) return;
        const auto data = workbox::diagnostics_trial::encode(event, id, us);
        log->info(spdlog::string_view_t(data.constData(), static_cast<std::size_t>(data.size())));
    };
    std::array<qint64, sampleCount> handlers{}, draws{};
    for (std::size_t sample = 0; sample < sampleCount; ++sample) {
        const auto i = static_cast<int>(sample);
        const int row = (i * 37 + 11) % 815;
        table.scrollTo(table.model()->index(row, 0), QAbstractItemView::PositionAtTop);
        QApplication::processEvents();
        slider.setSliderDown(true);
        slider.setValue(i % 2 == 0 ? 85 : 110);
        const auto start = Clock::now();
        slider.setSliderDown(false);
        handlers[sample] = micros(start);
        post(Event::fontReleaseHandler, i, handlers[sample]);
        QApplication::processEvents();
        check(!table.viewport()->grab().isNull(), "The visible viewport could not be rendered");
        draws[sample] = micros(start);
        post(Event::fontReleasePaint, i, draws[sample]);
        check(table.rowAt(0) == row && table.selectionModel()->selectedRows().size() == 1 &&
              table.selectionModel()->selectedRows().first().row() == 19, "The test changed the anchor or selection");
    }

    const auto dropped = pool ? static_cast<qint64>(pool->discard_counter()) : 0;
    if (mode == "saturated") {
        release.set_value();
        check(dropped == 2 * sampleCount - 8, "Saturation was not sustained for the whole sample");
    }
    if (mode == "normal") log->flush();
    window.reset();
    pool.reset();  // Drain and join only once the measured viewport has closed.
    log.reset();
    const auto pairs = mode == "normal" ? completePairs(path) : 0;
    if (mode == "normal") check(!dropped && pairs == sampleCount, "Normal mode lost a timing event");
    const auto percentiles = [](auto values) {
        std::sort(values.begin(), values.end());
        return QJsonObject{{"p50_us", values[23]}, {"p95_us", values[45]}};
    };
    return {{"mode", mode}, {"platform", QGuiApplication::platformName()}, {"handler", percentiles(handlers)},
            {"release_to_viewport", percentiles(draws)}, {"samples", static_cast<int>(sampleCount)},
            {"dropped", dropped}, {"local_trace_pairs", pairs}};
}
}

int main(int argc, char** argv) {
    QApplication app(argc, argv);
    try {
        check(app.arguments().size() == 3, "Expected fixture database and mode");
        const auto data = run(app.arguments()[1], app.arguments()[2]);
        std::cout << QJsonDocument(data).toJson(QJsonDocument::Compact).constData() << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
