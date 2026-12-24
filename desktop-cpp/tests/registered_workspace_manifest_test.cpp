#include "registered_workspace_manifest.hpp"
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QJsonDocument>
#include <QJsonObject>
#include <iostream>
#include <stdexcept>

using namespace workbox::prototype;
namespace {
void check(bool yes,const char* reason) { if(!yes)throw std::runtime_error(reason); }
QString pin(const QByteArray& data) { return QString::fromLatin1(QCryptographicHash::hash(data,QCryptographicHash::Sha256).toHex()); }
QByteArray compact(const QJsonObject& o) { return QJsonDocument(o).toJson(QJsonDocument::Compact); }
}
int main(int argc,char** argv) try {
    QCoreApplication application(argc,argv);
    const auto id=QStringLiteral("0123456789abcdef0123456789abcdef");
    const auto root=QStringLiteral("D:/runner/wb-native-owner-qa-11111111111111111111111111111111/cpp-registered-win-workspace-")+id;
    const auto hex=QString(64,QLatin1Char('a'));
    const auto fileId=QStringLiteral("12345:00112233445566778899aabbccddeeff");
    const QJsonObject valid{
        {"kind","workbox-anonymous-owner-readonly-win-v1"},{"workspace_id",id},
        {"workspace_path",root},{"owner_sid","S-1-5-21-1-2-3-1001"},
        {"qa_root_identity",fileId},{"workspace_identity",fileId},
        {"database","fixture.sqlite"},{"database_identity",fileId},{"database_sha256",hex},
        {"lease","anonymous-owner.lease"},{"lease_identity",fileId},{"lease_sha256",hex}};
    const auto data=compact(valid); const auto good=pin(data);
    check(data.size()==745 && good==QStringLiteral("90f10de9f6cd907ceeaed05c7d1ecb594cc876bbf2b5c71ce5047b509bb6c5d7"),
          "Python canonical manifest differs");
    const auto parsed=parseRegisteredWorkspaceManifest(data,good);
    check(parsed && parsed->workspaceId==id && parsed->workspacePath==root &&
          parsed->databaseDigest==hex && parsed->leaseDigest==hex && parsed->ownerSid==valid.value("owner_sid").toString(),
          "exact canonical pinned manifest did not parse");
    int refused=0;
    auto reject=[&](const QByteArray& raw,const QString& externalPin){
        check(!parseRegisteredWorkspaceManifest(raw,externalPin),"invalid registration accepted");
        ++refused;
    };
    auto bad=[&](QLatin1String key,const QJsonValue& value){
        auto copy=valid;copy.insert(key,value);const auto b=compact(copy);reject(b,pin(b));
    };
    reject(data,QString(64,QLatin1Char('0')));
    reject(data,good.toUpper());
    reject(data,good.left(63));
    reject(data+"\n",pin(data+"\n"));
    auto duplicate=data;duplicate.insert(1,"\"kind\":\"wrong\",");reject(duplicate,pin(duplicate));
    auto extended=valid;extended.insert("extra",true);reject(compact(extended),pin(compact(extended)));
    auto missing=valid;missing.remove("lease_identity");reject(compact(missing),pin(compact(missing)));
    bad(QLatin1String("kind"),"wrong");
    bad(QLatin1String("workspace_id"),"not-a-generated-id");
    bad(QLatin1String("workspace_path"),"relative/cpp-registered-win-workspace-"+id);
    bad(QLatin1String("workspace_path"),"//server/share/cpp-registered-win-workspace-"+id);
    bad(QLatin1String("workspace_path"),"D:/runner/../wb-native-owner-qa-11111111111111111111111111111111/cpp-registered-win-workspace-"+id);
    bad(QLatin1String("workspace_path"),"D:/runner/wb-native-owner-qa-11111111111111111111111111111111/cpp-registered-win-workspace-22222222222222222222222222222222");
    bad(QLatin1String("workspace_path"),"D:/real-profile/cpp-registered-win-workspace-"+id);
    bad(QLatin1String("workspace_path"),"D:/runner/wb-native-owner-qa-11111111111111111111111111111111/cpp-registered-win-workspace-"+id+":ads");
    bad(QLatin1String("workspace_path"),"D:/runner/wb-native-owner-qa-11111111111111111111111111111111/cpp-registered-win-workspace-"+id+"/");
    bad(QLatin1String("owner_sid"),"not-a-sid");
    bad(QLatin1String("database"),"workbox.db");
    bad(QLatin1String("lease"),".session.lock");
    bad(QLatin1String("database_identity"),"0001:00112233445566778899aabbccddeeff");
    bad(QLatin1String("workspace_identity"),"1:00000000000000000000000000000000");
    bad(QLatin1String("qa_root_identity"),"18446744073709551616:00112233445566778899aabbccddeeff");
    bad(QLatin1String("lease_identity"),"1:ABCDEF0123456789ABCDEF0123456789");
    bad(QLatin1String("database_sha256"),"not-a-digest");
    bad(QLatin1String("lease_sha256"),false);
    bad(QLatin1String("workspace_id"),"00000000000000000000000000000000");
    const QByteArray invalidJson("{invalid");reject(invalidJson,pin(invalidJson));
    const QByteArray oversized(9000,'x');reject(oversized,pin(oversized));
    check(refused==28,"manifest test case inventory changed");
    const auto fixedRoot=root.left(root.lastIndexOf(u'/'));
    const auto runner=QStringLiteral("D:/runner");
    const auto seed=root+QStringLiteral("/fixture.sqlite");
    const auto checkRoute=[&](QString path,bool expected){
        check(isRegisteredWorkspaceReservedRoute(path,fixedRoot,runner)==expected,
              "pure reserved-route classification differs");
    };
    checkRoute(seed,true);
    checkRoute(seed.toUpper(),true);
    checkRoute(seed+QStringLiteral(":ADS"),true);
    checkRoute(QStringLiteral("//?/")+seed,true);
    checkRoute(QStringLiteral("//./")+seed,true);
    checkRoute(seed.mid(runner.size()+1),true);
    checkRoute(fixedRoot+QStringLiteral("/../")+fixedRoot.mid(runner.size()+1)+QStringLiteral("/fixture.sqlite"),true);
    checkRoute(QStringLiteral("D:/other/workspace.json"),true);
    checkRoute(QStringLiteral("--registered-owner-hold"),true);
    checkRoute(QStringLiteral("D:/ordinary/fixture.sqlite"),false);
    checkRoute(QStringLiteral("ordinary/fixture.sqlite"),false);
    checkRoute(QStringLiteral("//not-a-real-server/share/ordinary.sqlite"),false);
    checkRoute(QStringLiteral("D:/ordinary/fixture.sqlite:ADS"),false);
    checkRoute(QStringLiteral("//?/UNC/not-a-real-server/share/ordinary.sqlite"),false);
    check(isRegisteredWorkspaceReservedRoute(seed.mid(3),fixedRoot,QStringLiteral("D:/")),
          "pure local drive-root relative reserved route differs");
    std::cout<<"PASS 15 pure reserved-route cases; no path metadata or network consulted\n";
    std::cout<<"PASS exact canonical manifest + "<<refused<<" refusals; parser only, not Windows path/owner/ACL admission\n";
    return 0;
} catch(const std::exception& e) {
    std::cerr<<e.what()<<'\n';return 1;
}
