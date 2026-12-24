// Read-only, synthetic Qt events on the existing real prototype. This is not
// an installed app, original-site login, Explorer action, or real-user launch.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include "startup_perf_fixture.hpp"
#include "prototype_window.hpp"
#include <QAbstractItemView>
#include <QApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QEventLoop>
#include <QHash>
#include <QJsonArray>
#include <QPaintEvent>
#include <QRegion>
#include <QStandardItemModel>
#include <QStyledItemDelegate>
#include <QStyleOptionViewItem>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QItemSelectionModel>
#include <QList>
#include <QPoint>
#include <QListView>
#include <QPointer>
#include <QSet>
#include <QSettings>
#include <QTableView>
#include <QTimer>
#include <QTest>
#include <QStringList>
#include <windows.h>
#include <psapi.h>
#include <winsqlite/winsqlite3.h>
#include <algorithm>
#include <filesystem>
#include <functional>
#include <memory>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <utility>

namespace {
using namespace workbox::startup_perf;

namespace fs = std::filesystem;
constexpr qint64 maxDbBytes = 64LL * 1024 * 1024;

bool plainLocal(const QString& path, bool directory)
{
    // All paths are in a caller-created, unique anonymous directory. No UNC,
    // alternate streams, junctions/symlinks/reparse components, or wildcard.
    const auto clean = QDir::fromNativeSeparators(path);
    if (clean.size()<3 || !clean.at(0).isLetter() || clean.at(1)!=u':' ||
        clean.at(2)!=u'/' || clean.mid(2).contains(u':') || clean.contains(u'*') ||
        clean.contains(u'?') || clean.contains(QChar::Null) || QDir::cleanPath(clean)!=clean)
        return false;
    const auto fp = fs::path(clean.toStdWString());
    const auto volume = fp.root_path();
    if (GetDriveTypeW(volume.c_str()) != DRIVE_FIXED) return false;
    wchar_t type[64]{};
    if (!GetVolumeInformationW(volume.c_str(), nullptr, 0, nullptr, nullptr, nullptr, type, 64) ||
            QString::fromWCharArray(type).compare(QStringLiteral("NTFS"), Qt::CaseInsensitive)!=0)
        return false;
    for (auto current = fp;; current = current.parent_path()) {
        if (current.empty()) return false;
        const DWORD attributes = GetFileAttributesW(current.c_str());
        if (attributes == INVALID_FILE_ATTRIBUTES || (attributes & FILE_ATTRIBUTE_REPARSE_POINT)) return false;
        const bool expectedDirectory = current != fp || directory;
        if (((attributes & FILE_ATTRIBUTE_DIRECTORY)!=0) != expectedDirectory) return false;
        if (current == current.root_path()) break;
    }
    return true;
}

struct Fixture {
    QString db;
    QString settings;
    int rows;
    QString digest;
};

bool hexDigest(const QString& value)
{
    if (value.size()!=64) return false;
    for (const auto c : value)
        if (!((c>=u'0'&&c<=u'9')||(c>=u'a'&&c<=u'f'))) return false;
    return true;
}

std::optional<Fixture> fixture(const QString& root)
{
    if (!plainLocal(root, true) ||
        !QFileInfo(root).fileName().startsWith(QStringLiteral("workbox-startup-perf-"))) return {};
    const auto db = QDir(root).filePath(QStringLiteral("fixture.sqlite"));
    const auto marker = QDir(root).filePath(QStringLiteral("fixture.json"));
    const auto settings = QDir(root).filePath(QStringLiteral("settings"));
    if (!plainLocal(db,false) || !plainLocal(marker,false) || !plainLocal(settings,true)) return {};
    if (!QDir(settings).entryList(QDir::AllEntries|QDir::Hidden|QDir::System|QDir::NoDotAndDotDot).empty())
        return {};
    for (const auto suffix : {QStringLiteral("-wal"),QStringLiteral("-shm"),QStringLiteral("-journal")}) {
        const auto info=QFileInfo(db+suffix);
        if (info.exists() || info.isSymLink()) return {};
    }
    QFile meta(marker);
    if (!meta.open(QIODevice::ReadOnly) || meta.size()<=0 || meta.size()>2048) return {};
    QJsonParseError error{};
    const auto document = QJsonDocument::fromJson(meta.readAll(), &error);
    if (error.error!=QJsonParseError::NoError || !document.isObject()) return {};
    const auto object = document.object();
    if (object.keys()!=QStringList{QStringLiteral("db_sha256"),QStringLiteral("fixture_kind"),
        QStringLiteral("logical_sha256"),QStringLiteral("rows"),QStringLiteral("schema")}) return {};
    if (object.value(QStringLiteral("schema")).toInt(-1)!=1 ||
        object.value(QStringLiteral("fixture_kind")).toString()!=QStringLiteral("anonymous-startup-perf-v1")) return {};
    const int rows=object.value(QStringLiteral("rows")).toInt(-1);
    if (rows!=100 && rows!=700 && rows!=5000 && rows!=20000) return {};
    const auto expected=object.value(QStringLiteral("db_sha256")).toString();
    if (!hexDigest(expected) || !hexDigest(object.value(QStringLiteral("logical_sha256")).toString())) return {};
    QFile file(db);
    if (!file.open(QIODevice::ReadOnly) || file.size()<=0 || file.size()>maxDbBytes) return {};
    QCryptographicHash hash(QCryptographicHash::Sha256);
    // This intentionally reads fixture bytes BEFORE DB opening, timing the
    // preflight separately. Neither group claims a cold OS disk cache.
    if (!hash.addData(&file) || QString::fromLatin1(hash.result().toHex()) != expected) return {};
    file.close();
    return Fixture{db,settings,rows,expected};
}

void emitRecord(const QJsonObject& obj)
{
    const auto bytes=QJsonDocument(obj).toJson(QJsonDocument::Compact);
    std::cout.write(bytes.constData(),bytes.size());
    std::cout << '\n' << std::flush;
}

QJsonObject memory()
{
    PROCESS_MEMORY_COUNTERS_EX counters{};
    counters.cb=sizeof(counters);
    if (!GetProcessMemoryInfo(GetCurrentProcess(),
            reinterpret_cast<PROCESS_MEMORY_COUNTERS*>(&counters), sizeof(counters)))
        throw std::runtime_error("memory counters unavailable");
    // Whole current process, not heap and not Python/WebEngine process tree.
    return {{QStringLiteral("working_set_bytes"),static_cast<qint64>(counters.WorkingSetSize)},
            {QStringLiteral("peak_working_set_bytes"),static_cast<qint64>(counters.PeakWorkingSetSize)},
            {QStringLiteral("private_commit_bytes"),static_cast<qint64>(counters.PrivateUsage)}};
}

struct Hit {
    QPointer<QAbstractItemView> view;
    QPoint point;
    qint64 id;
};

// Evidence comes from completed delegate paint INSIDE this view's real
// paintEvent, not from dispatch, sizeHint, indexAt, or deferred list layout.
class PaintEvidence final : public PaintObserver {
public:
    explicit PaintEvidence(const QList<QAbstractItemView*>& views) {
        if (paintObserver) throw std::runtime_error("nested paint evidence");
        for (auto* view : views) states_.insert(view,State{});
        paintObserver=this;
    }
    ~PaintEvidence() override { paintObserver=nullptr; }
    std::function<void()> changed;
    int passes() const { return passes_; }
    void begin(QAbstractItemView* view,const QRegion& region) override {
        auto it=states_.find(view);
        if (it==states_.end()) return;
        it->active=true;
        it->region=region;
        it->rows.clear();
        ++passes_;
        mark(Event::paintDispatched);
    }
    void row(QAbstractItemView* view,const QStyleOptionViewItem& option,const QModelIndex& index) override {
        auto it=states_.find(view);
        if (it==states_.end() || !it->active || !view->isVisible() ||
            !index.isValid() || index.model()!=view->model() || !(index.flags()&Qt::ItemIsSelectable))
            return;
        const auto rect=option.rect.intersected(view->viewport()->rect());
        if (rect.isEmpty() || !it->region.intersects(rect)) return;
        bool ok=false;
        const auto id=index.data(projectIdRole).toLongLong(&ok);
        if (ok && id>0) it->rows.insert(id);
    }
    void end(QAbstractItemView* view) override {
        auto it=states_.find(view);
        if (it==states_.end() || !it->active) return;
        it->active=false;
        if (!it->rows.empty()) mark(Event::rowPaintCompleted);
        if (changed) changed(); // caller queues, never queries during painting
    }
    std::optional<Hit> hit(QAbstractItemView* view) const {
        const auto it=states_.constFind(view);
        if (it==states_.cend() || it->active || it->rows.empty() || !view->isVisible() || !view->model()) return {};
        const auto completedRows=it->rows;
        const auto rect=view->viewport()->rect();
        const int x=std::min(12,rect.width()/2);
        for (int y=2;y<rect.height();y+=2) {
            const QPoint point{x,y};
            const auto index=view->indexAt(point);
            if (!index.isValid() || !(index.flags()&Qt::ItemIsSelectable) ||
                    !view->visualRect(index).contains(point)) continue;
            bool ok=false;
            const auto id=index.data(projectIdRole).toLongLong(&ok);
            // A query may realize more Batched list geometry but CANNOT
            // manufacture a completed row in this paint pass.
            if (ok && id>0 && completedRows.contains(id)) return Hit{view,point,id};
        }
        return {};
    }
private:
    struct State { bool active=false; QRegion region; QSet<qint64> rows; };
    QHash<QAbstractItemView*,State> states_;
    int passes_=0;
};

// Same evidence hooks exercised against a genuine, initially empty batched
// QListView: layout alone must not transform an empty paint into a frame.
class EvidenceListView final : public QListView {
public:
    using QListView::QListView;
protected:
    void paintEvent(QPaintEvent* event) override {
        beginViewportPaint(this,event->region());
        QListView::paintEvent(event);
        endViewportPaint(this);
    }
};
class EvidenceDelegate final : public QStyledItemDelegate {
public:
    using QStyledItemDelegate::QStyledItemDelegate;
    void paint(QPainter* painter,const QStyleOptionViewItem& option,const QModelIndex& index) const override {
        QStyledItemDelegate::paint(painter,option,index);
        completedRowPaint(qobject_cast<QAbstractItemView*>(parent()),option,index);
    }
};
bool paintContract()
{
    EvidenceListView view;
    QStandardItemModel model;
    view.setModel(&model);
    view.setItemDelegate(new EvidenceDelegate(&view));
    view.setLayoutMode(QListView::Batched);
    view.resize(320,200);
    PaintEvidence evidence({&view});
    view.show();
    const auto waitFor=[&](auto condition) {
        QElapsedTimer timer;timer.start();
        while (!condition() && timer.elapsed()<2000) {
            QApplication::processEvents(QEventLoop::AllEvents);
            QTest::qWait(10);
        }
        return condition();
    };
    if (!waitFor([&]{return evidence.passes()>0;}) || evidence.hit(&view)) return false;
    view.setUpdatesEnabled(false);
    auto* item=new QStandardItem(QStringLiteral("P0-paint-contract-only"));
    item->setData(1,projectIdRole);
    model.appendRow(item);
    view.doItemsLayout();
    const auto rect=view.visualRect(model.index(0,0));
    if (!rect.isValid() || !view.indexAt(rect.center()).isValid() || evidence.hit(&view)) return false;
    const int oldPasses=evidence.passes();
    view.setUpdatesEnabled(true);
    view.viewport()->repaint();
    return waitFor([&]{const auto hit=evidence.hit(&view);return evidence.passes()>oldPasses && hit && hit->id==1;});
}

QJsonArray counts(const std::array<int,4>& values) {
    QJsonArray result;for (const int value:values) result.append(value);return result;
}
// Full model parity AFTER frame and input markers. No geometry/scroll/lookups
// on the timed path. This is the fixture's IDs/status, not actual file I/O.
QJsonObject projectCoverage(QTableView* table,const QList<QAbstractItemView*>& views,int rows,bool board)
{
    std::array<int,4> statuses{};
    const auto* model=table->model();
    if (!model || model->rowCount()!=rows) throw std::runtime_error("table count");
    QSet<qint64> ids;
    for (int row=0;row<model->rowCount();++row) {
        const auto index=model->index(row,0);
        bool idOk=false,statusOk=false;
        const auto id=index.data(projectIdRole).toLongLong(&idOk);
        const int status=index.data(projectStatusRole).toInt(&statusOk);
        if (!index.isValid() || !(index.flags()&Qt::ItemIsSelectable) || !idOk || id<1 || id>rows ||
                ids.contains(id) || !statusOk || status<0 || status>3 || status!=(id-1)%4)
            throw std::runtime_error("table identity/status");
        ids.insert(id);++statuses[status];
    }
    if (ids.size()!=rows) throw std::runtime_error("table coverage");
    QJsonObject result{{QStringLiteral("table_ids"),rows},
        {QStringLiteral("status_counts"),counts(statuses)},
        {QStringLiteral("board_ids"),QJsonValue(QJsonValue::Null)},
        {QStringLiteral("lane_counts"),QJsonValue(QJsonValue::Null)}};
    if (!board) return result;
    QSet<qint64> boardIds;
    std::array<int,3> lanes{};
    for (int lane=0;lane<3;++lane) {
        const auto* laneModel=views.at(lane)->model();
        if (!laneModel) throw std::runtime_error("missing lane model");
        for (int row=0;row<laneModel->rowCount();++row) {
            const auto index=laneModel->index(row,0);
            bool ok=false,statusOk=false;
            const auto id=index.data(projectIdRole).toLongLong(&ok);
            if (!(index.flags()&Qt::ItemIsSelectable)) {
                if (ok && id>0) throw std::runtime_error("project hidden as header");
                continue;
            }
            const int status=index.data(projectStatusRole).toInt(&statusOk);
            if (!index.isValid() || !ok || !ids.contains(id) || boardIds.contains(id) ||
                    !statusOk || status!=(id-1)%4 || (status<2?0:status-1)!=lane)
                throw std::runtime_error("lane identity/status");
            boardIds.insert(id);++lanes[lane];
        }
    }
    if (boardIds!=ids || lanes[0]!=statuses[0]+statuses[1] || lanes[1]!=statuses[2] || lanes[2]!=statuses[3])
        throw std::runtime_error("board coverage");
    result.insert(QStringLiteral("board_ids"),rows);
    result.insert(QStringLiteral("lane_counts"),QJsonArray{lanes[0],lanes[1],lanes[2]});
    return result;
}

// Report actual loaded Qt6 DLLs, offscreen plugin and system SQLite path.
// No assertion of full Windows dependency closure or hostile loader proof.
QJsonObject runtimePaths()
{
    HMODULE modules[1024]{};
    DWORD bytes=0;
    if (!EnumProcessModules(GetCurrentProcess(),modules,sizeof(modules),&bytes) ||
            bytes==0 || bytes>sizeof(modules) || bytes%sizeof(HMODULE)!=0)
        throw std::runtime_error("runtime modules unavailable");
    QJsonObject result;
    for (DWORD i=0;i<bytes/sizeof(HMODULE);++i) {
        wchar_t name[32768]{};
        const DWORD length=GetModuleFileNameW(modules[i],name,32768);
        if (!length || length>=32768) throw std::runtime_error("module path unavailable");
        const auto path=QDir::fromNativeSeparators(QString::fromWCharArray(name,static_cast<int>(length)));
        const auto key=QFileInfo(path).fileName().toLower();
        if (!(key.startsWith(QStringLiteral("qt6")) && key.endsWith(QStringLiteral(".dll"))) &&
                key!=QStringLiteral("qoffscreen.dll") && key!=QStringLiteral("winsqlite3.dll")) continue;
        if (result.contains(key)) throw std::runtime_error("duplicate runtime module basename");
        result.insert(key,path);
    }
    for (const auto& required:{QStringLiteral("qt6core.dll"),QStringLiteral("qt6gui.dll"),
            QStringLiteral("qt6widgets.dll"),QStringLiteral("qt6test.dll"),
            QStringLiteral("qoffscreen.dll"),QStringLiteral("winsqlite3.dll")})
        if (!result.contains(required)) throw std::runtime_error("required module absent");
    return result;
}

class Probe final : public QObject {
public:
    Probe(QApplication& app, QWidget& window, int rows, QString mode, QString digest)
        : app_(app), rows_(rows), mode_(std::move(mode)), digest_(std::move(digest))
    {
        table_=window.findChild<QTableView*>(QStringLiteral("startupPerfProjectTable"));
        details_=window.findChild<QLabel*>(QStringLiteral("startupPerfDetails"));
        if (!table_ || !details_) throw std::runtime_error("fixture widgets missing");
        if (mode_==QStringLiteral("board")) {
            const auto lanes=window.findChildren<QListView*>(QStringLiteral("startupPerfLane"));
            if (lanes.size()!=3) throw std::runtime_error("fixture lanes missing");
            for (int i=0;i<3;++i) {
                QListView* found=nullptr;
                for (auto* lane:lanes) {
                    bool ok=false;
                    const int kind=lane->property("startupPerfLaneKind").toInt(&ok);
                    if (ok && kind==i) {if (found) throw std::runtime_error("duplicate lane kind");found=lane;}
                }
                if (!found) throw std::runtime_error("missing lane kind");
                views_.append(found);
            }
        } else views_.append(table_);
        evidence_=std::make_unique<PaintEvidence>(views_);
        evidence_->changed=[this]{enqueueCheck();};
        QTimer::singleShot(30000,this,[this]{fail("timeout");});
    }
private:
    void fail(const char* reason)
    {
        if (done_) return;
        std::cerr << "fixture rejected: " << reason << '\n' << std::flush;
        done_=true;
        app_.exit(4);
    }
    void enqueueCheck()
    {
        if (queued_ || frame_) return;
        queued_=true;
        QTimer::singleShot(0,this,[this]{queued_=false;checkFrame();});
    }
    void checkFrame()
    {
        if (done_ || frame_) return;
        if (!table_->model() || table_->model()->rowCount()!=rows_) {fail("visible-count");return;}
        std::optional<Hit> target;
        QJsonArray paintedIds;
        for (auto* view : views_) {
            const auto hit=evidence_->hit(view);
            if (!hit) return; // empty paint or layout alone never satisfies this
            if (!target) target=hit;
            paintedIds.append(QJsonValue(hit->id));
        }
        if (!target) return;
        frame_=true;
        paintedIds_=paintedIds;
        mark(Event::frameReady);
        try {
            emitRecord({{QStringLiteral("kind"),QStringLiteral("frame")},{QStringLiteral("schema"),2},
                        {QStringLiteral("rows"),rows_},{QStringLiteral("mode"),mode_},
                        {QStringLiteral("completed_paint_ids"),paintedIds_},
                        {QStringLiteral("child_ns"),recorder.values[static_cast<std::size_t>(Event::frameReady)]}});
            // The modes naturally expose different IDs/gestures at larger
            // scales; these are independent profiles, never paired deltas.
            QTimer::singleShot(0,this,[this, hit=*target]{
                if (done_ || !hit.view) {fail("lost-target");return;}
                const auto current=hit.view->indexAt(hit.point);
                if (!current.isValid() || current.data(projectIdRole).toLongLong()!=hit.id) {fail("changed-target");return;}
                mark(Event::inputDispatch);
                if (mode_==QStringLiteral("board"))
                    QTest::mouseDClick(hit.view->viewport(),Qt::LeftButton,Qt::NoModifier,hit.point,0);
                else QTest::mouseClick(hit.view->viewport(),Qt::LeftButton,Qt::NoModifier,hit.point,0);
                QTimer::singleShot(0,this,[this,id=hit.id]{verify(id);});
            });
        } catch (...) {fail("frame-marker");}
    }
    void verify(qint64 id)
    {
        if (done_) return;
        const auto model=table_->selectionModel();
        if (!model) {fail("selection-model");return;}
        const auto selected=model->selectedRows();
        if (selected.size()!=1 || selected.front().data(projectIdRole).toLongLong()!=id) {fail("selection-id");return;}
        const auto expected=selected.front().data(Qt::DisplayRole).toString();
        if (expected.isEmpty() || !details_->isVisible() || !details_->text().startsWith(expected+u'\n')) {fail("detail-readback");return;}
        mark(Event::inputVerified);
        try {
            // Emit the second timing marker BEFORE the untimed whole-model
            // integrity scan and module enumeration. Sample peak/WS before it.
            const auto mem=memory();
            emitRecord({{QStringLiteral("kind"),QStringLiteral("interaction")},{QStringLiteral("schema"),2},
                {QStringLiteral("rows"),rows_},{QStringLiteral("mode"),mode_},
                {QStringLiteral("selected_id"),id},
                {QStringLiteral("child_ns"),recorder.values[static_cast<std::size_t>(Event::inputVerified)]}});
            const auto coverage=projectCoverage(table_,views_,rows_,mode_==QStringLiteral("board"));
            const auto loaded=runtimePaths();
            emitRecord({{QStringLiteral("kind"),QStringLiteral("result")},{QStringLiteral("schema"),2},
                {QStringLiteral("rows"),rows_},{QStringLiteral("mode"),mode_},
                {QStringLiteral("db_sha256"),digest_},{QStringLiteral("selected_id"),id},
                {QStringLiteral("completed_paint_ids"),paintedIds_},
                {QStringLiteral("gesture"),mode_==QStringLiteral("board")?QStringLiteral("qt-double-click"):QStringLiteral("qt-click")},
                {QStringLiteral("qt_version"),QString::fromLatin1(qVersion())},
                {QStringLiteral("sqlite_version"),QString::fromLatin1(sqlite3_libversion())},
                {QStringLiteral("events_ns"),recorder.toJson()},{QStringLiteral("memory"),mem},
                {QStringLiteral("projection"),coverage},{QStringLiteral("runtime_paths"),loaded}});
            done_=true;
            app_.exit(0);
        } catch (...) {fail("projection-or-runtime");}
    }
    QApplication& app_;
    QTableView* table_{};
    QLabel* details_{};
    QList<QAbstractItemView*> views_;
    std::unique_ptr<PaintEvidence> evidence_;
    QJsonArray paintedIds_;
    int rows_;
    QString mode_,digest_;
    bool queued_=false,frame_=false,done_=false;
};
}

