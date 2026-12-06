#pragma once

#include <chrono>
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
    enum class Enqueue { accepted, duplicate, unavailable, full, awaitingVerification };
    enum class Outcome { committed, failed, cancelled, awaitingVerification };
    // May only be raised when the archive could already have been committed.
    struct ReceiptUnavailable {};
    using Clock = std::chrono::steady_clock;
    struct Timing {
        Clock::time_point enqueued, workerStart, workerFinish, published;
    };
    struct Result { Id project; Outcome outcome; std::optional<Id> event; std::optional<Timing> timing; };
    using Archive = std::function<std::optional<Id>(Id project, std::stop_token stop)>;

    // Optional worker-thread wake hint; consumers must still drain and verify results.
    using ResultReady = std::function<void()>;
    explicit DeliveryQueue(Archive archive, bool measureTiming = false, ResultReady resultReady = {});
    ~DeliveryQueue();

    Enqueue enqueue(Id project);
    std::vector<Result> takeResults();
    // Release a drained reservation once the consumer confirmed the committed
    // receipt from storage. This is not permission to redeliver the project.
    bool acceptVerifiedCommit(Id project);
    // Call only after authoritative verification that there was no commit.
    bool allowRetryAfterVerifiedNoCommit(Id project);

    DeliveryQueue(const DeliveryQueue&) = delete;
    DeliveryQueue& operator=(const DeliveryQueue&) = delete;

private:
    void run(std::stop_token stop);
    bool releaseVerification(Id project);
    static constexpr std::size_t capacity = 500;
    const Archive archive_;
    const bool measureTiming_;
    const ResultReady resultReady_;
    std::mutex lock_;
    std::condition_variable_any wake_;
    struct Pending { Id project; Clock::time_point enqueued; };
    std::deque<Pending> queued_;
    std::unordered_set<Id> outstanding_;
    std::unordered_set<Id> unverified_;
    std::size_t undrainedUnverified_ = 0; // Also represented by results_ until taken.
    std::vector<Result> results_;
    std::jthread worker_;
};

}  // namespace workbox::prototype
