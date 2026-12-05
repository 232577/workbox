#pragma once

#include <condition_variable>
#include <cstdint>
#include <deque>
#include <functional>
#include <mutex>
#include <optional>
#include <stop_token>
#include <thread>
#include <unordered_set>
#include <vector>

namespace workbox::prototype {

// Coordinates isolated delivery requests only. A future archive backend must verify
// and persist each result before returning its event ID. This queue never writes files.
class DeliveryQueue final {
public:
    using Id = std::int64_t;
    enum class Enqueue { accepted, duplicate, unavailable, full };
    enum class Outcome { committed, failed, cancelled };
    struct Result { Id project; Outcome outcome; std::optional<Id> event; };
    using Archive = std::function<std::optional<Id>(Id project, std::stop_token stop)>;

    explicit DeliveryQueue(Archive archive);
    ~DeliveryQueue();

    Enqueue enqueue(Id project);
    std::vector<Result> takeResults();

    DeliveryQueue(const DeliveryQueue&) = delete;
    DeliveryQueue& operator=(const DeliveryQueue&) = delete;

private:
    void run(std::stop_token stop);
    static constexpr std::size_t capacity = 500;
    const Archive archive_;
    std::mutex lock_;
    std::condition_variable_any wake_;
    std::deque<Id> queued_;
    std::unordered_set<Id> outstanding_;
    std::vector<Result> results_;
    std::jthread worker_;
};

}  // namespace workbox::prototype
