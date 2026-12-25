// The colour rules a screenshot is needed to see break: small grey text that is too
// faint to read, the media grid's own background, and where the brand cyan may go.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const SRC = fileURLToPath(new URL('../src', import.meta.url))
const css = readFileSync(join(SRC, 'app.css'), 'utf8')

function tokens(theme) {
  const block = css.match(new RegExp(`\\[data-theme='${theme}'\\] \\{([\\s\\S]*?)\\n\\}`))
  assert.ok(block, `no ${theme} token block`)
  return Object.fromEntries([...block[1].matchAll(/--([a-z0-9-]+):\s*(#[0-9a-f]{6})\b/g)].map((m) => [m[1], m[2]]))
}

// WCAG 2 contrast ratio
function luminance(hex) {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

test('the contrast formula gives the known values', () => {
  assert.equal(contrast('#000000', '#ffffff').toFixed(1), '21.0')
  assert.equal(contrast('#777777', '#ffffff').toFixed(2), '4.48')
})

for (const theme of ['dark', 'light']) {
  test(`${theme}: every text colour reads at 4.5:1 or better on every background text sits on`, () => {
    const t = tokens(theme)
    const low = []
    for (const ink of ['ink', 'ink-2', 'quiet', 'quiet-2']) {
      for (const bg of ['bg', 'surface', 'surface-2']) {
        const c = contrast(t[ink], t[bg])
        if (c < 4.5) low.push(`--${ink} on --${bg}: ${c.toFixed(2)}`)
      }
    }
    assert.deepEqual(low, [])
  })

  test(`${theme}: the selected card's frame stands out from the line round every card`, () => {
    const t = tokens(theme)
    assert.ok(contrast(t.invert, t['card-line']) >= 3, `${t.invert} against ${t['card-line']}`)
  })
}

const mockups = new Set(['Ingest', 'MainStates', 'MainDark', 'MainShell', 'InspectorFull', 'Search', 'Settings', 'Flows', 'Edge', 'Home', 'Gallery']
  .map((n) => `routes/${n}.svelte`))
// every line of the components and pages people use (the /_design mock-ups are left out)
const lines = ['lib', 'routes'].flatMap((dir) => readdirSync(join(SRC, dir))
  .filter((f) => f.endsWith('.svelte') && !mockups.has(`${dir}/${f}`))
  .flatMap((f) => readFileSync(join(SRC, dir, f), 'utf8').split('\n')
    .map((text, i) => ({ rel: `${dir}/${f}`, at: `${dir}/${f}:${i + 1}`, text }))))

test('--surface-3 is only the track of the thin progress bars, never behind text', () => {
  // --quiet-2 is 4.27:1 on it in the dark theme, so it is left out of the check above.
  const uses = lines.filter((l) => l.text.includes('var(--surface-3)'))
  assert.ok(uses.length > 0)
  assert.deepEqual(uses.filter((l) => !/height: [1-4]px/.test(l.text)).map((l) => l.at), [])
})

test('the media grid paints no background; the lines between cards are drawn by the cards', () => {
  // Its background used to show through the 1px gaps as the lines, and filled every
  // cell without a card too: a dark brown slab in the light theme.
  const live = readFileSync(join(SRC, 'routes/MainLive.svelte'), 'utf8')
  const rule = live.match(/\n {2}\.mediagrid \{([^}]*)\}/)
  assert.ok(rule, '.mediagrid rule not found')
  assert.doesNotMatch(rule[1], /background/)
  assert.match(live, /\.mediagrid :global\(\.card\) \{ box-shadow: 0 0 0 1px var\(--card-line\); \}/)
})

test('cyan is not a text colour outside the live and running marks', () => {
  // The brand colour is for progress only: the running file's badge and the two "live"
  // dots. Messages, tags and selected states are ink.
  const allowed = {
    'routes/IngestLive.svelte': ['.stage.running {', '.livedot.on {'],
    'routes/SettingsLive.svelte': ['.livedot {'],
  }
  const found = lines.filter((l) => /(?<![-\w])color:\s*var\(--cyan\)/.test(l.text)
    && !(allowed[l.rel] || []).some((sel) => l.text.includes(sel))).map((l) => `${l.at}  ${l.text.trim().slice(0, 100)}`)
  assert.deepEqual(found, [])
})
