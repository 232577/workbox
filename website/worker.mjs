import { analyticsRoute, record, uuid, privateHeaders } from './admin.mjs';
export { SiteMetrics } from './analytics.mjs';
// 固定版本的公开下载入口；不读取、转发访问者的登录信息。
export const releases = Object.freeze([Object.freeze({
  version: "1.0.0",
  tag: "v1.0.0.20261222.1",
  edition: "正式安装版",
  date: "2026-12-22",
  filename: "WorkBox-1.0.0-Setup-x64-20261222-r1.exe",
  size: 135583164,
  sha256: "a1a543c13a9f83ff41392385108d8e28101edc2ce34bb528e69b39efc0b200b3",
  source_commit: "c4609427f0ec9668d44ffa27f3e22c2ea609f786",
  deltas: Object.freeze([]),
}),Object.freeze({
  version: "1.0.0",
  tag: "v1.0.0.20261217.1",
  edition: "正式安装版",
  date: "2026-12-17",
  filename: "WorkBox-1.0.0-Setup-x64-20261217-r1.exe",
  size: 135525624,
  sha256: "ebc78f021fb495f1eab5f4d73b1d6f682040243de1519ced3517296560b15edb",
  source_commit: "6bdc4cfb4ee3110bce0f37c29c65d49300237a47",
  deltas: Object.freeze([]),
}),Object.freeze({
  version: "1.0.0",
  tag: "v1.0.0.20261214.1",
  edition: "正式安装版",
  date: "2026-12-14",
  filename: "WorkBox-1.0.0-Setup-x64-20261214-r1.exe",
  size: 135535374,
  sha256: "c0c192f1e45f6ed0d23d16d841420b1d55be756df02e030a89383c068bfcf9f6",
  source_commit: "46bc52d59d5f11823a14ea99c529d151e7c960ca",
  deltas: Object.freeze([]),
}),Object.freeze({
  version: "1.0.0",
  tag: "v1.0.0.20261211.1",
  edition: "正式安装版",
  date: "2026-12-11",
  filename: "WorkBox-1.0.0-Setup-x64-20261211-r1.exe",
  size: 135510760,
  sha256: "4efb37926fd7d8bfa155350afdb03d01db1250d08caeec05695afc076c2b6c9b",
  source_commit: "f6373aa6bf504249d92f50b74c9fd7679114e666",
  deltas: Object.freeze([]),
}),Object.freeze({
  version: "1.0.0",
  tag: "v1.0.0.20261210.1",
  edition: "正式安装版",
  date: "2026-12-10",
  filename: "WorkBox-1.0.0-Setup-x64-20261210-r1.exe",
  size: 135522945,
  sha256: "b5140cbcd1f1cdf61fb58c689c765a2ca9b67f19547adba7987c87e21e29686a",
  source_commit: "4c767d2e986f2e36c76a4c09b7e5f315b011d7af",
  deltas: Object.freeze([]),
}),Object.freeze({
  version: "1.0.0",
  tag: "v1.0.0.20261208.1",
  edition: "正式安装版",
  date: "2026-12-08",
  filename: "WorkBox-1.0.0-Setup-x64-20261208-r1.exe",
  size: 135520449,
  sha256: "ca9dd74f191aa03f6d37a096a1ec17421771836579416b09b0b613a48c18c348",
  source_commit: "23567488ea9d979924286a038af344202f52f453",
  deltas: Object.freeze([]),
}),Object.freeze({
  version: "1.0.0",
  tag: "v1.0.0.20261207.1",
  edition: "正式安装版",
  date: "2026-12-07",
  filename: "WorkBox-1.0.0-Setup-x64-20261207-r1.exe",
  size: 135503092,
  sha256: "a4c8fa8eff2cd5ceeee5c48d6ae6d9da3dc8fc0a6aa3cdd82a5488fc8155210d",
  source_commit: "4a3cf27d64c202679a41e0f903607465826e4295",
  deltas: Object.freeze([]),
}),Object.freeze({
  version: "1.0.0",
  tag: "v1.0.0.20261205.1",
  edition: "正式安装版",
  date: "2026-12-05",
  filename: "WorkBox-1.0.0-Setup-x64-20261205-r1.exe",
  size: 135488175,
  sha256: "5bdaaed9196f1d25e62c0847f4b7e4e760ea9e87cf49eb8b6160a7c8879b67a2",
  source_commit: "fd7ef72dd431550acabf1d8f22590aa8324bf613",
  deltas: Object.freeze([]),
}),Object.freeze({
  version: "1.0.0",
  tag: "v1.0.0.20261201.1",
  edition: "正式安装版",
  date: "2026-12-01",
  filename: "WorkBox-1.0.0-Setup-x64-20261201-r1.exe",
  size: 135460542,
  sha256: "172cdde615dbc03a3848f7221817535b3229ed3188c3851a2a7115fa16f10db4",
  source_commit: "0a125c91b6b91dfb44fe63182f2f24c41e86b8d6",
  deltas: Object.freeze([]),
}),Object.freeze({
  version: "1.0.0",
  tag: "v1.0.0.20261130.9010",
  edition: "正式安装版",
  date: "2026-11-30",
  filename: "WorkBox-1.0.0-Setup-x64-20261130-r9010.exe",
  size: 135451612,
  sha256: "47714111bfc18e4a10caa98094d725e4b41ce7aea131e5556c14a55b56228ab7",
  source_commit: "9038fd341ceba42cf1b08042465652c4e1509443",
  deltas: Object.freeze([Object.freeze({"from_tag": "v1.0.0.20261130.9009", "to_tag": "v1.0.0.20261130.9010", "name": "WorkBox-1.0.0-Delta-x64-20261130-r9009-to-20261130-r9010.wbdelta", "size": 16314850, "sha256": "63a963d14f7928f1dc832bfe152fdb205c675604a59842dab6037c1fe1ab40b1", "url": "https://github.com/232577/workbox/releases/download/v1.0.0.20261130.9010/WorkBox-1.0.0-Delta-x64-20261130-r9009-to-20261130-r9010.wbdelta", "state": "uploaded"})]),
}),Object.freeze({
  version: "1.0.0",
  tag: "v1.0.0.20261130.9009",
  edition: "正式安装版",
  date: "2026-11-30",
  filename: "WorkBox-1.0.0-Setup-x64-20261130-r9009.exe",
  size: 135448388,
  sha256: "c6a0ce73bfb5359da4826829071da023a32da438e1a5d438790a947df3f5aca7",
  source_commit: "b7bcf8d241f86196d1f181269825763be84d4c77",
  deltas: Object.freeze([
    Object.freeze({"from_tag": "v1.0.0.20261127.1", "to_tag": "v1.0.0.20261130.9009", "name": "WorkBox-1.0.0-Delta-x64-20261127-r1-to-20261130-r9009.wbdelta", "size": 16337941, "sha256": "e7282b086f225d23e9510476f3560c782a2ffb0797ef56b52cce3219379f8e67", "url": "https://github.com/232577/workbox/releases/download/v1.0.0.20261130.9009/WorkBox-1.0.0-Delta-x64-20261127-r1-to-20261130-r9009.wbdelta", "state": "uploaded"}),
  ]),
}),Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261127.1',
  edition: '正式安装版',
  date: '2026-11-27',
  filename: 'WorkBox-1.0.0-Setup-x64-20261127-r1.exe',
  size: 135383448,
  sha256: '8ea22c95236e80704bab822b93b90d2d8631c977f7f26c7eefddc14c5ec3503d',
  source_commit: '95d096a750b68337d0d78a280fb325ec3b2c5de5',
  deltas: Object.freeze([
    Object.freeze({"from_tag":"v1.0.0.20261126.3","to_tag":"v1.0.0.20261127.1","name":"WorkBox-1.0.0-Delta-x64-20261126-r3-to-20261127-r1.wbdelta","size":16258314,"sha256":"1cf9d0d6d0dc9fbc5b3ed2f4f7e18fd47d2ed1876b578a82a10348b407766d0f","url":"https://github.com/232577/workbox/releases/download/v1.0.0.20261127.1/WorkBox-1.0.0-Delta-x64-20261126-r3-to-20261127-r1.wbdelta","state":"uploaded"}),
  ]),
}),Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261126.3',
  edition: '正式安装版',
  date: '2026-11-26',
  filename: 'WorkBox-1.0.0-Setup-x64-20261126-r3.exe',
  size: 135321834,
  sha256: 'ad9de3836fa454497c8aa2f64fe63457dae7a9466492a1cde9077bbc6361eaf7',
  source_commit: '711cb675da7423c6ccae77a26a191d744ef54e81',
  deltas: Object.freeze([
    Object.freeze({"from_tag":"v1.0.0.20261126.2","to_tag":"v1.0.0.20261126.3","name":"WorkBox-1.0.0-Delta-x64-20261126-r2-to-20261126-r3.wbdelta","size":16196928,"sha256":"feba1ec742af10e034387a727935a9f94c81b97a83e2be40b799d6ddea55b55d","url":"https://github.com/232577/workbox/releases/download/v1.0.0.20261126.3/WorkBox-1.0.0-Delta-x64-20261126-r2-to-20261126-r3.wbdelta","state":"uploaded"}),
  ]),
}),Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261126.2',
  edition: '正式安装版',
  date: '2026-11-26',
  filename: 'WorkBox-1.0.0-Setup-x64-20261126-r2.exe',
  size: 135297929,
  sha256: 'd073fe2361c9c40148e4408e351646e5d0e28e4a6212a3e2e66a3523631254bd',
  source_commit: '327ba5ade2a8a71ac8b045bfea15569772842a49',
  deltas: Object.freeze([
    Object.freeze({"from_tag":"v1.0.0.20261126.1","to_tag":"v1.0.0.20261126.2","name":"WorkBox-1.0.0-Delta-x64-20261126-r1-to-20261126-r2.wbdelta","size":16189421,"sha256":"a03fdec9dc4e86a914d0cd60628265f9fee6dc6b7a07259d5672ef53a411e725","url":"https://github.com/232577/workbox/releases/download/v1.0.0.20261126.2/WorkBox-1.0.0-Delta-x64-20261126-r1-to-20261126-r2.wbdelta","state":"uploaded"}),
  ]),
}),Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261126.1',
  edition: '正式安装版',
  date: '2026-11-26',
  filename: 'WorkBox-1.0.0-Setup-x64-20261126-r1.exe',
  size: 135246058,
  sha256: 'a678d21cdd1a51582a0b8273b55d5748dbffa2a43864b41d59fc5923314295bb',
  source_commit: '03d7b85bf22c309aacb0b6e4fd348377eea1163f',
}),Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261125.2',
  edition: '正式安装版',
  date: '2026-11-25',
  filename: 'WorkBox-1.0.0-Setup-x64-20261125-r2.exe',
  size: 135264533,
  sha256: '04d5a420c363a8ad19f028ab21e86596c2e7088fe0183a8e952164ee9c21463b',
  source_commit: 'd337659261024ad3634154f75da26bcb49ac5a2c',
}),Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261125.1',
  edition: '正式安装版',
  date: '2026-11-25',
  filename: 'WorkBox-1.0.0-Setup-x64-20261125-r1.exe',
  size: 47961533,
  sha256: 'ad935dd19d3e2717605492d5d1b9d1212aa3895a26a924eb02d534ff5bb5d295',
  deltas: Object.freeze([
    Object.freeze({"from_tag":"v1.0.0.20261124.1","to_tag":"v1.0.0.20261125.1","name":"WorkBox-1.0.0-Delta-x64-20261124-r1-to-20261125-r1.wbdelta","size":15330920,"sha256":"916b2cf2a34e632a81c30b49e19b1201ed02276938f00fadc3c590df134ab539","url":"https://github.com/232577/workbox/releases/download/v1.0.0.20261125.1/WorkBox-1.0.0-Delta-x64-20261124-r1-to-20261125-r1.wbdelta","state":"uploaded"}),
    Object.freeze({"from_tag":"v1.0.0.20261124.2","to_tag":"v1.0.0.20261125.1","name":"WorkBox-1.0.0-Delta-x64-20261124-r2-to-20261125-r1.wbdelta","size":15330917,"sha256":"e19feed00bc4f3d3b5c17adcc3fd1e730e7db5c795a28c72ada7bdf5e1bc0e89","url":"https://github.com/232577/workbox/releases/download/v1.0.0.20261125.1/WorkBox-1.0.0-Delta-x64-20261124-r2-to-20261125-r1.wbdelta","state":"uploaded"}),
  ]),
}),Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261124.2',
  edition: '正式安装版',
  date: '2026-11-24',
  filename: 'WorkBox-1.0.0-Setup-x64-20261124-r2.exe',
  size: 47964803,
  sha256: 'c43afd00f6a9b48698268115651f08a86e444638163ec12071844225dbce44c8',
  deltas: Object.freeze([
    Object.freeze({"from_tag": "v1.0.0.20261123.1", "to_tag": "v1.0.0.20261124.2", "name": "WorkBox-1.0.0-Delta-x64-20261123-r1-to-20261124-r2.wbdelta", "size": 15329267, "sha256": "e39f08e6a837b47f4745532fcd308d8dcb7611362cfd4515aed7c2c5f779733f", "url": "https://github.com/232577/workbox/releases/download/v1.0.0.20261124.2/WorkBox-1.0.0-Delta-x64-20261123-r1-to-20261124-r2.wbdelta", "state": "uploaded"}),
    Object.freeze({"from_tag": "v1.0.0.20261124.1", "to_tag": "v1.0.0.20261124.2", "name": "WorkBox-1.0.0-Delta-x64-20261124-r1-to-20261124-r2.wbdelta", "size": 15329268, "sha256": "1a9ba822ad338ed43dfb99d3ea7a84df6f1cbcaf71cfdab61b40b4931cf76265", "url": "https://github.com/232577/workbox/releases/download/v1.0.0.20261124.2/WorkBox-1.0.0-Delta-x64-20261124-r1-to-20261124-r2.wbdelta", "state": "uploaded"}),
  ]),
}),Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261124.1',
  edition: '正式安装版',
  date: '2026-11-24',
  filename: 'WorkBox-1.0.0-Setup-x64-20261124-r1.exe',
  size: 47966278,
  sha256: '19cf7076dc2ba0c18dc11d008c938fe6b14adc3c413b3d14769fd6b1309b6872',
}),Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261123.1',
  edition: '正式安装版',
  date: '2026-11-23',
  filename: 'WorkBox-1.0.0-Setup-x64-20261123-r1.exe',
  size: 47963748,
  sha256: '0074fb031707d619bc294cdff12454f8e8dc8dfbca66ae184b97dff88d894dfa',
}),Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261120.2',
  edition: '正式安装版',
  date: '2026-11-20',
  filename: 'WorkBox-1.0.0-Setup-x64-20261120-r2.exe',
  size: 47955414,
  sha256: '01b3524ed03da757b46312c4496b4c6ea5804a3da96ba9e19c49b7cf96638803',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261120.1',
  edition: '正式安装版',
  date: '2026-11-20',
  filename: 'WorkBox-1.0.0-Setup-x64-20261120-r1.exe',
  size: 47949074,
  sha256: '8b347731061a9f1a81585c2296a9cf756e4c62eeb53dc887c7005e144e8b0366',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261116.1',
  edition: '正式安装版',
  date: '2026-11-16',
  filename: 'WorkBox-1.0.0-Setup-x64-20261116-r1.exe',
  size: 47442596,
  sha256: 'fcc0ba390b4d057be8f42eb4cb9b0516fc7d694a4051777f1e90b18dc73e0694',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261113.2',
  edition: '正式安装版',
  date: '2026-11-13',
  filename: 'WorkBox-1.0.0-Setup-x64-20261113-r2.exe',
  size: 40841667,
  sha256: 'dfc965b73f2d26e081f16d813e839bf729a79020ee2b5e4ae8b1190210f7d314',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261113.1',
  edition: '正式安装版',
  date: '2026-11-13',
  filename: 'WorkBox-1.0.0-Setup-x64-20261113-r1.exe',
  size: 42422935,
  sha256: 'fb6c2b5f29df4af3b6858d79676d9e2cce2310b6f00e16971a78d190fa34c19d',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261112.4',
  edition: '正式安装版',
  date: '2026-11-12',
  filename: 'WorkBox-1.0.0-Setup-x64-20261112-r4.exe',
  size: 39415647,
  sha256: 'bf45029cab5b7a67b0c88deba0df0a5514ee5482e265fd8b5d83340c938013ed',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261112.3',
  edition: '正式安装版',
  date: '2026-11-12',
  filename: 'WorkBox-1.0.0-Setup-x64-20261112-r3.exe',
  size: 39405750,
  sha256: '1865219068cebf810d47e5da074cef21585a6cce193025247af40abf94c88ee8',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261112.2',
  edition: '正式安装版',
  date: '2026-11-12',
  filename: 'WorkBox-1.0.0-Setup-x64-20261112-r2.exe',
  size: 42280123,
  sha256: '719baaa47e3ba7feeb29d0574565785a15880a03242ba5a9ac1e86832837ec23',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261112.1',
  edition: '正式安装版',
  date: '2026-11-12',
  filename: 'WorkBox-1.0.0-Setup-x64-20261112-r1.exe',
  size: 42279986,
  sha256: '917d04327cfc75e7599b3ff0b05503913ad19310dc54cf9b80ca3a0a320055e4',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261111.1',
  edition: '正式安装版',
  date: '2026-11-11',
  filename: 'WorkBox-1.0.0-Setup-x64-20261111-r1.exe',
  size: 42282708,
  sha256: 'aac9e27652139630657a7ab79d502d15aabd06e44c8e5aee820507dfdf071e80',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261109.7',
  edition: '正式安装版',
  date: '2026-11-09',
  filename: 'WorkBox-1.0.0-Setup-x64-20261109-r7.exe',
  size: 42226464,
  sha256: '240a816e8c5049e028060994002a5907ba59c58762ac6ff10c89eb4ce8f2d855',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261109.6',
  edition: '正式安装版',
  date: '2026-11-09',
  filename: 'WorkBox-1.0.0-Setup-x64-20261109-r6.exe',
  size: 42200403,
  sha256: 'fb731518fd5e9ddd83aa6ec2bf96f5e41a3b76bf92f5e1fc5cbdc7020a00f304',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261109.5',
  edition: '正式安装版',
  date: '2026-11-09',
  filename: 'WorkBox-1.0.0-Setup-x64-20261109-r5.exe',
  size: 42195578,
  sha256: 'cebcb7550a040df1b6b594491188b17525f9bfa11ee8dd1ada54e2467ccdc6ba',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261109.4',
  edition: '正式安装版',
  date: '2026-11-09',
  filename: 'WorkBox-1.0.0-Setup-x64-20261109-r4.exe',
  size: 40662142,
  sha256: '745931fb42979eda910f76a4bbf0a9462c9d32e95679b1776d2a5b4274cd4220',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261109.2',
  edition: '正式安装版',
  date: '2026-11-09',
  filename: 'WorkBox-1.0.0-Setup-x64-20261109-r2.exe',
  size: 40639450,
  sha256: '4d6525f5c8fe336a6c81d67248cb37ae2f0a355337991a54392cc8a30acffa43',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261109.1',
  edition: '正式安装版',
  date: '2026-11-09',
  filename: 'WorkBox-1.0.0-Setup-x64-20261109-r1.exe',
  size: 40624926,
  sha256: 'a8a7f9ac597900b52adacb6f1a8188d25309b88abc5c40c0af77bad473727524',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261106.1',
  edition: '正式安装版',
  date: '2026-11-06',
  filename: 'WorkBox-1.0.0-Setup-x64-20261106-r1.exe',
  size: 40613745,
  sha256: 'bbdf096bb8929f5129b05df81387cb7a947fb5af15ec96badcbad7edd5f06969',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261105.3',
  edition: '正式安装版',
  date: '2026-11-05',
  filename: 'WorkBox-1.0.0-Setup-x64-20261105-r3.exe',
  size: 40609504,
  sha256: '533387b71a3ae6ddbb313a3c3a793d8a46d65ed3640cae624f7e40154af5059a',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261105.2',
  edition: '正式安装版',
  date: '2026-11-05',
  filename: 'WorkBox-1.0.0-Setup-x64-20261105-r2.exe',
  size: 40620146,
  sha256: 'b60fe41773d7781d79fb9ef06657240445f289837a461f30083fc8286f4af616',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261105.1',
  edition: '正式安装版',
  date: '2026-11-05',
  filename: 'WorkBox-1.0.0-Setup-x64-20261105-r1.exe',
  size: 40622040,
  sha256: 'a468a966befb8863e132d3510991fc715f8aa6938d7e1115388a8c70ef1e4537',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261104.3',
  edition: '正式安装版',
  date: '2026-11-04',
  filename: 'WorkBox-1.0.0-Setup-x64-20261104-r3.exe',
  size: 39895769,
  sha256: 'b4ed8821dea9a07aefde37dd5967940b6aa35e9768bbedd3e488db237b569019',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261104.2',
  edition: '正式安装版',
  date: '2026-11-04',
  filename: 'WorkBox-1.0.0-Setup-x64-20261104-r2.exe',
  size: 39888489,
  sha256: 'f369cdee7e7f86a730440ce433e92c9d07f665bd5e7cb46b15033447460194d5',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261103.5',
  edition: '正式安装版',
  date: '2026-11-03',
  filename: 'WorkBox-1.0.0-Setup-x64-20261103-r5.exe',
  size: 38425694,
  sha256: '7ededf3d1a844bd9fc595697650dd7d1f8e8867dcf0c600b74a389714c9f2179',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261103.4',
  edition: '正式安装版',
  date: '2026-11-03',
  filename: 'WorkBox-1.0.0-Setup-x64-20261103-r4.exe',
  size: 38427656,
  sha256: '8ba1ca559be45ffe007cb4d2ff8571ac5227017f7735d568088697236610ae53',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261103.3',
  edition: '正式安装版',
  date: '2026-11-03',
  filename: 'WorkBox-1.0.0-Setup-x64-20261103-r3.exe',
  size: 38410914,
  sha256: '590d0337091c1aae91c945d3ec206f2e5fbff4fb102d30b7b42670733380a36f',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261103.2',
  edition: '正式安装版',
  date: '2026-11-03',
  filename: 'WorkBox-1.0.0-Setup-x64-20261103-r2.exe',
  size: 38413646,
  sha256: '2a0ecc51895e7986f43a0e257ffeab16fafe747daa3dcbb34fd0ef949e0a0943',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261103.1',
  edition: '正式安装版',
  date: '2026-11-03',
  filename: 'WorkBox-1.0.0-Setup-x64-20261103-r1.exe',
  size: 38416001,
  sha256: '82538102216e692820b7e104b31372e9ef2b36864096758bd45d7f81da27ccda',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261102',
  edition: '正式安装版',
  date: '2026-11-02',
  filename: 'WorkBox-1.0.0-Setup-x64-20261102.exe',
  size: 39784180,
  sha256: '7760e997ded567dd5c1aec4435f023b82b64664ae757e249568999aac4f690fc',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261030',
  edition: '正式安装版',
  date: '2026-10-30',
  filename: 'WorkBox-1.0.0-Setup-x64-20261030.exe',
  size: 39721105,
  sha256: '15d2d54cd8c43709f33f460358f04b01542bdc1f041d874b49b76c871326e767',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0-enhanced-types.20261029',
  edition: '增强版 · 项目类型统计',
  date: '2026-10-29',
  filename: 'WorkBox-1.0.0-Enhanced-Types-20261029-Setup-x64.exe',
  size: 39706402,
  sha256: 'f564009fc178b35580e93c854dda320633d7e6bade2524e51240d6455fe3566d',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0-enhanced-sidebar.20261029',
  edition: '增强版 · 侧栏图标对齐',
  date: '2026-10-29',
  filename: 'WorkBox-1.0.0-Enhanced-Sidebar-20261029-Setup-x64.exe',
  size: 39685611,
  sha256: '7f04ad22dbb30dc61eaa1f2149ad6c65dcca7044e18b9b4fbb3ed21d11d01a5a',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0-enhanced-layout.20261029',
  edition: '增强版 · 导航布局修正',
  date: '2026-10-29',
  filename: 'WorkBox-1.0.0-Enhanced-Layout-20261029-Setup-x64.exe',
  size: 39687979,
  sha256: '45fc221a8f6e70c7269ed0e2bfceb5080f9e27641197c927c8db0617f82e2f17',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0-enhanced-workbench.20261029',
  edition: '增强版 · 工作台与项目管理',
  date: '2026-10-29',
  filename: 'WorkBox-1.0.0-Enhanced-Workbench-20261029-Setup-x64.exe',
  size: 39680913,
  sha256: '4e6dbe36faf3920ef637e0deca797950b596b72cc6f893bc9e78e302d0c5b548',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0-enhanced-fluent.20261028',
  edition: '增强版 · Fluent 控件与长名称阅读',
  date: '2026-10-28',
  filename: 'WorkBox-1.0.0-Enhanced-Fluent-20261028-Setup-x64.exe',
  size: 39666409,
  sha256: '4c5c09b1e7c2d0599a8e3c9cd1887a5449559bbbcf82fe35ff7a41513d53a2f2',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0-enhanced-ui.20261028',
  edition: '增强版 · 双主题界面',
  date: '2026-10-28',
  filename: 'WorkBox-1.0.0-Enhanced-UI-20261028-Setup-x64.exe',
  size: 37655551,
  sha256: '09a30ba343ad48f7f50e24f8423de44c7ecdcee385be260109d8ad237dc0afa3',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0-enhanced.20261028',
  edition: '增强版 · 首次引导与通用模式',
  date: '2026-10-28',
  filename: 'WorkBox-1.0.0-Enhanced-20261028-Setup-x64.exe',
  size: 35542595,
  sha256: '4eb62d51a2e00777e3e4ad393268b38bf3c6232df7a1b338f9af586cbf4c642b',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0-enhanced.20261027',
  edition: '增强版',
  date: '2026-10-27',
  filename: 'WorkBox-1.0.0-Enhanced-20261027-Setup-x64.exe',
  size: 35531055,
  sha256: 'a01018e5d0b9c866ce77c33b26a142cec524f9dd2b9a42c125a50a82a29645c8',
}), Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0',
  date: '2026-10-26',
  filename: 'WorkBox-1.0.0-Setup-x64.exe',
  size: 35436529,
  sha256: 'ad5025a6ca868609cbff621ed2ee6225c635626d50a0e5b25eda357695a859d8',
})]);
export const release = releases[0];

