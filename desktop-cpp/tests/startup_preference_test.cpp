#include "startup_preference.hpp"
#include "startup_settings_row.hpp"

#include <QCheckBox>
#include <QFile>
#include <QLabel>
#include <QPushButton>
#include <QTemporaryDir>
#include <QtTest>

using namespace workbox::prototype;

class Store final : public StartupStore {
public:
    StartupRead read() override { return {readable, entry}; }
    Write replace(const std::optional<StartupEntry>& expected,
                  const std::optional<StartupEntry>& desired) override
    {
        ++writes;
        if (next == Write::Changed) {
            entry = other();
            return next;
        }
        if (next == Write::Failed) return next;
        if (entry != expected) return Write::Changed;
        if (persist) entry = desired;
        return Write::Applied;
    }
    static StartupEntry other() { return {QStringLiteral("other"), QStringLiteral("foreign"), {}}; }
    std::optional<StartupEntry> entry;
    bool readable = true;
    bool persist = true;
    Write next = Write::Applied;
    int writes = 0;
};

class StartupPreferenceTest final : public QObject {
    Q_OBJECT
private slots:
    void lifecycle();
    void preservesOthers();
    void writeVerification();
    void rejectsInvalidTarget();
    void refusesMovedDatabase();
    void checksSettingsReadback();
};

struct Fixture {
    QTemporaryDir temp;
    QString executable = temp.filePath(QStringLiteral("Work Box.exe"));
    QString database = temp.filePath(QStringLiteral("联调 01.sqlite"));
    Store store;
    void files()
    {
        QFile exe(executable), db(database);
        QVERIFY(exe.open(QIODevice::WriteOnly));
        QVERIFY(db.open(QIODevice::WriteOnly));
    }
    StartupPreference preference() { return {store, executable, database}; }
};

void StartupPreferenceTest::lifecycle()
{
    Fixture f;
    f.files();
    auto p = f.preference();
    QCOMPARE(p.state(), StartupState::Off);
    QCOMPARE(p.setEnabled(false), StartupState::Off);
    QCOMPARE(f.store.writes, 0);
    QCOMPARE(p.setEnabled(true), StartupState::On);
    QVERIFY(f.store.entry.has_value());
    QCOMPARE(f.store.entry->executable, QFileInfo(f.executable).canonicalFilePath());
    const QStringList args{QStringLiteral("--background"), QFileInfo(f.database).canonicalFilePath()};
    QCOMPARE(f.store.entry->arguments, args);
    QCOMPARE(p.setEnabled(true), StartupState::On);
    QCOMPARE(f.store.writes, 1);
    QCOMPARE(p.setEnabled(false), StartupState::Off);
    QVERIFY(!f.store.entry.has_value());
    QCOMPARE(f.store.writes, 2);
}

void StartupPreferenceTest::preservesOthers()
{
    Fixture f;
    f.files();
    auto p = f.preference();
    f.store.entry = Store::other();
    QCOMPARE(p.setEnabled(true), StartupState::Conflict);
    QCOMPARE(p.setEnabled(false), StartupState::Conflict);
    QCOMPARE(f.store.writes, 0);
    QCOMPARE(*f.store.entry, Store::other());
    f.store.entry.reset();
    QCOMPARE(p.setEnabled(true), StartupState::On);
    f.store.entry->arguments.append(QStringLiteral("--extra"));
    const auto changed = *f.store.entry;
    QCOMPARE(p.setEnabled(false), StartupState::Stale);
    QCOMPARE(p.setEnabled(true), StartupState::Stale);
    QCOMPARE(*f.store.entry, changed);
    QCOMPARE(f.store.writes, 1);
}

void StartupPreferenceTest::writeVerification()
{
    Fixture f;
    f.files();
    auto p = f.preference();
    f.store.readable = false;
    QCOMPARE(p.setEnabled(true), StartupState::Unavailable);
    QCOMPARE(f.store.writes, 0);
    f.store.readable = true;
    f.store.next = Store::Write::Failed;
    QCOMPARE(p.setEnabled(true), StartupState::Unavailable);
    f.store.next = Store::Write::Applied;
    f.store.persist = false;
    QCOMPARE(p.setEnabled(true), StartupState::VerificationFailed);
    f.store.next = Store::Write::Changed;
    QCOMPARE(p.setEnabled(true), StartupState::Conflict);
    QCOMPARE(*f.store.entry, Store::other());
}

void StartupPreferenceTest::rejectsInvalidTarget()
{
    Fixture f;
    auto missing = f.preference();
    QCOMPARE(missing.setEnabled(true), StartupState::Unavailable);
    f.files();
    StartupPreference relative(f.store, f.executable, QStringLiteral("other.sqlite"));
    QCOMPARE(relative.setEnabled(true), StartupState::Unavailable);
    QCOMPARE(f.store.writes, 0);
}

void StartupPreferenceTest::refusesMovedDatabase()
{
    Fixture f;
    f.files();
    auto p = f.preference();
    QCOMPARE(p.setEnabled(true), StartupState::On);
    QVERIFY(QFile::rename(f.database, f.temp.filePath(QStringLiteral("moved.sqlite"))));
    QCOMPARE(p.state(), StartupState::Stale);
    QCOMPARE(p.setEnabled(false), StartupState::Stale);
    QVERIFY(f.store.entry.has_value());
    QCOMPARE(f.store.writes, 1);
}

void StartupPreferenceTest::checksSettingsReadback()
{
    Fixture f;
    f.files();
    auto testStore = std::make_unique<Store>();
    auto* store = testStore.get();
    std::unique_ptr<QWidget> row(createStartupSettingsRow(nullptr, std::move(testStore), f.executable, f.database));
    row->show();
    if (QGuiApplication::platformName() == QStringLiteral("windows"))
        QVERIFY(QTest::qWaitForWindowExposed(row.get()));
    auto* toggle = row->findChild<QCheckBox*>(QStringLiteral("startupSettingsToggle"));
    auto* status = row->findChild<QLabel*>(QStringLiteral("startupSettingsStatus"));
    auto* refresh = row->findChild<QPushButton*>(QStringLiteral("startupSettingsRefresh"));
    QVERIFY(toggle && status && refresh);
    QVERIFY(toggle->isEnabled());
    QCOMPARE(toggle->checkState(), Qt::Unchecked);
    QCOMPARE(status->text(), QStringLiteral("未开启"));

    store->persist = false;
    QTest::mouseClick(toggle, Qt::LeftButton, Qt::NoModifier, QPoint(6, toggle->height() / 2));
    QCOMPARE(toggle->checkState(), Qt::Unchecked);
    QCOMPARE(status->text(), QStringLiteral("未能确认修改，请重新核对"));
    QVERIFY(!store->entry);

    store->persist = true;
    QTest::mouseClick(toggle, Qt::LeftButton, Qt::NoModifier, QPoint(6, toggle->height() / 2));
    QCOMPARE(toggle->checkState(), Qt::Checked);
    QCOMPARE(status->text(), QStringLiteral("已开启"));

    store->entry = Store::other();
    QTest::mouseClick(refresh, Qt::LeftButton);
    QCOMPARE(toggle->checkState(), Qt::PartiallyChecked);
    QVERIFY(!toggle->isEnabled());
    QCOMPARE(status->text(), QStringLiteral("存在其他启动项，未修改"));
    QCOMPARE(*store->entry, Store::other());
    QCOMPARE(store->writes, 2);
}

QTEST_MAIN(StartupPreferenceTest)
#include "startup_preference_test.moc"
