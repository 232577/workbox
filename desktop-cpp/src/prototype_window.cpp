#include "prototype_window.hpp"
#ifdef WORKBOX_CPP_MATERIAL_CHECK_TRIAL
#include "material_check_dialog.hpp"
#include "material_check_trial.hpp"
#endif
#ifdef WORKBOX_CPP_XLSX_EXPORT_TRIAL
#include "project_table_export_dialog.hpp"
#endif
#include "delivery_history_dialog.hpp"

#include "project_store.hpp"
#include "project_board_projection.hpp"
#include "startup_settings_row.hpp"
#include "startup_preference.hpp"
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
#include "startup_perf_fixture.hpp"
#endif

#include <QAbstractListModel>
#include <QAbstractTableModel>
#include <QApplication>
#include <QCloseEvent>
#include <QClipboard>
#include <QComboBox>
#include <QCheckBox>
#include <QCoreApplication>
#include <QColor>
#include <QDateTime>
#include <QDateEdit>
#include <QDialog>
#include <QScopedValueRollback>
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
namespace workbox::prototype { bool anonymousWordBoardTestBreakReloadQuery() noexcept; }
#endif
#include <QDialogButtonBox>
#include <QFileDialog>
#include <QFormLayout>
#include <QFontMetrics>
#include <QFrame>
#include <QHeaderView>
#include <QHBoxLayout>
#include <QItemSelectionModel>
#include <QKeyEvent>
#include <QKeySequence>
#include <QLabel>
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
#include "fluent_workspace_bootstrap.hpp"
#include "components/basicinput/Button.h"
#include "components/basicinput/ComboBox.h"
#include "components/textfields/LineEdit.h"
#endif
#ifdef WORKBOX_CPP_USE_FLUENT_DATAGRID
#include "components/collections/DataGrid.h"
#include "components/scrolling/ScrollBar.h"
#include "design/Spacing.h"
#include <QProxyStyle>
#include <QStyleOptionSlider>
#endif
#include <QLineEdit>
#include <QList>
#include <QListView>
#include <QMessageBox>
#include <QMenu>
#include <QMetaObject>
#include <QMouseEvent>
#include <QPair>
#include <QPlainTextEdit>
#include <QPointer>
#include <QPaintEvent>
#include <QPainter>
#include <QPersistentModelIndex>
#include <QPushButton>
#include <QRegularExpression>
#include <QResizeEvent>
#include <QScrollBar>
#include <QSettings>
#include <QShortcut>
#include <QSignalBlocker>
#include <QSlider>
#include <QSplitter>
#include <QStackedWidget>
#include <QStyle>
#include <QStyleHints>
#include <QStyledItemDelegate>
#include <QStringList>
#include <QTableView>
#include <QThreadPool>
#include <QTimer>
#include <QTimeZone>
#include <QToolButton>
#include <QTreeWidget>
#include <QUrl>
#include <QVBoxLayout>
#include <QWidgetAction>

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <exception>
#include <functional>
#include <future>
#include <numeric>
#include <stdexcept>
#include <unordered_map>
#include <unordered_set>
#include <utility>

namespace {
#ifdef WORKBOX_CPP_USE_FLUENT_DATAGRID
// The upstream ScrollBar paints a rounded thumb inside a 1.5px inset,
// with a 16px minimum and no line buttons, but leaves press/drag handling to
// QScrollBar. Native Qt styles otherwise reserve line-button space and derive
// an unrelated slider rectangle (the visible top thumb cannot be grabbed).
// This object supplies only the corresponding Qt hit/slider geometry. The
// upstream widget still paints, animates, owns the range and receives all
// normal QScrollBar events. No vendor source or drawing routine is changed.
class DataGridScrollInteractionStyle final : public QProxyStyle {
    struct Geometry { QRect groove; QRect thumb; QRect before; QRect after; bool reverse{}; };
    static Geometry geometry(const QStyleOptionSlider& option)
    {
        const bool vertical=option.orientation==Qt::Vertical;
        const QRectF track=QRectF(option.rect).adjusted(1.5,1.5,-1.5,-1.5);
        const qreal length=vertical?track.height():track.width();
        if(length<=0.0) return {};
        const int begin=qRound(vertical?track.top():track.left());
        const int extent=qRound(length);
        if(extent<=0) return {};
        const qreal range=static_cast<qreal>(option.maximum)-option.minimum;
        const qreal page=std::max<qreal>(1.0,option.pageStep);
        const qreal thumb=std::clamp(range>0.0?length*page/(range+page):length,
                                    std::min<qreal>(16.0,length),length);
        const bool reverse=option.upsideDown!=(!vertical && option.direction==Qt::RightToLeft);
        qreal ratio=range>0.0?std::clamp((static_cast<qreal>(option.sliderPosition)-option.minimum)/range,0.0,1.0):0.0;
        if(reverse) ratio=1.0-ratio;
        const int thumbExtent=std::clamp(qRound(thumb),1,extent);
        const int offset=std::clamp(qRound((length-thumb)*ratio),0,extent-thumbExtent);
        const auto band=[&](int start,int size) {
            return vertical?QRect(option.rect.left(),start,option.rect.width(),size)
                           :QRect(start,option.rect.top(),size,option.rect.height());
        };
        Geometry result;
        result.groove=band(begin,extent);
        result.thumb=band(begin+offset,thumbExtent);
        const int outerBegin=vertical?option.rect.top():option.rect.left();
        const int outerEnd=vertical?option.rect.bottom():option.rect.right();
        const int thumbBegin=begin+offset;
        const int thumbEnd=thumbBegin+thumbExtent-1;
        result.before=band(outerBegin,std::max(0,thumbBegin-outerBegin));
        result.after=band(thumbEnd+1,std::max(0,outerEnd-thumbEnd));
        result.reverse=reverse;
        return result;
    }
    static const QStyleOptionSlider* overlayOption(ComplexControl control,const QStyleOptionComplex* option,
                                                   const QWidget* widget)
    {
        if(control!=CC_ScrollBar || !qobject_cast<const fluent::scrolling::ScrollBar*>(widget)) return nullptr;
        return qstyleoption_cast<const QStyleOptionSlider*>(option);
    }
public:
    QRect subControlRect(ComplexControl control,const QStyleOptionComplex* option,
                         SubControl sub,const QWidget* widget=nullptr) const override
    {
        const auto* slider=overlayOption(control,option,widget);
        if(!slider) return QProxyStyle::subControlRect(control,option,sub,widget);
        const auto g=geometry(*slider);
        switch(sub) {
        case SC_ScrollBarSlider: return g.thumb;
        case SC_ScrollBarGroove: return g.groove;
        case SC_ScrollBarSubPage: return g.reverse?g.after:g.before;
        case SC_ScrollBarAddPage: return g.reverse?g.before:g.after;
        case SC_ScrollBarSubLine: case SC_ScrollBarAddLine:
        case SC_ScrollBarFirst: case SC_ScrollBarLast: return {};
        default: return QProxyStyle::subControlRect(control,option,sub,widget);
        }
    }
    SubControl hitTestComplexControl(ComplexControl control,const QStyleOptionComplex* option,
                                     const QPoint& point,const QWidget* widget=nullptr) const override
    {
        const auto* slider=overlayOption(control,option,widget);
        if(!slider) return QProxyStyle::hitTestComplexControl(control,option,point,widget);
        const auto g=geometry(*slider);
        if(g.thumb.contains(point)) return SC_ScrollBarSlider;
        if(g.before.contains(point)) return g.reverse?SC_ScrollBarAddPage:SC_ScrollBarSubPage;
        if(g.after.contains(point)) return g.reverse?SC_ScrollBarSubPage:SC_ScrollBarAddPage;
        return SC_None;
    }
};
void installDataGridInteractionStyle(fluent::collections::DataGrid& grid)
{
    for(auto* bar:{grid.verticalFluentScrollBar(),grid.horizontalFluentScrollBar()}) {
        auto* interaction=new DataGridScrollInteractionStyle;
        interaction->setParent(bar);
        bar->setStyle(interaction);
    }
}
void reserveDataGridTextWidth(fluent::collections::DataGrid& grid)
{
    // Keep the existing column names, order and minimum content budgets. The
    // original upstream delegate additionally reserves Spacing::Medium on each
    // side. In particular, keep the ordinary batch text slot, and size dates
    // for a complete YYYY-MM-DD even at the existing maximum 110% font scale.
    const auto enlarged=[](QFont font) {
        if(font.pixelSize()>0) font.setPixelSize(qCeil(font.pixelSize()*1.10));
        else if(font.pointSizeF()>0) font.setPointSizeF(font.pointSizeF()*1.10);
        return font;
    };
    const QFontMetrics text(enlarged(grid.font()));
    const QFontMetrics header(enlarged(grid.horizontalHeader()->font()));
    const int padding=2*Spacing::Medium;
    const int nativeMargin=2*(grid.style()->pixelMetric(QStyle::PM_FocusFrameHMargin,nullptr,&grid)+1);
    int digit=0;
    for(const auto c:QStringLiteral("0123456789")) digit=std::max(digit,text.horizontalAdvance(c));
    const int dateWidth=8*digit+2*text.horizontalAdvance(QChar(u'-'))+padding+nativeMargin+1;
    grid.setColumnWidth(2,std::max(grid.columnWidth(2),128+padding));
    grid.setColumnWidth(3,std::max(grid.columnWidth(3),dateWidth));
    for(int column=1;column<grid.model()->columnCount();++column) {
        const int labelWidth=header.horizontalAdvance(grid.model()->headerData(column,Qt::Horizontal).toString())+padding+1;
        grid.setColumnWidth(column,std::max(grid.columnWidth(column),labelWidth));
    }
}
#endif
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
using WorkspaceComboBox = fluent::basicinput::ComboBox;
using WorkspaceActionButton = fluent::basicinput::Button;
#else
using WorkspaceComboBox = QComboBox;
using WorkspaceActionButton = QPushButton;
#endif

class ProjectDetailsDialog final : public QDialog {
public:
    using QDialog::QDialog;
    std::function<bool()> hasUnsavedChanges;

    void reject() override
    {
        if (hasUnsavedChanges && hasUnsavedChanges() &&
            QMessageBox::question(this, QStringLiteral("放弃未保存的修改"),
                QStringLiteral("备注或日期尚未保存，确定放弃这些修改？"),
                QMessageBox::Yes | QMessageBox::No, QMessageBox::No) != QMessageBox::Yes) return;
        QDialog::reject();
    }
};
using namespace workbox::prototype;

constexpr std::array statuses{Status::pending, Status::active, Status::ready, Status::delivered};
constexpr int editableStatusCount = 3;
constexpr int minFontScale = 85;
constexpr int maxFontScale = 110;
constexpr int defaultFontScale = 100;
constexpr auto fontScaleKey = "appearance/fontScale";
constexpr int urgencyCaptionRole = Qt::UserRole + 1;

QString projectAddedDay(QString timestamp)
{
    static const QRegularExpression format(QStringLiteral(
        R"(\A[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(Z|[+-][0-9]{2}:[0-9]{2})?\z)"));
    const auto match = format.match(timestamp);
    if (!match.hasMatch()) return QStringLiteral("日期未知");
    timestamp[10] = u'T';
    if (match.captured(1).isEmpty()) timestamp += u'Z';
    static const QTimeZone shanghai(QByteArrayLiteral("Asia/Shanghai"));
    const auto instant = QDateTime::fromString(timestamp, Qt::ISODateWithMs);
    return instant.isValid() && shanghai.isValid()
        ? instant.toTimeZone(shanghai).date().toString(Qt::ISODate)
        : QStringLiteral("日期未知");
}

std::string orderedSiteTimestamp(const QString& value)
{
    static const QRegularExpression format(QStringLiteral(
        R"(\A([0-9]{4}-[0-9]{2}-[0-9]{2})[T ]([0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]{1,6}))?(Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])\z)"));
    const auto match = format.match(value);
    if (!match.hasMatch()) return {};
    const auto date = QDate::fromString(match.captured(1), Qt::ISODate);
    const auto time = QTime::fromString(match.captured(2), QStringLiteral("HH:mm:ss"));
    const auto offset = match.captured(4);
    if (!date.isValid() || !time.isValid() ||
        offset == QStringLiteral("-00:00") || offset == QStringLiteral("-0000")) return {};
    const auto seconds = offset == QStringLiteral("Z") ? 0
        : (offset.startsWith(u'-') ? -1 : 1) * (offset.mid(1,2).toInt()*3600 + offset.right(2).toInt()*60);
    const auto utc = QDateTime(date, time, QTimeZone::UTC).addSecs(-seconds);
    if (!utc.isValid() || utc.date().year() < 1 || utc.date().year() > 9999) return {};
    return (utc.toString(QStringLiteral("yyyy-MM-ddTHH:mm:ss")) + u'.' +
            match.captured(3).leftJustified(6, u'0') + QStringLiteral("+00:00")).toStdString();
}

QFont scaledFont(QFont font, int percent)
{
    if (font.pointSizeF() > 0) {
        font.setPointSizeF(font.pointSizeF() * percent / 100.0);
    } else if (font.pixelSize() > 0) {
        font.setPixelSize(std::max(1, static_cast<int>(std::lround(font.pixelSize() * percent / 100.0))));
    }
    return font;
}

QString statusName(Status status)
{
    switch (status) {
    case Status::pending: return QStringLiteral("待开发");
    case Status::active: return QStringLiteral("开发中");
    case Status::ready: return QStringLiteral("待交付");
    case Status::delivered: return QStringLiteral("已交付");
    }
    return {};
}

QString syncStatusLabel(SyncState state, bool compact = false)
{
    switch (state) {
    case SyncState::pending: return compact ? QStringLiteral("待同步") : QStringLiteral("本机已保存，待在线确认");
    case SyncState::applied: return compact ? QStringLiteral("已同步") : QStringLiteral("在线已确认");
    case SyncState::review: return compact ? QStringLiteral("待核对") : QStringLiteral("在线未确认，待核对");
    case SyncState::absent: return {};
    }
    return {};
}

QString withSyncStatus(QString title, SyncState state)
{
    const auto label = syncStatusLabel(state, true);
    if (!label.isEmpty()) title += QStringLiteral(" · ") + label;
    return title;
}

QString decode(const std::string& value)
{
    return QString::fromUtf8(value.data(), static_cast<qsizetype>(value.size()));
}

QString boardUrgency(const Project& project)
{
    const auto source = decode(project.originalUrgency).trimmed();
    if (source.isEmpty()) return project.urgent ? QStringLiteral("加急") : QString();
    if (source == QStringLiteral("普通") || source == QStringLiteral("正常") ||
        source == QStringLiteral("一般") || source == QStringLiteral("默认")) return {};
    return source;
}

void showError(QWidget* owner, const QString& title, const std::exception& error)
{
    QMessageBox box(QMessageBox::Warning, title, QString::fromUtf8(error.what()), QMessageBox::Ok, owner);
    box.setTextFormat(Qt::PlainText);
    box.exec();
}


class ProjectModel final : public QAbstractTableModel {
public:
    using QAbstractTableModel::QAbstractTableModel;

    int rowCount(const QModelIndex& parent = {}) const override
    {
        return parent.isValid() ? 0 : static_cast<int>(projects_.size());
    }

    int columnCount(const QModelIndex& parent = {}) const override
    {
        return parent.isValid() ? 0 : 6;
    }

    QVariant headerData(int section, Qt::Orientation orientation, int role) const override
    {
        if (orientation != Qt::Horizontal || role != Qt::DisplayRole || section < 0 || section >= columnCount()) {
            return {};
        }
        const std::array headers{QStringLiteral("项目名称"), QStringLiteral("状态"),
                                 QStringLiteral("建项批次"), QStringLiteral("截止日期"), QStringLiteral("加急"),
                                 QStringLiteral("建项批次总数")};
        return headers[section];
    }

    QVariant data(const QModelIndex& index, int role) const override
    {
        const auto* project = projectAt(index.row());
        if (!project) {
            return {};
        }
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
        if (role == workbox::startup_perf::projectIdRole && index.column() == 0)
            return QVariant::fromValue(static_cast<qlonglong>(project->id));
        if (role == workbox::startup_perf::projectStatusRole && index.column() == 0)
            return static_cast<int>(project->status);
#endif
        if (role == Qt::ToolTipRole && index.column() == 0) {
            return QStringLiteral("<qt>%1</qt>").arg(decode(project->name).toHtmlEscaped());
        }
        if (role == Qt::ToolTipRole && index.column() == 1)
            return syncStatusLabel(project->collaboration);
        if (role == Qt::ToolTipRole && index.column() == 5) {
            return QStringLiteral("本地建项批次的全部未删除项目，包含归档项目；不受搜索或状态筛选影响。");
        }
        if (role != Qt::DisplayRole && (role != Qt::AccessibleTextRole || index.column() != 1)) {
            return {};
        }
        switch (index.column()) {
        case 0: return decode(project->name);
        case 1: return project->websiteCompleted ? QStringLiteral("网页已完成")
                                                : withSyncStatus(statusName(project->status), project->collaboration);
        case 2: return decode(project->batchName);
        case 3: return decode(project->dueDate);
        case 4: return project->urgent ? QStringLiteral("是") : QString();
        case 5: return QVariant::fromValue(static_cast<qlonglong>(project->intakeBatchTotal));
        default: return {};
        }
    }

    const Project* projectAt(int row) const
    {
        if (row < 0 || row >= rowCount()) {
            return nullptr;
        }
        return &projects_[row];
    }

    std::optional<std::int64_t> selectedReceipt() const { return selectedReceipt_; }

    const BoardProjection& boardProjection() const
    {
        // A list-only session need not build or retain any board row plan.
        if (!boardProjection_) boardProjection_.emplace(buildBoardProjection(rowCount(), selectedReceipt_,
            [this](int row) -> const Project& { return projects_[row]; }));
        return *boardProjection_;
    }

    void replace(std::vector<Project> projects, std::optional<std::int64_t> selectedReceipt)
    {
        beginResetModel();
        boardProjection_.reset();
        projects_ = std::move(projects);
        selectedReceipt_ = selectedReceipt;
        endResetModel();
    }

private:
    std::vector<Project> projects_;
    std::optional<std::int64_t> selectedReceipt_;
    mutable std::optional<BoardProjection> boardProjection_;
};

class ProjectLaneModel final : public QAbstractListModel {
public:
    ProjectLaneModel(ProjectModel& source, std::size_t lane, QObject* parent)
        : QAbstractListModel(parent), source_(source), lane_(lane)
    {
        connect(&source_, &QAbstractItemModel::modelReset, this, [this] { rebuild(); });
        rebuild();
    }

    int rowCount(const QModelIndex& parent = {}) const override
    {
        return parent.isValid() ? 0 : static_cast<int>(entries_.size());
    }

    int projectCount() const { return projectCount_; }

    QVariant data(const QModelIndex& index, int role) const override
    {
        if (!index.isValid() || index.row() < 0 || index.row() >= rowCount()) return {};
        const auto& entry = entries_[index.row()];
        if (entry.sourceRow < 0) {
            if (role == Qt::DisplayRole || role == Qt::AccessibleTextRole) return entry.title;
            if (role == Qt::ToolTipRole) return QStringLiteral("批次总数不随当前筛选变化。");
            return {};
        }
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
        if (role == workbox::startup_perf::projectIdRole)
            return QVariant::fromValue(static_cast<qlonglong>(entry.projectId));
        if (role == workbox::startup_perf::projectStatusRole)
            return source_.index(entry.sourceRow, 0).data(role);
#endif
        if (role == Qt::DisplayRole) return entry.title;
        if (role == urgencyCaptionRole) return entry.urgency;
        if (role == Qt::ToolTipRole || role == Qt::AccessibleTextRole) {
            auto caption = entry.title;
            if (!entry.urgency.isEmpty()) caption += QStringLiteral(" · ") + entry.urgency;
            return role == Qt::ToolTipRole ? QStringLiteral("<qt>%1</qt>").arg(caption.toHtmlEscaped()) : caption;
        }
        return {};
    }

    Qt::ItemFlags flags(const QModelIndex& index) const override
    {
        if (!index.isValid() || index.row() < 0 || index.row() >= rowCount()) return Qt::NoItemFlags;
        return entries_[index.row()].sourceRow < 0 ? Qt::ItemFlags(Qt::ItemIsEnabled)
                                                   : Qt::ItemFlags(Qt::ItemIsEnabled | Qt::ItemIsSelectable);
    }

    QModelIndex mapToSource(const QModelIndex& index) const
    {
        if (index.model() != this || index.row() < 0 || index.row() >= rowCount()) return {};
        const auto row = entries_[index.row()].sourceRow;
        return row < 0 ? QModelIndex() : source_.index(row, 0);
    }

