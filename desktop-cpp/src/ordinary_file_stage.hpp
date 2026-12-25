#pragma once

#include <array>
#include <cstdint>
#include <filesystem>
#include <functional>
#include <memory>
#include <optional>
#include <stop_token>
#include <string>

namespace workbox::prototype {

// Prepared proof for a caller-owned persistent intent. File IDs are only
// meaningful together with the volume serial; they may be reused after deletion.
// They do NOT establish permission or justify deletion after an ambiguous DB commit.
struct OrdinaryFileIdentity {
    std::uint64_t volumeSerial{};
    std::array<std::uint8_t, 16> fileId{};
    bool operator==(const OrdinaryFileIdentity&) const = default;
};
// Full source evidence captured before a human confirms the selection.
struct OrdinarySourceFingerprint {
    std::int64_t bytes{};
    std::string sha256;
    OrdinaryFileIdentity identity;
    std::int64_t mtimeNs{};
    OrdinaryFileIdentity directoryIdentity;
    bool operator==(const OrdinarySourceFingerprint&) const = default;
};

// Restrictive import backend, not an authorization decision or a DB transaction.
// The caller supplies an existing private project directory and a fresh check of
// its authenticated account/session, project, revision, editable round and path.
// The authorization/DB fence MUST remain held across publish. No inferred match,
// duplicate detection, database insertion, rollback journal or website operations.
struct OrdinaryStageRequest {
    std::filesystem::path source;
    std::filesystem::path directory;
    std::int64_t bytes{};
    std::string sha256;
    // Fresh, durable operation ID supplied by the coordinator, exactly 32 lower-hex.
    std::string operationId;
    std::optional<OrdinarySourceFingerprint> approvedSource;
    // Anonymous reviewed-file coordinator only, opaque SHA-256 of scope + match evidence.
    std::string reviewFenceKey;
};
using OrdinaryScopeCheck = std::function<bool(const OrdinaryStageRequest&)>;
enum class OrdinaryStageResult {
    ready, published, published_unverified, published_uncertain, retained_intent, cancelled, denied, unsupported_path_or_type, unsafe_source_or_directory,
    streams_unsupported, bad_evidence_or_read, staging_io, publish_conflict_or_io, no_stage
};

struct OrdinaryStageIntent {
    std::string operationId;
    std::filesystem::path sourcePath, stagedPath, finalPath;
    OrdinaryFileIdentity sourceIdentity, directoryIdentity, payloadIdentity;
    std::int64_t verifiedBytes{};
    std::string verifiedSha256;
    // Source last-write time is applied to the payload and verified on the same
    // held handle, before and after rename; Unix ns, actual NTFS resolution 100ns.
    std::int64_t mtimeNs{};
    bool operator==(const OrdinaryStageIntent&) const = default;
};

class OrdinaryFileStage {
public:
    OrdinaryFileStage() noexcept;
    ~OrdinaryFileStage();
    OrdinaryFileStage(OrdinaryFileStage&&) noexcept;
    OrdinaryFileStage& operator=(OrdinaryFileStage&&) = delete;
    OrdinaryFileStage(const OrdinaryFileStage&) = delete;
    OrdinaryFileStage& operator=(const OrdinaryFileStage&) = delete;

