#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace workbox::prototype {

enum class DeliveryHistoryState { ready, restricted, unavailable, tooMany };
enum class DeliveryHistoryDisposition { recorded, voided, restored, unknown };

struct ProjectDeliveryRecord {
    std::int64_t id{}, originalProjectId{};
    std::string originalProjectName, batchName, kind, occurredAt;
    std::optional<std::string> beijingDay;
    std::optional<std::string> archiveLocation; // recorded location only, not verified existence/count
    DeliveryHistoryDisposition disposition{DeliveryHistoryDisposition::unknown};
    std::string actionReason;
};
struct ProjectDeliveryHistory {
    DeliveryHistoryState state{DeliveryHistoryState::unavailable};
    std::vector<ProjectDeliveryRecord> events;
};

} // namespace workbox::prototype
