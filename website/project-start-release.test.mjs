import test from 'node:test';
import assert from 'node:assert/strict';
import { documents } from './public-documents.test-helper.mjs';
import { handleRequest, releases } from './worker.mjs';

test('12月7日修复版的下载和更新源绑定已验收的安装包', async () => {
  const tag = 'v1.0.0.20261210.1';
  const name = 'WorkBox-1.0.0-Setup-x64-20261210-r1.exe';
  const digest = 'b5140cbcd1f1cdf61fb58c689c765a2ca9b67f19547adba7987c87e21e29686a';
  const response = await handleRequest(new Request('https://example.com/updates/stable.json'), {});
  const feed = await response.json();
  assert.equal(feed.tag_name, tag);
  assert.deepEqual(feed.assets, [{ name, size: 135522945, state: 'uploaded', digest: `sha256:${digest}`,
    browser_download_url: `https://github.com/232577/workbox/releases/download/${tag}/${name}` }]);
  const details = documents['/releases.html'];
  for (const text of [feed.body, details]) {
    assert.match(text, /拉取项目不再自动开工/);
    assert.match(text, /本机先改为「开发中」.*已核对账号和绑定任务/);
    assert.match(text, /Word 或 ZIP.*无法唯一确定时提示选择/);
    assert.match(text, /确认是列表序号/);
  }
  assert.equal(releases[1].tag, 'v1.0.0.20261208.1');
  assert.equal(releases[1].sha256, 'ca9dd74f191aa03f6d37a096a1ec17421771836579416b09b0b613a48c18c348');
});
