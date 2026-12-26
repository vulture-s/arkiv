// Every page has a way in, no link leads nowhere, and the query page offers every
// field the backend can filter on.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const SRC = fileURLToPath(new URL('../src', import.meta.url))
const read = (rel) => readFileSync(join(SRC, rel), 'utf8')

const routes = [...read('App.svelte').matchAll(/^\s+'(\/[^']*)':/gm)].map((m) => m[1])
const sources = ['lib', 'routes'].flatMap((d) => readdirSync(join(SRC, d))
  .filter((f) => f.endsWith('.svelte')).map((f) => `${d}/${f}`))

// "#/bins", push('/bins'), location.hash = '#/bins'; the part before ? and ${…}
const links = sources.flatMap((rel) => [...read(rel)
  .matchAll(/(?:href=["'{`]+#|push\(['"`]|location\.hash = ['"`]#)(\/[a-z_/-]*)/g)]
  .map((m) => ({ rel, to: m[1] })))

test('the routes and the links were found', () => {
  assert.ok(routes.includes('/bins') && routes.includes('/query-live'), routes.join(' '))
  assert.ok(links.length >= 20, `only ${links.length} links`)
})

test('every link inside the app leads to a page that exists', () => {
  assert.deepEqual(links.filter((l) => !routes.includes(l.to)).map((l) => `${l.rel} → ${l.to}`), [])
})

test('the main screen always links to the bins and the query page', () => {
  const pool = read('lib/PoolSidebar.svelte')
  const tools = pool.match(/\{#if live\}\s*<!--[\s\S]*?-->\s*<section>([\s\S]*?)<\/section>/)
  assert.ok(tools, 'the tools section is gone, or shows only under some other condition')
  for (const to of ['#/bins', '#/query-live']) {
    const before = tools[1].slice(0, tools[1].indexOf(`href="${to}"`))
    assert.ok(tools[1].includes(`href="${to}"`), `no link to ${to}`)
    assert.equal((before.match(/\{#if/g) || []).length, (before.match(/\{\/if/g) || []).length, `${to} is shown only sometimes`)
  }
})

test('in the smallest window the version and the shortcut hint give way, not the search box', () => {
  const bar = read('lib/TopBar.svelte')
  // from the shell's own width: @media ignores the interface zoom (see shellLayout.js)
  assert.match(bar, /\$: narrow = \$shell\.layout === 'narrow'/)
  assert.doesNotMatch(bar, /@media/)
  assert.match(bar, /\{:else if !narrow\}\s*<Mono[^>]*>\{VERSION\}<\/Mono>\s*\{\/if\}/)
  assert.match(bar, /\{:else if !narrow\}\s*<Mono[^>]*>⌘K<\/Mono>/)
  assert.equal((bar.match(/narrow\}/g) || []).length, 2, 'something else is hidden in the smallest window')
})

test('the query page offers the fields and operators the backend accepts, no more and no fewer', () => {
  const py = readFileSync(new URL('../../query_builder.py', import.meta.url), 'utf8')
  const table = py.slice(py.indexOf('_FIELDS: Dict'), py.indexOf('\n}\n', py.indexOf('_FIELDS: Dict')))
  const backend = Object.fromEntries([...table.matchAll(/^ {4}"(\w+)": \([^{]*\{([^}]*)\}/gm)]
    .map((m) => [m[1], [...m[2].matchAll(/"(\w+)"/g)].map((o) => o[1]).sort()]))
  const page = read('routes/QueryLive.svelte')
  const list = page.slice(page.indexOf('const FIELDS = ['), page.indexOf('\n  ]\n', page.indexOf('const FIELDS = [')))
  const offered = Object.fromEntries([...list.matchAll(/key: '(\w+)', ops: \[([^\]]*)\]/g)]
    .map((m) => [m[1], [...m[2].matchAll(/'(\w+)'/g)].map((o) => o[1]).sort()]))
  assert.ok(Object.keys(backend).length >= 10, 'query_builder._FIELDS was not read')
  assert.deepEqual(offered, backend)

  // and each one has a name on the page
  const labels = page.slice(page.indexOf('$: fieldLabel = {'), page.indexOf('\n  }\n', page.indexOf('$: fieldLabel = {')))
  for (const key of Object.keys(offered)) assert.match(labels, new RegExp(`\\b${key}: `), `${key} has no label`)
})
