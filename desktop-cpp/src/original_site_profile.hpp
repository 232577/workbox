#pragma once

#include <filesystem>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <string_view>

namespace workbox::original_site {
struct Profile {
    std::map<std::string, std::string, std::less<>> locators;
    std::set<std::string, std::less<>> allowedActions;
};

enum class ProfileState { Missing, Configured, Invalid, Unreadable };

struct LoadResult {
    ProfileState state;
    std::optional<Profile> profile;

    // Bad explicit config denies web operations, not local app features.
    bool permits(std::string_view operation) const;
};

// Pass a controlled local config path, not a page-provided value. The result
// owns a single snapshot: consult it for the full operation, and reload between sessions.
LoadResult loadLocalProfile(const std::filesystem::path& path);
} // namespace workbox::original_site