    QModelIndex mapFromSource(const QModelIndex& index) const
    {
        if (index.model() != &source_ || index.row() < 0 ||
                static_cast<std::size_t>(index.row()) >= rowMapping_.size()) return {};
        const auto row = rowMapping_[index.row()];
        return row < 0 ? QModelIndex() : this->index(row, 0);
    }

private:
    struct Entry {
        int sourceRow;
        QString title;
        std::int64_t projectId{};
        std::string groupId;
        QString urgency{};

        bool sameIdentity(const Entry& other) const
        {
            return projectId == other.projectId && groupId == other.groupId;
        }
    };
    void applyEntries(std::vector<Entry> next, std::vector<int> mapping)
    {
        const auto oldSize = entries_.size();
        const auto newSize = next.size();
        const auto shared = std::min(oldSize, newSize);
        std::size_t front = 0, back = 0;
        while (front < shared && entries_[front].sameIdentity(next[front])) ++front;
        while (front + back < shared &&
                entries_[oldSize - 1 - back].sameIdentity(next[newSize - 1 - back])) ++back;
        const auto removed = oldSize - front - back;
        const auto inserted = newSize - front - back;
        if (removed && inserted) {
            beginResetModel();
            entries_ = std::move(next);
            rowMapping_ = std::move(mapping);
            endResetModel();
            return;
        }
        std::vector<int> changed;
        for (std::size_t i = 0; i < front; ++i) {
            if (entries_[i].title != next[i].title || entries_[i].urgency != next[i].urgency)
                changed.push_back(static_cast<int>(i));
        }
        for (std::size_t i = 0; i < back; ++i) {
            const auto oldRow = oldSize - back + i;
            const auto newRow = newSize - back + i;
            if (entries_[oldRow].title != next[newRow].title || entries_[oldRow].urgency != next[newRow].urgency)
                changed.push_back(static_cast<int>(newRow));
        }
        if (removed) beginRemoveRows({}, static_cast<int>(front), static_cast<int>(front + removed - 1));
        if (inserted) beginInsertRows({}, static_cast<int>(front), static_cast<int>(front + inserted - 1));
        entries_ = std::move(next);
        rowMapping_ = std::move(mapping);
        if (removed) endRemoveRows();
        if (inserted) endInsertRows();
        for (const auto row : changed) emit dataChanged(index(row, 0), index(row, 0),
            {Qt::DisplayRole, Qt::AccessibleTextRole, Qt::ToolTipRole, urgencyCaptionRole});
    }

    void rebuild()
    {
        const auto& plan = source_.boardProjection().lanes.at(lane_);
        std::vector<Entry> next;
        next.reserve(plan.rows.size());
        std::vector<int> mapping(source_.rowCount(), -1);
        projectCount_ = plan.projectCount;
        const auto selected = source_.selectedReceipt();
        for (const auto& ref : plan.rows) {
            const auto& p = *source_.projectAt(ref.sourceRow);
            if (!ref.header) {
                mapping[ref.sourceRow] = static_cast<int>(next.size());
                const auto title = decode(p.name);
                next.push_back({ref.sourceRow, p.websiteCompleted ? title + QStringLiteral("  ·  网页已完成")
                                       : withSyncStatus(title, p.collaboration), p.id, {}, boardUrgency(p)});
                continue;
            }
            const auto choice = boardGroup(p, selected);
            const auto site = choice.kind == BoardBatchSource::original;
            const auto* receipt = choice.receipt;
            const auto name = site
                ? QStringLiteral("%1（%2）").arg(decode(p.originalSiteBatch->label), decode(p.originalSiteBatch->id))
                : receipt ? decode(receipt->label) : decode(p.batchName);
            const auto total = site ? p.originalSiteBatch->total : receipt ? receipt->total : p.intakeBatchTotal;
            next.push_back({-1, choice.kind == BoardBatchSource::unassigned ? QStringLiteral("未分批")
                : name + QStringLiteral("  共 ") + QString::number(static_cast<qlonglong>(total))
                    + QStringLiteral(" 项"), 0, boardGroupIdentity(choice)});
        }
        applyEntries(std::move(next), std::move(mapping));
    }

    ProjectModel& source_;
    std::size_t lane_;
    std::vector<Entry> entries_;
    std::vector<int> rowMapping_;
    int projectCount_ = 0;
};

// The board uses Qt's existing virtualized list and selection. An explicit
// open gesture is independent of Qt style's single-click activation setting.
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
class StartupPerfTableView final : public QTableView {
protected:
    void paintEvent(QPaintEvent* event) override {
        workbox::startup_perf::beginViewportPaint(this,event->region());
        QTableView::paintEvent(event);
        workbox::startup_perf::endViewportPaint(this);
    }
};
class StartupPerfTableDelegate final : public QStyledItemDelegate {
public:
    using QStyledItemDelegate::QStyledItemDelegate;
    void paint(QPainter* painter,const QStyleOptionViewItem& option,const QModelIndex& index) const override {
        QStyledItemDelegate::paint(painter,option,index);
        workbox::startup_perf::completedRowPaint(qobject_cast<QAbstractItemView*>(parent()),option,index);
    }
};
#endif
class WorkspaceLaneView final : public QListView {
public:
    using QListView::QListView;
    struct InlineDelivery {
        std::int64_t project;
        QString title;
        QString caption;
        bool eligible;
    };
    std::function<void(const QModelIndex&)> openProject;
    std::function<void()> copySelection;
    std::function<void()> selectVisibleProjects;
    std::function<void(bool)> keyboardSelectionChanged;
    bool pointerPreservesOtherLanes() const { return pointerModifiers_.testFlag(Qt::ControlModifier); }
    std::function<std::optional<InlineDelivery>(const QModelIndex&)> deliveryState;
    std::function<void(std::int64_t)> deliver;

    int actionWidth() const
    {
        return std::max(54, QFontMetrics(font()).horizontalAdvance(QStringLiteral("交付中")) + 16);
    }

    void scheduleDeliveryControls()
    {
        if (!deliveryState || deliveryRefreshQueued_) return;
        deliveryRefreshQueued_ = true;
        QTimer::singleShot(0, this, [this] {
            deliveryRefreshQueued_ = false;
            refreshDeliveryControls();
        });
    }

protected:
    void paintEvent(QPaintEvent* event) override
    {
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
        workbox::startup_perf::beginViewportPaint(this,event->region());
#endif
        QListView::paintEvent(event);
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
        workbox::startup_perf::endViewportPaint(this);
#endif
        scheduleDeliveryControls();
    }
    void resizeEvent(QResizeEvent* event) override
    {
        QListView::resizeEvent(event);
        scheduleDeliveryControls();
    }
    void scrollContentsBy(int dx, int dy) override
    {
        QListView::scrollContentsBy(dx, dy);
        scheduleDeliveryControls();
    }
    void mousePressEvent(QMouseEvent* event) override
    {
        pointerModifiers_ = event->modifiers();
        QListView::mousePressEvent(event);
    }
    void mouseReleaseEvent(QMouseEvent* event) override
    {
        QListView::mouseReleaseEvent(event);
        pointerModifiers_ = Qt::NoModifier;
    }
    void mouseDoubleClickEvent(QMouseEvent* event) override
    {
        if (event->button() == Qt::LeftButton && event->modifiers() == Qt::NoModifier &&
            openItem(indexAt(event->position().toPoint()))) {
            event->accept();
            return;
        }
        QListView::mouseDoubleClickEvent(event);
    }
    void keyPressEvent(QKeyEvent* event) override
    {
        if (selectVisibleProjects && event->matches(QKeySequence::SelectAll)) {
            selectVisibleProjects();
            event->accept();
            return;
        }
        if (copySelection && event->matches(QKeySequence::Copy)) {
            copySelection();
            event->accept();
            return;
        }
        if ((event->key() == Qt::Key_Return || event->key() == Qt::Key_Enter) &&
            (event->modifiers() == Qt::NoModifier || event->modifiers() == Qt::KeypadModifier) &&
            openItem(currentIndex())) {
            event->accept();
            return;
        }
        // Qt remains responsible for focus, arrows, Shift range and Space
        // selection. Synchronize only a real native selection change.
        const auto before = selectionModel() ? selectionModel()->selection() : QItemSelection{};
        QListView::keyPressEvent(event);
        if (keyboardSelectionChanged && selectionModel() && before != selectionModel()->selection())
            keyboardSelectionChanged(event->modifiers().testFlag(Qt::ControlModifier));
    }
private:
    Qt::KeyboardModifiers pointerModifiers_{};
    void refreshDeliveryControls()
    {
        if (!isVisible() || !model()) return;
        std::unordered_set<std::int64_t> visible;
        const auto viewportRect = viewport()->rect();
        int y = 0;
        while (y < viewportRect.height()) {
            const auto index = indexAt(QPoint(4, y));
            if (!index.isValid()) {
                ++y;
                continue;
            }
            const auto rect = visualRect(index);
            y = std::max(y + 1, rect.bottom() + 1);
            if (!viewportRect.contains(rect.topLeft()) || rect.bottom() >= viewportRect.height()) continue;
            const auto state = deliveryState(index);
            if (!state) continue;
            visible.insert(state->project);
            auto [it, added] = deliveryButtons_.try_emplace(state->project, nullptr);
            if (added) {
                auto* button = new QPushButton(viewport());
                button->setObjectName(QStringLiteral("cardDeliveryAction"));
                button->setProperty("projectId", static_cast<qlonglong>(state->project));
                button->setFocusPolicy(Qt::StrongFocus);
                // A button never changes its project identity as other rows move.
                connect(button, &QPushButton::clicked, this, [this, project = state->project] {
                    if (deliver) deliver(project);
                });
                it->second = button;
            }
            auto* button = it->second;
            const auto width = actionWidth();
            const QRect geometry(rect.right() - width - 1, rect.top() + 2, width, rect.height() - 4);
            if (button->geometry() != geometry) button->setGeometry(geometry);
            if (button->text() != state->caption) button->setText(state->caption);
            const auto accessible = state->caption + QStringLiteral("：") + state->title;
            if (button->accessibleName() != accessible) button->setAccessibleName(accessible);
            if (button->isEnabled() != state->eligible) button->setEnabled(state->eligible);
            if (!button->isVisible()) button->show();
        }
        for (auto it = deliveryButtons_.begin(); it != deliveryButtons_.end();) {
            if (visible.contains(it->first)) { ++it; continue; }
            auto* button = it->second;
            if (button->hasFocus()) setFocus(Qt::OtherFocusReason);
            button->hide();
            button->setEnabled(false);
            button->deleteLater();
            it = deliveryButtons_.erase(it);
        }
    }

