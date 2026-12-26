// What the card holds beside the chosen source folder: the texts, and where the page asks and says it.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { outsideRows, outsideLine } from '../src/lib/offloadOutside.js'
import { loadLocale, localePref } from '../src/lib/i18n.js'

await loadLocale('en')
const inEnglish = (fn) => {
  localePref.set('en')
  try { return fn() } finally { localePref.set('zh-TW') }
}

const folder = (path, files = 12, bytes = 3.4 * 1024 ** 3) => ({ path, loose: false, files, bytes, state: 'counted' })
const answer = (items, over = {}) => ({ root: '/Volumes/CARD', checked: true, items, ...over })
const page = readFileSync(new URL('../src/routes/Offload.svelte', import.meta.url), 'utf8')
const between = (from, to) => page.slice(page.indexOf(from), page.indexOf(to, page.indexOf(from)))

test('a folder is named by its path on the card, with files and size', () => {
  assert.deepEqual(outsideRows(answer([folder('DCIM/101MSDCF')])), [{ name: 'DCIM/101MSDCF', amount: '12 個檔案 · 3.4 GB' }])
  assert.equal(inEnglish(() => outsideRows(answer([folder('PRIVATE', 1, 2048)])))[0].amount, '1 file · 2.0 KB')
})

test('files lying loose say where they lie', () => {
  const rows = outsideRows(answer([{ ...folder('DCIM', 1, 7), loose: true }, { ...folder('', 1, 7), loose: true }]))
  assert.deepEqual(rows.map((r) => r.name), ['直接放在 DCIM 中的檔案', '最上層的檔案'])
})

test('what was not counted to the end shows no number', () => {
  const rows = outsideRows(answer([
    { path: 'A', loose: false, files: null, bytes: null, state: 'cut' },
    { path: 'B', loose: false, files: null, bytes: null, state: 'unreadable' },
  ]))
  assert.deepEqual(rows.map((r) => r.amount), ['檔案較多，未計算完', '無法完整讀取'])
})

test('the result names the folders that were left out', () => {
  assert.equal(outsideLine(answer([folder('DCIM/101MSDCF'), folder('PRIVATE')])),
    '本次過卡不包含：DCIM/101MSDCF、PRIVATE。格式化記憶卡之前，請先確認這些檔案已備份。')
  const five = answer(['A', 'B', 'C', 'D', 'E'].map((p) => folder(p)))
  assert.match(outsideLine(five), /：A、B、C，以及其他 2 項。/)
  assert.equal(inEnglish(() => outsideLine(five)),
    'Not part of this offload: A, B, C and 2 more. Before you format the card, make sure these files are backed up.')
})

test('the result is silent only when nothing was left out for certain', () => {
  assert.equal(outsideLine(answer([])), '')
  assert.equal(outsideLine(undefined), '')
  assert.match(outsideLine(answer([], { checked: false })), /^無法確認卡上是否還有其他檔案/)
  assert.match(outsideLine(answer([], { checking: true })), /^正在檢查/)
  const some = outsideLine(answer([folder('PRIVATE')], { checked: false }))
  assert.match(some, /PRIVATE/)
  assert.match(some, /無法確認/)
})

test('the page asks when a source is chosen, at the preview and at the start, and waits for none of them', () => {
  assert.match(page, /if \(p\) \{ src = p; checkOutside\(p\) \}/)
  assert.match(page, /on:change=\{\(\) => checkOutside\(src\.trim\(\)\)\}/)
  assert.match(between('async function doPreview()', 'async function doRun()'), /checkOutside\(src\.trim\(\)\)/)
  assert.match(between('async function doRun()', 'getReader'), /if \(!outsideBySrc\[runSrc\]\) checkOutside\(runSrc\)/)
  assert.doesNotMatch(page, /await checkOutside/)
})

test('a check that failed is said; only a folder that is not there is left to the preview', () => {
  const check = between('async function checkOutside', 'function useWholeCard')
  assert.match(check, /e\?\.status === 400 \? null : \{ root: null, checked: false, items: \[\] \}/)
})

test('the result speaks of the card as it was at the run, not of the field or of a later check', () => {
  assert.match(page, /\$: notIncluded = phase === 'done' \? outsideLine\(runOutside\) : ''/)
  assert.match(between('async function doRun()', 'getReader'), /checkOutside\(runSrc\)\s+runOutside = outsideBySrc\[runSrc\]/)
  assert.match(page, /if \(runOutside\?\.checking && runOutside === outsideBySrc\[path\]\) runOutside = answer/)
  assert.match(page, /\{#if notIncluded\}<div class="notincluded" role="status">\{notIncluded\}<\/div>\{\/if\}/)
})

test('one press changes the source to the whole card and previews it again', () => {
  assert.match(between('function useWholeCard', '$: liveDsts'), /src = outside\.root\s+doPreview\(\)/)
  assert.match(page, /on:whole=\{useWholeCard\}/)
})

test('beside the new line the list of files and the bar keep their place on the smallest window', () => {
  assert.match(page, /\.rowsbox \{ flex: 1 0 52px; overflow: auto;/)
  assert.match(page, /\.bar \{ flex: none; height: 6px;/)
})

test('the notice is not red: nothing failed', () => {
  const notice = readFileSync(new URL('../src/lib/OffloadOutside.svelte', import.meta.url), 'utf8')
  assert.doesNotMatch(notice, /--danger/)
  assert.doesNotMatch(page.match(/\.notincluded \{[^}]*\}/)[0], /--danger/)
})
