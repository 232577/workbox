#pragma once

#include <array>
#include <cstdint>
#include <filesystem>
#include <memory>
#include <optional>
#include <stop_token>
#include <string>
#include <vector>

namespace workbox::prototype {

// Inspect only. The narrow ZIP32 reader hashes every compressed byte. It does
// not request member decompression, extract, execute or validate member CRCs.
// Libarchive internal header/seek behavior is constrained, not a claim of no reads.
enum class ZipMetadataState {
    ready, cancelled, unsupported, unsafeSource, invalidStructure,
    unsafeMember, overBudget, ioError, changed
};
struct ZipMetadataMember {
    std::string utf8Name; // original validated spelling, '/' separators
    std::string normalizedPathKey; // NFKC/casefold/whitespace path collision key
    bool directory{}, countable{}; // zero-byte regular files count; system metadata doesn't
    std::uint32_t compressedBytes{}, declaredBytes{};
    bool operator==(const ZipMetadataMember&) const = default;
};
struct ZipMetadataProof {
    std::filesystem::path source;
    std::uint64_t volumeSerial{};
    std::array<std::uint8_t,16> fileId{};
    std::int64_t bytes{}, mtimeNs{};
    std::string sha256; // SHA-256 of the entire stored ZIP, not member CRC
    std::vector<ZipMetadataMember> members;
    bool operator==(const ZipMetadataProof&) const = default;
};

class ZipMetadataLease {
public:
    ZipMetadataLease() noexcept;
    ~ZipMetadataLease();
    ZipMetadataLease(ZipMetadataLease&&) noexcept;
    ZipMetadataLease& operator=(ZipMetadataLease&&) = delete;
    ZipMetadataLease(const ZipMetadataLease&) = delete;
    ZipMetadataLease& operator=(const ZipMetadataLease&) = delete;

    // Limited to local fixed NTFS, ordinary file, one hard link, standard stream;
    // the source and its parent path components remain held until release.
    // Limits: 32 MiB compressed, 8 MiB central directory, 4096 members,
    // 512 MiB declared total, 4096 UTF-8 bytes per path, 128 components,
    // 64 held parent components; aggregate prefix storage independently bounded.
    // Store and deflate, ASCII or flagged UTF-8; no ZIP64, SFX, split/encrypted,
    // data descriptors, unsupported extra fields or unsupported Unicode.
    ZipMetadataState inspect(std::filesystem::path, std::stop_token = {});
    std::optional<ZipMetadataProof> proof() const;
    // Verify the previously issued proof against still-held identities, size,
    // timestamp and stream set. No claim of an ADS-wide lock or site permission.
    bool matches(const ZipMetadataProof&) const noexcept;
    void release() noexcept;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace workbox::prototype
