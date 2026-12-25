#pragma once
#include "project_store.hpp"
#include <array>
#include <optional>
#include <span>
#include <stop_token>
#include <string>
#include <string_view>
#include <vector>

namespace workbox::prototype {
inline constexpr std::array<std::string_view,10> projectTableColumns{
    "项目名称","当前状态","项目类型","首次新增日期","收件批次编号","加急","截止日期","备注","项目范围","项目编号"};
struct ProjectTablePayload {
    std::string scopeLabel;
    std::vector<std::array<std::string,10>> rows;
};
bool validProjectTablePayload(const ProjectTablePayload&);
std::optional<ProjectTablePayload> makeProjectTableExport(std::span<const ProjectExportSourceRow>,std::string scopeLabel);
#ifdef WORKBOX_CPP_XLSX_EXPORT_TRIAL
// The optional mature writer creates a real XLSX in memory, never opens a target.
// The only publisher in this trial accepts an independently provisioned private
// anonymous fixture's existing exports directory, and never replaces a name.
std::optional<std::vector<char>> generateProjectTableXlsx(const ProjectTablePayload&,
    const std::filesystem::path& privateTempDir,std::stop_token = {});
bool publishAnonymousProjectTableXlsx(const std::filesystem::path& anonymousSource,
    const std::filesystem::path& target,std::span<const char> workbook,std::stop_token = {});
#endif
}
