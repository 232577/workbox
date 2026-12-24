#include "project_table_export_dialog.hpp"
#include <QDialogButtonBox>
#include <QFileDialog>
#include <QHeaderView>
#include <QLabel>
#include <QPushButton>
#include <QTableWidget>
#include <QVBoxLayout>
namespace workbox::prototype {
namespace {
QString q(std::string_view s){return QString::fromUtf8(s.data(),static_cast<qsizetype>(s.size()));}
QString qpath(const std::filesystem::path& p){const auto s=p.u8string();return QString::fromUtf8(reinterpret_cast<const char*>(s.data()),static_cast<qsizetype>(s.size()));}
}
ProjectTableExportDialog::ProjectTableExportDialog(QWidget* parent,ProjectTablePayload payload,ReadCurrent read,
    std::filesystem::path source,bool allowFixturePublish)
    :QDialog(parent),payload_(std::move(payload)),read_(std::move(read)),source_(std::move(source)),allowPublish_(allowFixturePublish){
    setAttribute(Qt::WA_DeleteOnClose);setObjectName("projectTableExportDialog");setWindowTitle(QStringLiteral("所选项目表"));
    setWindowModality(Qt::WindowModal);resize(900,440);
    auto* layout=new QVBoxLayout(this);
    auto* caption=new QLabel(q(payload_.scopeLabel)+QStringLiteral(" · 同一只读快照"),this);
    caption->setTextFormat(Qt::PlainText);layout->addWidget(caption);
    table_=new QTableWidget(static_cast<int>(payload_.rows.size()),10,this);
    table_->setObjectName("projectExportTable");table_->setEditTriggers(QAbstractItemView::NoEditTriggers);
    table_->setSelectionBehavior(QAbstractItemView::SelectRows);table_->setSortingEnabled(false);
    QStringList headings;for(auto label:projectTableColumns)headings.append(q(label));table_->setHorizontalHeaderLabels(headings);
    constexpr std::array<int,10> widths{240,100,110,120,200,60,110,240,90,145};
    for(int c=0;c<10;++c)table_->setColumnWidth(c,widths[c]);
    table_->verticalHeader()->hide();
    for(std::size_t r=0;r<payload_.rows.size();++r)for(int c=0;c<10;++c)
        table_->setItem(static_cast<int>(r),c,new QTableWidgetItem(q(payload_.rows[r][c])));
    layout->addWidget(table_,1);
    message_=new QLabel(allowPublish_?QStringLiteral("仅匿名验收目录可保存 XLSX；不会覆盖已有文件。"):
                                      QStringLiteral("只读预览；正式导出尚未启用，未生成文件。"),this);
    message_->setObjectName("projectExportMessage");message_->setTextFormat(Qt::PlainText);message_->setWordWrap(true);layout->addWidget(message_);
    auto* actions=new QDialogButtonBox(QDialogButtonBox::Close,this);
    actions->button(QDialogButtonBox::Close)->setText(QStringLiteral("关闭"));
    connect(actions,&QDialogButtonBox::rejected,this,&QDialog::reject);
    if(allowPublish_){save_=actions->addButton(QStringLiteral("另存 XLSX…"),QDialogButtonBox::ActionRole);
        save_->setObjectName("projectExportSave");connect(save_,&QPushButton::clicked,this,[this]{chooseDestination();});}
    layout->addWidget(actions);
}
std::optional<ProjectTablePayload> ProjectTableExportDialog::current() const try{
    if(invalid_||!read_)return {};
    auto fresh=read_();
    if(!fresh||fresh->scopeLabel!=payload_.scopeLabel||fresh->rows!=payload_.rows)return {};
    return fresh;
}catch(...){return {};}
void ProjectTableExportDialog::invalidate(){
    invalid_=true;payload_.rows.clear();read_={};table_->clearContents();table_->setRowCount(0);
    if(save_)save_->setEnabled(false);
    if(picker_)picker_->reject();
    reject();hide();
}
void ProjectTableExportDialog::chooseDestination(){
    if(!allowPublish_||invalid_||picker_||!save_||!current())return;
    auto* file=new QFileDialog(this,QStringLiteral("另存匿名项目表"),qpath(source_.parent_path()/"exports"),
                               QStringLiteral("Excel 工作簿 (*.xlsx)"));
    file->setObjectName("projectExportFileDialog");file->setAttribute(Qt::WA_DeleteOnClose);
    file->setOption(QFileDialog::DontUseNativeDialog,true);
    file->setOption(QFileDialog::DontConfirmOverwrite,true); // publisher refuses any existing target
    file->setAcceptMode(QFileDialog::AcceptSave);file->setFileMode(QFileDialog::AnyFile);
    file->setDefaultSuffix("xlsx");file->selectFile("项目清单.xlsx");
    picker_=file;save_->setEnabled(false);
    connect(file,&QFileDialog::accepted,this,[this]{writeDestination();});
    connect(file,&QObject::destroyed,this,[this]{if(save_&&!invalid_)save_->setEnabled(true);});
    file->open();
}
void ProjectTableExportDialog::writeDestination() try{
    if(invalid_||!allowPublish_||!picker_||picker_->selectedFiles().size()!=1)return;
    auto fresh=current();
    if(!fresh){message_->setText(QStringLiteral("项目范围或内容已变化，请关闭后重试。"));return;}
    const auto selected=picker_->selectedFiles().first().toUtf8();
    auto target=std::filesystem::u8path(std::string(selected.constData(),selected.size()));target.make_preferred();
    const auto parent=source_.parent_path()/"exports";
    // Reject outside or existing paths before starting the mature workbook writer.
    std::error_code failure;
    if(target.parent_path()!=parent||target.extension()!=".xlsx"||
       std::filesystem::exists(target,failure)||failure||
       std::filesystem::canonical(parent,failure)!=parent||failure){
        message_->setText(QStringLiteral("请选择匿名验收目录中的新 XLSX 文件；原文件不会覆盖。"));return;
    }
    auto bytes=generateProjectTableXlsx(*fresh,parent);
    if(!bytes||!current()||!publishAnonymousProjectTableXlsx(source_,target,*bytes)){
        message_->setText(QStringLiteral("项目表未发布：范围、目标或写入核验失败。"));return;
    }
    message_->setText(QStringLiteral("已导出 %1 个项目：%2").arg(payload_.rows.size()).arg(qpath(target)));
}catch(...){if(!invalid_)message_->setText(QStringLiteral("项目表未发布：目标或写入核验失败。"));}
}
