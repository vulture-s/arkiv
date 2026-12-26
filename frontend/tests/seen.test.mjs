import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readable, sceneRows, linesNear, lineAt } from '../src/lib/seen.js'

test('a placeholder or a cut-off answer is not a sentence', () => {
  assert.equal(readable(' 一個人走進廚房 '), '一個人走進廚房')
  assert.equal(readable('[skipped: unusable frame]'), '')
  assert.equal(readable('{'), '')
  assert.equal(readable(null), '')
})

test('scenes carry the second their frame was taken, not a share of the duration', () => {
  // 10 s with three frames: evenly spread they would read 0, 5 and 10.
  const rows = sceneRows({
    duration_s: 10,
    frames: [
      { timestamp_s: 1.92, description: '一', focus_score: 4 },
      { timestamp_s: 5.75, description: '[skipped: unusable frame]' },
      { timestamp_s: 9.58, description: '三', content_type: 'B-Roll' },
    ],
    frame_tags_parsed: [{ description: '一' }, { description: '二' }, { description: '三' }],
  })
  assert.deepEqual(rows.map((r) => r.t), [1.92, 5.75, 9.58])
  assert.deepEqual(rows.map((r) => r.description), ['一', '', '三'])
  assert.equal(rows[0].focus_score, 4)
  assert.equal(rows[2].content_type, 'B-Roll')
})

test('notes from before frames had times keep their text and claim no time', () => {
  const rows = sceneRows({ frames: [], frame_tags_parsed: [{ description: '一' }, { description: '二' }] })
  assert.deepEqual(rows.map((r) => [r.t, r.description]), [[null, '一'], [null, '二']])
  assert.deepEqual(sceneRows({}), [])
  assert.deepEqual(sceneRows(null), [])
})

const lines = [1, 3, 5, 7, 9].map((t) => ({ t, description: `at ${t}` }))
const times = (rows) => rows.map((r) => r.t)

test('the short list starts at the beginning, or around the second the clip opens at', () => {
  assert.deepEqual(times(linesNear(lines, null, 3)), [1, 3, 5])
  assert.deepEqual(times(linesNear(lines, 5, 3)), [3, 5, 7])
  assert.deepEqual(times(linesNear(lines, 1, 3)), [1, 3, 5])
  assert.deepEqual(times(linesNear(lines, 9, 3)), [5, 7, 9])
  assert.deepEqual(times(linesNear(lines.slice(0, 2), 3, 3)), [1, 3])
  assert.deepEqual(linesNear([], 5, 3), [])
})

test('the sentence for the picture on screen is the last one that has begun', () => {
  assert.equal(lineAt(lines, 0), -1)
  assert.equal(lineAt(lines, 3), 1)
  assert.equal(lineAt(lines, 2.98), 1) // a seek lands a little early
  assert.equal(lineAt(lines, 4.9), 1)
  assert.equal(lineAt(lines, 60), 4)
  assert.equal(lineAt([{ t: null, description: 'no time' }], 60), -1)
})
