#include "original_site_profile.hpp"

#include <nlohmann/json.hpp>

#include <algorithm>
#include <array>
#include <fstream>
#include <string_view>
#include <utility>
#include <vector>

namespace workbox::original_site {
using Json = nlohmann::json;

namespace {
constexpr std::size_t maxBytes = 8192;

Profile defaults() {
    return {{{"materialList", "matList"}, {"materialPager", "matPager"},
             {"personalOnly", "matMine"}, {"completedToggle", "matCompletedToggle"},
             {"refreshButton", "refreshApp"}, {"refreshStatus", "refreshStatus"}},
            {"reveal", "refresh-personal-worklist", "start-material", "complete-material"}};
}

bool htmlId(const std::string& value) {
    const auto letter = [](char ch) {
        return (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z');
    };
    return !value.empty() && value.size() <= 64 && letter(value.front()) &&
        std::all_of(value.begin() + 1, value.end(), [&](char ch) {
            return letter(ch) || (ch >= '0' && ch <= '9') || ch == '_' || ch == '-';
        });
}

Profile decode(std::string_view input) {
    if (input.empty() || input.size() > maxBytes || input.find('\0') != input.npos)
        throw std::invalid_argument("input bounds");
    std::vector<std::set<std::string>> objectKeys;
    const Json root = Json::parse(input.begin(), input.end(), [&](int depth, Json::parse_event_t event, Json& value) {
        // Valid objects/arrays only occur at root or as direct children.
        if (depth > 2)
            throw std::invalid_argument("nested data");
        if (event == Json::parse_event_t::object_start)
            objectKeys.emplace_back();
        else if (event == Json::parse_event_t::object_end)
            objectKeys.pop_back();
        else if (event == Json::parse_event_t::key &&
                 !objectKeys.back().insert(value.get<std::string>()).second)
            throw std::invalid_argument("duplicate key");
        return true;
    });
    if (!root.is_object() || !root.contains("version") ||
        !root["version"].is_number_integer() || root["version"] != 1)
        throw std::invalid_argument("version");
    for (const auto& [key, _] : root.items())
        if (key != "version" && key != "locators" && key != "allowed_actions")
            throw std::invalid_argument("unknown field");

    auto profile = defaults();
    if (root.contains("locators")) {
        const auto& configured = root["locators"];
        if (!configured.is_object())
            throw std::invalid_argument("locator type");
        for (const auto& [key, value] : configured.items()) {
            if (!profile.locators.contains(key) || !value.is_string() || !htmlId(value.get<std::string>()))
                throw std::invalid_argument("locator");
            profile.locators.at(key) = value.get<std::string>();
        }
    }
    std::set<std::string> ids;
    for (const auto& entry : profile.locators)
        if (!ids.insert(entry.second).second)
            throw std::invalid_argument("duplicate locator id");

    if (root.contains("allowed_actions")) {
        const auto& configured = root["allowed_actions"];
        if (!configured.is_array())
            throw std::invalid_argument("action type");
        auto supported = std::exchange(profile.allowedActions, {});
        for (const auto& value : configured) {
            if (!value.is_string())
                throw std::invalid_argument("action type");
            auto action = value.get<std::string>();
            if (!supported.contains(action) || !profile.allowedActions.insert(std::move(action)).second)
                throw std::invalid_argument("action");
        }
    }
    return profile;
}
} // namespace

bool LoadResult::permits(std::string_view operation) const {
    return profile && (operation == "open" || operation == "identity" ||
        operation == "snapshot" || operation == "target" || profile->allowedActions.contains(operation));
}

LoadResult loadLocalProfile(const std::filesystem::path& path) {
    if (path.empty())
        return {ProfileState::Unreadable, {}};
    std::error_code error;
    const auto status = std::filesystem::symlink_status(path, error);
    if (status.type() == std::filesystem::file_type::not_found &&
        (!error || error == std::errc::no_such_file_or_directory))
        return {ProfileState::Missing, defaults()};
    if (error || !std::filesystem::is_regular_file(status))
        return {ProfileState::Unreadable, {}};
    std::ifstream stream(path, std::ios::binary);
    if (!stream)
        return {ProfileState::Unreadable, {}};
    std::array<char, maxBytes + 1> bytes{};
    stream.read(bytes.data(), bytes.size());
    if (stream.bad() || (stream.fail() && !stream.eof()))
        return {ProfileState::Unreadable, {}};
    try {
        return {ProfileState::Configured, decode({bytes.data(), static_cast<std::size_t>(stream.gcount())})};
    } catch (const Json::exception&) {
        return {ProfileState::Invalid, {}};
    } catch (const std::invalid_argument&) {
        return {ProfileState::Invalid, {}};
    }
}
} // namespace workbox::original_site
