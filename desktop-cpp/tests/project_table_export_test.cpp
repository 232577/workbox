#include "project_store.hpp"
#include "project_table_export.hpp"
#include <array>
#include <filesystem>
#include <iostream>
#include <stdexcept>
using namespace workbox::prototype;
namespace fs=std::filesystem;
#define CHECK(x) do{if(!(x))throw std::runtime_error(#x);}while(0)
int main(int argc,char** argv)try{
    CHECK(argc==2);
    const auto root=fs::u8path(argv[1]);
    ProjectStore store(root/"fixture.sqlite");
    const std::array<std::string_view,5> tasks{"task-1","task-long","task-6","task-7","task-9"};
    const SiteBoardScope scope{"fixture-export-a",true,tasks,1};
    const std::array<std::int64_t,2> ids{9007199254740993LL,1};
    const auto frozen=store.freezeProjectExportSelection(scope,ProjectExportMode::selectedRows,ids);
    CHECK(frozen);
    const auto rows=store.readFrozenProjectExportSelection(*frozen,scope,true);
    CHECK(rows&&rows->size()==2&&rows->at(0).id==ids[0]&&rows->at(1).id==ids[1]);
    CHECK(rows->at(0).createdOnBeijing=="2026-11-07"&&rows->at(1).createdOnBeijing=="2026-11-06");
    auto strict=[&](std::int64_t id){
        const auto selection=store.freezeProjectExportSelection(scope,ProjectExportMode::selectedRows,std::span(&id,1));
        return selection&&store.readFrozenProjectExportSelection(*selection,scope,true).has_value();
    };
    CHECK(!strict(2)&&!strict(3)&&!strict(6)&&!strict(7)&&!strict(9)); // local, foreign, archived, unavailable, rework
    const SiteBoardScope other{"fixture-export-b",true,tasks,2};
    CHECK(!store.readFrozenProjectExportSelection(*frozen,other,true));
    CHECK(!store.readFrozenProjectExportSelection(*frozen,{"fixture-export-a",false,tasks,1},true));
    CHECK(!store.readFrozenProjectExportSelection(*frozen,{"fixture-export-a",true,std::span(tasks).first(1),1},true));
    ProjectStore damaged(root/"damaged.sqlite");
    const auto damagedSelection=damaged.freezeProjectExportSelection(scope,ProjectExportMode::selectedRows,ids);
    CHECK(damagedSelection&&!damaged.readFrozenProjectExportSelection(*damagedSelection,scope,true));
    CHECK(!store.freezeProjectExportSelection(scope,ProjectExportMode::selectedRows,{}));
    const auto payload=makeProjectTableExport(*rows,"所选项目（2项）");
    CHECK(payload&&payload->rows.size()==2&&payload->rows[0][9]=="9007199254740993");
    CHECK(payload->rows[0][3]=="2026-11-07"&&payload->rows[0][4]=="B20261106-1");
    CHECK(payload->rows[1][4]=="R20261106-2；R20261105-1");
    CHECK(payload->rows[0][7]=="=2+2  _x0041_"&&payload->rows[1][2]=="未分类");
    auto invalid=*rows;invalid.front().name="bad\rtext";
    CHECK(!makeProjectTableExport(invalid,"所选项目"));
    std::stop_source cancelled;cancelled.request_stop();
    const auto output=root/"exports"/"selected.xlsx";
    CHECK(!generateProjectTableXlsx(*payload,root/"exports",cancelled.get_token()));
    auto malformed=*payload;malformed.rows[0][7]="bad"+std::string(1,static_cast<char>(1));
    CHECK(!generateProjectTableXlsx(malformed,root/"exports"));
    const auto workbook=generateProjectTableXlsx(*payload,root/"exports");
    CHECK(workbook&&!workbook->empty());
    CHECK(!publishAnonymousProjectTableXlsx(root/"fixture.sqlite",output,*workbook,cancelled.get_token()));
    CHECK(!fs::exists(output));
    CHECK(!publishAnonymousProjectTableXlsx(root/"fixture.sqlite",root/"exports"/"existing.xlsx",*workbook));
    CHECK(!publishAnonymousProjectTableXlsx(root/"fixture.sqlite",root/"exports"/"linked.xlsx",*workbook));
    CHECK(!publishAnonymousProjectTableXlsx(root/"fixture.sqlite",root/"escaped.xlsx",*workbook));
    CHECK(!publishAnonymousProjectTableXlsx(root/"fixture.sqlite",root/"fixture.sqlite",*workbook));
    CHECK(publishAnonymousProjectTableXlsx(root/"fixture.sqlite",output,*workbook));
    CHECK(!publishAnonymousProjectTableXlsx(root/"fixture.sqlite",output,*workbook));
    std::cout<<"actual selected read-only XLSX published once\n";
    return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