    bool openItem(const QModelIndex& index) const
    {
        if (!openProject || !index.isValid() || !(index.flags() & Qt::ItemIsSelectable)) return false;
        openProject(index);
        return true;
    }
    bool deliveryRefreshQueued_ = false;
    std::unordered_map<std::int64_t, QPushButton*> deliveryButtons_;
};

class WorkspaceLaneDelegate final : public QStyledItemDelegate {
public:
    using QStyledItemDelegate::QStyledItemDelegate;
    std::function<int(const QModelIndex&)> deliverySpace;
    void paint(QPainter* painter, const QStyleOptionViewItem& option, const QModelIndex& index) const override
    {
        auto content = option;
        if (deliverySpace) content.rect.setRight(content.rect.right() - deliverySpace(index));
        const auto urgency = index.data(urgencyCaptionRole).toString();
        if (urgency.isEmpty() || content.rect.width() < 32) {
            QStyledItemDelegate::paint(painter, content, index);
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
            workbox::startup_perf::completedRowPaint(qobject_cast<QAbstractItemView*>(parent()),content,index);
#endif
            return;
        }
        initStyleOption(&content, index);
        const auto* style = content.widget ? content.widget->style() : QApplication::style();
        const auto textRect = style->subElementRect(QStyle::SE_ItemViewItemText, &content, content.widget);
        QFont badgeFont = content.font;
        if (badgeFont.pointSizeF() > 0) badgeFont.setPointSizeF(badgeFont.pointSizeF() * 0.9);
        const QFontMetrics metrics(badgeFont, painter->device());
        const int height = std::min(content.rect.height() - 2, metrics.height() + 2);
        const int width = std::min(content.rect.width() * 2 / 3, metrics.horizontalAdvance(urgency) + 8);
        const QRect badge(content.rect.right() - width - 6, content.rect.center().y() - height / 2, width, height);
        content.text = content.fontMetrics.elidedText(content.text, content.textElideMode,
            std::max(0, badge.left() - textRect.left() - 8));
        style->drawControl(QStyle::CE_ItemViewItem, &content, painter, content.widget);
        const auto dark = QApplication::styleHints()->colorScheme() == Qt::ColorScheme::Dark;
        const bool critical = urgency == QStringLiteral("非常紧急");
        const bool high = urgency == QStringLiteral("比较紧急");
        const QColor background(critical ? (dark ? "#492E3B" : "#FCECF0") :
                                high ? (dark ? "#443525" : "#FFF2DE") : (dark ? "#2B334A" : "#EBF0FB"));
        const QColor foreground(critical ? (dark ? "#FFB0C0" : "#AB3045") :
                                high ? (dark ? "#F1C27C" : "#87500D") : (dark ? "#A9C2FF" : "#3C55A7"));
        painter->save();
        painter->setPen(Qt::NoPen);
        painter->setBrush(background);
        painter->drawRoundedRect(badge, 3, 3);
        painter->setFont(badgeFont);
        painter->setPen(foreground);
        painter->drawText(badge, Qt::AlignCenter | Qt::TextSingleLine,
                          metrics.elidedText(urgency, Qt::ElideRight, width - 6));
        painter->restore();
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
        workbox::startup_perf::completedRowPaint(qobject_cast<QAbstractItemView*>(parent()),content,index);
#endif
    }
protected:
    void initStyleOption(QStyleOptionViewItem* option, const QModelIndex& index) const override
    {
        QStyledItemDelegate::initStyleOption(option, index);
        if (!(index.flags() & Qt::ItemIsSelectable)) {
            option->font.setWeight(QFont::DemiBold);
            option->backgroundBrush = option->palette.brush(QPalette::Window);
        } else {
            option->backgroundBrush = option->palette.brush(QPalette::Base);
        }
    }
};

void applyWorkspacePalette(QWidget& window)
{
    const auto dark = QApplication::styleHints()->colorScheme() == Qt::ColorScheme::Dark;
    auto colors = window.palette();
    colors.setColor(QPalette::Window, QColor(dark ? "#222329" : "#f7f6f5"));
    colors.setColor(QPalette::AlternateBase, QColor(dark ? "#282930" : "#f2f1f5"));
    colors.setColor(QPalette::Base, QColor(dark ? "#1d1e24" : "#ffffff"));
    colors.setColor(QPalette::Button, colors.color(QPalette::Base));
    colors.setColor(QPalette::Midlight, QColor(dark ? "#434550" : "#d8d6e3"));
    colors.setColor(QPalette::Highlight, QColor(dark ? "#454370" : "#e9e6ff"));
    colors.setColor(QPalette::HighlightedText, QColor(dark ? "#f5f3ff" : "#33298c"));
    window.setPalette(colors);
    window.setAutoFillBackground(true);
}

QString workspaceLaneStyle()
{
    const auto dark = QApplication::styleHints()->colorScheme() == Qt::ColorScheme::Dark;
    return QStringLiteral(
        "QFrame#workspaceBoardLane { background: %1; border: 1px solid %2; border-radius: 6px; }"
        "QListView { background: %1; outline: 0; }"
        "QListView::item { background: %3; border: 1px solid %2; border-radius: 4px; min-height: 23px; padding: 2px 6px; }"
        "QListView::item:selected { background: %4; color: %5; border-color: %6; }")
        .arg(dark ? QStringLiteral("#282930") : QStringLiteral("#f7f6f5"),
             dark ? QStringLiteral("#434550") : QStringLiteral("#d8d6e3"),
             dark ? QStringLiteral("#1d1e24") : QStringLiteral("#ffffff"),
             dark ? QStringLiteral("#454370") : QStringLiteral("#eeebff"),
             dark ? QStringLiteral("#f5f3ff") : QStringLiteral("#33298c"),
             dark ? QStringLiteral("#7771b7") : QStringLiteral("#7670c7"));
}

class PrototypeWindow final : public QWidget {
public:
    explicit PrototypeWindow(const std::filesystem::path& source, DeliveryQueue::Archive trial = {},
                             DeliveryTrialObserver observer = {}, DeliveryTrialWake wake = DeliveryTrialWake::poll,
                             std::unique_ptr<StartupStore> startupStore = {},
                             PrototypeLayout layoutMode = PrototypeLayout::projectList,
                             bool importTrial = false, DeliveryTrialContinuation afterVerified = {},
                             SupplementalTrialActions supplemental = {},
                             std::optional<SiteBoardScopeTrial> siteBoardTrial = std::nullopt)
        : store_(source), source_(source), observeDelivery_(std::move(observer)),
          afterVerified_(std::move(afterVerified)), supplemental_(std::move(supplemental)),
          boardFirst_(layoutMode == PrototypeLayout::boardFirst),
          importTrial_(importTrial || siteBoardTrial.has_value()), siteBoardTrial_(std::move(siteBoardTrial)),
          newestSiteBoardGeneration_(siteBoardTrial_ ? siteBoardTrial_->sessionGeneration : std::nullopt)
    {
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
    workbox::startup_perf::mark(workbox::startup_perf::Event::widgetBegin);
#endif
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
        // Ordinary main initializes before any window. Other real factory callers
        // and existing regression executables use the same mandatory fallback.
        initializeFluentWorkspace();
        setFont(QApplication::font());
#endif
        setWindowTitle(QStringLiteral("WorkBox 项目管理 · C++ 原型"));
        resize(boardFirst_ ? 1200 : 1010, boardFirst_ ? 780 : 620);
        setMinimumSize(boardFirst_ ? 660 : 760, boardFirst_ ? 480 : 450);

        auto* layout = new QVBoxLayout(this);
        QHBoxLayout* navigation = nullptr;
        if (boardFirst_) {
            layout->setContentsMargins(10, 6, 10, 6);
            layout->setSpacing(4);
            applyWorkspacePalette(*this);
            auto* header = new QFrame(this);
            header->setObjectName(QStringLiteral("workspaceNavigation"));
            navigation = new QHBoxLayout(header);
            navigation->setContentsMargins(6, 3, 6, 3);
            navigation->setSpacing(12);
            auto* brand = new QLabel(QStringLiteral("WorkBox"), header);
            auto titleFont = brand->font();
            titleFont.setBold(true);
            brand->setFont(titleFont);
            navigation->addWidget(brand);
            auto* projects = new QToolButton(header);
            projects->setText(QStringLiteral("项目"));
            projects->setCheckable(true);
            projects->setChecked(true);
            const auto dark = QApplication::styleHints()->colorScheme() == Qt::ColorScheme::Dark;
            projects->setStyleSheet(QStringLiteral(
                "QToolButton { min-height: 26px; padding: 0px 8px; border: 1px solid palette(midlight); border-radius: 6px; }"
                "QToolButton:checked { background: %1; color: %2; border-color: #7670c7; }")
                .arg(dark ? QStringLiteral("#454370") : QStringLiteral("#eeebff"),
                     dark ? QStringLiteral("#f5f3ff") : QStringLiteral("#33298c")));
            projects->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
            projects->setIcon(style()->standardIcon(QStyle::SP_DirIcon));
            connect(projects, &QToolButton::clicked, this, [this, projects] {
                projects->setChecked(true);
                view_->setCurrentIndex(1);
            });
            navigation->addWidget(projects);
            navigation->addStretch();
            layout->addWidget(header);
        }
        auto* filters = new QHBoxLayout;
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
        auto* upstreamSearch = new fluent::textfields::LineEdit;
        search_ = upstreamSearch;
        if (boardFirst_) search_->setMinimumHeight(32);
        // Translate the existing upstream icon button; do not add a second Qt clear action.
        if (auto* clear = upstreamSearch->findChild<fluent::basicinput::Button*>(
                QStringLiteral("fluentLineEditClearButton"))) {
            clear->setAccessibleName(QStringLiteral("清除搜索"));
            clear->setToolTip(clear->accessibleName());
        }
#else
        search_ = new QLineEdit;
#endif
        search_->setPlaceholderText(QStringLiteral("搜索项目名称、批次、备注或 ZIP 文件名"));
        search_->setAccessibleName(QStringLiteral("搜索项目"));
        search_->setMaxLength(1000);
#ifndef WORKBOX_CPP_USE_FLUENT_STYLE
        search_->setClearButtonEnabled(true);
#endif
        const auto findShortcut = QKeySequence(QKeySequence::Find);
        search_->setToolTip(QStringLiteral("搜索项目（%1）").arg(findShortcut.toString(QKeySequence::NativeText)));
        auto* findProjects = new QShortcut(findShortcut, this);
        findProjects->setContext(Qt::WindowShortcut);
        connect(findProjects, &QShortcut::activated, search_, [this] {
            search_->setFocus(Qt::ShortcutFocusReason);
            search_->selectAll();
        });
#ifndef WORKBOX_CPP_USE_FLUENT_STYLE
        if (boardFirst_) {
            const auto dark = QApplication::styleHints()->colorScheme() == Qt::ColorScheme::Dark;
            search_->setMinimumHeight(32);
            search_->setStyleSheet(QStringLiteral(
                "QLineEdit { border: 1px solid %1; border-radius: 7px; padding: 0px 9px; background: %2; }"
                "QLineEdit:focus { border-color: #7670c7; }")
                .arg(dark ? QStringLiteral("#434550") : QStringLiteral("#d8d6e3"),
                     dark ? QStringLiteral("#1d1e24") : QStringLiteral("#ffffff")));
        }
#endif
        filter_ = new WorkspaceComboBox;
        filter_->setAccessibleName(QStringLiteral("按状态筛选"));
        filter_->addItem(QStringLiteral("全部状态"));
        for (Status status : statuses) {
            filter_->addItem(statusName(status));
        }
        filters->addWidget(search_, 1);
        filters->addWidget(filter_);
        archiveFilter_ = new WorkspaceComboBox;
        archiveFilter_->setAccessibleName(QStringLiteral("归档范围"));
        archiveFilter_->addItem(QStringLiteral("未归档"));
        archiveFilter_->addItem(QStringLiteral("已归档"));
        filters->addWidget(archiveFilter_);
        receiptFilter_ = new WorkspaceComboBox;
        receiptFilter_->setAccessibleName(QStringLiteral("收件回执筛选"));
        receiptFilter_->setToolTip(QStringLiteral("按已核实的收件回执筛选项目"));
        receiptFilter_->addItem(QStringLiteral("全部收件回执"), qlonglong{0});
        receiptFilter_->hide();
        filters->addWidget(receiptFilter_);
        createdFilter_ = new QToolButton;
        createdFilter_->setAccessibleName(QStringLiteral("新增日期筛选"));
        createdFilter_->setToolButtonStyle(Qt::ToolButtonTextOnly);
        updateCreatedFilter();
        filters->addWidget(createdFilter_);
        connect(createdFilter_, &QToolButton::clicked, this, [this] { selectCreatedDates(); });
        dueFilter_=new WorkspaceComboBox;
        dueFilter_->setAccessibleName(QStringLiteral("截止日期筛选"));
        dueFilter_->setToolTip(dueFilter_->accessibleName());
        dueFilter_->addItems({QStringLiteral("所有日期"),QStringLiteral("已逾期"),
                              QStringLiteral("今天截止"),QStringLiteral("未来7天"),QStringLiteral("未设日期")});
        auto* dueLabel=new QLabel(QStringLiteral("截止日期"));
        dueLabel->setBuddy(dueFilter_);
        // Keep the original crowded filter strip intact at 660/760px:
        // use the existing spare navigation/secondary-row space. The actual
        // source ComboBox reserves its own text, padding and chevron geometry.
        if(navigation) {
            navigation->addWidget(dueLabel);
            navigation->addWidget(dueFilter_);
        }
        auto* resetFilters = new QToolButton;
        resetFilters->setText(QStringLiteral("重置筛选"));
        resetFilters->setToolButtonStyle(Qt::ToolButtonTextOnly);
        resetFilters->setAccessibleName(resetFilters->text());
        filters->addWidget(resetFilters);
        connect(resetFilters, &QToolButton::clicked, this, [this] {
            if (search_->text().isEmpty() && filter_->currentIndex() == 0 &&
                    archiveFilter_->currentIndex() == 0 && receiptFilter_->currentIndex() == 0 && !createdRange_ &&
                    dueFilter_->currentIndex()==0) return;
            const bool dueChanged=dueFilter_->currentIndex()!=0;
            searchTimer_.stop();
            {
                const QSignalBlocker searchSignals(search_);
                const QSignalBlocker statusSignals(filter_);
                const QSignalBlocker archiveSignals(archiveFilter_);
                const QSignalBlocker receiptSignals(receiptFilter_);
                const QSignalBlocker dueSignals(dueFilter_);
                search_->clear();
                filter_->setCurrentIndex(0);
                archiveFilter_->setCurrentIndex(0);
                receiptFilter_->setCurrentIndex(0);
                dueFilter_->setCurrentIndex(0);
                createdRange_.reset();
                updateCreatedFilter();
            }
            if(dueChanged) reloadDueScope();
            else reload();
        });
        view_ = new WorkspaceComboBox;
        view_->setAccessibleName(QStringLiteral("项目视图"));
        view_->addItem(QStringLiteral("项目清单"));
        view_->addItem(QStringLiteral("三栏看板"));
        if (navigation) navigation->addWidget(view_);
        else filters->addWidget(view_);
        layout->addLayout(filters);

        auto* appearancePanel = new QWidget;
        auto* appearance = new QHBoxLayout(appearancePanel);
        appearance->setContentsMargins(boardFirst_ ? 8 : 0, boardFirst_ ? 6 : 0,
                                       boardFirst_ ? 8 : 0, boardFirst_ ? 6 : 0);
        auto* scaleLabel = new QLabel(QStringLiteral("界面字号"));
        scale_ = new QSlider(Qt::Horizontal);
        scale_->setAccessibleName(scaleLabel->text());
        scale_->setRange(minFontScale, maxFontScale);
        scale_->setSingleStep(1);
        scale_->setPageStep(5);
        scale_->setMaximumWidth(160);
        scaleLabel->setBuddy(scale_);
        scalePreview_ = new QLabel;
        scalePreview_->setAccessibleName(QStringLiteral("字号预览"));
        scalePreview_->setFixedWidth(112);
        appearance->addWidget(scaleLabel);
        appearance->addWidget(scale_);
        appearance->addWidget(scalePreview_);
        appearance->addStretch();
        if (navigation) {
            auto* appearanceButton = new QToolButton(this);
            appearanceButton->setText(QStringLiteral("外观"));
            appearanceButton->setAccessibleName(QStringLiteral("外观与界面字号"));
            appearanceButton->setPopupMode(QToolButton::InstantPopup);
            auto* appearanceMenu = new QMenu(appearanceButton);
            auto* sliderAction = new QWidgetAction(appearanceMenu);
            sliderAction->setDefaultWidget(appearancePanel);
            appearanceMenu->addAction(sliderAction);
            appearanceButton->setMenu(appearanceMenu);
            navigation->insertWidget(navigation->count() - 1, appearanceButton);
        } else {
            appearance->addWidget(dueLabel);
            appearance->addWidget(dueFilter_);
            layout->addWidget(appearancePanel);
        }
        if (startupStore) {
            const auto utf8 = source.u8string();
            const auto database = QString::fromUtf8(reinterpret_cast<const char*>(utf8.data()),
                                                     static_cast<qsizetype>(utf8.size()));
            layout->addWidget(createStartupSettingsRow(this, std::move(startupStore),
                QCoreApplication::applicationFilePath(), database), 0, Qt::AlignLeft);
        }

        counts_ = new QLabel;
        layout->addWidget(counts_);

        auto* splitter = new QSplitter(Qt::Horizontal);
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
        table_ = new StartupPerfTableView;
        table_->setItemDelegate(new StartupPerfTableDelegate(table_));
        table_->setObjectName(QStringLiteral("startupPerfProjectTable"));
#elif defined(WORKBOX_CPP_USE_FLUENT_DATAGRID)
        // Reuse the original upstream collection view, including its own header,
        // delegate, focus/selection and overlay chrome; the project model stays ours.
        auto* grid = new fluent::collections::DataGrid;
        installDataGridInteractionStyle(*grid);
        grid->setSelectionMode(fluent::collections::SelectionMode::Extended);
        grid->horizontalHeader()->setSectionsMovable(false);
        // Keep the existing Qt list density and font-scale anchor contract.
        grid->verticalHeader()->setMinimumSectionSize(1);
        grid->verticalHeader()->setDefaultSectionSize(
            grid->style()->pixelMetric(QStyle::PM_HeaderDefaultSectionSizeVertical,
                                       nullptr, grid->verticalHeader()));
        table_ = grid;
#else
        table_ = new QTableView;
#endif
        model_ = new ProjectModel(table_);
        table_->setModel(model_);
        table_->setAccessibleName(QStringLiteral("项目清单"));
        table_->setSelectionBehavior(QAbstractItemView::SelectRows);
        table_->setSelectionMode(QAbstractItemView::ExtendedSelection);
        table_->setEditTriggers(QAbstractItemView::NoEditTriggers);
        auto* listCopy = new QShortcut(QKeySequence::Copy, table_);
        listCopy->setContext(Qt::WidgetShortcut);
        connect(listCopy, &QShortcut::activated, this, [this] {
            copyProjectNames(table_->selectionModel()->selectedRows(), false);
        });
        table_->setVerticalScrollMode(QAbstractItemView::ScrollPerPixel);
        table_->setAlternatingRowColors(true);
        table_->setWordWrap(false);
        table_->horizontalHeader()->setSectionResizeMode(0, QHeaderView::Stretch);
        table_->setColumnWidth(1, 118);
        table_->setColumnWidth(2, 128);
        table_->setColumnWidth(3, 104);
        table_->setColumnWidth(4, 56);
        table_->setColumnWidth(5, 116);
#ifdef WORKBOX_CPP_USE_FLUENT_DATAGRID
        reserveDataGridTextWidth(*grid);
#endif
        table_->verticalHeader()->hide();
        baseRowHeight_ = table_->verticalHeader()->defaultSectionSize();
        table_->verticalHeader()->setMinimumSectionSize(1);
        table_->verticalHeader()->setSectionResizeMode(QHeaderView::Fixed);
        projectViews_ = new QStackedWidget;
        projectViews_->addWidget(table_);
        splitter->addWidget(projectViews_);

        auto* side = new QWidget;
        detailsPane_ = side;
        detailsPane_->setObjectName(QStringLiteral("projectDetailsPane"));
        side->setMinimumWidth(224);
        auto* sideLayout = new QVBoxLayout(side);
        if (boardFirst_) {
            sideLayout->setContentsMargins(8, 6, 8, 6);
            sideLayout->setSpacing(4);
        }
        selected_ = new QLabel;
        if (!boardFirst_) sideLayout->addWidget(selected_);
        if (boardFirst_) {
            auto* header = new QHBoxLayout;
            auto* title = new QLabel(QStringLiteral("项目详情"), side);
            auto headingFont = title->font();
            headingFont.setWeight(QFont::DemiBold);
            title->setFont(headingFont);
            auto* closeDetails = new QToolButton(side);
            closeDetails->setObjectName(QStringLiteral("closeProjectDetails"));
            closeDetails->setText(QStringLiteral("收起详情"));
            closeDetails->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
            closeDetails->setIcon(style()->standardIcon(QStyle::SP_ArrowRight));
            connect(closeDetails, &QToolButton::clicked, this, [this] { closeBoardDetails(); });
            auto* closeWithEscape = new QShortcut(QKeySequence(Qt::Key_Escape), side);
            closeWithEscape->setContext(Qt::WidgetWithChildrenShortcut);
            connect(closeWithEscape, &QShortcut::activated, this, [this] { closeBoardDetails(); });
            header->addWidget(title);
            header->addStretch();
            header->addWidget(selected_);
            header->addWidget(closeDetails);
            sideLayout->addLayout(header);
        }
        details_ = new QLabel;
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
        details_->setObjectName(QStringLiteral("startupPerfDetails"));
#endif
        details_->setWordWrap(true);
        details_->setTextFormat(Qt::PlainText);
        sideLayout->addWidget(details_);
        detailMetadata_ = new QLabel(side);
        detailMetadata_->setWordWrap(true);
        detailMetadata_->setTextFormat(Qt::PlainText);
        detailMetadata_->setSizePolicy(QSizePolicy::Preferred, QSizePolicy::Maximum);
        detailMetadata_->hide();
        sideLayout->addWidget(detailMetadata_);
        detailEdit_ = new WorkspaceActionButton(QStringLiteral("备注与截止日期…"), side);
        detailEdit_->setObjectName(QStringLiteral("projectDetailsAction"));
        detailEdit_->hide();
        sideLayout->addWidget(detailEdit_);
        connect(detailEdit_, &QPushButton::clicked, this, [this] { editProjectDetails(); });
        namePreviewAction_ = new WorkspaceActionButton(QStringLiteral("预览同名项目…"), side);
        namePreviewAction_->setObjectName(QStringLiteral("projectNamePreviewAction"));
        namePreviewAction_->hide();
        sideLayout->addWidget(namePreviewAction_);
        connect(namePreviewAction_, &QPushButton::clicked, this, [this] { previewProjectName(); });
#ifdef WORKBOX_CPP_XLSX_EXPORT_TRIAL
        projectTableAction_=new QPushButton(QStringLiteral("所选项目表…"),side);
        projectTableAction_->setObjectName("projectTableExportAction");projectTableAction_->hide();
        sideLayout->addWidget(projectTableAction_);
        connect(projectTableAction_,&QPushButton::clicked,this,[this]{showProjectTableExport();});
#endif
        historyAction_=new QPushButton(QStringLiteral("交付历史…"),side);
        historyAction_->setObjectName(QStringLiteral("projectDeliveryHistoryAction"));
        historyAction_->hide();
        sideLayout->addWidget(historyAction_);
        connect(historyAction_,&QPushButton::clicked,this,[this]{showProjectDeliveryHistory();});
#ifdef WORKBOX_CPP_MATERIAL_CHECK_TRIAL
        materialCheckAction_=new QPushButton(QStringLiteral("材料检查…"),side);
        materialCheckAction_->setObjectName("projectMaterialCheckAction");materialCheckAction_->hide();
        sideLayout->addWidget(materialCheckAction_);
        connect(materialCheckAction_,&QPushButton::clicked,this,[this]{showLocalMaterialCheck();});
        emptyDeliveryReviewAction_=new QPushButton(QStringLiteral("无文件交付核查…"),side);
        emptyDeliveryReviewAction_->setObjectName("projectEmptyDeliveryReviewAction");emptyDeliveryReviewAction_->hide();
        sideLayout->addWidget(emptyDeliveryReviewAction_);
        connect(emptyDeliveryReviewAction_,&QPushButton::clicked,this,[this]{showEmptyDeliveryReview();});
#endif
        materialState_ = new QLabel(side);
        materialState_->setObjectName(QStringLiteral("registeredMaterialState"));
        materialState_->setTextFormat(Qt::PlainText);
        materialState_->setWordWrap(true);
        sideLayout->addWidget(materialState_);
        materialFiles_ = new QTreeWidget(side);
        materialFiles_->setObjectName(QStringLiteral("registeredMaterials"));
        materialFiles_->setAccessibleName(QStringLiteral("已登记材料"));
        materialFiles_->setHeaderLabels({QStringLiteral("文件名"), QStringLiteral("类别"), QStringLiteral("大小")});
        materialFiles_->setRootIsDecorated(false);
        materialFiles_->setUniformRowHeights(true);
        materialFiles_->setAlternatingRowColors(true);
        materialFiles_->setEditTriggers(QAbstractItemView::NoEditTriggers);
        materialFiles_->setMinimumHeight(74);
        materialFiles_->hide();
        materialFiles_->header()->setStretchLastSection(false);
        materialFiles_->header()->setSectionResizeMode(0, QHeaderView::Stretch);
        materialFiles_->header()->setSectionResizeMode(1, QHeaderView::ResizeToContents);
        materialFiles_->header()->setSectionResizeMode(2, QHeaderView::ResizeToContents);
        sideLayout->addWidget(materialFiles_, 1);
        if (supplemental_.lookup && supplemental_.submit) {
            supplementalAction_ = new QPushButton(QStringLiteral("补同步到原站…"), side);
            supplementalAction_->setObjectName(QStringLiteral("trialSupplementalAction"));
            sideLayout->addWidget(supplementalAction_);
            connect(supplementalAction_, &QPushButton::clicked, this, [this] { confirmSupplemental(); });
        }
        auto* targetLabel = new QLabel(QStringLiteral("设置选中项目的状态"));
        target_ = new WorkspaceComboBox;
        target_->setAccessibleName(targetLabel->text());
        for (int i = 0; i < editableStatusCount; ++i) {
            target_->addItem(statusName(statuses[i]));
        }
        targetLabel->setBuddy(target_);
        sideLayout->addWidget(targetLabel);
        sideLayout->addWidget(target_);
        apply_ = new WorkspaceActionButton(QStringLiteral("更新所选项目"));
        apply_->setObjectName(QStringLiteral("applyProjectStatus"));
        archiveAction_ = new WorkspaceActionButton(QStringLiteral("归档所选项目"));
        archiveAction_->setAccessibleName(QStringLiteral("归档或恢复所选项目"));
        if (boardFirst_) {
            auto* statusActions = new QHBoxLayout;
            statusActions->addWidget(apply_, 1);
            statusActions->addWidget(archiveAction_, 1);
            sideLayout->addLayout(statusActions);
        } else {
            sideLayout->addWidget(apply_);
            sideLayout->addWidget(archiveAction_);
        }
        if (trial && store_.canEdit()) {
            DeliveryQueue::ResultReady resultReady;
            if (wake == DeliveryTrialWake::queued) {
                resultReady = [this] {
                    QMetaObject::invokeMethod(this, [this] { readDeliveryResults(); }, Qt::QueuedConnection);
                };
            }
            delivery_.emplace(std::move(trial), static_cast<bool>(observeDelivery_), std::move(resultReady));
            deliveryAction_ = new QPushButton(QStringLiteral("交付所选项目"));
            deliveryAction_->setObjectName(QStringLiteral("trialDeliveryAction"));
            sideLayout->addWidget(deliveryAction_);
            deliveryRecheck_ = new QPushButton(QStringLiteral("重新核对所选项目"));
            deliveryRecheck_->setObjectName(QStringLiteral("trialDeliveryRecheck"));
            sideLayout->addWidget(deliveryRecheck_);
            deliveryNotice_ = new QLabel;
            deliveryNotice_->setObjectName(QStringLiteral("trialDeliveryResult"));
            deliveryNotice_->setTextFormat(Qt::PlainText);
            deliveryNotice_->setWordWrap(true);
            if (!boardFirst_) sideLayout->addWidget(deliveryNotice_);
            connect(deliveryAction_, &QPushButton::clicked, this, [this] { queueSelectedDelivery(); });
            connect(deliveryRecheck_, &QPushButton::clicked, this, [this] { recheckSelectedDelivery(); });
            recheckTimer_.setInterval(35);
            connect(&recheckTimer_, &QTimer::timeout, this, [this] { finishDeliveryRecheck(); });
            deliveryTimer_.setInterval(wake == DeliveryTrialWake::poll ? 35 : 250);
            connect(&deliveryTimer_, &QTimer::timeout, this, [this] { readDeliveryResults(); });
        }
        splitter->addWidget(side);
        splitter->setStretchFactor(0, 1);
        splitter->setCollapsible(0, false);
        splitter->setCollapsible(1, false);
        layout->addWidget(splitter, 1);
        if (boardFirst_ && deliveryNotice_) layout->addWidget(deliveryNotice_);

        message_ = new QLabel(store_.canEdit() && !importTrial_
            ? QStringLiteral("已加载原数据的内存副本。本次操作只影响这个窗口。")
            : QStringLiteral("此数据库未标记版本，暂仅浏览；不会修改原文件。"));
#ifdef WORKBOX_CPP_MATERIAL_CHECK_TRIAL
        message_->setObjectName("emptyDeliveryReviewStatus");
#endif
        message_->setWordWrap(true);
        layout->addWidget(message_);

        searchTimer_.setSingleShot(true);
        searchTimer_.setInterval(120);
        connect(&searchTimer_, &QTimer::timeout, this, [this] { reload(); });
        connect(search_, &QLineEdit::textChanged, this, [this] {
            searchTimer_.start();
            updateDetails();
        });
        connect(filter_, &QComboBox::currentIndexChanged, this, [this] {
            searchTimer_.stop();
            reload();
        });
        connect(receiptFilter_, &QComboBox::currentIndexChanged, this, [this] {
            searchTimer_.stop();
            reload();
        });
        connect(dueFilter_, &QComboBox::currentIndexChanged, this, [this] {
            searchTimer_.stop();
            reloadDueScope();
        });
        connect(table_->selectionModel(), &QItemSelectionModel::selectionChanged, this, [this] { updateDetails(); });
        connect(table_->selectionModel(), &QItemSelectionModel::currentRowChanged, this, [this] { updateDetails(); });
        connect(apply_, &QPushButton::clicked, this, [this] { applyStatus(); });
        connect(archiveFilter_, &QComboBox::currentIndexChanged, this, [this] {
            searchTimer_.stop();
            reload();
        });
        connect(archiveAction_, &QPushButton::clicked, this, [this] { applyArchive(); });
        connect(view_, &QComboBox::currentIndexChanged, this, [this](int index) {
            if (index != 0) ensureBoard();
            projectViews_->setCurrentIndex(index);
            updateDetailsPaneVisibility();
            refreshBoardLanes();
#ifdef WORKBOX_CPP_XLSX_EXPORT_TRIAL
            projectTableAction_->setVisible(projectTableSelection().has_value());
#endif
        });

        baseFont_ = font();
        scaleTimer_.setSingleShot(true);
        scaleTimer_.setInterval(100);
        connect(&scaleTimer_, &QTimer::timeout, this, [this] { applyFontScale(scale_->value(), true); });
        connect(scale_, &QSlider::sliderPressed, &scaleTimer_, &QTimer::stop);
        connect(scale_, &QSlider::sliderReleased, this, [this] {
            scaleTimer_.stop();
            applyFontScale(scale_->value(), true);
        });
        connect(scale_, &QSlider::valueChanged, this, [this](int value) {
            previewFontScale(value);
            if (!scale_->isSliderDown()) scaleTimer_.start();
        });
        bool valid = false;
        const int saved = settings_.value(QLatin1String(fontScaleKey), defaultFontScale).toInt(&valid);
        const int initial = valid && saved >= minFontScale && saved <= maxFontScale ? saved : defaultFontScale;
        {
            const QSignalBlocker blockScale(scale_);
            scale_->setValue(initial);
        }
        previewFontScale(initial);
        applyFontScale(initial, false);
        reload();
        if (boardFirst_) view_->setCurrentIndex(1);
    }

