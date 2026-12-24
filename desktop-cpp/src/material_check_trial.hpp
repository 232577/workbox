#pragma once
#include <QString>
#include <cstdint>
#include <QStringList>
#include <array>
#include "material_check_data.hpp"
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
enum class EmptyDeliveryReviewState { restricted, unavailable, recorded, directoryEntries, changed, observedEmpty };
struct EmptyDeliveryReview {
    EmptyDeliveryReviewState state{EmptyDeliveryReviewState::unavailable};
    EmptyDeliveryPlan plan;
    std::array<std::uint64_t,15> observation{};
    bool operator==(const EmptyDeliveryReview&)const=default;
};
EmptyDeliveryReview reviewAnonymousEmptyDelivery(const std::filesystem::path& source,std::int64_t project);
}
