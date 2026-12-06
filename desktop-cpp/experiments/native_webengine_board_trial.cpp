#include "prototype_window.hpp"

#include <QApplication>
#include <QComboBox>
#include <QCoreApplication>
#include <QDir>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QProcess>
#include <QPushButton>
#include <QSettings>
#include <QTableView>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>
#include <QVBoxLayout>

#include <filesystem>
#include <iostream>

int main(int argc, char** argv)
{
    QApplication app(argc, argv);
    const auto args = app.arguments();
    bool portOk = false;
    const auto port = args.size() == 4 ? args[3].toInt(&portOk) : 0;
    if (!portOk || port < 1024 || port > 65535)
        return 2;
    QTemporaryDir settings;
    if (!settings.isValid())
        return 2;
    QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, settings.path());
    QSettings::setPath(QSettings::IniFormat, QSettings::SystemScope, settings.path());
#ifdef _WIN32
    const auto source = std::filesystem::path(args[1].toStdWString());
    const auto program = QStringLiteral("native_webengine_loopback.exe");
#else
    const auto source = std::filesystem::path(args[1].toStdString());
    const auto program = QStringLiteral("native_webengine_loopback");
#endif
    auto window = workbox::prototype::createPrototypeWindow(source);
    auto* layout = qobject_cast<QVBoxLayout*>(window->layout());
    if (!layout)
        return 3;
    auto* panel = new QHBoxLayout;
    auto* status = new QLabel;
    auto* retry = new QPushButton(QStringLiteral("重新同步测试站"));
    auto* result = new QLabel;
    result->setTextFormat(Qt::PlainText);
    panel->addWidget(status);
    panel->addWidget(retry);
    panel->addWidget(result, 1);
    layout->insertLayout(0, panel);
    QProcess browser;
    browser.setProgram(QDir(QCoreApplication::applicationDirPath()).filePath(program));
    browser.setArguments({args[2], QString::number(port)});
    const auto failed = [&] {
        status->setText(QStringLiteral("测试站不可用"));
        result->clear();
        retry->setEnabled(true);
    };
    const auto start = [&] {
        if (browser.state() != QProcess::NotRunning)
            return;
        result->clear();
        status->setText(QStringLiteral("正在同步测试站"));
        retry->setEnabled(false);
        browser.start();
    };
    QObject::connect(retry, &QPushButton::clicked, window.get(), start);
    QObject::connect(&browser, &QProcess::errorOccurred, window.get(), [&](QProcess::ProcessError error) {
        if (error == QProcess::FailedToStart)
            failed();
    });
    QObject::connect(&browser, &QProcess::finished, window.get(), [&](int code, QProcess::ExitStatus exit) {
        const auto packet = QJsonDocument::fromJson(browser.readAllStandardOutput()).object();
        browser.readAllStandardError();
        if (exit != QProcess::NormalExit || code != 0 ||
            packet.value("account") != QJsonValue(QStringLiteral("fixture-a")) ||
            packet.value("listed") != QJsonValue(true) ||
            packet.value("tasks").toArray() != QJsonArray{QStringLiteral("201")}) {
            failed();
            return;
        }
        status->setText(QStringLiteral("测试站已同步"));
        result->setText(QStringLiteral("测试站任务 · 201"));
        retry->setEnabled(true);
    });
    QTableView* table = nullptr;
    for (auto* view : window->findChildren<QTableView*>())
        if (view->accessibleName() == QStringLiteral("项目清单"))
            table = view;
    window->show();
    if (!table || !table->model() || table->model()->rowCount() < 1)
        return 3;
    const auto rowCount = table->model()->rowCount();
    const auto first = table->model()->index(0, 0);
    const auto firstTitle = first.data();
    table->setCurrentIndex(first);
    const auto matchesLocalSelection = [&] {
        return table->model()->rowCount() == rowCount && table->currentIndex() == first &&
               table->currentIndex().data() == firstTitle;
    };
    bool heartbeat = false;
    start();
    QTimer::singleShot(0, &app, [&] { heartbeat = !retry->isEnabled() && browser.state() != QProcess::NotRunning; });
    if (!QTest::qWaitFor([&] { return retry->isEnabled(); }, 15000) || !heartbeat ||
        status->text() != QStringLiteral("测试站不可用") || !result->text().isEmpty() || !matchesLocalSelection())
        return 4;
    QTest::mouseClick(retry, Qt::LeftButton);
    if (retry->isEnabled() || !QTest::qWaitFor([&] { return retry->isEnabled(); }, 15000) ||
        status->text() != QStringLiteral("测试站已同步") ||
        result->text() != QStringLiteral("测试站任务 · 201") || !matchesLocalSelection())
        return 5;
    QTest::mouseClick(retry, Qt::LeftButton);
    if (!QTest::qWaitFor([&] { return retry->isEnabled(); }, 15000) ||
        result->text() != QStringLiteral("测试站任务 · 201") || !matchesLocalSelection())
        return 6;
    QTest::mouseClick(retry, Qt::LeftButton);
    if (!QTest::qWaitFor([&] { return retry->isEnabled(); }, 15000) ||
        status->text() != QStringLiteral("测试站不可用") || !result->text().isEmpty() ||
        !matchesLocalSelection())
        return 7;
    std::cout << "unavailable, same-window retry, repeated snapshot, account switched, local selection unchanged\n";
    return 0;
}
