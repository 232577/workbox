#include "prototype_window.hpp"
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
#include "fluent_workspace_bootstrap.hpp"
#include "components/basicinput/ComboBox.h"
#include "design/Spacing.h"
#endif
#include <QApplication>
#include <QComboBox>
#include <QTableView>
#include <QListView>
#include <QLineEdit>
#include <QToolButton>
#include <QSlider>
#include <QLabel>
#include <QTest>
#include <QTemporaryDir>
#include <QSettings>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJsonArray>
#include <QFile>
#include <QFontMetrics>
#include <QStyleOptionComboBox>
#include <QItemSelectionModel>
#include <QSet>
#include <QDate>
#include <stdexcept>
#include <algorithm>
#include <cstdio>
using namespace workbox::prototype;
static void require(bool p,const char* msg){if(!p)throw std::runtime_error(msg);}
static void wait(){QTest::qWait(180);QApplication::processEvents();}
template<class T> static T* findNamed(QWidget& w,const QString& name) {
 for(auto* p:w.findChildren<T*>())if(p->accessibleName()==name)return p;return nullptr;
}
static std::filesystem::path asPath(const QString& path) {
#ifdef _WIN32
 return std::filesystem::path(path.toStdWString());
#else
 return std::filesystem::path(path.toStdString());
#endif
}
static QJsonArray namesOf(QTableView& v) {
 QJsonArray names;for(int i=0;i<v.model()->rowCount();++i)names.append(v.model()->index(i,0).data().toString());return names;
}
static QString countsText(const QJsonObject& c) {
 const auto x=c["counts"].toObject();return QStringLiteral("共 %1 项  ·  待开发 %2  ·  开发中 %3  ·  待交付 %4  ·  已交付 %5").arg(c["total"].toInt()).arg(x.value(QStringLiteral("待开发")).toInt()).arg(x.value(QStringLiteral("开发中")).toInt()).arg(x.value(QStringLiteral("待交付")).toInt()).arg(x.value(QStringLiteral("已交付")).toInt());
}
static void actualResult(QWidget& w,QTableView& table,const QJsonObject& c,const QJsonObject& oracle) {
 wait();require(namesOf(table)==c["names"].toArray(),"actual ordered table result differs from exact Python oracle");
 const auto ids=c["ids"].toArray(); const auto batch=oracle["project_batch"].toObject(),tot=oracle["creation_batch_totals"].toObject();
 for(int i=0;i<ids.size();++i){const auto id=QString::number(ids[i].toInt());const auto bid=QString::number(batch[id].toInt());
  require(table.model()->index(i,5).data().toLongLong()==tot[bid].toInt(),"original creation batch total changed under due filter");}
 bool matching=false;
 for(auto* label:w.findChildren<QLabel*>())if(label->text()==countsText(c))matching=true;
 require(matching,"actual native totals/status counts differ from Python oracle");
 // When board is active, every selectable lane item is the same projection.
 QSet<QString> fromLanes;int visible=0;
 for(auto* lane:w.findChildren<QListView*>()){
  if(!lane->isVisible()||!lane->model())continue;
  const auto name=lane->accessibleName();
  if(name!=QStringLiteral("待开发列")&&name!=QStringLiteral("待交付列")&&name!=QStringLiteral("已完成列"))continue;
  ++visible;for(int i=0;i<lane->model()->rowCount();++i){auto ix=lane->model()->index(i,0);if(ix.flags().testFlag(Qt::ItemIsSelectable))fromLanes.insert(ix.data().toString());}
 }
 if(visible){require(visible==3,"actual original three board lanes visible");QSet<QString> expected;for(const auto& v:c["names"].toArray())expected.insert(v.toString());require(fromLanes==expected,"actual board project projection differs from filtered public model");}
}
static void clearSelectionCheck(QWidget& w,QTableView& table){
 require(table.selectionModel()->selectedRows().isEmpty(),"old canonical batch selection survived due scope change");
 for(auto* lane:w.findChildren<QListView*>())if(lane->isVisible()&&lane->selectionModel())require(lane->selectionModel()->selectedIndexes().isEmpty(),"old lane selection survived due scope change");
}
static void test(QWidget& w,QJsonObject oracle,bool boardFirst) {
 w.resize(660,480);w.show();wait();
 auto* due=findNamed<QComboBox>(w,QStringLiteral("截止日期筛选"));
 require(due,"RED ordinary actual window missing the Python deadline filter control");
 auto* table=findNamed<QTableView>(w,QStringLiteral("项目清单"));require(table,"real ordinary project table");
 auto* state=findNamed<QComboBox>(w,QStringLiteral("按状态筛选"));
 auto* archive=findNamed<QComboBox>(w,QStringLiteral("归档范围"));
 auto* receipt=findNamed<QComboBox>(w,QStringLiteral("收件回执筛选"));
 auto* search=findNamed<QLineEdit>(w,QStringLiteral("搜索项目"));
 auto* reset=findNamed<QToolButton>(w,QStringLiteral("重置筛选"));
 require(state&&archive&&receipt&&search&&reset,"existing ordinary filters remained accessible");
 require(due->isVisible()&&due->isEnabled()&&w.rect().contains(QRect(due->mapTo(&w,QPoint(0,0)),due->size())),"actual due filter reachable inside original compact window");
 require(w.width()==(boardFirst?660:760),"deadline filter increased original compact minimum width");
 const QStringList captions{QStringLiteral("所有日期"),QStringLiteral("已逾期"),QStringLiteral("今天截止"),QStringLiteral("未来7天"),QStringLiteral("未设日期")};
 require(due->count()==captions.size(),"actual five original choices");for(int i=0;i<captions.size();++i)require(due->itemText(i)==captions[i],"exact Python due filter captions");
 // The source/native control must not merely be geometrically present while
 // its Chinese choices are clipped at the original minimum window width.
 auto verifyCompactText=[&](){
 require(w.width()==(boardFirst?660:760),"actual font scale increased original minimum");
 require(w.rect().contains(QRect(due->mapTo(&w,QPoint(0,0)),due->size())),"actual filter fits compact window");
 int textSlot=0;
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
 const auto upstream=qobject_cast<fluent::basicinput::ComboBox*>(due);
 require(upstream,"new due control is the actual original upstream class");
 textSlot=upstream->width()-upstream->contentPaddingH()-upstream->chevronOffset().x()-upstream->chevronSize()-Spacing::Gap::Tight;
#else
 QStyleOptionComboBox opt;opt.initFrom(due);opt.editable=due->isEditable();opt.frame=true;
 opt.currentText=due->currentText();
 textSlot=due->style()->subControlRect(QStyle::CC_ComboBox,&opt,QStyle::SC_ComboBoxEditField,due).width();
#endif
 std::printf("Compact actual %s: window=%d search=%d due=%d slot=%d\n",boardFirst?"board":"list",w.width(),search->width(),due->width(),textSlot);
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
 for(auto* c:w.findChildren<fluent::basicinput::ComboBox*>()) {
  if(!c->isVisible())continue;
  const int slot=c->width()-c->contentPaddingH()-c->chevronOffset().x()-c->chevronSize()-Spacing::Gap::Tight;
  const auto required=QFontMetrics(c->font()).horizontalAdvance(c->currentText());
  std::printf("Compact actual upstream %s width=%d slot=%d need=%d\n",qPrintable(c->accessibleName()),c->width(),slot,required);
  require(slot>=required,"new filter layout clipped an existing visible upstream control");
 }
#endif
 for(const auto& caption:captions) {
  const auto required=QFontMetrics(due->font()).horizontalAdvance(caption);
  std::printf("Deadline actual caption %s needs=%d\n",qPrintable(caption),required);
  require(textSlot>=required,"Chinese deadline label clipped by actual compact text slot");
 }
 };
 auto* scale=findNamed<QSlider>(w,QStringLiteral("界面字号"));
 require(scale&&scale->maximum()==110&&scale->minimum()==85,"original font scale range");
 verifyCompactText();scale->setValue(110);wait();verifyCompactText();scale->setValue(100);wait();verifyCompactText();
 const auto cs=oracle["cases"].toObject();
 auto verify=[&](const char* label){actualResult(w,*table,cs[label].toObject(),oracle);};
 verify("all");
 // Real keyboard cross-lane selection or the ordinary table Ctrl+A.
 if(boardFirst){
  auto* lane=findNamed<QListView>(w,QStringLiteral("待开发列"));require(lane&&lane->isVisible(),"actual board");
  QModelIndex ix;for(int i=0;i<lane->model()->rowCount();++i){auto x=lane->model()->index(i,0);if(x.flags().testFlag(Qt::ItemIsSelectable)){ix=x;break;}}
  require(ix.isValid(),"board selectable row");lane->scrollTo(ix);wait();QTest::mouseClick(lane->viewport(),Qt::LeftButton,Qt::NoModifier,lane->visualRect(ix).center());QTest::keyClick(lane,Qt::Key_A,Qt::ControlModifier);wait();
 }else{table->setFocus();QTest::keyClick(table,Qt::Key_A,Qt::ControlModifier);wait();}
 require(table->selectionModel()->selectedRows().size()==table->model()->rowCount(),"real old selection includes every row before new due scope");
 // Actual keyboard change through the new native control (not a fake result).
 due->setFocus();QTest::keyClick(due,Qt::Key_End);wait();
 require(due->currentIndex()==4,"actual keyboard can select last deadline choice");
 verify("unscheduled");clearSelectionCheck(w,*table);
 due->setFocus();QTest::keyClick(due,Qt::Key_Home);wait();
 require(due->currentIndex()==0,"actual keyboard restores all dates");verify("all");clearSelectionCheck(w,*table);
 // Actual pointer popup activation and a real row hit on the current widget
 // (the locked Fluent source owns its own popup list, not QComboBox::view()).
 QTest::mouseClick(due,Qt::LeftButton,Qt::NoModifier,due->rect().center());wait();
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
 QListView* popup=nullptr;
 for(auto* widget:QApplication::allWidgets()) {
  if(widget->objectName()!=QStringLiteral("ComboBoxPopupListView"))continue;
  auto* candidate=qobject_cast<QListView*>(widget);
  if(!candidate)continue;
  std::printf("Upstream popup witness: sameModel=%d visible=%d rows=%d\n",candidate->model()==due->model(),candidate->isVisible(),candidate->model()?candidate->model()->rowCount():-1);
  if(candidate->isVisible()&&candidate->model()==due->model()) {
   require(!popup,"only one actual deadline popup visible");popup=candidate;
  }
 }
#else
 auto* popup=due->view();
#endif
 require(popup&&popup->isVisible()&&popup->model()->rowCount()==5,"actual five-choice pointer popup visible");
 auto choice=popup->model()->index(1,0);popup->scrollTo(choice);wait();
 const auto choiceRect=popup->visualRect(choice);
 require(choiceRect.isValid()&&popup->viewport()->rect().contains(choiceRect.center()),"actual popup choice reachable");
 QTest::mouseMove(popup->viewport(),choiceRect.center());QTest::qWait(80);
 QTest::mouseClick(popup->viewport(),Qt::LeftButton,Qt::NoModifier,choiceRect.center());wait();
 std::printf("Pointer popup witness: current=%d targetHovered=%d visible=%d\n",due->currentIndex(),popup->currentIndex().row(),popup->isVisible());
 require(due->currentIndex()==1,"actual pointer choice applies overdue");verify("overdue");clearSelectionCheck(w,*table);
 for(auto [index,label]:std::initializer_list<std::pair<int,const char*>>{{1,"overdue"},{2,"today"},{3,"week"},{4,"unscheduled"}}){due->setCurrentIndex(index);verify(label);clearSelectionCheck(w,*table);}
 due->setCurrentIndex(2);state->setCurrentIndex(2);verify("today_dev");state->setCurrentIndex(0);
 search->setText(QStringLiteral("共同备注"));verify("today_search");
 search->clear();archive->setCurrentIndex(1);verify("archive_today");
 due->setCurrentIndex(0);verify("archive_all");archive->setCurrentIndex(0);
 require(receipt->findData(qlonglong{17})>=0,"existing real receipt menu retained");
 receipt->setCurrentIndex(receipt->findData(qlonglong{17}));due->setCurrentIndex(3);verify("receipt_week");
 QTest::mouseClick(reset,Qt::LeftButton);verify("all");require(due->currentIndex()==0&&receipt->currentIndex()==0&&state->currentIndex()==0&&archive->currentIndex()==0&&search->text().isEmpty(),"existing reset clears new and old filter scope");clearSelectionCheck(w,*table);
 // Returning an old scope must not restore a batch selection whose ID remains visible.
 table->selectAll();require(!table->selectionModel()->selectedRows().isEmpty(),"actual initial selection");
 due->setCurrentIndex(2);verify("today");clearSelectionCheck(w,*table);due->setCurrentIndex(0);verify("all");clearSelectionCheck(w,*table);due->setCurrentIndex(2);verify("today");clearSelectionCheck(w,*table);
 // Real model reset can synchronously deliver another scope transition (the
 // existing anonymous board also relies on single-depth, deferred resets).
 due->setCurrentIndex(0);verify("all");int depth=0,maxDepth=0;bool changed=false;
 const auto begin=QObject::connect(table->model(),&QAbstractItemModel::modelAboutToBeReset,&w,[&]{
  ++depth;maxDepth=std::max(maxDepth,depth);});
 const auto end=QObject::connect(table->model(),&QAbstractItemModel::modelReset,&w,[&]{
  if(!changed){changed=true;due->setCurrentIndex(3);}--depth;});
 due->setCurrentIndex(2);wait();
 QObject::disconnect(begin);QObject::disconnect(end);
 require(changed&&depth==0&&maxDepth==1,"deadline scope change nested a real ordinary model reset");
 verify("week");clearSelectionCheck(w,*table);
 // A newer real change before the deferred callback runs must win; a stale
 // generation must neither rerender nor erase a selection made in that new scope.
 due->setCurrentIndex(0);verify("all");depth=0;maxDepth=0;changed=false;int resets=0;
 const auto begin2=QObject::connect(table->model(),&QAbstractItemModel::modelAboutToBeReset,&w,[&]{
  ++depth;++resets;maxDepth=std::max(maxDepth,depth);});
 const auto end2=QObject::connect(table->model(),&QAbstractItemModel::modelReset,&w,[&]{
  if(!changed){changed=true;due->setCurrentIndex(3);}--depth;});
 due->setCurrentIndex(2);due->setCurrentIndex(4);
 table->selectAll();require(!table->selectionModel()->selectedRows().isEmpty(),"new generation selection can be made");
 wait();QObject::disconnect(begin2);QObject::disconnect(end2);
 require(changed&&resets==2&&depth==0&&maxDepth==1,"obsolete queued deadline generation reset a newer scope");
 require(!table->selectionModel()->selectedRows().isEmpty(),"obsolete deadline generation erased new selection");
 verify("unscheduled");
 std::printf("PASS actual %s native deadline combo, keyboard, ordered rows, counts, batch totals, receipt and selection guards\n",boardFirst?"660 board":"760 list");
}
int main(int argc,char**argv){
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
 workbox::prototype::prepareFluentWorkspace();
#endif
 QApplication app(argc,argv);
 try{
#ifdef WORKBOX_CPP_USE_FLUENT_STYLE
 workbox::prototype::initializeFluentWorkspace();
#endif
  require(app.arguments().size()==3,"anonymous fixture and actual Python oracle only");
  QTemporaryDir pref;require(pref.isValid(),"private test preferences");QSettings::setDefaultFormat(QSettings::IniFormat);QSettings::setPath(QSettings::IniFormat,QSettings::UserScope,pref.path());QSettings::setPath(QSettings::IniFormat,QSettings::SystemScope,pref.path());
  QFile f(app.arguments()[2]);require(f.open(QIODevice::ReadOnly),"open actual Python oracle");auto oracle=QJsonDocument::fromJson(f.readAll()).object();require(QDate::currentDate().toString(Qt::ISODate)==oracle["today"].toString(),"Qt local calendar differs from Python oracle");
  for(bool board:{true,false}){auto w=createPrototypeWindow(asPath(app.arguments()[1]),board?PrototypeLayout::boardFirst:PrototypeLayout::projectList);test(*w,oracle,board);w->close();}
  return 0;
 }catch(const std::exception&e){std::fprintf(stderr,"PJ04 native contract: %s\n",e.what());return 1;}
}
