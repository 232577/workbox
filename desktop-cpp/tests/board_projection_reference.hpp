#pragma once

#include "project_store.hpp"

#include <algorithm>
#include <array>
#include <map>
#include <string>
#include <utility>
#include <vector>

namespace workbox::prototype::board_reference {

// Frozen pre-R2 grouping rule. Test only; the second implementation is kept
// independent of the candidate to detect changed order or precedence.
struct Choice {
    int kind{};
    std::string key;
    const IntakeReceiptBatch* receipt{};
};

inline Choice group(const Project& p, std::optional<std::int64_t> selected)
{
    const auto match = selected ? std::find_if(p.receiptBatches.begin(), p.receiptBatches.end(),
        [selected](const auto& marker){return marker.id == *selected;}) : p.receiptBatches.end();
    const bool explicitReceipt = match != p.receiptBatches.end();
    const bool site = !explicitReceipt && p.originalSiteBatch.has_value();
    const bool unassigned = !explicitReceipt && !site && p.originalSiteBinding.has_value();
    const auto* receipt = explicitReceipt ? &*match
        : !site && !unassigned && !p.receiptBatches.empty() ? &p.receiptBatches.back() : nullptr;
    if (site) return {2, p.originalSiteBatch->id, nullptr};
    if (receipt) return {1, std::to_string(receipt->id), receipt};
    if (unassigned) return {3, {}, nullptr};
    return {0, std::to_string(p.intakeBatchId), nullptr};
}

struct Row {
    int sourceRow{};
    bool header{};
    bool operator==(const Row&) const = default;
};
using Projection = std::array<std::vector<Row>,3>;

template<class Reader>
Projection threePassProjection(int count, std::optional<std::int64_t> selected, Reader&& read)
{
    Projection result;
    constexpr std::array primary{Status::pending, Status::ready, Status::delivered};
    for (std::size_t lane = 0; lane < result.size(); ++lane) {
        std::map<std::pair<int,std::string>,std::size_t> positions;
        std::vector<std::vector<int>> groups;
        for (int row = 0; row < count; ++row) {
            const auto& p = read(row);
            const auto state = p.websiteCompleted ? Status::delivered : p.status;
            if (state != primary[lane] && !(lane == 0 && state == Status::active)) continue;
            if (lane == 2) {
                result[lane].push_back({row,false});
                continue;
            }
            const auto choice = group(p,selected);
            const auto [pos, inserted] = positions.emplace(std::make_pair(choice.kind,choice.key),groups.size());
            if (inserted) groups.emplace_back();
            groups[pos->second].push_back(row);
        }
        for (const auto& group : groups) {
            result[lane].push_back({group.front(),true});
            for (const auto row : group) result[lane].push_back({row,false});
        }
    }
    return result;
}

} // namespace workbox::prototype::board_reference
