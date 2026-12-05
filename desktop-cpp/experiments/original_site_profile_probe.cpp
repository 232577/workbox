// Standalone parser contract probe. No browser, network, or action execution.
#include <nlohmann/json.hpp>

#include <algorithm>
#include <array>
#include <fstream>
#include <iostream>
#include <set>
#include <stdexcept>
#include <string_view>
#include <utility>
#include <vector>

using Json = nlohmann::json;

namespace {
constexpr std::size_t maxBytes = 8192;

bool htmlId(const std::string& value) {
    const auto letter = [](char ch) {
        return (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z');
    };
    return !value.empty() && value.size() <= 64 && letter(value.front()) &&
        std::all_of(value.begin() + 1, value.end(), [&](char ch) {
            return letter(ch) || (ch >= '0' && ch <= '9') || ch == '_' || ch == '-';
        });
}

Json profile(std::string_view input) {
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

    Json locators = {{"materialList", "matList"}, {"materialPager", "matPager"},
                     {"personalOnly", "matMine"}, {"completedToggle", "matCompletedToggle"},
                     {"refreshButton", "refreshApp"}, {"refreshStatus", "refreshStatus"}};
    if (root.contains("locators")) {
        const auto& configured = root["locators"];
        if (!configured.is_object())
            throw std::invalid_argument("locator type");
        for (const auto& [key, value] : configured.items()) {
            if (!locators.contains(key) || !value.is_string() || !htmlId(value.get<std::string>()))
                throw std::invalid_argument("locator");
            locators[key] = value;
        }
    }
    std::set<std::string> ids;
    for (const auto& value : locators)
        if (!ids.insert(value.get<std::string>()).second)
            throw std::invalid_argument("duplicate locator id");

    const std::set<std::string> supported = {
        "reveal", "refresh-personal-worklist", "start-material", "complete-material"};
    auto actions = supported;
    if (root.contains("allowed_actions")) {
        const auto& configured = root["allowed_actions"];
        if (!configured.is_array())
            throw std::invalid_argument("action type");
        actions.clear();
        for (const auto& value : configured) {
            if (!value.is_string())
                throw std::invalid_argument("action type");
            auto action = value.get<std::string>();
            if (!supported.contains(action) || !actions.insert(std::move(action)).second)
                throw std::invalid_argument("action");
        }
    }
    return {{"locators", locators}, {"allowed_actions", actions}};
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 2)
        return 3;
    try {
        std::ifstream config(argv[1], std::ios::binary);
        if (!config)
            return 3;
        std::array<char, maxBytes + 1> buffer{};
        config.read(buffer.data(), buffer.size());
        if (config.bad())
            return 3;
        std::cout << profile({buffer.data(), static_cast<std::size_t>(config.gcount())}).dump() << '\n';
        return 0;
    } catch (const Json::exception&) {
        return 2;
    } catch (const std::invalid_argument&) {
        return 2;
    }
}
