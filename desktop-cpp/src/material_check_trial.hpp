#pragma once
#include <QString>
#include <cstdint>
#include <QStringList>
#include <filesystem>
#include <stop_token>
#include <vector>
namespace workbox::prototype {
struct MaterialRuleResult {
    QString label;int required{},matched{},missing{};
};
struct MaterialFileResult {
    QString filename,state,assignment;
};
struct MaterialCheckResult {
    std::int64_t projectId{};
    QString status;
    std::vector<MaterialRuleResult> rules;
    std::vector<MaterialFileResult> files;
    bool complete{};
};
MaterialCheckResult checkAnonymousLocalMaterials(const std::filesystem::path& source,std::int64_t project,std::stop_token = {});
}
