#include "prototype_window.hpp"
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
#include "fluent_workspace_bootstrap.hpp"
#endif
#include "original_site_snapshot.hpp"
#include "project_store.hpp"
#include "board_projection_reference.hpp"
#include "startup_preference.hpp"

#include <QAbstractItemView>
#include <QApplication>
#include <QCheckBox>
#include <QClipboard>
#include <QComboBox>
#include <QCryptographicHash>
#include <QDateEdit>
#include <QDialog>
#include <QDir>
#include <QElapsedTimer>
#include <QFile>
#include <QFileInfo>
#include <QFontDatabase>
#include <QItemSelectionModel>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QListView>
#include <QMenu>
#include <QPair>
#include <QPersistentModelIndex>
#include <QPixmap>
#include <QPlainTextEdit>
#include <QProcess>
#include <QPushButton>
#include <QScrollBar>
#include <QSaveFile>
#include <QSettings>
#include <QSignalSpy>
#include <QSlider>
#include <QStringList>
#include <QTableView>
#include <QTest>
#include <QTemporaryDir>
#include <QTimer>
#include <QToolButton>
#include <QTreeWidget>
#include <QVBoxLayout>

#include <algorithm>
#include <array>
#include <initializer_list>
#include <iostream>
#include <stdexcept>

namespace {

void check(bool condition, const char* message)
{
    if (!condition) {
        throw std::runtime_error(message);
    }
}

bool containsLabel(QWidget& window, const QString& text)
{
    for (const auto* label : window.findChildren<QLabel*>()) {
        if (label->text() == text) {
            return true;
        }
    }
    return false;
}

template<class Widget>
Widget& control(QWidget& window, const QString& accessibleName)
{
    for (auto* widget : window.findChildren<Widget*>()) {
        if (widget->accessibleName() == accessibleName) {
            return *widget;
        }
    }
    throw std::runtime_error("Missing prototype control.");
}

void clickProject(QTableView& table, int row, Qt::KeyboardModifiers modifiers)
{
    const auto cell = table.model()->index(row, 0);
    const auto rectangle = table.visualRect(cell);
    check(!rectangle.isEmpty(), "Could not reach the project row.");
    QTest::mouseClick(table.viewport(), Qt::LeftButton, modifiers, rectangle.center());
}

std::filesystem::path nativePath(const QString& path)
{
#ifdef _WIN32
    return std::filesystem::path(path.toStdWString());
#else
    return std::filesystem::path(path.toStdString());
#endif
}

class ReadOnlyStartupFixture final : public workbox::prototype::StartupStore {
public:
    workbox::prototype::StartupRead read() override { return {true, std::nullopt}; }
    Write replace(const std::optional<workbox::prototype::StartupEntry>&,
                  const std::optional<workbox::prototype::StartupEntry>&) override { return Write::Failed; }
};

void testStartupIntegration(const std::filesystem::path& source)
{
    const auto ordinary = workbox::prototype::createPrototypeWindow(source);
    check(!ordinary->findChild<QCheckBox*>(QStringLiteral("startupSettingsToggle")),
          "Do not show startup setup when no OS integration has been supplied.");
    const auto isolated = workbox::prototype::createStartupTrialWindow(source, std::make_unique<ReadOnlyStartupFixture>());
    const auto* toggle = isolated->findChild<QCheckBox*>(QStringLiteral("startupSettingsToggle"));
    check(toggle && toggle->isEnabled() && toggle->checkState() == Qt::Unchecked,
          "The isolated board did not expose the registered off state.");
    const auto* table = isolated->findChild<QTableView*>();
    check(table && table->model()->rowCount() > 0, "Startup settings displaced the projects board.");
}

// Capture the original QWidget rendering and observed view state, only when
// the existing anonymous proof path is explicitly supplied by the test driver.
void saveUiBaseline(QWidget& window, const QString& path, const QString& state,
                    const std::filesystem::path& source,
                    std::initializer_list<QAbstractItemView*> views)
{
    QFile fixture(source);
    QCryptographicHash fixtureDigest(QCryptographicHash::Sha256);
    check(fixture.open(QIODevice::ReadOnly) && fixtureDigest.addData(&fixture),
          "Unable to hash the anonymous fixture.");
    const auto frozen = qEnvironmentVariable("WORKBOX_CPP_UI_BASELINE_OUT");
    if (!frozen.isEmpty() && state == QStringLiteral("board-wide")) {
        const QDir output(frozen);
        check(QFileInfo(path).absolutePath() == output.absolutePath() &&
                  fixture.copy(output.filePath(QStringLiteral("input-fixture.db"))),
              "Unable to freeze the original anonymous input bytes.");
    }
    const auto pixmap = window.grab();
    check(!pixmap.isNull() && pixmap.save(path, "PNG"), "Unable to save the original Qt render.");
    QJsonArray viewportStates;
    for (auto* view : views) {
        QJsonObject snapshot{
            {QStringLiteral("accessible_name"), view->accessibleName()},
            {QStringLiteral("visible"), view->isVisible()},
            {QStringLiteral("rows"), view->model()->rowCount()},
            {QStringLiteral("scroll"), view->verticalScrollBar()->value()},
            {QStringLiteral("viewport_width"), view->viewport()->width()},
            {QStringLiteral("viewport_height"), view->viewport()->height()},
        };
        QJsonArray selection;
        for (const auto& index : view->selectionModel()->selectedRows())
            selection.append(index.data().toString());
        snapshot.insert(QStringLiteral("selected_titles"), selection);
        QJsonValue anchor(QJsonValue::Null);
        if (view->isVisible()) {
            for (int row = 0; row < view->model()->rowCount(); ++row) {
                const auto index = view->model()->index(row, 0, view->rootIndex());
                const auto rect = view->visualRect(index);
                if (!index.flags().testFlag(Qt::ItemIsSelectable) ||
                    !rect.intersects(view->viewport()->rect())) continue;
                anchor = QJsonObject{
                    {QStringLiteral("visual_row"), row},
                    {QStringLiteral("fixture_title"), index.data().toString()},
                    {QStringLiteral("top_from_viewport"), rect.top()},
                };
                break;
            }
        }
        snapshot.insert(QStringLiteral("first_selectable_visible"), anchor);
        viewportStates.append(snapshot);
    }
    const auto bytes = QJsonDocument(QJsonObject{
        {QStringLiteral("scope"), QStringLiteral("anonymous-test-QWidget-grab")},
        {QStringLiteral("state"), state},
        {QStringLiteral("fixture_sha256"), QString::fromLatin1(fixtureDigest.result().toHex())},
        {QStringLiteral("platform"), QGuiApplication::platformName()},
        {QStringLiteral("qt"), QString::fromLatin1(qVersion())},
        {QStringLiteral("font_family"), window.font().family()},
        {QStringLiteral("logical_width"), window.width()},
        {QStringLiteral("logical_height"), window.height()},
        {QStringLiteral("image_width"), pixmap.width()},
        {QStringLiteral("image_height"), pixmap.height()},
        {QStringLiteral("pixmap_device_pixel_ratio"), pixmap.devicePixelRatio()},
        {QStringLiteral("logical_dpi_x"), window.logicalDpiX()},
        {QStringLiteral("logical_dpi_y"), window.logicalDpiY()},
        {QStringLiteral("viewports"), viewportStates},
    }).toJson(QJsonDocument::Indented);
    QSaveFile metadata(path + QStringLiteral(".json"));
    check(metadata.open(QIODevice::WriteOnly) && metadata.write(bytes) == bytes.size() && metadata.commit(),
          "Unable to save the Qt render metadata.");
}

void testBoardFirst(const std::filesystem::path& source)
{
    using namespace workbox::prototype;
    const auto window = createPrototypeWindow(source, PrototypeLayout::boardFirst);
    window->show();
    if (QGuiApplication::platformName() == QStringLiteral("windows"))
        check(QTest::qWaitForWindowExposed(window.get()), "Board must open a real Windows window.");
    auto& view = control<QComboBox>(*window, QStringLiteral("项目视图"));
    auto& left = control<QListView>(*window, QStringLiteral("待开发列"));
    auto& ready = control<QListView>(*window, QStringLiteral("待交付列"));
    auto& done = control<QListView>(*window, QStringLiteral("已完成列"));
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    auto& appearance = control<QToolButton>(*window, QStringLiteral("外观与界面字号"));
    check(appearance.menu() && appearance.menu()->findChild<QSlider*>() &&
        appearance.menu()->findChild<QSlider*>()->minimum() == 85 &&
        appearance.menu()->findChild<QSlider*>()->maximum() == 110,
        "The board must retain the continuous font slider in its native Appearance menu.");
    auto* details = window->findChild<QWidget*>(QStringLiteral("projectDetailsPane"));
    auto* navigation = window->findChild<QWidget*>(QStringLiteral("workspaceNavigation"));
    check(view.currentIndex() == 1 && left.isVisible() && ready.isVisible() && done.isVisible() &&
        details && !details->isVisible() && !table.isVisible() && navigation && navigation->isVisible(),
        "Default workspace must be the three-column board, not the spreadsheet or an empty detail panel.");
    const auto waitForCards = [&] {
        QElapsedTimer waited;
        waited.start();
        const auto visible = [](QListView& lane, int row) {
            const auto index = lane.model()->index(row, 0);
            const auto rect = lane.visualRect(index);
            return !rect.isEmpty() && lane.indexAt(rect.center()) == index;
        };
        while (!(visible(left, 1) && visible(ready, 1) && visible(done, 0)) && waited.elapsed() < 3000)
            QTest::qWait(20);
        check(visible(left, 1) && visible(ready, 1) && visible(done, 0), "Batched lists did not expose interactive cards.");
    };
    waitForCards();
    check(left.width() >= 300 && ready.width() >= 300 && done.width() >= 300, "Three columns must fill the wide board.");
    const auto proof = qEnvironmentVariable("WORKBOX_CPP_BOARD_SCREENSHOT_PREFIX");
    if (!proof.isEmpty()) saveUiBaseline(*window, proof + QStringLiteral("-1200.png"), QStringLiteral("board-wide"), source, {&left, &ready, &done});
    window->resize(910, 650);
    waitForCards();
    QCoreApplication::processEvents();
    if (!proof.isEmpty()) saveUiBaseline(*window, proof + QStringLiteral("-910.png"), QStringLiteral("board-mid"), source, {&left, &ready, &done});
    const auto height = left.viewport()->height();
    const auto y = left.viewport()->mapTo(window.get(), QPoint()).y();
    std::cout << "910x650 board viewport: top=" << y << " height=" << height << std::endl;
    check(window->width() == 910 && window->height() == 650 &&
          window->layout()->spacing() <= 4 &&
          window->layout()->contentsMargins().top() <= 6,
          "The board must use the compact vertical layout at the desktop comparison size.");
    check(height == ready.viewport()->height() && height == done.viewport()->height() &&
          control<QLineEdit>(*window, QStringLiteral("搜索项目")).height() >= 32 &&
          appearance.isVisible() && navigation->isVisible(),
          "Leave equal scrolling space and preserve the search target, navigation and appearance control.");
    window->resize(660, 480);
    waitForCards();
    check(window->width() == 660 && left.width() >= 146 && ready.width() >= 146 && done.width() >= 146,
          "Three board columns must remain usable at 660 px.");
    if (!proof.isEmpty()) saveUiBaseline(*window, proof + QStringLiteral("-660.png"), QStringLiteral("board-compact"), source, {&left, &ready, &done});
    window->resize(1200, 780);
    waitForCards();
    const auto firstReady = ready.model()->index(1, 0);
    check(firstReady.isValid() && ready.model()->flags(firstReady).testFlag(Qt::ItemIsSelectable),
          "A board fixture project is missing.");
    QTest::mouseClick(ready.viewport(), Qt::LeftButton, Qt::NoModifier, ready.visualRect(firstReady).center());
    check(table.selectionModel()->selectedRows().size() == 1, "Single click must select the actual project card.");
    check(!details->isVisible(), "Single selection should not open a panel.");
    QTest::mouseDClick(ready.viewport(), Qt::LeftButton, Qt::NoModifier, ready.visualRect(firstReady).center());
    check(details->isVisible(), "Double-click must open the selected project.");
    QCoreApplication::processEvents();
    waitForCards();
    const auto hasDetail = [details](const QString& phrase) {
        for (const auto* label : details->findChildren<QLabel*>()) {
            if (label->textFormat() == Qt::PlainText && label->text().contains(phrase)) return true;
        }
        return false;
    };
    check(hasDetail(QStringLiteral("新增  2026-11-09")) &&
        hasDetail(QStringLiteral("截止  2026-12-10")) &&
        hasDetail(QStringLiteral("备注  <b>fixture note</b>")),
        "Read registered details as plain text and use the Shanghai day for a legacy UTC timestamp.");
    if (!proof.isEmpty()) {
        saveUiBaseline(*window, proof + QStringLiteral("-details.png"), QStringLiteral("board-selected-details"), source, {&left, &ready, &done});
    }
    const auto firstDone = done.model()->index(0, 0);
    QTest::mouseClick(done.viewport(), Qt::LeftButton, Qt::NoModifier, done.visualRect(firstDone).center());
    check(details->isVisible() && table.selectionModel()->selectedRows().size() == 1 &&
        table.selectionModel()->selectedRows().first().data().toString() == firstDone.data().toString(),
        "A single click must switch details after the panel is open.");
    check(!hasDetail(QStringLiteral("fixture note")) && !hasDetail(QStringLiteral("截止  2026-12-10")),
        "Details must not leak from the previously selected project.");
    auto* close = window->findChild<QToolButton*>(QStringLiteral("closeProjectDetails"));
    check(close != nullptr, "Board details must expose a closing control.");
    close->setFocus();
    QTest::keyClick(close, Qt::Key_Escape);
    check(!details->isVisible() && done.hasFocus() &&
        table.selectionModel()->selectedRows().first().data().toString() == firstDone.data().toString(),
        "Escape must close details, return focus to the current project lane and preserve selection.");
    QCoreApplication::processEvents();
    waitForCards();
    QTest::mouseDClick(ready.viewport(), Qt::LeftButton, Qt::NoModifier, ready.visualRect(firstReady).center());
    check(details->isVisible(), "Another lane must be able to reopen details.");
    QTest::mouseClick(close, Qt::LeftButton);
    check(!details->isVisible() && ready.hasFocus(),
          "The close button must restore focus to the lane of the selected project.");
    view.setCurrentIndex(0);
    check(table.isVisible() && !left.isVisible(), "The project list must still be available.");
    control<QLineEdit>(*window, QStringLiteral("搜索项目")).setText(QStringLiteral("匿名测试已交件"));
    QTest::qWait(250);
    check(table.model()->rowCount() == 1, "The invalid-date fixture must still be searchable.");
    clickProject(table, 0, Qt::NoModifier);
    check(hasDetail(QStringLiteral("新增  日期未知")), "An invalid date must be shown as unknown.");
}

void testCopyStart(const std::filesystem::path& source)
{
    using namespace workbox::prototype;
    const auto window = createPrototypeWindow(source, PrototypeLayout::boardFirst);
    window->show();
    QTest::qWait(180);
    auto& lane = control<QListView>(*window, QStringLiteral("待开发列"));
    auto& view = control<QComboBox>(*window, QStringLiteral("项目视图"));
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    const auto locate = [](QAbstractItemModel* model, const QString& part) {
        for (int row = 0; row < model->rowCount(); ++row) {
            const auto index = model->index(row, 0);
            if (index.data().toString().contains(part)) return index;
        }
        return QModelIndex{};
    };
    const auto pendingLabel = QStringLiteral("Alpha");
    auto pending = locate(lane.model(), pendingLabel);
    auto active = locate(lane.model(), QStringLiteral("%"));
    check(pending.isValid() && active.isValid(), "Missing pending and active fixture cards.");
    const auto statusOf = [&](const QString& part) {
        const auto item = locate(table.model(), part);
        return item.siblingAtColumn(1).data().toString();
    };
    const auto activeStatus = statusOf(QStringLiteral("%"));
    const auto blockedStatus = statusOf(QStringLiteral("等待恢复"));
    QTest::mouseClick(lane.viewport(), Qt::LeftButton, Qt::NoModifier, lane.visualRect(active).center());
    QTest::mouseClick(lane.viewport(), Qt::LeftButton, Qt::ControlModifier, lane.visualRect(pending).center());
    check(lane.selectionModel()->selectedIndexes().size() == 2, "Mixed board selection must retain both cards.");
    QStringList expected{pending.data().toString(), active.data().toString()};
    QTest::keyClick(&lane, Qt::Key_C, Qt::ControlModifier);
    auto copied = QApplication::clipboard()->text().split(u'\n');
    copied.sort();
    expected.sort();
    check(copied == expected && statusOf(pendingLabel) == QStringLiteral("开发中") &&
              statusOf(QStringLiteral("%")) == activeStatus && statusOf(QStringLiteral("等待恢复")) == blockedStatus &&
              table.selectionModel()->selectedRows().size() == 2,
          "Copy must include both selected names, start only the pending one and keep selection.");
    QTest::keyClick(&lane, Qt::Key_C, Qt::ControlModifier);
    check(statusOf(pendingLabel) == QStringLiteral("开发中") &&
              statusOf(QStringLiteral("等待恢复")) == blockedStatus,
          "Copying the same selection must not start an unrelated project.");
    const auto blocked = locate(lane.model(), QStringLiteral("等待恢复"));
    lane.scrollTo(blocked);
    QTest::qWait(30);
    QTest::mouseClick(lane.viewport(), Qt::LeftButton, Qt::NoModifier, lane.visualRect(blocked).center());
    QTest::keyClick(&lane, Qt::Key_C, Qt::ControlModifier);
    check(QApplication::clipboard()->text() == blocked.data().toString() &&
              statusOf(QStringLiteral("等待恢复")) == blockedStatus &&
              containsLabel(*window, QStringLiteral("已复制名称；本窗口更新 0 项，有 1 项未开工。未同步网页。")),
          "A blocked board copy keeps the name, status, and explicit refusal visible.");
    view.setCurrentIndex(0);
    const auto other = locate(table.model(), QStringLiteral("0012"));
    const auto otherTitle = other.data().toString();
    table.selectionModel()->setCurrentIndex(other, QItemSelectionModel::ClearAndSelect | QItemSelectionModel::Rows);
    table.setFocus();
    QTest::keyClick(&table, Qt::Key_C, Qt::ControlModifier);
    check(QApplication::clipboard()->text() == otherTitle &&
              statusOf(QStringLiteral("0012")) == QStringLiteral("待开发"),
          "Ordinary table copy must copy names without updating status.");
    auto& search = control<QLineEdit>(*window, QStringLiteral("搜索项目"));
    search.setText(QStringLiteral("native text to copy"));
    search.setFocus();
    search.selectAll();
    QTest::keyClick(&search, Qt::Key_C, Qt::ControlModifier);
    check(QApplication::clipboard()->text() == QStringLiteral("native text to copy"),
          "Text-field Ctrl+C must keep the standard text selection behavior.");
}

void testRegisteredMaterials(const std::filesystem::path& source)
{
    using namespace workbox::prototype;
    const ProjectStore store(source);
    check(store.listRegisteredMaterials(6).unavailable && store.listRegisteredMaterials(7).unavailable,
          "Deleted and merged-away IDs must not expose their materials.");
    check(store.listRegisteredMaterials(3).incomplete, "Malformed metadata should be signaled.");
    check(store.listRegisteredMaterials(1).files.empty() && !store.listRegisteredMaterials(1).incomplete,
          "Known empty and incomplete registries must be distinct.");
    const auto window = createPrototypeWindow(source, PrototypeLayout::boardFirst);
    window->show();
    if (QGuiApplication::platformName() == QStringLiteral("windows"))
        check(QTest::qWaitForWindowExposed(window.get()), "Expected a real Windows materials pane.");
    auto& ready = control<QListView>(*window, QStringLiteral("待交付列"));
    auto& done = control<QListView>(*window, QStringLiteral("已完成列"));
    auto* documents = window->findChild<QTreeWidget*>(QStringLiteral("registeredMaterials"));
    check(documents && !documents->isVisible(), "The materials pane should start collapsed.");
    const auto firstSelectable = [](QListView& lane) {
        for (int row = 0; row < lane.model()->rowCount(); ++row) {
            const auto index = lane.model()->index(row, 0);
            if (index.flags().testFlag(Qt::ItemIsSelectable)) return index;
        }
        return QModelIndex{};
    };
    for (const auto width : {1200, 660}) {
        window->resize(width, 540);
        QTest::qWait(130);
        const auto readyIndex = firstSelectable(ready);
        const auto doneIndex = firstSelectable(done);
        check(readyIndex.isValid() && doneIndex.isValid(), "Expected both selected project cards.");
        QTest::mouseDClick(ready.viewport(), Qt::LeftButton, Qt::NoModifier, ready.visualRect(readyIndex).center());
        check(documents->isVisible() && documents->topLevelItemCount() == 2 &&
            documents->topLevelItem(0)->text(0) == QStringLiteral("anonymous-evidence.txt") &&
            documents->topLevelItem(1)->text(1) == QStringLiteral("ZIP归档"),
            "Expected only the selected project's ordinary and ZIP material.");
        const auto proof = qEnvironmentVariable("WORKBOX_CPP_MATERIAL_SCREENSHOT_PREFIX");
        if (!proof.isEmpty()) {
            QTest::qWait(180);
            check(documents->isVisible() && documents->geometry().width() > 160,
                  "The materials pane must be laid out before capturing it.");
            check(window->grab().save(proof + QStringLiteral("-%1.png").arg(width)),
                  "Could not capture the actual materials pane.");
        }
        QTest::mouseClick(done.viewport(), Qt::LeftButton, Qt::NoModifier, done.visualRect(doneIndex).center());
        check(documents->topLevelItemCount() == 1 &&
              documents->topLevelItem(0)->text(0) == QStringLiteral("anonymous-other.docx"),
              "One click to the same-title project must replace the previous file rows.");
    }
    std::cout << "Same-title project file switching passed with " << QGuiApplication::platformName().toStdString() << '\n';
}

void testUrgency(const std::filesystem::path& source, bool legacy)
{
    using namespace workbox::prototype;
    const auto window = createPrototypeWindow(source, PrototypeLayout::boardFirst);
    window->show();
    if (QGuiApplication::platformName() == QStringLiteral("windows"))
        check(QTest::qWaitForWindowExposed(window.get()), "Urgency proof needs a real Windows window.");
    auto& left = control<QListView>(*window, QStringLiteral("待开发列"));
    auto& ready = control<QListView>(*window, QStringLiteral("待交付列"));
    auto& done = control<QListView>(*window, QStringLiteral("已完成列"));
    const auto verify = [](QListView& lane, const QString& name, const QString& urgency) {
        for (int row = 0; row < lane.model()->rowCount(); ++row) {
            const auto index = lane.model()->index(row, 0);
            if (index.data().toString() != name) continue;
            const auto expected = urgency.isEmpty() ? name : name + QStringLiteral(" · ") + urgency;
            check(index.data(Qt::AccessibleTextRole).toString() == expected,
                  "Expected the effective urgency in the accessible project card.");
            return;
        }
        check(false, "Expected anonymous urgency fixture project.");
    };
    verify(left, QStringLiteral("匿名测试_Alpha"), legacy ? QString() : QStringLiteral("非常紧急"));
    verify(left, QStringLiteral("匿名测试百分比%"), QStringLiteral("加急"));
    verify(left, QStringLiteral("匿名等待恢复"), legacy ? QStringLiteral("加急") : QString());
    verify(ready, QStringLiteral("匿名测试待交件"), legacy ? QString() : QStringLiteral("比较紧急"));
    verify(done, QStringLiteral("匿名测试已交件"), {});
    const auto proof = qEnvironmentVariable("WORKBOX_CPP_URGENCY_SCREENSHOT");
    if (!legacy && !proof.isEmpty()) {
        QTest::qWait(150);
        check(window->grab().save(proof), "Cannot capture urgency badges.");
    }
}

void testWindow(const std::filesystem::path& source)
{
    QElapsedTimer elapsed;
    elapsed.start();
    const auto window = workbox::prototype::createPrototypeWindow(source);
    window->show();
    QApplication::processEvents();
    std::cout << "In-process window creation and first render: "
              << elapsed.nsecsElapsed() / 1e6 << " ms\n";

    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    auto& search = control<QLineEdit>(*window, QStringLiteral("搜索项目"));
    auto& filter = control<QComboBox>(*window, QStringLiteral("按状态筛选"));
    auto* apply = window->findChild<QPushButton*>(QStringLiteral("applyProjectStatus"));
    check(apply && apply->text() == QStringLiteral("更新所选项目"), "Missing apply button.");
    check(table.model()->rowCount() == 700, "The window did not show all 700 active projects.");
    check(!apply->isEnabled(), "Apply must be disabled with no selection.");

    search.setText(QStringLiteral("aLpHa"));
    QTest::qWait(250);
    check(table.model()->rowCount() == 1, "Search did not filter to the fixture row.");
    check(table.model()->headerData(5, Qt::Horizontal).toString() == QStringLiteral("建项批次总数") &&
              table.model()->index(0, 5).data().toLongLong() == 701,
          "The batch total should count all eligible members, not the one visible search result.");
    search.clear();
    filter.setCurrentIndex(2);
    check(table.model()->rowCount() == 175, "The status filter did not show all 175 active rows.");
    filter.setCurrentIndex(0);
    check(table.model()->rowCount() == 700, "Clearing filters did not restore all rows.");

    clickProject(table, 0, Qt::NoModifier);
    check(containsLabel(*window, QStringLiteral("匿名测试百分比%\n开发中\n批次  Sample 测试批次")),
          "A project without an active binding must not show an original-site task.");
    clickProject(table, 1, Qt::ControlModifier);
    check(containsLabel(*window, QStringLiteral("已选 2 项")), "Ctrl multi-selection failed.");
    clickProject(table, 0, Qt::NoModifier);
    clickProject(table, 1, Qt::ShiftModifier);
    check(containsLabel(*window, QStringLiteral("已选 2 项")), "Shift range selection failed.");
    check(containsLabel(*window, QStringLiteral("匿名测试待交件\n待交付\n批次  Sample 测试批次\n"
                                                "截止  2026-12-10\n这是家任务编号  202\n绑定账号  fixture-material")),
          "The focused project summary did not show its saved original-site binding.");

    check(apply->isEnabled(), "Valid selected projects should be actionable.");
    search.setText(QStringLiteral("　aLpHa　"));
    check(!apply->isEnabled(), "A pending search must make the old selection ineligible for a batch.");
    QTest::qWait(250);
    check(table.model()->rowCount() == 1, "Search must trim surrounding full-width spaces.");
    check(!apply->isEnabled(), "Rows hidden by the search must remain ineligible.");
    search.clear();
    filter.setCurrentIndex(2);
    filter.setCurrentIndex(0);
    clickProject(table, 0, Qt::NoModifier);
    clickProject(table, 1, Qt::ShiftModifier);

    QTest::mouseClick(apply, Qt::LeftButton);
    check(containsLabel(*window, QStringLiteral("已在本窗口将 2 个项目设为「待开发」。")),
          "The batch action did not report success.");
    check(containsLabel(*window, QStringLiteral("已选 2 项")), "Batch refresh lost the visible selection.");
    for (const auto& row : table.selectionModel()->selectedRows()) {
        check(table.model()->index(row.row(), 1).data().toString() == QStringLiteral("待开发"),
              "The batch action skipped a selected row.");
    }
    QApplication::processEvents();
    const auto screenshotPath = qEnvironmentVariable("WORKBOX_CPP_TEST_SCREENSHOT");
    if (!screenshotPath.isEmpty()) {
        saveUiBaseline(*window, screenshotPath, QStringLiteral("list-after-batch-state-change"), source, {&table});
    }

    filter.setCurrentIndex(1);
    auto* selection = table.selectionModel();
    const auto* model = table.model();
    const QItemSelection batch(model->index(0, 0), model->index(119, model->columnCount() - 1));
    selection->select(batch, QItemSelectionModel::ClearAndSelect | QItemSelectionModel::Rows);
    filter.setCurrentIndex(0);
    auto& target = control<QComboBox>(*window, QStringLiteral("设置选中项目的状态"));
    std::array<double, 6> samples{};
    for (std::size_t run = 0; run < samples.size(); ++run) {
        target.setCurrentIndex(run % 2 == 0 ? 2 : 0);
        elapsed.restart();
        apply->click();
        QApplication::processEvents();
        samples[run] = elapsed.nsecsElapsed() / 1e6;
        check(selection->selectedRows().size() == 120, "Batch refresh lost part of 120 selected projects.");
        const auto expected = target.currentText();
        for (const auto& row : selection->selectedRows()) {
            check(model->index(row.row(), 1).data().toString() == expected,
                  "The 120-project batch skipped a selected row.");
        }
    }
    auto& archiveFilter = control<QComboBox>(*window, QStringLiteral("归档范围"));
    auto& archive = control<QPushButton>(*window, QStringLiteral("归档或恢复所选项目"));
    search.setText(QStringLiteral("匿名测试已交件"));
    check(!archive.isEnabled(), "Archive must not act on the previous selection while search is pending.");
    QTest::qWait(250);
    check(table.model()->rowCount() == 1, "The delivered fixture should be visible before archive.");
    clickProject(table, 0, Qt::NoModifier);
    check(archive.isEnabled(), "A delivered item can be archived without discarding delivery history.");
    QTest::mouseClick(&archive, Qt::LeftButton);
    check(table.model()->rowCount() == 0 && !archive.isEnabled(), "Archived item must leave the active list.");
    archiveFilter.setCurrentIndex(1);
    check(table.model()->rowCount() == 1, "Archived view must include the same searched project.");
    clickProject(table, 0, Qt::NoModifier);
    check(archive.isEnabled() && !apply->isEnabled(), "An archived item allows restore, not direct status changes.");
    QTest::mouseClick(&archive, Qt::LeftButton);
    check(table.model()->rowCount() == 0 && !archive.isEnabled(), "Restored item must leave the archived list.");
    archiveFilter.setCurrentIndex(0);
    check(table.model()->rowCount() == 1 &&
          model->index(0,1).data().toString() == QStringLiteral("已交付"),
          "Restore must return the item with the same delivery status.");

    std::sort(samples.begin(), samples.end());
    std::cout << "Batch of 120 plus list refresh, median of six: "
              << (samples[2] + samples[3]) / 2 << " ms\n";
}

int fullyVisibleFrom(const QTableView& table, int first)
{
    int count = 0;
    for (int row = first; row < table.model()->rowCount(); ++row) {
        const auto top = table.rowViewportPosition(row);
        if (top >= table.viewport()->height()) break;
        if (top >= 0 && top + table.rowHeight(row) <= table.viewport()->height()) ++count;
    }
    return count;
}

void testProjectDetailsEdit(const std::filesystem::path& source)
{
    const auto window = workbox::prototype::createPrototypeWindow(source);
    window->show();
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    auto& search = control<QLineEdit>(*window, QStringLiteral("搜索项目"));
    auto* detail = window->findChild<QPushButton*>(QStringLiteral("projectDetailsAction"));
    check(detail && detail->isHidden(), "Details editor must require a single selected project.");
    search.setText(QStringLiteral("Alpha"));
    QTest::qWait(230);
    check(table.model()->rowCount() == 1, "The exact detail fixture was not found.");
    clickProject(table, 0, Qt::NoModifier);
    check(detail->isVisible(), "The selected project must expose project details.");
    const auto title = table.currentIndex().data();
    const auto updated = QStringLiteral("  匿名同步备注\n100%_  ");
    const auto edit = [&](auto operation) {
        QTimer::singleShot(0, window.get(), [&] {
            auto* dialog = qobject_cast<QDialog*>(QApplication::activeModalWidget());
            check(dialog != nullptr, "Expected a native details dialog.");
            auto& notes = control<QPlainTextEdit>(*dialog, QStringLiteral("项目备注"));
            auto& due = control<QLineEdit>(*dialog, QStringLiteral("截止日期"));
            auto* save = dialog->findChild<QPushButton*>(QStringLiteral("projectDetailsSave"));
            operation(notes, due, save, *dialog);
        });
        QTest::mouseClick(detail, Qt::LeftButton);
    };
    edit([&](auto& notes, auto& due, auto* save, auto& dialog) {
        check(save && notes.toPlainText() == QStringLiteral("review note") &&
                  due.text() == QStringLiteral("2026-12-20"), "Existing exact-project fields must fill the dialogue.");
        notes.setPlainText(updated);
        due.setText(QStringLiteral("2026-02-30"));
        save->click();
        check(dialog.isVisible() && !dialog.template findChild<QLabel*>(QStringLiteral("projectDetailsError"))->text().isEmpty(),
              "Invalid deadlines must be refused without closing the dialogue.");
        due.setText(QStringLiteral("2028-02-29"));
        if (const auto picture = qEnvironmentVariable("WORKBOX_CPP_DETAILS_EDIT_CAPTURE"); !picture.isEmpty())
            check(dialog.grab().save(picture, "PNG"), "Cannot capture the native project detail editor.");
        save->click();
    });
    check(table.currentIndex().data() == title, "Saving details must preserve selection.");
    edit([&](auto& notes, auto& due, auto* save, auto&) {
        check(save && notes.toPlainText() == updated && due.text() == QStringLiteral("2028-02-29"),
              "Opening the same project must read back the exact saved note and date.");
        due.clear();
        save->click();
    });
    edit([&](auto& notes, auto& due, auto*, auto& dialog) {
        check(notes.toPlainText() == updated && due.text().isEmpty(), "Clear only the due date, not the note.");
        dialog.reject();
    });
    search.clear();
    auto& archive = control<QComboBox>(*window, QStringLiteral("归档范围"));
    archive.setCurrentIndex(1);
    QTest::qWait(230);
    check(table.model()->rowCount() == 1, "The read-only archive fixture is missing.");
    clickProject(table, 0, Qt::NoModifier);
    edit([&](auto& notes, auto& due, auto* save, auto& dialog) {
        check(!save && notes.isReadOnly() && due.isReadOnly(), "Archived projects must be view-only.");
        dialog.reject();
    });
}

void testFontScale(const std::filesystem::path& source)
{
    auto settings = [] {
        return QSettings(QSettings::IniFormat, QSettings::UserScope,
                         QStringLiteral("WorkBox"), QStringLiteral("CppPrototype"));
    };
    const auto key = QStringLiteral("appearance/fontScale");
    {
        auto invalid = settings();
        invalid.setValue(key, QStringLiteral("not-a-scale"));
        invalid.sync();
    }
    auto window = workbox::prototype::createPrototypeWindow(source);
    window->show();
    QApplication::processEvents();
    auto& scale = control<QSlider>(*window, QStringLiteral("界面字号"));
    auto& preview = control<QLabel>(*window, QStringLiteral("字号预览"));
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    check(scale.minimum() == 85 && scale.maximum() == 110 && scale.singleStep() == 1
              && scale.value() == 100,
          "The continuous slider did not recover from an invalid saved value.");
    auto* model = table.model();
    table.selectRow(230);
    table.scrollTo(model->index(220, 0), QAbstractItemView::PositionAtTop);
    table.verticalScrollBar()->setValue(table.verticalScrollBar()->value() + 2);
    const auto top = table.rowAt(0);
    const auto offset = table.rowViewportPosition(top);
    const auto previousHeight = table.rowHeight(top);
    const auto visible = fullyVisibleFrom(table, top);
    const auto baseFont = table.font();
    check(top >= 0 && offset <= 0 && visible > 0, "Anonymous scroll anchor was not available.");

    scale.setSliderDown(true);
    scale.setValue(97);
    scale.setValue(91);
    scale.setValue(85);
    QTest::qWait(160);
    check(preview.text() == QStringLiteral("预览 85%"), "Dragging did not preview the final percentage.");
    check(table.font() == baseFont && table.rowHeight(top) == previousHeight,
          "Dragging restyled the full project table before release.");
    check(settings().value(key).toString() == QStringLiteral("not-a-scale"),
          "While held, the slider must not persist transient values.");
    scale.setSliderDown(false);
    QApplication::processEvents();
    check(settings().value(key).toInt() == 85, "Slider release did not save the final size.");
    check(table.rowHeight(top) < previousHeight && fullyVisibleFrom(table, top) > visible,
          "Compact mode did not fully expose more rows in the same window.");
    check(table.rowAt(0) == top && table.rowViewportPosition(top) == offset,
          "Font reflow did not preserve the reading position.");
    check(table.selectionModel()->selectedRows().size() == 1 &&
          table.selectionModel()->selectedRows().first().row() == 230,
          "Changing density disturbed project selection.");

    QTest::keyClick(&scale, Qt::Key_End);
    QTest::qWait(160);
    check(settings().value(key).toInt() == 110, "The keyboard change did not persist.");
    QTest::keyClick(&scale, Qt::Key_Left);
    QTest::keyClick(&scale, Qt::Key_Left);
    QTest::qWait(160);
    check(settings().value(key).toInt() == 108, "Single-step keyboard adjustments were lost.");
    window.reset();
    window = workbox::prototype::createPrototypeWindow(source);
    check(control<QSlider>(*window, QStringLiteral("界面字号")).value() == 108,
          "Reopening the prototype did not restore the saved percentage.");
}

// Read the actual Qt lane models through the ordinary board. The independent
// frozen grouping oracle consumes a real anonymous ProjectStore projection,
// not a second copy of the replacement algorithm.
void testBoardProjectionOracle(const std::filesystem::path& source)
{
    using namespace workbox::prototype;
    const ProjectStore store(source);
    const auto window = createPrototypeWindow(source, PrototypeLayout::boardFirst);
    window->show();
    QTest::qWait(180);
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    const std::array<QListView*,3> lanes{
        &control<QListView>(*window, QStringLiteral("待开发列")),
        &control<QListView>(*window, QStringLiteral("待交付列")),
        &control<QListView>(*window, QStringLiteral("已完成列"))};
    const auto decoded=[](const std::string& s) {
        return QString::fromUtf8(s.data(),static_cast<qsizetype>(s.size()));
    };
    const auto compare=[&](std::string_view search, bool archived, bool selectEach) {
        const auto listing=store.listProjects(search,std::nullopt,archived);
        const auto& projects=listing.projects;
        const auto expected=board_reference::threePassProjection(static_cast<int>(projects.size()),
            std::nullopt,[&](int row)->const Project& { return projects.at(row); });
        check(table.model()->rowCount()==static_cast<int>(projects.size()),"table projection count differs");
        for (std::size_t lane=0;lane<lanes.size();++lane) {
            auto& view=*lanes[lane];
            check(view.model()->rowCount()==static_cast<int>(expected[lane].size()),
                "actual Qt lane row count differs from original grouping");
            bool selected=false;
            for (std::size_t row=0;row<expected[lane].size();++row) {
                const auto ref=expected[lane][row];
                const auto& p=projects.at(ref.sourceRow);
                const auto index=view.model()->index(static_cast<int>(row),0);
                check(index.isValid() && index.flags().testFlag(Qt::ItemIsSelectable)!=ref.header,
                    "Qt card/header selection identity changed");
                QString title, caption, tooltip;
                if(ref.header) {
                    const auto choice=board_reference::group(p,std::nullopt);
                    const auto name=choice.kind==2
                        ? QStringLiteral("%1（%2）").arg(decoded(p.originalSiteBatch->label),decoded(p.originalSiteBatch->id))
                        : choice.receipt ? decoded(choice.receipt->label) : decoded(p.batchName);
                    const auto count=choice.kind==2 ? p.originalSiteBatch->total
                        : choice.receipt ? choice.receipt->total : p.intakeBatchTotal;
                    title=choice.kind==3 ? QStringLiteral("未分批")
                        : name+QStringLiteral("  共 ")+QString::number(static_cast<qlonglong>(count))+QStringLiteral(" 项");
                    caption=title;
                    tooltip=QStringLiteral("批次总数不随当前筛选变化。");
                } else {
                    title=decoded(p.name);
                    if(p.websiteCompleted) title+=QStringLiteral("  ·  网页已完成");
                    else if(p.collaboration==SyncState::pending) title+=QStringLiteral(" · 待同步");
                    else if(p.collaboration==SyncState::applied) title+=QStringLiteral(" · 已同步");
                    else if(p.collaboration==SyncState::review) title+=QStringLiteral(" · 待核对");
                    auto urgency=decoded(p.originalUrgency).trimmed();
                    if(urgency.isEmpty() && p.urgent) urgency=QStringLiteral("加急");
                    if(urgency==QStringLiteral("普通") || urgency==QStringLiteral("正常") ||
                        urgency==QStringLiteral("一般") || urgency==QStringLiteral("默认")) urgency.clear();
                    caption=title;
                    if(!urgency.isEmpty()) caption+=QStringLiteral(" · ")+urgency;
                    tooltip=QStringLiteral("<qt>%1</qt>").arg(caption.toHtmlEscaped());
                }
                check(index.data(Qt::DisplayRole).toString()==title &&
                      index.data(Qt::AccessibleTextRole).toString()==caption &&
                      index.data(Qt::ToolTipRole).toString()==tooltip,
                    "actual Qt lane header/card caption order differs from original grouping");
                if(selectEach && !ref.header && !selected) {
                    view.scrollTo(index);
                    QTest::qWait(40);
                    const auto rect=view.visualRect(index);
                    check(!rect.isEmpty() && view.viewport()->rect().contains(rect.center()),"card not reachable");
                    QTest::mouseClick(view.viewport(),Qt::LeftButton,Qt::NoModifier,rect.center());
                    const auto rows=table.selectionModel()->selectedRows();
                    check(rows.size()==1 && rows.front().row()==ref.sourceRow &&
                          table.selectionModel()->currentIndex().row()==ref.sourceRow,
                        "actual Qt card mapped to the wrong source row");
                    selected=true;
                }
            }
        }
    };
    compare({},false,true);
    auto& search=control<QLineEdit>(*window,QStringLiteral("搜索项目"));
    search.setText(QStringLiteral("匿名测试待交件"));
    QTest::qWait(300);
    compare("匿名测试待交件",false,true);
    search.clear();
    QTest::qWait(300);
    compare({},false,false);
    auto& archives=control<QComboBox>(*window,QStringLiteral("归档范围"));
    archives.setCurrentIndex(1);
    QTest::qWait(180);
    compare({},true,true);
    archives.setCurrentIndex(0);
    QTest::qWait(180);
    compare({},false,false);
}

void testBoardLanes(const std::filesystem::path& source)
{
    const auto window = workbox::prototype::createPrototypeWindow(source);
    window->show();
    QApplication::processEvents();
    auto& layouts = control<QComboBox>(*window, QStringLiteral("项目视图"));
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    check(table.isVisible(), "The existing list must remain the initial view.");
    layouts.setCurrentIndex(1);
    QTest::qWait(180);
    const std::array<QListView*, 3> lanes{
        &control<QListView>(*window, QStringLiteral("待开发列")),
        &control<QListView>(*window, QStringLiteral("待交付列")),
        &control<QListView>(*window, QStringLiteral("已完成列")),
    };
    check(!table.isVisible(), "Board and table must not occupy the pane together.");
    const std::array<QString, 3> statuses{QStringLiteral("待开发"), QStringLiteral("待交付"),
                                         QStringLiteral("已交付")};
    std::array<int, 3> fullCounts{};
    for (int row = 0; row < table.model()->rowCount(); ++row) {
        const auto status = table.model()->index(row, 1).data().toString();
        if (status == statuses[0] || status == QStringLiteral("开发中")) ++fullCounts[0];
        else if (status == statuses[1]) ++fullCounts[1];
        else if (status == statuses[2]) ++fullCounts[2];
    }
    std::array<int, 3> fullWidths{};
    const auto visibleProjects = [](const QListView& lane) {
        int count = 0;
        for (int i = 0; i < lane.model()->rowCount(); ++i) {
            if (lane.model()->index(i, 0).flags().testFlag(Qt::ItemIsSelectable)) ++count;
        }
        return count;
    };
    for (std::size_t i = 0; i < lanes.size(); ++i) {
        check(lanes[i]->isVisible() && visibleProjects(*lanes[i]) == fullCounts[i],
              "A project should belong to exactly one relevant board lane.");
        check(lanes[i]->verticalScrollBar()->isVisible() && lanes[i]->verticalScrollBar()->width() == 16,
              "A populated lane needs the consistent narrow scrollbar.");
        fullWidths[i] = lanes[i]->viewport()->width();
    }
    auto& search = control<QLineEdit>(*window, QStringLiteral("搜索项目"));
    search.setText(QStringLiteral("匿名测试待交件"));
    QTest::qWait(300);
    check(visibleProjects(*lanes[0]) == 0 && visibleProjects(*lanes[1]) == 1 &&
              visibleProjects(*lanes[2]) == 0,
          "The board did not share the same search filter.");
    for (std::size_t i = 0; i < lanes.size(); ++i) {
        const auto* bar = lanes[i]->verticalScrollBar();
        check(bar->isVisible() && bar->width() == 16 && !bar->isEnabled()
                  && lanes[i]->viewport()->width() == fullWidths[i],
              "Empty and non-scrollable lanes must preserve the gutter.");
    }
    auto& ready = *lanes[1];
    check(ready.model()->rowCount() == 2 && ready.model()->index(0, 0).data().toString() ==
              QStringLiteral("未分批") &&
              !ready.model()->index(0, 0).flags().testFlag(Qt::ItemIsSelectable),
          "A bound project without a verified site batch must stay unassigned.");
    const auto chosen = ready.model()->index(1, 0);
    check(!ready.visualRect(chosen).isEmpty(), "The filtered card must be reachable.");
    QTest::mouseClick(ready.viewport(), Qt::LeftButton, Qt::NoModifier, ready.visualRect(chosen).center());
    check(containsLabel(*window, QStringLiteral("匿名测试待交件\n待交付\n批次  Sample 测试批次\n"
                                                "截止  2026-12-10\n这是家任务编号  202\n绑定账号  fixture-material")),
          "One click on a board row should immediately select the right project detail.");
    layouts.setCurrentIndex(0);
    QApplication::processEvents();
    check(table.isVisible() && table.currentIndex().isValid() &&
              table.currentIndex().data().toString() == QStringLiteral("匿名测试待交件"),
          "Switching back to the table did not preserve the selected record.");
    auto& statusFilter = control<QComboBox>(*window, QStringLiteral("按状态筛选"));
    statusFilter.setCurrentIndex(statusFilter.findText(QStringLiteral("待交付")));
    table.setFocus();
    QTest::keyClick(&table, Qt::Key_F, Qt::ControlModifier);
    check(search.hasFocus() && search.selectedText() == QStringLiteral("匿名测试待交件") &&
              table.model()->rowCount() == 1,
          "Find should focus and select the current query without reloading or clearing the filter.");
    auto& resetFilters = control<QToolButton>(*window, QStringLiteral("重置筛选"));
    QTest::mouseClick(&resetFilters, Qt::LeftButton);
    check(search.text().isEmpty() && statusFilter.currentIndex() == 0 &&
              table.model()->rowCount() > 1 && table.currentIndex().isValid() &&
              table.currentIndex().data().toString() == QStringLiteral("匿名测试待交件"),
          "Reset must show all current projects without losing the selected project.");
}

void testCreatedDateRange(const std::filesystem::path& source)
{
    const auto window = workbox::prototype::createPrototypeWindow(source);
    window->show();
    auto& filter = control<QToolButton>(*window, QStringLiteral("新增日期筛选"));
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    const auto before = table.model()->rowCount();
    bool unknownOption = false;
    QTimer::singleShot(0, window.get(), [&] {
        if (auto* option = window->findChild<QCheckBox*>(QStringLiteral("createdDateUnknown"))) {
            unknownOption = true;
            option->setChecked(true);
            check(!control<QDateEdit>(*window, QStringLiteral("新增开始日期")).isEnabled(),
                  "Unknown-only must not apply a date interval.");
        }
        control<QPushButton>(*window, QStringLiteral("应用新增日期")).click();
    });
    QTest::mouseClick(&filter, Qt::LeftButton);
    check(unknownOption && table.model()->rowCount() == 1 &&
              containsLabel(*window, QStringLiteral("共 1 项  ·  待开发 0  ·  开发中 0  ·  待交付 0  ·  已交付 1")),
          "Unknown-only must include exactly the malformed timestamp fixture and count its lane.");
    check(filter.text() == QStringLiteral("日期未知"), "The applied unknown-date filter must remain visible.");
    if (const auto screenshot = qEnvironmentVariable("WORKBOX_CPP_UNKNOWN_DATE_QA_CAPTURE"); !screenshot.isEmpty())
        check(window->grab().save(screenshot, "PNG"), "Unable to save the actual unknown-date Qt window.");
    const auto enterRange = [&](const QDate& first, const QDate& last) {
        QTimer::singleShot(0, window.get(), [&] {
            auto& from = control<QDateEdit>(*window, QStringLiteral("新增开始日期"));
            auto& to = control<QDateEdit>(*window, QStringLiteral("新增结束日期"));
            if (auto* option = window->findChild<QCheckBox*>(QStringLiteral("createdDateUnknown")))
                option->setChecked(false);
            from.setDate(first);
            to.setDate(last);
            control<QPushButton>(*window, QStringLiteral("应用新增日期")).click();
        });
        QTest::mouseClick(&filter, Qt::LeftButton);
    };
    enterRange(QDate(2026, 11, 8), QDate(2026, 11, 9));
    check(table.model()->rowCount() == 2, "Both Beijing calendar endpoints are inclusive; unknown dates are excluded.");
    const QString count = QStringLiteral("共 2 项  ·  待开发 0  ·  开发中 1  ·  待交付 1  ·  已交付 0");
    check(containsLabel(*window, count), "The date range must constrain exactly the visible scope counts.");
    if (const auto screenshot = qEnvironmentVariable("WORKBOX_CPP_DATE_QA_CAPTURE"); !screenshot.isEmpty())
        check(window->grab().save(screenshot, "PNG"), "Unable to save the actual filtered Qt window.");
    auto& status = control<QComboBox>(*window, QStringLiteral("按状态筛选"));
    status.setCurrentIndex(status.findText(QStringLiteral("待交付")));
    check(table.model()->rowCount() == 1 && containsLabel(*window, count),
          "A status filter must not narrow all-range status totals.");
    status.setCurrentIndex(0);
    auto& search = control<QLineEdit>(*window, QStringLiteral("搜索项目"));
    search.setText(QStringLiteral("待交件"));
    QTest::qWait(220);
    check(table.model()->rowCount() == 1 && table.model()->index(0, 0).data().toString().contains(QStringLiteral("待交件")),
          "Date range must compose with the user's search.");
    search.clear();
    QTest::qWait(220);
    enterRange(QDate(2026, 11, 8), QDate(2026, 11, 8));
    check(table.model()->rowCount() == 1, "A single Beijing calendar day counts only that day.");
    enterRange(QDate(2026, 11, 11), QDate(2026, 11, 12));
    check(table.model()->rowCount() == 0 && containsLabel(*window,
          QStringLiteral("共 0 项  ·  待开发 0  ·  开发中 0  ·  待交付 0  ·  已交付 0")),
          "An empty date interval leaves no visible projects or counts.");
    enterRange(QDate(2026, 11, 8), QDate(2026, 11, 9));
    table.selectRow(0);
    const auto selected = table.currentIndex().data();
    QTest::mouseClick(&control<QToolButton>(*window, QStringLiteral("重置筛选")), Qt::LeftButton);
    check(table.model()->rowCount() == before && table.currentIndex().data() == selected,
          "Clearing the date filter must preserve a surviving selection.");
    using namespace workbox::prototype;
    const ProjectStore store(source);
    const std::array<std::string_view, 2> taskIds{"202", "205"};
    const SiteBoardScope scope{"fixture-material", true, taskIds};
    const ProjectCreatedDateRange range{"2026-11-08", "2026-11-09"};
    const auto scoped = store.listProjects({}, {}, false, {}, &scope, &range);
    check(scoped.projects.size() == 1 && scoped.projects.front().id == 3 &&
              scoped.statusCounts == std::array{0, 0, 1, 0},
          "A date match must not expand the account's verified project scope or counts.");
    const ProjectCreatedDateRange unknown{{}, {}, true};
    const auto scopedUnknown = store.listProjects({}, {}, false, {}, &scope, &unknown);
    check(scopedUnknown.projects.empty() && scopedUnknown.statusCounts == std::array{0, 0, 0, 0},
          "Unknown dates cannot bypass verified account scope.");
    const std::array invalidRanges{
        ProjectCreatedDateRange{"2026-11-09", "2026-11-08"}, ProjectCreatedDateRange{"2026-02-30", "2026-11-08"},
        ProjectCreatedDateRange{"", "2026-11-08"}, ProjectCreatedDateRange{"2026-11-8", "2026-11-09"},
        ProjectCreatedDateRange{"2026-11-08", "2026-11-09", true}};
    for (const auto& invalid : invalidRanges) {
        bool rejected = false;
        try {
            (void)store.listProjects({}, {}, false, {}, nullptr, &invalid);
        } catch (const std::invalid_argument&) {
            rejected = true;
        }
        check(rejected, "Invalid, reversed, or partial date ranges must be rejected.");
    }
}

void testLaneCompaction(const std::filesystem::path& source, bool scrolled = false)
{
    const auto window = workbox::prototype::createPrototypeWindow(source);
    window->show();
    control<QComboBox>(*window, QStringLiteral("项目视图")).setCurrentIndex(1);
    QTest::qWait(180);
    auto& pending = control<QListView>(*window, QStringLiteral("待开发列"));
    auto& ready = control<QListView>(*window, QStringLiteral("待交付列"));
    auto& completed = control<QListView>(*window, QStringLiteral("已完成列"));
    auto* pendingModel = pending.model();
    int pivot = 2;
    if (scrolled) {
        for (int i = 3; i + 3 < pendingModel->rowCount(); ++i) {
            if (pendingModel->index(i, 0).data().toString().size() > 32 &&
                    pendingModel->index(i + 1, 0).data().toString().size() < 32) {
                pivot = i;
                break;
            }
        }
        check(pivot > 2, "Expected mixed long and short titles in the scroll fixture.");
    }
    const QPersistentModelIndex above(pendingModel->index(pivot, 0));
    const QPersistentModelIndex below(pendingModel->index(pivot + 2, 0));
    const auto moved = pendingModel->index(pivot + 1, 0);
    if (scrolled) {
        pending.scrollTo(above, QAbstractItemView::PositionAtTop);
        QTest::qWait(50);
        pending.verticalScrollBar()->setValue(pending.verticalScrollBar()->value() +
                                               pending.visualRect(above).height() / 2);
        QTest::qWait(50);
        check(pending.visualRect(above).top() < 0 && pending.visualRect(above).bottom() >= 0,
              "The mixed-title reading anchor must be clipped but still visible.");
    }
    const auto movedTitle = moved.data().toString();
    const auto aboveRect = pending.visualRect(above);
    const auto belowRect = pending.visualRect(below);
    check(!aboveRect.isEmpty() && !belowRect.isEmpty() && moved.flags().testFlag(Qt::ItemIsSelectable),
          "Expected a visible project with a row on either side.");
    const auto movedRect = pending.visualRect(moved);
    QSignalSpy pendingReset(pendingModel, &QAbstractItemModel::modelReset);
    QSignalSpy readyReset(ready.model(), &QAbstractItemModel::modelReset);
    QSignalSpy completedReset(completed.model(), &QAbstractItemModel::modelReset);
    QSignalSpy removed(pendingModel, &QAbstractItemModel::rowsRemoved);
    QSignalSpy inserted(ready.model(), &QAbstractItemModel::rowsInserted);
    QTest::mouseClick(pending.viewport(), Qt::LeftButton, Qt::NoModifier, movedRect.center());
    control<QComboBox>(*window, QStringLiteral("设置选中项目的状态")).setCurrentIndex(2);
    QPushButton* apply = nullptr;
    for (auto* button : window->findChildren<QPushButton*>()) {
        if (button->text() == QStringLiteral("更新所选项目")) apply = button;
    }
    check(apply && apply->isEnabled(), "The chosen project's status should be editable.");
    QTest::mouseClick(apply, Qt::LeftButton);
    QTest::qWait(180);
    check(pendingReset.isEmpty() && readyReset.isEmpty() && completedReset.isEmpty() &&
              removed.size() == 1 && inserted.size() == 1,
          "A single project move must not reset the board or reconstruct untouched rows.");
    check(above.isValid() && below.isValid() && above.row() == pivot && below.row() == pivot + 1 &&
              pending.visualRect(above) == aboveRect &&
              pending.visualRect(below).top() == movedRect.top(),
          "The upper row must not move; the next row must close the gap.");
    check(ready.currentIndex().isValid() && ready.currentIndex().data().toString() == movedTitle,
          "The project must land in the destination lane with the correct identity selected.");
}

void testOriginalLaneGroups(const std::filesystem::path& source)
{
    const auto window = workbox::prototype::createPrototypeWindow(source);
    window->show();
    control<QComboBox>(*window, QStringLiteral("项目视图")).setCurrentIndex(1);
    QTest::qWait(180);
    const auto titles = [](const QListView& lane) {
        QStringList result;
        for (int i = 0; i < lane.model()->rowCount(); ++i) {
            const auto row = lane.model()->index(i, 0);
            if (!row.flags().testFlag(Qt::ItemIsSelectable)) result.append(row.data().toString());
        }
        return result;
    };
    auto& pending = control<QListView>(*window, QStringLiteral("待开发列"));
    auto& ready = control<QListView>(*window, QStringLiteral("待交付列"));
    auto& complete = control<QListView>(*window, QStringLiteral("已完成列"));
    const auto mainBatch = QStringLiteral("同名批次（orig-61）  共 3 项");
    const auto secondBatch = QStringLiteral("同名批次（orig-64）  共 1 项");
    const auto unassigned = QStringLiteral("未分批");
    const auto groups = titles(pending);
    check(groups.size() == 3 && groups.contains(mainBatch) && groups.contains(secondBatch) &&
              groups.contains(unassigned) && titles(ready) == QStringList{mainBatch} &&
              titles(complete).empty(),
          "Two named site batches must remain separate and a label without an ID must not join them.");
    control<QLineEdit>(*window, QStringLiteral("搜索项目")).setText(QStringLiteral("匿名测试待交件"));
    QTest::qWait(280);
    check(titles(ready) == QStringList{mainBatch} && ready.model()->rowCount() == 2,
          "Filtering a site batch to one project must not alter its actual total.");
}

void testReceiptLaneGroups(const std::filesystem::path& source)
{
    const auto window = workbox::prototype::createPrototypeWindow(source);
    window->show();
    control<QComboBox>(*window, QStringLiteral("项目视图")).setCurrentIndex(1);
    QTest::qWait(180);
    const auto titles = [](const QListView& lane) {
        QStringList result;
        for (int i = 0; i < lane.model()->rowCount(); ++i) {
            const auto row = lane.model()->index(i, 0);
            if (!row.flags().testFlag(Qt::ItemIsSelectable)) result.append(row.data().toString());
        }
        return result;
    };
    auto& pending = control<QListView>(*window, QStringLiteral("待开发列"));
    auto& ready = control<QListView>(*window, QStringLiteral("待交付列"));
    const auto receipt = QStringLiteral("R261205-1  共 3 项");
    const auto headers = titles(pending);
    check(headers.size() == 2 && headers.contains(receipt) &&
              headers.contains(QStringLiteral("Sample 测试批次  共 6 项")) &&
              pending.model()->rowCount() == 5,
          "The newer receipt should win by Shanghai intake date; no duplicates or malformed groups.");
    check(titles(ready) == QStringList{QStringLiteral("Verified site（site-202）  共 1 项")},
          "An authoritative site batch should not be replaced by a receipt.");
    control<QLineEdit>(*window, QStringLiteral("搜索项目")).setText(QStringLiteral("Alpha"));
    QTest::qWait(280);
    check(titles(pending) == QStringList{receipt} && pending.model()->rowCount() == 2,
          "Filtering to one receipt member must retain the whole receipt count.");
    auto& picker = control<QComboBox>(*window, QStringLiteral("收件回执筛选"));
    check(picker.count() == 3 && picker.itemData(1).toLongLong() == 1 &&
              picker.itemData(2).toLongLong() == 2,
          "Verified receipt choices must remain available after search, ordered by intake time.");
    control<QLineEdit>(*window, QStringLiteral("搜索项目")).clear();
    picker.setCurrentIndex(2);
    QTest::qWait(180);
    check(titles(pending) == QStringList{QStringLiteral("R261204-2  共 1 项")} &&
              pending.model()->rowCount() == 2 && ready.model()->rowCount() == 0,
          "Explicitly selecting an overlapping older receipt must filter by its own membership.");
    picker.setCurrentIndex(1);
    QTest::qWait(180);
    check(titles(ready) == QStringList{receipt} && ready.model()->rowCount() == 2,
          "An explicit receipt should override default site grouping for a verified member.");
    picker.setCurrentIndex(0);
    QTest::qWait(180);
    check(titles(ready) == QStringList{QStringLiteral("Verified site（site-202）  共 1 项")},
          "Clearing the receipt filter should restore verified site grouping.");
}

void testRenderTiming(const std::filesystem::path& source)
{
    const auto window = workbox::prototype::createPrototypeWindow(source);
    window->show();
    QApplication::processEvents();
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    auto& slider = control<QSlider>(*window, QStringLiteral("界面字号"));
    auto& preview = control<QLabel>(*window, QStringLiteral("字号预览"));
    check(table.model()->rowCount() == 876, "Expected the standard dense anonymous fixture.");
    table.selectRow(19);
    QSignalSpy reset(table.model(), &QAbstractItemModel::modelReset);
    std::array<double, 48> scroll{};
    std::array<double, 48> previewOnly{};
    std::array<double, 48> releasePaint{};
    std::array<double, 48> releaseHandler{};
    std::array<double, 48> afterHandler{};
    QElapsedTimer elapsed;
    for (std::size_t i = 0; i < scroll.size(); ++i) {
        const int row = static_cast<int>((i * 37 + 11) % 815);
        elapsed.restart();
        table.scrollTo(table.model()->index(row, 0), QAbstractItemView::PositionAtTop);
        QApplication::processEvents();
        check(!table.viewport()->grab().isNull(), "Cannot render the visible rows.");
        scroll[i] = elapsed.nsecsElapsed() / 1e6;
        check(table.rowAt(0) == row, "Scrolling did not put the target at the viewport origin.");
        slider.setSliderDown(true);
        const auto heldFont = table.font();
        elapsed.restart();
        slider.setValue(i % 2 == 0 ? 85 : 110);
        QApplication::processEvents();
        check(!preview.grab().isNull(), "Cannot render the slider preview.");
        previewOnly[i] = elapsed.nsecsElapsed() / 1e6;
        check(table.font() == heldFont, "Dragging the font slider repainted the full table.");
        elapsed.restart();
        slider.setSliderDown(false);
        releaseHandler[i] = elapsed.nsecsElapsed() / 1e6;
        elapsed.restart();
        QApplication::processEvents();
        check(!table.viewport()->grab().isNull(), "Cannot render the rescaled table.");
        afterHandler[i] = elapsed.nsecsElapsed() / 1e6;
        releasePaint[i] = releaseHandler[i] + afterHandler[i];
        check(table.rowAt(0) == row && table.selectionModel()->selectedRows().size() == 1 &&
              table.selectionModel()->selectedRows().first().row() == 19,
              "Font stress changed the scroll anchor or selection.");
    }
    check(reset.isEmpty(), "Scroll/zoom must not rebuild the underlying model.");
    const auto p95 = [](auto samples) {
        std::sort(samples.begin(), samples.end());
        return samples[45];
    };
    std::cout << "Native 876-row Qt window p95 (offscreen action + paint): scroll " << p95(scroll)
              << " ms, preview " << p95(previewOnly) << " ms, release " << p95(releasePaint) << " ms\n";
    std::cout << "Native zoom diagnostic p95: synchronous release handler " << p95(releaseHandler)
              << " ms, event processing and offscreen paint " << p95(afterHandler) << " ms\n";
    control<QComboBox>(*window, QStringLiteral("项目视图")).setCurrentIndex(1);
    QTest::qWait(180);
    auto& lane = control<QListView>(*window, QStringLiteral("待开发列"));
    const auto row = lane.model()->index(24, 0);
    lane.scrollTo(row, QAbstractItemView::PositionAtTop);
    lane.verticalScrollBar()->setValue(lane.verticalScrollBar()->value() + 8);
    QTest::qWait(50);
    check(lane.visualRect(row).top() == -8, "The zoom fixture does not start from a clipped card.");
    const auto width = lane.verticalScrollBar()->width();
    slider.setSliderDown(true);
    slider.setValue(85);
    slider.setSliderDown(false);
    QApplication::processEvents();
    check(lane.visualRect(row).top() == -8 && lane.verticalScrollBar()->width() == width,
          "Zoom changed the top board card or the scrollbar width.");
}

void testCollaborationState(const std::filesystem::path& source, const QString& status, const QString& screenshot)
{
    const auto window = workbox::prototype::createPrototypeWindow(source);
    window->show();
    auto& search = control<QLineEdit>(*window, QStringLiteral("搜索项目"));
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    search.setText(QStringLiteral("匿名测试已交件"));
    QTest::qWait(260);
    check(table.model()->rowCount() == 1, "The collaboration fixture should select exactly one project.");
    clickProject(table, 0, Qt::NoModifier);
    const auto pending = QStringLiteral("本机已保存，待在线确认");
    const auto applied = QStringLiteral("在线已确认");
    const auto review = QStringLiteral("在线未确认，待核对");
    const auto shortState = status == QStringLiteral("pending") ? QStringLiteral("待同步")
        : status == QStringLiteral("applied") ? QStringLiteral("已同步")
        : status == QStringLiteral("review") ? QStringLiteral("待核对") : QString();
    const auto suffix = shortState.isEmpty() ? QString() : QStringLiteral(" · ") + shortState;
    const auto statusCell = table.model()->index(0, 1);
    check(statusCell.data().toString() == QStringLiteral("已交付") + suffix,
          "The list should keep local status and display the current synchronization state.");
    check(statusCell.data(Qt::AccessibleTextRole) == statusCell.data(),
          "Assistive tools must read the same synchronization state.");
    auto& layouts = control<QComboBox>(*window, QStringLiteral("项目视图"));
    layouts.setCurrentIndex(1);
    auto& completed = control<QListView>(*window, QStringLiteral("已完成列"));
    check(completed.model()->rowCount() == 1 &&
            completed.model()->index(0, 0).data().toString() == QStringLiteral("匿名测试已交件") + suffix,
          "The board should show only one card with the same current state.");
    layouts.setCurrentIndex(0);
    for (const auto& pair : {qMakePair(QStringLiteral("pending"),pending),
                             qMakePair(QStringLiteral("applied"),applied),
                             qMakePair(QStringLiteral("review"),review)}) {
        bool displayed = false;
        for (const auto* label : window->findChildren<QLabel*>())
            displayed = displayed || label->text().split(u'\n').contains(pair.second);
        check(displayed == (status == pair.first), "The collaboration detail states were not separated.");
    }
    const bool held = status == QStringLiteral("pending") || status == QStringLiteral("review");
    const auto* statusButton = window->findChild<QPushButton*>(QStringLiteral("applyProjectStatus"));
    check(statusButton && statusButton->isEnabled() == !held, "Unverified collaboration must inhibit status changes.");
    if (held) {
        workbox::prototype::ProjectStore store(source);
        constexpr std::array<std::int64_t, 2> ids{3, 4};
        constexpr std::array<std::int64_t, 1> confirmed{4};
        bool rejected = false;
        try {
            store.setProjectStatus(ids, workbox::prototype::Status::pending, confirmed);
        } catch (const std::invalid_argument&) {
            rejected = true;
        }
        check(rejected, "A batch must not override a still unverified collaboration delivery.");
        const auto after = store.listProjects();
        const auto unaffected = std::find_if(after.projects.begin(), after.projects.end(), [](const auto& row) {
            return row.id == 3;
        });
        check(unaffected != after.projects.end() && unaffected->status == workbox::prototype::Status::ready,
              "The rejected mixed batch changed another project.");
    }
    QApplication::processEvents();
    check(window->grab().save(screenshot), "Unable to capture actual collaboration detail.");
}

void testSiteBoardScope(const std::filesystem::path& source)
{
    using namespace workbox::prototype;
    auto window = createSiteBoardScopeTrialWindow(source, {"fixture-material", true, {"202"}});
    window->show();
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    auto& search = control<QLineEdit>(*window, QStringLiteral("搜索项目"));
    auto& layout = control<QComboBox>(*window, QStringLiteral("项目视图"));
    auto& lane = control<QListView>(*window, QStringLiteral("待交付列"));
    const auto current = QStringLiteral("匿名测试待交件");
    const auto other = QStringLiteral("匿名测试已交件");
    const auto local = QStringLiteral("匿名测试百分比%");
    const auto find = [](QAbstractItemModel* model, const QString& title) {
        for (int i = 0; i < model->rowCount(); ++i) {
            const auto index = model->index(i, 0);
            if (index.data().toString() == title) return index;
        }
        return QModelIndex{};
    };
    check(find(table.model(), current).isValid() && find(lane.model(), current).isValid() &&
          !find(table.model(), other).isValid(), "Both layouts must show only the permitted site project.");
    layout.setCurrentIndex(0);
    search.setText(other);
    check(QTest::qWaitFor([&]{ return table.model()->rowCount() == 0; }),
          "Searching for an out-of-scope record must not reveal it.");
    search.setText(current);
    check(QTest::qWaitFor([&]{ return table.model()->rowCount() == 1; }),
          "Searching for the verified task must return its record.");
    const auto selected = find(table.model(), current);
    table.selectionModel()->setCurrentIndex(selected, QItemSelectionModel::ClearAndSelect | QItemSelectionModel::Rows);
    check(refreshSiteBoardScopeTrialWindow(*window, {"fixture-material", false, {"202"}}),
          "An incomplete refresh must be accepted as local-only.");
    check(table.model()->rowCount() == 0 && table.selectionModel()->selectedRows().isEmpty() &&
          !find(lane.model(), current).isValid(), "Scope transitions must invalidate remote selection and both models.");
    search.clear();
    check(QTest::qWaitFor([&]{ return find(table.model(), local).isValid(); }),
          "Local-only access must retain ordinary projects.");
    if (QGuiApplication::platformName() == QStringLiteral("offscreen")) {
        table.setFocus();
        table.selectAll();
        QTest::keyClick(&table, Qt::Key_C, Qt::ControlModifier);
        const auto copied = QApplication::clipboard()->text();
        check(copied.contains(local) && !copied.contains(current) &&
              !copied.contains(other), "Select all and copy must use the same scope.");
    }
    check(refreshSiteBoardScopeTrialWindow(*window, {"fixture-material", true, {"202"}}) &&
          find(table.model(), current).isValid(), "Reverified task should return without a database mutation.");
#ifdef _WIN32
    const auto localRow = find(table.model(), local);
    table.selectionModel()->setCurrentIndex(localRow, QItemSelectionModel::ClearAndSelect | QItemSelectionModel::Rows);
    auto* previewAction = window->findChild<QPushButton*>(QStringLiteral("projectNamePreviewAction"));
    check(previewAction && previewAction->isVisible(), "The selected project must have a read-only name preview.");
    bool verified = false, invalidated = false;
    QTimer::singleShot(0, window.get(), [&] {
        auto* dialog = window->findChild<QDialog*>(QStringLiteral("projectNamePreviewDialog"));
        if (!dialog) return;
        auto* input = dialog->findChild<QLineEdit*>(QStringLiteral("projectNamePreviewInput"));
        auto* rows = dialog->findChild<QTreeWidget*>(QStringLiteral("projectNamePreviewCandidates"));
        auto* lookup = dialog->findChild<QPushButton*>(QStringLiteral("projectNamePreviewLookup"));
        if (input && rows && lookup) {
            input->setText(QStringLiteral("  %1  ").arg(current));
            lookup->click();
            const auto* candidate = rows->topLevelItem(0);
            verified = rows->topLevelItemCount() == 1 && candidate &&
                candidate->text(0) == current && candidate->text(1) == QStringLiteral("3");
            if (const auto shot = qEnvironmentVariable("WORKBOX_CPP_NAME_PREVIEW_CAPTURE"); !shot.isEmpty())
                verified = dialog->grab().save(shot, "PNG") && verified;
            input->setText(other);
            lookup->click();
            verified = verified && rows->topLevelItemCount() == 0;
            input->setText(current);
            lookup->click();
            invalidated = refreshSiteBoardScopeTrialWindow(*window, {"fixture-material", false, {"202"}})
                && !dialog->isVisible();
        }
        if (dialog->isVisible()) dialog->reject();
    });
    previewAction->click();
    check(verified && invalidated, "Preview must show the exact target identity, hide other accounts, and close on scope change.");
#endif
}

void testWebsiteCompletionBoard(const std::filesystem::path& source)
{
    using namespace workbox::prototype;
    using namespace workbox::original_site;
    {
        const QJsonObject who{{"username","fixture-complete"},{"name","Material test"},
                              {"role",QStringLiteral("材料")},{"version",3}};
        const auto snapshot = decodeSnapshot({{"account",who},{"rows",QJsonArray{
            QJsonObject{{"id","203"},{"title","same title"},{"owner","Material test"},
                        {"updated","2026-12-12T05:00:00.000002+00:00"},{"status",QStringLiteral("材料完成")}},
            QJsonObject{{"id","204"},{"title","same title"},{"owner","Material test"},
                        {"updated","2026-12-12"},{"status","unknown-future"}}
        }}});
        const auto actor = *snapshot.account;
        auto normal = createPrototypeWindow(source, PrototypeLayout::boardFirst);
        normal->show();
        auto& completed = control<QListView>(*normal, QStringLiteral("已完成列"));
        const auto websiteCards = [&] {
            int count = 0;
            for (int i=0; i<completed.model()->rowCount(); ++i)
                if (completed.model()->index(i,0).data().toString().contains(QStringLiteral("网页已完成"))) ++count;
            return count;
        };
        check(selectNativeSiteBoardAccount(*normal, 1, actor), "Ordinary project window did not select native account.");
        const auto incomplete = beginNativeSiteBoardRead(*normal).value();
        check(!finishNativeSiteBoardRead(*normal,incomplete,actor,snapshot,actor,false) && websiteCards()==0,
              "Incomplete list reached the normal board.");
        const auto checked = beginNativeSiteBoardRead(*normal).value();
        check(finishNativeSiteBoardRead(*normal,checked,actor,snapshot,actor,true) && websiteCards()==1,
              "Verified status did not move only its exact project into the website-completed lane.");
        const auto readStage = [&](const QString& updated, const QString& stage) {
            const auto decoded = decodeSnapshot({{"account",who},{"rows",QJsonArray{
                QJsonObject{{"id","203"},{"title","same title"},{"owner","Material test"},
                            {"updated",updated},{"status",stage}}
            }}});
            const auto next = beginNativeSiteBoardRead(*normal).value();
            return finishNativeSiteBoardRead(*normal,next,actor,decoded,actor,true);
        };
        const auto returnedStage = QStringLiteral("预审退回");
        for (const auto& updated : {QStringLiteral("2026-12-12T05:00:00.000001+00:00"),
                                    QStringLiteral("2026-12-12"),
                                    QStringLiteral("2026-12-12T07:00:00.000000"),
                                    QStringLiteral("2026-02-30T07:00:00.000000+00:00"),
                                    QStringLiteral("2026-12-12T15:00:00.000002-00:00"),
                                    QStringLiteral("2026-12-12T15:00:00.000002-0000"),
                                    QStringLiteral("2026-12-12T15:00:00.000002+0860"),
                                    QStringLiteral("2026-12-12T10:30:00.000002+0530"),
                                    QStringLiteral("2026-12-12T13:00:00.000002+08:00")})
            check(readStage(updated,returnedStage) && websiteCards()==1,
                  "An older, ambiguous or contradictory equal site return displaced completion.");
        check(readStage(QStringLiteral("2026-12-12T05:00:00.000003Z"),returnedStage) && websiteCards()==0,
              "A strictly newer site return did not replace the completed card.");
        check(finishNativeSiteBoardRead(*normal,beginNativeSiteBoardRead(*normal).value(),
                                       actor,snapshot,actor,true) && websiteCards()==0,
              "A stale completion overrode the newer return.");
        check(readStage(QStringLiteral("2026-12-12 13:00:00.00001+08:00"),
                        QStringLiteral("材料完成")) && websiteCards()==1,
              "The newly completed card was not visible before logoff.");
        check(readStage(QStringLiteral("2026-12-12T01:30:00.000011-0330"), returnedStage) && websiteCards()==0,
              "A newer compact negative-offset return did not clear completion.");
        check(readStage(QStringLiteral("2026-12-12T10:30:00.000012+0530"),
                        QStringLiteral("材料完成")) && websiteCards()==1,
              "A newer compact positive-offset completion was not visible.");
        const auto late = beginNativeSiteBoardRead(*normal).value();
        auto otherRole = actor;
        otherRole.role = Role::code;
        check(!selectNativeSiteBoardAccount(*normal,0,otherRole) && websiteCards()==1,
              "An older notification revoked the verified account.");
        check(!selectNativeSiteBoardAccount(*normal,2,otherRole) && websiteCards()==0 &&
              !beginNativeSiteBoardRead(*normal) &&
              !finishNativeSiteBoardRead(*normal,late,actor,snapshot,actor,true),
              "A newer unsupported account left old cards or an old read active.");
        check(!selectNativeSiteBoardAccount(*normal,1,actor) && websiteCards()==0 &&
              !selectNativeSiteBoardAccount(*normal,2,actor) && websiteCards()==0,
              "An outdated authentication restored the former account.");
        check(selectNativeSiteBoardAccount(*normal,3,actor) &&
              readStage(QStringLiteral("2026-12-12T05:00:00.001Z"),QStringLiteral("材料完成")) &&
              websiteCards()==1, "A newly verified session did not restore the board.");
        const auto afterSwitch = beginNativeSiteBoardRead(*normal).value();
        check(revokeNativeSiteBoardAccount(*normal) && websiteCards()==0 &&
              !finishNativeSiteBoardRead(*normal,afterSwitch,actor,snapshot,actor,true),
              "A late result survived explicit logoff on the ordinary window.");
    }
    auto window=createSiteBoardScopeTrialWindow(source, {"fixture-complete",true,{"202","203","204","205","206"},1});
    window->show();
    auto& pending=control<QListView>(*window,QStringLiteral("待开发列"));
    auto& completed=control<QListView>(*window,QStringLiteral("已完成列"));
    auto& table=control<QTableView>(*window,QStringLiteral("项目清单"));
    auto& archive=control<QPushButton>(*window,QStringLiteral("归档或恢复所选项目"));
    auto& target=control<QComboBox>(*window,QStringLiteral("设置选中项目的状态"));
    auto& filter=control<QComboBox>(*window,QStringLiteral("按状态筛选"));
    const auto label=QStringLiteral("网页已完成");
    const auto titles=[&](const auto& view,QString word){
        int count=0;
        for(int row=0;row<view.model()->rowCount();++row)
            if(view.model()->index(row,0).data().toString().contains(word)) ++count;
        return count;
    };
    check(titles(completed,label)==1 && titles(pending,label)==0 && titles(pending,QStringLiteral("same title"))==3,
          "Only the confirmed card belongs in the completed lane, with a website-only label.");
    int verified=-1;
    for(int row=0;row<table.model()->rowCount();++row)
        if(table.model()->index(row,1).data().toString()==label) verified=row;
    check(verified>=0,"The project list must distinguish website state from local delivery.");
    table.selectRow(verified);
    check(!target.isEnabled()&&!archive.isEnabled(),"Website completion must not authorize editing or archive control.");
    filter.setCurrentIndex(filter.findText(QStringLiteral("待开发")));
    check(titles(completed,label)==0 && titles(pending,QStringLiteral("same title"))==3,
          "The pending filter must exclude the completed project.");
    filter.setCurrentIndex(0);
    check(refreshSiteBoardScopeTrialWindow(*window,{"fixture-complete",true,{"202","203","204","205","206"}}) &&
          titles(completed,label)==0 && titles(pending,QStringLiteral("same title"))==3,
          "Without a verified session generation, completion is hidden, never restored to active intake.");
    check(refreshSiteBoardScopeTrialWindow(*window,{"fixture-other",true,{"202"},2}) &&
          titles(completed,label)==1 && titles(pending,QStringLiteral("same title"))==0 &&
          table.selectionModel()->selectedRows().isEmpty(),"Switching accounts must not retain the old project.");
    check(!refreshSiteBoardScopeTrialWindow(*window,{"fixture-complete",true,{"202","203","204","205","206"},1}) &&
          titles(completed,label)==1 && titles(pending,QStringLiteral("same title"))==0,
          "A delayed callback from an older browser session must not replace the active account.");
    check(!refreshSiteBoardScopeTrialWindow(*window,{"fixture-complete",true,{"202","203","204","205","206"},2}),
          "An active browser generation cannot change accounts in place.");
    check(refreshSiteBoardScopeTrialWindow(*window,{"",false,{}}) &&
          titles(completed,label)==0 &&
          !refreshSiteBoardScopeTrialWindow(*window,{"fixture-other",true,{"202"},2}) &&
          titles(completed,label)==0,
          "Signing out must prevent a delayed callback from renewing its revoked browser scope.");
    check(refreshSiteBoardScopeTrialWindow(*window,{"fixture-other",true,{"202"},3}) &&
          titles(completed,label)==1,
          "A newly verified generation can restore the account's board scope.");
}

void testSiteScopeSwitch(const std::filesystem::path& source)
{
    using namespace workbox::prototype;
    auto window = createSiteBoardScopeTrialWindow(source, {"fixture-material", true, {"202", "203"}});
    window->show();
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    auto& search = control<QLineEdit>(*window, QStringLiteral("搜索项目"));
    auto& ready = control<QListView>(*window, QStringLiteral("待交付列"));
    auto& receipt = control<QComboBox>(*window, QStringLiteral("收件回执筛选"));
    auto& archive = control<QPushButton>(*window, QStringLiteral("归档或恢复所选项目"));
    auto& target = control<QComboBox>(*window, QStringLiteral("设置选中项目的状态"));
    const auto first = QStringLiteral("匿名测试待交件");
    const auto foreign = QStringLiteral("匿名另账号项目");
    const auto groupTwo = QStringLiteral("同名批次（same-batch）  共 2 项");
    const auto groupOne = QStringLiteral("同名批次（same-batch）  共 1 项");
    const auto titleAt = [&ready](int row) { return ready.model()->index(row, 0).data().toString(); };
    check(ready.model()->rowCount() == 3 && titleAt(0) == groupTwo && receipt.isHidden(),
          "Initial batch total must include only the two same-account tasks; receipt filter stays absent.");
    search.setText(first);
    check(QTest::qWaitFor([&]{ return ready.model()->rowCount() == 2; }) && titleAt(0) == groupTwo &&
          titleAt(1) == first, "A search narrows rows but retains the verified batch total.");
    auto& layout = control<QComboBox>(*window, QStringLiteral("项目视图"));
    const auto copyVisibleNames = [&table, &layout] {
        const auto previousLayout = layout.currentIndex();
        layout.setCurrentIndex(0);
        check(table.isVisible(), "List layout must be visible for keyboard shortcuts.");
        table.setFocus();
        QTest::keyClick(&table, Qt::Key_A, Qt::ControlModifier);
        QTest::keyClick(&table, Qt::Key_C, Qt::ControlModifier);
        const auto copied = QApplication::clipboard()->text();
        layout.setCurrentIndex(previousLayout);
        return copied;
    };
    const auto useIsolatedClipboard = QGuiApplication::platformName() == QStringLiteral("offscreen");
    if (useIsolatedClipboard) {
        check(copyVisibleNames() == first,
              "Select-all and copy must respect both the verified account and its active search.");
    }
    table.selectRow(0);
    check(!target.isEnabled() && !archive.isEnabled(), "Scoped fixture actions must remain read-only.");
    check(refreshSiteBoardScopeTrialWindow(*window, {"fixture-b", true, {"202"}}) &&
          ready.model()->rowCount() == 0 && table.selectionModel()->selectedRows().isEmpty(),
          "Changing account must clear selection even when both accounts use the same task ID.");
    search.clear();
    check(QTest::qWaitFor([&]{ return ready.model()->rowCount() == 2; }) && titleAt(0) == groupOne &&
          titleAt(1) == foreign && !target.isEnabled() && !archive.isEnabled(),
          "The second account must get only its own project and batch total.");
    if (useIsolatedClipboard) {
        const auto copied = copyVisibleNames().split(u'\n');
        check(copied.contains(foreign) && !copied.contains(first),
              "After switching accounts, select-all and copy must exclude previously visible titles.");
    }
}

void testSiteScopeRefreshTiming(const std::filesystem::path& source)
{
    using namespace workbox::prototype;
    SiteBoardScopeTrial scope{"fixture-dense", true, {}};
    for (int i = 100; i < 500; ++i) scope.taskIds.push_back(std::to_string(i));
    auto baseline = createPrototypeWindow(source, PrototypeLayout::boardFirst);
    auto scoped = createSiteBoardScopeTrialWindow(source, scope);
    baseline->show();
    scoped->show();
    QApplication::processEvents();
    auto& filter = control<QComboBox>(*baseline, QStringLiteral("按状态筛选"));
    auto& baseTable = control<QTableView>(*baseline, QStringLiteral("项目清单"));
    auto& scopedTable = control<QTableView>(*scoped, QStringLiteral("项目清单"));
    QSignalSpy baseReset(baseTable.model(), &QAbstractItemModel::modelReset);
    QSignalSpy scopedReset(scopedTable.model(), &QAbstractItemModel::modelReset);
    check(scopedTable.model()->rowCount() == 876 && baseTable.model()->rowCount() == 876,
          "The benchmark only compares identical 876-row panels.");
    for (const auto* lane : {"待开发列", "待交付列", "已完成列"}) {
        const auto label = QString::fromUtf8(lane);
        const auto cards = [](const QAbstractItemModel* model) {
            QStringList values;
            for (int row = 0; row < model->rowCount(); ++row) {
                const auto item = model->index(row, 0);
                if (item.flags().testFlag(Qt::ItemIsSelectable)) values.push_back(item.data().toString());
            }
            values.sort();
            return values;
        };
        check(cards(control<QListView>(*baseline, label).model()) ==
              cards(control<QListView>(*scoped, label).model()),
              "Both benchmarks need the same visible cards and titles.");
    }
    const auto time = [](QWidget& window, auto&& refresh) {
        QElapsedTimer clock;
        clock.start();
        refresh();
        QApplication::processEvents();
        check(!window.grab().isNull(), "Unable to paint the refreshed board.");
        return clock.nsecsElapsed() / 1e6;
    };
    const auto refRun = [&] { return time(*baseline, [&] { filter.currentIndexChanged(filter.currentIndex()); }); };
    const auto scopeRun = [&] { return time(*scoped, [&] {
        check(refreshSiteBoardScopeTrialWindow(*scoped, scope), "Scoped refresh failed.");
    }); };
    for (int warmup = 0; warmup < 3; ++warmup) { refRun(); scopeRun(); }
    std::array<double, 48> reference{}, verified{};
    for (std::size_t i = 0; i < reference.size(); ++i) {
        if (i % 2 == 0) { reference[i] = refRun(); verified[i] = scopeRun(); }
        else { verified[i] = scopeRun(); reference[i] = refRun(); }
    }
    check(baseReset.size() == scopedReset.size(), "Both paths must use the same Qt model refresh behavior.");
    std::sort(reference.begin(), reference.end());
    std::sort(verified.begin(), verified.end());
    std::cout << "876-row Qt reload+offscreen paint, 48 each (ms): unscoped median "
              << (reference[23] + reference[24]) / 2 << ", p95 " << reference[45]
              << "; scoped median " << (verified[23] + verified[24]) / 2 << ", p95 " << verified[45] << '\n';
}

void testImportInSameWindow(const QString& source, const QString& config, const QString& port)
{
    using namespace workbox::prototype;
    const QFileInfo fixture(source);
    const auto root = fixture.dir();
    check(fixture.fileName() == QStringLiteral("anonymous-copy.db") &&
        root.dirName().startsWith(QStringLiteral("wb-identity-")) &&
        QFileInfo(config).absolutePath() == root.absolutePath(), "Expected isolated import fixtures.");
    const auto path = root.absoluteFilePath(QStringLiteral("snapshot.json"));
    const QDir bin(QCoreApplication::applicationDirPath());
#ifdef _WIN32
    const auto suffix = QStringLiteral(".exe");
#else
    const auto suffix = QString();
#endif
    auto window = createImportTrialWindow(nativePath(source));
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    auto& pending = control<QListView>(*window, QStringLiteral("待开发列"));
    auto* action = new QPushButton(QStringLiteral("读取隔离测试站"));
    auto* layout = qobject_cast<QVBoxLayout*>(window->layout());
    check(layout != nullptr, "Expected an actual prototype window.");
    layout->insertWidget(0, action);
    QProcess browser, importer;
    browser.setWorkingDirectory(root.absolutePath());
    importer.setWorkingDirectory(root.absolutePath());
    browser.setProgram(bin.absoluteFilePath(QStringLiteral("native_webengine_loopback") + suffix));
    browser.setArguments({config, port});
    importer.setProgram(bin.absoluteFilePath(QStringLiteral("original_site_identity_trial") + suffix));
    importer.setArguments({source, path, QStringLiteral("--create-fixture")});
    qint64 acceptedProject = 0;
    int outcome = 0;
    auto finish = [&](int code) { outcome = code; action->setEnabled(true); };
    QObject::connect(action, &QPushButton::clicked, window.get(), [&] {
        if (browser.state() != QProcess::NotRunning || importer.state() != QProcess::NotRunning) return;
        outcome = 0;
        action->setEnabled(false);
        browser.start();
    });
    QObject::connect(&browser, &QProcess::finished, window.get(), [&](int code, QProcess::ExitStatus state) {
        const auto reply = browser.readAllStandardOutput();
        browser.readAllStandardError();
        if (code == 5 && state == QProcess::NormalExit && reply.isEmpty()) { finish(2); return; }
        const auto packet = QJsonDocument::fromJson(reply).object();
        if (code != 0 || state != QProcess::NormalExit || reply.size() > 65536 ||
            packet.value("listed") != true || packet.value("account") != QStringLiteral("fixture-a") ||
            packet.value("tasks").toArray() != QJsonArray{QStringLiteral("991001")}) { finish(-1); return; }
        const auto record = QJsonDocument(packet.value("snapshot").toObject()).toJson(QJsonDocument::Compact);
        QSaveFile snapshot(path);
        if (!snapshot.open(QIODevice::WriteOnly) || snapshot.write(record) != record.size() || !snapshot.commit()) {
            finish(-1); return;
        }
        importer.start();
    });
    QObject::connect(&importer, &QProcess::finished, window.get(), [&](int code, QProcess::ExitStatus state) {
        const auto reply = QJsonDocument::fromJson(importer.readAllStandardOutput()).array();
        importer.readAllStandardError();
        const auto row = reply.size() == 1 ? reply.first().toObject() : QJsonObject{};
        bool validId = false;
        const auto project = row.value("project").toString().toLongLong(&validId);
        if (code != 0 || state != QProcess::NormalExit || !validId || row.value("workspace") != QStringLiteral("ready") ||
            (acceptedProject > 0 && acceptedProject != project) || !refreshImportTrialWindow(*window, project)) {
            finish(-1); return;
        }
        acceptedProject = project;
        finish(1);
    });
    window->show();
    if (QGuiApplication::platformName() == QStringLiteral("windows"))
        check(QTest::qWaitForWindowExposed(window.get()), "Expected a real native window.");
    const auto baseline = table.model()->rowCount();
    table.selectRow(0);
    const auto oldSelection = table.currentIndex().data();
    const auto run = [&](int expected) {
        QTest::mouseClick(action, Qt::LeftButton);
        check(!action->isEnabled(), "The import should enter an asynchronous wait.");
        check(QTest::qWaitFor([&] {return action->isEnabled();}, 19000), "The import did not complete.");
        check(outcome == expected, "The fixture importer did not produce the expected outcome.");
        check(table.currentIndex().data() == oldSelection && table.selectionModel()->selectedRows().size() == 1,
            "Refreshing the same window must preserve the previous project selection.");
        int matches = 0;
        for (int row=0; row<table.model()->rowCount(); ++row)
            matches += table.model()->index(row,0).data().toString() == QStringLiteral("Anonymous import retry");
        check(table.model()->rowCount() == baseline + 1 && matches == 1, "Expected one new project in the same window.");
        int visibleCards = 0;
        for (int row=0; row<pending.model()->rowCount(); ++row)
            visibleCards += pending.model()->index(row,0).data().toString() == QStringLiteral("Anonymous import retry");
        check(pending.isVisible() && visibleCards == 1, "The visible board did not show exactly one imported card.");
    };
    run(1);
    run(1);
    run(2);
    std::cout << "Single-window asynchronous import preserved selection; repeat added no duplicate; account switch made no changes\n";
}

void testImportedWorkspace(const std::filesystem::path& source, bool registered)
{
    const auto window = workbox::prototype::createPrototypeWindow(source);
    window->show();
    if (QGuiApplication::platformName() == QStringLiteral("windows"))
        check(QTest::qWaitForWindowExposed(window.get()), "The native window was not exposed.");
    auto& search = control<QLineEdit>(*window, QStringLiteral("搜索项目"));
    auto& table = control<QTableView>(*window, QStringLiteral("项目清单"));
    search.setText(QStringLiteral("Anonymous import retry"));
    QTest::qWait(260);
    check(table.model()->rowCount() == 1, "The imported task must be displayed once.");
    clickProject(table, 0, Qt::NoModifier);
    const auto directory = registered ? QStringLiteral("工作目录已登记") : QStringLiteral("工作目录待建立");
    const auto showsState = [&] {
        for (const auto* label : window->findChildren<QLabel*>()) {
            const auto lines = label->text().split(u'\n');
            if (lines.contains(QStringLiteral("这是家任务编号  991001")) && lines.contains(directory))
                return true;
        }
        return false;
    };
    check(showsState(), "The selected project has the wrong task or directory state.");
    auto& layout = control<QComboBox>(*window, QStringLiteral("项目视图"));
    layout.setCurrentIndex(1);
    auto& lane = control<QListView>(*window, QStringLiteral("待开发列"));
    const auto card = lane.model()->index(1, 0);
    check(lane.model()->rowCount() == 2 &&
              !lane.model()->index(0, 0).flags().testFlag(Qt::ItemIsSelectable) &&
              card.data().toString() == QStringLiteral("Anonymous import retry"),
          "The imported task must be displayed once on the board.");
    check(!lane.visualRect(card).isEmpty(), "The imported card is not visible.");
    QTest::mouseClick(lane.viewport(), Qt::LeftButton, Qt::NoModifier, lane.visualRect(card).center());
    layout.setCurrentIndex(0);
    check(table.selectionModel()->selectedRows().size() == 1 && showsState(),
          "Changing the project view lost the current task.");
    auto* apply = window->findChild<QPushButton*>(QStringLiteral("applyProjectStatus"));
    check(apply && apply->isEnabled(), "The private snapshot cannot exercise the refresh contract.");
    QTest::mouseClick(apply, Qt::LeftButton);
    check(table.model()->rowCount() == 1 && table.selectionModel()->selectedRows().size() == 1 && showsState(),
          "Local refresh lost or duplicated the imported task.");
    search.setText(QStringLiteral("Old local title"));
    QTest::qWait(260);
    check(table.model()->rowCount() == 1, "The existing project disappeared.");
    std::cout << "Workspace state and selection checked through "
              << QGuiApplication::platformName().toStdString() << " Qt window\n";
}

}  // namespace

