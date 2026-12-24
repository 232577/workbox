#pragma once

#include "ordinary_file_stage.hpp"
#include <cstdint>
#include <string>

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
struct DurableIntakeReceipt {
    DurableIntakeState state = DurableIntakeState::refused;
    std::int64_t workFileId{}, intakeEventId{};
    bool connectionMustClose{}; // rollback failed; caller discards this connection
};

// Requires an existing exclusively owned anonymous fixture DB, current
// connection in autocommit, FK ON, synchronous FULL/EXTRA, user_version=1. Provisioning is
// deliberately separate; this function never opens or migrates a user's DB.
// A pending result is NOT proof that there is no file or committed receipt.
// If connectionMustClose is true, the caller must discard its connection.
// Neither replayed_receipt nor committed authorizes delivery; replay only reads
// a prior committed DB receipt, not a new byte/ADS verification of its payload.
// The application must still implement authenticated scope/sole writer and
// recovery before enabling any equivalent production path.
DurableIntakeReceipt intakeAnonymousRegisteredWord(
    sqlite3*, const AnonymousIntakeChoice&, const OrdinaryStageRequest&, std::stop_token = {});

} // namespace workbox::prototype
