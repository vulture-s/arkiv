// Same-name conflict on offload → the rename dialog (Hevin 2026-10-09 23:14).
//
// The run used to end with an "EXISTS" tag buried in the recent-files list and a
// red "exit 1" — easy to read past, and nothing told the DIT the card was NOT
// fully backed up. Now a `needs_rename` done event must open the dialog by
// itself, and the card must not read as done / formattable until every
// conflict is renamed-and-verified. These pin the decisions the Svelte view
// makes off the stream (node:test, no runner dependency).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import {
  conflictsFromDone, shouldOpenRenameDialog, cardStatus, canFormat,
  checkNewName, applyResolveResult, statusLine, notCopiedRows, drivesComplete, runFailed,
} from '../src/lib/offloadConflicts.js'

const item = (over = {}) => ({
  dst: '/Volumes/B1', rel: 'CLIP/C0001.MP4', source: '/Volumes/Untitled/CLIP/C0001.MP4',
  card: 'Untitled', suggested_name: 'C0001 (2).MP4', suggested_rel: 'CLIP/C0001 (2).MP4',
  existing: { size: 10, mtime: '2026-10-08T01:00:00+00:00', hash_prefix: 'aaaaaaaaaaaa' },
  incoming: { size: 12, mtime: '2026-10-09T01:00:00+00:00', hash_prefix: null },
  ...over,
})

const doneNeedsRename = {
  type: 'done', code: 3, status: 'needs_rename',
  summary: { '/Volumes/B1': { status: 'needs_rename', verified_files: 1, failed_files: 0, needs_rename: [item()] } },
  needs_rename: [item()],
}

test('a needs_rename done event opens the dialog — not just an EXISTS tag', () => {
  assert.equal(shouldOpenRenameDialog(doneNeedsRename), true)
  const rows = conflictsFromDone(doneNeedsRename)
  assert.equal(rows.length, 1)
  assert.equal(rows[0].name, 'C0001 (2).MP4', 'the input is prefilled with the suggestion')
  assert.equal(rows[0].state, 'pending')
})

test('older done events without the top-level list still open it (from summary)', () => {
  const ev = { ...doneNeedsRename, needs_rename: undefined, status: undefined }
  assert.equal(shouldOpenRenameDialog(ev), true)
  assert.equal(conflictsFromDone(ev).length, 1)
})

test('a clean run does not open the dialog and is the only formattable state', () => {
  const ok = { type: 'done', code: 0, status: 'done', summary: { '/Volumes/B1': { status: 'done', needs_rename: [] } } }
  assert.equal(shouldOpenRenameDialog(ok), false)
  assert.equal(cardStatus(ok), 'done')
  assert.equal(canFormat(cardStatus(ok)), true)
  for (const s of ['needs_rename', 'incomplete', 'failed', 'running', undefined]) {
    assert.equal(canFormat(s), false, `${s} must never read as formattable`)
  }
})

test('card status is never done while a conflict is pending, even with code 0', () => {
  assert.equal(cardStatus(doneNeedsRename), 'needs_rename')
  // defensive: a stale/odd code 0 with a pending conflict is still not done
  assert.equal(cardStatus({ ...doneNeedsRename, code: 0, status: undefined }), 'needs_rename')
  assert.equal(cardStatus({ type: 'done', code: 1, summary: {} }), 'failed')
})

test('the status line warns not to format until resolved', () => {
  assert.match(statusLine('needs_rename', 1), /不可格式化|請勿格式化/)
  assert.match(statusLine('incomplete', 1), /未備份/)
  assert.match(statusLine('done', 0), /完成/)
})

test('client-side name check mirrors the server (traversal, separators, reserved)', () => {
  for (const bad of ['', '   ', '../x.MP4', 'a/b.MP4', 'a\\b.MP4', '..', '.hidden', 'x.partial', ' lead.MP4']) {
    assert.notEqual(checkNewName(bad), '', `${JSON.stringify(bad)} should be rejected`)
  }
  assert.equal(checkNewName('C0001_cardB.MP4'), '')
  assert.equal(checkNewName('C0001 (2).MP4'), '')
})

test('resolve results drive the rows and the card status', () => {
  const rows = conflictsFromDone(doneNeedsRename)
  const second = item({ rel: 'CLIP/C0003.MP4', suggested_name: 'C0003 (2).MP4' })
  rows.push({ ...second, name: second.suggested_name, state: 'pending' })

  const partial = applyResolveResult(rows, rows[0], {
    status: 'needs_rename', file: { status: 'verified', dst_rel: 'CLIP/C0001 (2).MP4' }, summary: {},
  })
  assert.equal(partial.rows[0].state, 'renamed')
  assert.equal(partial.rows[1].state, 'pending')
  assert.equal(partial.status, 'needs_rename')

  const skipped = applyResolveResult(partial.rows, partial.rows[1], {
    status: 'incomplete', file: { status: 'skipped_unbacked' }, summary: {},
  })
  assert.equal(skipped.rows[1].state, 'skipped')
  assert.equal(skipped.status, 'incomplete')
  assert.equal(canFormat(skipped.status), false)
})

