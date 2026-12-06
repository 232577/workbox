#include "startup_preference.hpp"

#include <QFile>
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

QTEST_APPLESS_MAIN(StartupPreferenceTest)
#include "startup_preference_test.moc"