    bool refreshImportTrial(std::int64_t expectedProject)
    {
        if (!importTrial_ || siteBoardTrial_ || expectedProject < 1 || delivery_) return false;
        try {
            ProjectStore snapshot(source_);
            const auto listing = snapshot.listProjects();
            const auto expected = std::find_if(listing.projects.begin(), listing.projects.end(), [&](const Project& row) {
                const auto& binding = row.originalSiteBinding;
                return row.id == expectedProject && binding && binding->accountUsername == "fixture-a" &&
                    binding->taskId == "991001" && binding->workspaceRegistered == true;
            });
            if (expected == listing.projects.end()) return false;
            store_ = std::move(snapshot);
            loadedMaterialsProject_.reset();
            reload();
            return true;
        } catch (const std::exception&) { return false; }
    }

    bool refreshSiteBoardScopeTrial(SiteBoardScopeTrial scope)
    {
        return !nativeSiteBoard_ && siteBoardTrial_ && setSiteBoardScope(std::move(scope)) && reload();
    }

    #ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
    bool isAnonymousWordBoard(const std::filesystem::path& source) const
    {
        return importTrial_ && siteBoardTrial_ && !nativeSiteBoard_ && !delivery_ &&
            source==source_ && source.filename()=="fixture.sqlite" &&
            source.parent_path().filename().string().starts_with("cpp-intake-fixture-");
    }

    bool closeAnonymousWordDialogs(const std::filesystem::path& source)
    {
        if(!isAnonymousWordBoard(source))return false;
        // Stack-owned read-only dialogs may be running a nested event loop.
        // End/hide them without deleting the object or triggering an unsaved
        // edit prompt. Do not reset the project model from this helper.
        std::vector<QPointer<QDialog>> dialogs;
        for(auto* dialog:findChildren<QDialog*>())dialogs.emplace_back(dialog);
        for(auto& guarded:dialogs) {
            if(guarded&&(guarded->isVisible()||guarded->isModal()||
                         guarded.data()==namePreviewDialog_||guarded.data()==QApplication::activeModalWidget())) {
                guarded->setEnabled(false);
                if(guarded)guarded->done(QDialog::Rejected);
                if(guarded)guarded->hide();
            }
        }
        return true;
    }

    AnonymousWordBoardSuspend suspendAnonymousWordBoard(const std::filesystem::path& source,SiteBoardScopeTrial restricted)
    {
        if(!isAnonymousWordBoard(source)||restricted.complete||!restricted.taskIds.empty())
            return AnonymousWordBoardSuspend::invalid;
        if(anonymousWordBoardRendering_)return AnonymousWordBoardSuspend::busyRendering;
        // A failed/stale scope is still hidden rather than leaving old cards
        // or registered material names visible. No source database is modified.
        anonymousWordBoardSuspended_=true;
        // Even a rejected/lower generation must actually clear the old view.
        // It cannot regain visibility: subsequent adoption still requires the
        // exact accepted scope and generation.
        (void)setSiteBoardScope(std::move(restricted));
        (void)closeAnonymousWordDialogs(source);
        anonymousWordBoardMasked_.clear();
        detailOpen_=false;
        loadedMaterialsProject_.reset();
        materialFiles_->clear();materialState_->clear();materialFiles_->hide();
        render(ProjectListing{});
        updateDetailsPaneVisibility();
        return AnonymousWordBoardSuspend::cleared;
    }

    bool adoptAnonymousWordBoard(const std::filesystem::path& source,SiteBoardScopeTrial scope,
                                 ProjectStore&& snapshot,const std::vector<std::int64_t>& maskedProjects)
    {
        if(!isAnonymousWordBoard(source)||anonymousWordBoardRendering_||
            !scope.complete||scope.taskIds.empty()||!scope.sessionGeneration||
            siteBoardTrial_->account!=scope.account||siteBoardTrial_->sessionGeneration!=scope.sessionGeneration||
            (siteBoardTrial_->complete && siteBoardTrial_->taskIds!=scope.taskIds) ||
            !snapshot.canEdit())return false;
        if(!siteBoardTrial_->complete && !setSiteBoardScope(std::move(scope)))return false;
        // Snapshot bytes/receipt and materials have already been read back on
        // the worker. Move the existing store; do not open/copy/hash on this GUI path.
        store_=std::move(snapshot);
        anonymousWordBoardSuspended_=false;
        anonymousWordBoardMasked_.clear();
        anonymousWordBoardMasked_.insert(maskedProjects.begin(),maskedProjects.end());
        loadedMaterialsProject_.reset();
        // Fault test really causes SQLite SELECT preparation to fail on this
        // moved, private memory store. It does not bypass reload or touch the
        // source fixture; production library has no such hook.
        if(anonymousWordBoardTestBreakReloadQuery())
            store_.denyAnonymousBoardProjectReadForTest();
        if(reload())return true;
        anonymousWordBoardSuspended_=true;
        (void)closeAnonymousWordDialogs(source);
        anonymousWordBoardMasked_.clear();
        materialFiles_->clear();materialState_->clear();materialFiles_->hide();
        render(ProjectListing{});
        return false;
    }
    #endif

    bool setSiteBoardScope(SiteBoardScopeTrial scope)
    {
        if (const auto next = scope.sessionGeneration) {
            if (newestSiteBoardGeneration_ && (*next < *newestSiteBoardGeneration_ ||
                (*next == *newestSiteBoardGeneration_ &&
                 (siteBoardTrial_->sessionGeneration != next || siteBoardTrial_->account != scope.account)))) {
                return false;
            }
            newestSiteBoardGeneration_ = next;
        }
        // Keep the high-water mark after logout so an in-flight callback cannot restore it.
        if (namePreviewDialog_) namePreviewDialog_->reject();
        if(historyDialog_)historyDialog_->invalidate();
#ifdef WORKBOX_CPP_MATERIAL_CHECK_TRIAL
        if(materialCheckDialog_)materialCheckDialog_->invalidate();
        if(emptyDeliveryReviewDialog_)emptyDeliveryReviewDialog_->reject();
        clearEmptyDeliveryReviewStatus();
#endif
#ifdef WORKBOX_CPP_XLSX_EXPORT_TRIAL
        if(projectTableDialog_)projectTableDialog_->invalidate();
#endif
        if (siteBoardTrial_ && (siteBoardTrial_->account != scope.account ||
            siteBoardTrial_->sessionGeneration != scope.sessionGeneration ||
            (siteBoardTrial_->complete && !scope.complete))) {
            const QSignalBlocker block(table_->selectionModel());
            table_->selectionModel()->clear();
            detailOpen_ = false;
            if (boardFirst_ && view_->currentIndex() != 0) detailsPane_->hide();
        }
        siteBoardTrial_ = std::move(scope);
        return true;
    }

    bool selectNativeSiteAccount(std::uint64_t generation, const workbox::original_site::Account& actor)
    {
        if ((!nativeSiteBoard_ && (siteBoardTrial_ || importTrial_)) || delivery_) return false;
        if (!nativeRead_.select(generation, actor)) {
            // A newer rejected identity ends the previous session. A stale
            // notification does not, so it must not clear the visible scope.
            if (nativeSiteBoard_ && !nativeRead_.hasAccount() &&
                siteBoardTrial_ && !siteBoardTrial_->account.empty())
                (void)revokeNativeSiteAccount();
            return false;
        }
        nativeSiteBoard_ = true;
        importTrial_ = true;  // The first native integration is deliberately read-only.
        const auto account = workbox::original_site::canonicalUsername(actor.username).toStdString();
        if (siteBoardTrial_ && siteBoardTrial_->account == account &&
            siteBoardTrial_->sessionGeneration == generation) return true;
        return setSiteBoardScope({account, false, {}, generation}) && reload();
    }

    std::optional<workbox::original_site::ReadOnlySnapshotSession::Ticket> beginNativeSiteRead()
    {
        return nativeSiteBoard_ ? nativeRead_.begin() : std::nullopt;
    }

    bool finishNativeSiteRead(workbox::original_site::ReadOnlySnapshotSession::Ticket ticket,
        const workbox::original_site::Account& before, const workbox::original_site::Snapshot& decoded,
        const workbox::original_site::Account& after, bool complete)
    {
        if (!nativeSiteBoard_) return false;
        const auto result = nativeRead_.finish(ticket, before, decoded, after, complete);
        if (!result) return false;
        SiteBoardScopeTrial next{workbox::original_site::canonicalUsername(result->account->username).toStdString(),
                                true, {}, ticket.generation};
        next.taskIds.reserve(static_cast<std::size_t>(result->tasks.size()));
        for (const auto& row : result->tasks) next.taskIds.push_back(row.id.toStdString());
        if (!setSiteBoardScope(std::move(next))) return false;
        const auto& verified = *siteBoardTrial_;
        const std::vector<std::string_view> ids(verified.taskIds.begin(), verified.taskIds.end());
        const SiteBoardScope scope{verified.account, verified.complete, ids, verified.sessionGeneration};
        using workbox::original_site::Stage;
        for (const auto& row : result->tasks) {
            // Future or incompletely understood stages cannot discard known
            // completion evidence or be treated as an active update.
            std::string_view stage;
            switch (row.stage) {
              case Stage::completed: stage = "材料完成"; break;
              case Stage::returned: stage = "预审退回"; break;
              case Stage::ready:
              case Stage::working:
              case Stage::unknown: continue;
            }
            const auto id = row.id.toStdString(), title = row.title.toStdString(), rev = row.revision.toStdString();
            // A fresh native read ticket orders requests, not site events.
            // The store accepts only canonical UTC timestamps with six fractional
            // digits. Date-only or otherwise ambiguous site values do not advance it.
            const auto observed = orderedSiteTimestamp(row.updated);
            (void)store_.applyOrderedSiteObservation(scope, {id, title, rev, observed, stage});
        }
        return reload();
    }

    bool revokeNativeSiteAccount()
    {
        if (!nativeSiteBoard_) return false;
        nativeRead_.revoke();
        return setSiteBoardScope({"", false, {}}) && reload();
    }

    bool refreshVerifiedCompletionFixture(const std::filesystem::path& snapshot, bool expectCompleted)
    {
        if (!siteBoardTrial_ || source_.filename() != "anonymous-browser-completion.db" ||
            siteBoardTrial_->account != "fixture-a" || !siteBoardTrial_->complete ||
            siteBoardTrial_->sessionGeneration != 1 || siteBoardTrial_->taskIds != std::vector<std::string>{"203"})
            return false;
        try {
            if (std::filesystem::canonical(snapshot) !=
                source_.parent_path() / "completed-trial" / "workbox-trial.db") return false;
            ProjectStore completed(snapshot);
            const std::array<std::string_view,1> ids{"203"};
            const auto expected = expectCompleted ? std::vector<std::int64_t>{2} : std::vector<std::int64_t>{};
            if (completed.websiteCompletedProjectIds({"fixture-a",true,ids,1}) != expected) return false;
            const auto listing=completed.listProjects();
            if (std::count_if(listing.projects.begin(),listing.projects.end(),[](const Project& p){
                return p.id==2 && p.originalSiteBinding && p.originalSiteBinding->accountUsername=="fixture-a" &&
                       p.originalSiteBinding->taskId=="203";
            }) != 1) return false;
            store_ = std::move(completed);
            return reload();
        } catch (const std::exception&) { return false; }
    }

    bool setTrialSiteState(VerifiedTrialDelivery receipt, TrialSiteState state)
    {
        if (!afterVerified_ || receipt.project<=0 || receipt.event<=0 || receipt.zip<=0) return false;
        try {
            const ProjectStore fresh(source_);
            if (fresh.currentZipDeliveryEvent(receipt.project,receipt.zip,receipt.event-1)!=receipt.event) return false;
            siteResults_[receipt.project] = {receipt,state};
            updateDetails();
            return true;
        } catch (const std::exception&) { return false; }
    }

    ~PrototypeWindow() override
    {
        deliveryTimer_.stop();
        delivery_.reset();
    }

protected:
    void closeEvent(QCloseEvent* event) override
    {
#ifdef WORKBOX_CPP_MATERIAL_CHECK_TRIAL
        if(materialCheckDialog_)materialCheckDialog_->invalidate();
        if(emptyDeliveryReviewDialog_)emptyDeliveryReviewDialog_->reject();
        clearEmptyDeliveryReviewStatus();
#endif
#ifdef WORKBOX_CPP_XLSX_EXPORT_TRIAL
        if(projectTableDialog_)projectTableDialog_->invalidate();
#endif
        if (!delivery_) {
            QWidget::closeEvent(event);
            return;
        }
        // Match the stable panel's close-to-background distinction in this trial.
        hide();
        event->ignore();
    }

private:
    std::optional<SupplementalTrialPreview> supplementalPreview(std::int64_t project) const
    {
        try {
            const auto proof = supplemental_.lookup(project);
            if (!proof || proof->project != project || proof->zip <= 0 || proof->event <= 0 ||
                proof->round != 1 || proof->account.empty() || proof->task.empty() || proof->revision.empty()) return {};
            return proof;
        } catch (const std::exception&) { return {}; }
    }

    std::int64_t selectedSupplementalProject() const
    {
        const auto rows = table_->selectionModel()->selectedRows();
        if (rows.size() != 1) return 0;
        const auto* project = model_->projectAt(rows.first().row());
        return project && project->status == Status::delivered && !project->blocked &&
            project->originalSiteBinding ? project->id : 0;
    }

    void confirmSupplemental()
    {
        const auto project = selectedSupplementalProject();
        if (!project || supplementalBusy_) return;
        const auto shown = supplementalPreview(project);
        if (!shown) {
            message_->setText(QStringLiteral("原站关联或归档已变化，未提交。"));
            return;
        }
        supplementalBusy_ = true;
        supplementalAction_->setEnabled(false);
        QMessageBox dialog(QMessageBox::Question, QStringLiteral("补同步到原站"),
            QStringLiteral("原站任务 #%1（账号 %2）。沿用已有本机归档和首次交付记录，不重新归档。")
                .arg(decode(shown->task), decode(shown->account)),
            QMessageBox::Yes | QMessageBox::No, this);
        dialog.setObjectName(QStringLiteral("trialSupplementalConfirm"));
        dialog.setTextFormat(Qt::PlainText);
        dialog.button(QMessageBox::Yes)->setText(QStringLiteral("确认补同步"));
        dialog.button(QMessageBox::No)->setText(QStringLiteral("取消"));
        dialog.setDefaultButton(QMessageBox::No);
        dialog.setEscapeButton(QMessageBox::No);
        if (dialog.exec() != QMessageBox::Yes) {
            supplementalBusy_ = false;
            updateDetails();
            return;
        }
        QTimer::singleShot(0, this, [this, project, shown] {
            supplementalBusy_ = false;
            if (selectedSupplementalProject() == project && supplementalPreview(project) == shown)
                supplemental_.submit(*shown);
            else
                message_->setText(QStringLiteral("原站关联或归档已变化，未提交。"));
            updateDetails();
        });
    }

    void previewFontScale(int percent)
    {
        scalePreview_->setFont(scaledFont(baseFont_, percent));
        scalePreview_->setText(QStringLiteral("预览 %1%").arg(percent));
    }

    const Project* selectedDeliveryProject() const
    {
        const auto rows = table_->selectionModel()->selectedRows();
        if (rows.size() != 1) return nullptr;
        const auto* project = model_->projectAt(rows.first().row());
        return project && canQueueDelivery(*project) ? project : nullptr;
    }

    bool canQueueDelivery(const Project& project) const
    {
        return delivery_ && !archivedView() && !searchTimer_.isActive() &&
            project.status == Status::ready && !project.blocked &&
            !pendingDelivery_.contains(project.id) && !unverifiedDelivery_.contains(project.id);
    }

    using DeliveryClock = std::chrono::steady_clock;
    struct DeliveryProof {
        std::int64_t zip;
        std::int64_t afterEvent;
        std::optional<std::int64_t> expectedEvent{};
        bool matches(const ProjectStore& store, std::int64_t project) const
        {
            const auto actual = store.currentZipDeliveryEvent(project, zip, afterEvent);
            return actual && (!expectedEvent || expectedEvent == actual);
        }
    };
    struct PendingDelivery {
        DeliveryProof proof;
        int probeAttempt;
        DeliveryClock::time_point probeStart;
    };

    void observeDelivery(int attempt, DeliveryProbeStage stage, DeliveryProbeOutcome outcome,
                         DeliveryClock::time_point start, DeliveryClock::time_point finish) noexcept
    {
        if (!observeDelivery_) return;
        try {
            observeDelivery_({attempt, stage, outcome,
                std::chrono::duration_cast<std::chrono::microseconds>(finish - start).count()});
        } catch (...) {
            // Diagnostic failures cannot change acceptance or receipt state.
        }
    }

    void queueSelectedDelivery()
    {
        const auto* project = selectedDeliveryProject();
        if (project) queueDeliveryFor(project->id);
    }

    void queueDeliveryFor(std::int64_t id)
    {
        const auto started = DeliveryClock::now();
        // A board card can move during a refresh and need not be selected.
        // Programmatic and row actions share the same current eligibility gate.
        const Project* liveProject = nullptr;
        for (int row = 0; row < model_->rowCount(); ++row) {
            const auto* candidate = model_->projectAt(row);
            if (candidate && candidate->id == id) {
                liveProject = candidate;
                break;
            }
        }
        if (!liveProject || !canQueueDelivery(*liveProject)) return;
        std::pair<std::int64_t, std::int64_t> proof;
        try {
            const auto candidate = store_.previewZipDelivery(id, source_.parent_path());
            if (candidate.state != ZipDeliverySourceState::singleZip || !candidate.zipId) {
                deliveryNotice_->setText(QStringLiteral("未找到唯一可交付的 ZIP，请先核对材料。"));
                return;
            }
            proof = {*candidate.zipId, store_.latestDeliveryEventId(id)};
        } catch (const std::exception&) {
            deliveryNotice_->setText(QStringLiteral("无法核对本机交付记录，未加入队列。"));
            return;
        }
        const auto preflight = DeliveryClock::now();
        const auto admitted = delivery_->enqueue(id);
        const auto enqueued = DeliveryClock::now();
        if (admitted != DeliveryQueue::Enqueue::accepted) {
            deliveryNotice_->setText(admitted == DeliveryQueue::Enqueue::full
                ? QStringLiteral("交付队列已满，请稍后重试。")
                : QStringLiteral("此项目暂不能入队，请先核对当前结果。"));
            return;
        }
        if (pendingDelivery_.empty()) deliveryTotals_.fill(0);
        failedDelivery_.erase(id);
        const auto probe = observeDelivery_ ? ++nextProbeAttempt_ : 0;
        pendingDelivery_.emplace(id, PendingDelivery{{proof.first, proof.second}, probe, started});
        observeDelivery(probe, DeliveryProbeStage::preflight, DeliveryProbeOutcome::measured, started, preflight);
        observeDelivery(probe, DeliveryProbeStage::admitted, DeliveryProbeOutcome::measured, started, enqueued);
        showDeliveryTotals();
        if (!deliveryTimer_.isActive()) deliveryTimer_.start();
        updateDetails();
    }