// ── files left on the card (2 .heic used to vanish while the screen said complete) ──
const doneWithLeftovers = {
  type: 'done', code: 5, status: 'incomplete', left_on_card: 3,
  not_copied: {
    heic: { count: 2, examples: ['DCIM/100APPLE/IMG_0003.HEIC', 'DCIM/100APPLE/IMG_0004.heic'] },
    os_metadata: { count: 9, examples: ['.DS_Store'] },
    unreadable: { count: 1, examples: ['PRIVATE/LOCKED'] },
  },
  summary: { '/Volumes/B1': { status: 'incomplete', verified_files: 3, failed_files: 0, skipped_unbacked: [] } },
}

test('files left on the card are listed with a count, and the card is not formattable', () => {
  const rows = notCopiedRows(doneWithLeftovers)
  assert.deepEqual(rows.map((r) => [r.reason, r.count, r.blocks]),
    [['heic', 2, true], ['unreadable', 1, true], ['os_metadata', 9, false]])
  assert.ok(rows.every((r) => r.label && r.label !== r.reason), 'every known reason has words, not a code')
  assert.equal(canFormat(cardStatus(doneWithLeftovers)), false)
  assert.match(statusLine('incomplete', 0, 3), /3/)
  assert.notEqual(statusLine('incomplete', 0, 3), statusLine('incomplete', 0, 0), 'skipping a conflict keeps its own wording')
})

test('a count wins over a stray "done", an unknown reason is still shown, an older server shows nothing', () => {
  assert.equal(cardStatus({ type: 'done', code: 0, status: 'done', left_on_card: 1 }), 'incomplete')
  assert.deepEqual(notCopiedRows({ not_copied: { new_reason: { count: 1, examples: ['x'] } } })
    .map((r) => [r.label, r.blocks]), [['new_reason', true]])
  assert.deepEqual(notCopiedRows({ type: 'done', code: 0 }), [])
  assert.deepEqual(notCopiedRows(null), [])
})

// ── a run that ended without a result (backend gone, connection dropped, refused) ──
test('a finished run without a result is a failure, never "complete"', () => {
  assert.equal(runFailed({ summary: null, code: 1, card: '' }), true)
  assert.equal(runFailed({ summary: null, code: 1, card: 'failed' }), true)
  assert.equal(runFailed({ summary: null, code: 0, card: 'done' }), true, 'no summary = the server never said so')
})

test('the page asks runFailed, and its "do not format" line can turn red', () => {
  const read = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8')
  const page = read('routes/Offload.svelte')
  assert.match(page, /\$: anyFailed = [^\n]*runFailed\(\{ summary, code: doneCode, card \}\)/)
  assert.match(page, /\{#if err\}<Mono [^>]*class="errtext">\{phase === 'done' \? `\$\{statusLine\('failed'\)\}/,
    'a network error must not replace the warning')
  // Svelte drops an attribute a component does not declare, without a word.
  assert.match(read('lib/Mono.svelte'), /export \{ klass as class \}[\s\S]*<span class="ak-mono \{klass\}"/)
})

test('only a clean result counts as not failed', () => {
  const drive = (over) => ({ '/Volumes/B1': { status: 'done', verified_files: 3, failed_files: 0, ...over } })
  assert.equal(runFailed({ summary: drive(), code: 0, card: 'done' }), false)
  assert.equal(runFailed({ summary: drive({ failed_files: 1 }), code: 0, card: 'done' }), true)
  assert.equal(runFailed({ summary: drive({ error: 'mhl' }), code: 0, card: 'done' }), true, 'no manifest = no verified copy')
  assert.equal(runFailed({ summary: drive(), code: 5, card: 'incomplete' }), true)
  assert.equal(runFailed({ summary: drive(), code: 0, card: 'incomplete' }), true)
})

test('ingest is offered only when every drive holds all it was given', () => {
  assert.equal(drivesComplete(doneWithLeftovers.summary), true)
  const with_ = (over) => ({ '/a': { status: 'incomplete', failed_files: 0, skipped_unbacked: [], ...over } })
  assert.equal(drivesComplete(with_({ skipped_unbacked: ['CLIP/C0001.MP4'] })), false)
  assert.equal(drivesComplete(with_({ status: 'partial', failed_files: 1 })), false)
  assert.equal(drivesComplete(with_({ status: 'failed', error: 'mhl' })), false)
  assert.equal(drivesComplete({}), false)
})
