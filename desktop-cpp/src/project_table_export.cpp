#include "project_table_export.hpp"
#include <algorithm>
#include <set>
#include <utility>
namespace workbox::prototype {
namespace {
// Validate UTF-8 and XML 1.0 text without truncating or interpreting formulas.
// Conservative byte ceiling also implies the 32767 UTF-16 unit cell limit.
bool literal(std::string_view text) {
    if(text.size()>32767)return false;
    while(!text.empty()){
        const auto c=static_cast<unsigned char>(text[0]);
        unsigned value=c,count=1,min=0;
        if(c>=0xc2&&c<=0xdf){value=c&31;count=2;min=0x80;}
        else if(c>=0xe0&&c<=0xef){value=c&15;count=3;min=0x800;}
        else if(c>=0xf0&&c<=0xf4){value=c&7;count=4;min=0x10000;}
        else if(c>=0x80)return false;
        if(text.size()<count)return false;
        for(unsigned i=1;i<count;++i){
            auto tail=static_cast<unsigned char>(text[i]);
            if((tail&0xc0)!=0x80)return false;
            value=(value<<6)|(tail&63);
        }
        if(value<min||value>0x10ffff||(value>=0xd800&&value<=0xdfff)||value==0xfffe||value==0xffff||
           (value<0x20&&value!=9&&value!=10))return false;
        text.remove_prefix(count);
    }
    return true;
}
}
bool validProjectTablePayload(const ProjectTablePayload& payload){
    if(payload.rows.empty()||payload.rows.size()>500||payload.scopeLabel.empty()||
       payload.scopeLabel.size()>4096||!literal(payload.scopeLabel))return false;
    std::set<std::string> ids;
    for(const auto& cells:payload.rows){
        if(cells[0].empty()||cells[4].empty()||cells[9].empty()||
           !std::all_of(cells.begin(),cells.end(),literal)||
           !std::all_of(cells[9].begin(),cells[9].end(),[](char c){return c>='0'&&c<='9';})||
           !ids.insert(cells[9]).second)return false;
    }
    return true;
}
std::optional<ProjectTablePayload> makeProjectTableExport(std::span<const ProjectExportSourceRow> source,std::string scopeLabel){
    if(source.empty()||source.size()>500||scopeLabel.empty()||scopeLabel.size()>4096||!literal(scopeLabel))return {};
    ProjectTablePayload out{std::move(scopeLabel),{}};
    std::set<std::int64_t> ids;
    constexpr std::array<std::string_view,4> statuses{"待开发","开发中","待交付","已交付"};
    for(const auto& row:source){
        const auto status=static_cast<std::size_t>(row.status);
        if(row.id<=0||!ids.insert(row.id).second||row.name.empty()||status>=statuses.size()||row.batchCodes.empty())return {};
        std::string batches;
        for(const auto& code:row.batchCodes){
            if(code.empty()||!literal(code))return {};
            if(!batches.empty())batches+="；";
            batches+=code;
            if(batches.size()>32767)return {};
        }
        std::array<std::string,10> cells{row.name,std::string(statuses[status]),
            row.typeName.empty()?"未分类":row.typeName,row.createdOnBeijing.value_or("日期未知"),
            std::move(batches),row.urgent?"是":"否",row.dueDate,row.notes,"日常项目",std::to_string(row.id)};
        if(!std::all_of(cells.begin(),cells.end(),literal))return {};
        if(!row.dueDate.empty()&&projectExportBeijingDate(row.dueDate+"T00:00Z")!=row.dueDate)return {};
        out.rows.push_back(std::move(cells));
    }
    return out;
}
}
