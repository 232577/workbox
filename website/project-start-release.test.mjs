import test from 'node:test';
import assert from 'node:assert/strict';
import { documents } from './public-documents.test-helper.mjs';
import { handleRequest, releases } from './worker.mjs';

test('12月7日修复版的下载和更新源绑定已验收的安装包', async () => {
  const tag = 'v1.0.0.20261207.1';
  const name = 'WorkBox-1.0.0-Setup-x64-20261207-r1.exe';
  const digest = 'a4c8fa8eff2cd5ceeee5c48d6ae6d9da3dc8fc0a6aa3cdd82a5488fc8155210d';
  const response = await handleRequest(new Request('https://example.com/updates/stable.json'), {});
  const feed = await response.json();
  assert.equal(feed.tag_name, tag);
  assert.deepEqual(feed.assets, [{ name, size: 135503092, state: 'uploaded', digest: `sha256:${digest}`,
    browser_download_url: `https://github.com/232577/workbox/releases/download/${tag}/${name}` }]);
  const details = documents['/releases.html'];
  for (const text of [feed.body, details]) {
    assert.match(text, /交付反馈[^。<]*不再[^。<]*看板/);
    assert.match(text, /复制待开发项目名[^。<]*开发中/);
    assert.match(text, /新项目[^。<]*待开发栏[^。<]*原站[^。<]*进行中[^。<]*本机[^。<]*待开发/);
  }
  assert.equal(releases[1].tag, 'v1.0.0.20261205.1');
});
