// "1 clip", "3 clips": English has two forms, Chinese one — node:test.
// The dictionary writes both: '{n} {n|clip|clips}'. See `translate` in src/lib/i18n.js.
import test from 'node:test'
import assert from 'node:assert/strict'

import { loadLocale, localePref, tr } from '../src/lib/i18n.js'
import en from '../src/lib/i18n/en/index.js'

await loadLocale('en')

const COUNTED = /\{(\w+)\|([^{}|]*)\|([^{}|]*)\}/g
const inEnglish = (fn) => {
  localePref.set('en')
  try { return fn() } finally { localePref.set('zh-TW') }
}

test('one takes the singular, every other number the plural', () => {
  const text = '過卡 · {n} 個檔案'
  const say = (n) => inEnglish(() => tr(text, { n }))
  assert.equal(say(1), 'Offload · 1 file')
  assert.equal(say(0), 'Offload · 0 files')
  assert.equal(say(21), 'Offload · 21 files')
  assert.equal(say('1'), 'Offload · 1 file', 'the server may send the number as text')
  assert.equal(say('1,204'), 'Offload · 1,204 files')
  assert.equal(tr(text, { n: 1 }), '過卡 · 1 個檔案', 'Chinese is untouched')
})

test('no text shows the form itself, whatever the number', () => {
  for (const [zh, text] of Object.entries(en)) {
    const names = [...text.matchAll(/\{(\w+)/g)].map((m) => m[1])
    for (const n of [0, 1, 2]) {
      const said = inEnglish(() => tr(zh, Object.fromEntries(names.map((k) => [k, n]))))
      assert.doesNotMatch(said, /[{}]|\d\|/, zh)
    }
  }
})

test('the counted number is one the Chinese text has', () => {
  for (const [zh, text] of Object.entries(en)) {
    for (const [, name] of text.matchAll(COUNTED)) assert.ok(zh.includes(`{${name}}`), `{${name}|…} in 「${zh}」`)
  }
})

test('a number before a plural noun always has its singular', () => {
  // {max} is a fixed limit (never one); the others are no counts
  const FIXED = new Set(['max', 'markers'])
  const hits = []
  for (const text of Object.values(en)) {
    const rest = text.replace(COUNTED, '§')
    for (const [part, name] of rest.matchAll(/\{(\w+)\} (?:[a-z-]+ ){0,2}?[a-z]{3,}s\b/g)) {
      if (!FIXED.has(name) && !/^\{\w+\} from this\b/.test(part)) hits.push(text)
    }
  }
  assert.deepEqual(hits, [], "Write both forms: '{n} {n|clip|clips}'")
})
