#pragma once
#include "material_check_trial.hpp"
#include <QDialog>
#include <QTimer>
#include <functional>
#include <future>
#include <thread>
class QLabel;
class QPushButton;
class QTableWidget;
namespace workbox::prototype {
class MaterialCheckDialog final:public QDialog {
public:
    using Current=std::function<bool()>;
    MaterialCheckDialog(QWidget*,std::filesystem::path,std::int64_t,Current);
    ~MaterialCheckDialog()override;
    std::int64_t projectId()const noexcept{return project_;}
    void invalidate();
    void reject()override;
private:
    void refresh();
    void poll();
    void render(const MaterialCheckResult&);
    void clear();
    std::filesystem::path source_;
    std::int64_t project_{};
    Current current_;
    bool invalidated_{},closing_{};
    std::jthread worker_;
    std::future<MaterialCheckResult> result_;
    QTimer timer_;
    QLabel* status_{};
    QTableWidget *rules_{},*files_{};
    QPushButton *refresh_{},*close_{};
};
}
