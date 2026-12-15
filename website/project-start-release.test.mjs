import test from 'node:test';
import assert from 'node:assert/strict';
import { documents } from './public-documents.test-helper.mjs';
import { handleRequest, releases } from './worker.mjs';

test('12月14日修复版的下载和更新源绑定已验收的安装包', async () => {
  const tag = 'v1.0.0.20261214.1';
  const name = 'WorkBox-1.0.0-Setup-x64-20261214-r1.exe';
  const digest = 'c0c192f1e45f6ed0d23d16d841420b1d55be756df02e030a89383c068bfcf9f6';
  const response = await handleRequest(new Request('https://example.com/updates/stable.json'), {});
  const feed = await response.json();
  assert.equal(feed.tag_name, tag);
  assert.deepEqual(feed.assets, [{ name, size: 135535374, state: 'uploaded', digest: `sha256:${digest}`,
    browser_download_url: `https://github.com/232577/workbox/releases/download/${tag}/${name}` }]);
  const details = documents['/releases.html'];
  for (const text of [feed.body, details]) {
    assert.match(text, /拉取项目不再自动开工/);
    assert.match(text, /本机先改为「开发中」.*已核对账号和绑定任务/);
    assert.match(text, /Word、PDF 或 ZIP[^。]*。无法唯一确定时提示选择/);
    assert.match(text, /确认是列表序号/);
  }
  assert.equal(releases[3].tag, 'v1.0.0.20261208.1');
  assert.equal(releases[3].sha256, 'ca9dd74f191aa03f6d37a096a1ec17421771836579416b09b0b613a48c18c348');
});
