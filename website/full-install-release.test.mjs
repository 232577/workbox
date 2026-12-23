import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { documents } from './public-documents.test-helper.mjs';
import { handleRequest, release, releases } from './worker.mjs';

const previousR1 = Object.freeze({ version: '1.0.0', tag: 'v1.0.0.20261125.1', edition: '正式安装版',
  date: '2026-11-25', filename: 'WorkBox-1.0.0-Setup-x64-20261125-r1.exe', size: 47961533,
  sha256: 'ad935dd19d3e2717605492d5d1b9d1212aa3895a26a924eb02d534ff5bb5d295' });
const previousSource = '5ececd9e3bef310bf08f9805aa2cd71b70d55e14';

test('公开版本与更新说明不显示原站品牌，保留升级与切换说明', async () => {
  const response = await handleRequest(new Request('https://example.com/updates/stable.json'), {});
  const {body, tag_name} = await response.json();
  assert.equal(tag_name, 'v1.0.0.20261222.1');
  for (const copy of [body, documents['/releases.html'], documents['/guide.html']]) {
    assert.doesNotMatch(copy, /这是家/);
  }
  assert.match(body, /详情打开后，单击另一个项目即可切换/);
  assert.match(body, /完整安装包/);
});

test('r1 offers only its full installer; prior r9010 retains its delta', async () => {
  const offer = await (await handleRequest(new Request('https://example.com/updates/stable.json'), {})).json();
  assert.equal(offer.tag_name, 'v1.0.0.20261222.1');
  assert.match(offer.body, /原站页面.*?重新加载/);
  assert.match(offer.body, /不需要补传文件[^。]*不新增本地交付记录/);
  assert.match(offer.body, /新标题从未同步[^。]*不自动判定完成/);
  assert.deepEqual(release.deltas, []);
  assert.equal(offer.assets.length, 1);
  assert.equal(releases[8].tag, 'v1.0.0.20261201.1');
  assert.match(offer.body, /上方项目位置不变[^。]*下方项目补位/);
  assert.match(offer.body, /字号可在 85% 至 110%/);
  assert.equal(releases[9].tag, 'v1.0.0.20261130.9010');
  assert.equal(releases[9].deltas[0].from_tag, 'v1.0.0.20261130.9009');
  assert.equal(releases[9].deltas[0].sha256, '63a963d14f7928f1dc832bfe152fdb205c675604a59842dab6037c1fe1ab40b1');
  assert.equal(releases[10].sha256, 'c6a0ce73bfb5359da4826829071da023a32da438e1a5d438790a947df3f5aca7');
});

test('当前正式版稳定清单提供校验完整包和当前构建说明', async () => {
  const tag = 'v1.0.0.20261222.1';
  const name = 'WorkBox-1.0.0-Setup-x64-20261222-r1.exe';
  const response = await handleRequest(new Request('https://example.com/updates/stable.json'), {});
  assert.equal(response.status, 200);
  assert.equal(response.headers.get('cache-control'), 'no-store');
  const metadata = await response.json();
  assert.equal(metadata.tag_name, tag);
  assert.equal(metadata.html_url, `https://github.com/232577/workbox/releases/tag/${tag}`);
  assert.equal(metadata.draft, false);
  assert.equal(metadata.prerelease, false);
  assert.equal(release.tag, tag);
  assert.equal(release.filename, name);
  assert.match(metadata.body, /来源提交 c4609427f0ec9668d44ffa27f3e22c2ea609f786。/);
  assert.match(metadata.body, /待开发[^。]*待交付[^。]*已完成[^。]*三栏/);
  assert.match(metadata.body, /同一行[^。]*编号项目/);
  assert.match(metadata.body, /完整安装包/);
  assert.match(metadata.body, /旧运行库.*可恢复历史/);
  assert.match(metadata.body, /未知文件.*阻止/);
  assert.match(metadata.body, /留白.*滚轮.*日期/);
  assert.match(metadata.body, /日历.*键盘.*粘贴/);
  assert.match(metadata.body, /复制文件.*拖/);
  assert.match(metadata.body, /Ctrl\+C.*项目名/);
  assert.match(metadata.body, /已交付.*加急/);
  assert.deepEqual(metadata.assets[0], {
    name, size: release.size, state: 'uploaded',
    digest: `sha256:${release.sha256}`,
    browser_download_url: `https://github.com/232577/workbox/releases/download/${tag}/${name}`,
  });
});

test('11月25日r1保留原安装包和匹配增量，全部57项旧目录与下载路径保留', async () => {
  const { deltas, ...full } = releases.find(item => item.tag === previousR1.tag);
  assert.deepEqual(full, previousR1);
  assert.equal(deltas.length, 2);
  assert.equal(releases.length, 58);
  assert.equal(createHash('sha256').update(JSON.stringify(releases.slice(11))).digest('hex'),
    '06dc7cbb67d33398d68767bd82bfcb39a31337c3fbb14d4e40bbb9c8991baab4');
  for (const old of releases.slice(1)) {
    const response = await handleRequest(new Request(`https://example.com/download/${old.filename}`, { method: 'HEAD' }), {},
      async (url, options) => {
        assert.equal(url, `https://github.com/232577/workbox/releases/download/${old.tag}/${old.filename}`);
        assert.equal(options.method, 'HEAD');
        return new Response(null, { headers: { 'Content-Type': 'application/octet-stream', 'Content-Length': String(old.size) } });
      });
    assert.equal(response.status, 200, old.filename);
    assert.equal(response.headers.get('content-length'), String(old.size), old.filename);
  }
});

