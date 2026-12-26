import { test } from 'node:test'
import assert from 'node:assert/strict'
import { get } from 'svelte/store'
import { describeUpdate, loadUpdateState, setUpdateCheck, updateState, RELEASES_PAGE } from '../src/lib/updateCheck.js'

const at = new Date(2026, 11, 24, 23, 5).getTime() / 1000
const on = { enabled: true, current: '1.11.0', latest: '1.11.0', newer: false, checked_at: at, failed: false }

test('the row says what the last answer was, and when', () => {
  assert.equal(describeUpdate(on), '已是最新版本（12-24 23:05 檢查）')
  assert.equal(describeUpdate({ ...on, latest: '1.12.0', newer: true }), '有新版 1.12.0')
})

test('a failed try is said, next to the older answer if there is one', () => {
  assert.equal(describeUpdate({ ...on, failed: true }), '已是最新版本（12-24 23:05 檢查） · 無法取得最新版號，稍後會再試一次')
  assert.equal(describeUpdate({ ...on, latest: null, checked_at: null, failed: true }), '無法取得最新版號，稍後會再試一次')
})

test('off, unknown and old backends say nothing', () => {
  assert.equal(describeUpdate(null), '')
  assert.equal(describeUpdate({ ...on, enabled: false }), '')
})

test('the store follows the backend; a backend without the route leaves it empty', async (t) => {
  const asked = []
  let answer = { status: 404, body: { detail: 'Not Found' } }
  t.mock.method(globalThis, 'fetch', async (url, init = {}) => {
    asked.push([init.method || 'GET', String(url), init.body])
    return new Response(JSON.stringify(answer.body), { status: answer.status, headers: { 'Content-Type': 'application/json' } })
  })
  await loadUpdateState()
  assert.equal(get(updateState), null)
  answer = { status: 200, body: on }
  await setUpdateCheck(true)
  assert.deepEqual(get(updateState), on)
  assert.deepEqual(asked.map(([m, u]) => [m, u]), [['GET', '/api/update-check'], ['POST', '/api/update-check']])
  assert.deepEqual(JSON.parse(asked[1][2]), { enabled: true })
})

test('the link is the public download page', () => {
  assert.equal(RELEASES_PAGE, 'https://github.com/vulture-s/arkiv/releases/latest')
})