int main(int argc,char** argv)
{
    recorder.start();
    if (qEnvironmentVariable("QT_QPA_PLATFORM")!=QStringLiteral("offscreen")) return 2;
    QApplication app(argc,argv);
    mark(Event::qtReady);
    app.setApplicationName(QStringLiteral("WorkBoxStartupPerfFixture"));
    app.setOrganizationName(QStringLiteral("WorkBoxStartupPerfFixture"));
    const auto args=app.arguments();
    if (args.size()==2 && args[1]==QStringLiteral("--paint-contract-only")) {
        try {
            if (!paintContract()) {std::cerr << "paint-contract failed\n";return 6;}
            emitRecord({{QStringLiteral("kind"),QStringLiteral("paint-contract")},
                {QStringLiteral("schema"),2},
                {QStringLiteral("empty_paint_rejected"),true},{QStringLiteral("layout_only_rejected"),true},
                {QStringLiteral("completed_visible_row"),1},
                {QStringLiteral("qt_version"),QString::fromLatin1(qVersion())},
                {QStringLiteral("sqlite_version"),QString::fromLatin1(sqlite3_libversion())},
                {QStringLiteral("runtime_paths"),runtimePaths()}});
            return 0;
        } catch (...) {std::cerr << "paint-contract runtime proof failed\n";return 6;}
    }
    if (args.size()!=3 || (args[2]!=QStringLiteral("list")&&args[2]!=QStringLiteral("board")))
        return 2;
    mark(Event::preflightStart);
    const auto verified=fixture(QDir::fromNativeSeparators(args[1]));
    if (!verified) return 3;
    QSettings::setDefaultFormat(QSettings::IniFormat);
    QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,verified->settings);
    QSettings::setPath(QSettings::IniFormat,QSettings::SystemScope,verified->settings);
    mark(Event::preflightDone);
    try {
        using namespace workbox::prototype;
        const auto window=createPrototypeWindow(fs::path(verified->db.toStdWString()),
            args[2]==QStringLiteral("board")?PrototypeLayout::boardFirst:PrototypeLayout::projectList);
        mark(Event::windowBuilt);
        // Match the same viewport extent between both native views; probe is
        // an offscreen Qt run, not an OS compositor or user-interaction timing.
        window->resize(1200,780);
        Probe probe(app,*window,verified->rows,args[2],verified->digest);
        mark(Event::showRequested);
        window->show();
        return app.exec();
    } catch (...) { std::cerr << "fixture construction rejected\n";return 5; }
}
