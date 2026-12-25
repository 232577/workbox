#include "project_store.hpp"
#include <QCoreApplication>
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJsonArray>
#include <stdexcept>
#include <cstdio>
using namespace workbox::prototype;
static void require(bool p,const char* msg){if(!p)throw std::runtime_error(msg);}
static std::filesystem::path asPath(const QString& path) {
#ifdef _WIN32
 return std::filesystem::path(path.toStdWString());
#else
 return std::filesystem::path(path.toStdString());
#endif
}
static void compare(const ProjectListing& listing,QJsonObject c,QJsonObject oracle) {
 QJsonArray ids;auto batch=oracle["project_batch"].toObject(),tot=oracle["creation_batch_totals"].toObject();
 for(const auto& project:listing.projects){ids.append(static_cast<qint64>(project.id));const auto bid=QString::number(batch.value(QString::number(project.id)).toInt());require(project.intakeBatchTotal==tot[bid].toInt(),"original creation batch count changed");}
 require(ids==c["ids"].toArray(),"actual ProjectStore due query ordered project IDs differ from real Python oracle");
 const auto counts=c["counts"].toObject();const std::array labels{QStringLiteral("待开发"),QStringLiteral("开发中"),QStringLiteral("待交付"),QStringLiteral("已交付")};
 for(std::size_t i=0;i<labels.size();++i)require(listing.statusCounts[i]==counts[labels[i]].toInt(),"ProjectStore due status totals differ from Python");
}
int main(int argc,char**argv){
 QCoreApplication app(argc,argv);
 try{
  require(app.arguments().size()==3,"anonymous fixture and Python oracle");
  QFile f(app.arguments()[2]);require(f.open(QIODevice::ReadOnly),"actual oracle");auto oracle=QJsonDocument::fromJson(f.readAll()).object();auto c=oracle["cases"].toObject();
  const auto today=oracle["today"].toString().toStdString();ProjectStore store(asPath(app.arguments()[1]));
  ProjectDueFilter overdue{ProjectDueKind::overdue,today},current{ProjectDueKind::today,today},week{ProjectDueKind::week,today},unplanned{ProjectDueKind::unscheduled,today};
  auto test=[&](const char* key,const ProjectDueFilter* due,std::string_view search={},std::optional<Status> status={},bool archived=false,std::optional<std::int64_t> receipt={},const ProjectCreatedDateRange* created=nullptr){compare(store.listProjects(search,status,archived,receipt,nullptr,created,due),c[key].toObject(),oracle);};
  test("all",nullptr);test("overdue",&overdue);test("today",&current);test("week",&week);test("unscheduled",&unplanned);test("today_dev",&current,{},Status::active);test("today_search",&current,"共同备注");
  test("archive_today",&current,{}, {},true);test("archive_all",nullptr,{}, {},true);test("receipt_week",&week,{}, {},false,std::int64_t{17});
  ProjectCreatedDateRange created{today,today,false};test("added_today_due",&current,{}, {},false,{},&created);
  ProjectDueFilter crossing{ProjectDueKind::week,"2026-12-30"};test("fixed_cross_year",&crossing);
  for(auto invalid:{ProjectDueFilter{static_cast<ProjectDueKind>(99),today},ProjectDueFilter{ProjectDueKind::today,"2026-02-30"},ProjectDueFilter{ProjectDueKind::week,"9999-12-30"}}){bool rejected=false;try{(void)store.listProjects({}, {},false,{},nullptr,nullptr,&invalid);}catch(const std::invalid_argument&){rejected=true;}require(rejected,"invalid due kind or calendar rejected");}
  std::puts("PASS actual store Python deadline identity/counts/null-empty/combined/archive/cross-year contract");return 0;
 }catch(const std::exception&e){std::fprintf(stderr,"PJ04 store: %s\n",e.what());return 1;}
}
