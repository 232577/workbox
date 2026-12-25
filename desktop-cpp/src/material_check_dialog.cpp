#include "material_check_dialog.hpp"
#include <QHeaderView>
#include <QHBoxLayout>
#include <QLabel>
#include <QPushButton>
#include <QSplitter>
#include <QTableWidget>
#include <QVBoxLayout>
namespace workbox::prototype {
MaterialCheckDialog::MaterialCheckDialog(QWidget* parent,std::filesystem::path source,std::int64_t project,Current current)
    :QDialog(parent),source_(std::move(source)),project_(project),current_(std::move(current)){
    setAttribute(Qt::WA_DeleteOnClose);setWindowModality(Qt::WindowModal);
    setObjectName("projectMaterialCheckDialog");setWindowTitle(QStringLiteral("材料检查"));resize(800,520);
    auto* layout=new QVBoxLayout(this);
    auto* scope=new QLabel(QStringLiteral("项目 #%1 · 只读材料名称核查（不验证内容、不保存规则）").arg(project_),this);
    scope->setTextFormat(Qt::PlainText);scope->setWordWrap(true);layout->addWidget(scope);
    status_=new QLabel(QStringLiteral("点击检查，读取已登记私有工作目录和本项目现有规则。"),this);
    status_->setObjectName("materialCheckStatus");status_->setTextFormat(Qt::PlainText);status_->setWordWrap(true);layout->addWidget(status_);
    auto* splitter=new QSplitter(Qt::Vertical,this);
    const auto make=[&](const char* name,const QStringList& heads){
        auto* table=new QTableWidget(0,heads.size(),splitter);
        table->setObjectName(name);table->setHorizontalHeaderLabels(heads);
        table->setEditTriggers(QAbstractItemView::NoEditTriggers);table->setSelectionBehavior(QAbstractItemView::SelectRows);
        table->setSortingEnabled(false);table->verticalHeader()->hide();table->horizontalHeader()->setSectionResizeMode(0,QHeaderView::Stretch);
        splitter->addWidget(table);return table;
    };
    rules_=make("materialCheckRules",{QStringLiteral("材料规则"),QStringLiteral("要求"),QStringLiteral("已匹配"),QStringLiteral("缺项")});
    for(int c=1;c<4;++c)rules_->setColumnWidth(c,90);
    files_=make("materialCheckFiles",{QStringLiteral("文件名称"),QStringLiteral("文件证据"),QStringLiteral("规则归属")});
    files_->setColumnWidth(1,230);files_->setColumnWidth(2,180);layout->addWidget(splitter,1);
    auto* buttons=new QHBoxLayout;buttons->addStretch();
    refresh_=new QPushButton(QStringLiteral("检查"),this);refresh_->setObjectName("materialCheckRefresh");
    close_=new QPushButton(QStringLiteral("关闭"),this);close_->setObjectName("materialCheckClose");
    buttons->addWidget(refresh_);buttons->addWidget(close_);layout->addLayout(buttons);
    connect(refresh_,&QPushButton::clicked,this,[this]{refresh();});
    connect(close_,&QPushButton::clicked,this,&MaterialCheckDialog::reject);
    timer_.setInterval(25);connect(&timer_,&QTimer::timeout,this,[this]{poll();});
}
MaterialCheckDialog::~MaterialCheckDialog(){timer_.stop();if(worker_.joinable()){worker_.request_stop();worker_.join();}}
void MaterialCheckDialog::clear(){rules_->setRowCount(0);files_->setRowCount(0);}
void MaterialCheckDialog::refresh(){
    if(invalidated_||closing_||worker_.joinable()||!current_||!current_())return;
    clear();refresh_->setEnabled(false);status_->setText(QStringLiteral("正在只读核查工作文件元数据…"));
    close_->setText(QStringLiteral("取消检查"));
    std::promise<MaterialCheckResult> promise;result_=promise.get_future();
    worker_=std::jthread([source=source_,project=project_,promise=std::move(promise)](std::stop_token stop)mutable{
        try{promise.set_value(checkAnonymousLocalMaterials(source,project,stop));}
        catch(...){promise.set_value(MaterialCheckResult{project,QStringLiteral("读取不完整")});}
    });
    timer_.start();
}
void MaterialCheckDialog::poll(){
    if(!result_.valid()||result_.wait_for(std::chrono::milliseconds(0))!=std::future_status::ready)return;
    timer_.stop();auto value=result_.get();worker_.join();
    if(closing_||invalidated_){clear();QDialog::reject();return;}
    if(!current_||!current_()||value.projectId!=project_){invalidate();return;}
    render(value);refresh_->setEnabled(true);close_->setText(QStringLiteral("关闭"));
}
void MaterialCheckDialog::render(const MaterialCheckResult& report){
    clear();status_->setText(report.status);
    rules_->setRowCount(static_cast<int>(report.rules.size()));
    for(std::size_t row=0;row<report.rules.size();++row){
        const auto& r=report.rules[row];const QStringList values{r.label,QString::number(r.required),QString::number(r.matched),QString::number(r.missing)};
        for(int col=0;col<values.size();++col)rules_->setItem(static_cast<int>(row),col,new QTableWidgetItem(values[col]));
    }
    files_->setRowCount(static_cast<int>(report.files.size()));
    for(std::size_t row=0;row<report.files.size();++row){
        const auto& f=report.files[row];const QStringList values{f.filename,f.state,f.assignment};
        for(int col=0;col<values.size();++col)files_->setItem(static_cast<int>(row),col,new QTableWidgetItem(values[col]));
    }
}
void MaterialCheckDialog::invalidate(){
    invalidated_=true;current_={};clear();refresh_->setEnabled(false);reject();hide();
}
void MaterialCheckDialog::reject(){
    if(worker_.joinable()){
        closing_=true;worker_.request_stop();clear();refresh_->setEnabled(false);
        status_->setText(QStringLiteral("正在取消读取，结束后关闭。"));close_->setEnabled(false);
        return;
    }
    clear();QDialog::reject();
}
}
