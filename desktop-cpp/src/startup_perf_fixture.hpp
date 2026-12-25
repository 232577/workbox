#pragma once
// Opt-in anonymous executable only. The ordinary targets never define this.
#ifndef WORKBOX_CPP_STARTUP_PERF_FIXTURE
#error startup_perf_fixture.hpp is not an application header
#endif
#include <QElapsedTimer>
#include <QJsonObject>
#include <QJsonValue>
#include <QString>
#include <array>
#include <cstddef>

class QAbstractItemView;
class QRegion;
class QStyleOptionViewItem;
class QModelIndex;

namespace workbox::startup_perf {
enum class Event : std::size_t {
    mainEntered, qtReady, preflightStart, preflightDone, sourceOpenStart,
    sourceOpenDone, backupDone, databaseReady, widgetBegin, queryBegin,
    queryDone, renderBegin, renderDone, boardBegin, boardDone, windowBuilt,
    showRequested, paintDispatched, rowPaintCompleted, frameReady, inputDispatch, inputVerified, count
};
inline constexpr auto count = static_cast<std::size_t>(Event::count);
inline constexpr std::array<const char*, count> names{
    "main_entered", "qt_ready", "preflight_start", "preflight_done", "source_open_start",
    "source_open_done", "backup_done", "database_ready", "widget_begin", "query_begin",
    "query_done", "render_begin", "render_done", "board_begin", "board_done", "window_built",
    "show_requested", "paint_dispatched", "row_paint_completed", "frame_ready", "input_dispatch", "input_verified"
};
// The existing synchronous constructor and first widget event loop run on this
// one fixture GUI thread. Never read or mutate this recorder on a worker thread.
struct Recorder {
    QElapsedTimer elapsed;
    std::array<qint64, count> values{};
    Recorder() { values.fill(-1); }
    void start() {
        elapsed.start();
        values.fill(-1);
        values[static_cast<std::size_t>(Event::mainEntered)] = 0;
    }
    void mark(Event event) {
        auto& value = values.at(static_cast<std::size_t>(event));
        if (value == -1 && elapsed.isValid()) value = elapsed.nsecsElapsed();
    }
    QJsonObject toJson() const {
        QJsonObject result;
        for (std::size_t i=0;i<count;++i) {
            // A realistic bounded duration remains below exact JSON integer limit.
            result.insert(QString::fromLatin1(names[i]), values[i] < 0 ?
                QJsonValue(QJsonValue::Null) : QJsonValue(values[i]));
        }
        return result;
    }
};
inline Recorder recorder;
inline void mark(Event event) { recorder.mark(event); }
// Fixture-specific model data roles, not a production identity API.
inline constexpr int projectIdRole = 0x0100 + 230;
inline constexpr int projectStatusRole = projectIdRole + 1;
// Only the opted-in view paintEvent and completed delegate paint call these.
// The evidence sink cannot be reached by model/index/layout queries alone.
class PaintObserver {
public:
    virtual ~PaintObserver() = default;
    virtual void begin(QAbstractItemView*, const QRegion&) = 0;
    virtual void row(QAbstractItemView*, const QStyleOptionViewItem&, const QModelIndex&) = 0;
    virtual void end(QAbstractItemView*) = 0;
};
inline PaintObserver* paintObserver = nullptr;
inline void beginViewportPaint(QAbstractItemView* view, const QRegion& region) {
    if (paintObserver) paintObserver->begin(view, region);
}
inline void completedRowPaint(QAbstractItemView* view, const QStyleOptionViewItem& option,
                              const QModelIndex& index) {
    if (paintObserver) paintObserver->row(view, option, index);
}
inline void endViewportPaint(QAbstractItemView* view) {
    if (paintObserver) paintObserver->end(view);
}
} // namespace workbox::startup_perf
