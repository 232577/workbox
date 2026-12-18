#include "saved_login_trial.hpp"

#include <array>
#include <iostream>
#include <stdexcept>

using namespace workbox::qa;

namespace {
void check(bool actual, const char* label) {
    if (!actual)
        throw std::runtime_error(label);
}
}

int main() {
    try {
        SavedLoginTrial gate;
        check(gate.phase() == LoginPhase::idle && !gate.permitOnce(0, LoginPage::cleanSignIn), "idle");
        auto ticket = gate.begin(false);
        gate.observed(ticket, LoginPage::cleanSignIn);
        check(gate.phase() == LoginPhase::manual && !gate.permitOnce(ticket, LoginPage::cleanSignIn), "not saved");
        ticket = gate.begin(true);
        gate.observed(ticket, LoginPage::signedInAsExpected);
        check(gate.phase() == LoginPhase::ready && !gate.permitOnce(ticket, LoginPage::cleanSignIn), "already signed in");
        for (const auto page : {LoginPage::signedInAsOther, LoginPage::draftOrUnknown, LoginPage::untrusted}) {
            ticket = gate.begin(true);
            gate.observed(ticket, page);
            check(!gate.permitOnce(ticket, LoginPage::cleanSignIn), "unsafe initial state must not authorize a submission");
        }
        for (const auto page : {LoginPage::draftOrUnknown, LoginPage::signedInAsOther, LoginPage::untrusted,
                                LoginPage::signedInAsExpected}) {
            ticket = gate.begin(true);
            gate.observed(ticket, LoginPage::cleanSignIn);
            check(!gate.permitOnce(ticket, page), "changed form, account, or origin blocks dispatch");
            check(!gate.permitOnce(ticket, LoginPage::cleanSignIn), "cannot retry after a changed form");
            check((gate.phase() == LoginPhase::ready) == (page == LoginPage::signedInAsExpected), "valid login was reused");
        }
        for (const auto page : {LoginPage::signedInAsExpected, LoginPage::cleanSignIn,
                                LoginPage::signedInAsOther, LoginPage::untrusted}) {
            ticket = gate.begin(true);
            gate.observed(ticket, LoginPage::cleanSignIn);
            check(gate.permitOnce(ticket, LoginPage::cleanSignIn), "explicit opt-in authorizes one submit");
            check(!gate.permitOnce(ticket, LoginPage::cleanSignIn), "duplicate dispatch");
            gate.finished(ticket, page);
            check((gate.phase() == LoginPhase::ready) == (page == LoginPage::signedInAsExpected), "post-verify account");
            gate.finished(ticket, LoginPage::signedInAsExpected);
            check((gate.phase() == LoginPhase::ready) == (page == LoginPage::signedInAsExpected), "late success ignored");
        }
        for (const auto manual : {true, false}) {
            for (const auto stage : {LoginPhase::inspecting, LoginPhase::awaitingDispatch, LoginPhase::verifying}) {
                ticket = gate.begin(true);
                if (stage != LoginPhase::inspecting)
                    gate.observed(ticket, LoginPage::cleanSignIn);
                if (stage == LoginPhase::verifying)
                    check(gate.permitOnce(ticket, LoginPage::cleanSignIn), "previously dispatched");
                if (manual)
                    gate.handOver(ticket);
                else
                    gate.expire(ticket);
                gate.observed(ticket, LoginPage::cleanSignIn);
                gate.finished(ticket, LoginPage::signedInAsExpected);
                check(!gate.permitOnce(ticket, LoginPage::cleanSignIn), "later callback after handover/timeout");
                check(gate.phase() == (manual ? LoginPhase::manual : LoginPhase::unavailable), "controlled fallback");
            }
        }
        ticket = gate.begin(true);
        gate.observed(ticket, LoginPage::cleanSignIn);
        const auto next = gate.begin(true);
        gate.finished(ticket, LoginPage::signedInAsExpected);
        gate.expire(ticket);
        gate.handOver(ticket);
        gate.observed(ticket, LoginPage::signedInAsExpected);
        check(!gate.permitOnce(ticket, LoginPage::cleanSignIn) && gate.phase() == LoginPhase::inspecting,
              "previous attempt does not dispatch or affect next attempt");
        gate.observed(next, LoginPage::cleanSignIn);
        check(gate.permitOnce(next, LoginPage::cleanSignIn), "new attempt can proceed independently");
        std::cout << "saved login decision contract: consent, verified session, draft, account/origin change, one dispatch, fallback, stale callbacks\n";
        return 0;
    } catch (const std::runtime_error& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
