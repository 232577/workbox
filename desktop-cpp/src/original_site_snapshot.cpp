#include "original_site_snapshot.hpp"

#include <QCryptographicHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QSet>

#include <array>
#include <limits>
#include <stdexcept>

namespace workbox::original_site {
namespace {

constexpr qint64 maxSiteInteger = 9'007'199'254'740'991;

QString readText(const QJsonObject& object, const QString& key, bool allowEmpty = false)
{
    const auto value = object.value(key);
    const auto text = value.toString();
    if (!value.isString() || !text.isValidUtf16() || (!allowEmpty && text.isEmpty())) {
        throw std::invalid_argument("原站待办或账号缺少可核对的文字。");
    }
    return text;
}

Role readRole(const QString& value)
{
    if (value == QStringLiteral("材料")) {
        return Role::material;
    }
    if (value == QStringLiteral("代码")) {
        return Role::code;
    }
    throw std::invalid_argument("原站账号角色不明确。");
}

Account readAccount(const QJsonObject& object)
{
    const auto username = readText(object, QStringLiteral("username"));
    const auto name = readText(object, QStringLiteral("name"));
    const auto role = readRole(readText(object, QStringLiteral("role")));
    const auto version = object.value(QStringLiteral("version")).toInteger(-1);
    if (canonicalUsername(username).isEmpty() || name.trimmed().isEmpty()
            || version < 0 || version > maxSiteInteger) {
        throw std::invalid_argument("原站账号信息不完整。");
    }
    return {username, name, role, version};
}

bool isSiteId(const QString& value)
{
    if (value.isEmpty() || value.size() > 16 || value.startsWith(QLatin1Char('0'))) {
        return false;
    }
    for (const auto character : value) {
        if (character < QLatin1Char('0') || character > QLatin1Char('9')) {
            return false;
        }
    }
    return value.toLongLong() <= maxSiteInteger;
}

Stage readStage(const QString& status)
{
    if (status == QStringLiteral("\u6750\u6599\u5b8c\u6210")) {
        return Stage::completed;
    }
    if (status == QStringLiteral("待制作")) {
        return Stage::ready;
    }
    if (status == QStringLiteral("进行中")) {
        return Stage::working;
    }
    if (status == QStringLiteral("已完成")) {
        return Stage::completed;
    }
    if (status == QStringLiteral("预审退回")) {
        return Stage::returned;
    }
    return Stage::unknown;
}

QString observedRevision(const Task& task, const QString& username)
{
    // Existing bindings may store this Python json.dumps() digest. Add its
    // default separator spaces outside the encoded UTF-8 JSON strings.
    const std::array fields{task.id, task.title, username, task.owner, task.updated, task.rawStatus};
    QByteArray input("[");
    for (std::size_t index = 0; index < fields.size(); ++index) {
        if (index != 0) {
            input += ", ";
        }
        const auto encoded = QJsonDocument(QJsonArray{fields[index]}).toJson(QJsonDocument::Compact);
        input += encoded.mid(1, encoded.size() - 2);
    }
    input += ']';
    return QStringLiteral("observed-") +
            QString::fromLatin1(QCryptographicHash::hash(input, QCryptographicHash::Sha256).toHex());
}

Task readTask(const QJsonObject& row, const QString& username)
{
    const auto id = readText(row, QStringLiteral("id"));
    const auto title = readText(row, QStringLiteral("title"));
    const auto owner = readText(row, QStringLiteral("owner"));
    const auto updated = readText(row, QStringLiteral("updated"), true);
    const auto status = readText(row, QStringLiteral("status"));
    const auto label = title.trimmed();
    if (!isSiteId(id) || label.isEmpty() || label.toUcs4().size() > 200
            || label.contains(QChar::Null) || label.contains(QLatin1Char('\r'))
            || label.contains(QLatin1Char('\n'))) {
        throw std::invalid_argument("原站任务编号或名称不完整。");
    }
    Task task{id, title, owner, updated, status, {}, readStage(status)};
    task.revision = observedRevision(task, username);
    return task;
}

}  // namespace

QString canonicalUsername(const QString& username)
{
    return username.normalized(QString::NormalizationForm_C).trimmed().toLower();
}

bool hasUniqueRawSiteIds(const QJsonArray& rows)
{
    QSet<QString> seen;
    for (const auto& row : rows) {
        const auto id = row.toObject().value(QStringLiteral("id"));
        // Match String(row.id) for supported site IDs: 203 and "203" collide,
        // while distinct text such as "0203" must not be re-numbered.
        QString key;
        if (id.isString()) {
            key = id.toString();
            if (key.isEmpty() || !key.isValidUtf16()) return false;
        } else {
            const auto number = id.toInteger(-1);
            if (number <= 0 || number > maxSiteInteger) return false;
            key = QString::number(number);
        }
        if (seen.contains(key)) return false;
        seen.insert(key);
    }
    return true;
}

bool matchesSiteIdentity(const Account& visible, const QJsonObject& me)
{
    const auto user = me.value("user").toObject();
    const auto name = user.value("name").toString();
    const auto username = canonicalUsername(user.value("account").toString());
    return !me.contains("error") && user.value("mustChange") == QJsonValue(false) &&
            visible.version >= 0 && visible.version <= maxSiteInteger &&
            visible.role == Role::material && user.value("role").toString() == QStringLiteral("材料") &&
            !username.isEmpty() && username == canonicalUsername(visible.username) &&
            !name.trimmed().isEmpty() && name == visible.name &&
            (!user.contains("version") || user.value("version").toInteger(-1) == visible.version);
}

std::optional<Snapshot> decodeCompleteSiteState(const Account& verified, const QJsonObject& state)
{
    const auto username = canonicalUsername(verified.username);
    const auto rows = state.value("projects");
    if (verified.role != Role::material || username.isEmpty() || !rows.isArray() || state.contains("error"))
        return std::nullopt;
    const auto projects = rows.toArray();
    if ((state.contains("total") && state.value("total").toInteger(-1) != projects.size()) ||
            (state.contains("completeRead") && state.value("completeRead") != QJsonValue(true)) ||
            (state.contains("hasMore") && state.value("hasMore") != QJsonValue(false)) ||
            !hasUniqueRawSiteIds(projects)) return std::nullopt;

    Snapshot result{verified, {}};
    for (const auto& value : projects) {
        const auto project = value.toObject();
        const auto owner = project.value("matOwner").toString();
        if (canonicalUsername(owner) != username) continue;
        const auto id = project.value("id");
        const auto label = project.value("matOwnerName");
        const auto operation = project.value("lastOperatedAt");
        if ((!label.isUndefined() && !label.isNull() && !label.isString()) ||
            (!operation.isUndefined() && !operation.isNull() && !operation.isString())) return std::nullopt;
        // Keep the exact action revision. Only the board normalizes an
        // event time, and a malformed or blank string cannot fall back.
        const auto updated = operation.isString() ? operation.toString() : project.value("updatedAt").toString();
        result.tasks.append(readTask({
            {"id", id.isString() ? id.toString() : QString::number(id.toInteger())},
            {"title", project.value("name")}, {"status", project.value("matStatus")},
            {"owner", label.toString().isEmpty() ? owner : label.toString()}, {"updated", updated}}, username));
    }
    return result;
}

Snapshot decodeSnapshot(const QJsonObject& reply)
{
    if (reply.contains(QStringLiteral("error"))) {
        throw std::invalid_argument("原站没有返回可核对的待办。");
    }
    const auto account = reply.value(QStringLiteral("account"));
    const auto rows = reply.value(QStringLiteral("rows"));
    if ((!account.isNull() && !account.isObject()) || !rows.isArray()) {
        throw std::invalid_argument("原站待办响应格式不完整。");
    }
    Snapshot result;
    const auto entries = rows.toArray();
    if (!account.isNull()) {
        result.account = readAccount(account.toObject());
    }
    if (!result.account || result.account->role != Role::material) {
        if (!entries.isEmpty()) {
            throw std::invalid_argument("只有已登录的材料账号可以读取此待办。");
        }
        return result;
    }

    const auto username = canonicalUsername(result.account->username);
    QSet<QString> seen;
    result.tasks.reserve(entries.size());
    for (const auto& entry : entries) {
        if (!entry.isObject()) {
            throw std::invalid_argument("原站待办中包含无效任务。");
        }
        const auto task = readTask(entry.toObject(), username);
        if (seen.contains(task.id)) {
            throw std::invalid_argument("原站待办中有重复任务编号。");
        }
        seen.insert(task.id);
        result.tasks.append(task);
    }
    return result;
}

QList<Task> activeTasks(const Snapshot& snapshot)
{
    QList<Task> active;
    if (!snapshot.account || snapshot.account->role != Role::material) {
        return active;
    }
    for (const auto& task : snapshot.tasks) {
        if (task.stage == Stage::ready || task.stage == Stage::working || task.stage == Stage::returned) {
            active.append(task);
        }
    }
    return active;
}

namespace {

const Task* uniqueTask(const Snapshot& snapshot, const QString& id)
{
    if (!isSiteId(id)) {
        return nullptr;
    }
    const Task* match = nullptr;
    for (const auto& task : snapshot.tasks) {
        if (task.id == id) {
            if (match) {
                return nullptr;
            }
            match = &task;
        }
    }
    return match;
}

}  // namespace

namespace {
bool sameReadAccount(const Account& expected, const Account& seen)
{
    return expected.role == Role::material && seen.role == Role::material &&
            expected.name == seen.name && expected.version == seen.version &&
            seen.username.isValidUtf16() &&
            canonicalUsername(expected.username) == canonicalUsername(seen.username);
}
}  // namespace

bool ReadOnlySnapshotSession::select(std::uint64_t nativeGeneration, const Account& verified)
{
    if (nativeGeneration < generation_ || nativeGeneration == 0) return false;
    if (nativeGeneration == generation_) return account_ && sameReadAccount(*account_, verified);
    revoke();
    generation_ = nativeGeneration;
    if (verified.role != Role::material || !verified.username.isValidUtf16() ||
            canonicalUsername(verified.username).isEmpty() ||
            !verified.name.isValidUtf16() || verified.name.trimmed().isEmpty() ||
            verified.version < 0 || verified.version > maxSiteInteger) return false;
    account_ = verified;
    return true;
}

void ReadOnlySnapshotSession::revoke()
{
    account_.reset();
    pending_.reset();
}

std::optional<ReadOnlySnapshotSession::Ticket> ReadOnlySnapshotSession::begin()
{
    if (!account_ || serial_ == std::numeric_limits<std::uint64_t>::max()) return std::nullopt;
    pending_ = Ticket{generation_, ++serial_};
    return pending_;
}

std::optional<Snapshot> ReadOnlySnapshotSession::finish(Ticket ticket, const Account& before,
        const Snapshot& decoded, const Account& after, bool completeListing)
{
    if (!account_ || !pending_ || *pending_ != ticket) return std::nullopt;
    pending_.reset();
    if (!completeListing || !decoded.account ||
            !sameReadAccount(*account_, before) || !sameReadAccount(*account_, *decoded.account) ||
            !sameReadAccount(*account_, after)) return std::nullopt;
    return decoded;
}

bool CopiedStartTrial::begin(const Snapshot& readyRead, const QString& taskId,
                            const VerifyLocal& verifyLocal, const Reserve& reserve)
{
    if (intent_ || !readyRead.account || !verifyLocal || !reserve) {
        return false;
    }
    const auto& actor = *readyRead.account;
    const auto username = canonicalUsername(actor.username);
    const auto* item = uniqueTask(readyRead, taskId);
    if (actor.role != Role::material || username.isEmpty() || actor.version < 0 ||
            !item || item->stage != Stage::ready || item->rawStatus != QStringLiteral("待制作") ||
            item->title.trimmed().isEmpty() || item->owner.trimmed().isEmpty() ||
            item->revision != observedRevision(*item, username) || !verifyLocal(actor, *item) ||
            !reserve(actor, *item)) {
        return false;
    }
    // Consume the one mock dispatch before the caller can attempt it. A lost
    // response may be reconciled by reads but cannot mint a new dispatch.
    intent_ = Intent{username, actor.version, item->id, item->title, item->owner};
    return true;
}

bool CopiedStartTrial::observe(const Snapshot& independentRead)
{
    if (!intent_ || confirmed_ || !independentRead.account) {
        return false;
    }
    const auto& actor = *independentRead.account;
    if (actor.role != Role::material || actor.version != intent_->sessionVersion ||
            canonicalUsername(actor.username) != intent_->username) {
        return false;
    }
    const auto* item = uniqueTask(independentRead, intent_->taskId);
    confirmed_ = item && item->stage == Stage::working &&
            item->rawStatus == QStringLiteral("进行中") &&
            item->title == intent_->title && item->owner == intent_->owner &&
            item->revision == observedRevision(*item, intent_->username);
    return confirmed_;
}

}  // namespace workbox::original_site
