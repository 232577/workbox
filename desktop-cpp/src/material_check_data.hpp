#pragma once
#include <cstdint>
#include <optional>
#include <string>
#include <vector>
namespace workbox::prototype {
enum class MaterialPlanState { restricted, unavailable, ready };
enum class MaterialRegistrationKind { current, history, archive };
struct MaterialRegistration {
    std::int64_t id{};
    std::string path,filename;
    std::optional<std::int64_t> bytes;
    MaterialRegistrationKind kind{};
    bool operator==(const MaterialRegistration&)const=default;
};
struct MaterialCheckPlan {
    MaterialPlanState state{MaterialPlanState::unavailable};
    std::int64_t projectId{};
    std::string projectName,workspace;
    std::optional<std::string> rules,archiveRoot;
    std::vector<MaterialRegistration> registrations;
    std::vector<std::string> boundaries,excludedPaths;
    bool operator==(const MaterialCheckPlan&)const=default;
};
// No-file review is evidence only. Even a ready plan does not authorize writing.
enum class EmptyDeliveryPlanState { restricted, unavailable, recorded, ready };
struct EmptyDeliveryPlan {
    EmptyDeliveryPlanState state{EmptyDeliveryPlanState::unavailable};
    MaterialCheckPlan materials;
    std::string status,updatedAt;
    bool operator==(const EmptyDeliveryPlan&)const=default;
};
}
