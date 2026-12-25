// The strip under the player: pictures, sound and speech on the clip's own length.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { clipFrames, cells, speechParts, bars } from '../src/lib/timeline.js'

test('frames keep their time and picture; only a detected cut is a cut', () => {
  const frames = [
    { timestamp_s: 9, thumbnail_path: 'b.jpg', boundary_source: 'scene-detect' },
    { timestamp_s: 3, thumbnail_path: 'a.jpg', boundary_source: 'fixed-sample' },
    { timestamp_s: 12, thumbnail_path: 'c.jpg', boundary_source: 'dissolve' },
    { timestamp_s: 14, thumbnail_path: null }, { timestamp_s: null, thumbnail_path: 'd.jpg' },
  ]
  assert.deepEqual(clipFrames({ frames }, (p) => `/t/${p}`), [
    { t: 3, url: '/t/a.jpg', cut: false }, { t: 9, url: '/t/b.jpg', cut: true }, { t: 12, url: '/t/c.jpg', cut: true },
  ])
  assert.deepEqual(clipFrames({}, String), [])
  assert.deepEqual(clipFrames(null, String), [])
})

test('each stretch of the strip shows the frame nearest to its middle', () => {
  const frames = [{ t: 1, url: 'a' }, { t: 9, url: 'b' }]
  assert.deepEqual(cells(frames, 10, 4).map((f) => f.url), ['a', 'a', 'b', 'b'])
  assert.deepEqual(cells([], 10, 4), [])
  assert.deepEqual(cells(frames, 0, 4), [])
})

test('speech is joined where segments touch and stays inside the clip', () => {
  const parts = speechParts([{ start: 0, end: 2 }, { start: 2.01, end: 4 }, { start: 6, end: 12 }, { start: 5, end: 5 }], 10)
  assert.deepEqual(parts, [{ from: 0, to: 0.4 }, { from: 0.6, to: 1 }])
  assert.deepEqual(speechParts(null, 10), [])
  assert.deepEqual(speechParts([{ start: 0, end: 2 }], 0), [])
})

test('bars say who speaks only when there is a transcript', () => {
  const speech = [{ from: 0, to: 0.5 }]
  assert.deepEqual(bars([0.2, 0.8], 4, speech), [
    { h: 0.2, spoken: true }, { h: 0.2, spoken: true }, { h: 0.8, spoken: false }, { h: 0.8, spoken: false },
  ])
  assert.deepEqual(bars(null, 2, []), [{ h: 0, spoken: null }, { h: 0, spoken: null }])
})
