// Disposable proof of a durable, exact-match receipt journal; not wired to the product.
#include "delivery_attempt_journal.hpp"
#include <iostream>

using workbox::experiment::Attempt;
using workbox::experiment::Journal;

namespace {
void check(bool expression) {
    if (!expression) throw std::runtime_error("Round acceptance invariant failed");
}
}

int main(int argc, char** argv) {
    try {
        if (argc != 3) return 2;
        const auto path = std::filesystem::u8path(argv[1]);
        if (path.filename() != "anonymous-attempts.db") return 2;
        constexpr std::string_view sameDigest = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        const Attempt a{"request-A","workspace","project",sameDigest,1};
        const Attempt b{"request-B","workspace","project",sameDigest,2};
        const Attempt c{"request-C","workspace","other",sameDigest,1};
        Journal journal(path);
        if (std::string_view(argv[2]) == "before-restart") {
            journal.remember(a);
            check(journal.confirm(a,a,101));
            journal.remember(b);
            check(journal.event(b) == 0);
        } else if (std::string_view(argv[2]) == "after-restart") {
            check(journal.event(a) == 101 && journal.event(b) == 0);
            check(!journal.confirm(b,a,101));
            auto wrong = b;
            wrong.round = 1;
            check(!journal.confirm(b,wrong,101));
            wrong = b;
            wrong.scope = "different-workspace";
            check(!journal.confirm(b,wrong,102));
            journal.remember(c);
            check(journal.confirm(c,c,103) && journal.event(b) == 0);
            check(journal.confirm(b,b,102) && journal.confirm(b,b,102));
            check(!journal.confirm(b,b,105));
            check(journal.event(a) == 101 && journal.event(b) == 102 && journal.event(c) == 103);
        } else return 2;
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
