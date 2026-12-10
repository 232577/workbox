#pragma once

#include <cstdint>
#include <filesystem>
#include <functional>
#include <stop_token>
#include <string_view>

namespace workbox::prototype {

// Merge evidence rejects file identities linked at any other filesystem path.
bool matchesUnaliasedMergeWorkFile(const std::filesystem::path& file, std::int64_t expectedSize,
                                  std::string_view expectedSha256, std::stop_token stop);

// Windows-only read verifier. The caller must first validate the authorized
// scope and must use a retained verified handle before a future archive commit.
bool matchesRecordedZipBytes(const std::filesystem::path& file, std::int64_t expectedSize,
                             std::string_view expectedSha256, std::stop_token stop = {});

// Invoke the guarded callback only after validation and while the source is still
// held open read-only with writes/deletes excluded. The caller owns its transaction.
bool withVerifiedZipSourceForTrial(const std::filesystem::path& file, std::int64_t expectedSize,
                                   std::string_view expectedSha256, std::stop_token stop,
                                   const std::function<bool()>& guarded);

// Trial only: verified non-overwriting file copy, not a delivery event.
bool copyRecordedZipForTrial(const std::filesystem::path& file, std::int64_t expectedSize,
                             std::string_view expectedSha256, const std::filesystem::path& ownedArchiveDirectory,
                             const std::filesystem::path& basename, std::stop_token stop = {});

}  // namespace workbox::prototype
