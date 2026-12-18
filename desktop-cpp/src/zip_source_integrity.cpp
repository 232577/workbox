#include "zip_source_integrity.hpp"
#include <utility>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <bcrypt.h>
#include <algorithm>
#include <array>
#include <cstddef>
#include <cstring>
#include <memory>
#include <new>
#include <vector>
#endif

namespace workbox::prototype {
#ifdef _WIN32
namespace {

struct File {
    HANDLE value;
    ~File() { if (value != INVALID_HANDLE_VALUE) CloseHandle(value); }
};
struct Algorithm {
    BCRYPT_ALG_HANDLE value{};
    ~Algorithm() { if (value) BCryptCloseAlgorithmProvider(value, 0); }
};
struct Digest {
    BCRYPT_HASH_HANDLE value{};
    ~Digest() { if (value) BCryptDestroyHash(value); }
};

bool sameLocalName(HANDLE handle, const std::filesystem::path& path)
{
    const auto expected = path.native();
    if (expected.size() < 3 || expected.size() >= 32763 || expected[1] != L':' ||
            expected[2] != L'\\') return false;
    std::vector<wchar_t> finalPath(32768);
    const auto size = GetFinalPathNameByHandleW(
        handle, finalPath.data(), static_cast<DWORD>(finalPath.size()), FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    if (size <= 4 || size >= finalPath.size()) return false;
    const std::wstring_view full(finalPath.data(), size);
    constexpr std::wstring_view prefix = L"\\\\?\\";
    if (!full.starts_with(prefix)) return false;
    const auto normalized = full.substr(prefix.size());
    const auto matches = [&](std::wstring_view candidate) {
        return CompareStringOrdinal(normalized.data(), static_cast<int>(normalized.size()), candidate.data(),
                                    static_cast<int>(candidate.size()), TRUE) == CSTR_EQUAL;
    };
    if (matches(expected)) return true;
    // Some Windows runners and installed clients start below a DOS 8.3
    // alias. Expand the input spelling; do not relax the handle path check.
    if (expected.find(L'~') == std::wstring::npos) return false;
    std::vector<wchar_t> longPath(32768);
    const auto extendedExpected = std::wstring(prefix) + expected;
    const auto longSize = GetLongPathNameW(extendedExpected.c_str(), longPath.data(),
                                          static_cast<DWORD>(longPath.size()));
    if (!longSize || longSize >= longPath.size()) return false;
    const std::wstring_view expanded(longPath.data(), longSize);
    return matches(expanded.starts_with(prefix) ? expanded.substr(prefix.size()) : expanded);
}

template<class OnChunk, class OnVerified>
bool visitRecordedZipBytes(const std::filesystem::path& file, std::int64_t expectedSize,
                            std::string_view expectedSha256, std::stop_token stop,
                            OnChunk onChunk, OnVerified onVerified, bool requireSingleLink = false)
{
    if (stop.stop_requested() || expectedSize <= 0 || expectedSha256.size() != 64 ||
            !std::all_of(expectedSha256.begin(), expectedSha256.end(), [](char c) {
                return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
            })) return false;
    File source{CreateFileW(file.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN, nullptr)};
    if (source.value == INVALID_HANDLE_VALUE || GetFileType(source.value) != FILE_TYPE_DISK ||
            !sameLocalName(source.value, file)) return false;
    BY_HANDLE_FILE_INFORMATION identity{};
    LARGE_INTEGER length{};
    if (!GetFileInformationByHandle(source.value, &identity) ||
            (identity.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY)) ||
            (requireSingleLink && identity.nNumberOfLinks != 1) ||
            !GetFileSizeEx(source.value, &length) || length.QuadPart != expectedSize) return false;

    Algorithm algorithm;
    if (BCryptOpenAlgorithmProvider(&algorithm.value, BCRYPT_SHA256_ALGORITHM, nullptr, 0) < 0) return false;
    ULONG used = 0, objectSize = 0, hashSize = 0;
    if (BCryptGetProperty(algorithm.value, BCRYPT_OBJECT_LENGTH, reinterpret_cast<PUCHAR>(&objectSize),
                          sizeof objectSize, &used, 0) < 0 || objectSize == 0 || objectSize > 1024 * 1024 ||
        BCryptGetProperty(algorithm.value, BCRYPT_HASH_LENGTH, reinterpret_cast<PUCHAR>(&hashSize),
                          sizeof hashSize, &used, 0) < 0 || hashSize != 32) return false;
    std::vector<UCHAR> object(objectSize);
    Digest digest;
    if (BCryptCreateHash(algorithm.value, &digest.value, object.data(), objectSize, nullptr, 0, 0) < 0)
        return false;
    std::array<UCHAR, 64 * 1024> block{};
    std::int64_t bytes = 0;
    while (!stop.stop_requested()) {
        DWORD count = 0;
        if (!ReadFile(source.value, block.data(), static_cast<DWORD>(block.size()), &count, nullptr)) return false;
        if (!count) break;
        if (expectedSize - bytes < count || BCryptHashData(digest.value, block.data(), count, 0) < 0 ||
                !onChunk(block.data(), count)) return false;
        bytes += count;
    }
    if (stop.stop_requested() || bytes != expectedSize) return false;
    std::array<UCHAR, 32> actual{};
    if (BCryptFinishHash(digest.value, actual.data(), static_cast<ULONG>(actual.size()), 0) < 0) return false;
    constexpr std::string_view hex = "0123456789abcdef";
    for (std::size_t i = 0; i < actual.size(); ++i) {
        if (hex[actual[i] >> 4] != expectedSha256[i * 2] || hex[actual[i] & 15] != expectedSha256[i * 2 + 1])
            return false;
    }
    return !stop.stop_requested() && onVerified(source);
}

struct TrialFile {
    HANDLE value;
    bool published = false;
    ~TrialFile() {
        if (value == INVALID_HANDLE_VALUE) return;
        if (!published) {
            FILE_DISPOSITION_INFO info{TRUE};
            SetFileInformationByHandle(value, FileDispositionInfo, &info, sizeof info);
        }
        CloseHandle(value);
    }
};

std::wstring nextStageName()
{
    std::array<BYTE, 16> random{};
    if (BCryptGenRandom(nullptr, random.data(), static_cast<ULONG>(random.size()), BCRYPT_USE_SYSTEM_PREFERRED_RNG) < 0)
        return {};
    std::wstring name = L".workbox-trial-";
    constexpr std::wstring_view hex = L"0123456789abcdef";
    for (const auto byte : random) {
        name.push_back(hex[byte >> 4]);
        name.push_back(hex[byte & 15]);
    }
    return name;
}

bool publishTrial(HANDLE staged, HANDLE directory, const std::wstring& filename)
{
    // The Win32 wrapper rejects a relative destination with a directory
    // handle on the Windows environments we certify (ERROR_INVALID_PARAMETER).
    // Derive the absolute destination from the still-open directory handle.
    std::vector<wchar_t> buffer(32768);
    const auto length = GetFinalPathNameByHandleW(
        directory, buffer.data(), static_cast<DWORD>(buffer.size()), FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    if (length <= 4 || length >= buffer.size() || length + filename.size() + 1 >= buffer.size()) return false;
    auto destination = std::wstring(buffer.data(), length);
    if (destination.back() != L'\\') destination.push_back(L'\\');
    destination += filename;
    const auto nameBytes = destination.size() * sizeof(wchar_t);
    const auto requestBytes = offsetof(FILE_RENAME_INFO, FileName) + nameBytes + sizeof(wchar_t);
    const auto allocation = std::max(requestBytes, sizeof(FILE_RENAME_INFO));
    auto blob = std::make_unique<std::byte[]>(allocation);
    auto* rename = ::new (blob.get()) FILE_RENAME_INFO{};
    rename->ReplaceIfExists = FALSE;
    rename->RootDirectory = nullptr;
    rename->FileNameLength = static_cast<DWORD>(nameBytes);
    std::memcpy(blob.get() + offsetof(FILE_RENAME_INFO, FileName), destination.c_str(), nameBytes + sizeof(wchar_t));
    return SetFileInformationByHandle(staged, FileRenameInfo, rename, static_cast<DWORD>(allocation)) != 0;
}

}  // namespace
#endif

VerifiedMergeWorkFileLease::~VerifiedMergeWorkFileLease()
{
#ifdef _WIN32
    if (handle_) CloseHandle(handle_);
#endif
}

VerifiedMergeWorkFileLease::VerifiedMergeWorkFileLease(VerifiedMergeWorkFileLease&& other) noexcept
    : handle_(std::exchange(other.handle_, nullptr)) {}

VerifiedMergeWorkFileLease& VerifiedMergeWorkFileLease::operator=(VerifiedMergeWorkFileLease&& other) noexcept
{
    if (this != &other) {
        VerifiedMergeWorkFileLease previous(std::move(*this));
        handle_ = std::exchange(other.handle_, nullptr);
    }
    return *this;
}

VerifiedMergeWorkFileLease retainVerifiedMergeWorkFile(
    const std::filesystem::path& file, std::int64_t size, std::string_view digest, std::stop_token stop)
{
    VerifiedMergeWorkFileLease lease;
#ifdef _WIN32
    const auto verified = visitRecordedZipBytes(file, size, digest, stop,
        [](const void*, DWORD) { return true; }, [&](File& source) {
            BY_HANDLE_FILE_INFORMATION finalIdentity{};
            LARGE_INTEGER start{};
            if (!GetFileInformationByHandle(source.value, &finalIdentity) ||
                finalIdentity.nNumberOfLinks != 1 || !sameLocalName(source.value, file) ||
                !SetFilePointerEx(source.value, start, nullptr, FILE_BEGIN) || stop.stop_requested())
                return false;
            lease.handle_ = std::exchange(source.value, INVALID_HANDLE_VALUE);
            return true;
        }, true);
    if (!verified || stop.stop_requested()) return {};
#else
    (void)file; (void)size; (void)digest; (void)stop;
#endif
    return lease;
}

bool matchesRecordedZipBytes(const std::filesystem::path& file, std::int64_t expectedSize,
                             std::string_view expectedSha256, std::stop_token stop)
{
    return withVerifiedZipSourceForTrial(file, expectedSize, expectedSha256, stop, [] { return true; });
}

bool matchesUnaliasedMergeWorkFile(const std::filesystem::path& file, std::int64_t expectedSize,
                                  std::string_view expectedSha256, std::stop_token stop)
{
#ifdef _WIN32
    return visitRecordedZipBytes(file, expectedSize, expectedSha256, stop,
                                [](const void*, DWORD) { return true; }, [](File&) { return true; }, true);
#else
    (void)file; (void)expectedSize; (void)expectedSha256; (void)stop;
    return false;
#endif
}

bool withVerifiedZipSourceForTrial(const std::filesystem::path& file, std::int64_t expectedSize,
                                   std::string_view expectedSha256, std::stop_token stop,
                                   const std::function<bool()>& guarded)
{
#ifdef _WIN32
    return guarded && visitRecordedZipBytes(file, expectedSize, expectedSha256, stop,
                                             [](const void*, DWORD) { return true; }, [&](File&) { return guarded(); });
#else
    (void)file; (void)expectedSize; (void)expectedSha256; (void)stop; (void)guarded;
    return false;
#endif
}

bool copyRecordedZipForTrial(const std::filesystem::path& file, std::int64_t expectedSize,
                             std::string_view expectedSha256, const std::filesystem::path& ownedArchiveDirectory,
                             const std::filesystem::path& basename, std::stop_token stop)
{
#ifdef _WIN32
    if (stop.stop_requested() || !ownedArchiveDirectory.is_absolute() || basename.has_parent_path() ||
            basename.has_root_path() || basename.extension() != L".zip") return false;
    const auto filename = basename.native();
    if (filename.empty() || filename.size() > 240 || filename.find_first_of(L":/\\<>\"|?*") != filename.npos ||
            filename.find(static_cast<wchar_t>(0)) != filename.npos) return false;
    auto directory = ownedArchiveDirectory;
    directory.make_preferred();
    const File root{CreateFileW(directory.c_str(), FILE_READ_ATTRIBUTES | FILE_ADD_FILE, FILE_SHARE_READ | FILE_SHARE_WRITE,
        nullptr, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr)};
    BY_HANDLE_FILE_INFORMATION dir{};
    if (root.value == INVALID_HANDLE_VALUE || !sameLocalName(root.value, directory) ||
            !GetFileInformationByHandle(root.value, &dir) || (dir.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) ||
            !(dir.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) return false;
    const auto stageName = nextStageName();
    if (stageName.empty()) return false;
    const auto stagePath = directory / stageName;
    TrialFile stage{CreateFileW(stagePath.c_str(), GENERIC_WRITE | DELETE, FILE_SHARE_READ, nullptr, CREATE_NEW,
        FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN, nullptr)};
    if (stage.value == INVALID_HANDLE_VALUE || !sameLocalName(stage.value, stagePath)) return false;
    return visitRecordedZipBytes(file, expectedSize, expectedSha256, stop,
        [&](const void* block, DWORD count) {
            DWORD written = 0;
            return WriteFile(stage.value, block, count, &written, nullptr) && written == count;
        }, [&](File&) {
            if (stop.stop_requested() || !FlushFileBuffers(stage.value) ||
                    !sameLocalName(root.value, directory) || stop.stop_requested()) return false;
            stage.published = publishTrial(stage.value, root.value, filename);
            return stage.published;
        });
#else
    (void)file; (void)expectedSize; (void)expectedSha256; (void)ownedArchiveDirectory; (void)basename; (void)stop;
    return false;
#endif
}

}  // namespace workbox::prototype
