#pragma once

#include <atomic>
#include <cstdint>
#include <optional>
#include <string>
#include <string_view>

namespace workbox::experiment {
// Owned by the loopback browser thread. Each outstanding read is identified
// separately from the accepted login, so even stale failures cannot sign it out.
class VerifiedLoginLifecycle {
public:
    using Ticket = std::uint64_t;
    Ticket beginRead() { return ++ticket_; }
    bool isCurrent(Ticket ticket) const { return ticket == ticket_; }
    void invalidate() { ++ticket_; account_.clear(); generation_.reset(); }
    std::optional<std::uint64_t> accept(Ticket ticket, std::string_view verifiedAccount) {
        if (ticket != ticket_) return std::nullopt;
        ++ticket_;
        if (verifiedAccount.empty()) {
            invalidate();
            return std::nullopt;
        }
        if (!generation_ || account_ != verifiedAccount) {
            account_ = verifiedAccount;
            generation_ = ++issued_;
        }
        return generation_;
    }
private:
    inline static std::atomic<std::uint64_t> issued_{};
    Ticket ticket_{};
    std::string account_;
    std::optional<std::uint64_t> generation_;
};
}
