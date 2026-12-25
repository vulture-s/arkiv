import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'

// The interface zoom is CSS `zoom` on <html>. It multiplies everything a style says, viewport
// units included, while @media and innerWidth know nothing of it. So the window is asked in
// two places only, and both divide by the zoom: app.css (--win-w, --win-h) and prefs.js (win).
// Before that every page was a fifth taller than the window at 120%: reaching its lower end
// scrolled the toolbar away.
const SRC = new URL('../src/', import.meta.url).pathname
const MAY = new Set(['app.css', 'lib/prefs.js'])
const files = (dir) => readdirSync(join(SRC, dir), { withFileTypes: true }).flatMap((e) => {
  const path = join(dir, e.name)
  return e.isDirectory() ? files(path) : /\.(svelte|js|css)$/.test(e.name) ? [path] : []
})
const withoutComments = (s) => s.replace(/\/\*[\s\S]*?\*\/|<!--[\s\S]*?-->|(^|\s)\/\/[^\n]*/g, '$1')
const WINDOW = /\b\d*\.?\d+[dsl]?v(?:h|w|min|max)\b|\binner(?:Width|Height)\b|@media[^{]*\b(?:width|height)\b/g

const asksWindow = (text) => [...withoutComments(text).matchAll(WINDOW)].map((m) => m[0])

test('no page or component takes a size from the window past the zoom', () => {
  const found = files('').filter((f) => !MAY.has(f))
    .flatMap((f) => asksWindow(readFileSync(join(SRC, f), 'utf8')).map((what) => `${f}: ${what}`))
  assert.deepEqual(found, [], 'use var(--win-w) / var(--win-h) in a style, $win in a script')
})

test('the check finds what it looks for', () => {
  assert.deepEqual(asksWindow('a { height: 100dvh; width: calc(90vw - 4px) } /* 100vh */'), ['100dvh', '90vw'])
  assert.deepEqual(asksWindow('@media (max-width: 900px) {}\nconst w = window.innerWidth // innerHeight'), ['@media (max-width', 'innerWidth'])
  assert.deepEqual(asksWindow('a { height: calc(var(--win-h) * 0.8) }'), [])
})

test('the style and the script are told the same zoom', () => {
  assert.match(readFileSync(join(SRC, 'lib/prefs.js'), 'utf8'), /setProperty\('--ui-scale', String\(v\)\)/)
  const css = readFileSync(join(SRC, 'app.css'), 'utf8')
  assert.match(css, /--win-w: calc\(100vw \/ var\(--ui-scale\)\)/)
  assert.match(css, /--win-h: calc\(100vh \/ var\(--ui-scale\)\)/)
})
