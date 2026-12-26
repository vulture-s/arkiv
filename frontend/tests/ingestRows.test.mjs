// What the import page says about each file: read, transcribed, described.
import test from 'node:test'
import assert from 'node:assert/strict'

import { stageState, rowPercent } from '../src/lib/ingestRows.js'

const SHOWN = [0, 1, 4] // read, transcribed, described
const states = (row, complete = null) => SHOWN.map((si) => stageState(si, row, complete, SHOWN))
const over = { ok: 1 }

test('while the run goes on, a file moves from column to column', () => {
  assert.deepEqual(states({ status: 'transcribing', stage: 'transcribe' }), ['done', 'running', 'queued'])
  assert.deepEqual(states({ status: 'done', stage: 'frames' }), ['done', 'done', 'queued'])
  assert.deepEqual(states({ status: 'done', stage: 'vision' }), ['done', 'done', 'running'])
})

test('when the run is over, the last file is no longer in progress', () => {
  assert.deepEqual(states({ status: 'done', stage: 'vision' }, over), ['done', 'done', 'done'])
  assert.equal(rowPercent({ status: 'done', stage: 'frames' }, over), 100)
})

test('a file whose description failed says so, during the run and after it', () => {
  const row = { status: 'done', stage: 'vision', missing: true }
  assert.deepEqual(states(row), ['done', 'done', 'failed'])
  assert.deepEqual(states(row, over), ['done', 'done', 'failed'])
})

test('a file whose pictures were never looked at is not called described', () => {
  assert.deepEqual(states({ status: 'done', stage: 'frames' }, over), ['done', 'done', 'skipped'])
})

test('a file that failed shows where it stopped', () => {
  assert.deepEqual(states({ status: 'failed', stage: 'transcribe' }, over), ['done', 'failed', 'queued'])
  assert.deepEqual(states({ status: 'failed', stage: 'frames' }, over), ['done', 'done', 'failed'])
  assert.deepEqual(states({ status: 'skipped' }, over), ['skipped', 'skipped', 'skipped'])
})
