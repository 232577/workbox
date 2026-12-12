#include "startup_settings_row.hpp"
#include "startup_preference.hpp"

#include <QCheckBox>
#include <QHBoxLayout>
#include <QLabel>
#include <QPushButton>
#include <QSignalBlocker>
#include <QWidget>
#include <utility>

namespace workbox::prototype {
namespace {
QString statusText(StartupState state)
{
    switch (state) {
    case StartupState::Off: return QStringLiteral("未开启");
    case StartupState::On: return QStringLiteral("已开启");
    case StartupState::Conflict: return QStringLiteral("存在其他启动项，未修改");
    case StartupState::Stale: return QStringLiteral("启动目标已变更，未修改");
    case StartupState::Unavailable: return QStringLiteral("无法读取或修改启动项");
    case StartupState::VerificationFailed: return QStringLiteral("未能确认修改，请重新核对");
    }
    return {};
}

class StartupSettingsRow final : public QWidget {
public:
    StartupSettingsRow(QWidget* parent, std::unique_ptr<StartupStore> store,
                       const QString& executable, const QString& database)
        : QWidget(parent), store_(std::move(store)), preference_(*store_, executable, database)
    {
        auto* layout = new QHBoxLayout(this);
        layout->setContentsMargins(0, 0, 0, 0);
        toggle_ = new QCheckBox(QStringLiteral("开机后自动启动"), this);
        toggle_->setObjectName(QStringLiteral("startupSettingsToggle"));
        layout->addWidget(toggle_);
        status_ = new QLabel(this);
        status_->setObjectName(QStringLiteral("startupSettingsStatus"));
        status_->setTextFormat(Qt::PlainText);
        layout->addWidget(status_);
        auto* refresh = new QPushButton(QStringLiteral("核对"), this);
        refresh->setObjectName(QStringLiteral("startupSettingsRefresh"));
        refresh->setAccessibleName(QStringLiteral("核对自动启动状态"));
        layout->addWidget(refresh);
        connect(refresh, &QPushButton::clicked, this, [this] { refreshState(); });
        connect(toggle_, &QCheckBox::clicked, this, [this](bool checked) {
            const auto result = preference_.setEnabled(checked);
            if (result == StartupState::VerificationFailed || result == StartupState::Unavailable) {
                showState(result, preference_.state());
            } else {
                showState(result, result);
            }
        });
        refreshState();
    }

private:
    void refreshState()
    {
        const auto state = preference_.state();
        showState(state, state);
    }

    void showState(StartupState message, StartupState checked)
    {
        const QSignalBlocker block(toggle_);
        const bool known = checked == StartupState::On || checked == StartupState::Off;
        toggle_->setTristate(!known);
        toggle_->setCheckState(!known ? Qt::PartiallyChecked
                                     : checked == StartupState::On ? Qt::Checked : Qt::Unchecked);
        toggle_->setEnabled(known);
        status_->setText(statusText(message));
    }
    std::unique_ptr<StartupStore> store_;
    StartupPreference preference_;
    QCheckBox* toggle_ = nullptr;
    QLabel* status_ = nullptr;
};
}

QWidget* createStartupSettingsRow(QWidget* parent, std::unique_ptr<StartupStore> store,
                                  const QString& executable, const QString& database)
{
    return store ? new StartupSettingsRow(parent, std::move(store), executable, database) : nullptr;
}
}