    void readDeliveryResults()
    {
        if (!delivery_) return;
        const auto results = delivery_->takeResults();
        if (results.empty()) return;
        const auto polled = DeliveryClock::now();
        std::optional<ProjectStore> fresh;
        std::array<int, 500> verifiedProbes{};
        std::size_t probeCount = 0;
        int verified = 0, failed = 0;
        for (const auto& row : results) {
            const auto attempt = pendingDelivery_.extract(row.project);
            if (!attempt.empty() && row.timing) {
                const auto id = attempt.mapped().probeAttempt;
                const auto& time = *row.timing;
                observeDelivery(id, DeliveryProbeStage::queueWait, DeliveryProbeOutcome::measured,
                                time.enqueued, time.workerStart);
                observeDelivery(id, DeliveryProbeStage::worker, DeliveryProbeOutcome::measured,
                                time.workerStart, time.workerFinish);
                observeDelivery(id, DeliveryProbeStage::resultPoll, DeliveryProbeOutcome::measured,
                                time.published, polled);
            }
            const auto sample = [&](DeliveryProbeOutcome outcome) {
                if (!attempt.empty()) {
                    const auto& info = attempt.mapped();
                    observeDelivery(info.probeAttempt, DeliveryProbeStage::receipt, outcome,
                                    info.probeStart, DeliveryClock::now());
                }
            };
            if (!attempt.empty() && (row.outcome == DeliveryQueue::Outcome::committed ||
                                     row.outcome == DeliveryQueue::Outcome::awaitingVerification)) {
                const auto reading = DeliveryClock::now();
                auto& info = attempt.mapped();
                info.proof.expectedEvent = row.event;
                try {
                    if (!fresh) fresh.emplace(source_);
                    const auto event = fresh->currentZipDeliveryEvent(row.project, info.proof.zip, info.proof.afterEvent);
                    if (event && (!info.proof.expectedEvent || event == info.proof.expectedEvent)) {
                        delivery_->acceptVerifiedCommit(row.project);
                        observeDelivery(info.probeAttempt, DeliveryProbeStage::readback, DeliveryProbeOutcome::verified,
                                        reading, DeliveryClock::now());
                        ++verified;
                        if (observeDelivery_ && probeCount < verifiedProbes.size())
                            verifiedProbes[probeCount++] = info.probeAttempt;
                        sample(DeliveryProbeOutcome::verified);
                        if (afterVerified_) {
                            const VerifiedTrialDelivery verifiedReceipt{row.project,info.proof.zip,*event};
                            QTimer::singleShot(0, this, [this,verifiedReceipt]{
                                try {afterVerified_(verifiedReceipt);} catch (const std::exception&) {
                                    // A fixture-side continuation cannot invalidate the verified local delivery.
                                }
                            });
                        }
                        continue;
                    }
                } catch (const std::exception&) {
                    // No advance when the committed event cannot be read back.
                }
                observeDelivery(info.probeAttempt, DeliveryProbeStage::readback, DeliveryProbeOutcome::review,
                                reading, DeliveryClock::now());
            }
            if (row.outcome == DeliveryQueue::Outcome::failed || row.outcome == DeliveryQueue::Outcome::cancelled) {
                ++failed;
                failedDelivery_.insert(row.project);
                sample(DeliveryProbeOutcome::failed);
            } else {
                if (!attempt.empty()) unverifiedDelivery_.emplace(row.project, attempt.mapped().proof);
                sample(DeliveryProbeOutcome::review);
            }
        }
        if (verified) {
            const auto refreshing = DeliveryClock::now();
            store_ = std::move(*fresh);
            ++snapshotEpoch_;
            reload();
            const auto refreshed = DeliveryClock::now();
            for (std::size_t i = 0; i < probeCount; ++i)
                observeDelivery(verifiedProbes[i], DeliveryProbeStage::refresh, DeliveryProbeOutcome::measured,
                                refreshing, refreshed);
        }
        deliveryTotals_[0] += verified;
        deliveryTotals_[1] += failed;
        showDeliveryTotals();
        if (pendingDelivery_.empty()) deliveryTimer_.stop();
        updateDetails();
    }
    void showDeliveryTotals()
    {
        deliveryNotice_->setText(QStringLiteral("后台交付：处理中 %1，已核对 %2，失败 %3，待核对 %4。")
            .arg(pendingDelivery_.size()).arg(deliveryTotals_[0]).arg(deliveryTotals_[1]).arg(unverifiedDelivery_.size()));
    }

    std::int64_t selectedRecheckProject() const
    {
        const auto rows = table_->selectionModel()->selectedRows();
        if (rows.size() != 1 || archivedView() || searchTimer_.isActive() || recheckResult_.valid()) return 0;
        const auto* project = model_->projectAt(rows.first().row());
        return project && !project->blocked && unverifiedDelivery_.contains(project->id) ? project->id : 0;
    }

    void recheckSelectedDelivery()
    {
        const auto id = selectedRecheckProject();
        if (!id) return;
        const auto proof = unverifiedDelivery_.at(id);
        // packaged_task's future never waits on destruction. The pool job owns
        // only immutable proof and path data, not this window.
        auto task = std::make_shared<std::packaged_task<std::unique_ptr<ProjectStore>()>>(
            [source = source_, id, proof]() -> std::unique_ptr<ProjectStore> {
                auto readOnly = std::make_unique<ProjectStore>(source);
                return proof.matches(*readOnly, id) ? std::move(readOnly) : nullptr;
            });
        recheckResult_ = task->get_future();
        recheckProject_ = id;
        recheckEpoch_ = snapshotEpoch_;
        QThreadPool::globalInstance()->start([task] { (*task)(); });
        recheckTimer_.start();
        updateDetails();
    }

    void finishDeliveryRecheck()
    {
        using namespace std::chrono_literals;
        if (recheckResult_.wait_for(0ms) != std::future_status::ready) return;
        recheckTimer_.stop();
        std::unique_ptr<ProjectStore> verified;
        try { verified = recheckResult_.get(); } catch (const std::exception&) {}
        if (verified && snapshotEpoch_ == recheckEpoch_ && unverifiedDelivery_.erase(recheckProject_)) {
            delivery_->acceptVerifiedCommit(recheckProject_);
            store_ = std::move(*verified);
            ++snapshotEpoch_;
            ++deliveryTotals_[0];
            reload();
            showDeliveryTotals();
        } else {
            deliveryNotice_->setText(QStringLiteral("仍待核对，未重新交付。"));
        }
        updateDetails();
    }

    void applyFontScale(int percent, bool persist)
    {
        if (percent == activeScale_) return;
        struct LaneAnchor {
            QPersistentModelIndex item;
            int offset{};
        };
        std::array<LaneAnchor, 3> visibleLanes{};
        for (std::size_t i = 0; i < laneViews_.size(); ++i) {
            auto* lane = laneViews_[i];
            if (!lane || !lane->isVisible() || !lane->verticalScrollBar()->value()) continue;
            const auto top = lane->indexAt(QPoint(lane->viewport()->width() / 2, 0));
            if (top.isValid()) visibleLanes[i] = {QPersistentModelIndex(top), lane->visualRect(top).top()};
        }
        const int anchor = table_->rowAt(0);
        const int offset = anchor < 0 ? 0 : table_->rowViewportPosition(anchor);
        const auto changed = scaledFont(baseFont_, percent);
        setFont(changed);
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
        scaleFluentWorkspace(*this,percent);
#endif
        table_->verticalHeader()->setDefaultSectionSize(
            std::max(QFontMetrics(changed).height() + 6, baseRowHeight_ * percent / 100));
        if (anchor >= 0) {
            table_->scrollTo(model_->index(anchor, 0), QAbstractItemView::PositionAtTop);
            const int delta = table_->rowViewportPosition(anchor) - offset;
            const int clip = std::max(0, -offset);
            const int correction = std::max(0, clip - table_->rowHeight(anchor) + 1);
            table_->verticalScrollBar()->setValue(table_->verticalScrollBar()->value() + delta - correction);
        }
        for (std::size_t i = 0; i < visibleLanes.size(); ++i) {
            const auto& saved = visibleLanes[i];
            if (!saved.item.isValid()) continue;
            auto* lane = laneViews_[i];
            lane->scrollTo(saved.item, QAbstractItemView::PositionAtTop);
            const auto rect = lane->visualRect(saved.item);
            const int target = std::max(saved.offset, 1 - rect.height());
            auto* scroll = lane->verticalScrollBar();
            scroll->setValue(scroll->value() + rect.top() - target);
        }
        activeScale_ = percent;
        if (persist) settings_.setValue(QLatin1String(fontScaleKey), percent);
    }

    bool archivedView() const { return archiveFilter_->currentIndex() == 1; }

    void updateDetailsPaneVisibility()
    {
        if (boardFirst_) detailsPane_->setVisible(view_->currentIndex() == 0 || detailOpen_);
        updateMaterials();
    }

    void updateMaterials()
    {
        if (detailsPane_->isHidden() || loadedMaterialsProject_ == detailsProject_) return;
        loadedMaterialsProject_ = detailsProject_;
        materialFiles_->clear();
        if (!detailsProject_) {
            materialFiles_->hide();
            materialState_->clear();
            return;
        }
        const auto docs = store_.listRegisteredMaterials(*detailsProject_);
        materialState_->setText(docs.unavailable ? QStringLiteral("暂时无法读取登记材料") :
            docs.incomplete ? QStringLiteral("部分材料登记无法核对") :
            docs.files.empty() ? QStringLiteral("暂无已登记材料") : QStringLiteral("已登记材料"));
        for (const auto& doc : docs.files) {
            const auto name = decode(doc.filename);
            auto* item = new QTreeWidgetItem(materialFiles_, {name,
                doc.zipArchive ? QStringLiteral("ZIP归档") : QStringLiteral("工作文件"),
                locale().formattedDataSize(doc.bytes, 1)});
            item->setToolTip(0, QStringLiteral("<qt>%1</qt>").arg(name.toHtmlEscaped()));
        }
        materialFiles_->setVisible(!docs.files.empty());
    }

    void ensureBoard()
    {
        if (projectViews_->count() > 1) return;
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
    workbox::startup_perf::mark(workbox::startup_perf::Event::boardBegin);
#endif
        auto* board = new QWidget;
        auto* layout = new QHBoxLayout(board);
        layout->setContentsMargins(0, 0, 0, 0);
        if (boardFirst_) layout->setSpacing(6);
        constexpr std::array keys{Status::pending, Status::ready, Status::delivered};
        for (std::size_t i = 0; i < keys.size(); ++i) {
            auto* pane = new QFrame(board);
            pane->setObjectName(QStringLiteral("workspaceBoardLane"));
            auto* column = new QVBoxLayout(pane);
            column->setContentsMargins(boardFirst_ ? 7 : 0, boardFirst_ ? 5 : 0,
                                       boardFirst_ ? 7 : 0, boardFirst_ ? 5 : 0);
            if (boardFirst_) column->setSpacing(4);
            laneHeaders_[i] = new QLabel(pane);
            if (boardFirst_) {
                auto font = laneHeaders_[i]->font();
                font.setBold(true);
                laneHeaders_[i]->setFont(font);
            }
            column->addWidget(laneHeaders_[i]);
            auto* workspaceLane = boardFirst_ ? new WorkspaceLaneView(pane) : nullptr;
            auto* lane = workspaceLane ? workspaceLane : new QListView(pane);
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
            lane->setObjectName(QStringLiteral("startupPerfLane"));
            lane->setProperty("startupPerfLaneKind",static_cast<int>(i));
#endif
            lane->setAccessibleName(i == 2 ? QStringLiteral("已完成列") : statusName(keys[i]) + QStringLiteral("列"));
            auto* proxy = new ProjectLaneModel(*model_, i, lane);
            lane->setModel(proxy);
            lane->setModelColumn(0);
            lane->setWordWrap(true);
            lane->setResizeMode(QListView::Adjust);
            lane->setLayoutMode(QListView::Batched);
            lane->setBatchSize(100);
            lane->setVerticalScrollMode(QAbstractItemView::ScrollPerPixel);
            lane->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
            lane->setVerticalScrollBarPolicy(Qt::ScrollBarAlwaysOn);
            if (boardFirst_) {
                lane->setFrameShape(QFrame::NoFrame);
                lane->setSelectionMode(QAbstractItemView::ExtendedSelection);
                lane->setSpacing(2);
                auto* delegate = new WorkspaceLaneDelegate(lane);
                lane->setItemDelegate(delegate);
                pane->setStyleSheet(workspaceLaneStyle());
                workspaceLane->openProject = [this, proxy](const QModelIndex& visible) {
                    const auto source = proxy->mapToSource(visible);
                    if (!source.isValid()) return;
                    table_->selectionModel()->setCurrentIndex(source,
                        QItemSelectionModel::ClearAndSelect | QItemSelectionModel::Rows);
                    detailOpen_ = true;
                    updateDetailsPaneVisibility();
                };
                workspaceLane->selectVisibleProjects = [this, lane, proxy] {
                    selectBoardProjects(*lane, *proxy);
                };
                workspaceLane->keyboardSelectionChanged = [this, lane, proxy](bool preserveOtherLanes) {
                    if (!searchTimer_.isActive()) syncLaneSelection(*lane, *proxy, lane->currentIndex(), preserveOtherLanes);
                };
                workspaceLane->copySelection = [this, lane, proxy] {
                    if (searchTimer_.isActive()) return;
                    // The table's canonical selection is already global. Do
                    // not silently narrow it to the lane receiving Ctrl+C.
                    // A changed native lane selection is reconciled first.
                    std::vector<int> local, projected;
                    for (const auto& index : lane->selectionModel()->selectedIndexes()) {
                        const auto row = proxy->mapToSource(index);
                        if (row.isValid()) local.push_back(row.row());
                    }
                    for (const auto& row : table_->selectionModel()->selectedRows())
                        if (proxy->mapFromSource(row).isValid()) projected.push_back(row.row());
                    std::sort(local.begin(), local.end());
                    std::sort(projected.begin(), projected.end());
                    if (local != projected) syncLaneSelection(*lane, *proxy, lane->currentIndex());
                    copyProjectNames(table_->selectionModel()->selectedRows(), true);
                };
                if (keys[i] == Status::ready && delivery_) {
                    workspaceLane->deliveryState = [this, proxy](const QModelIndex& index)
                        -> std::optional<WorkspaceLaneView::InlineDelivery> {
                        const auto source = proxy->mapToSource(index);
                        const auto* project = source.isValid() ? model_->projectAt(source.row()) : nullptr;
                        if (!project || archivedView()) return std::nullopt;
                        const auto caption = pendingDelivery_.contains(project->id) ? QStringLiteral("交付中")
                            : unverifiedDelivery_.contains(project->id) ? QStringLiteral("待核对")
                            : failedDelivery_.contains(project->id) ? QStringLiteral("重试") : QStringLiteral("交付");
                        return WorkspaceLaneView::InlineDelivery{project->id, decode(project->name), caption,
                                                                 canQueueDelivery(*project)};
                    };
                    workspaceLane->deliver = [this](std::int64_t id) { queueDeliveryFor(id); };
                    delegate->deliverySpace = [workspaceLane](const QModelIndex& index) {
                        return workspaceLane->deliveryState(index) ? workspaceLane->actionWidth() + 5 : 0;
                    };
                }
            }
            auto* bar = lane->verticalScrollBar();
            bar->setFixedWidth(16);
            bar->setStyleSheet(QStringLiteral("QScrollBar::handle:vertical:disabled { background: transparent; }"));
            connect(bar, &QScrollBar::rangeChanged, bar, [bar](int minimum, int maximum) {
                bar->setEnabled(maximum > minimum);
            });
            bar->setEnabled(false);
            connect(lane, &QListView::clicked, this, [this, lane, proxy, workspaceLane](const QModelIndex& visible) {
                if (boardFirst_) {
                    if (!searchTimer_.isActive() && proxy->mapToSource(visible).isValid())
                        syncLaneSelection(*lane, *proxy, visible, workspaceLane->pointerPreservesOtherLanes());
                    return;
                }
                const auto source = proxy->mapToSource(visible);
                if (source.isValid()) {
                    table_->selectionModel()->setCurrentIndex(source,
                        QItemSelectionModel::ClearAndSelect | QItemSelectionModel::Rows);
                }
            });
            laneViews_[i] = lane;
            laneModels_[i] = proxy;
            column->addWidget(lane, 1);
            layout->addWidget(pane, 1);
        }
        projectViews_->addWidget(board);
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
    workbox::startup_perf::mark(workbox::startup_perf::Event::boardDone);
#endif
    }

    void selectBoardProjects(QListView& lane, const ProjectLaneModel& proxy)
    {
        if (!boardFirst_ || view_->currentIndex() != 1 || searchTimer_.isActive()) return;
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
        if (anonymousWordBoardSuspended_ || anonymousWordBoardRendering_) return;
#endif
        if (detailOpen_) {
            if (detailsProject_) {
                bool belongs = false;
                for (int row = 0; row < model_->rowCount(); ++row)
                    if (model_->projectAt(row)->id == *detailsProject_) {
                        belongs = proxy.mapFromSource(model_->index(row,0)).isValid();
                        break;
                    }
                if (!belongs) return;
            }
            lane.selectAll();
            syncLaneSelection(lane, proxy, lane.currentIndex());
            return;
        }
        // ProjectModel is the current filtered scope, without batch headings.
        // Selection is independent of materialization/scroll position.
        QItemSelection rows;
        if (model_->rowCount() > 0) rows.select(model_->index(0,0),model_->index(model_->rowCount()-1,0));
        const auto focused = proxy.mapToSource(lane.currentIndex());
        auto* selection = table_->selectionModel();
        {
            const QSignalBlocker block(selection);
            selection->select(rows,QItemSelectionModel::ClearAndSelect|QItemSelectionModel::Rows);
            selection->setCurrentIndex(focused.isValid() ? focused : model_->index(0,0),QItemSelectionModel::NoUpdate);
        }
        updateDetails();
    }

    QModelIndexList syncLaneSelection(QListView& lane, const ProjectLaneModel& proxy,
                                      const QModelIndex& preferred, bool preserveOtherLanes = false)
    {
        QModelIndexList mapped;
        QItemSelection rows;
        if (preserveOtherLanes && !detailOpen_) {
            for (const auto& selected : table_->selectionModel()->selectedRows())
                if (!proxy.mapFromSource(selected).isValid()) {
                    rows.select(selected,selected);
                    mapped.append(selected);
                }
        }
        for (const auto& index : lane.selectionModel()->selectedIndexes()) {
            const auto source = proxy.mapToSource(index);
            if (!source.isValid()) continue;
            rows.select(source, source);
            mapped.append(source);
        }
        const auto source = proxy.mapToSource(preferred);
        auto* selection = table_->selectionModel();
        {
            const QSignalBlocker block(selection);
            selection->select(rows, QItemSelectionModel::ClearAndSelect | QItemSelectionModel::Rows);
            selection->setCurrentIndex(source.isValid() ? source : mapped.value(0),
                                       QItemSelectionModel::NoUpdate);
        }
        updateDetails();
        return mapped;
    }

    void refreshBoardLanes()
    {
        if (!laneViews_[0]) return;
        const auto* selected = table_->selectionModel();
        const auto row = selected->currentIndex().row();
        const auto current = row >= 0 && selected->isRowSelected(row, {})
            ? model_->index(row, 0) : QModelIndex();
        const auto selectedRows = boardFirst_ ? selected->selectedRows() : QModelIndexList{};
        const std::array titles{QStringLiteral("待开发"), QStringLiteral("待交付"), QStringLiteral("已完成")};
        for (std::size_t i = 0; i < laneViews_.size(); ++i) {
            laneHeaders_[i]->setText(QStringLiteral("%1 · 当前 %2 项").arg(titles[i]).arg(laneModels_[i]->projectCount()));
            const auto projected = laneModels_[i]->mapFromSource(current);
            auto* selection = laneViews_[i]->selectionModel();
            if (boardFirst_) {
                const QSignalBlocker block(selection);
                QItemSelection rows;
                for (const auto& source : selectedRows) {
                    const auto index = laneModels_[i]->mapFromSource(source);
                    if (index.isValid()) rows.select(index, index);
                }
                selection->select(rows, QItemSelectionModel::ClearAndSelect);
                selection->setCurrentIndex(projected, QItemSelectionModel::NoUpdate);
            } else if (projected.isValid()) {
                selection->setCurrentIndex(projected, QItemSelectionModel::ClearAndSelect);
            } else {
                selection->clear();
            }
            if (boardFirst_) static_cast<WorkspaceLaneView*>(laneViews_[i])->scheduleDeliveryControls();
        }
    }

