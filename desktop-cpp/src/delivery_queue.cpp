#include "delivery_queue.hpp"

#include <algorithm>
#include <utility>

namespace workbox::prototype {

DeliveryQueue::DeliveryQueue(Archive archive)
    : archive_(std::move(archive)), worker_([this](std::stop_token stop) { run(stop); })
{}

DeliveryQueue::~DeliveryQueue()
{
    // Do not start pending entries during destruction; request cooperative
    // cancellation of the active archive and join before any queue state dies.
    worker_.request_stop();
    wake_.notify_all();
    worker_.join();
}

DeliveryQueue::Enqueue DeliveryQueue::enqueue(Id project)
{
    if (project <= 0 || !archive_) return Enqueue::unavailable;
    {
        const std::scoped_lock guard(lock_);
        if (unverified_.contains(project)) return Enqueue::awaitingVerification;
        if (outstanding_.contains(project) ||
                std::any_of(results_.begin(), results_.end(), [project](const Result& result) {
                    return result.project == project;
                })) return Enqueue::duplicate;
        if (results_.size() + outstanding_.size() + unverified_.size() >= capacity) return Enqueue::full;
        outstanding_.insert(project);
        try {
            queued_.push_back(project);
        } catch (...) {
            outstanding_.erase(project);
            throw;
        }
    }
    wake_.notify_one();
    return Enqueue::accepted;
}

std::vector<DeliveryQueue::Result> DeliveryQueue::takeResults()
{
    const std::scoped_lock guard(lock_);
    return std::exchange(results_, {});
}

bool DeliveryQueue::allowRetryAfterVerifiedNoCommit(Id project)
{
    const std::scoped_lock guard(lock_);
    return unverified_.erase(project) != 0;
}

void DeliveryQueue::run(std::stop_token stop)
{
    while (!stop.stop_requested()) {
        Id project;
        {
            std::unique_lock guard(lock_);
            if (!wake_.wait(guard, stop, [this] { return !queued_.empty(); }) || stop.stop_requested()) return;
            project = queued_.front();
            queued_.pop_front();
        }
        std::optional<Id> event;
        bool receiptUnavailable = false;
        try {
            if (!stop.stop_requested()) event = archive_(project, stop);
        } catch (const ReceiptUnavailable&) {
            receiptUnavailable = true;
        } catch (...) {
            // An archive failure is scoped to this item; the following item can proceed.
        }
        if (event && *event <= 0) event.reset();
        const auto state = event ? Outcome::committed : receiptUnavailable ? Outcome::awaitingVerification
            : stop.stop_requested() ? Outcome::cancelled : Outcome::failed;
        {
            const std::scoped_lock guard(lock_);
            if (receiptUnavailable) unverified_.insert(project);
            results_.push_back({project, state, event});
            outstanding_.erase(project);
        }
    }
}

}  // namespace workbox::prototype