test('下载页记录新版来源并保留11月23日r1说明及历史媒体归属', async () => {
  const page = documents['/releases.html'];
  assert.match(page, /首次新增日期.*时间段/);
  assert.match(page, /名单窗口.*重新打开.*读屏/);
  const history = page.slice(page.indexOf('<section id="release-history"'));
  const november24 = releases.find(item => item.tag === 'v1.0.0.20261124.2');
  assert.equal(november24.sha256, 'c43afd00f6a9b48698268115651f08a86e444638163ec12071844225dbce44c8');
  assert.ok(history.indexOf(`/download/${previousR1.filename}`) >= 0);
  assert.ok(history.indexOf(`/download/${previousR1.filename}`) < history.indexOf(`/download/${november24.filename}`));
  assert.ok(history.indexOf(`/download/${november24.filename}`) < history.indexOf('/download/WorkBox-1.0.0-Setup-x64-20261120-r2.exe'));
  assert.ok(history.includes('/download/WorkBox-1.0.0-Setup-x64-20261116-r1.exe'));
  const lastRelease = releases.find(item => item.tag === 'v1.0.0.20261126.1');
  assert.ok(history.indexOf(`/download/${lastRelease.filename}`) >= 0);
  assert.ok(history.indexOf(`/download/${lastRelease.filename}`) < history.indexOf(`/download/${previousR1.filename}`));
  const r2 = releases.find(item => item.tag === 'v1.0.0.20261126.2');
  assert.ok(history.indexOf(`/download/${r2.filename}`) >= 0);
  assert.ok(history.indexOf(`/download/${r2.filename}`) < history.indexOf(`/download/${lastRelease.filename}`));
  assert.ok(history.indexOf('/download/WorkBox-1.0.0-Setup-x64-20261127-r1.exe') >= 0);
  const r3 = releases.find(item => item.tag === 'v1.0.0.20261126.3');
  assert.ok(history.indexOf(`/download/${r3.filename}`) >= 0);
  assert.ok(history.indexOf(`/download/${r3.filename}`) < history.indexOf(`/download/${r2.filename}`));
  assert.match(history, /查看 57 个历史安装包/);
  const notes = await readFile(new URL('../RELEASE_NOTES.md', import.meta.url), 'utf8');
  const normalizedNotes = notes.replaceAll('\r\n', '\n');
  assert.doesNotMatch(normalizedNotes, /这是家/);
  const r1Heading = '# WorkBox 工作箱 1.0.0 正式安装版 · 2026-11-25 r1';
  const startOfHistory = normalizedNotes.indexOf('# WorkBox 工作箱 1.0.0 正式安装版 · 2026-11-26 r2');
  assert.ok(startOfHistory > 0);
  const historicalNotes = normalizedNotes.slice(startOfHistory);
  const r1Notes = historicalNotes.slice(historicalNotes.indexOf(r1Heading)).split('\n---\n')[0];
  for (const value of [previousSource, previousR1.tag, previousR1.filename, previousR1.sha256, '47,961,533',
    '8d658584dcdc62cf5bfb7c94d1d0a3a40013db4aad5fbdbb8ed8fcd65f62198e']) assert.ok(r1Notes.includes(value));
  assert.match(r1Notes, /对应的增量包/);
  assert.ok(notes.includes('# WorkBox 工作箱 1.0.0 正式安装版 · 2026-11-24 r2'));
  assert.ok(notes.includes('# WorkBox 工作箱 1.0.0 正式安装版 · 2026-11-24 r1'));
  assert.ok(notes.includes('# WorkBox 工作箱 1.0.0 正式安装版 · 2026-11-23 r1'));
  assert.ok(notes.includes('# WorkBox 工作箱 1.0.0 正式安装版 · 2026-11-20 r2'));
  assert.ok(notes.includes('# WorkBox 工作箱 1.0.0 正式安装版 · 2026-11-20 r1'));
  assert.ok(notes.includes('# WorkBox 工作箱 1.0.0 正式安装版 · 2026-11-16 r1'));
  assert.ok(notes.includes('# WorkBox 工作箱 1.0.0 正式安装版 · 2026-11-13 r2'));
  assert.ok(notes.includes('dfc965b73f2d26e081f16d813e839bf729a79020ee2b5e4ae8b1190210f7d314'));
  // The November 26 r2 entry omits third-party integration copy. Other historical
  // notes and all published asset checksums remain protected.
  assert.equal(createHash('sha256').update(historicalNotes).digest('hex'),
    '2bb48c5187ce3d5d386a07ca03b637fcd5db12e510d98ad6efcabe6dc255c83d');
  assert.match(documents['/guide.html'], /来自 v1\.0\.0\.20261109\.4 的同一隔离实例/);
});