    std::optional<std::int64_t> selectedReceipt() const
    {
        const auto id = receiptFilter_->currentData().toLongLong();
        return id > 0 ? std::optional<std::int64_t>(id) : std::nullopt;
    }

    void updateReceiptFilter(const std::vector<IntakeReceiptBatch>& options)
    {
        const qlonglong id = receiptFilter_->currentData().toLongLong();
        QList<QPair<qlonglong, QString>> entries;
        for (auto iter = options.rbegin(); iter != options.rend(); ++iter) {
            entries.append({static_cast<qlonglong>(iter->id), decode(iter->label)});
        }
        if (id > 0 && std::none_of(entries.begin(), entries.end(), [id](const auto& e) {
                return e.first == id;
            })) {
            entries.append({id, QStringLiteral("回执 #%1（暂不可用）").arg(id)});
        }
        bool same = receiptFilter_->count() == entries.size() + 1;
        for (qsizetype i = 0; same && i < entries.size(); ++i) {
            const auto row = static_cast<int>(i) + 1;
            same = receiptFilter_->itemData(row).toLongLong() == entries[i].first &&
                receiptFilter_->itemText(row) == entries[i].second;
        }
        if (!same) {
            const QSignalBlocker block(receiptFilter_);
            receiptFilter_->clear();
            receiptFilter_->addItem(QStringLiteral("全部收件回执"), qlonglong{0});
            for (const auto& [key, label] : entries) receiptFilter_->addItem(label, key);
            receiptFilter_->setCurrentIndex(std::max(0, receiptFilter_->findData(id)));
        }
        receiptFilter_->setVisible(!entries.empty());
    }

    void updateCreatedFilter()
    {
        if (createdRange_ && createdRange_->unknownOnly) {
            createdFilter_->setText(QStringLiteral("日期未知"));
            createdFilter_->setToolTip(QStringLiteral("仅显示没有有效新增日期的项目"));
            return;
        }
        createdFilter_->setText(createdRange_ ? QStringLiteral("新增日期已筛选") : QStringLiteral("新增日期"));
        createdFilter_->setToolTip(createdRange_
            ? QStringLiteral("北京时间：%1 至 %2（含首尾）").arg(decode(createdRange_->first), decode(createdRange_->last))
            : QStringLiteral("按北京时间的项目新增日期筛选"));
    }

