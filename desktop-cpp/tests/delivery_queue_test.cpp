#include "delivery_queue.hpp"

#include <chrono>
#include <future>
#include <iostream>
#include <semaphore>
#include <stdexcept>

using workbox::prototype::DeliveryQueue;
using namespace std::chrono_literals;

namespace {
void check(bool condition, const char* message)
{
    if (!condition) throw std::runtime_error(message);
}

void testIndependentFailures()
{
    std::promise<void> started;
    auto beginning = started.get_future();
    std::promise<void> release;
    auto blocked = release.get_future();
    int firstCalls = 0;
    DeliveryQueue queue([&](auto id, std::stop_token stop) -> std::optional<DeliveryQueue::Id> {
        if (id == 1 && firstCalls++ == 0) {
            started.set_value();
            while (!stop.stop_requested() && blocked.wait_for(5ms) != std::future_status::ready) {}
            throw std::runtime_error("isolated archive failure");
        }
        if (id == 3) return 0;
        return 100 + id;
    });
    using E = DeliveryQueue::Enqueue;
    using O = DeliveryQueue::Outcome;
    check(queue.enqueue(0) == E::unavailable, "Invalid ID must not be queued");
    check(queue.enqueue(1) == E::accepted, "First project rejected");
    check(beginning.wait_for(3s) == std::future_status::ready, "First archive did not start");
    check(queue.enqueue(1) == E::duplicate && queue.enqueue(2) == E::accepted &&
          queue.enqueue(2) == E::duplicate && queue.enqueue(3) == E::accepted,
          "Queue blocked later projects or accepted a duplicate");
    check(queue.takeResults().empty(), "A blocked archive was prematurely marked complete");
    release.set_value();
    const auto collect = [&](std::size_t count) {
        std::vector<DeliveryQueue::Result> results;
        const auto deadline = std::chrono::steady_clock::now() + 3s;
        while (results.size() < count && std::chrono::steady_clock::now() < deadline) {
            auto part = queue.takeResults();
            results.insert(results.end(), part.begin(), part.end());
            if (results.size() < count) std::this_thread::sleep_for(5ms);
        }
        check(results.size() == count, "Delivery results timed out");
        return results;
    };
    const auto first = collect(3);
    check(first[0].project == 1 && first[0].outcome == O::failed && !first[0].event,
          "Failed project was counted as delivered");
    check(first[1].project == 2 && first[1].outcome == O::committed && first[1].event == 102,
          "Later project did not continue after failure");
    check(first[2].project == 3 && first[2].outcome == O::failed && !first[2].event,
          "Invalid backend receipt was counted as delivered");
    check(queue.enqueue(1) == E::accepted, "Failed project could not be retried");
    const auto retry = collect(1);
    check(retry[0].project == 1 && retry[0].outcome == O::committed && retry[0].event == 101,
          "Retry did not return the corresponding result");
}

void testUncertainCommitDoesNotBlockOtherProjects()
{
    int submissions = 0;
    DeliveryQueue queue([&](auto id, std::stop_token) -> std::optional<DeliveryQueue::Id> {
        if (id == 1 && submissions++ == 0) throw DeliveryQueue::ReceiptUnavailable{};
        return 100 + id;
    });
    using E = DeliveryQueue::Enqueue;
    using O = DeliveryQueue::Outcome;
    check(queue.enqueue(1) == E::accepted && queue.enqueue(2) == E::accepted, "Could not queue projects");
    std::vector<DeliveryQueue::Result> results;
    const auto deadline = std::chrono::steady_clock::now() + 3s;
    while (results.size() < 2 && std::chrono::steady_clock::now() < deadline) {
        auto next = queue.takeResults();
        results.insert(results.end(), next.begin(), next.end());
        if (results.size() < 2) std::this_thread::sleep_for(5ms);
    }
    check(results.size() == 2 && results[0].project == 1 &&
          results[0].outcome == O::awaitingVerification && !results[0].event,
          "Uncertain commit treated as success or retryable failure");
    check(results[1].project == 2 && results[1].outcome == O::committed,
          "Uncertain commit blocked another project");
    check(queue.enqueue(1) == E::awaitingVerification, "Uncertain request can be submitted again");
    check(!queue.allowRetryAfterVerifiedNoCommit(2) && queue.allowRetryAfterVerifiedNoCommit(1) &&
          queue.enqueue(1) == E::accepted, "Explicitly verified negative result did not permit retry");
}

void testReadyHint()
{
    std::promise<void> firstHint, nextHint;
    auto first = firstHint.get_future();
    auto next = nextHint.get_future();
    DeliveryQueue* consumer = nullptr;
    int notifications = 0;
    std::vector<DeliveryQueue::Result> drained;
    DeliveryQueue queue([](auto id, auto) -> std::optional<DeliveryQueue::Id> { return id + 100; },
        false, [&] {
            if (notifications++ == 0) {
                firstHint.set_value();
                throw std::runtime_error("lost wake");
            }
            // Must be callable without holding the queue's mutex.
            drained = consumer->takeResults();
            nextHint.set_value();
        });
    consumer = &queue;
    using E = DeliveryQueue::Enqueue;
    check(queue.enqueue(1) == E::accepted && first.wait_for(3s) == std::future_status::ready,
          "First result did not notify");
    const auto fallback = queue.takeResults();
    check(fallback.size() == 1 && fallback.front().event == 101, "Lost hint lost the result");
    check(queue.enqueue(2) == E::accepted && next.wait_for(3s) == std::future_status::ready,
          "Next result did not notify after drain");
    check(drained.size() == 1 && drained.front().event == 102 && queue.takeResults().empty(),
          "Result was duplicated or lost");
}

void testCapacityCountsEachUnresolvedProjectOnce()
{
    using E = DeliveryQueue::Enqueue;
    std::promise<void> secondStarted;
    auto started = secondStarted.get_future();
    DeliveryQueue queue([&](auto id, std::stop_token stop) -> std::optional<DeliveryQueue::Id> {
        if (id == 1) throw DeliveryQueue::ReceiptUnavailable{};
        if (id == 2) {
            secondStarted.set_value();
            while (!stop.stop_requested()) std::this_thread::sleep_for(2ms);
        }
        return std::nullopt;
    });
    check(queue.enqueue(1) == E::accepted && queue.enqueue(2) == E::accepted, "Fixture admission");
    check(started.wait_for(3s) == std::future_status::ready, "First result not published");
    check(queue.enqueue(1) == E::awaitingVerification, "An unread uncertain result must still block duplicates");
    check(!queue.acceptVerifiedCommit(1) && !queue.allowRetryAfterVerifiedNoCommit(1),
          "An unread result must not lose its reservation");
    for (int id = 3; id <= 500; ++id) check(queue.enqueue(id) == E::accepted, "One project counted twice");
    check(queue.enqueue(501) == E::full, "Exceeded genuine capacity");
    const auto result = queue.takeResults();
    check(result.size() == 1 && result.front().project == 1, "Uncertain result missing");
    check(queue.enqueue(501) == E::full, "Unverified project prematurely freed");
    check(queue.acceptVerifiedCommit(1) && !queue.acceptVerifiedCommit(1) && queue.enqueue(501) == E::accepted,
          "Verification did not release exactly one slot");
    check(queue.enqueue(502) == E::full, "Release opened more than one slot");
}

void testVerifiedCommitsDoNotAccumulate()
{
    using E = DeliveryQueue::Enqueue;
    std::binary_semaphore ready(0);
    DeliveryQueue queue([](auto, auto) -> std::optional<DeliveryQueue::Id> {
        throw DeliveryQueue::ReceiptUnavailable{};
    }, false, [&] { ready.release(); });
    for (int id = 1; id <= 550; ++id) {
        check(queue.enqueue(id) == E::accepted, "Previously verified projects filled the queue");
        check(ready.try_acquire_for(3s), "Expected result never published");
        const auto result = queue.takeResults();
        check(result.size() == 1 && result.front().project == id &&
              result.front().outcome == DeliveryQueue::Outcome::awaitingVerification, "Wrong result");
        check(queue.enqueue(id) == E::awaitingVerification, "Unverified project accepted twice");
        if (id != 1) check(queue.acceptVerifiedCommit(id), "Verified reservation not released");
    }
    check(queue.enqueue(1) == E::awaitingVerification, "Other verifications cleared an unrelated reservation");
}

void testShutdown()
{
    std::promise<void> started;
    auto beginning = started.get_future();
    int calls = 0;
    bool cancelled = false;
    {
        DeliveryQueue queue([&](auto, std::stop_token stop) -> std::optional<DeliveryQueue::Id> {
            ++calls;
            started.set_value();
            while (!stop.stop_requested()) std::this_thread::sleep_for(5ms);
            cancelled = true;
            return std::nullopt;
        });
        check(queue.enqueue(4) == DeliveryQueue::Enqueue::accepted, "First project rejected");
        check(beginning.wait_for(3s) == std::future_status::ready, "Shutdown fixture did not start");
        check(queue.enqueue(5) == DeliveryQueue::Enqueue::accepted, "Pending project rejected");
    }
    check(cancelled && calls == 1, "Shutdown started a pending archive or left active work running");
}
}  // namespace

int main()
{
    try {
        DeliveryQueue unbound({});
        check(unbound.enqueue(1) == DeliveryQueue::Enqueue::unavailable, "Unbound queue allowed a fake delivery");
        testIndependentFailures();
        testUncertainCommitDoesNotBlockOtherProjects();
        testReadyHint();
        testCapacityCountsEachUnresolvedProjectOnce();
        testVerifiedCommitsDoNotAccumulate();
        testShutdown();
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