function deltaBuildKey(tag) {
  if(typeof tag !== 'string') throw new Error('Invalid delta tag');
  const match=/^v1\.0\.0\.(20[0-9]{2})([0-9]{2})([0-9]{2})(?:\.([1-9][0-9]{0,3}))?$/.exec(tag);
  if(!match) throw new Error('Invalid delta tag');
  const year=Number(match[1]), month=Number(match[2]), day=Number(match[3]);
  const value=new Date(Date.UTC(year,month-1,day));
  if(value.getUTCFullYear()!==year || value.getUTCMonth()!==month-1 || value.getUTCDate()!==day)
    throw new Error('Invalid delta date');
  return [year*10000+month*100+day,Number(match[4]||0)];
}

function optionalDeltaAsset(item, delta) {
  if(delta===null || typeof delta!=='object' || Array.isArray(delta)) throw new Error('Invalid delta descriptor');
  const fields=['from_tag','to_tag','name','size','sha256','url','state'];
  if(Object.keys(delta).length!==fields.length || !fields.every(key=>Object.hasOwn(delta,key)))
    throw new Error('Invalid delta fields');
  const old=deltaBuildKey(delta.from_tag), next=deltaBuildKey(delta.to_tag);
  if(delta.to_tag!==item.tag || !(next[0]>old[0] || (next[0]===old[0] && next[1]>old[1])))
    throw new Error('Invalid delta versions');
  const suffix=key=>String(key[0])+(key[1]?`-r${key[1]}`:'');
  const name=`WorkBox-1.0.0-Delta-x64-${suffix(old)}-to-${suffix(next)}.wbdelta`;
  const url=`https://github.com/232577/workbox/releases/download/${item.tag}/${name}`;
  if(delta.name!==name || delta.url!==url || delta.state!=='uploaded'
      || !Number.isSafeInteger(delta.size) || delta.size<2 || delta.size>=item.size || delta.size>256*1024*1024
      || typeof delta.sha256!=='string' || !/^[0-9a-f]{64}$/.test(delta.sha256))
    throw new Error('Invalid delta asset');
  return {name,size:delta.size,state:'uploaded',digest:`sha256:${delta.sha256}`,browser_download_url:url};
}

