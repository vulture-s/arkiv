import { test } from 'node:test'
import assert from 'node:assert/strict'
import { writable } from 'svelte/store'

// prefStore.js decides once, when it loads, whether it runs in the desktop app (the page
// carries the saved preferences) or in a browser. Each test loads its own copy.
let n = 0
async function load({ meta = null, stored = {} } = {}) {
  const local = new Map(Object.entries(stored))
  const sent = []
  const waiting = []
  const def = (name, value) => Object.defineProperty(globalThis, name, { value, configurable: true, writable: true })
  def('document', { querySelector: () => (meta === null ? null : { content: meta }) })
  def('localStorage', { getItem: (k) => local.get(k) ?? null, setItem: (k, v) => local.set(k, v) })
  def('fetch', (url, init) => {
    sent.push({ url, method: init.method, prefs: JSON.parse(init.body).prefs })
    return new Promise((ok, fail) => waiting.push({ ok, fail }))
  })
  const mod = await import(`../src/lib/prefStore.js?${++n}`)
  delete globalThis.document
  return { ...mod, local, sent, waiting }
}
const settle = () => new Promise((r) => setTimeout(r))

test('browser: localStorage as before, nothing is sent', async () => {
  const p = await load({ stored: { 'arkiv.theme': 'light' } })
  assert.equal(p.readPref('arkiv.theme'), 'light')
  assert.equal(p.readPref('arkiv.locale'), null)
  const store = writable('dark')
  p.persist(store, 'arkiv.theme')
  assert.equal(p.local.get('arkiv.theme'), 'dark') // written at start too, as it always was
  store.set('system')
  assert.equal(p.local.get('arkiv.theme'), 'system')
  assert.equal(p.sent.length, 0)
})

test('desktop app: reads the page, not what an old port left in localStorage', async () => {
  const p = await load({ meta: '{"arkiv.locale":"en"}', stored: { 'arkiv.locale': 'zh-TW', 'arkiv.theme': 'light' } })
  assert.equal(p.readPref('arkiv.locale'), 'en')
  assert.equal(p.readPref('arkiv.theme'), null)
})

test('desktop app: a choice is sent, a default is not', async () => {
  const p = await load({ meta: '{}' })
  const store = writable('dark')
  p.persist(store, 'arkiv.theme')
  assert.equal(p.sent.length, 0)
  store.set('light')
  assert.deepEqual(p.sent, [{ url: '/api/ui-prefs', method: 'PUT', prefs: { 'arkiv.theme': 'light' } }])
  assert.equal(p.local.size, 0)
  p.waiting[0].ok({ ok: true })
  await settle()
  store.set('dark') // back to the default is a choice as well
  assert.deepEqual(p.sent[1].prefs, { 'arkiv.theme': 'dark' })
})

test('desktop app: changes made while one is on its way go out together, newest value', async () => {
  const p = await load({ meta: '{}' })
  p.writePref('arkiv.uiScale', '1.1')
  p.writePref('arkiv.uiScale', '1.2')
  p.writePref('arkiv.uiScale', '1.3')
  p.writePref('arkiv.locale', 'en')
  assert.equal(p.sent.length, 1)
  p.waiting[0].ok({ ok: true })
  await settle()
  assert.deepEqual(p.sent.map((s) => s.prefs), [
    { 'arkiv.uiScale': '1.1' },
    { 'arkiv.uiScale': '1.3', 'arkiv.locale': 'en' },
  ])
})

test('desktop app: a failed request does not stop the next one', async () => {
  const p = await load({ meta: '{}' })
  p.writePref('arkiv.theme', 'light')
  p.waiting[0].fail(new Error('backend gone'))
  await settle()
  assert.equal(p.readPref('arkiv.theme'), 'light')
  p.writePref('arkiv.theme', 'system')
  assert.equal(p.sent.length, 2)
})

test('damaged contents count as a browser, not as a crash', async () => {
  const p = await load({ meta: '{oops', stored: { 'arkiv.theme': 'light' } })
  assert.equal(p.readPref('arkiv.theme'), 'light')
})
