// Test only: invoked by run_project_intake_round_storage_class.py in a fresh,
// private cwd with a disposable official-schema fixture. No arbitrary DB path.
#include "project_store.hpp"
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <winsqlite/winsqlite3.h>
#else
#include <sqlite3.h>
#endif
#include <array>
#include <charconv>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {
namespace fs = std::filesystem;
using namespace workbox::prototype;
using namespace std::literals;
constexpr auto account = "anonymous-owner"sv;
constexpr auto title = "匿名C++绑定系统"sv;
constexpr auto otherTitle = "匿名C++第二绑定系统"sv;
constexpr auto revision = "anonymous-revision"sv;
constexpr auto otherRevision = "anonymous-revision-2"sv;
void need(bool predicate, const char* reason) {
    if (!predicate) throw std::runtime_error(reason);
}
void plain(const fs::path& p, bool directory) {
    need(fs::symlink_status(p).type() == (directory ? fs::file_type::directory : fs::file_type::regular),
         "fixture path is not plain");
#ifdef _WIN32
    const auto attributes = GetFileAttributesW(p.c_str());
    need(attributes != INVALID_FILE_ATTRIBUTES && !(attributes & FILE_ATTRIBUTE_REPARSE_POINT),
         "fixture reparse point refused");
#endif
    if (!directory) need(fs::hard_link_count(p) == 1, "fixture hard link refused");
}
void closedFixture(const fs::path& db) {
    plain(db, false);
    for (const auto* suffix : {"-wal", "-shm", "-journal"}) {
        auto side = db;
        side += suffix;
        need(fs::symlink_status(side).type() == fs::file_type::not_found, "fixture sidecar exists");
    }
    std::ifstream file(db, std::ios::binary);
    std::array<char, 20> header{};
    need(static_cast<bool>(file.read(header.data(), header.size())) &&
         std::string_view(header.data(), 16) == std::string_view("SQLite format 3\0", 16) &&
         header[18] == 1 && header[19] == 1, "fixture not a closed rollback database");
}
using Database = std::unique_ptr<sqlite3, decltype(&sqlite3_close)>;
Database openFixture(const fs::path& path, int mode) {
    sqlite3* raw = nullptr;
    const auto utf8 = path.u8string();
    const int rc = sqlite3_open_v2(reinterpret_cast<const char*>(utf8.c_str()), &raw,
                                   mode | SQLITE_OPEN_PRIVATECACHE, nullptr);
    Database db(raw, sqlite3_close);
    need(rc == SQLITE_OK, "fixture SQLite open failed");
    return db;
}
void marker(sqlite3* db, fs::path root) {
    sqlite3_stmt* raw = nullptr;
    int rc = sqlite3_prepare_v2(db, "SELECT root FROM wb_cpp_intake_fixture_scope "
        "WHERE singleton=1 AND kind='anonymous-copy-redrop-v2' AND account='anonymous-owner' "
        "AND generation=1 AND serial=1 AND complete=1", -1, &raw, nullptr);
    std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)> statement(raw, sqlite3_finalize);
    need(rc == SQLITE_OK && sqlite3_step(raw) == SQLITE_ROW &&
         sqlite3_column_type(raw, 0) == SQLITE_TEXT, "fixture marker refused");
    const auto text = reinterpret_cast<const char*>(sqlite3_column_text(raw, 0));
    need(text != nullptr, "fixture marker empty");
    auto recorded = fs::u8path(std::string_view(text, static_cast<std::size_t>(sqlite3_column_bytes(raw, 0))));
    recorded.make_preferred();
    root.make_preferred();
    need(recorded == root && sqlite3_step(raw) == SQLITE_DONE, "fixture marker root mismatch");
}
std::int64_t integer(std::string_view value) {
    std::int64_t result{};
    const auto parsed = std::from_chars(value.data(), value.data()+value.size(), result);
    need(parsed.ec == std::errc{} && parsed.ptr == value.data()+value.size() && result > 0,
         "invalid frozen positive round");
    return result;
}
struct Packet {
    std::vector<std::string_view> tasks{"401"};
    std::vector<CopiedSiteTaskIdentity> observed{{account,"401",title,revision}};
    std::vector<IntakeReviewBinding> bindings;
    Packet(std::int64_t local, std::int64_t remote, bool multi,
           std::int64_t otherLocal, std::int64_t otherRemote) {
        bindings.push_back({{101,local},std::string(account),"401",std::string(title),std::string(revision),remote});
        if (multi) {
            tasks.push_back("402");
            observed.push_back({account,"402",otherTitle,otherRevision});
            bindings.push_back({{102,otherLocal},std::string(account),"402",std::string(otherTitle),
                                std::string(otherRevision),otherRemote});
        }
    }
};
std::string format(const std::optional<IntakeReviewProjection>& result) {
    if (!result) return "nullopt";
    std::string out="visible=";
    for (auto id : result->visible) {
        need(id.projectId==101, "foreign or unselected project exposed");
        out+=std::to_string(id.projectId)+":"+std::to_string(id.localReworkRound)+",";
    }
    out+=";bindings=";
    for (const auto& b : result->bindings) {
        need(b.id.projectId==101 && b.account==account && b.task=="401" &&
             b.title==title && b.revision==revision, "binding identity escaped fixture scope");
        out+=std::to_string(b.id.projectId)+":"+std::to_string(b.id.localReworkRound)+":"+
             std::to_string(b.remoteRound)+",";
    }
    out+=";disamb="+std::to_string(result->needsDisambiguation)+";ordinal="+
         std::to_string(result->ordinalNeedsProof)+";aliases="+std::to_string(result->ordinalAliases.size());
    return out;
}
}
int main(int argc, char** argv) try {
    need(argc==6, "expected only frozen anonymous round descriptor");
    const std::string_view multi=argv[3];
    need(multi=="0" || multi=="1", "invalid frozen packet shape");
    Packet packet(integer(argv[1]),integer(argv[2]),multi=="1",integer(argv[4]),integer(argv[5]));
    const auto root=fs::current_path();
    plain(root,true);
    plain(root.parent_path(),true);
    need(root.filename().string().starts_with("cpp-intake-fixture-") &&
         root.parent_path().filename().string().starts_with("workbox-intake-round-") &&
         root==fs::canonical(root), "not a fresh anonymous test directory");
    const auto path=root/"fixture.sqlite";
    closedFixture(path);
    { auto db=openFixture(path,SQLITE_OPEN_READONLY); marker(db.get(),root); }
    const SiteBoardScope scope{account,true,packet.tasks,std::uint64_t{1}};
    const std::array names{title};
    {
        ProjectStore store(path);
        need(store.canEdit(), "expected editable in-memory anonymous snapshot");
        std::cout<<"EXACT="<<format(store.projectIntakeReview(scope,1,packet.observed,names))<<"\n";
        std::cout<<"FILE_UNSEALED="<<format(store.projectFileIntakeReview(scope,1,packet.observed,names))<<"\n";
        std::cout<<"FILE_PACKET="<<format(store.projectFileIntakeReview(scope,1,packet.observed,names,packet.bindings))<<"\n";
        const SiteBoardScope incomplete{account,false,packet.tasks,std::uint64_t{1}};
        const SiteBoardScope wrong{account,true,packet.tasks,std::uint64_t{2}};
        need(!store.projectIntakeReview(incomplete,1,packet.observed,names) &&
             !store.projectFileIntakeReview(wrong,1,packet.observed,names,packet.bindings),
             "existing scope fence weakened");
    }
    closedFixture(path);
    {
        auto db=openFixture(path,SQLITE_OPEN_READWRITE);
        marker(db.get(),root);
        need(sqlite3_exec(db.get(),"PRAGMA foreign_keys=ON;BEGIN IMMEDIATE",nullptr,nullptr,nullptr)==SQLITE_OK,
             "fixture transaction open failed");
        const auto result=projectFileIntakeReviewInTransaction(db.get(),scope,1,1,
            packet.observed,names,packet.bindings);
        need(sqlite3_exec(db.get(),"ROLLBACK",nullptr,nullptr,nullptr)==SQLITE_OK &&
             sqlite3_get_autocommit(db.get()), "fixture transaction rollback failed");
        std::cout<<"TXN_FILE="<<format(result)<<"\n";
    }
    closedFixture(path);
    std::cout<<"SCOPE_FENCE=1\nCLOSED_FIXTURE=1\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr<<e.what()<<"\n";
    return 2;
}
