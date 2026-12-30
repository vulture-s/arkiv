import test from 'node:test'
import assert from 'node:assert/strict'
import { haltedFrom, importFailed, rowState } from '../src/lib/importOutcome.js'

test('a run with a failed clip or a nonzero exit is a failure', () => {
  assert.equal(importFailed({ ok: 0, failed: 1, returncode: 2 }, null), true)
  assert.equal(importFailed({ ok: 2, failed: 1, returncode: 0 }, null), true)
  assert.equal(importFailed({ ok: null, failed: null, returncode: -1 }, null), true)
})

test('clean, unfinished, stopped and unheard runs are not', () => {
  assert.equal(importFailed({ ok: 3, failed: 0, returncode: 0 }, null), false)
  assert.equal(importFailed(null, null), false)
  assert.equal(importFailed({ ok: 1, failed: 2, returncode: -9 }, { reason: 'cancelled' }), false)
  assert.equal(importFailed({ missed: true }, null), false)
})

test('a run a time limit stopped is a failure, and says why on a screen opened late', () => {
  const msg = {
    type: 'complete', ok: 0, failed: 1, returncode: 1, halted: 'budget',
    error: '超過 36 分鐘', error_key: '超過 {limit} 分鐘', error_params: { limit: 36 },
  }
  const late = haltedFrom(msg, null)
  assert.deepEqual(late, {
    reason: 'budget', error: '超過 36 分鐘', error_key: '超過 {limit} 分鐘', error_params: { limit: 36 },
  })
  assert.equal(importFailed(msg, late), true)
  const heard = { reason: 'budget', error: 'x' }
  assert.equal(haltedFrom(msg, heard), heard)
  assert.equal(haltedFrom({ halted: null }, null), null)
})

test('no cell keeps saying RUN after the run is over', () => {
  assert.equal(rowState('running', true), 'stopped')
  assert.equal(rowState('running', false), 'running')
  assert.equal(rowState('done', true), 'done')
  assert.equal(rowState('queued', true), 'queued')
})