    // Local NTFS, non-ZIP regular files; no named streams, hard links, UNC,
    // reparse points, or alternate device namespaces. Never renames the original.
    // Unexpected ADS changes or unprovable identity may leave an orphan
    // at the operation-ID stage name. Never enumerate/delete these blindly.
    // A previous unpublished preparation may be abandoned; retained publication
    // or ambiguous rename MUST be explicitly released by the coordinator first.
    OrdinaryStageResult prepare(OrdinaryStageRequest, OrdinaryScopeCheck, std::stop_token = {});
    // Available after prepare; persist this, the operation ID and owner/round
    // before publication. A rename on this volume preserves payloadIdentity.
    std::optional<OrdinaryStageIntent> intent() const;
    // Single-use. Before-rename refusals abandon only our stage. Once renamed,
    // retain the source and exclusive destination leases until release/destruction.
    // published_uncertain means a false rename receipt with unprovable old
    // location. Keep both handles and intent, never delete it on uncertainty.
    // published_unverified means rename SUCCEEDED but its verification failed:
    // retain the intent and reconcile; NEVER retry/overwrite/unlink by pathname.
    // Neither published outcome means that any database state has committed.
    OrdinaryStageResult publish(std::stop_token = {});
    // Recheck while held, immediately before committing metadata. Also use after
    // long-running metadata work; no claim that default-stream sharing locks all ADS.
    // Caller still owns a private directory, scope fence and recovery policy.
    OrdinaryStageResult recheckPublishedIntent(const OrdinaryStageIntent&) const noexcept;
    bool matchesPublishedIntent(const OrdinaryStageIntent&) const noexcept;
    // Abandons only a confirmed own unpublished stage; otherwise closes its
    // retained payload WITHOUT deletion. The coordinator must retain the intent
    // when the final result of filesystem/DB publication is unknown.
    void release() noexcept;
private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};


// A read-only lease proving a newly dropped Word and an already registered
// ordinary file have exact bytes, with stable held identities and no observed
// ADS. Not an authorization or duplicate decision; caller must also compare
// prior durable target/directory identity, registered metadata and current scope.
// Existing payload is never renamed, overwritten or deleted by this class.
struct OrdinaryPairEvidence {
    std::filesystem::path sourcePath, targetPath;
    OrdinaryFileIdentity sourceIdentity, directoryIdentity, targetIdentity;
    std::int64_t verifiedBytes{};
    std::string verifiedSha256;
    std::int64_t sourceMtimeNs{}, targetMtimeNs{};
    bool operator==(const OrdinaryPairEvidence&) const = default;
};

class OrdinaryExistingPair {
public:
    OrdinaryExistingPair() noexcept;
    ~OrdinaryExistingPair();
    OrdinaryExistingPair(OrdinaryExistingPair&&) noexcept;
    OrdinaryExistingPair& operator=(OrdinaryExistingPair&&) = delete;
    OrdinaryExistingPair(const OrdinaryExistingPair&) = delete;
    OrdinaryExistingPair& operator=(const OrdinaryExistingPair&) = delete;
    OrdinaryStageResult retain(OrdinaryStageRequest, OrdinaryScopeCheck, std::stop_token = {});
    std::optional<OrdinaryPairEvidence> evidence() const;
    // Read-only identity/stream/mtime check on held default-stream handles.
    // Does not claim default-stream sharing excludes creation of named streams.
    bool matches(const OrdinaryPairEvidence&) const noexcept;
private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};


// Read-only discovery for a local ordinary Word. The hash is not permission:
// the durable coordinator will later open/verify exact bytes again under scope.

// A held, read-only ordinary Word lease for receipt payload verification.
// Fingerprint covers actual current bytes and both file and parent directory
// NTFS identities. Never writes/removes this file or assigns it to a project.
class VerifiedOrdinaryWord {
public:
    VerifiedOrdinaryWord() noexcept;
    ~VerifiedOrdinaryWord();
    VerifiedOrdinaryWord(VerifiedOrdinaryWord&&) noexcept;
    VerifiedOrdinaryWord& operator=(VerifiedOrdinaryWord&&) = delete;
    VerifiedOrdinaryWord(const VerifiedOrdinaryWord&) = delete;
    VerifiedOrdinaryWord& operator=(const VerifiedOrdinaryWord&) = delete;
    bool retain(std::filesystem::path,std::stop_token stop={});
    std::optional<OrdinarySourceFingerprint> fingerprint() const;
    bool matches(const OrdinarySourceFingerprint&) const noexcept;
private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

std::optional<OrdinarySourceFingerprint> fingerprintOrdinaryWord(
    std::filesystem::path file, std::stop_token stop = {});

// Narrow anonymous flat-directory preflight. Enumerate the *held* local NTFS
// directory, not a path traversal. Exactly one normal .docx, no other entries.
// This proves only current directory membership/identity, not file bytes or
// write authority. The ordinary file lease still validates the actual payload.
struct SingleFolderWord {
    std::filesystem::path path;
    OrdinaryFileIdentity directoryIdentity;
};
std::optional<SingleFolderWord> inspectSingleFolderWord(
    std::filesystem::path directory,std::stop_token stop={});

}  // namespace workbox::prototype
