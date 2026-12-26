// The other half of the i18n gate: English written straight into the live UI.
//
// i18n.test.mjs stops unwrapped Chinese. Nothing stopped the opposite, so the
// Chinese UI filled up with "SCAN", "Effective settings", "New ingest" next to
// Chinese labels: text that never went through $t() looks the same in both
// languages. This reads the templates with Svelte's own parser and collects what
// a person can see: text, visible attributes, and string literals an expression
// can print (not the ones it only compares with).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { parse } from 'svelte/compiler'

import { liveFiles, SRC } from './i18nScan.mjs'

// Dev-only page, reachable by typing its address (App.svelte).
const SKIP = new Set(['routes/Live.svelte'])
const VISIBLE_ATTR = new Set(['title', 'placeholder', 'aria-label', 'alt',
  // props our own components print
  'label', 'message', 'confirmLabel', 'cancelLabel', 'hint', 'note', 'sub', 'text', 'heading'])

// Film and file jargon, units, product names: the same word in both languages.
const SAME_IN_BOTH = /\b(OK|arkiv|EDL|FCPXML|SRT|VTT|TXT|CSV|MHL|LUT|LOG|TC|ISO|IN|OUT|ESC|Remotion|Whisper|Ollama|ffmpeg|fps|ms|MB|GB|MiB|Furutech)\b/g
// Paths, file names, API addresses, model ids, {rename} tokens: anything holding . / \ _ : ~ { }
const CODE_LIKE = /\S*[./\\_:~{}]\S*/g

const CJK = /[㐀-鿿]/

export function visibleEnglish(src) {
  const out = []
  const lineOf = (i) => src.slice(0, i).split('\n').length
  const check = (text, at) => {
    if (CJK.test(text)) return // i18n.test.mjs handles it
    if (/[A-Za-z]{2,}/.test(text.replace(CODE_LIKE, ' ').replace(SAME_IN_BOTH, ' '))) out.push({ line: lineOf(at), text: text.trim().replace(/\s+/g, ' ') })
  }
  // What can this expression print? Follow the branches, not the conditions or the call arguments.
  const printed = (n) => {
    if (!n) return
    if (n.type === 'Literal' && typeof n.value === 'string') check(n.value, n.start)
    else if (n.type === 'TemplateLiteral') { n.quasis.forEach((q) => check(q.value.cooked ?? q.value.raw, q.start)); n.expressions.forEach(printed) }
    else if (n.type === 'ConditionalExpression') { printed(n.consequent); printed(n.alternate) }
    else if (n.type === 'LogicalExpression') { if (n.operator !== '&&') printed(n.left); printed(n.right) }
    else if (n.type === 'BinaryExpression' && n.operator === '+') { printed(n.left); printed(n.right) }
  }
  const walk = (n) => {
    if (!n || typeof n !== 'object') return
    if (Array.isArray(n)) { n.forEach(walk); return }
    if (n.type === 'RegularElement' && ['code', 'style', 'script'].includes(n.name)) return
    if (n.type === 'Text') { check(n.data, n.start); return }
    if (n.type === 'ExpressionTag') { printed(n.expression); return }
    if (n.type === 'Attribute') { if (VISIBLE_ATTR.has(n.name)) walk(n.value); return }
    if (/Directive$/.test(n.type || '')) return
    // Blocks and elements: only the parts that hold more template.
    for (const k of ['nodes', 'fragment', 'attributes', 'consequent', 'alternate', 'body', 'fallback', 'pending', 'then', 'catch']) walk(n[k])
  }
  walk(parse(src, { modern: true }).fragment)
  return out
}

test('the scan sees printed English, and only that', () => {
  const src = [
    '<button title="Scan the folder">{$t(\'掃描\')}</button>',
    "<b>{phase === 'done' ? 'Finished' : $t('進行中')}</b>",
    '<span class="chip">New ingest</span>',
    '<Mono>{n} fps · TC</Mono>',
    '<code>python watch.py</code>',
    "{#if mode === 'list'}<i>~/Movies/inbox</i>{:else}<i>Grid</i>{/if}",
    "{#each rows as r}<u>{r.name || 'Untitled'}</u>{/each}",
  ].join('\n')
  assert.deepEqual(visibleEnglish(src).map((h) => `${h.line} ${h.text}`),
    ['1 Scan the folder', '2 Finished', '3 New ingest', '6 Grid', '7 Untitled'])
})

test('no English is written straight into the live UI', () => {
  const hits = []
  for (const rel of liveFiles()) {
    if (!rel.endsWith('.svelte') || SKIP.has(rel)) continue
    for (const h of visibleEnglish(readFileSync(join(SRC, rel), 'utf8'))) hits.push(`${rel}:${h.line}  ${h.text}`)
  }
  assert.deepEqual(hits, [], 'Wrap it: {$t(\'中文\')} with the English in src/lib/i18n/en/. If it really is the same word in both languages, add it to SAME_IN_BOTH.')
})
