#define NOMINMAX
#include <windows.h>
#include "ordinary_file_stage.hpp"
#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <utility>

namespace fs = std::filesystem;
using workbox::prototype::OrdinaryFileStage;
using workbox::prototype::OrdinaryStageRequest;
using R = workbox::prototype::OrdinaryStageResult;

// All hooks are compiled only into this anonymous test target. The rename
// itself is real, using the same Windows no-replace primitive as the application.
static bool falseReceipt = false;
static std::stop_source* stopAtRename = nullptr;
static fs::path addStreamAtRename;
static bool hookStreamOK = false;

static bool addStream(const fs::path& path) noexcept {
    const HANDLE h = CreateFileW(path.c_str(), GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, CREATE_NEW,
        FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    DWORD written{};
    const bool good = WriteFile(h, "late", 4, &written, nullptr) && written == 4;
    CloseHandle(h);
    return good;
}

namespace workbox::prototype {
bool ordinaryStageTestFalseRenameReceipt() noexcept
{
    if (stopAtRename) stopAtRename->request_stop();
    if (!addStreamAtRename.empty()) hookStreamOK = addStream(addStreamAtRename);
    return std::exchange(falseReceipt, false);
}
} // namespace workbox::prototype
#define CHECK(x) do { if (!(x)) throw std::runtime_error(#x); } while (0)
static void put(const fs::path& f, const std::string& value) {
    std::ofstream out(f, std::ios::binary); out << value; out.close(); CHECK(out);
}
static std::string get(const fs::path& f) {
    std::ifstream in(f, std::ios::binary); CHECK(in);
    return std::string(std::istreambuf_iterator<char>(in), {});
}
static std::size_t countFiles(const fs::path& path) {
    return static_cast<std::size_t>(std::distance(fs::directory_iterator(path), fs::directory_iterator{}));
}

// Test runner supplies a NEW private anonymous directory and a junction; never remove
// ambient files or use a WorkBox database, profile or production workspace.
int main(int argc, char** argv) try {
    CHECK(argc == 2);
    // Test paths (including Unicode names) are created here from wide strings.
    CHECK(std::string(argv[1]) == "--anonymous-fixture");
    const auto root = fs::current_path();
    CHECK(countFiles(root) == 2 && fs::is_empty(root / L"real") &&
          (GetFileAttributesW((root / L"jump").c_str()) & FILE_ATTRIBUTE_REPARSE_POINT));
    const auto src = root / L"in", dst = root / L"out";
    CHECK(fs::create_directory(src)); CHECK(fs::create_directory(dst));
    const auto file = src / L"\u6750\u6599 (1).docx", final = dst / file.filename();
    put(file, "abc");
    constexpr char abc[] = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
    // Fixed known last-write time independent of wall clock and path stats.
    constexpr std::uint64_t writeTicks = 133444736001234567ULL;
    constexpr std::int64_t writeNs = 1700000000123456700LL;
    FILETIME known{static_cast<DWORD>(writeTicks), static_cast<DWORD>(writeTicks >> 32)};
    HANDLE timeHandle = CreateFileW(file.c_str(), FILE_WRITE_ATTRIBUTES, 7, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    CHECK(timeHandle != INVALID_HANDLE_VALUE);
    const auto timeOK = SetFileTime(timeHandle, nullptr, nullptr, &known);
    CloseHandle(timeHandle); CHECK(timeOK);
    const std::string testId = "0123456789abcdef0123456789abcdef";
    const auto expectedStage = dst / L"~$workbox-intake-0123456789abcdef0123456789abcdef.partial";
    OrdinaryStageRequest req{file, dst, 3, abc, testId};
    // Reuse the fixed test ID only for deliberately aborted preparations and
    // the orphan-collision fixture. Other publication scenarios use own IDs.
    bool allowed = true; int calls = 0;
    auto guard = [&](const OrdinaryStageRequest& r) {
        ++calls; return allowed && r.source == file && r.directory == dst;
    };
    auto yes = [](const OrdinaryStageRequest&) { return true; };
    OrdinaryFileStage stage;
    CHECK(!stage.intent() && stage.publish() == R::no_stage);
    CHECK(stage.prepare(req, {}) == R::denied && countFiles(dst) == 0);
    auto invalid = req; invalid.operationId = "../bad";
    CHECK(stage.prepare(invalid, guard) == R::unsupported_path_or_type && countFiles(dst) == 0);
    put(expectedStage, "unknown earlier operation");
    CHECK(stage.prepare(req, guard) == R::staging_io && get(expectedStage) == "unknown earlier operation");
    CHECK(fs::remove(expectedStage));
    invalid = req; invalid.sha256[2] = '0';
    CHECK(stage.prepare(invalid, guard) == R::bad_evidence_or_read && countFiles(dst) == 0);
    invalid = req; invalid.bytes = 4;
    CHECK(stage.prepare(invalid, guard) == R::bad_evidence_or_read && countFiles(dst) == 0);
    std::stop_source early; early.request_stop();
    CHECK(stage.prepare(req, guard, early.get_token()) == R::cancelled && countFiles(dst) == 0);
    CHECK(stage.prepare(req, guard) == R::ready && !fs::exists(final) && countFiles(dst) == 1);
    HANDLE writer = CreateFileW(file.c_str(), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    CHECK(writer == INVALID_HANDLE_VALUE && GetLastError() == ERROR_SHARING_VIOLATION);
    allowed = false;
    CHECK(stage.publish() == R::denied && countFiles(dst) == 0 && get(file) == "abc");
    allowed = true;
    for (int which = 0; which != 2; ++which) {
        std::stop_source cancel;
        CHECK(stage.prepare(req, guard, which ? std::stop_token{} : cancel.get_token()) == R::ready);
        cancel.request_stop();
        CHECK(stage.publish(which ? cancel.get_token() : std::stop_token{}) == R::cancelled && countFiles(dst) == 0);
    }
    { OrdinaryFileStage dropped; CHECK(dropped.prepare(req, guard) == R::ready); }
    CHECK(countFiles(dst) == 0);
    calls = 0;
    CHECK(stage.prepare(req, guard) == R::ready);
    const auto plan = stage.intent(); CHECK(plan && plan->finalPath == final && fs::exists(plan->stagedPath));
    CHECK(plan->verifiedBytes == 3 && plan->verifiedSha256 == abc && plan->payloadIdentity != plan->sourceIdentity);
    CHECK(plan->operationId == testId && plan->stagedPath == expectedStage && plan->mtimeNs == writeNs);
    CHECK(!stage.matchesPublishedIntent(*plan));
    OrdinaryFileStage moved(std::move(stage)); CHECK(stage.publish() == R::no_stage);
    CHECK(moved.publish() == R::published && calls == 2 && countFiles(dst) == 1);
    CHECK(moved.matchesPublishedIntent(*plan) && !fs::exists(plan->stagedPath));
    auto wrong = *plan; wrong.payloadIdentity.fileId[0] ^= 4;
    CHECK(!moved.matchesPublishedIntent(wrong)); wrong = *plan; ++wrong.verifiedBytes; CHECK(!moved.matchesPublishedIntent(wrong));
    CHECK(moved.publish() == R::retained_intent && moved.matchesPublishedIntent(*plan)); // duplicate call does not unlock
    CHECK(moved.prepare(req, guard) == R::retained_intent && moved.intent() == plan);
    CHECK(!DeleteFileW(final.c_str()) && GetLastError() == ERROR_SHARING_VIOLATION);
    moved.release(); CHECK(!moved.intent() && !moved.matchesPublishedIntent(*plan));
    CHECK(get(final) == "abc" && get(file) == "abc");
    HANDLE reread = CreateFileW(final.c_str(), FILE_READ_ATTRIBUTES, FILE_SHARE_READ, nullptr,
                                OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
    CHECK(reread != INVALID_HANDLE_VALUE); FILE_ID_INFO actual{};
    const bool idOK = GetFileInformationByHandleEx(reread, FileIdInfo, &actual, sizeof actual) != 0;
    FILETIME restored{}; const bool restoredTime = GetFileTime(reread, nullptr, nullptr, &restored) != 0;
    CloseHandle(reread);
    CHECK(restoredTime && restored.dwLowDateTime == known.dwLowDateTime && restored.dwHighDateTime == known.dwHighDateTime);
    CHECK(idOK && actual.VolumeSerialNumber == plan->payloadIdentity.volumeSerial &&
          std::equal(plan->payloadIdentity.fileId.begin(), plan->payloadIdentity.fileId.end(), actual.FileId.Identifier));
    CHECK(fs::remove(final));
    CHECK(stage.prepare(req, guard) == R::ready);
    put(final, "existing-sentinel"); // late competing publisher wins; never replaced
    CHECK(stage.publish() == R::publish_conflict_or_io && get(final) == "existing-sentinel" && countFiles(dst) == 1);
    // Real ADS creation after source is held: prepublication recheck rejects,
    // source and its late stream survive; our unmodified stage is removed.
    const auto lateSrc = src / L"late-source.docx"; put(lateSrc, "abc");
    OrdinaryStageRequest late{lateSrc, dst, 3, abc, "10000000000000000000000000000001"};
    CHECK(stage.prepare(late, yes) == R::ready);
    const auto latePlan = stage.intent(); CHECK(latePlan);
    auto lateSourceStream = fs::path(lateSrc.native() + L":injected");
    CHECK(addStream(lateSourceStream));
    CHECK(stage.publish() == R::streams_unsupported && get(lateSourceStream) == "late");
    CHECK(!fs::exists(latePlan->finalPath) && !fs::exists(latePlan->stagedPath));

    // Unknown ADS on the private stage must never be blindly deleted.
    const auto lateStageSrc = src / L"late-stage.docx"; put(lateStageSrc, "abc");
    late = {lateStageSrc, dst, 3, abc, "10000000000000000000000000000002"};
    CHECK(stage.prepare(late, yes) == R::ready);
    const auto orphan = stage.intent(); CHECK(orphan);
    const auto orphanStream = fs::path(orphan->stagedPath.native() + L":injected");
    CHECK(addStream(orphanStream));
    CHECK(stage.publish() == R::streams_unsupported && !fs::exists(orphan->finalPath));
    CHECK(fs::exists(orphan->stagedPath) && get(orphanStream) == "late" && get(orphan->stagedPath) == "abc");
    CHECK(stage.prepare(late, yes) == R::staging_io); // CREATE_NEW won't adopt the orphan
    CHECK(get(orphanStream) == "late");
    CHECK(fs::remove(orphan->stagedPath)); // only this explicit test's own fixture

    const auto ads = fs::path(file.native() + L":note");
    put(ads, "retain me");
    CHECK(stage.prepare(req, guard) == R::streams_unsupported && get(ads) == "retain me" && countFiles(dst) == 1);
    invalid = req; invalid.source = ads; CHECK(stage.prepare(invalid, yes) == R::unsupported_path_or_type);
    invalid.source = L"\\\\server.invalid\\share\\1.txt";
    CHECK(stage.prepare(invalid, yes) == R::unsupported_path_or_type);
    invalid.source = src / L"material.ZiP"; put(invalid.source, "abc");
    CHECK(stage.prepare(invalid, yes) == R::unsupported_path_or_type && countFiles(dst) == 1);
    const auto linkfile = src / L"linked.txt", link2 = src / L"alias.txt"; put(linkfile, "abc");
    fs::create_hard_link(linkfile,link2); invalid.source = linkfile;
    CHECK(stage.prepare(invalid, yes) == R::unsafe_source_or_directory && countFiles(dst) == 1);
    put(root / L"real" / L"j.txt", "abc"); invalid.source = root / L"jump" / L"j.txt";
    CHECK(stage.prepare(invalid, yes) == R::unsafe_source_or_directory && countFiles(dst) == 1);
    invalid.source = src / L"j-target.txt"; put(invalid.source, "abc"); invalid.directory = root / L"jump";
    CHECK(stage.prepare(invalid, yes) == R::unsafe_source_or_directory && countFiles(root / L"real") == 1);
    auto big = src / L"multiple-blocks.txt"; std::string contents(131079, 'x'); contents.back() = 'y'; put(big, contents);
    CHECK(stage.prepare({big, dst, static_cast<std::int64_t>(contents.size()), "00610a0b4cb421cb2e450fa1d71d7018708a7680e2cec2df02e1d6af8b2647ff", "10000000000000000000000000000003"}, yes) == R::ready);
    CHECK(stage.publish() == R::published); stage.release();
    CHECK(get(big) == contents && get(dst / big.filename()) == contents);
    auto blank = src / L"zero.txt"; put(blank, "");
    CHECK(stage.prepare({blank, dst, 0, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", "10000000000000000000000000000004"}, yes) == R::ready);
    CHECK(stage.publish() == R::published); stage.release(); CHECK(fs::file_size(dst / blank.filename()) == 0);

    // A successful rename can be accompanied by an apparently failed receipt.
    // Hook returns false after an actual real rename, not a fake file store.
    const auto uncertain = src / L"uncertain.docx"; put(uncertain, "abc");
    req = {uncertain, dst, 3, abc, "10000000000000000000000000000005"};
    CHECK(stage.prepare(req, yes) == R::ready);
    const auto uncertainPlan = stage.intent(); CHECK(uncertainPlan);
    falseReceipt = true;
    CHECK(stage.publish() == R::published_uncertain && stage.intent() == uncertainPlan);
    CHECK(fs::exists(uncertainPlan->finalPath) && !fs::exists(uncertainPlan->stagedPath));
    CHECK(stage.recheckPublishedIntent(*uncertainPlan) == R::published_uncertain);
    CHECK(stage.prepare(req, yes) == R::retained_intent && stage.publish() == R::retained_intent);
    stage.release(); CHECK(get(uncertainPlan->finalPath) == "abc");

    // Once rename is successful, even a cancel at that instant cannot undo it.
    const auto after = src / L"cancel-after.docx"; put(after, "abc");
    req = {after, dst, 3, abc, "10000000000000000000000000000006"};
    std::stop_source afterRename;
    CHECK(stage.prepare(req, yes) == R::ready);
    const auto afterPlan = stage.intent(); CHECK(afterPlan);
    stopAtRename = &afterRename;
    const auto cancelledTooLate = stage.publish(afterRename.get_token());
    stopAtRename = nullptr;
    CHECK(afterRename.stop_requested() && cancelledTooLate == R::published);
    CHECK(stage.recheckPublishedIntent(*afterPlan) == R::published);
    CHECK(stage.prepare(req, yes) == R::retained_intent);
    stage.release(); CHECK(get(afterPlan->finalPath) == "abc");

    // Inject a late ADS on the newly renamed payload; publication is now
    // unverified, not an ordinary retryable pre-rename error.
    const auto unverified = src / L"after-stream.docx"; put(unverified, "abc");
    req = {unverified, dst, 3, abc, "10000000000000000000000000000007"};
    CHECK(stage.prepare(req, yes) == R::ready);
    const auto unverifiedPlan = stage.intent(); CHECK(unverifiedPlan);
    addStreamAtRename = fs::path(unverifiedPlan->finalPath.native() + L":race");
    hookStreamOK = false;
    const auto unverifiedResult = stage.publish();
    CHECK(hookStreamOK && unverifiedResult == R::published_unverified);
    CHECK(stage.intent() == unverifiedPlan && stage.recheckPublishedIntent(*unverifiedPlan) == R::streams_unsupported);
    CHECK(stage.prepare(req, yes) == R::retained_intent);
    stage.release();
    CHECK(get(unverifiedPlan->finalPath) == "abc" && get(addStreamAtRename) == "late");
    addStreamAtRename.clear();

    // After verified publication, a second check in the transaction interval
    // catches changes to the ADS set; no default-stream lease guarantees this.
    const auto post = src / L"transaction-race.docx"; put(post, "abc");
    req = {post, dst, 3, abc, "10000000000000000000000000000008"};
    CHECK(stage.prepare(req, yes) == R::ready);
    const auto postPlan = stage.intent(); CHECK(postPlan);
    CHECK(stage.publish() == R::published);
    CHECK(addStream(fs::path(post.native() + L":transaction")));
    CHECK(stage.recheckPublishedIntent(*postPlan) == R::streams_unsupported);
    stage.release(); CHECK(get(postPlan->finalPath) == "abc");

    std::cout << "ordinary-file staging actual anonymous NTFS fixture passed\n";
    return 0;
} catch (const std::exception& ex) {
    std::cerr << ex.what() << '\n'; return 1;
}
