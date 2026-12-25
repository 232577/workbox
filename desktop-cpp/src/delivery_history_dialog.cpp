#include "delivery_history_dialog.hpp"
#include <QComboBox>
#include <QDateEdit>
#include <QDateTime>
#include <QDialogButtonBox>
#include <QHeaderView>
#include <QHBoxLayout>
#include <QLabel>
#include <QPushButton>
#include <QTableWidget>
#include <QVBoxLayout>
#include <utility>

namespace workbox::prototype {
namespace {
QString text(const std::string& s){return QString::fromUtf8(s.data(),static_cast<qsizetype>(s.size()));}
QString kind(const std::string& key){
    if(key=="auto-zip")return QStringLiteral("自动 ZIP");
    if(key=="manual-zip")return QStringLiteral("手动 ZIP");
    if(key=="manual-files")return QStringLiteral("手动材料");
    if(key=="legacy")return QStringLiteral("历史记录");
    return QStringLiteral("类型未知");
}
QString disposition(DeliveryHistoryDisposition value){
    switch(value){
    case DeliveryHistoryDisposition::recorded:return QStringLiteral("原始记录");
    case DeliveryHistoryDisposition::voided:return QStringLiteral("已撤销");
    case DeliveryHistoryDisposition::restored:return QStringLiteral("已恢复");
    default:return QStringLiteral("状态未知");
    }
}
QDate beijingToday(){
    return QDateTime::currentDateTimeUtc().toOffsetFromUtc(8*60*60).date();
}
}
DeliveryHistoryDialog::DeliveryHistoryDialog(QWidget* parent,std::int64_t projectId,Read read)
    :QDialog(parent),projectId_(projectId),read_(std::move(read)){
    setObjectName("projectDeliveryHistoryDialog");
    setWindowTitle(QStringLiteral("项目交付历史"));
    resize(940,520);
    setAttribute(Qt::WA_DeleteOnClose);
    auto* layout=new QVBoxLayout(this);
    auto* note=new QLabel(QStringLiteral("项目 #%1 · 本地只读快照 · 不统计工作量或文件数量").arg(static_cast<qlonglong>(projectId_)),this);
    note->setTextFormat(Qt::PlainText);note->setWordWrap(true);layout->addWidget(note);
    auto* filters=new QHBoxLayout;
    auto* label=new QLabel(QStringLiteral("交付日期（北京时间）"),this);filters->addWidget(label);
    range_=new QComboBox(this);range_->setObjectName("projectDeliveryHistoryRange");
    range_->addItems({QStringLiteral("全部日期"),QStringLiteral("今天"),QStringLiteral("指定日期")});
    label->setBuddy(range_);filters->addWidget(range_);
    date_=new QDateEdit(beijingToday(),this);date_->setObjectName("projectDeliveryHistoryDate");
    date_->setCalendarPopup(true);date_->setDisplayFormat(QStringLiteral("yyyy-MM-dd"));
    date_->setMinimumDate(QDate(1,1,1));date_->setMaximumDate(QDate(9999,12,31));date_->setEnabled(false);
    filters->addWidget(date_);filters->addStretch();layout->addLayout(filters);
    status_=new QLabel(this);status_->setObjectName("projectDeliveryHistoryStatus");status_->setWordWrap(true);
    status_->setTextFormat(Qt::PlainText);layout->addWidget(status_);
    events_=new QTableWidget(0,9,this);events_->setObjectName("projectDeliveryHistoryTable");
    events_->setHorizontalHeaderLabels({QStringLiteral("记录 ID"),QStringLiteral("原项目 ID"),QStringLiteral("原项目名称"),
        QStringLiteral("北京日期"),QStringLiteral("交付方式"),QStringLiteral("记录状态"),
        QStringLiteral("归档位置（登记，未核验）"),QStringLiteral("原批次"),QStringLiteral("原始时间")});
    events_->setEditTriggers(QAbstractItemView::NoEditTriggers);events_->setSelectionMode(QAbstractItemView::SingleSelection);
    events_->setSelectionBehavior(QAbstractItemView::SelectRows);events_->setAlternatingRowColors(true);
    events_->verticalHeader()->hide();events_->horizontalHeader()->setSectionResizeMode(QHeaderView::Interactive);
    const int widths[]={80,88,160,100,100,110,220,130,190};
    for(int i=0;i<9;++i)events_->setColumnWidth(i,widths[i]);
    layout->addWidget(events_,1);
    auto* buttons=new QDialogButtonBox(QDialogButtonBox::Close,this);buttons->setObjectName("projectDeliveryHistoryButtons");
    buttons->button(QDialogButtonBox::Close)->setText(QStringLiteral("关闭"));
    connect(buttons,&QDialogButtonBox::rejected,this,&QDialog::reject);layout->addWidget(buttons);
    connect(range_,&QComboBox::currentIndexChanged,this,[this](int index){date_->setEnabled(index==2);refresh();});
    connect(date_,&QDateEdit::dateChanged,this,[this]{if(range_->currentIndex()==2)refresh();});
    refresh();
}
void DeliveryHistoryDialog::refresh(){
    events_->setRowCount(0);
    if(invalidated_||!read_)return;
    std::optional<std::string> day;
    if(range_->currentIndex()!=0){
        const auto selected=range_->currentIndex()==1?beijingToday():date_->date();
        day=selected.toString(QStringLiteral("yyyy-MM-dd")).toStdString();
    }
    ProjectDeliveryHistory result;
    try{result=read_(day);}catch(...){}
    if(invalidated_)return;
    if(result.state!=DeliveryHistoryState::ready){
        status_->setText(result.state==DeliveryHistoryState::tooMany?
            QStringLiteral("记录超过本次查看上限，请选择具体日期；未显示不完整的历史。"):
            QStringLiteral("无法核对本项目的本地交付历史或当前范围。"));
        return;
    }
    if(result.events.empty()){
        status_->setText(day?QStringLiteral("所选日期暂无可核对的交付记录。未知日期仅在全部日期显示。"):
                             QStringLiteral("暂无交付记录。"));
        return;
    }
    status_->setText(QStringLiteral("显示 %1 条交付记录（含撤销，非工作量）；未知日期不归入单日。").arg(result.events.size()));
    events_->setRowCount(static_cast<int>(result.events.size()));
    int row=0;
    for(const auto& event:result.events){
        const QStringList values{QString::number(static_cast<qlonglong>(event.id)),QString::number(static_cast<qlonglong>(event.originalProjectId)),text(event.originalProjectName),
            event.beijingDay?text(*event.beijingDay):QStringLiteral("未知"),kind(event.kind),disposition(event.disposition),
            event.archiveLocation?text(*event.archiveLocation):QStringLiteral("未记录"),text(event.batchName),text(event.occurredAt)};
        for(int col=0;col<values.size();++col){
            auto* cell=new QTableWidgetItem(values[col]);
            auto tooltip=values[col];
            if(col==5&&!event.actionReason.empty())tooltip+=QStringLiteral("\n")+text(event.actionReason);
            cell->setToolTip(QStringLiteral("<qt>%1</qt>").arg(tooltip.toHtmlEscaped()));
            events_->setItem(row,col,cell);
        }
        ++row;
    }
}
void DeliveryHistoryDialog::invalidate(){
    if(invalidated_)return;
    invalidated_=true;read_={};events_->setRowCount(0);
    status_->setText(QStringLiteral("项目范围已变化，历史已关闭。"));
    reject();
}
} // namespace workbox::prototype
