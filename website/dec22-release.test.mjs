import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { documents } from './public-documents.test-helper.mjs';
import { handleRequest, release, releases } from './worker.mjs';

const candidate = Object.freeze({
  version: '1.0.0',
  tag: 'v1.0.0.20261222.1',
  edition: '正式安装版',
  date: '2026-12-22',
  filename: 'WorkBox-1.0.0-Setup-x64-20261222-r1.exe',
  size: 135583164,
  sha256: 'a1a543c13a9f83ff41392385108d8e28101edc2ce34bb528e69b39efc0b200b3',
  source_commit: 'c4609427f0ec9668d44ffa27f3e22c2ea609f786',
  deltas: [],
});
const github = 'https://github.com/232577/workbox/releases';
const download = `${github}/download/${candidate.tag}/${candidate.filename}`;
const origin = 'https://workbox.ltxiangzi.dpdns.org';

test('12 月 22 日版健康检查与在线更新清单指向同一完整安装包', async () => {
  assert.deepEqual(release, candidate);
  const health = await handleRequest(new Request(`${origin}/healthz`), {});
  assert.equal(health.status, 200);
  assert.equal(health.headers.get('Cache-Control'), 'no-store');
  assert.deepEqual(await health.json(), candidate);
  const stable = await handleRequest(new Request(`${origin}/updates/stable.json`), {});
  assert.equal(stable.status, 200);
  assert.equal(stable.headers.get('Cache-Control'), 'no-store');
  const offer = await stable.json();
  assert.equal(offer.tag_name, candidate.tag);
  assert.equal(offer.html_url, `${github}/tag/${candidate.tag}`);
  assert.equal(offer.draft, false);
  assert.equal(offer.prerelease, false);
  assert.deepEqual(offer.assets, [{
    name: candidate.filename, size: candidate.size, state: 'uploaded',
    digest: `sha256:${candidate.sha256}`, browser_download_url: download,
  }]);
  assert.ok(offer.body.includes(candidate.source_commit));
});

test('重做新轮次和历史升级说明与保留的旧版规则准确', async () => {
  const stable = await handleRequest(new Request(`${origin}/updates/stable.json`), {});
  const notes = await readFile(new URL('../RELEASE_NOTES.md', import.meta.url), 'utf8');
  const currentNotes = notes.replaceAll('\r\n', '\n').split('\n---\n')[0];
  const page = documents['/releases.html'];
  const currentPage = page.split('<details id="release-details"')[0];
  for (const copy of [(await stable.clone().json()).body, currentNotes, currentPage]) {
    assert.match(copy, /确认后新建独立项目和工作目录/);
    assert.match(copy, /取消不改动旧项目/);
    assert.match(copy, /保留原交付记录和归档/);
    assert.match(copy, /旧运行库的识别/);
  }
  const guide = documents['/guide.html'];
  for (const copy of [(await stable.json()).body, currentNotes, currentPage, guide]) {
    assert.match(copy, /网页已完成/);
    assert.match(copy, /V1\.0[^。<>]*V2\.0/);
    assert.match(copy, /取消[^。<>]*不[^。<>]*新建/);
    assert.match(copy, /默认取消/);
    assert.match(copy, /不上传、不归档、不清理/);
  }
  for (const id of ['51282233761', '51277132552', '51308442521', '51309771677']) {
    assert.ok(currentNotes.includes(`/actions/runs/${id}`));
    assert.ok(page.includes(`/actions/runs/${id}`));
  }
  assert.ok(currentNotes.includes('b0464ac2bbde81fd8f38af61212eb61f31edb2dfec316167430e3392c2e31bfb'));
});

test('新的历史安装包仅新增 12 月 17 日旧版，所有 57 份既有包及其增量保留', () => {
  const history = releases.slice(1);
  assert.equal(history.length, 57);
  assert.equal(history[0].tag, 'v1.0.0.20261217.1');
  assert.equal(createHash('sha256').update(JSON.stringify(history)).digest('hex'),
    '2e155c6011e378e9995613948d04f14a29188ae821004146dc965221a9de655f');
  const section = documents['/releases.html'].split('<section id="release-history"')[1];
  assert.match(section, /查看 57 个历史安装包/);
  const paths = [...section.matchAll(/href="\/download\/([^"]+)"/g)].map(match => match[1]);
  assert.deepEqual(paths, history.map(item => item.filename));
});

test('新安装包路由正确处理匿名范围请求且不转发任何身份信息', async () => {
  const response = await handleRequest(new Request(`${origin}/download/${candidate.filename}`, {
    headers: { Range: 'bytes=0-1', Cookie: 'private', Authorization: 'private' },
  }), {}, async (url, request) => {
    assert.equal(url, download);
    assert.equal(request.headers.get('Range'), 'bytes=0-1');
    assert.equal(request.headers.has('Cookie'), false);
    assert.equal(request.headers.has('Authorization'), false);
    return new Response('MZ', { status: 206, headers: {
      'Content-Type': 'application/octet-stream',
      'Content-Length': '2',
      'Content-Range': `bytes 0-1/${candidate.size}`,
    } });
  });
  assert.equal(response.status, 206);
  assert.equal(response.headers.get('Content-Range'), `bytes 0-1/${candidate.size}`);
  assert.equal(response.headers.get('Content-Disposition'), `attachment; filename="${candidate.filename}"`);
  assert.equal(await response.text(), 'MZ');
});
