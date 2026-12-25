#pragma once

#include "ordinary_file_stage.hpp"
#include <cstdint>
#include <functional>
#include <string>
#include <span>
#include <vector>

struct sqlite3;

namespace workbox::prototype {

// Explicitly selected, already registered task. First-slice offline fixture
// validates a provisioned anonymous authority row, not a live website login.
// No name matching, automatic folder/project creation, remote writes or migration.
struct AnonymousIntakeChoice {
    std::int64_t projectId{};
    std::string account, task, title, revision;
    std::int64_t sessionGeneration{}, observationSerial{}, remoteRound{}, localRound{};
};

enum class DurableIntakeState { committed, replayed_receipt, refused, pending };
enum class IntakeReceiptKind { none, copied, duplicate };
struct DurableIntakeReceipt {
    DurableIntakeState state = DurableIntakeState::refused;
    std::int64_t workFileId{}, intakeEventId{};
    bool connectionMustClose{}; // rollback failed; caller discards this connection
    IntakeReceiptKind kind=IntakeReceiptKind::none; // actual copied or duplicate event, not inferred from op replay
};

// Requires an existing exclusively owned anonymous fixture DB, current
// connection in autocommit with no busy statements, FK ON, synchronous FULL/EXTRA, user_version=1. Provisioning is
// deliberately separate; this function never opens or migrates a user's DB.
// A pending result is NOT proof that there is no file or committed receipt.
// If connectionMustClose is true, the caller must discard its connection.
// Different opId + verified identical current payload logs a genuine duplicate
// event referencing the previous work_file_id; it never inserts another file.
// Neither replayed_receipt nor committed authorizes delivery; replay only reads
// a prior committed DB receipt, not a new byte/ADS verification of its payload.
// The application must still implement authenticated scope/sole writer and
// recovery before enabling any equivalent production path.
// Read-only callback on the exact caller-owned active SQLite transaction.
// A nonempty request.reviewFenceKey requires this callback; legacy explicitly
// selected fixture-only calls have neither. Never open another database here.
using AnonymousFileReviewCheck=std::function<bool(sqlite3*,const AnonymousIntakeChoice&,const OrdinaryStageRequest&)>;
DurableIntakeReceipt intakeAnonymousRegisteredWord(
    sqlite3*, const AnonymousIntakeChoice&, const OrdinaryStageRequest&, std::stop_token = {},
    const AnonymousFileReviewCheck& = {});

// Each already registered sibling has its own immutable copied anchor
// and actual held NTFS payload. A sibling is never inferred from a filename/hash.
struct RetainedOrdinaryMaterial {
    std::int64_t workFileId{};
    std::filesystem::path path;
    OrdinarySourceFingerprint proof;
    VerifiedOrdinaryWord held;
    bool matches() const noexcept { return held.matches(proof); }
};
bool retainedOrdinaryMaterialsMatch(std::span<const RetainedOrdinaryMaterial>) noexcept;

// Existing operation receipt only; no new reservation, stage, or duplicate
// event. Refused or pending means this caller cannot establish a receipt.
DurableIntakeReceipt lookupAnonymousRegisteredWord(
    sqlite3*,const AnonymousIntakeChoice&,const OrdinaryStageRequest&,
    const AnonymousFileReviewCheck& = {},const OrdinarySourceFingerprint* targetProof=nullptr,
    std::span<const RetainedOrdinaryMaterial> siblings={});

// Historical receipt metadata does not prove the existing material still
// has the registered identity/bytes. Query the original copied anchor,
// verify its actual held payload and every registered sibling without a SQLite
// transaction around hashing, then recheck exact receipt, scope, anchors and
// held metadata. A caller without sibling storage cannot acknowledge a multi-file
// receipt. No mutations.
std::optional<VerifiedOrdinaryWord> retainAnonymousWordReceiptPayload(
    sqlite3*,const AnonymousIntakeChoice&,const OrdinaryStageRequest&,
    const DurableIntakeReceipt&,std::stop_token={},std::vector<RetainedOrdinaryMaterial>* siblings=nullptr);

#ifdef WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE
// Exact receipt and original copied anchor of the very private snapshot
// that will be presented. Caller provides its captured original fixture
// path and held target proof. Only a private :memory: SQLite copy is accepted;
// no mutation, production writer admission or second file open.
bool verifyAnonymousWordReceiptSnapshot(sqlite3*,const std::filesystem::path& fixtureOrigin,
    const AnonymousIntakeChoice&,const OrdinaryStageRequest&,const DurableIntakeReceipt&,
    const OrdinarySourceFingerprint&,std::span<const RetainedOrdinaryMaterial> siblings={});
#endif

} // namespace workbox::prototype
