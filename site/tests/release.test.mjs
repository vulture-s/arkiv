import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { detectOS, ENDINGS, formatMB, pickAssets } from '../src/lib/release.mjs';

const UA = {
  mac: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/19.0 Safari/605.1.15',
  win: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36',
  iphone: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/19.0 Mobile/15E148 Safari/604.1',
  android: 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36',
  linux: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36',
};
const os = (userAgent, maxTouchPoints = 0, coarse = false) => detectOS({ userAgent, maxTouchPoints }, coarse);

test('each system gets its own button', () => {
  assert.equal(os(UA.mac), 'mac');
  assert.equal(os(UA.win), 'win');
  assert.equal(os(UA.win, 10, true), 'win');       // touch laptop
  assert.equal(os(UA.linux), 'other');
  assert.equal(os(''), 'other');
  assert.equal(detectOS({}, false), 'other');
});

test('phones and tablets get the link, including iPads that say they are Macs', () => {
  assert.equal(os(UA.iphone, 5, true), 'phone');
  assert.equal(os(UA.android, 5, true), 'phone');
  assert.equal(os(UA.mac, 5, true), 'phone');      // iPad
  assert.equal(os(UA.mac, 5, false), 'mac');       // a Mac with a touch screen
});

const asset = (name, size, host = 'https://github.com/vulture-s/arkiv/releases/download/v1.10.0/') =>
  ({ name, size, browser_download_url: host + name });
// The names and sizes GitHub returned for v1.10.0 on 2026-12-25.
const release = () => ({
  tag_name: 'v1.10.0',
  assets: [
    asset('arkiv_1.10.0_aarch64.dmg', 311596913),
    asset('arkiv_1.10.0_x64-setup.exe', 159824019),
    asset('arkiv_1.10.0_x64_en-US.msi', 228590323),
  ],
});

test('the buttons point at the files', () => {
  const got = pickAssets(release());
  assert.equal(got.tag, 'v1.10.0');
  assert.equal(got.mac.url, 'https://github.com/vulture-s/arkiv/releases/download/v1.10.0/arkiv_1.10.0_aarch64.dmg');
  assert.equal(got.win.url, 'https://github.com/vulture-s/arkiv/releases/download/v1.10.0/arkiv_1.10.0_x64-setup.exe');
  assert.equal(formatMB(got.mac.bytes), '312 MB');
  assert.equal(formatMB(got.win.bytes), '160 MB');
});

test('anything unexpected keeps the button on the release page', () => {
  for (const bad of [null, undefined, {}, { message: 'API rate limit exceeded' }, { tag_name: 'v1' }]) {
    assert.equal(pickAssets(bad), null);
  }
  const none = pickAssets({ tag_name: 'v2', assets: [] });
  assert.equal(none.mac, null);
  assert.equal(none.win, null);

  const two = release();
  two.assets.push(asset('arkiv_1.10.0_x64.dmg', 1e8));
  assert.equal(pickAssets(two).mac, null);         // which Mac? don't guess
  assert.ok(pickAssets(two).win);

  const elsewhere = release();
  elsewhere.assets[0] = asset('arkiv_1.10.0_aarch64.dmg', 1e8, 'https://example.com/');
  assert.equal(pickAssets(elsewhere).mac, null);
  const empty = release();
  empty.assets[1].size = 0;
  assert.equal(pickAssets(empty).win, null);
});

test('release.yml still uploads files with these endings', () => {
  const yml = readFileSync(new URL('../../.github/workflows/release.yml', import.meta.url), 'utf8');
  assert.ok(yml.includes(`/*${ENDINGS.mac}`));
  assert.ok(yml.includes(`/*${ENDINGS.win}`));
});
