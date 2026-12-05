#include "zip_source_integrity.hpp"

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <bcrypt.h>
#include <algorithm>
#include <array>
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
    return CompareStringOrdinal(normalized.data(), static_cast<int>(normalized.size()), expected.data(),
                                static_cast<int>(expected.size()), TRUE) == CSTR_EQUAL;
}

}  // namespace
#endif

bool matchesRecordedZipBytes(const std::filesystem::path& file, std::int64_t expectedSize,
                             std::string_view expectedSha256, std::stop_token stop)
{
#ifdef _WIN32
    if (stop.stop_requested() || expectedSize <= 0 || expectedSha256.size() != 64 ||
            !std::all_of(expectedSha256.begin(), expectedSha256.end(), [](char c) {
                return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
            })) return false;
    const File source{CreateFileW(file.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN, nullptr)};
    if (source.value == INVALID_HANDLE_VALUE || GetFileType(source.value) != FILE_TYPE_DISK ||
            !sameLocalName(source.value, file)) return false;
    BY_HANDLE_FILE_INFORMATION identity{};
    LARGE_INTEGER length{};
    if (!GetFileInformationByHandle(source.value, &identity) ||
            (identity.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY)) ||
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
        if (expectedSize - bytes < count || BCryptHashData(digest.value, block.data(), count, 0) < 0) return false;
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
    return true;
#else
    (void)file; (void)expectedSize; (void)expectedSha256; (void)stop;
    return false;
#endif
}

}  // namespace workbox::prototype
