#include "registered_workspace_manifest.hpp"
#include <QCryptographicHash>
#include <QDir>
#include <QJsonDocument>
#include <QJsonObject>
#include <algorithm>

namespace workbox::prototype {
namespace {
bool lowerHex(const QString& value,qsizetype count)
{
    return value.size()==count && std::all_of(value.begin(),value.end(),[](QChar c){
        return (c>=u'0'&&c<=u'9') || (c>=u'a'&&c<=u'f');
    });
}
bool nonzeroHex(const QString& value,qsizetype count)
{
    return lowerHex(value,count) && std::any_of(value.begin(),value.end(),[](QChar c){return c!=u'0';});
}
bool decimal(const QString& value)
{
    if(value.isEmpty() || value.size()>20 || (value.size()>1 && value.front()==u'0')) return false;
    if(!std::all_of(value.begin(),value.end(),[](QChar c){return c>=u'0'&&c<=u'9';})) return false;
    bool ok=false;(void)value.toULongLong(&ok);return ok;
}
bool fileIdentity(const QString& value)
{
    const auto parts=value.split(u':');
    return parts.size()==2 && decimal(parts[0]) && parts[0]!=QStringLiteral("0") && nonzeroHex(parts[1],32);
}
bool sidSyntax(const QString& value)
{
    if(value.size()>184)return false;
    const auto parts=value.split(u'-');
    if(parts.size()<4||parts.size()>18||parts[0]!=QStringLiteral("S")||parts[1]!=QStringLiteral("1"))return false;
    for(qsizetype i=2;i<parts.size();++i){
        if(!decimal(parts[i]))return false;
        const auto n=parts[i].toULongLong();
        if((i==2 && n>0xffffffffffffULL)||(i>2 && n>0xffffffffULL))return false;
    }
    return true;
}
bool ordinaryPart(const QString& part)
{
    if(part.isEmpty()||part.size()>255||part==QStringLiteral(".")||part==QStringLiteral("..")||
       part.back()==u' '||part.back()==u'.')return false;
    if(std::any_of(part.begin(),part.end(),[](QChar c){
        return c.unicode()<32||QStringLiteral("<>:\"/\\|?*").contains(c);
    }))return false;
    auto stem=part.section(u'.',0,0).toUpper();
    while(stem.endsWith(u' '))stem.chop(1);
    if(stem==QStringLiteral("CON")||stem==QStringLiteral("PRN")||stem==QStringLiteral("AUX")||
       stem==QStringLiteral("NUL")||stem==QStringLiteral("CONIN$")||stem==QStringLiteral("CONOUT$"))return false;
    if(stem.size()==4 && (stem.startsWith(QStringLiteral("COM"))||stem.startsWith(QStringLiteral("LPT")))) {
        const auto c=stem[3];
        if((c>=u'0'&&c<=u'9')||c==u'\u00b9'||c==u'\u00b2'||c==u'\u00b3')return false;
    }
    return true;
}
}
bool isRegisteredWorkspaceSha256(const QString& value) {return lowerHex(value,64);}
bool isRegisteredWorkspaceId(const QString& value) {return nonzeroHex(value,32);}
bool isRegisteredWorkspaceCanonicalPath(const QString& path)
{
    if(path.size()<4||path.size()>4096||
       !((path[0]>=u'A'&&path[0]<=u'Z')||(path[0]>=u'a'&&path[0]<=u'z'))||
       path[1]!=u':'||path[2]!=u'/')return false;
    const auto parts=path.mid(3).split(u'/');
    return !parts.isEmpty() && std::all_of(parts.begin(),parts.end(),ordinaryPart);
}

bool isRegisteredWorkspaceReservedRoute(const QString& path,const QString& fixedRoot,const QString& currentLocalDirectory)
{
    if(path.isEmpty())return false;
    if(path.startsWith(QStringLiteral("--anonymous-workspace-win"))||
       path.startsWith(QStringLiteral("--registered-owner-hold")))return true;
    auto local=path;local.replace(u'\\',u'/');
    if(local.section(u'/',-1).compare(QStringLiteral("workspace.json"),Qt::CaseInsensitive)==0)return true;
    // Map local DOS device spelling only for classification. The real owner
    // admission still refuses these forms. Never ask the OS to resolve aliases,
    // query UNC metadata, or inspect unrelated legacy paths.
    const auto driveAbsolute=[](const QString& v){
        return v.size()>=3&&v[0].isLetter()&&v[1]==u':'&&v[2]==u'/';
    };
    if(local.startsWith(QStringLiteral("//?/"))||local.startsWith(QStringLiteral("//./"))){
        local.remove(0,4);
        if(!driveAbsolute(local))return false;
    }
    if(local.startsWith(QStringLiteral("//")))return false;
    if(!driveAbsolute(local)){
        if(local.size()>=2&&local[1]==u':')return false; // no drive-relative lookup
        if(!driveAbsolute(currentLocalDirectory))return false;
        local=local.startsWith(u'/')?currentLocalDirectory.left(2)+local:
                                    currentLocalDirectory+u'/'+local;
    }
    const auto stream=local.indexOf(u':',2);
    if(stream>=0)local.truncate(stream);
    const auto cleaned=QDir::cleanPath(local);
    return cleaned.compare(fixedRoot,Qt::CaseInsensitive)==0||
           cleaned.startsWith(fixedRoot+u'/',Qt::CaseInsensitive);
}

std::optional<RegisteredWorkspaceManifest> parseRegisteredWorkspaceManifest(
    const QByteArray& bytes,const QString& trustedExternalSha256)
{
    if(bytes.isEmpty()||bytes.size()>8192||!isRegisteredWorkspaceSha256(trustedExternalSha256)||
       QString::fromLatin1(QCryptographicHash::hash(bytes,QCryptographicHash::Sha256).toHex())!=trustedExternalSha256)return {};
    QJsonParseError error;
    const auto doc=QJsonDocument::fromJson(bytes,&error);
    if(error.error!=QJsonParseError::NoError||!doc.isObject())return {};
    // The trusted QA registrar emits this canonical form. Re-serialization also
    // rejects ambiguous duplicate keys, alternate whitespace and encodings.
    const auto o=doc.object();
    if(o.size()!=12 || doc.toJson(QJsonDocument::Compact)!=bytes)return {};
    for(const auto* key:{"kind","workspace_id","workspace_path","owner_sid","qa_root_identity","workspace_identity",
                         "database","database_identity","database_sha256","lease","lease_identity","lease_sha256"})
        if(!o.value(QLatin1String(key)).isString())return {};
    if(o.value("kind")!=QStringLiteral("workbox-anonymous-owner-readonly-win-v1")||
       o.value("database")!=QStringLiteral("fixture.sqlite")||
       o.value("lease")!=QStringLiteral("anonymous-owner.lease"))return {};
    RegisteredWorkspaceManifest result{
        o.value("workspace_id").toString(),o.value("workspace_path").toString(),o.value("owner_sid").toString(),
        o.value("qa_root_identity").toString(),o.value("workspace_identity").toString(),
        o.value("database_identity").toString(),o.value("database_sha256").toString(),
        o.value("lease_identity").toString(),o.value("lease_sha256").toString()};
    if(!isRegisteredWorkspaceId(result.workspaceId)||!isRegisteredWorkspaceCanonicalPath(result.workspacePath)||
       !sidSyntax(result.ownerSid)||!fileIdentity(result.qaRootIdentity)||!fileIdentity(result.workspaceIdentity)||
       !fileIdentity(result.databaseIdentity)||!fileIdentity(result.leaseIdentity)||
       !isRegisteredWorkspaceSha256(result.databaseDigest)||!isRegisteredWorkspaceSha256(result.leaseDigest))return {};
    const auto parts=result.workspacePath.mid(3).split(u'/');
    const auto qaPrefix=QStringLiteral("wb-native-owner-qa-");
    if(parts.size()<2 || parts.back()!=QStringLiteral("cpp-registered-win-workspace-")+result.workspaceId ||
       !parts[parts.size()-2].startsWith(qaPrefix)||
       !isRegisteredWorkspaceId(parts[parts.size()-2].mid(qaPrefix.size())))return {};
    return result;
}

} // namespace workbox::prototype
