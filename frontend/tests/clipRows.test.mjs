// The layout of the main page: which clip gets how many pictures, and where rows end.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { layOut, slotsIn, pictureHeight, pictures, byDay, dayTitle, clipLength, SLOT_PX, GAP } from '../src/lib/clipRows.js'

const clip = (id, sec, n) => ({ id, sec, thumb: `${id}.jpg`, strip: n > 1 ? Array.from({ length: n }, (_, i) => `${id}-${i}.jpg`) : [] })
const rows = (placed, slots) => {
  const out = [[]]
  let left = slots
  for (const { m, n } of placed) {
    if (n > left) { out.push([]); left = slots }
    out[out.length - 1].push(n)
    left -= n
  }
  return out
}

test('a longer clip is wider, but never wider than the pictures it has', () => {
  assert.deepEqual(layOut([clip(1, 8, 5)], 9).map((p) => p.n), [1])
  assert.deepEqual(layOut([clip(1, 15, 5)], 9).map((p) => p.n), [2])
  assert.deepEqual(layOut([clip(1, 40, 5)], 9).map((p) => p.n), [3])
  assert.deepEqual(layOut([clip(1, 3600, 5)], 9).map((p) => p.n), [4])
  assert.deepEqual(layOut([clip(1, 3600, 1)], 9).map((p) => p.n), [1]) // a camera that never moved
})

test('every row but the last is full, whatever the clips are', () => {
  let seed = 7
  const random = () => (seed = (seed * 48271) % 2147483647) / 2147483647
  for (const slots of [1, 2, 3, 4, 5, 6, 7, 9, 12]) {
    for (let round = 0; round < 40; round++) {
      const clips = Array.from({ length: 1 + Math.floor(random() * 40) }, (_, i) => clip(i, random() * 90, 1 + Math.floor(random() * 5)))
      const placed = layOut(clips, slots)
      assert.deepEqual(placed.map((p) => p.m.id), clips.map((c) => c.id), 'order kept, nobody lost')
      for (const { m, n } of placed) assert.ok(n >= 1 && n <= Math.min(slots, Math.max(1, m.strip.length)), `${n} of ${m.strip.length}`)
      const r = rows(placed, slots)
      for (const row of r.slice(0, -1)) assert.equal(row.reduce((a, b) => a + b, 0), slots, JSON.stringify(r))
    }
  }
})

test('room left at the end of a row goes to the clip whose pictures stand for the most seconds', () => {
  // 3 + 3 fill six of eight; the next wants four. The two left over go to the long ones.
  const placed = layOut([clip('a', 21, 5), clip('b', 59, 5), clip('c', 3600, 5)], 8)
  assert.deepEqual(placed.map((p) => p.n), [3, 5, 4])
})

test('a clip that nearly fits gives up one picture instead of leaving a hole', () => {
  assert.deepEqual(layOut([clip('a', 30, 5), clip('b', 30, 5)], 5).map((p) => p.n), [3, 2])
})

test('slots and heights follow the width; nothing is measured yet at 0', () => {
  assert.equal(slotsIn(776, SLOT_PX.m), 5)
  assert.equal(slotsIn(776, SLOT_PX.s), 6)
  assert.equal(slotsIn(776, SLOT_PX.l), 3)
  assert.equal(slotsIn(100, SLOT_PX.l), 1)
  assert.equal(slotsIn(0, SLOT_PX.m), 1)
  assert.equal(pictureHeight(776, 5), Math.round(((776 - 4 * GAP) / 5) * 9 / 16))
  assert.equal(pictureHeight(0, 1), 1)
})

test('one slot shows the poster, more show pictures from the whole clip', () => {
  const m = clip('a', 60, 5)
  assert.deepEqual(pictures(m, 1), ['a.jpg'])
  assert.deepEqual(pictures(m, 2), ['a-1.jpg', 'a-3.jpg'])
  assert.deepEqual(pictures(m, 3), ['a-0.jpg', 'a-2.jpg', 'a-4.jpg'])
  assert.deepEqual(pictures(m, 5), m.strip)
  assert.deepEqual(pictures({ thumb: null, strip: [] }, 1), [null])
})

test('clips stay in the order given and are parted where the day changes', () => {
  const at = (id, shot) => ({ id, shot })
  const days = byDay([at(1, '2026-11-09'), at(2, '2026-11-09'), at(3, '2026-11-08'), at(4, null), at(5, null)])
  assert.deepEqual(days.map((d) => [d.date, d.clips.map((c) => c.id)]), [['2026-11-09', [1, 2]], ['2026-11-08', [3]], [null, [4, 5]]])
  assert.deepEqual(byDay([]), [])
})

test('a day is written as month and day, with the year only when it is another one', () => {
  const today = new Date(2026, 11, 25)
  assert.deepEqual(dayTitle('2026-11-09', 'zh-TW', today), { big: '11.09', weekday: '週一', year: '' })
  assert.deepEqual(dayTitle('2025-01-03', 'en', today), { big: '01.03', weekday: 'Fri', year: '2025' })
})

test('lengths read as a clock; a still has none', () => {
  assert.deepEqual([0, null, 0.4, 12.4, 65, 3753].map(clipLength), ['', '', '0:01', '0:12', '1:05', '1:02:33'])
})
