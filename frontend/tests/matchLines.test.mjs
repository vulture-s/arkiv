import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createLineAsker, withMatch } from '../src/lib/matchLines.js'

// ── a stand-in for the browser's IntersectionObserver ───────────────────────
const observers = new Set()
globalThis.IntersectionObserver = class {
  constructor(cb, opts) { this.cb = cb; this.opts = opts; this.node = null }
  observe(node) { this.node = node; observers.add(this) }
  disconnect() { observers.delete(this) }
}
const row = (name) => ({ name, closest: (selector) => `scroller ${selector}` })
const showOnScreen = (node) => {
  for (const o of [...observers]) if (o.node === node) o.cb([{ isIntersecting: true }])
}
const watching = (node) => [...observers].filter((o) => o.node === node).length

const tick = () => new Promise((done) => setTimeout(done, 5))
// ask() that answers when the test says so
function server() {
  const calls = []
  const ask = (q, ids) => new Promise((resolve, reject) => {
    calls.push({ q, ids, answer: (body) => resolve(body), fail: () => reject(new Error('down')) })
  })
  return { ask, calls }
}
const items = (ids) => ({ items: ids.map((id) => ({ id, excerpt: `line of ${id}` })) })

test('rows that come into view together are asked for together, five at a time', async () => {
  const { ask, calls } = server()
  const got = []
  const asker = createLineAsker(ask, (found) => got.push(...found.map((f) => f.id)), '.rows')
  asker.reset('robot')
  for (const id of [1, 2, 3, 4, 5, 6, 7]) asker.near(id)
  await tick()
  assert.deepEqual(calls.map((c) => c.ids), [[1, 2, 3, 4, 5]]) // one request at a time
  assert.equal(calls[0].q, 'robot')
  calls[0].answer(items([1, 2, 3, 4, 5]))
  await tick()
  assert.deepEqual(calls[1].ids, [6, 7])
  calls[1].answer(items([6, 7]))
  await tick()
  assert.deepEqual(got, [1, 2, 3, 4, 5, 6, 7])
})

test('a row is asked for once per search', async () => {
  const { ask, calls } = server()
  const asker = createLineAsker(ask, () => {}, '.rows')
  asker.reset('a')
  asker.near(1)
  asker.near(1)
  await tick()
  calls[0].answer(items([1]))
  await tick()
  asker.near(1)
  await tick()
  assert.equal(calls.length, 1)
  asker.reset('b')
  asker.near(1)
  await tick()
  assert.equal(calls.length, 2)
  assert.equal(calls[1].q, 'b')
})

test('an answer to the previous search is thrown away', async () => {
  const { ask, calls } = server()
  const got = []
  const asker = createLineAsker(ask, (found) => got.push(...found.map((f) => f.excerpt)), '.rows')
  asker.reset('old')
  asker.near(1)
  await tick()
  asker.reset('new')
  asker.near(1)
  await tick()
  calls[0].answer({ items: [{ id: 1, excerpt: 'old line' }] })
  await tick()
  assert.deepEqual(got, [])
  assert.equal(calls[1].q, 'new')
  calls[1].answer({ items: [{ id: 1, excerpt: 'new line' }] })
  await tick()
  assert.deepEqual(got, ['new line'])
})

for (const [what, end] of [
  ['cannot be reached', (call) => call.fail()],
  ['has no embedding service', (call) => call.answer({ items: [], search_degraded: true })],
]) {
  test(`a server that ${what} is left alone until the next search`, async () => {
    const { ask, calls } = server()
    const asker = createLineAsker(ask, () => assert.fail('nothing to show'), '.rows')
    asker.reset('a')
    for (const id of [1, 2, 3, 4, 5, 6]) asker.near(id)
    await tick()
    end(calls[0])
    await tick()
    asker.near(7)
    await tick()
    assert.equal(calls.length, 1)
    asker.reset('b')
    asker.near(1)
    await tick()
    assert.equal(calls.length, 2)
  })
}

test('a row is asked for when it comes near the view, inside its own scroller', async () => {
  const { ask, calls } = server()
  const asker = createLineAsker(ask, () => {}, '.rows')
  asker.reset('a')
  const near = row('near'), far = row('far'), plain = row('plain')
  const w = [asker.watch(near, 1), asker.watch(far, 2), asker.watch(plain, null)]
  assert.equal(watching(near), 1)
  assert.equal(watching(plain), 0) // nothing to ask for
  assert.equal([...observers][0].opts.root, 'scroller .rows')
  showOnScreen(near)
  await tick()
  assert.deepEqual(calls[0].ids, [1])
  assert.equal(watching(near), 0)
  w.forEach((x) => x.destroy())
  assert.equal(observers.size, 0)
})

test('a row that both searches found is asked for again', async () => {
  // Its element and its id stay the same, so nothing tells the action to start over.
  const { ask, calls } = server()
  const asker = createLineAsker(ask, () => {}, '.rows')
  asker.reset('first')
  const node = row('kept')
  const w = asker.watch(node, 1)
  showOnScreen(node)
  await tick()
  calls[0].answer(items([1]))
  await tick()
  asker.reset('second')
  showOnScreen(node)
  await tick()
  assert.deepEqual(calls.map((c) => c.q), ['first', 'second'])
  calls[1].answer(items([1]))
  w.destroy()
  asker.reset('third')
  assert.equal(observers.size, 0) // a row that is gone is not looked at again
})

test('a row that shows another clip, or needs nothing any more, is followed', async () => {
  const { ask, calls } = server()
  const asker = createLineAsker(ask, () => {}, '.rows')
  asker.reset('a')
  const node = row('reused')
  const w = asker.watch(node, 1)
  const before = [...observers][0]
  w.update(2)
  before.cb([{ isIntersecting: true }]) // a late notice about the clip that is gone
  await tick()
  assert.equal(calls.length, 0)
  showOnScreen(node)
  await tick()
  assert.deepEqual(calls[0].ids, [2])
  calls[0].answer(items([2]))
  w.update(null)
  assert.equal(watching(node), 0)
  w.destroy()
})

test('a row takes over what matched, and keeps its own picture when no frame did', () => {
  const base = { id: 1, name: 'A001.MOV', thumb: '/thumbnails/poster.jpg', rating: 'good' }
  const frame = withMatch(base, {
    excerpt: '機器人站在橋上', match_start_s: 0, match_words: ['機器', '器人'],
    match_thumbnail_path: '/lib/.arkiv/thumbnails/a001_f2.jpg',
  })
  assert.equal(frame.line, '機器人站在橋上')
  assert.equal(frame.at, 0) // the first second is a time like any other
  assert.deepEqual(frame.words, ['機器', '器人'])
  assert.match(frame.thumb, /a001_f2\.jpg$/)
  assert.equal(frame.rating, 'good')
  const waiting = withMatch(base, { excerpt: '海邊', match_pending: true })
  assert.deepEqual([waiting.at, waiting.words, waiting.pending, waiting.thumb], [null, [], true, base.thumb])
  assert.equal(withMatch(waiting, { excerpt: '船', match_start_s: 4.2 }).pending, false)
  // Found by its name: the row already has the name as its title.
  assert.equal(withMatch(base, { excerpt: '[A001.MOV]' }).line, '')
})
