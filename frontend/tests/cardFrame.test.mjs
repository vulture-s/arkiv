// Pins two layout seams that a screenshot caught and a unit test can't see:
// the selected card's frame and corner ticks, and the top bar's column rule.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const card = readFileSync(new URL('../src/lib/MediaCard.svelte', import.meta.url), 'utf8')
const topbar = readFileSync(new URL('../src/lib/TopBar.svelte', import.meta.url), 'utf8')

test("the selected clip's frame stands on the page, off its pictures", () => {
  // Drawn on a picture it vanished over a bright one.
  const frame = card.match(/\.card\.selected \.strip::after\s*\{([^}]*)\}/)
  assert.ok(frame, 'frame rule not found')
  assert.match(frame[1], /inset:\s*-4px/)
  assert.match(frame[1], /border:\s*1px solid var\(--invert\)/)
})

test('corner ticks hang off the strip, outside the part that clips', () => {
  const pictures = card.match(/<div class="pictures">([\s\S]*?)\n    <\/div>/)
  assert.ok(pictures, 'pictures block not found')
  assert.doesNotMatch(pictures[1], /CornerTick/)
  assert.match(card, /\.pictures \{[^}]*overflow: hidden/)
  assert.doesNotMatch(card.match(/\.strip \{([^}]*)\}/)[1], /overflow/)
})

test('top bar carries no padding of its own, so its column rule meets the inspector edge', () => {
  const rule = topbar.match(/\.topbar\s*\{([^}]*)\}/)
  assert.ok(rule, '.topbar rule not found')
  // Outer columns follow the body's (responsive) panel widths; max-content keeps
  // the logo / actions usable when a panel is hidden and its column is 0.
  assert.match(rule[1], /grid-template-columns:\s*minmax\(var\(--pool-w\), max-content\) 1fr minmax\(var\(--inspector-w\), max-content\)/)
  assert.doesNotMatch(rule[1].replace(/\/\*[\s\S]*?\*\//g, ''), /padding(-[a-z]+)?\s*:/)
})

test('list thumbnails start on the 22px line: no checkbox column ahead of them', () => {
  const live = readFileSync(new URL('../src/routes/MainLive.svelte', import.meta.url), 'utf8')
  const table = live.match(/<table class="medialist"[^>]*>([\s\S]*?)<\/table>/)
  assert.ok(table, 'medialist table not found')
  const firstTh = table[1].match(/<th\b[^>]*>/)
  const firstTd = table[1].match(/<td\b[^>]*>/)
  assert.match(firstTh[0], /class="c-thumb"/)
  assert.match(firstTd[0], /class="c-thumb"/)
  // the pick box rides inside the thumbnail cell instead
  assert.match(table[1], /<td class="c-thumb">\s*<input[^>]*class="lpick"/)
})

test('topbar rules sit on the same side of each boundary as the body columns below', () => {
  // The body draws the boundaries as the pool's RIGHT border and the inspector's
  // LEFT border. When .search drew them instead (its left/right borders), each
  // topbar rule landed 1px on the other side and the lines never met.
  const css = topbar.replace(/\/\*[\s\S]*?\*\//g, '')
  const block = (sel) => (css.match(new RegExp(`\\.${sel}\\s*\\{([^}]*)\\}`)) || [])[1] || ''
  assert.doesNotMatch(block('search'), /border(-left|-right)?\s*:/)
  assert.match(block('logo'), /border-right:\s*1px solid var\(--rule\)/)
  assert.match(block('actions'), /border-left:\s*1px solid var\(--rule\)/)
})
