#pragma once

#include <cstdint>
#include <filesystem>
#include <stop_token>
#include <string_view>

namespace workbox::prototype {

// Windows-only read verifier. The caller must first validate the authorized
// scope and must use a retained verified handle before a future archive commit.
bool matchesRecordedZipBytes(const std::filesystem::path& file, std::int64_t expectedSize,
                             std::string_view expectedSha256, std::stop_token stop = {});

}  // namespace workbox::prototype
