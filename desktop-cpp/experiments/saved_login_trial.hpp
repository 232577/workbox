#pragma once

#include <cstdint>

namespace workbox::qa {

// Decision-only contract for the isolated login trial. This never stores credentials,
// sends requests, logs out, or changes a browser page. The caller owns timeouts and
// must recheck account/form state in the same page immediately before dispatch.
enum class LoginPage { untrusted, signedInAsExpected, signedInAsOther, cleanSignIn, draftOrUnknown };
enum class LoginPhase { idle, inspecting, awaitingDispatch, verifying, ready, manual, unavailable };

class SavedLoginTrial {
public:
    using Ticket = std::uint64_t;
    [[nodiscard]] Ticket begin(bool explicitlySaved) noexcept {
        ++ticket_;
        phase_ = explicitlySaved ? LoginPhase::inspecting : LoginPhase::manual;
        return ticket_;
    }

    void observed(Ticket ticket, LoginPage page) noexcept {
        if (!current(ticket) || phase_ != LoginPhase::inspecting)
            return;
        switch (page) {
        case LoginPage::signedInAsExpected:
            phase_ = LoginPhase::ready;
            break;
        case LoginPage::cleanSignIn:
            phase_ = LoginPhase::awaitingDispatch;
            break;
        case LoginPage::untrusted:
            phase_ = LoginPhase::unavailable;
            break;
        default:
            phase_ = LoginPhase::manual; // Draft, unexpected account, or unverified form.
            break;
        }
    }

    [[nodiscard]] bool permitOnce(Ticket ticket, LoginPage freshPage) noexcept {
        if (!current(ticket) || phase_ != LoginPhase::awaitingDispatch)
            return false;
        if (freshPage == LoginPage::cleanSignIn) {
            phase_ = LoginPhase::verifying;
            return true;
        }
        if (freshPage == LoginPage::signedInAsExpected)
            phase_ = LoginPhase::ready;
        else
            phase_ = freshPage == LoginPage::untrusted ? LoginPhase::unavailable : LoginPhase::manual;
        return false;
    }

    void finished(Ticket ticket, LoginPage verifiedPage) noexcept {
        if (!current(ticket) || phase_ != LoginPhase::verifying)
            return;
        phase_ = verifiedPage == LoginPage::signedInAsExpected ? LoginPhase::ready :
                 verifiedPage == LoginPage::untrusted ? LoginPhase::unavailable : LoginPhase::manual;
    }

    void handOver(Ticket ticket) noexcept {
        if (active(ticket))
            phase_ = LoginPhase::manual;
    }

    void expire(Ticket ticket) noexcept {
        if (active(ticket))
            phase_ = LoginPhase::unavailable;
    }

    [[nodiscard]] LoginPhase phase() const noexcept { return phase_; }

private:
    [[nodiscard]] bool current(Ticket ticket) const noexcept {
        return phase_ != LoginPhase::idle && ticket == ticket_;
    }

    [[nodiscard]] bool active(Ticket ticket) const noexcept {
        return current(ticket) && (phase_ == LoginPhase::inspecting ||
            phase_ == LoginPhase::awaitingDispatch || phase_ == LoginPhase::verifying);
    }

    Ticket ticket_{};
    LoginPhase phase_ = LoginPhase::idle;
};

} // namespace workbox::qa
