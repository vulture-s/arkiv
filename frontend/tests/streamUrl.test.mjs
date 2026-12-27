// The same number is another clip in another library, or after a delete and a new import.
// Chrome keeps a played clip under its address, so the address has to tell them apart.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { streamUrl, setToken } from '../src/lib/api.js'

const params = (clip) => new URL(streamUrl(clip), 'http://x').searchParams

test('two clips that share a number do not share an address', () => {
  const a = { id: 1, processed_at: '2026-12-24T16:59:08.699978+00:00' }
  const b = { id: 1, processed_at: '2026-12-24T17:01:00.000001+00:00' }
  assert.notEqual(streamUrl(a), streamUrl(b))
  assert.equal(streamUrl(a), streamUrl({ ...a }), 'the same clip keeps its address')
  assert.ok(streamUrl(a).startsWith('/api/stream/1?'))
  assert.equal(params(a).get('v'), a.processed_at, '+ and : survive the query string')
})

test('works without a processing time, and next to a token', () => {
  assert.equal(streamUrl({ id: 7 }), '/api/stream/7')
  setToken('s3cret')
  try {
    assert.equal(params({ id: 7 }).get('token'), 's3cret')
    const both = params({ id: 7, processed_at: 'T1' })
    assert.deepEqual([both.get('v'), both.get('token')], ['T1', 's3cret'])
  } finally {
    setToken(null)
  }
})

test('the player hands over the clip, not its number', () => {
  const src = readFileSync(new URL('../src/routes/MainLive.svelte', import.meta.url), 'utf8')
  const calls = src.match(/streamUrl\([^)]*\)/g) || []
  assert.ok(calls.length > 0, 'the player no longer uses streamUrl: move this test')
  for (const c of calls) assert.doesNotMatch(c, /\.id\)|Id\)/, `${c} would ask for /api/stream/undefined`)
})
