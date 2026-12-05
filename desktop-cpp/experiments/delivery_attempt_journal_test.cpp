// Disposable proof of a durable, exact-match receipt journal; not wired to the product.
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <winsqlite/winsqlite3.h>
#else
#include <sqlite3.h>
#endif

#include <cstdint>
#include <filesystem>
#include <initializer_list>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string_view>

namespace {
struct Attempt {
    std::string_view request, scope, project, digest;
    std::int64_t round;
    bool operator==(const Attempt&) const = default;
};

class Journal {
    using Statement = std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)>;
    std::unique_ptr<sqlite3, decltype(&sqlite3_close)> db_{nullptr, sqlite3_close};

    void require(int rc) const {
        if (rc != SQLITE_OK) throw std::runtime_error("Attempt journal operation failed");
    }

    Statement prepare(const char* sql, const Attempt& key) const {
        sqlite3_stmt* raw = nullptr;
        const int status = sqlite3_prepare_v2(db_.get(), sql, -1, &raw, nullptr);
        Statement result(raw, sqlite3_finalize);
        require(status);
        int column = 0;
        for (const auto value : {key.request, key.scope, key.project, key.digest}) {
            require(sqlite3_bind_text(raw, ++column, value.data(), static_cast<int>(value.size()), SQLITE_TRANSIENT));
        }
        require(sqlite3_bind_int64(raw, ++column, key.round));
        return result;
    }

public:
    explicit Journal(const std::filesystem::path& path) {
        sqlite3* raw = nullptr;
#ifdef _WIN32
        const int status = sqlite3_open16(path.c_str(), &raw);
#else
        const int status = sqlite3_open_v2(path.c_str(), &raw, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE, nullptr);
#endif
        db_.reset(raw);
        require(status);
        require(sqlite3_busy_timeout(raw, 1500));
        require(sqlite3_exec(raw, R"(
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS attempt (
                request TEXT PRIMARY KEY, scope TEXT NOT NULL, project TEXT NOT NULL,
                digest TEXT NOT NULL, round INTEGER NOT NULL CHECK(round>0),
                event INTEGER CHECK(event>0), UNIQUE(scope,project,round), UNIQUE(scope,event)
            );
        )", nullptr, nullptr, nullptr));
    }

    void remember(const Attempt& key) {
        auto stmt = prepare("INSERT INTO attempt(request,scope,project,digest,round) VALUES(?,?,?,?,?)", key);
        if (sqlite3_step(stmt.get()) != SQLITE_DONE) throw std::runtime_error("Attempt is already reserved");
    }

    std::int64_t event(const Attempt& key) const {
        auto stmt = prepare("SELECT coalesce(event,0) FROM attempt WHERE request=? AND scope=? AND project=? AND digest=? AND round=?", key);
        const int status = sqlite3_step(stmt.get());
        if (status == SQLITE_DONE) return -1;
        if (status != SQLITE_ROW) throw std::runtime_error("Attempt journal read failed");
        return sqlite3_column_int64(stmt.get(), 0);
    }

    bool confirm(const Attempt& expected, const Attempt& trustedReceipt, std::int64_t confirmedEvent) {
        if (expected != trustedReceipt || confirmedEvent <= 0) return false;
        auto stmt = prepare(R"(UPDATE attempt SET event=?6
            WHERE request=?1 AND scope=?2 AND project=?3 AND digest=?4 AND round=?5
                  AND (event IS NULL OR event=?6))", expected);
        require(sqlite3_bind_int64(stmt.get(), 6, confirmedEvent));
        const int status = sqlite3_step(stmt.get());
        if (status != SQLITE_DONE) throw std::runtime_error("Attempt journal confirmation failed");
        return sqlite3_changes(db_.get()) == 1;
    }
};

void check(bool expression) {
    if (!expression) throw std::runtime_error("Round acceptance invariant failed");
}
}

int main(int argc, char** argv) {
    try {
        if (argc != 3) return 2;
        const auto path = std::filesystem::u8path(argv[1]);
        if (path.filename() != "anonymous-attempts.db") return 2;
        constexpr std::string_view sameDigest = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        const Attempt a{"request-A","workspace","project",sameDigest,1};
        const Attempt b{"request-B","workspace","project",sameDigest,2};
        const Attempt c{"request-C","workspace","other",sameDigest,1};
        Journal journal(path);
        if (std::string_view(argv[2]) == "before-restart") {
            journal.remember(a);
            check(journal.confirm(a,a,101));
            journal.remember(b);
            check(journal.event(b) == 0);
        } else if (std::string_view(argv[2]) == "after-restart") {
            check(journal.event(a) == 101 && journal.event(b) == 0);
            check(!journal.confirm(b,a,101));
            auto wrong = b;
            wrong.round = 1;
            check(!journal.confirm(b,wrong,101));
            wrong = b;
            wrong.scope = "different-workspace";
            check(!journal.confirm(b,wrong,102));
            journal.remember(c);
            check(journal.confirm(c,c,103) && journal.event(b) == 0);
            check(journal.confirm(b,b,102) && journal.confirm(b,b,102));
            check(!journal.confirm(b,b,105));
            check(journal.event(a) == 101 && journal.event(b) == 102 && journal.event(c) == 103);
        } else return 2;
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
