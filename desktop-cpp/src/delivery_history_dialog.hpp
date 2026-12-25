#pragma once
#include "delivery_history.hpp"
#include <QDialog>
#include <functional>

class QComboBox;
class QDateEdit;
class QLabel;
class QTableWidget;

namespace workbox::prototype {

class DeliveryHistoryDialog final : public QDialog {
public:
    using Read=std::function<ProjectDeliveryHistory(std::optional<std::string>)>;
    DeliveryHistoryDialog(QWidget* parent,std::int64_t projectId,Read);
    void invalidate();
    std::int64_t projectId() const noexcept {return projectId_;}
private:
    void refresh();
    std::int64_t projectId_;
    Read read_;
    QComboBox* range_{};
    QDateEdit* date_{};
    QLabel* status_{};
    QTableWidget* events_{};
    bool invalidated_{};
};
} // namespace workbox::prototype
