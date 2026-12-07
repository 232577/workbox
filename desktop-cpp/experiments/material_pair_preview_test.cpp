#include "material_pair_preview.hpp"

#include <cstdlib>
#include <iostream>

using namespace workbox::material_preview;

void require(bool pass, const char* description) {
    if (!pass) {
        std::cerr << description << '\n';
        std::exit(1);
    }
}

int main() {
    const Context first{{"desktop-1", "member-7", "login-1"},
                        {"office-1", "actor-2", "login-5"}, "task-55", "rev-1"};
    PairPreview guard;
    const auto initial = guard.observe(first);
    require(!guard.canPrepare(initial, first), "initial read is not confirmation");
    require(guard.confirm(initial, first), "confirm exact first selection");
    require(guard.canPrepare(initial, first), "prepare exact first selection");
    require(guard.observe(first) == initial && guard.canPrepare(initial, first),
            "same ordinary read preserves confirmation");

    auto changed = first;
    changed.workbox.id = "member-8";
    require(!guard.canPrepare(initial, changed), "same visible name is not stable id");
    const auto replacement = guard.observe(changed);
    require(!guard.confirm(initial, changed), "stale confirmation after switch");
    require(!guard.canPrepare(replacement, changed), "replacement needs explicit confirmation");
    require(guard.confirm(replacement, changed), "confirm replacement");
    const auto returned = guard.observe(first);
    require(returned != initial && !guard.canPrepare(initial, first), "switch away and back revokes");
    require(guard.confirm(returned, first), "confirm returning pair");

    auto other = first;
    other.office.session = "login-6";
    require(!guard.canPrepare(returned, other), "relabeled session needs confirmation");
    require(!guard.canPrepare(returned, first), "late observed switch also revokes old confirmation");
    auto live = guard.observe(first);
    require(guard.confirm(live, first), "confirm before checking origin change");
    other = first;
    other.office.origin = "office-2";
    require(!guard.confirm(live, other), "late origin mismatch before confirm");
    live = guard.observe(first);
    require(guard.confirm(live, first), "confirm before checking task change");
    other = first;
    other.task = "task-99";
    require(!guard.canPrepare(live, other), "project change rejected before preview");
    live = guard.observe(first);
    require(guard.confirm(live, first), "confirm before checking revision change");
    other = first;
    other.revision = "rev-2";
    require(!guard.canPrepare(live, other), "revision change rejected before preview");

    live = guard.observe(first);
    require(guard.confirm(live, first), "confirm before checking logout");
    guard.observe(std::nullopt);
    require(!guard.canPrepare(live, first), "unavailable read clears old confirmation");
    other = first;
    other.office.id = " \t";
    const auto invalid = guard.observe(other);
    require(!guard.confirm(invalid, other), "blank stable id rejected");
    const auto final = guard.observe(first);
    require(guard.confirm(final, first) && guard.canPrepare(final, first), "new confirmation recovers");
    require(!guard.canPrepare(returned, first), "old preview invalid after recovery");
}
