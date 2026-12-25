#pragma once

#include "project_store.hpp"

#include <algorithm>
#include <array>
#include <functional>
#include <string_view>
#include <unordered_map>

namespace workbox::prototype {

enum class BoardBatchSource { creation, receipt, original, unassigned };

// Borrowed group keys and receipt pointers are used only while projecting the
// current Project vector; the resulting row plan owns no views or pointers.
struct BoardGroupChoice {
    BoardBatchSource kind;
    std::int64_t number{};
    std::string_view text{};
    const IntakeReceiptBatch* receipt{};
};

inline BoardGroupChoice boardGroup(const Project& p, std::optional<std::int64_t> selected)
{
    const auto match = selected ? std::find_if(p.receiptBatches.begin(), p.receiptBatches.end(),
        [selected](const auto& marker){return marker.id == *selected;}) : p.receiptBatches.end();
    const bool explicitReceipt = match != p.receiptBatches.end();
    const bool site = !explicitReceipt && p.originalSiteBatch.has_value();
    const bool unassigned = !explicitReceipt && !site && p.originalSiteBinding.has_value();
    const auto* receipt = explicitReceipt ? &*match
        : !site && !unassigned && !p.receiptBatches.empty() ? &p.receiptBatches.back() : nullptr;
    if (site) return {BoardBatchSource::original,0,p.originalSiteBatch->id};
    if (receipt) return {BoardBatchSource::receipt,receipt->id,{},receipt};
    if (unassigned) return {BoardBatchSource::unassigned};
    return {BoardBatchSource::creation,p.intakeBatchId};
}

inline std::string boardGroupIdentity(const BoardGroupChoice& choice)
{
    auto identity = std::to_string(static_cast<int>(choice.kind)) + ":";
    if (choice.kind == BoardBatchSource::original) identity += choice.text;
    else if (choice.kind != BoardBatchSource::unassigned) identity += std::to_string(choice.number);
    return identity;
}

struct BoardRowRef {
    int sourceRow{};
    bool header{};
};

struct BoardLaneProjection {
    std::vector<BoardRowRef> rows;
    int projectCount{};
};
struct BoardProjection {
    std::array<BoardLaneProjection,3> lanes;
};

namespace board_projection_detail {
struct Key {
    BoardBatchSource kind;
    std::int64_t number;
    std::string_view text;
    bool operator==(const Key&) const = default;
};
struct Hash {
    std::size_t operator()(const Key& key) const
    {
        const auto content = key.kind == BoardBatchSource::original
            ? std::hash<std::string_view>{}(key.text) : std::hash<std::int64_t>{}(key.number);
        return content ^ (static_cast<std::size_t>(key.kind) * std::size_t{0x9e3779b9});
    }
};
} // namespace board_projection_detail

// Reader returns the current Project for a valid source row. A single pass
// classifies all three lanes, preserving first-seen group order and row order.
// Only the two grouped lanes need temporary group maps. No sorting,
// presentation formatting or status changes enter this shared projection.
template<class Reader>
BoardProjection buildBoardProjection(int count, std::optional<std::int64_t> selected, Reader&& read)
{
    using namespace board_projection_detail;
    BoardProjection result;
    std::array<std::unordered_map<Key,std::size_t,Hash>,2> positions;
    std::array<std::vector<std::vector<int>>,2> groups;
    for (int row=0;row<count;++row) {
        const auto& project = read(row);
        const auto status = project.websiteCompleted ? Status::delivered : project.status;
        std::size_t lane{};
        switch (status) {
        case Status::pending:
        case Status::active: lane=0; break;
        case Status::ready: lane=1; break;
        case Status::delivered: lane=2; break;
        default: continue;
        }
        ++result.lanes[lane].projectCount;
        if (lane==2) {
            result.lanes[lane].rows.push_back({row,false});
            continue;
        }
        const auto choice = boardGroup(project,selected);
        auto& laneGroups = groups[lane];
        const auto [pos, inserted] = positions[lane].try_emplace(
            Key{choice.kind,choice.number,choice.text},laneGroups.size());
        if (inserted) laneGroups.emplace_back();
        laneGroups[pos->second].push_back(row);
    }
    for (std::size_t lane=0;lane<groups.size();++lane) {
        auto& plan=result.lanes[lane];
        plan.rows.reserve(static_cast<std::size_t>(plan.projectCount)+groups[lane].size());
        for (const auto& group:groups[lane]) {
            plan.rows.push_back({group.front(),true});
            for (const auto row:group) plan.rows.push_back({row,false});
        }
    }
    return result;
}
} // namespace workbox::prototype
