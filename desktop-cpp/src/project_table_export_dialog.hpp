#pragma once
#include "project_table_export.hpp"
#include <QDialog>
#include <QPointer>
#include <functional>
class QFileDialog;
class QLabel;
class QPushButton;
class QTableWidget;
namespace workbox::prototype {
class ProjectTableExportDialog final : public QDialog {
public:
    using ReadCurrent=std::function<std::optional<ProjectTablePayload>()>;
    ProjectTableExportDialog(QWidget*,ProjectTablePayload,ReadCurrent,std::filesystem::path,bool allowFixturePublish);
    void invalidate();
private:
    void chooseDestination();
    void writeDestination();
    std::optional<ProjectTablePayload> current()const;
    ProjectTablePayload payload_;
    ReadCurrent read_;
    std::filesystem::path source_;
    bool allowPublish_,invalid_{};
    QPointer<QFileDialog> picker_;
    QTableWidget* table_{};
    QPushButton* save_{};
    QLabel* message_{};
};
}
