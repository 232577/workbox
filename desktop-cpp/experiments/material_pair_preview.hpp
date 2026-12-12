#pragma once

#include <cstdint>
#include <mutex>
#include <optional>
#include <string>
#include <utility>

namespace workbox::material_preview {

struct Login {
    std::string origin, id, session;
    bool operator==(const Login&) const = default;
};

struct Context {
    Login workbox, office;
    std::string task, revision;
    bool operator==(const Context&) const = default;
};

// Standalone preview contract. No site, upload, staging, storage, or write authority.
class PairPreview {
public:
    using Generation = std::uint64_t;

    Generation observe(std::optional<Context> next) {
        std::scoped_lock lock(mutex_);
        update(std::move(next));
        return generation_;
    }

    bool confirm(Generation displayed, const Context& live) {
        std::scoped_lock lock(mutex_);
        update(live);
        if (!matches(displayed, live)) return false;
        confirmed_ = true;
        return true;
    }

    bool canPrepare(Generation displayed, const Context& live) {
        std::scoped_lock lock(mutex_);
        update(live);
        return confirmed_ && matches(displayed, live);
    }

private:
    void update(std::optional<Context> next) {
        if (next && !valid(*next)) next.reset();
        if (observed_ != next) {
            observed_ = std::move(next);
            confirmed_ = false;
            ++generation_;
        }
    }

    static bool present(const std::string& value) {
        return value.find_first_not_of(" \t\r\n\f\v") != std::string::npos;
    }

    static bool valid(const Context& value) {
        const auto login = [](const Login& user) {
            return present(user.origin) && present(user.id) && present(user.session);
        };
        return login(value.workbox) && login(value.office) &&
               present(value.task) && present(value.revision);
    }

    bool matches(Generation displayed, const Context& live) const {
        return displayed == generation_ && observed_ && *observed_ == live;
    }

    std::mutex mutex_;
    std::optional<Context> observed_;
    Generation generation_ = 0;
    bool confirmed_ = false;
};

}  // namespace workbox::material_preview
