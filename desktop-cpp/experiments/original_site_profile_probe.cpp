// Contract runner for the opt-in local configuration module.
#include "original_site_profile.hpp"

#include <nlohmann/json.hpp>
#include <iostream>

namespace {
int probe(const std::filesystem::path& path) {
    using namespace workbox::original_site;
    const auto result = loadLocalProfile(path);
    switch (result.state) {
    case ProfileState::Unreadable: return 3;
    case ProfileState::Invalid: return 2;
    case ProfileState::Missing:
    case ProfileState::Configured: {
        const nlohmann::json output{{"locators", result.profile->locators},
                                    {"allowed_actions", result.profile->allowedActions}};
        std::cout << output.dump() << '\n';
        return 0;
    }
    }
    return 3;
}

int verifySession(const std::filesystem::path& previous, const std::filesystem::path& updated) {
    using namespace workbox::original_site;
    const auto captured = loadLocalProfile(previous);
    const auto next = loadLocalProfile(updated);
    return captured.state == ProfileState::Configured && captured.permits("snapshot") &&
        captured.permits("reveal") && !captured.permits("start-material") &&
        next.state == ProfileState::Invalid && !next.permits("snapshot") &&
        !next.permits("reveal") && !next.permits("start-material") &&
        captured.permits("reveal") ? 0 : 4;
}
} // namespace

#ifdef _WIN32
int wmain(int argc, wchar_t** argv) {
#else
int main(int argc, char** argv) {
#endif
    if (argc == 2)
        return probe(argv[1]);
    if (argc == 3)
        return verifySession(argv[1], argv[2]);
    return 3;
}
