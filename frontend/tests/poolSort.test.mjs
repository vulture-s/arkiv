import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { POOL_SORTS, DEFAULT_POOL_SORT, loadPoolSort, savePoolSort } from '../src/lib/poolSort.js'
import { mediaParams } from '../src/lib/shotYear.js'

const mem = (init = {}) => {
  const m = new Map(Object.entries(init))
  return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)) }
}
const use = (value) => Object.defineProperty(globalThis, 'localStorage', { value, configurable: true })

test('offers shoot-date sorts in both directions', () => {
  const keys = POOL_SORTS.map(([k]) => k)
  assert.ok(keys.includes('shot_new') && keys.includes('shot_old'))
  assert.equal(new Set(keys).size, keys.length)
})

test('round-trips the choice and rejects unknown / broken storage', () => {
  use(mem())
  assert.equal(loadPoolSort(), DEFAULT_POOL_SORT)
  savePoolSort('shot_old')
  assert.equal(loadPoolSort(), 'shot_old')
  savePoolSort('not-a-sort')
  assert.equal(loadPoolSort(), 'shot_old')
  use(mem({ 'arkiv.poolsort': 'bogus' }))
  assert.equal(loadPoolSort(), DEFAULT_POOL_SORT)
  use({ getItem() { throw new Error('denied') }, setItem() { throw new Error('denied') } })
  assert.equal(loadPoolSort(), DEFAULT_POOL_SORT)
  assert.doesNotThrow(() => savePoolSort('name'))
})

test('mediaParams carries the sort to every page request', () => {
  assert.equal(mediaParams({ limit: 60, sort: 'shot_new' }).sort, 'shot_new')
  assert.equal(mediaParams({ limit: 60, offset: 60, sort: 'shot_old', shotYear: '2025' }).sort, 'shot_old')
  assert.ok(!('sort' in mediaParams({ limit: 60 })))
})

test('column header click picks a first direction, then toggles', async () => {
  const { nextColumnSort, columnArrow, COLUMN_SORTS } = await import('../src/lib/poolSort.js')
  const keys = new Set(POOL_SORTS.map(([k]) => k))
  for (const opts of Object.values(COLUMN_SORTS)) for (const k of opts) assert.ok(keys.has(k), k)
  assert.equal(nextColumnSort('shot', 'date'), 'shot_new')
  assert.equal(nextColumnSort('shot', 'shot_new'), 'shot_old')
  assert.equal(nextColumnSort('shot', 'shot_old'), 'shot_new')
  assert.equal(nextColumnSort('rating', 'rating'), 'rating')
  assert.equal(nextColumnSort('nope', 'size'), 'size')
  assert.equal(columnArrow('shot', 'shot_old'), '↑')
  assert.equal(columnArrow('shot', 'shot_new'), '↓')
  assert.equal(columnArrow('name', 'name'), '↑')
  assert.equal(columnArrow('date', 'shot_new'), '')
  // A search is not in any of the menu's orders, so no column is marked.
  assert.equal(columnArrow('name', ''), '')
})

test('a search shows "Relevance", not the order picked for browsing', () => {
  const live = readFileSync(new URL('../src/routes/MainLive.svelte', import.meta.url), 'utf8')
  assert.ok(live.includes("orderedBy = r.ranked ? 'match' : 'sort'"), 'the server says whether text ranked the result')
  const from = live.indexOf("{#if orderedBy === 'sort'}")
  const menu = live.slice(from, live.indexOf('{/if}', from))
  assert.ok(from > 0 && menu.includes('bind:value={poolSort}'), 'the menu is there while browsing')
  assert.match(menu.slice(menu.indexOf("orderedBy === 'match'")), /disabled[^>]*>.*依相關度/)
  const heads = live.split('\n').filter((line) => line.includes('class="sorth"'))
  assert.equal(heads.length, 6)
  for (const head of heads) {
    assert.ok(head.includes('disabled={!shownSort}') && !head.includes('poolSort'), head.trim().slice(0, 80))
  }
})
