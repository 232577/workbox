#include "original_site_snapshot.hpp"
#include "../experiments/delivery_attempt_journal.hpp"

#include <QJsonArray>

#include <array>
#include <iostream>
#include <stdexcept>

namespace {

using namespace workbox::original_site;

void require(bool accepted, const char* message)
{
    if (!accepted) {
        throw std::runtime_error(message);
    }
}

QJsonObject account(const QString& username = QStringLiteral("FiXTURE"),
                    const QString& role = QStringLiteral("材料"))
{
    return {{QStringLiteral("username"), username},
            {QStringLiteral("name"), QStringLiteral("账号显示名")},
            {QStringLiteral("role"), role},
            {QStringLiteral("version"), 3}};
}

QJsonObject task(const QString& id, const QString& status,
                 const QString& title = QStringLiteral("匿名项目 · 范例"))
{
    return {{QStringLiteral("id"), id}, {QStringLiteral("title"), title},
            {QStringLiteral("status"), status},
            {QStringLiteral("owner"), QStringLiteral("显示姓名")},
            {QStringLiteral("updated"), QStringLiteral("2026-11-26T12:00:00+08:00")}};
}

QJsonObject reply(const QJsonValue& who, const QJsonArray& rows)
{
    return {{QStringLiteral("account"), who}, {QStringLiteral("rows"), rows}};
}

void rejects(const QJsonObject& input, const char* message)
{
    try {
        decodeSnapshot(input);
    } catch (const std::invalid_argument&) {
        return;
    }
    require(false, message);
}

void validateSnapshot()
{
    const auto snapshot = decodeSnapshot(reply(account(), {
        task(QStringLiteral("201"), QStringLiteral("待制作")),
        task(QStringLiteral("202"), QStringLiteral("进行中")),
        task(QStringLiteral("203"), QStringLiteral("预审退回")),
        task(QStringLiteral("204"), QStringLiteral("已完成")),
        task(QStringLiteral("205"), QStringLiteral("其他状态"))
    }));
    require(snapshot.account.has_value(), "A material account was discarded.");
    require(snapshot.account->role == Role::material && snapshot.account->version == 3,
            "The authenticated role or account version was lost.");
    require(snapshot.account->username == QStringLiteral("FiXTURE"), "The original username was changed.");
    require(snapshot.tasks.size() == 5, "Tasks with an identical display title must retain distinct IDs.");
    require(snapshot.tasks.first().owner == QStringLiteral("显示姓名"),
            "The owner display label must not be interpreted as the account username.");
    require(snapshot.tasks.first().revision == QStringLiteral(
            "observed-1628bb1e0de7bf633a8e4a927189d6de3b2153c5cedd2fbdc83e374b4c24286e"),
            "The digest differs from the currently deployed Python format.");
    require(snapshot.tasks.at(3).stage == Stage::completed && snapshot.tasks.at(4).stage == Stage::unknown,
            "Completed and unrecognized material states must be distinguishable.");
    const auto active = activeTasks(snapshot);
    require(active.size() == 3 && active.at(0).stage == Stage::ready
            && active.at(1).stage == Stage::working && active.at(2).stage == Stage::returned,
            "The delivery-completed and unknown stages must not be imported as active tasks.");

    auto unicode = task(QStringLiteral("9007199254740991"), QStringLiteral("预审退回"),
                        QStringLiteral("《匿名资料 \"方案\" \\ 甲🔧》"));
    unicode.insert(QStringLiteral("owner"), QStringLiteral("名字, 负责人"));
    unicode.insert(QStringLiteral("updated"), QStringLiteral("\n\v\t\u2028"));
    const auto unicodeSnapshot = decodeSnapshot(reply(
        account(QStringLiteral(" CAF E\u0301 ")), {unicode}));
    require(canonicalUsername(unicodeSnapshot.account->username) == QStringLiteral("caf é"),
            "Unicode normalization, trim, or case did not match the site identity.");
    require(unicodeSnapshot.tasks.first().revision == QStringLiteral(
            "observed-9142b2f9cb531aa8e2285a8b27b709aa6eb4c37e9dca60a432b5cd681fb87e3e"),
            "The Python digest differs for Unicode and escaped JSON characters.");
}

void validateEmptyAndMalformedSnapshots()
{
    const auto signedOut = decodeSnapshot(reply(QJsonValue::Null, {}));
    require(!signedOut.account && signedOut.tasks.isEmpty() && activeTasks(signedOut).isEmpty(),
            "Signed-out replies must remain distinguishable from empty account snapshots.");
    const auto materialEmpty = decodeSnapshot(reply(account(), {}));
    require(materialEmpty.account && materialEmpty.tasks.isEmpty(), "A verified empty list was lost.");
    const auto code = decodeSnapshot(reply(account(QStringLiteral("code-fixture"), QStringLiteral("代码")), {}));
    require(code.account && code.account->role == Role::code && activeTasks(code).isEmpty(),
            "Code accounts cannot provide active material tasks.");

    const auto ready = task(QStringLiteral("201"), QStringLiteral("待制作"));
    auto error = reply(QJsonValue::Null, {});
    error.insert(QStringLiteral("error"), QStringLiteral("account"));
    rejects(error, "A blocked authentication reply was treated as a successful empty result.");
    rejects({}, "A missing account and rows were treated as a signed-out reply.");
    rejects(reply(QJsonValue::Null, {ready}), "A signed-out reply exposed material rows.");
    rejects(reply(account(QStringLiteral("code-fixture"), QStringLiteral("代码")), {ready}),
            "A code account exposed material rows.");
    rejects(reply(account(QStringLiteral("account"), QStringLiteral("other")), {}),
            "An unknown role was accepted.");
    rejects(reply(account(), {ready, ready}), "A duplicate original-site task was accepted.");
    rejects(reply(account(), {ready, 99}), "A malformed second task was silently dropped.");
    QJsonObject badAccount = account();
    badAccount.insert(QStringLiteral("version"), 1.5);
    rejects(reply(badAccount, {}), "Invalid account generation was accepted.");

    for (const auto& id : std::array{QString(), QStringLiteral("01"), QStringLiteral("9007199254740992"),
                                    QStringLiteral("٢٠١"), QStringLiteral("-4")}) {
        rejects(reply(account(), {task(id, QStringLiteral("待制作"))}),
                "A task ID outside canonical safe JSON integer range was accepted.");
    }
    auto missingOwner = ready;
    missingOwner.remove(QStringLiteral("owner"));
    rejects(reply(account(), {missingOwner}), "Missing owner evidence was accepted.");
    auto badTitle = ready;
    badTitle.insert(QStringLiteral("title"), QStringLiteral("项目\n另起一行"));
    rejects(reply(account(), {badTitle}), "A malformed task title was accepted.");
}

void validateSiteApiRead()
{
    const Account visible{QStringLiteral("fixture-a"), QStringLiteral("Alias"), Role::material, 3};
    const QJsonObject user{{"account", "Fixture-A"}, {"name", "Alias"}, {"role", "材料"},
                           {"mustChange", false}};
    require(matchesSiteIdentity(visible, {{"user", user}}), "The native identity did not match /api/me.");
    for (const auto& change : {QJsonObject{{"account", "other"}}, QJsonObject{{"name", "Alias B"}},
                               QJsonObject{{"role", "代码"}}, QJsonObject{{"mustChange", true}},
                               QJsonObject{{"version", 4}}}) {
        auto changed = user;
        changed.insert(change.begin().key(), change.begin().value());
        require(!matchesSiteIdentity(visible, {{"user", changed}}), "Unverified API identity was accepted.");
    }
    const QJsonObject own{{"id", 203}, {"name", "Already done"}, {"matOwner", " Fixture-A "},
                          {"matOwnerName", "Alias"}, {"matStatus", "材料完成"},
                          {"lastOperatedAt", "2026-12-12T13:00:00.000002+0800"},
                          {"updatedAt", "2026-12-12T05:00:00Z"}, {"updated", "not a site field"}};
    auto other = own;
    other.insert("matOwner", "fixture-b");
    other.insert("id", "0203");
    const auto decode = [&](const QJsonArray& rows) {
        return decodeCompleteSiteState(visible, {{"projects", rows}});
    };
    const auto projected = decode({other, own});
    require(projected && projected->tasks.size() == 1 &&
            projected->tasks.first().id == QStringLiteral("203") &&
            projected->tasks.first().stage == Stage::completed &&
            projected->tasks.first().revision == QStringLiteral(
                "observed-ff25351e91e661aff0a61d7cb6ff9395242088281931034d705d7294a49916f6"),
            "Raw API identity, owner projection, or unnormalized Python revision changed.");
    other.insert("id", "203");
    require(!decode({own, other}) && !decode({other, other}),
            "Filtering another owner hid a duplicate in the complete state.");
    require(!decodeCompleteSiteState(visible, {{"projects", QJsonArray{own}}, {"total", 2}}) &&
            !decodeCompleteSiteState(visible, {{"projects", QJsonArray{own}}, {"hasMore", true}}) &&
            !decodeCompleteSiteState(visible, {{"projects", QJsonArray{own}}, {"completeRead", false}}) &&
            !decodeCompleteSiteState(visible, {{"rows", QJsonArray{own}}}),
            "A partial or non-API packet became complete evidence.");
    auto fallback = own;
    fallback.remove("lastOperatedAt");
    fallback.remove("matOwnerName");
    const auto secondary = decode({fallback});
    require(secondary && secondary->tasks.size() == 1 &&
            secondary->tasks.first().updated == QStringLiteral("2026-12-12T05:00:00Z") &&
            secondary->tasks.first().owner == QStringLiteral(" Fixture-A "),
            "Missing primary timestamp or owner label did not use the original site fields.");
    fallback.insert("lastOperatedAt", "invalid");
    require(decode({fallback}).value().tasks.first().updated == QStringLiteral("invalid"),
            "A malformed primary timestamp silently borrowed a different event's time.");
    fallback.insert("lastOperatedAt", "");
    require(decode({fallback}).value().tasks.first().updated.isEmpty(),
            "A blank raw action identity was rewritten.");
    fallback.insert("lastOperatedAt", 123);
    require(!decode({fallback}), "A malformed primary timestamp authorized an unrelated time.");
}

void validateReadOnlySnapshotSession()
{
    const auto fixture = decodeSnapshot(reply(account(), {
        task(QStringLiteral("201"), QStringLiteral("\u6750\u6599\u5b8c\u6210")),
        task(QStringLiteral("202"), QStringLiteral("future-unknown")),
    }));
    const auto actor = *fixture.account;
    const auto other = *decodeSnapshot(reply(account(QStringLiteral("other")), {})).account;
    auto changed = actor;
    changed.version++;
    ReadOnlySnapshotSession session;
    require(!session.begin(), "No read before native session selection.");
    require(session.select(10, actor), "Verified native session failed to select.");
    auto renamed = actor;
    renamed.name += QStringLiteral("B");
    require(!session.select(10, renamed), "A changed display name reused the native generation.");
    auto renamedListing = fixture;
    renamedListing.account = renamed;
    require(!session.finish(session.begin().value(), renamed, fixture, actor, true),
            "A changed display name before the listing was accepted.");
    require(!session.finish(session.begin().value(), actor, renamedListing, actor, true),
            "A changed display name on the listing was accepted.");
    const auto mismatch = session.begin().value();
    require(!session.finish(mismatch, actor, fixture, renamed, true),
            "A changed display name after the listing was accepted.");
    require(!session.finish(mismatch, actor, fixture, actor, true), "A rejected read was replayed.");
    auto sameUser = actor;
    sameUser.username = canonicalUsername(actor.username);
    require(session.finish(session.begin().value(), sameUser, fixture, actor, true).has_value(),
            "Matching names with canonical usernames were rejected.");
    auto blank = actor;
    blank.name = QStringLiteral("  ");
    ReadOnlySnapshotSession invalid;
    require(!invalid.select(1, blank) && !invalid.begin(), "Blank display name opened a session.");
    const auto first = session.begin().value();
    const auto second = session.begin().value();
    require(!session.finish(first, actor, fixture, actor, true), "Superseded read was accepted.");
    require(!session.finish(second, actor, fixture, changed, true), "Changed account probe was ignored.");
    require(!session.finish(second, actor, fixture, actor, true), "Rejected ticket was usable.");
    const auto incomplete = session.begin().value();
    require(!session.finish(incomplete, actor, fixture, actor, false), "Partial batch was accepted.");
    const auto wrong = session.begin().value();
    require(!session.finish(wrong, other, fixture, actor, true), "Different account probe was accepted.");
    const auto stale = session.begin().value();
    session.revoke();
    require(!session.select(10, actor) && !session.begin(), "Revoked native generation was reused.");
    require(session.select(11, actor), "Fresh native generation failed.");
    const auto fresh = session.begin().value();
    require(!session.finish(stale, actor, fixture, actor, true), "Late read crossed a login boundary.");
    const auto accepted = session.finish(fresh, actor, fixture, actor, true);
    require(accepted && accepted->tasks.size() == 2 && accepted->tasks.front().stage == Stage::completed,
            "Unknown row hid a verified completion.");
    require(!session.finish(fresh, actor, fixture, actor, true), "Accepted ticket was replayed.");
}

void validateCopiedStartTrial()
{
    const auto ready = task(QStringLiteral("201"), QStringLiteral("待制作"));
    const auto working = task(QStringLiteral("201"), QStringLiteral("进行中"));
    const auto complete = task(QStringLiteral("201"), QStringLiteral("已完成"));
    const auto read = [&](const QJsonObject& actor, const QJsonArray& rows) {
        return decodeSnapshot(reply(actor, rows));
    };
    const auto before = read(account(), {ready});
    const auto pinned = before.tasks.first();
    auto revised = ready;
    revised.insert(QStringLiteral("updated"), QStringLiteral("2026-11-26T12:05:00+08:00"));
    auto newSession = account();
    newSession.insert(QStringLiteral("version"), 4);
    int requests = 0;
    const auto localProof = [&pinned](const Account& actor, const Task& row) {
        return canonicalUsername(actor.username) == QStringLiteral("fixture")
                && row.id == pinned.id && row.title == pinned.title && row.revision == pinned.revision;
    };
    const auto send = [&](CopiedStartTrial& trial, const Snapshot& seen) {
        if (trial.begin(seen, pinned.id, localProof, [](const Account&, const Task&) {return true;})) { ++requests; }
    };
    CopiedStartTrial trial;
    send(trial, read(account(QStringLiteral("other")), {ready}));
    send(trial, read(account(), {revised}));
    send(trial, read(account(), {working}));
    send(trial, read(account(), {task(QStringLiteral("202"), QStringLiteral("待制作"))}));
    require(requests == 0, "Unbound, stale, non-ready or same-title other task may not start.");
    send(trial, before);
    send(trial, before);
    require(requests == 1, "An exact ready task must grant one send, never a duplicate.");
    require(!trial.observe(read(account(), {ready})), "Unchanged status is not a readback receipt.");
    send(trial, before);
    require(requests == 1, "An uncertain result must not permit a resend.");
    require(!trial.observe(read(newSession, {working})), "A switched session cannot confirm a pending send.");
    require(!trial.observe(read(account(), {complete})), "A completed task is not a start receipt.");
    auto renamed = working;
    renamed.insert(QStringLiteral("title"), QStringLiteral("另一匿名项目"));
    require(!trial.observe(read(account(), {renamed})), "The changed title is not an exact readback.");
    require(trial.observe(read(account(), {working})), "An independently read matching working task confirms.");
    send(trial, before);
    require(requests == 1, "A confirmed request stays terminal.");
}

void validateCopiedStartRestart(const std::filesystem::path& database, std::string_view phase)
{
    using workbox::experiment::Attempt;
    using workbox::experiment::Journal;
    require(database.filename() == "anonymous-copy-start.db", "Only a disposable test journal can be opened.");
    Journal journal(database);
    const auto ready = task(QStringLiteral("201"), QStringLiteral("待制作"));
    auto revised = ready;
    revised.insert(QStringLiteral("updated"), QStringLiteral("2026-11-26T12:05:00+08:00"));
    const auto read = [&](const QJsonObject& row) { return decodeSnapshot(reply(account(), {row})); };
    const auto reserve = [&](std::string_view request, const Account& actor, const Task& row) {
        const auto user = canonicalUsername(actor.username).toStdString();
        const auto scope = std::string("copy-start-test-only:") + user;
        const auto siteTask = row.id.toStdString();
        const auto revision = row.revision.toStdString();
        try {
            journal.remember(Attempt{request, scope, siteTask, revision, 1});
            return true;
        } catch (const std::runtime_error&) {
            return false;
        }
    };
    const auto proof = [](const Account& actor, const Task& row) {
        return canonicalUsername(actor.username) == QStringLiteral("fixture") && row.id == QStringLiteral("201");
    };
    CopiedStartTrial trial;
    if (phase == "before-restart") {
        require(!trial.begin(read(ready), QStringLiteral("201"), proof, [](const Account&, const Task&) {return false;}),
                "A reservation refusal must prevent dispatch.");
        require(trial.begin(read(ready), QStringLiteral("201"), proof,
                [&](const Account& actor, const Task& row) {return reserve("mock-before", actor, row);}),
                "An eligible task with a durable reservation must permit the first mock dispatch.");
    } else if (phase == "after-restart") {
        for (const auto& candidate : {ready, revised}) {
            require(!trial.begin(read(candidate), QStringLiteral("201"), proof,
                    [&](const Account& actor, const Task& row) {return reserve("mock-after", actor, row);}),
                    "A restarted mock task must not resend an unconfirmed start, even with a changed revision.");
        }
    } else {
        throw std::invalid_argument("Unknown fixture phase.");
    }
}

}  // namespace

int main(int argc, char** argv)
{
    try {
        if (argc == 3) {
            validateCopiedStartRestart(std::filesystem::u8path(argv[1]), argv[2]);
            return 0;
        }
        if (argc != 1) return 2;
        validateSnapshot();
        validateEmptyAndMalformedSnapshots();
        validateSiteApiRead();
        validateReadOnlySnapshotSession();
        validateCopiedStartTrial();
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
