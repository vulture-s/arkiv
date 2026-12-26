import { test } from 'node:test'
import assert from 'node:assert/strict'

process.env.TZ = 'Asia/Taipei'
const { localTime } = await import('../src/lib/localTime.js')

test('a stored UTC time is shown on the clock of this computer', () => {
  assert.equal(localTime('2026-12-24T23:10:05.123456+00:00'), '2026-12-25 07:10:05')
  assert.equal(localTime('2026-12-24T23:10:05Z'), '2026-12-25 07:10:05')
})

test("SQLite's own times carry no zone and are UTC as well", () => {
  assert.equal(localTime('2026-12-24 23:10:05'), '2026-12-25 07:10:05')
})

test('what is no time stays as it is', () => {
  assert.equal(localTime(null), '')
  assert.equal(localTime('2026-12-24'), '2026-12-24')
  assert.equal(localTime('not a time at all'), 'not a time at all')
})