export function releaseAssets(item) {
  const full={name:item.filename,size:item.size,state:'uploaded',digest:`sha256:${item.sha256}`,
    browser_download_url:`https://github.com/232577/workbox/releases/download/${item.tag}/${item.filename}`};
  // 可选目录缺失、格式错误或来源重复时只关闭增量，完整包始终保持兼容。
  if(!Array.isArray(item.deltas) || item.deltas.length>100) return [full];
  const assets=[], names=new Set();
  for(const delta of item.deltas) {
    let asset;
    try { asset=optionalDeltaAsset(item,delta); } catch { continue; }
    if(names.has(asset.name)) return [full];
    names.add(asset.name);assets.push(asset);
  }
  return [full,...assets];
}

const safeHeaders = { 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'strict-origin-when-cross-origin' };
const transientDownloadStatuses = new Set([408, 429, 500, 502, 503, 504]);

async function discardDownloadBody(response) {
  try {
    await response.body?.cancel();
  } catch {
    // Cleanup failure must not replace the retry or validation result.
  }
}

async function videoResponse(request, env) {
  // 静态资源路径在实际环境未声明范围能力，显式处理有限大小的教程视频。
  const sourceHeaders = new Headers(request.headers);
  sourceHeaders.delete('Range'); sourceHeaders.delete('If-Range');
  const source = await env.ASSETS.fetch(new Request(request.url, {method:request.method, headers:sourceHeaders}));
  if(source.status!==200) return source;
  const headers = new Headers(source.headers);
  headers.set('Accept-Ranges','bytes');
  let range=request.headers.get('Range');
  const ifRange=request.headers.get('If-Range');
  if(ifRange && ifRange!==headers.get('ETag') && ifRange!==headers.get('Last-Modified')) range=null;
  if(request.method==='HEAD' || !range) return new Response(request.method==='HEAD'?null:source.body,{headers});
  const bytes=await source.arrayBuffer();
  const size=bytes.byteLength;
  if(size>25*1024*1024) return new Response('视频文件过大。',{status:502,headers:safeHeaders});
  const match=/^bytes=(\d*)-(\d*)$/.exec(range);
  let start=0,end=size-1;
  if(match && match[1]) {start=Number(match[1]);if(match[2])end=Math.min(Number(match[2]),end);}
  else if(match && match[2]) start=Math.max(0,size-Number(match[2]));
  if(!match || (!match[1]&&!match[2]) || !Number.isSafeInteger(start) || !Number.isSafeInteger(end)
      || start<0 || start>=size || end<start) {
    return new Response(null,{status:416,headers:{...safeHeaders,'Content-Range':`bytes */${size}`}});
  }
  headers.delete('Content-Encoding');
  headers.set('Content-Range',`bytes ${start}-${end}/${size}`);
  headers.set('Content-Length',String(end-start+1));
  return new Response(bytes.slice(start,end+1),{status:206,headers});
}

