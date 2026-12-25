#include "zip_source_integrity.hpp"
#include "ordinary_file_stage.hpp"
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

template<class OnChunk>
bool digestHeldBytes(HANDLE handle, std::int64_t expectedSize,
                    std::stop_token stop, OnChunk onChunk,std::array<UCHAR,32>& actual)
{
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
        if (!ReadFile(handle, block.data(), static_cast<DWORD>(block.size()), &count, nullptr)) return false;
        if (!count) break;
        if (expectedSize - bytes < count || BCryptHashData(digest.value, block.data(), count, 0) < 0 ||
                !onChunk(block.data(), count)) return false;
        bytes += count;
    }
    if (stop.stop_requested() || bytes != expectedSize) return false;
    return BCryptFinishHash(digest.value, actual.data(), static_cast<ULONG>(actual.size()), 0) >= 0 &&
           !stop.stop_requested();
}

template<class OnChunk>
bool visitHeldBytes(HANDLE handle,std::int64_t expectedSize,std::string_view expectedSha256,
                    std::stop_token stop,OnChunk onChunk)
{
    std::array<UCHAR,32> actual{};
    if (expectedSha256.size()!=64 || !digestHeldBytes(handle,expectedSize,stop,onChunk,actual)) return false;
    constexpr std::string_view hex = "0123456789abcdef";
    for (std::size_t i = 0; i < actual.size(); ++i) {
        if (hex[actual[i] >> 4] != expectedSha256[i * 2] || hex[actual[i] & 15] != expectedSha256[i * 2 + 1])
            return false;
    }
    return !stop.stop_requested();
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

    return visitHeldBytes(source.value, expectedSize, expectedSha256, stop, onChunk) &&
           !stop.stop_requested() && onVerified(source);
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

#ifdef _WIN32

#ifdef WORKBOX_ORDINARY_STAGE_TEST
// Defined only by the anonymous test executable; never linked into production.
bool ordinaryStageTestFalseRenameReceipt() noexcept;
#endif
#ifdef WORKBOX_DURABLE_INTAKE_COPY_TEST
// Only the durable coordinator test target defines this symbol: exercise a
// second real SQLite connection during a real ordinary-file hash/copy chunk.
bool ordinaryStageTestCopyProgress() noexcept;
#endif
namespace {
using StageResult = OrdinaryStageResult;
using FsPath = std::filesystem::path;

bool acceptablePart(std::wstring_view name)
{
    if (name.empty() || name.size() > 255 || name.back() == L' ' || name.back() == L'.' ||
        name.find_first_of(L"<>:\"/\\|?*") != name.npos ||
        std::any_of(name.begin(), name.end(), [](wchar_t c) { return c < 32; })) return false;
    auto stem = std::wstring(name.substr(0, name.find(L'.')));
    while (!stem.empty() && stem.back() == L' ') stem.pop_back();
    for (auto& c : stem) if (c >= L'a' && c <= L'z') c -= L'a' - L'A';
    if (stem == L"CON" || stem == L"PRN" || stem == L"AUX" || stem == L"NUL" ||
        stem == L"CONIN$" || stem == L"CONOUT$") return false;
    return !(stem.size() == 4 && (stem.starts_with(L"COM") || stem.starts_with(L"LPT")) &&
             ((stem[3] >= L'0' && stem[3] <= L'9') || stem[3] == L'\u00b9' ||
              stem[3] == L'\u00b2' || stem[3] == L'\u00b3'));
}

bool localNtfsPath(const FsPath& p)
{
    auto const& s = p.native();
    if (s.size() < 3 || s.size() >= 32760 || s[1] != L':' || s[2] != L'\\' ||
        !((s[0] >= L'A' && s[0] <= L'Z') || (s[0] >= L'a' && s[0] <= L'z'))) return false;
    const auto root = p.root_path();
    wchar_t system[32]{};
    if (GetDriveTypeW(root.c_str()) != DRIVE_FIXED ||
        !GetVolumeInformationW(root.c_str(), nullptr, 0, nullptr, nullptr, nullptr, system, 32) ||
        CompareStringOrdinal(system, -1, L"NTFS", -1, TRUE) != CSTR_EQUAL) return false;
    for (const auto& part : p.relative_path()) if (!acceptablePart(part.native())) return false;
    return true;
}

// Hold each parent by its non-reparse handle without delete sharing. Never
// operate on an alternate path if protection of a component is unavailable.
using DirectoryChain = std::vector<std::unique_ptr<File>>;
bool pinDirectories(const FsPath& path, bool destination, DirectoryChain& pins)
{
    if (path.empty()) return false;
    FsPath current = path.root_path();
    auto pin = [&](bool last) {
        auto holder = std::make_unique<File>();
        holder->value = CreateFileW(current.c_str(), FILE_READ_ATTRIBUTES | (last && destination ? FILE_ADD_FILE : 0),
            FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
        BY_HANDLE_FILE_INFORMATION id{};
        if (holder->value == INVALID_HANDLE_VALUE || !GetFileInformationByHandle(holder->value, &id) ||
            !(id.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) || (id.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) ||
            !sameLocalName(holder->value, current)) return false;
        pins.push_back(std::move(holder));
        return true;
    };
    if (!pin(path == current)) return false;
    for (const auto& part : path.relative_path()) {
        current /= part;
        if (!pin(current == path)) return false;
    }
    return true;
}

// Fail closed on unsupported enumeration, additional streams (including
// Zone.Identifier), inconsistent size, or an uninspectable stream list.
bool onlyUnnamedStream(HANDLE handle, std::int64_t expected)
{
    alignas(FILE_STREAM_INFO) std::array<std::byte, 4096> data{};
    if (!GetFileInformationByHandleEx(handle, FileStreamInfo, data.data(), static_cast<DWORD>(data.size()))) return false;
    FILE_STREAM_INFO info{};
    std::memcpy(&info, data.data(), sizeof(info));
    constexpr std::wstring_view unnamed = L"::$DATA";
    return !info.NextEntryOffset && info.StreamSize.QuadPart == expected &&
           info.StreamNameLength == unnamed.size() * sizeof(wchar_t) &&
           std::memcmp(data.data() + offsetof(FILE_STREAM_INFO, StreamName), unnamed.data(), info.StreamNameLength) == 0;
}

bool ordinaryRegular(HANDLE file, const FsPath& path)
{
    BY_HANDLE_FILE_INFORMATION id{};
    return file != INVALID_HANDLE_VALUE && GetFileType(file) == FILE_TYPE_DISK && sameLocalName(file, path) &&
        GetFileInformationByHandle(file, &id) && id.nNumberOfLinks == 1 &&
        !(id.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT));
}

std::optional<OrdinaryFileIdentity> readIdentity(HANDLE handle)
{
    FILE_ID_INFO info{};
    if (!GetFileInformationByHandleEx(handle, FileIdInfo, &info, sizeof info)) return std::nullopt;
    OrdinaryFileIdentity id{};
    id.volumeSerial = info.VolumeSerialNumber;
    static_assert(sizeof(info.FileId.Identifier) == sizeof(id.fileId));
    std::copy_n(info.FileId.Identifier, id.fileId.size(), id.fileId.begin());
    if (!id.volumeSerial || std::all_of(id.fileId.begin(), id.fileId.end(), [](auto c){ return !c; }))
        return std::nullopt;
    return id;
}

bool validOperationId(std::string_view id)
{
    return id.size() == 32 && std::all_of(id.begin(), id.end(), [](char c) {
        return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
    }) && std::any_of(id.begin(), id.end(), [](char c) { return c != '0'; });
}

std::optional<std::int64_t> readMtimeNs(HANDLE handle, FILETIME* raw = nullptr)
{
    FILETIME ft{};
    if (!GetFileTime(handle, nullptr, nullptr, &ft)) return std::nullopt;
    constexpr std::uint64_t epoch = 116444736000000000ULL;
    constexpr std::uint64_t representable = 9223372036854775807ULL / 100;
    const std::uint64_t ticks = (static_cast<std::uint64_t>(ft.dwHighDateTime) << 32) | ft.dwLowDateTime;
    const auto distance = ticks >= epoch ? ticks - epoch : epoch - ticks;
    if (distance > representable) return std::nullopt;
    if (raw) *raw = ft;
    const auto ns = static_cast<std::int64_t>(distance * 100);
    return ticks >= epoch ? ns : -ns;
}

bool scopeAllows(const OrdinaryScopeCheck& check, const OrdinaryStageRequest& req)
{
    try { return check && check(req); } catch (...) { return false; }
}
} // namespace

struct OrdinaryFileStage::Impl {
    OrdinaryStageRequest request;
    OrdinaryScopeCheck check;
    std::stop_token preparationStop;
    DirectoryChain sourceParents, targetParents;
    File source{INVALID_HANDLE_VALUE};
    TrialFile stage{INVALID_HANDLE_VALUE};
    OrdinaryStageIntent evidence;
    enum class State { prepared, renamed, renameUncertain };
    State state = State::prepared;
    bool ownershipRecorded = false;

    bool stillOwnStage() const noexcept try {
        return ownershipRecorded && !targetParents.empty() &&
            sameLocalName(targetParents.back()->value, request.directory) &&
            readIdentity(targetParents.back()->value) == evidence.directoryIdentity &&
            ordinaryRegular(stage.value, evidence.stagedPath) &&
            readIdentity(stage.value) == evidence.payloadIdentity;
    } catch (...) { return false; }

    bool discardVerifiedStage() noexcept {
        LARGE_INTEGER actualSize{};
        if (!stillOwnStage() || !GetFileSizeEx(stage.value, &actualSize) ||
            !onlyUnnamedStream(stage.value, actualSize.QuadPart)) return false;
        FILE_DISPOSITION_INFO disposition{TRUE};
        return SetFileInformationByHandle(stage.value, FileDispositionInfo, &disposition, sizeof disposition) != 0;
    }

    ~Impl() {
        // For ordinary stages do not use the unconditional trial destructor
        // delete: only the original path and exact owned file ID allow removal.
        // Do not sweep orphans when identification or deletion is uncertain.
        if (state == State::prepared) (void)discardVerifiedStage();
        stage.published = true; // close only; no second deletion attempt
    }
};
#else
struct OrdinaryFileStage::Impl {};
#endif

OrdinaryFileStage::OrdinaryFileStage() noexcept = default;
OrdinaryFileStage::~OrdinaryFileStage() = default;
OrdinaryFileStage::OrdinaryFileStage(OrdinaryFileStage&&) noexcept = default;

OrdinaryStageResult OrdinaryFileStage::prepare(OrdinaryStageRequest req, OrdinaryScopeCheck check, std::stop_token stop)
{
#ifdef _WIN32
    if (impl_ && impl_->state != Impl::State::prepared) return StageResult::retained_intent;
    impl_.reset();
    if (stop.stop_requested()) return StageResult::cancelled;
    req.source.make_preferred(); req.directory.make_preferred();
    if (!scopeAllows(check, req)) return StageResult::denied;
    if (!localNtfsPath(req.source) || !localNtfsPath(req.directory) ||
        req.directory == req.directory.root_path() || !acceptablePart(req.source.filename().native()) ||
        req.source.filename().native().starts_with(L"~$") || !validOperationId(req.operationId) ||
        CompareStringOrdinal(req.source.extension().c_str(), -1, L".zip", -1, TRUE) == CSTR_EQUAL)
        return StageResult::unsupported_path_or_type;
    if (req.bytes < 0 || req.sha256.size() != 64 ||
        !std::all_of(req.sha256.begin(), req.sha256.end(), [](char c) {
            return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
        })) return StageResult::bad_evidence_or_read;
    auto p = std::make_unique<Impl>();
    p->request = req;
    if (!pinDirectories(req.source.parent_path(), false, p->sourceParents) ||
        !pinDirectories(req.directory, true, p->targetParents)) return StageResult::unsafe_source_or_directory;
    p->source.value = CreateFileW(req.source.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
    LARGE_INTEGER size{};
    if (!ordinaryRegular(p->source.value, req.source)) return StageResult::unsafe_source_or_directory;
    if (!GetFileSizeEx(p->source.value, &size) || size.QuadPart != req.bytes) return StageResult::bad_evidence_or_read;
    if (!onlyUnnamedStream(p->source.value, req.bytes)) return StageResult::streams_unsupported;
    FILETIME originalWriteTime{};
    const auto mtimeNs = readMtimeNs(p->source.value, &originalWriteTime);
    const auto sourceId = readIdentity(p->source.value);
    const auto directoryId = readIdentity(p->targetParents.back()->value);
    if (!mtimeNs || !sourceId || !directoryId) return StageResult::unsafe_source_or_directory;
    if (req.approvedSource) {
        const auto sourceDirectory=readIdentity(p->sourceParents.back()->value);
        if(!sourceDirectory || *req.approvedSource!=OrdinarySourceFingerprint{
                req.bytes,req.sha256,*sourceId,*mtimeNs,*sourceDirectory})
            return StageResult::bad_evidence_or_read;
    }

    const auto stageName = L"~$workbox-intake-" +
        std::wstring(req.operationId.begin(), req.operationId.end()) + L".partial";
    const auto stagePath = req.directory / stageName;
    p->stage.value = CreateFileW(stagePath.c_str(), GENERIC_READ | GENERIC_WRITE | DELETE, 0, nullptr,
        CREATE_NEW, FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
    if (!ordinaryRegular(p->stage.value, stagePath)) return StageResult::staging_io;
    const auto payloadId = readIdentity(p->stage.value);
    if (!payloadId || payloadId->volumeSerial != directoryId->volumeSerial || sourceId == payloadId)
        return StageResult::unsafe_source_or_directory;
    p->evidence = {req.operationId, req.source, stagePath, req.directory / req.source.filename(),
                   *sourceId, *directoryId, *payloadId, req.bytes, req.sha256, *mtimeNs};
    p->ownershipRecorded = true;
    bool writeFailed = false;
    if (!visitHeldBytes(p->source.value, req.bytes, req.sha256, stop, [&](const void* block, DWORD count) {
#ifdef WORKBOX_DURABLE_INTAKE_COPY_TEST
        if (!ordinaryStageTestCopyProgress()) return false;
#endif
        DWORD written{};
        writeFailed = !WriteFile(p->stage.value, block, count, &written, nullptr) || written != count;
        return !writeFailed;
    })) return stop.stop_requested() ? StageResult::cancelled :
               (writeFailed ? StageResult::staging_io : StageResult::bad_evidence_or_read);
    LARGE_INTEGER zero{};
    if (!FlushFileBuffers(p->stage.value) || !SetFilePointerEx(p->stage.value, zero, nullptr, FILE_BEGIN) ||
        !visitHeldBytes(p->stage.value, req.bytes, req.sha256, stop, [](const void*, DWORD) {return true;}))
        return stop.stop_requested() ? StageResult::cancelled : StageResult::staging_io;
    if (!onlyUnnamedStream(p->source.value, req.bytes) || !onlyUnnamedStream(p->stage.value, req.bytes))
        return StageResult::streams_unsupported;
    if (!SetFileTime(p->stage.value, nullptr, nullptr, &originalWriteTime) ||
        !FlushFileBuffers(p->stage.value) || readMtimeNs(p->stage.value) != *mtimeNs ||
        readMtimeNs(p->source.value) != *mtimeNs) return StageResult::staging_io;
    if (stop.stop_requested()) return StageResult::cancelled;
    if (!p->stillOwnStage()) return StageResult::unsafe_source_or_directory;
    p->check = std::move(check); p->preparationStop = stop;
    impl_ = std::move(p);
    return StageResult::ready;
#else
    (void)req; (void)check; (void)stop;
    return OrdinaryStageResult::unsupported_path_or_type;
#endif
}

OrdinaryStageResult OrdinaryFileStage::publish(std::stop_token stop)
{
#ifdef _WIN32
    if (impl_ && impl_->state != Impl::State::prepared) return StageResult::retained_intent;
    auto p = std::move(impl_); // pre-rename failure destroys only the held stage
    if (!p) return StageResult::no_stage;
    const auto& req = p->request;
    auto cancelled = [&] { return stop.stop_requested() || p->preparationStop.stop_requested(); };
    if (cancelled()) return StageResult::cancelled;
    if (!scopeAllows(p->check, req)) return StageResult::denied;
    const auto dir = p->targetParents.back()->value;
    if (!ordinaryRegular(p->source.value, req.source) || !p->stillOwnStage() ||
        readIdentity(p->source.value) != p->evidence.sourceIdentity) return StageResult::unsafe_source_or_directory;
    if (!onlyUnnamedStream(p->source.value, req.bytes) || !onlyUnnamedStream(p->stage.value, req.bytes))
        return StageResult::streams_unsupported;
    if (readMtimeNs(p->source.value) != p->evidence.mtimeNs ||
        readMtimeNs(p->stage.value) != p->evidence.mtimeNs) return StageResult::staging_io;
    if (cancelled()) return StageResult::cancelled;
    // Treat every rename attempt as potentially effective until proved otherwise.
    p->state = Impl::State::renameUncertain;
    bool renamed = false;
    try { renamed = publishTrial(p->stage.value, dir, req.source.filename().native()); }
    catch (...) {} // cannot safely infer from an exception where the file is now
#ifdef WORKBOX_ORDINARY_STAGE_TEST
    if (renamed && ordinaryStageTestFalseRenameReceipt()) renamed = false;
#endif
    if (!renamed) {
        if (p->discardVerifiedStage()) return StageResult::publish_conflict_or_io;
        impl_ = std::move(p);
        return StageResult::published_uncertain;
    }
    p->state = Impl::State::renamed; // successful rename is the cancellation boundary
    impl_ = std::move(p);
    return matchesPublishedIntent(impl_->evidence) ? StageResult::published : StageResult::published_unverified;
#else
    (void)stop;
    return OrdinaryStageResult::no_stage;
#endif
}

std::optional<OrdinaryStageIntent> OrdinaryFileStage::intent() const
{
#ifdef _WIN32
    if (impl_) return impl_->evidence;
#endif
    return std::nullopt;
}

OrdinaryStageResult OrdinaryFileStage::recheckPublishedIntent(const OrdinaryStageIntent& expected) const noexcept try
{
#ifdef _WIN32
    if (!impl_ || impl_->state == Impl::State::prepared) return StageResult::no_stage;
    if (impl_->state == Impl::State::renameUncertain) return StageResult::published_uncertain;
    if (!(expected == impl_->evidence)) return StageResult::bad_evidence_or_read;
    const auto target = impl_->stage.value;
    const auto source = impl_->source.value;
    if (!sameLocalName(impl_->targetParents.back()->value, impl_->request.directory) ||
        readIdentity(impl_->targetParents.back()->value) != expected.directoryIdentity ||
        !ordinaryRegular(target, expected.finalPath) || readIdentity(target) != expected.payloadIdentity ||
        !ordinaryRegular(source, expected.sourcePath) || readIdentity(source) != expected.sourceIdentity)
        return StageResult::unsafe_source_or_directory;
    if (!onlyUnnamedStream(source, expected.verifiedBytes) || !onlyUnnamedStream(target, expected.verifiedBytes))
        return StageResult::streams_unsupported;
    return readMtimeNs(source) == expected.mtimeNs && readMtimeNs(target) == expected.mtimeNs
           ? StageResult::published : StageResult::bad_evidence_or_read;
#else
    (void)expected;
    return OrdinaryStageResult::no_stage;
#endif
} catch (...) { return OrdinaryStageResult::bad_evidence_or_read; }

bool OrdinaryFileStage::matchesPublishedIntent(const OrdinaryStageIntent& expected) const noexcept
{
    return recheckPublishedIntent(expected) == OrdinaryStageResult::published;
}

void OrdinaryFileStage::release() noexcept { impl_.reset(); }


#ifdef _WIN32
struct OrdinaryExistingPair::Impl {
    DirectoryChain sourceParents,targetParents;
    File source{INVALID_HANDLE_VALUE},target{INVALID_HANDLE_VALUE};
    OrdinaryPairEvidence proof;
};
#else
struct OrdinaryExistingPair::Impl {};
#endif

OrdinaryExistingPair::OrdinaryExistingPair() noexcept = default;
OrdinaryExistingPair::~OrdinaryExistingPair() = default;
OrdinaryExistingPair::OrdinaryExistingPair(OrdinaryExistingPair&&) noexcept = default;

OrdinaryStageResult OrdinaryExistingPair::retain(OrdinaryStageRequest r, OrdinaryScopeCheck check, std::stop_token stop)
{
    impl_.reset();
#ifdef _WIN32
    if (stop.stop_requested()) return StageResult::cancelled;
    r.source.make_preferred(); r.directory.make_preferred();
    if (!scopeAllows(check,r)) return StageResult::denied;
    if (!localNtfsPath(r.source) || !localNtfsPath(r.directory) || r.directory==r.directory.root_path() ||
        !acceptablePart(r.source.filename().native()) || r.source.filename().native().starts_with(L"~$") ||
        !validOperationId(r.operationId) ||
        CompareStringOrdinal(r.source.extension().c_str(),-1,L".zip",-1,TRUE)==CSTR_EQUAL)
        return StageResult::unsupported_path_or_type;
    if (r.bytes<=0 || r.sha256.size()!=64 ||
        !std::all_of(r.sha256.begin(),r.sha256.end(),[](char c){ return (c>='0'&&c<='9')||(c>='a'&&c<='f'); }))
        return StageResult::bad_evidence_or_read;
    const auto targetPath=r.directory/r.source.filename();
    auto p=std::make_unique<Impl>();
    if (!pinDirectories(r.source.parent_path(),false,p->sourceParents) ||
        !pinDirectories(r.directory,false,p->targetParents)) return StageResult::unsafe_source_or_directory;
    const auto open=[](const FsPath& path) {
        return CreateFileW(path.c_str(),GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,
                           FILE_FLAG_OPEN_REPARSE_POINT|FILE_FLAG_SEQUENTIAL_SCAN,nullptr);
    };
    p->source.value=open(r.source);
    p->target.value=open(targetPath);
    const auto src=p->source.value,dst=p->target.value,dir=p->targetParents.back()->value;
    if (!ordinaryRegular(src,r.source) || !ordinaryRegular(dst,targetPath)) return StageResult::unsafe_source_or_directory;
    const auto srcId=readIdentity(src),dstId=readIdentity(dst),dirId=readIdentity(dir);
    const auto srcTime=readMtimeNs(src),dstTime=readMtimeNs(dst);
    if (!srcId||!dstId||!dirId||srcId==dstId||dstId->volumeSerial!=dirId->volumeSerial||!srcTime||!dstTime)
        return StageResult::unsafe_source_or_directory;
    if (r.approvedSource) {
        const auto sourceDirectory=readIdentity(p->sourceParents.back()->value);
        if(!sourceDirectory || *r.approvedSource!=OrdinarySourceFingerprint{
                r.bytes,r.sha256,*srcId,*srcTime,*sourceDirectory})
            return StageResult::bad_evidence_or_read;
    }
    LARGE_INTEGER srcSize{},dstSize{};
    if (!GetFileSizeEx(src,&srcSize)||!GetFileSizeEx(dst,&dstSize)||
        srcSize.QuadPart!=r.bytes||dstSize.QuadPart!=r.bytes) return StageResult::bad_evidence_or_read;
    if (!onlyUnnamedStream(src,r.bytes)||!onlyUnnamedStream(dst,r.bytes)) return StageResult::streams_unsupported;
    auto consume=[](const void*,DWORD) {
#ifdef WORKBOX_DURABLE_INTAKE_COPY_TEST
        if (!ordinaryStageTestCopyProgress()) return false;
#endif
        return true;
    };
    if (!visitHeldBytes(src,r.bytes,r.sha256,stop,consume) ||
        !visitHeldBytes(dst,r.bytes,r.sha256,stop,consume))
        return stop.stop_requested()?StageResult::cancelled:StageResult::bad_evidence_or_read;
    p->proof={r.source,targetPath,*srcId,*dirId,*dstId,r.bytes,r.sha256,*srcTime,*dstTime};
    impl_=std::move(p);
    if (!matches(impl_->proof) || stop.stop_requested()) {
        impl_.reset();
        return stop.stop_requested()?StageResult::cancelled:StageResult::bad_evidence_or_read;
    }
    return StageResult::ready;
#else
    (void)r; (void)check; (void)stop;
    return OrdinaryStageResult::unsupported_path_or_type;
#endif
}

std::optional<OrdinaryPairEvidence> OrdinaryExistingPair::evidence() const
{
#ifdef _WIN32
    if (impl_) return impl_->proof;
#endif
    return std::nullopt;
}

bool OrdinaryExistingPair::matches(const OrdinaryPairEvidence& expected) const noexcept try
{
#ifdef _WIN32
    if (!impl_ || !(impl_->proof==expected)) return false;
    const auto src=impl_->source.value,dst=impl_->target.value,dir=impl_->targetParents.back()->value;
    return ordinaryRegular(src,expected.sourcePath) && ordinaryRegular(dst,expected.targetPath) &&
        sameLocalName(dir,expected.targetPath.parent_path()) &&
        readIdentity(src)==expected.sourceIdentity && readIdentity(dst)==expected.targetIdentity &&
        readIdentity(dir)==expected.directoryIdentity &&
        onlyUnnamedStream(src,expected.verifiedBytes) && onlyUnnamedStream(dst,expected.verifiedBytes) &&
        readMtimeNs(src)==expected.sourceMtimeNs && readMtimeNs(dst)==expected.targetMtimeNs;
#else
    (void)expected;
    return false;
#endif
} catch (...) { return false; }



#ifdef _WIN32
struct VerifiedOrdinaryWord::Impl {
    DirectoryChain parents;
    File file{INVALID_HANDLE_VALUE};
    FsPath path;
    OrdinarySourceFingerprint proof;
};
#else
struct VerifiedOrdinaryWord::Impl {};
#endif
VerifiedOrdinaryWord::VerifiedOrdinaryWord() noexcept=default;
VerifiedOrdinaryWord::~VerifiedOrdinaryWord()=default;
VerifiedOrdinaryWord::VerifiedOrdinaryWord(VerifiedOrdinaryWord&&) noexcept=default;
bool VerifiedOrdinaryWord::retain(std::filesystem::path path,std::stop_token stop)
{
    impl_.reset();
#ifdef _WIN32
    path.make_preferred();
    if (stop.stop_requested() || !localNtfsPath(path) || !acceptablePart(path.filename().native()) ||
        path.filename().native().starts_with(L"~$") ||
        CompareStringOrdinal(path.extension().c_str(),-1,L".docx",-1,TRUE)!=CSTR_EQUAL) return false;
    auto p=std::make_unique<Impl>();
    if (!pinDirectories(path.parent_path(),false,p->parents)) return false;
    p->file.value=CreateFileW(path.c_str(),GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT|FILE_FLAG_SEQUENTIAL_SCAN,nullptr);
    const auto source=p->file.value;
    if (!ordinaryRegular(source,path)) return false;
    const auto id=readIdentity(source),parent=readIdentity(p->parents.back()->value);
    const auto time=readMtimeNs(source);
    LARGE_INTEGER length{};
    if (!id || !parent || id->volumeSerial!=parent->volumeSerial || !time ||
        !GetFileSizeEx(source,&length) || length.QuadPart<=0 ||
        !onlyUnnamedStream(source,length.QuadPart)) return false;
    std::array<UCHAR,32> digest{};
    if (!digestHeldBytes(source,length.QuadPart,stop,[](const void*,DWORD){return true;},digest))return false;
    constexpr std::string_view hex="0123456789abcdef";
    std::string sha;sha.reserve(64);
    for(auto byte:digest){sha+=hex[byte>>4];sha+=hex[byte&15];}
    p->path=std::move(path);
    p->proof={length.QuadPart,std::move(sha),*id,*time,*parent};
    impl_=std::move(p);
    if(!matches(impl_->proof)||stop.stop_requested()){impl_.reset();return false;}
    return true;
#else
    (void)path;(void)stop;return false;
#endif
}
std::optional<OrdinarySourceFingerprint> VerifiedOrdinaryWord::fingerprint() const
{
#ifdef _WIN32
    if(impl_)return impl_->proof;
#endif
    return std::nullopt;
}
bool VerifiedOrdinaryWord::matches(const OrdinarySourceFingerprint& proof) const noexcept try
{
#ifdef _WIN32
    if(!impl_ || !(impl_->proof==proof))return false;
    const auto file=impl_->file.value,parent=impl_->parents.back()->value;
    return ordinaryRegular(file,impl_->path) &&
        readIdentity(file)==proof.identity && readMtimeNs(file)==proof.mtimeNs &&
        sameLocalName(parent,impl_->path.parent_path()) && readIdentity(parent)==proof.directoryIdentity &&
        onlyUnnamedStream(file,proof.bytes);
#else
    (void)proof;return false;
#endif
}catch(...){return false;}

std::optional<OrdinarySourceFingerprint> fingerprintOrdinaryWord(
    std::filesystem::path path,std::stop_token stop)
{
    VerifiedOrdinaryWord lease;
    return lease.retain(std::move(path),stop)?lease.fingerprint():std::nullopt;
}

std::optional<SingleFolderWord> inspectSingleFolderWord(
    std::filesystem::path directory,std::stop_token stop) try
{
#ifdef _WIN32
    directory.make_preferred();
    if(stop.stop_requested()||!localNtfsPath(directory)||!acceptablePart(directory.filename().native()))
        return std::nullopt;
    DirectoryChain parents;
    if(!pinDirectories(directory,false,parents))return std::nullopt;
    const File held{CreateFileW(directory.c_str(),FILE_LIST_DIRECTORY|FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ|FILE_SHARE_WRITE,nullptr,OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS|FILE_FLAG_OPEN_REPARSE_POINT,nullptr)};
    BY_HANDLE_FILE_INFORMATION meta{};
    if(held.value==INVALID_HANDLE_VALUE||!GetFileInformationByHandle(held.value,&meta)||
       !(meta.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)||(meta.dwFileAttributes&FILE_ATTRIBUTE_REPARSE_POINT)||
       !sameLocalName(held.value,directory))return std::nullopt;
    const auto identity=readIdentity(held.value);
    if(!identity||identity!=readIdentity(parents.back()->value))return std::nullopt;

    // At most two conventional dot entries and one member. Handle-based NTFS
    // enumeration never descends through a member or a reparse point. Bounded
    // requests/records even on an unexpectedly huge or changing directory.
    alignas(FILE_ID_BOTH_DIR_INFO) std::array<std::byte,4096> buffer{};
    constexpr auto prefix=offsetof(FILE_ID_BOTH_DIR_INFO,FileName);
    std::optional<std::filesystem::path> found;
    unsigned records=0;
    for(unsigned page=0;page<4&&!stop.stop_requested();++page){
        if(!GetFileInformationByHandleEx(held.value,page==0?FileIdBothDirectoryRestartInfo:FileIdBothDirectoryInfo,
                                        buffer.data(),static_cast<DWORD>(buffer.size()))){
            if(GetLastError()!=ERROR_NO_MORE_FILES||!found||stop.stop_requested()||
               !sameLocalName(held.value,directory)||readIdentity(held.value)!=identity)return std::nullopt;
            return SingleFolderWord{*found,*identity};
        }
        std::size_t offset=0;
        for(;;){
            if(stop.stop_requested()||++records>3||offset>buffer.size()-prefix)return std::nullopt;
            FILE_ID_BOTH_DIR_INFO entry{};
            std::memcpy(&entry,buffer.data()+offset,prefix);
            const auto size=static_cast<std::size_t>(entry.FileNameLength);
            if(!size||size%sizeof(wchar_t)||size>255*sizeof(wchar_t)||
               size>buffer.size()-offset-prefix)return std::nullopt;
            std::wstring name(size/sizeof(wchar_t),L'\0');
            std::memcpy(name.data(),buffer.data()+offset+prefix,size);
            if(name!=L"."&&name!=L".."){
                if(found||!acceptablePart(name)||name.starts_with(L"~$")||
                   (entry.FileAttributes&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT|FILE_ATTRIBUTE_DEVICE))||
                   entry.EndOfFile.QuadPart<=0||entry.EndOfFile.QuadPart>20LL*1024*1024*1024)return std::nullopt;
                const std::filesystem::path leaf(name);
                if(CompareStringOrdinal(leaf.extension().c_str(),-1,L".docx",-1,TRUE)!=CSTR_EQUAL)
                    return std::nullopt;
                found=directory/leaf;
            }
            const auto next=static_cast<std::size_t>(entry.NextEntryOffset);
            if(!next)break;
            if(next<prefix+size||next%8||next>=buffer.size()-offset)return std::nullopt;
            offset+=next;
        }
    }
#else
    (void)directory;(void)stop;
#endif
    return std::nullopt;
} catch(...) {return std::nullopt;}

}  // namespace workbox::prototype