    void selectCreatedDates()
    {
        QDialog dialog(this);
        dialog.setWindowTitle(QStringLiteral("按新增日期筛选"));
        QFormLayout form(&dialog);
        QDateEdit first(&dialog), last(&dialog);
        first.setAccessibleName(QStringLiteral("新增开始日期"));
        last.setAccessibleName(QStringLiteral("新增结束日期"));
        const auto today = QDateTime::currentDateTimeUtc().addSecs(8 * 3600).date();
        for (auto* date : {&first, &last}) {
            date->setDisplayFormat(QStringLiteral("yyyy-MM-dd"));
            date->setDateRange(QDate(1, 1, 1), QDate(9999, 12, 31));
            date->setCalendarPopup(true);
        }
        const bool hasRange = createdRange_ && !createdRange_->unknownOnly;
        first.setDate(hasRange ? QDate::fromString(decode(createdRange_->first), Qt::ISODate) : today);
        last.setDate(hasRange ? QDate::fromString(decode(createdRange_->last), Qt::ISODate) : today);
        QCheckBox unknown(QStringLiteral("仅显示新增日期未知"), &dialog);
        unknown.setObjectName(QStringLiteral("createdDateUnknown"));
        unknown.setChecked(createdRange_ && createdRange_->unknownOnly);
        form.addRow(&unknown);
        form.addRow(QStringLiteral("开始日期"), &first);
        form.addRow(QStringLiteral("结束日期"), &last);
        QLabel explanation(QStringLiteral("按北京时间计算，包含首尾日期；不显示日期未知的项目。"), &dialog);
        form.addRow(&explanation);
        QDialogButtonBox actions(QDialogButtonBox::Cancel, &dialog);
        auto* apply = actions.addButton(QStringLiteral("应用"), QDialogButtonBox::AcceptRole);
        apply->setAccessibleName(QStringLiteral("应用新增日期"));
        auto* clear = actions.addButton(QStringLiteral("清除日期"), QDialogButtonBox::ResetRole);
        clear->setEnabled(createdRange_.has_value());
        form.addRow(&actions);
        const auto validate = [&] {
            first.setEnabled(!unknown.isChecked());
            last.setEnabled(!unknown.isChecked());
            apply->setEnabled(unknown.isChecked() || first.date() <= last.date());
        };
        connect(&unknown, &QCheckBox::toggled, &dialog, validate);
        connect(&first, &QDateEdit::dateChanged, &dialog, validate);
        connect(&last, &QDateEdit::dateChanged, &dialog, validate);
        connect(&actions, &QDialogButtonBox::accepted, &dialog, &QDialog::accept);
        connect(&actions, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
        connect(clear, &QPushButton::clicked, &dialog, [&] { dialog.done(2); });
        validate();
        const int decision = dialog.exec();
        if (decision == QDialog::Accepted)
            createdRange_ = unknown.isChecked() ? ProjectCreatedDateRange{{}, {}, true}
                : ProjectCreatedDateRange{first.date().toString(Qt::ISODate).toStdString(),
                                                     last.date().toString(Qt::ISODate).toStdString()};
        else if (decision == 2)
            createdRange_.reset();
        else
            return;
        searchTimer_.stop();
        updateCreatedFilter();
        reload();
    }

    std::optional<ProjectDueFilter> selectedDueFilter() const
    {
        if(dueFilter_->currentIndex()==0)return {};
        const std::array kinds{ProjectDueKind::overdue,ProjectDueKind::today,
                              ProjectDueKind::week,ProjectDueKind::unscheduled};
        const auto index=dueFilter_->currentIndex()-1;
        if(index<0||static_cast<std::size_t>(index)>=kinds.size())
            throw std::invalid_argument("无效的截止日期筛选。");
        return ProjectDueFilter{kinds[static_cast<std::size_t>(index)],QDate::currentDate().toString(Qt::ISODate).toStdString()};
    }

    void failDueScope()
    {
        dueReadFailed_=true;
        render(ProjectListing{});
        message_->setText(QStringLiteral("截止日期筛选读取失败，未沿用旧项目。请重新筛选。"));
    }

    void clearDueReadFailure()
    {
        if(!dueReadFailed_)return;
        dueReadFailed_=false;
        message_->setText(store_.canEdit()&&!importTrial_
            ? QStringLiteral("已加载原数据的内存副本。本次操作只影响这个窗口。")
            : QStringLiteral("此数据库未标记版本，暂仅浏览；不会修改原文件。"));
    }

    void reloadDueScope()
    {
        applyDueScope(++dueScopeGeneration_);
    }

    void applyDueScope(std::uint64_t generation)
    {
        if(generation!=dueScopeGeneration_)return;
        // A real modelReset callback may synchronously change the control.
        // Apply only the last scope after render, using current authority and
        // current filters, never a captured account, ID list or stale store.
        if(renderingProjectListing_) {
            deferredDueGeneration_=generation;
            return;
        }
        // Python clears the whole previous scope, not just the invisible IDs.
        // The canonical table selection drives every lane and old detail action.
        {const QSignalBlocker block(table_->selectionModel());table_->selectionModel()->clear();}
        updateDetails();
        if(generation==dueScopeGeneration_)reload(true);
    }

    bool reload(bool dueScopeChange=false)
    {
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
        // No synchronous callback from modelReset may nest another reset.
        // An adapter scope transition defers suspension until render returns.
        if(anonymousWordBoardRendering_)return false;
        if(anonymousWordBoardSuspended_) {
            render(ProjectListing{});
            return true;
        }
#endif
        const int selectedFilter = filter_->currentIndex();
        std::optional<Status> status;
        if (selectedFilter > 0) {
            status = statuses[selectedFilter - 1];
        }
        try {
            const auto search = search_->text().trimmed().toUtf8().toStdString();
            const auto archive = archivedView();
            const auto receipt = selectedReceipt();
            std::vector<std::string_view> taskIds;
            if (siteBoardTrial_) {
                taskIds.assign(siteBoardTrial_->taskIds.begin(), siteBoardTrial_->taskIds.end());
            }
            const SiteBoardScope scope{siteBoardTrial_ ? std::string_view(siteBoardTrial_->account) : std::string_view{},
                                       siteBoardTrial_ && siteBoardTrial_->complete, taskIds,
                                       siteBoardTrial_ ? siteBoardTrial_->sessionGeneration : std::nullopt};
            const auto* verifiedScope = siteBoardTrial_ ? &scope : nullptr;
            const auto* created = createdRange_ ? &*createdRange_ : nullptr;
            const auto due = selectedDueFilter();
            const auto* dueScope=due ? &*due : nullptr;
            const auto completed = verifiedScope && !archive ? store_.websiteCompletedProjectIds(scope)
                                                             : std::vector<std::int64_t>{};
            if (pendingDelivery_.empty() && unverifiedDelivery_.empty() && completed.empty()
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
                && anonymousWordBoardMasked_.empty()
#endif
                ) {
                render(store_.listProjects(search, status, archive, receipt, verifiedScope, created,dueScope));
                clearDueReadFailure();
                return true;
            }
            // A fresh snapshot can contain a later commit whose result this window
            // has not verified. Keep its display state (and status-filter counts)
            // pending until its own proof succeeds. Do not alter the snapshot.
            auto listing = store_.listProjects(search, std::nullopt, archive, receipt, verifiedScope, created,dueScope);
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
            // A different committed-but-unacknowledged op may be in this
            // fresh snapshot. Its card/materials are not presented by another
            // receipt, nor via later ordinary search/filter reload.
            std::erase_if(listing.projects,[&](const Project& p){
                if(!anonymousWordBoardMasked_.contains(p.id))return false;
                --listing.statusCounts[static_cast<std::size_t>(p.status)];
                return true;
            });
#endif
            for (auto& project : listing.projects) {
                if (std::binary_search(completed.begin(), completed.end(), project.id)) {
                    project.websiteCompleted = true;
                    --listing.statusCounts[static_cast<std::size_t>(project.status)];
                    ++listing.websiteCompletedCount;
                    continue;
                }
                if (project.status != Status::delivered ||
                    (!pendingDelivery_.contains(project.id) && !unverifiedDelivery_.contains(project.id))) continue;
                --listing.statusCounts[static_cast<std::size_t>(Status::delivered)];
                ++listing.statusCounts[static_cast<std::size_t>(Status::ready)];
                project.status = Status::ready;
                project.collaboration = SyncState::absent;
            }
            if (status) std::erase_if(listing.projects, [status](const Project& row) {
                return row.websiteCompleted || row.status != *status;
            });
            render(std::move(listing));
            clearDueReadFailure();
            return true;
        } catch (const std::exception& error) {
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
            if(isAnonymousWordBoard(source_)) {
                // A real SQLite failure during trial reload is a nonmodal
                // presentation failure, not an accepted empty result. Lock out
                // later ordinary search/filter until another verified adoption.
                anonymousWordBoardSuspended_=true;
                anonymousWordBoardMasked_.clear();
                (void)closeAnonymousWordDialogs(source_);
                loadedMaterialsProject_.reset();
                materialFiles_->clear();materialState_->clear();materialFiles_->hide();
                render(ProjectListing{});
                return false;
            }
#endif
#ifdef WORKBOX_CPP_XLSX_EXPORT_TRIAL
            if(projectTableDialog_)projectTableDialog_->invalidate();
#endif
#ifdef WORKBOX_CPP_MATERIAL_CHECK_TRIAL
            if(materialCheckDialog_)materialCheckDialog_->invalidate();
            if(emptyDeliveryReviewDialog_)emptyDeliveryReviewDialog_->reject();
            clearEmptyDeliveryReviewStatus();
#endif
            if(dueScopeChange||dueFilter_->currentIndex()!=0)failDueScope();
            else if (siteBoardTrial_) render(ProjectListing{});
            showError(this, QStringLiteral("无法刷新项目清单"), error);
            return false;
        }
    }

    void render(ProjectListing listing)
    {
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
    workbox::startup_perf::mark(workbox::startup_perf::Event::renderBegin);
#endif
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
        QScopedValueRollback<bool> rendering(anonymousWordBoardRendering_,true);
#endif
        QScopedValueRollback<bool> dueRenderGuard(renderingProjectListing_,true);
        const auto renderingDueGeneration=dueScopeGeneration_;
        updateReceiptFilter(listing.receiptOptions);
        auto* selectionModel = table_->selectionModel();
        std::unordered_set<std::int64_t> selectedIds;
        for (const auto& index : selectionModel->selectedRows()) {
            selectedIds.insert(model_->projectAt(index.row())->id);
        }
        const auto* current = model_->projectAt(selectionModel->currentIndex().row());
        const auto currentId = current ? current->id : 0;
        const int topRow = table_->rowAt(0);
        const auto* top = model_->projectAt(topRow);
        const auto topId = top ? top->id : 0;
        const int topOffset = top ? table_->rowViewportPosition(topRow) : 0;
        const int previousScroll = table_->verticalScrollBar()->value();

        {
            const QSignalBlocker blockSelection(selectionModel);
            model_->replace(std::move(listing.projects), selectedReceipt());
            if(renderingDueGeneration!=dueScopeGeneration_ || deferredDueGeneration_)selectedIds.clear();
            QItemSelection restored;
            QModelIndex firstSelected;
            QModelIndex currentIndex;
            QModelIndex topIndex;
            for (int row = 0; row < model_->rowCount(); ++row) {
                const auto id = model_->projectAt(row)->id;
                const auto index = model_->index(row, 0);
                if (selectedIds.contains(id)) {
                    restored.select(index, index);
                    if (!firstSelected.isValid()) {
                        firstSelected = index;
                    }
                }
                if (id == currentId) {
                    currentIndex = index;
                }
                if (id == topId) {
                    topIndex = index;
                }
            }
            selectionModel->select(restored, QItemSelectionModel::ClearAndSelect | QItemSelectionModel::Rows);
            selectionModel->setCurrentIndex(renderingDueGeneration!=dueScopeGeneration_ || deferredDueGeneration_ ? QModelIndex{}
                                            : currentIndex.isValid() ? currentIndex : firstSelected,
                                            QItemSelectionModel::NoUpdate);
            if (topIndex.isValid()) {
                table_->scrollTo(topIndex, QAbstractItemView::PositionAtTop);
                const int offset = table_->rowViewportPosition(topIndex.row()) - topOffset;
                table_->verticalScrollBar()->setValue(table_->verticalScrollBar()->value() + offset);
            } else {
                table_->verticalScrollBar()->setValue(previousScroll);
            }
        }

        QStringList counts;
        const auto total = std::accumulate(listing.statusCounts.begin(), listing.statusCounts.end(),
                                           listing.websiteCompletedCount);
        counts.append(QStringLiteral("共 %1 项").arg(total));
        for (std::size_t i = 0; i < statuses.size(); ++i) {
            counts.append(QStringLiteral("%1 %2").arg(statusName(statuses[i])).arg(listing.statusCounts[i]));
        }
        if (listing.websiteCompletedCount)
            counts.append(QStringLiteral("网页已完成 %1").arg(listing.websiteCompletedCount));
        counts_->setText(counts.join(QStringLiteral("  ·  ")));
        if (listing.receiptWarnings != 0) {
            counts_->setText(counts_->text() + QStringLiteral("  ·  有收件回执无法核实，保留已确认的批次依据"));
        }
        updateDetails();
        if(deferredDueGeneration_) {
            {const QSignalBlocker block(selectionModel);selectionModel->clear();}
            updateDetails();
            const auto generation=*deferredDueGeneration_;
            deferredDueGeneration_.reset();
            QTimer::singleShot(0,this,[this,generation]{applyDueScope(generation);});
        }
#ifdef WORKBOX_CPP_STARTUP_PERF_FIXTURE
    workbox::startup_perf::mark(workbox::startup_perf::Event::renderDone);
#endif
    }

    void updateDetails()
    {
        refreshBoardLanes();
        const auto* selectionModel = table_->selectionModel();
        const auto rows = selectionModel->selectedRows();
        detailEdit_->setVisible(rows.size() == 1);
        const auto* previewRow = rows.size() == 1 ? model_->projectAt(rows.first().row()) : nullptr;
        namePreviewAction_->setVisible(previewRow && mayPreviewProjectName(*previewRow));
#ifdef WORKBOX_CPP_XLSX_EXPORT_TRIAL
        projectTableAction_->setVisible(projectTableSelection().has_value());
#endif
        const bool historyAllowed=previewRow&&mayViewLocalHistory(*previewRow);
        historyAction_->setVisible(historyAllowed);
#ifdef WORKBOX_CPP_MATERIAL_CHECK_TRIAL
        const bool materialAllowed=previewRow&&mayCheckLocalMaterials(*previewRow);
        materialCheckAction_->setVisible(materialAllowed);
        const bool emptyAllowed=previewRow&&mayReviewEmptyDelivery(*previewRow);
        emptyDeliveryReviewAction_->setVisible(emptyAllowed);
        if(emptyDeliveryReviewStatusProject_&&(!emptyAllowed||emptyDeliveryReviewStatusProject_!=previewRow->id))
            clearEmptyDeliveryReviewStatus();
        if(emptyDeliveryReviewDialog_&&(!emptyAllowed||emptyDeliveryReviewProject_!=previewRow->id))
            emptyDeliveryReviewDialog_->reject();
        if(materialCheckDialog_&&(!materialAllowed||materialCheckDialog_->projectId()!=previewRow->id))
            materialCheckDialog_->invalidate();
#endif
        if(historyDialog_&&(!historyAllowed||historyDialog_->projectId()!=previewRow->id))
            historyDialog_->invalidate();
        selected_->setText(QStringLiteral("已选 %1 项").arg(rows.size()));
        target_->setEnabled(false);
        apply_->setEnabled(false);
        archiveAction_->setText(archivedView() ? QStringLiteral("恢复所选项目") : QStringLiteral("归档所选项目"));
        archiveAction_->setEnabled(false);
        if (deliveryAction_) deliveryAction_->setEnabled(selectedDeliveryProject() != nullptr);
        if (deliveryRecheck_) deliveryRecheck_->setEnabled(selectedRecheckProject() != 0);
        if (supplementalAction_) {
            const bool eligible = selectedSupplementalProject() > 0;
            supplementalAction_->setVisible(eligible);
            supplementalAction_->setEnabled(eligible && !supplementalBusy_);
        }
        if (rows.isEmpty()) {
            detailsProject_.reset();
            updateMaterials();
            details_->setText(QStringLiteral("选择项目查看摘要。按 Ctrl 或 Shift 可选择多项。"));
            detailMetadata_->clear();
            detailMetadata_->hide();
            return;
        }

        const auto focusedRow = selectionModel->currentIndex().row();
        const bool currentSelected = focusedRow >= 0 && selectionModel->isRowSelected(focusedRow, {});
        const auto& project = *model_->projectAt(currentSelected ? focusedRow : rows.first().row());
        detailsProject_ = project.id;
        updateMaterials();
        QStringList details{decode(project.name), project.websiteCompleted ? QStringLiteral("网页已完成")
                                                                           : statusName(project.status)};
        if (pendingDelivery_.contains(project.id)) details.append(QStringLiteral("后台交付中"));
        else if (unverifiedDelivery_.contains(project.id)) details.append(QStringLiteral("交付结果待核对，暂不重试"));
        else if (failedDelivery_.contains(project.id)) details.append(QStringLiteral("交付失败，可以重试"));
        const auto sync = syncStatusLabel(project.collaboration);
        if (!sync.isEmpty()) details.append(sync);
        if (!project.batchName.empty()) {
            details.append(QStringLiteral("批次  %1").arg(decode(project.batchName)));
        }
        if (!project.dueDate.empty()) {
            details.append(QStringLiteral("截止  %1").arg(decode(project.dueDate)));
        }
        if (project.originalSiteBinding) {
            const auto& binding = *project.originalSiteBinding;
            const auto original = siteResults_.find(project.id);
            if (original!=siteResults_.end() && project.status==Status::delivered &&
                    store_.latestDeliveryEventId(project.id)==original->second.first.event) {
                switch (original->second.second) {
                case TrialSiteState::pending: details.append(QStringLiteral("本机已交付，原站待确认")); break;
                case TrialSiteState::verified: details.append(QStringLiteral("原站已读回确认")); break;
                case TrialSiteState::review: details.append(QStringLiteral("原站结果待核对，不自动重发")); break;
                }
            }
            details.append(QStringLiteral("这是家任务编号  %1").arg(decode(binding.taskId)));
            details.append(QStringLiteral("绑定账号  %1").arg(decode(binding.accountUsername)));
            if (binding.workspaceRegistered.has_value())
                details.append(*binding.workspaceRegistered ? QStringLiteral("工作目录已登记")
                                                            : QStringLiteral("工作目录待建立"));
        }
        if (project.originalSiteBatch) {
            const auto& batch = *project.originalSiteBatch;
            details.append(QStringLiteral("原站批次  %1（%2）· 共 %3 项")
                .arg(decode(batch.label), decode(batch.id)).arg(static_cast<qlonglong>(batch.total)));
        }
        if (!project.receiptBatches.empty()) {
            QStringList receiptSummaries;
            const auto visibleCount = std::min<std::size_t>(project.receiptBatches.size(), 4);
            for (std::size_t i = 0; i < visibleCount; ++i) {
                const auto& batch = project.receiptBatches[i];
                receiptSummaries.append(QStringLiteral("#%1 共 %2 项")
                    .arg(static_cast<qlonglong>(batch.id)).arg(static_cast<qlonglong>(batch.total)));
            }
            if (visibleCount < project.receiptBatches.size()) receiptSummaries.append(QStringLiteral("…"));
            details.append(QStringLiteral("收件回执  ") + receiptSummaries.join(QStringLiteral("、")));
        }

        bool blocked = false;
        bool unresolvedDelivery = false;
        for (const auto& index : rows) {
            const auto& row = *model_->projectAt(index.row());
            blocked = blocked || row.blocked;
            unresolvedDelivery = unresolvedDelivery || row.collaboration == SyncState::pending ||
                                 row.collaboration == SyncState::review;
        }
        if (blocked) {
            details.append(QStringLiteral("所选项目中有工作目录需要恢复的项目。"));
        } else if (rows.size() > 500) {
            details.append(QStringLiteral("一次最多更新 500 项。"));
        } else if (!searchTimer_.isActive() && !delivery_) {
            target_->setEnabled(!importTrial_ && store_.canEdit() && !archivedView() && !unresolvedDelivery);
            apply_->setEnabled(!importTrial_ && store_.canEdit() && !archivedView() && !unresolvedDelivery);
            archiveAction_->setEnabled(!importTrial_ && store_.canEdit());
        }
        details_->setText(details.join(u'\n'));
        QString metadata = QStringLiteral("新增  %1").arg(projectAddedDay(decode(project.createdAt)));
        const auto note = decode(project.notePreview);
        if (!note.isEmpty()) {
            const auto preview = note.toUcs4();
            const auto bounded = preview.size() > 120 ? QString::fromUcs4(preview.constData(), 120) + u'…' : note;
            metadata += QStringLiteral("\n备注  %1").arg(bounded.simplified());
        }
        detailMetadata_->setText(metadata);
        detailMetadata_->show();
    }

    bool mayEditProjectDetails(const Project& project) const
    {
        return store_.canEdit() && !archivedView() && !project.blocked && !importTrial_ && !delivery_ &&
            !searchTimer_.isActive() && !pendingDelivery_.contains(project.id) &&
            !unverifiedDelivery_.contains(project.id) && project.collaboration != SyncState::pending &&
            project.collaboration != SyncState::review;
    }

    bool mayPreviewProjectName(const Project& project) const
    {
        return store_.canEdit() && !archivedView() && !project.blocked && !project.websiteCompleted && !searchTimer_.isActive();
    }

    bool mayViewLocalHistory(const Project& project) const
    {
        // This first slice deliberately cannot read any site-scoped board,
        // including after logout. ProjectStore also checks the full local
        // merge family against durable account/history associations.
        return !importTrial_&&!nativeSiteBoard_&&!siteBoardTrial_&&!delivery_&&
            !project.originalSiteBinding&&!searchTimer_.isActive();
    }

    const Project* selectedLocalHistoryProject() const
    {
        const auto selected=table_->selectionModel()->selectedRows();
        if(selected.size()!=1)return nullptr;
        const auto* project=model_->projectAt(selected.first().row());
        return project&&mayViewLocalHistory(*project)?project:nullptr;
    }

    void showProjectDeliveryHistory()
    {
        const auto* selected=selectedLocalHistoryProject();
        if(!selected||historyDialog_)return;
        const auto id=selected->id;
        auto* dialog=new DeliveryHistoryDialog(this,id,[this,id](auto day){
            const auto* current=selectedLocalHistoryProject();
            if(!current||current->id!=id)
                return ProjectDeliveryHistory{DeliveryHistoryState::restricted,{}};
            return store_.readLocalDeliveryHistory(id,std::move(day));
        });
        const auto* current=selectedLocalHistoryProject();
        if(!current||current->id!=id){delete dialog;return;}
        historyDialog_=dialog;
        dialog->open();
    }

#ifdef WORKBOX_CPP_XLSX_EXPORT_TRIAL
    std::optional<std::vector<std::int64_t>> projectTableSelection() const{
        if(!siteBoardTrial_||!siteBoardTrial_->complete||siteBoardTrial_->account.empty()||
           !siteBoardTrial_->sessionGeneration.value_or(0)||archivedView()||searchTimer_.isActive()||
           delivery_||view_->currentIndex()!=0)return {};
        auto rows=table_->selectionModel()->selectedRows();
        if(rows.empty()||rows.size()>500)return {};
        std::sort(rows.begin(),rows.end(),[](const auto& a,const auto& b){return a.row()<b.row();});
        std::vector<std::int64_t> ids;
        for(const auto& index:rows){
            const auto* p=model_->projectAt(index.row());
            if(!p||p->blocked||p->websiteCompleted||!p->originalSiteBinding||
               p->originalSiteBinding->accountUsername!=siteBoardTrial_->account||
               std::find(siteBoardTrial_->taskIds.begin(),siteBoardTrial_->taskIds.end(),p->originalSiteBinding->taskId)==siteBoardTrial_->taskIds.end())return {};
            ids.push_back(p->id);
        }
        return ids;
    }
    void showProjectTableExport(){
        const auto ids=projectTableSelection();
        if(!ids||projectTableDialog_)return;
        const auto verified=*siteBoardTrial_;
        const std::vector<std::string_view> tasks(verified.taskIds.begin(),verified.taskIds.end());
        const SiteBoardScope scope{verified.account,verified.complete,tasks,verified.sessionGeneration};
        const auto frozen=store_.freezeProjectExportSelection(scope,ProjectExportMode::selectedRows,*ids);
        if(!frozen){message_->setText(QStringLiteral("所选项目范围无法核对，未导出。"));return;}
        const auto caption=QStringLiteral("所选项目（%1项）").arg(ids->size()).toUtf8().toStdString();
        auto read=[this,frozen,caption]() -> std::optional<ProjectTablePayload>{
            if(!siteBoardTrial_||!siteBoardTrial_->complete||!siteBoardTrial_->sessionGeneration.value_or(0))return {};
            const auto& v=*siteBoardTrial_;
            const std::vector<std::string_view> tasks(v.taskIds.begin(),v.taskIds.end());
            const auto current=store_.readFrozenProjectExportSelection(*frozen,{v.account,v.complete,tasks,v.sessionGeneration},true);
            return current?makeProjectTableExport(*current,caption):std::nullopt;
        };
        auto payload=read();
        if(!payload){message_->setText(QStringLiteral("所选项目、旧轮次或批次无法核对，未导出。"));return;}
        const bool fixture=!nativeSiteBoard_&&verified.account=="fixture-export-a"&&
            source_.filename()=="fixture.sqlite"&&
            source_.parent_path().filename().string().starts_with("cpp-project-export-fixture-");
        projectTableDialog_=new ProjectTableExportDialog(this,std::move(*payload),std::move(read),source_,fixture);
        projectTableDialog_->open();
    }
#endif

#ifdef WORKBOX_CPP_MATERIAL_CHECK_TRIAL
    bool mayCheckLocalMaterials(const Project& project) const{
        return !importTrial_&&!nativeSiteBoard_&&!siteBoardTrial_&&!delivery_&&!archivedView()&&
            !searchTimer_.isActive()&&!project.blocked&&!project.websiteCompleted&&!project.originalSiteBinding&&
            source_.filename()=="fixture.sqlite"&&
            source_.parent_path().filename().string().starts_with("cpp-material-check-fixture-");
    }
    const Project* selectedMaterialCheckProject()const{
        const auto rows=table_->selectionModel()->selectedRows();
        if(rows.size()!=1)return nullptr;
        const auto* p=model_->projectAt(rows.first().row());
        return p&&mayCheckLocalMaterials(*p)?p:nullptr;
    }
    void showLocalMaterialCheck(){
        const auto* selected=selectedMaterialCheckProject();
        if(!selected||materialCheckDialog_)return;
        const auto id=selected->id;
        const auto root=source_.parent_path().u8string();
        const auto guard=store_.readLocalMaterialCheckPlan(id,{reinterpret_cast<const char*>(root.data()),root.size()});
        if(guard.state!=MaterialPlanState::ready){
            message_->setText(QStringLiteral("项目材料检查未获匿名范围证明或登记无法核对。"));return;
        }
        materialCheckDialog_=new MaterialCheckDialog(this,source_,id,[this,id]{
            const auto* current=selectedMaterialCheckProject();return current&&current->id==id;
        });
        materialCheckDialog_->open();
    }
    bool mayReviewEmptyDelivery(const Project& p) const{
        return mayCheckLocalMaterials(p)&&p.status!=Status::delivered&&
            p.collaboration!=SyncState::pending&&p.collaboration!=SyncState::review;
    }
    const Project* selectedEmptyDeliveryProject()const{
        const auto* p=selectedMaterialCheckProject();return p&&mayReviewEmptyDelivery(*p)?p:nullptr;
    }
    void clearEmptyDeliveryReviewStatus(){
        // Do not erase an unrelated ordinary-window status message.
        if(message_&&emptyDeliveryReviewStatusProject_&&message_->text()==emptyDeliveryReviewLastStatus_)
            message_->clear();
        emptyDeliveryReviewStatusProject_=0;emptyDeliveryReviewLastStatus_.clear();
    }
    void setEmptyDeliveryReviewStatus(std::int64_t id,QString text){
        emptyDeliveryReviewStatusProject_=id;emptyDeliveryReviewLastStatus_=std::move(text);
        message_->setText(emptyDeliveryReviewLastStatus_);
    }
    void showEmptyDeliveryReview(){
        using State=EmptyDeliveryReviewState;
        const auto* selected=selectedEmptyDeliveryProject();
        if(!selected||emptyDeliveryReviewDialog_)return;
        const auto id=selected->id;
        const auto root=source_.parent_path().u8string();
        const auto guard=store_.readLocalEmptyDeliveryPlan(id,{reinterpret_cast<const char*>(root.data()),root.size()});
        auto status=[this,id](State state){
            switch(state){
            case State::restricted:setEmptyDeliveryReviewStatus(id,QStringLiteral("项目范围或身份无法核对，未交付。"));break;
            case State::recorded:setEmptyDeliveryReviewStatus(id,QStringLiteral("项目已有登记材料、ZIP或历史确认，请核对；未交付。"));break;
            case State::directoryEntries:setEmptyDeliveryReviewStatus(id,QStringLiteral("当前目录有文件或其他待核查条目，未交付。"));break;
            case State::changed:setEmptyDeliveryReviewStatus(id,QStringLiteral("核查期间范围或材料已变化，请重新核查；未交付。"));break;
            case State::observedEmpty:setEmptyDeliveryReviewStatus(id,QStringLiteral("当前仅观察为空；没有安全写回权限，未交付。"));break;
            default:setEmptyDeliveryReviewStatus(id,QStringLiteral("无法核对登记或工作目录，未交付。"));break;
            }
        };
        if(guard.state!=EmptyDeliveryPlanState::ready){
            status(guard.state==EmptyDeliveryPlanState::restricted?State::restricted:
                   guard.state==EmptyDeliveryPlanState::recorded?State::recorded:State::unavailable);
            return;
        }
        const auto first=reviewAnonymousEmptyDelivery(source_,id);
        if(first.state!=State::observedEmpty){status(first.state);return;}
        if(first.plan!=guard){status(State::changed);return;}
        QMessageBox box(QMessageBox::Question,QStringLiteral("无文件交付核查"),
            QStringLiteral("项目 #%1：当前仅观察到已登记目录为空。\n"
                           "本版本仅支持只读核查，尚未交付。再次核查不代表确认交付，不会生成归档、计入文件交付统计或提交网页。")
                .arg(static_cast<qlonglong>(id)),QMessageBox::Yes|QMessageBox::Cancel,this);
        box.setObjectName("emptyDeliveryReviewDialog");box.setTextFormat(Qt::PlainText);
        box.button(QMessageBox::Yes)->setText(QStringLiteral("再次核查"));
        box.button(QMessageBox::Cancel)->setText(QStringLiteral("取消"));
        box.setDefaultButton(QMessageBox::Cancel);box.setEscapeButton(QMessageBox::Cancel);
        emptyDeliveryReviewProject_=id;emptyDeliveryReviewDialog_=&box;
        const int answer=box.exec();
        emptyDeliveryReviewDialog_.clear();emptyDeliveryReviewProject_=0;
        const auto* current=selectedEmptyDeliveryProject();
        if(!current||current->id!=id){clearEmptyDeliveryReviewStatus();return;}
        if(answer!=QMessageBox::Yes){setEmptyDeliveryReviewStatus(id,QStringLiteral("已取消无文件核查，未交付。"));return;}
        const auto second=reviewAnonymousEmptyDelivery(source_,id);
        if(second.state!=State::observedEmpty){status(second.state);return;}
        // Never retain an "empty" result across observed directory, registration
        // or authority changes. No write is attempted even on a matching result.
        status(first==second?State::observedEmpty:State::changed);
    }
#endif

    void previewProjectName()
    {
        const auto selected = table_->selectionModel()->selectedRows();
        if (selected.size() != 1 || searchTimer_.isActive() || namePreviewDialog_) return;
        const auto* row = model_->projectAt(selected.first().row());
        if (!row || !mayPreviewProjectName(*row)) return;
        const auto sourceId = row->id;
        QDialog dialog(this);
        namePreviewDialog_ = &dialog;
        dialog.setObjectName(QStringLiteral("projectNamePreviewDialog"));
        dialog.setWindowTitle(QStringLiteral("合并候选预览"));
        dialog.resize(520, 320);
        QVBoxLayout layout(&dialog);
        QLabel source(QStringLiteral("来源项目 #%1：%2").arg(sourceId).arg(decode(row->name)), &dialog);
        source.setTextFormat(Qt::PlainText);
        source.setWordWrap(true);
        layout.addWidget(&source);
        QHBoxLayout search;
        QLineEdit input(&dialog);
        input.setObjectName(QStringLiteral("projectNamePreviewInput"));
        input.setPlaceholderText(QStringLiteral("输入想并入的项目名称"));
        input.setAccessibleName(QStringLiteral("候选项目名称"));
        input.setMaxLength(480);
        QPushButton lookup(QStringLiteral("查找"), &dialog);
        lookup.setObjectName(QStringLiteral("projectNamePreviewLookup"));
        lookup.setEnabled(false);
        search.addWidget(&input, 1);
        search.addWidget(&lookup);
        layout.addLayout(&search);
        QLabel status(QStringLiteral("仅预览，不会修改或合并项目。"), &dialog);
        status.setWordWrap(true);
        status.setTextFormat(Qt::PlainText);
        layout.addWidget(&status);
        QTreeWidget results(&dialog);
        results.setObjectName(QStringLiteral("projectNamePreviewCandidates"));
        results.setHeaderLabels({QStringLiteral("原项目名"), QStringLiteral("项目 ID"), QStringLiteral("状态")});
        results.setRootIsDecorated(false);
        results.setSelectionMode(QAbstractItemView::NoSelection);
        results.header()->setSectionResizeMode(0, QHeaderView::Stretch);
        results.header()->setSectionResizeMode(1, QHeaderView::ResizeToContents);
        results.header()->setSectionResizeMode(2, QHeaderView::ResizeToContents);
        layout.addWidget(&results, 1);
        auto refresh = [&] {
            results.clear();
            try {
                std::vector<std::string_view> tasks;
                if (siteBoardTrial_) tasks.assign(siteBoardTrial_->taskIds.begin(), siteBoardTrial_->taskIds.end());
                const SiteBoardScope scope{siteBoardTrial_ ? std::string_view(siteBoardTrial_->account) : std::string_view{},
                                           siteBoardTrial_ && siteBoardTrial_->complete, tasks,
                                           siteBoardTrial_ ? siteBoardTrial_->sessionGeneration : std::nullopt};
                const auto answer = store_.previewNormalizedProjectName(sourceId, input.text().toUtf8().toStdString(),
                                                                         siteBoardTrial_ ? &scope : nullptr);
                if (!answer) {
                    status.setText(QStringLiteral("当前项目不能预览。没有修改任何项目。"));
                    return;
                }
                const auto completed = siteBoardTrial_ ? store_.websiteCompletedProjectIds(scope)
                                                       : std::vector<std::int64_t>{};
                for (const auto& hit : answer->candidates) {
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
                    if(anonymousWordBoardMasked_.contains(hit.id))continue;
#endif
                    if (std::binary_search(completed.begin(), completed.end(), hit.id)) continue;
                    new QTreeWidgetItem(&results, {decode(hit.name), QString::number(hit.id),
                            hit.blocked ? QStringLiteral("不可并入") : QStringLiteral("待核对")});
                }
                if (!answer->complete)
                    status.setText(QStringLiteral("部分名称无法核对，不能确认是否同名。"));
                else if (results.topLevelItemCount() == 0)
                    status.setText(QStringLiteral("当前范围未见同名候选。没有修改任何项目。"));
                else
                    status.setText(QStringLiteral("仅预览。名称一致也不会自动合并。"));
            } catch (const std::exception&) {
                status.setText(QStringLiteral("暂时无法核对候选。没有修改任何项目。"));
            }
        };
        connect(&lookup, &QPushButton::clicked, &dialog, refresh);
        connect(&input, &QLineEdit::textChanged, &dialog, [&](const QString& value) {
            results.clear();
            lookup.setEnabled(!value.trimmed().isEmpty());
            status.setText(QStringLiteral("仅预览，不会修改或合并项目。"));
        });
        QDialogButtonBox actions(QDialogButtonBox::Close, &dialog);
        actions.button(QDialogButtonBox::Close)->setText(QStringLiteral("关闭"));
        connect(&actions, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
        layout.addWidget(&actions);
        input.setFocus();
        lookup.setDefault(true);
        dialog.exec();
        namePreviewDialog_ = nullptr;
    }

    void editProjectDetails()
    {
        const auto selected = table_->selectionModel()->selectedRows();
        if (selected.size() != 1 || searchTimer_.isActive()) return;
        const auto* row = model_->projectAt(selected.first().row());
        if (!row) return;
        const auto id = row->id;
        const auto title = decode(row->name);
        const bool editable = mayEditProjectDetails(*row);
        try {
            const auto original = store_.readProjectDetails(id);
            ProjectDetailsDialog dialog(this);
            dialog.setWindowTitle(QStringLiteral("备注与截止日期"));
            dialog.resize(490, 320);
            QFormLayout form(&dialog);
            QLabel heading(title, &dialog);
            heading.setTextFormat(Qt::PlainText);
            heading.setWordWrap(true);
            form.addRow(&heading);
            QPlainTextEdit notes(&dialog);
            notes.setObjectName(QStringLiteral("projectDetailsNotes"));
            notes.setAccessibleName(QStringLiteral("项目备注"));
            notes.setPlaceholderText(QStringLiteral("最多 10,000 个字符"));
            notes.setPlainText(decode(original.notes));
            notes.setReadOnly(!editable);
            form.addRow(QStringLiteral("项目备注"), &notes);
            QLineEdit due(original.dueDate ? decode(*original.dueDate) : QString{}, &dialog);
            due.setObjectName(QStringLiteral("projectDetailsDueDate"));
            due.setAccessibleName(QStringLiteral("截止日期"));
            due.setPlaceholderText(QStringLiteral("YYYY-MM-DD；留空则无截止日期"));
            due.setReadOnly(!editable);
            form.addRow(QStringLiteral("截止日期"), &due);
            QLabel scope(editable ? QStringLiteral("仅更新当前窗口，不写入原数据库。")
                                  : QStringLiteral("当前项目仅可查看，不能编辑。"), &dialog);
            scope.setWordWrap(true);
            form.addRow(&scope);
            QLabel error(&dialog);
            error.setObjectName(QStringLiteral("projectDetailsError"));
            error.setTextFormat(Qt::PlainText);
            error.setWordWrap(true);
            form.addRow(&error);
            if (editable) {
                connect(&notes, &QPlainTextEdit::textChanged, &error, &QLabel::clear);
                connect(&due, &QLineEdit::textChanged, &error, &QLabel::clear);
            }
            const auto originalNotes = notes.toPlainText();
            const auto originalDue = due.text();
            if (editable) dialog.hasUnsavedChanges = [&] {
                return notes.toPlainText() != originalNotes || due.text() != originalDue;
            };
            QDialogButtonBox actions(editable ? QDialogButtonBox::Cancel : QDialogButtonBox::Close, &dialog);
            actions.button(editable ? QDialogButtonBox::Cancel : QDialogButtonBox::Close)
                ->setText(editable ? QStringLiteral("取消") : QStringLiteral("关闭"));
            connect(&actions, &QDialogButtonBox::rejected, &dialog, &ProjectDetailsDialog::reject);
            if (editable) {
                auto* save = actions.addButton(QStringLiteral("保存"), QDialogButtonBox::AcceptRole);
                save->setObjectName(QStringLiteral("projectDetailsSave"));
                connect(save, &QPushButton::clicked, &dialog, [&] {
                    try {
                        const auto rows = table_->selectionModel()->selectedRows();
                        const auto* current = rows.size() == 1 ? model_->projectAt(rows.first().row()) : nullptr;
                        if (!current || current->id != id || !mayEditProjectDetails(*current))
                            throw std::runtime_error("项目状态已改变，请关闭后重新打开。");
                        const auto stored = store_.readProjectDetails(id);
                        if (stored.notes != original.notes || stored.dueDate != original.dueDate)
                            throw std::runtime_error("备注或日期已更新，请关闭后重新打开。");
                        const auto entered = notes.toPlainText();
                        ProjectDetails values{entered == originalNotes ? original.notes : entered.toUtf8().toStdString(),
                            due.text().isEmpty() ? std::nullopt : std::optional{due.text().toUtf8().toStdString()}};
                        if (values.notes != original.notes || values.dueDate != original.dueDate)
                            store_.updateProjectDetails(id, values);
                        dialog.accept();
                    } catch (const std::exception& failure) {
                        error.setText(QString::fromUtf8(failure.what()));
                    }
                });
            }
            form.addRow(&actions);
            if (dialog.exec() == QDialog::Accepted) reload();
        } catch (const std::exception& failure) {
            QMessageBox::warning(this, QStringLiteral("无法打开项目详情"), QString::fromUtf8(failure.what()));
        }
    }

    void closeBoardDetails()
    {
        if (!detailOpen_ || view_->currentIndex() == 0) return;
        const auto current = table_->currentIndex().siblingAtColumn(0);
        detailOpen_ = false;
        updateDetailsPaneVisibility();
        for (std::size_t i = 0; current.isValid() && i < laneViews_.size(); ++i) {
            auto* lane = laneViews_[i];
            if (!lane || !lane->isVisible() || !laneModels_[i] ||
                !laneModels_[i]->mapFromSource(current).isValid()) continue;
            lane->setFocus(Qt::OtherFocusReason);
            return;
        }
        search_->setFocus(Qt::OtherFocusReason);
    }

    void copyProjectNames(QModelIndexList selected, bool startFromBoard)
    {
        if (searchTimer_.isActive()) return;
        std::sort(selected.begin(), selected.end(), [](const auto& a, const auto& b) {
            return a.row() < b.row();
        });
        QStringList names;
        std::vector<std::int64_t> pending;
        for (const auto& index : selected) {
            if (!index.isValid() || index.model() != model_) continue;
            const auto* project = model_->projectAt(index.row());
            if (!project) continue;
            names.append(decode(project->name));
            if (!project->websiteCompleted && project->status == Status::pending) pending.push_back(project->id);
        }
        if (names.isEmpty()) return;
        QApplication::clipboard()->setText(names.join(u'\n'));
        if (!startFromBoard || pending.empty()) return;

        const auto blocked = importTrial_ || delivery_ || !store_.canEdit() || archivedView() ||
                             searchTimer_.isActive() || pending.size() > 500;
        if (blocked) {
            message_->setText(QStringLiteral("已复制名称，但未更新试验副本状态。请核对后重试。"));
            return;
        }
        try {
            const auto started = store_.startCopiedProjects(pending);
            if (!started.empty()) reload();
            if (started.size() == pending.size()) {
                message_->setText(QStringLiteral("已复制名称，%1 个待开发项目在本窗口标为开发中；未同步网页。")
                    .arg(started.size()));
            } else {
                message_->setText(QStringLiteral("已复制名称；本窗口更新 %1 项，有 %2 项未开工。未同步网页。")
                    .arg(started.size()).arg(pending.size() - started.size()));
            }
        } catch (const std::exception&) {
            message_->setText(QStringLiteral("已复制名称，但未更新试验副本状态。请核对后重试。"));
        }
    }

    void applyStatus()
    {
        const auto rows = table_->selectionModel()->selectedRows();
        if (importTrial_ || delivery_ || !store_.canEdit() || archivedView() || searchTimer_.isActive() ||
                rows.isEmpty() || rows.size() > 500) {
            return;
        }
        const auto target = statuses[target_->currentIndex()];
        std::vector<std::int64_t> selectedIds;
        std::vector<std::int64_t> deliveredIds;
        selectedIds.reserve(rows.size());
        for (const auto& index : rows) {
            const auto& project = *model_->projectAt(index.row());
            if (project.blocked) {
                return;
            }
            selectedIds.push_back(project.id);
            if (project.status == Status::delivered) {
                deliveredIds.push_back(project.id);
            }
        }
        if (!deliveredIds.empty()) {
            const auto answer = QMessageBox::question(this, QStringLiteral("重设已交付项目状态"),
                QStringLiteral("将选中的 %1 个项目设为「%2」？其中 %3 个项目已交付。\n\n"
                               "继续操作会清除当前的交付确认，历史交付记录保留。")
                    .arg(selectedIds.size()).arg(statusName(target)).arg(deliveredIds.size()),
                QMessageBox::Yes | QMessageBox::No, QMessageBox::No);
            if (answer != QMessageBox::Yes) {
                return;
            }
        }

        try {
            store_.setProjectStatus(selectedIds, target, deliveredIds);
        } catch (const std::exception& error) {
            showError(this, QStringLiteral("批量状态未更新"), error);
            return;
        }
        searchTimer_.stop();
        reload();
        message_->setText(QStringLiteral("已在本窗口将 %1 个项目设为「%2」。")
            .arg(selectedIds.size()).arg(statusName(target)));
    }

    void applyArchive()
    {
        if (importTrial_ || !archiveAction_->isEnabled() || !store_.canEdit() || searchTimer_.isActive()) {
            return;
        }
        const auto rows = table_->selectionModel()->selectedRows();
        if (rows.isEmpty() || rows.size() > 500) {
            return;
        }
        std::vector<std::int64_t> ids;
        ids.reserve(rows.size());
        for (const auto& index : rows) {
            const auto* project = model_->projectAt(index.row());
            if (!project || project->blocked) return;
            ids.push_back(project->id);
        }
        const bool archive = !archivedView();
        try {
            store_.setProjectArchived(ids, archive);
        } catch (const std::exception& error) {
            showError(this, QStringLiteral("未能更新归档状态"), error);
            return;
        }
        reload();
        message_->setText(archive ? QStringLiteral("已在本窗口归档 %1 个项目。").arg(ids.size())
                                  : QStringLiteral("已在本窗口恢复 %1 个项目。").arg(ids.size()));
    }

    ProjectStore store_;
    std::filesystem::path source_;
    std::optional<DeliveryQueue> delivery_;
    DeliveryTrialObserver observeDelivery_;
    DeliveryTrialContinuation afterVerified_;
    SupplementalTrialActions supplemental_;
    bool supplementalBusy_{};
    std::unordered_map<std::int64_t, std::pair<VerifiedTrialDelivery,TrialSiteState>> siteResults_;
    int nextProbeAttempt_ = 0;
    std::unordered_map<std::int64_t, PendingDelivery> pendingDelivery_;
    std::unordered_set<std::int64_t> failedDelivery_;
    std::unordered_map<std::int64_t, DeliveryProof> unverifiedDelivery_;
    std::array<int, 2> deliveryTotals_{};
    QTimer deliveryTimer_;
    QTimer recheckTimer_;
    std::future<std::unique_ptr<ProjectStore>> recheckResult_;
    std::int64_t recheckProject_{};
    std::uint64_t snapshotEpoch_{}, recheckEpoch_{};
    QTimer searchTimer_;
    QSettings settings_{QSettings::IniFormat, QSettings::UserScope,
                        QStringLiteral("WorkBox"), QStringLiteral("CppPrototype")};
    QTimer scaleTimer_;
    QFont baseFont_;
    int baseRowHeight_{};
    int activeScale_{defaultFontScale};
    QSlider* scale_{};
    QLabel* scalePreview_{};
    QLineEdit* search_{};
    QToolButton* createdFilter_{};
    std::optional<ProjectCreatedDateRange> createdRange_;
    QComboBox* filter_{};
    QComboBox* archiveFilter_{};
    QComboBox* receiptFilter_{};
    QComboBox* dueFilter_{};
    bool dueReadFailed_=false;
    bool renderingProjectListing_=false;
    std::uint64_t dueScopeGeneration_{};
    std::optional<std::uint64_t> deferredDueGeneration_;
    QComboBox* view_{};
    QStackedWidget* projectViews_{};
    QWidget* detailsPane_{};
    bool boardFirst_{};
#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
    bool anonymousWordBoardSuspended_{},anonymousWordBoardRendering_{};
    std::unordered_set<std::int64_t> anonymousWordBoardMasked_;
#endif
    bool importTrial_{};
    bool nativeSiteBoard_{};
    workbox::original_site::ReadOnlySnapshotSession nativeRead_;
    std::optional<SiteBoardScopeTrial> siteBoardTrial_;
    std::optional<std::uint64_t> newestSiteBoardGeneration_;
    bool detailOpen_{};
    std::array<QLabel*, 3> laneHeaders_{};
    std::array<QListView*, 3> laneViews_{};
    std::array<ProjectLaneModel*, 3> laneModels_{};
    QLabel* counts_{};
    QTableView* table_{};
    ProjectModel* model_{};
    QLabel* selected_{};
    QLabel* details_{};
    QPushButton* detailEdit_{};
    QPushButton* namePreviewAction_{};
    QPushButton* historyAction_{};
    QPointer<DeliveryHistoryDialog> historyDialog_;
#ifdef WORKBOX_CPP_MATERIAL_CHECK_TRIAL
    QPushButton* materialCheckAction_{};
    QPointer<MaterialCheckDialog> materialCheckDialog_;
    QPushButton* emptyDeliveryReviewAction_{};
    QPointer<QMessageBox> emptyDeliveryReviewDialog_;
    std::int64_t emptyDeliveryReviewProject_{};
    std::int64_t emptyDeliveryReviewStatusProject_{};
    QString emptyDeliveryReviewLastStatus_;
#endif
    QDialog* namePreviewDialog_{}; // Borrowed only while its modal event loop is running.
#ifdef WORKBOX_CPP_XLSX_EXPORT_TRIAL
    QPushButton* projectTableAction_{};
    QPointer<ProjectTableExportDialog> projectTableDialog_;
#endif
    QLabel* detailMetadata_{};
    QLabel* materialState_{};
    QTreeWidget* materialFiles_{};
    std::optional<std::int64_t> detailsProject_;
    std::optional<std::int64_t> loadedMaterialsProject_;
    QComboBox* target_{};
    QPushButton* apply_{};
    QPushButton* archiveAction_{};
    QPushButton* deliveryAction_{};
    QPushButton* deliveryRecheck_{};
    QPushButton* supplementalAction_{};
    QLabel* deliveryNotice_{};
    QLabel* message_{};
};
}

namespace workbox::prototype {

bool attachBoardWordFilePicker(QWidget& window,BoardWordFileProvider provide)
{
    if(!provide || !dynamic_cast<PrototypeWindow*>(&window) || window.findChild<QToolButton*>("boardWordFilePicker")) return false;
    auto* header=window.findChild<QFrame*>("workspaceNavigation");
    auto* nav=header?qobject_cast<QHBoxLayout*>(header->layout()):nullptr;
    if(!nav) return false;
    auto* button=new QToolButton(header);
    button->setObjectName("boardWordFilePicker");
    button->setText(QStringLiteral("选择 Word…"));
    button->setToolTip(QStringLiteral("选择一份 Word，核对所属项目后收件；原件保留"));
    button->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    button->setIcon(window.style()->standardIcon(QStyle::SP_DialogOpenButton));
    button->setAutoRaise(true);
    nav->addWidget(button);
    QObject::connect(button,&QToolButton::clicked,&window,[&window,provide=std::move(provide)] {
        if(window.findChild<QFileDialog*>("boardWordFileDialog")) return;
        auto review=provide();
        if(!review || !review->offer) return;
#ifdef _WIN32
        const auto dir=QString::fromStdWString(review->initialDirectory.native());
#else
        const auto dir=QString::fromStdString(review->initialDirectory.string());
#endif
        auto* dialog=new QFileDialog(&window,QStringLiteral("选择要收进项目的 Word；原件保留"),dir,
                                     QStringLiteral("Word 文档 (*.docx)"));
        dialog->setObjectName("boardWordFileDialog");
        dialog->setAttribute(Qt::WA_DeleteOnClose);
        dialog->setFileMode(QFileDialog::ExistingFile);
        dialog->setAcceptMode(QFileDialog::AcceptOpen);
        dialog->setSupportedSchemes({QStringLiteral("file")});
        QObject::connect(dialog,&QDialog::accepted,dialog,[dialog,offer=std::move(review->offer)]{
            const auto files=dialog->selectedUrls();
            if(files.size()==1 && files.front().isLocalFile()) offer(files.front());
        });
        static_cast<QDialog*>(dialog)->open();
    });
    return true;
}

std::unique_ptr<QWidget> createPrototypeWindow(const std::filesystem::path& source,PrototypeLayout layout,
                                              BoardWordFileProvider wordFiles)
{
    auto window=std::make_unique<PrototypeWindow>(source,DeliveryQueue::Archive{},DeliveryTrialObserver{},
                                                  DeliveryTrialWake::poll,nullptr,layout);
    if(wordFiles && !attachBoardWordFilePicker(*window,std::move(wordFiles)))
        throw std::invalid_argument("Word intake needs the board layout");
    return window;
}

std::unique_ptr<QWidget> createImportTrialWindow(const std::filesystem::path& source)
{
    return std::make_unique<PrototypeWindow>(source, DeliveryQueue::Archive{}, DeliveryTrialObserver{},
                                             DeliveryTrialWake::poll, nullptr, PrototypeLayout::boardFirst, true);
}

bool refreshImportTrialWindow(QWidget& window, std::int64_t expectedProject)
{
    auto* prototype = dynamic_cast<PrototypeWindow*>(&window);
    return prototype && prototype->refreshImportTrial(expectedProject);
}

bool selectNativeSiteBoardAccount(QWidget& window, std::uint64_t generation, const original_site::Account& actor)
{
    auto* prototype = dynamic_cast<PrototypeWindow*>(&window);
    return prototype && prototype->selectNativeSiteAccount(generation, actor);
}

std::optional<original_site::ReadOnlySnapshotSession::Ticket> beginNativeSiteBoardRead(QWidget& window)
{
    auto* prototype = dynamic_cast<PrototypeWindow*>(&window);
    return prototype ? prototype->beginNativeSiteRead() : std::nullopt;
}

bool finishNativeSiteBoardRead(QWidget& window, original_site::ReadOnlySnapshotSession::Ticket ticket,
    const original_site::Account& before, const original_site::Snapshot& snapshot, const original_site::Account& after,
    bool complete)
{
    auto* prototype = dynamic_cast<PrototypeWindow*>(&window);
    return prototype && prototype->finishNativeSiteRead(ticket, before, snapshot, after, complete);
}

bool revokeNativeSiteBoardAccount(QWidget& window)
{
    auto* prototype = dynamic_cast<PrototypeWindow*>(&window);
    return prototype && prototype->revokeNativeSiteAccount();
}

std::unique_ptr<QWidget> createSiteBoardScopeTrialWindow(const std::filesystem::path& source,
                                                         SiteBoardScopeTrial scope)
{
    return std::make_unique<PrototypeWindow>(source, DeliveryQueue::Archive{}, DeliveryTrialObserver{},
        DeliveryTrialWake::poll, nullptr, PrototypeLayout::boardFirst, false, DeliveryTrialContinuation{},
        SupplementalTrialActions{}, std::move(scope));
}

bool refreshSiteBoardScopeTrialWindow(QWidget& window, SiteBoardScopeTrial scope)
{
    auto* prototype = dynamic_cast<PrototypeWindow*>(&window);
    return prototype && prototype->refreshSiteBoardScopeTrial(std::move(scope));
}

#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
AnonymousWordBoardSuspend suspendAnonymousWordBoardWindow(QWidget& window,const std::filesystem::path& source,
    SiteBoardScopeTrial restricted)
{
    auto* board=dynamic_cast<PrototypeWindow*>(&window);
    return board?board->suspendAnonymousWordBoard(source,std::move(restricted)):AnonymousWordBoardSuspend::invalid;
}

bool closeAnonymousWordBoardDialogs(QWidget& window,const std::filesystem::path& source)
{
    auto* board=dynamic_cast<PrototypeWindow*>(&window);
    return board && board->closeAnonymousWordDialogs(source);
}

bool adoptAnonymousWordBoardSnapshot(QWidget& window,const std::filesystem::path& source,
    SiteBoardScopeTrial scope,ProjectStore&& snapshot,const std::vector<std::int64_t>& maskedProjects)
{
    auto* board=dynamic_cast<PrototypeWindow*>(&window);
    return board && board->adoptAnonymousWordBoard(source,std::move(scope),std::move(snapshot),maskedProjects);
}
#endif

bool refreshVerifiedCompletionFixtureWindow(QWidget& window, const std::filesystem::path& snapshot, bool expectCompleted)
{
    auto* prototype = dynamic_cast<PrototypeWindow*>(&window);
    return prototype && prototype->refreshVerifiedCompletionFixture(snapshot, expectCompleted);
}

std::unique_ptr<QWidget> createStartupTrialWindow(const std::filesystem::path& source,
                                                 std::unique_ptr<StartupStore> store)
{
    return std::make_unique<PrototypeWindow>(source, DeliveryQueue::Archive{}, DeliveryTrialObserver{},
                                              DeliveryTrialWake::poll, std::move(store));
}

std::unique_ptr<QWidget> createDeliveryTrialWindow(const std::filesystem::path& source, DeliveryQueue::Archive archive,
                                                  DeliveryTrialObserver observer, DeliveryTrialWake wake,
                                                  PrototypeLayout layout, DeliveryTrialContinuation afterVerified)
{
    return std::make_unique<PrototypeWindow>(source, std::move(archive), std::move(observer), wake, nullptr, layout,
                                             false, std::move(afterVerified));
}

bool setDeliveryTrialSiteState(QWidget& window, VerifiedTrialDelivery receipt, TrialSiteState state)
{
    auto* prototype=dynamic_cast<PrototypeWindow*>(&window);
    return prototype && prototype->setTrialSiteState(receipt,state);
}

std::unique_ptr<QWidget> createSupplementalTrialWindow(const std::filesystem::path& source,
                                                        SupplementalTrialActions actions)
{
    return std::make_unique<PrototypeWindow>(source, DeliveryQueue::Archive{}, DeliveryTrialObserver{},
        DeliveryTrialWake::poll, nullptr, PrototypeLayout::boardFirst, false,
        DeliveryTrialContinuation{}, std::move(actions));
}

}  // namespace workbox::prototype