function unavailable(source) {
  return new Response(`<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>下载暂时不可用 · 工作箱</title><h1>下载暂时不可用</h1><p>请稍后重试，或使用 <a href="${source}">GitHub 备用下载</a>。</p><p><a href="/">返回工作箱下载页</a></p></html>`, {
    status: 502,
    headers: { ...safeHeaders, 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' },
  });
}

export async function handleRequest(request, env, fetcher = fetch, context = null) {
  const url = new URL(request.url);
  const { pathname } = url;
  if(pathname.startsWith('/api/')) return analyticsRoute(request,env);
  if (!['GET', 'HEAD'].includes(request.method)) {
    return new Response('仅支持 GET 和 HEAD。', { status: 405, headers: { ...safeHeaders, Allow: 'GET, HEAD' } });
  }
  if (pathname === '/updates/stable.json') {
    const metadata = {
      tag_name: release.tag, draft: false, prerelease: false,
      html_url: `https://github.com/232577/workbox/releases/tag/${release.tag}`,
      body: `WorkBox ${release.version} 正式安装版 · ${release.date}。来源提交 ${release.source_commit}。已交付的项目在原站重新进入「待制作」时，可在看板选择重做。取消不改动旧项目；确认后新建独立项目和工作目录，保留原交付记录和归档。修正从既有正式安装版升级时对旧运行库的识别。修复同一账号在另一台电脑或网页办结后，部分已有匹配项目仍留在「待开发」或「待交付」的问题。核实后显示「网页已完成」，仍可在「全部」查看，不要求补文件，不新增本机交付记录，也不重复提交原站。在别处完成且已由原站核实的项目显示「网页已完成」，从待开发清单、待完成计数和待开发导出中移出，仍可在「全部」查看。整批总数不变，不需要补传文件，也不新增本地交付记录或向原站重复提交。原站核实退回后，项目恢复到相应列表。拖入 Word、PDF 或 ZIP 时，保留真实版本号和任务编号，只忽略可确认的冗余序号、备注及重复下载后缀。无法唯一确定时提示选择，取消不收件、不新建项目。原站项目从 V1.0 改为 V2.0 后，明确标为旧版的材料不会自动归入新版。无文件项目可以明确确认交付，默认取消。确认仅记在本机，不上传、不归档、不清理，也不计入实际文件交付。已匹配的本人材料任务在网页上完成后，工作箱可以同步该状态，不需要补传文件，也不新增本地交付记录。处理中项目在网页改名后仍归入原项目。若改名与完成发生在两次同步之间且新标题从未同步，不自动判定完成。工作副本回收默认关闭。仅在确认是列表序号时，才从显示和复制的项目名中去除，原站任务编号不变。拉取项目不再自动开工。复制待开发项目名后，本机先改为「开发中」，再在已核对账号和绑定任务后将原站置为「进行中」。关闭详情回到看板时保持滚动位置。交付反馈不再把看板往下推。交付后只更新相关项目，上方项目位置不变，下方项目补位。待开发和待交付显示批次总项数。界面字号可在 85% 至 110% 间连续调节，三栏滚动条预留宽度一致。原站页面加载失败或显示异常时，可在 WorkBox 窗口重新加载，不必退出工作箱。待开发、待交付、已完成按三栏显示，批次进度在看板内查看。单击只选中项目，双击或按 Enter 打开详情。详情打开后，单击另一个项目即可切换。点击空白处或按 Esc 回到看板原阅读位置。待开发项目显示从「原站」同步的紧急程度。在「高级设置」打开自动登录入口，输入账号和密码，点「保存并登录」。登录信息保存在 Windows 凭据管理器。要切换账号，可在同一入口填写另一组账号和密码。支持从同一行识别多个编号项目，并保留原站任务编号。Word 文件名可省略已识别的列表序号；匹配唯一且没有版本冲突时，可在项目旁点「交付」。原站窗口支持最小化。从顶部「团队交件」登录「原站」。办公室账号未登录时，本人材料待办会自动同步到个人项目，也可手动刷新。重复同步沿用已有原站编号，同名任务先按编号核对。在个人项目确认交付后，工作箱先完成本机归档，再提交同一任务的材料状态并读回「材料完成」，Word 原件保留在本机。个人交付无需登录办公室服务。核实同一编号的材料完成状态后，原站页面会尝试刷新本人待办，保留「只看我的」并收起「已完成」。将原件交给办公室同事时，请登录办公室服务，核对两个账号并沿用团队交件流程。批量交付前可核对项目清单，多选时可在文件区预览所选项目。右击已选项目可批量修改状态或删除，操作结束后统一刷新清单。Windows NTFS 收录、旧稿留存与交付归档会保留并校验命名数据流。单个文件收录失败时会显示具体原因。从 11 月 26 日 r1 起，工作站可从“高级设置 → 检查更新”获取后续版本。本次更新提供完整安装包，不提供增量包。11 月 25 日 r1 等支持内置检查的旧个人版可从“高级设置 → 检查更新”主动检查一次。团队预览版和 11 月 25 日 r2 的内置检查受限。重装或升级时，请退出工作箱，再手动运行工作站完整安装包，选择原安装目录。此次升级只更新桌面程序，办公室服务器由管理员单独维护。升级前备份 data、工作和归档目录以及全部已登记历史文稿目录。\n\n沿用的工作规则\n项目右键菜单可直接选择「待开发」「开发中」「待交付」。待交付项目使用独立的「确认交付…」。打开交付弹窗时，默认焦点在「确认交付」。Enter 或小键盘 Enter 确认当前选择，Esc 取消。用 Tab 切到「取消」后，按 Enter 也可取消。下拉列表展开时，Enter 只选择版本。待核对的 ZIP 不能确认交付。项目清单直接支持 Ctrl 点选增减项目、Shift 点选或按方向键连选、Ctrl+A 全选当前结果。清单顶部也有「全选」。选中至少两个项目后，从清单顶部打开「批量操作」。操作弹层保留窗口大小、清单滚动位置和分栏宽度。选中多个待交付项目后可批量交付。全部材料校验通过后，一次写入交付记录并更新项目状态。点击「今日工作量」会刷新交付记录和顶部计数，已在该页时也可再次点击刷新。文件列表支持复制文件和拖出副本。项目清单按 Ctrl+C 复制所选项目名，多选时每个项目一行。已交付项目隐藏名称前的加急前缀，保留加急标记。改名后仍归原批次，保留当前批次筛选和搜索条件。同名合并后沿用保留项目的工作目录。具备独立的同盘恢复位置时，原项目目录移入该位置。「今日工作量」日期控件的留白点击与滚轮操作保留当前日期和交付记录。仍可使用原生日历选择、键盘输入或粘贴完整日期。项目按首次新增日期选择某天或时间段，与状态组合筛选；重复收件不改变日期。名单窗口关闭后重新打开，读屏可继续读取完整控件与结果。全量升级将已核验的旧运行库移入可恢复历史，避免旧库混入新程序；未知文件或未完成的恢复事务会阻止覆盖。工作台整理了低频入口：名单核对、检查更新进入按用途分组的“高级设置”原生菜单。常用收件、项目筛选与导出继续直达，忙碌取消、错误、筛选提示、后台运行与退出保留。此次入口调整不改变原数据、材料、交付事实和工作量规则，历史版本继续保留。先按状态、类型、首次新增日期和批次筛选，再打开“导出项目表”，选择“当前筛选结果”。选中项目后，从同一菜单选择「导出所选项目」。两种范围适用于全部项目状态，两项都显示项目数。未选项目时「导出所选项目」不可用。首次新增日期不随重复收件或状态变更改变。Excel 包含名称、状态、类型、首次新增日期、收件批次编号、加急、截止日期、备注和范围说明。原单列待开发名单继续保留：先选择“待开发”，再打开“导出项目表”菜单，选择“全部待开发名单（仅名称）”。导出可取消，不改变项目和材料。误建项目改名并确认合并后，原建项批次不会被新收件批次遮住，两个批次都可查到这个项目。之前已合并的项目，刷新即可恢复原批次，无须重做合并。连续合并同样适用；同批按项目只计一次，首次新增日期沿用保留项目，不改写历史材料和交付记录。同时包含最新恢复阻断、嵌套 ZIP 归属和桌面队列修复：恢复待处理时暂停存储写入；嵌套已登记项目的 ZIP 不串入父项目；主列表读取失败保留上次结果并可重试，任务队列不会卡住。已有历史关联和交付事实不自动改写。统一立方体与白色 W 标志。悬浮窗默认 48×48 逻辑像素，右键可选 32、40、48、56、64，重启保留尺寸；保存失败时保持原尺寸。应用、托盘、工作台和网页图标同源，保留拖放、点击打开与窗口恢复。批量选择后，可在已选项目的右键菜单中统一“标记加急”或“取消加急”。菜单显示所选数量，操作对象固定为打开菜单时的选择；混合加急状态也可一次统一设置。单选和右击未选项目仍只处理当前项目，多选菜单中的单项操作继续只作用于“当前项目”。文字项目列表支持 APP 名称；已登记项目的文件、ZIP 和目录可带下划线后的任意附注，完整项目名优先。匹配统一项目名末尾 APP 前的空白和大小写，保留原显示名、编号和工作目录。新项目名称不会按任意附注自动裁剪；历史同名编号、已归档或已删除项目仍需核对，不自动合并。保留 Studio 与名单核对，恢复窗口位置与最大化状态，保持模态窗口优先和悬浮入口可用。全局快捷键默认关闭，可在工作设置中启用。保留四项修复：批量选择项目时减少重复读取；ZIP 或待核对信息读取失败后清单与详情保持同步，不可用详情清空并保留重试提示；项目搜索最多 1000 个字符；退出时保存设置或升级时备份数据库失败后，已启用的全局快捷键仍可使用。r6 优化项目较多时的搜索、筛选和项目切换，减少重复刷新与 ZIP 列表查询。顶部横向导航提供“项目”和“今日工作量”，搜索和筛选入口位于项目清单上方。先选择“待开发”，再打开“导出项目表”菜单，选择“全部待开发名单（仅名称）”，沿用原待开发“导出名单”功能，将未归档、未删除且尚未核实网页完成的待开发项目写入 Excel，只有“项目名称”一列，每个项目一行。搜索和筛选只影响当前清单。导出文件保存前复核目标位置，覆盖时校验已确认的文件。待开发、待交付、已完成按三栏显示，批次进度在看板内查看。单击只选中项目，双击或按 Enter 打开详情。点击空白处或按 Esc 回到看板原阅读位置。批次编号后显示待完成与总数。5 个项目中有 1 个进入待交付，显示“待完成4，共5”；1 个项目进入待交付，显示“待完成0，共1”。待完成只计尚未核实网页完成的待开发和开发中项目。选择批次可查看待交付、已交付和网页已完成明细。待完成按整批项目的当前状态统计，个人工作量单独统计。首次新增日期按项目最初进入工作箱的北京时间日期筛选，重复收件不改变日期。工作目录只保留当前文件，旧稿移到同一磁盘上的独立历史区。已有旧稿须明确选择后确认整理，不会按文件名自动清理。归档只包含当前文件，既有交付归档和记录保留。项目沿用四种原项目状态、原排序和一项目一行，一个项目可属于多个批次。交付页保留日期、搜索、各类型数量和全部交付表。支持内置检查的旧个人版和 11 月 26 日 r1 工作站可从高级设置主动检查一次，有新版时选择“更新并重启”。程序下载校验、备份数据库，在原目录安装成功后重新打开。归档分类按最近有效交付的单项目文件数判断，新安装预设恰好 16 个文件归为“可运行”，其他已知数量归为“生成材料”，数量未知时保留原类型。新安装的自动分类默认关闭，升级沿用原配置，旧规则仍按“至少”比较。ZIP 自动交付的独立初始门槛为每项目 4 个实际文件。升级前请备份 data、工作和归档目录及全部已登记历史文稿目录（可能仍在原工作位置）。迁移后核验路径与历史文件可读性。安装包尚无商业代码签名。`,
      assets: releaseAssets(release),
    };
    return new Response(request.method === 'HEAD' ? null : JSON.stringify(metadata), {
      headers: {...safeHeaders, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store'},
    });
  }
  if (pathname === '/healthz') {
    return new Response(request.method === 'HEAD' ? null : JSON.stringify(release), {
      headers: { ...safeHeaders, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' },
    });
  }
  if(pathname.startsWith('/media/') && pathname.endsWith('.mp4')) return videoResponse(request,env);
  if(pathname==='/' || pathname==='/stats' || pathname==='/stats/') {
    url.pathname=pathname==='/' ? '/index.html' : '/stats.html';url.search='';
    const response=await env.ASSETS.fetch(new Request(url,request));
    return new Response(response.body,{status:response.status,headers:{...Object.fromEntries(response.headers),
      ...(pathname==='/' ? {} : privateHeaders)}});
  }
  if (!pathname.startsWith('/download/')) return env.ASSETS.fetch(request);
  const fileRelease = releases.find(item => pathname === `/download/${item.filename}`);
  if (!fileRelease) return new Response('未找到这个版本的安装包。', { status: 404, headers: safeHeaders });
  const source = `https://github.com/232577/workbox/releases/download/${fileRelease.tag}/${fileRelease.filename}`;
  const range = request.headers.get('Range');
  if (range && !/^bytes=(?:\d+-\d*|-\d+)$/.test(range)) {
    return new Response(null, { status: 416, headers: { ...safeHeaders, 'Content-Range': `bytes */${fileRelease.size}` } });
  }
  const downloadId=url.searchParams.get('download');
  if(env.METRICS && request.method==='GET' && !uuid.test(downloadId||'')) {
    url.search='';url.searchParams.set('download',crypto.randomUUID());
    return new Response(null,{status:307,headers:{...safeHeaders,'Cache-Control':'no-store',Location:url.toString()}});
  }
  const headers = new Headers({ Accept: 'application/octet-stream', 'User-Agent': 'WorkBox-Public-Downloads' });
  if (range) headers.set('Range', range);
  if (range && request.headers.has('If-Range')) headers.set('If-Range', request.headers.get('If-Range'));
  let upstream;
  // Retry only transient transport failures, using a fixed query on this trusted asset.
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      upstream = await fetcher(attempt === 0 ? source : `${source}?download=1`, {
        method: request.method, headers, redirect: 'follow',
      });
    } catch {
      if (attempt === 0) continue;
      return unavailable(source);
    }
    if (attempt === 0 && transientDownloadStatuses.has(upstream.status)) {
      await discardDownloadBody(upstream);
      continue;
    }
    break;
  }
  if (upstream.status === 416) {
    await discardDownloadBody(upstream);
    return new Response(null, { status: 416, headers: { ...safeHeaders, 'Content-Range': `bytes */${fileRelease.size}` } });
  }
  const length = upstream.headers.get('Content-Length');
  if (![200, 206].includes(upstream.status)
      || /text\/|json|xml/i.test(upstream.headers.get('Content-Type') || '')
      || (upstream.status === 200 && length !== null && Number(length) !== fileRelease.size)
      || (upstream.status === 206 && !upstream.headers.has('Content-Range'))) {
    await discardDownloadBody(upstream);
    return unavailable(source);
  }
  const output = new Headers({ ...safeHeaders,
    'Content-Type': 'application/octet-stream',
    'Content-Disposition': `attachment; filename="${fileRelease.filename}"`,
    'Accept-Ranges': 'bytes',
    'Cache-Control': env.METRICS ? 'private, no-store' : 'public, max-age=86400, immutable',
  });
  for (const key of ['Content-Length', 'Content-Range', 'ETag', 'Last-Modified']) {
    if (upstream.headers.has(key)) output.set(key, upstream.headers.get(key));
  }
  if(env.METRICS && request.method==='GET' && (!range || /^bytes=0-/.test(range))) {
    // 只记有效下载响应的开始；后续分段和同一标识重试由存储去重。
    const recording=record(request,env,{type:'download_start',id:downloadId});
    if(context?.waitUntil) context.waitUntil(recording);
    else await recording;
  }
  return new Response(request.method === 'HEAD' ? null : upstream.body, { status: upstream.status, headers: output });
}

export default {
  fetch(request, env, context) {
    return handleRequest(request, env, fetch, context);
  },
};
