#pragma once

#include <cstdint>
#include <filesystem>
#include <functional>
#include <stop_token>
#include <string_view>

namespace workbox::prototype {

// Holds a verified leaf open read-only. This proves neither workspace ownership
// nor permission to copy, rename, or merge the file.
class VerifiedMergeWorkFileLease {
public:
    VerifiedMergeWorkFileLease() noexcept = default;
    ~VerifiedMergeWorkFileLease();
    VerifiedMergeWorkFileLease(VerifiedMergeWorkFileLease&& other) noexcept;
    VerifiedMergeWorkFileLease& operator=(VerifiedMergeWorkFileLease&& other) noexcept;
    VerifiedMergeWorkFileLease(const VerifiedMergeWorkFileLease&) = delete;
    VerifiedMergeWorkFileLease& operator=(const VerifiedMergeWorkFileLease&) = delete;
    explicit operator bool() const noexcept { return handle_ != nullptr; }

private:
    void* handle_{};
    friend VerifiedMergeWorkFileLease retainVerifiedMergeWorkFile(
        const std::filesystem::path&, std::int64_t, std::string_view, std::stop_token);
};

VerifiedMergeWorkFileLease retainVerifiedMergeWorkFile(
    const std::filesystem::path& file, std::int64_t expectedSize,
    std::string_view expectedSha256, std::stop_token stop = {});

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