int main(int argc, char* argv[])
{
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
    workbox::prototype::prepareFluentWorkspace();
#endif
    QApplication app(argc, argv);
    try {
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
        workbox::prototype::initializeFluentWorkspace();
#endif
        check(app.arguments().size() >= 2, "Specify an anonymous fixture database.");
        const QTemporaryDir preferenceRoot;
        check(preferenceRoot.isValid(), "Cannot create private test preferences.");
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, preferenceRoot.path());
        if (app.arguments().size() == 3 && app.arguments().at(1) == QStringLiteral("--website-completion-board")) {
            testWebsiteCompletionBoard(nativePath(app.arguments().at(2)));
            return 0;
        }
        if (app.arguments().size() == 3 && app.arguments().at(1) == QStringLiteral("--site-scope-switch-contract")) {
            testSiteScopeSwitch(nativePath(app.arguments().at(2)));
            return 0;
        }
        if (app.arguments().size() == 3 && app.arguments().at(1) == QStringLiteral("--site-scope-refresh-probe")) {
            testSiteScopeRefreshTiming(nativePath(app.arguments().at(2)));
            return 0;
        }
        if (app.arguments().size() == 3 && app.arguments().at(1) == QStringLiteral("--board-layout-contract")) {
            testBoardFirst(nativePath(app.arguments().at(2)));
            return 0;
        }
        if (app.arguments().size() == 3 && app.arguments().at(1) == QStringLiteral("--registered-materials-contract")) {
            testRegisteredMaterials(nativePath(app.arguments().at(2)));
            return 0;
        }
        if (app.arguments().size() == 6 && app.arguments().at(1) == QStringLiteral("--pending-zip-site-proof")) {
            const auto database = nativePath(app.arguments().at(2));
            const workbox::prototype::ProjectStore store(database);
            const auto proof = store.verifyPendingZipSiteDelivery(app.arguments()[3].toLongLong(),
                app.arguments()[4].toLongLong(), app.arguments()[5].toLongLong(), database.parent_path());
            if (!proof) {
                std::cout << "refused\n";
                return 0;
            }
            std::cout << proof->eventId << ' ' << proof->round << ' ' << proof->account << ' ' << proof->task
                      << ' ' << proof->revision << '\n';
            return 0;
        }
        if (app.arguments().size() == 3 && (app.arguments().at(1) == QStringLiteral("--urgency-contract") ||
                                           app.arguments().at(1) == QStringLiteral("--legacy-urgency-contract"))) {
            testUrgency(nativePath(app.arguments().at(2)), app.arguments().at(1) == QStringLiteral("--legacy-urgency-contract"));
            return 0;
        }
        if (app.arguments().size() == 5 && app.arguments().at(1) == QStringLiteral("--same-window-import-contract")) {
            testImportInSameWindow(app.arguments().at(2), app.arguments().at(3), app.arguments().at(4));
            return 0;
        }
        if (app.arguments().size() == 4 && app.arguments().at(1) == QStringLiteral("--imported-workspace-contract")) {
            testImportedWorkspace(nativePath(app.arguments().at(2)), app.arguments().at(3) == QStringLiteral("registered"));
            return 0;
        }
        if (app.arguments().size() == 5 && app.arguments().at(1) == QStringLiteral("--collaboration-state-contract")) {
            testCollaborationState(nativePath(app.arguments().at(2)), app.arguments().at(3), app.arguments().at(4));
            return 0;
        }
        if (app.arguments().size() == 3 && app.arguments().at(1) == QStringLiteral("--render-timing-contract")) {
            testRenderTiming(nativePath(app.arguments().at(2)));
            return 0;
        }
        if (app.arguments().size() == 3 && app.arguments().at(1) == QStringLiteral("--scrolled-lane-contract")) {
            testLaneCompaction(nativePath(app.arguments().at(2)), true);
            return 0;
        }
        if (app.arguments().size() == 3 && app.arguments().at(1) == QStringLiteral("--created-date-contract")) {
            testCreatedDateRange(nativePath(app.arguments().at(2)));
            return 0;
        }
        if (app.arguments().size() == 3 && app.arguments().at(1) == QStringLiteral("--receipt-lane-contract")) {
            testReceiptLaneGroups(nativePath(app.arguments().at(2)));
            return 0;
        }
        if (app.arguments().size() == 5 && app.arguments().at(1) == QStringLiteral("--original-site-batch-contract")) {
            testOriginalLaneGroups(nativePath(app.arguments().at(2)));
            return 0;
        }
        const auto fontPath = qEnvironmentVariable("WORKBOX_CPP_TEST_FONT");
        if (!fontPath.isEmpty()) {
            const auto font = QFontDatabase::addApplicationFont(fontPath);
            check(font >= 0, "Unable to load the capture font.");
            QApplication::setFont(QFont(QFontDatabase::applicationFontFamilies(font).first(), 9));
        }
        if (app.arguments().size() == 3 && app.arguments().at(1) == QStringLiteral("--project-details-contract")) {
            testProjectDetailsEdit(nativePath(app.arguments().at(2)));
            return 0;
        }
        const auto source = nativePath(app.arguments().at(1));
        testStartupIntegration(source);
        testBoardFirst(source);
        testSiteBoardScope(source);
        if (QGuiApplication::platformName() == QStringLiteral("offscreen")) testCopyStart(source);
        testWindow(source);
        testProjectDetailsEdit(source);
        testFontScale(source);
        testBoardLanes(source);
        testBoardProjectionOracle(source);
        testLaneCompaction(source);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
