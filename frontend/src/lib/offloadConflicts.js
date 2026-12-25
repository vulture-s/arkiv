// Offload same-name conflicts → rename dialog (Hevin 2026-10-09 23:14).
//
// The backend never overwrites an existing backup. When the destination already
// holds a DIFFERENT file with the incoming clip's name, the run ends with
// status "needs_rename" and one item per conflict (both sides' size / mtime /
// hash prefix + a suggested free name). This module holds the decisions the
// Offload view makes off that: open the dialog, prefill the names, and — the
// part that protects footage — whether the card may read as done. Only "done"
// (every clip on every drive, verified, with a manifest) is formattable.
import { tr } from './i18n.js'

const flatten = (summary) =>
  Object.values(summary || {}).flatMap((s) => (s && Array.isArray(s.needs_rename) ? s.needs_rename : []))

/** Conflict items from a `done` event → dialog rows (name prefilled). */
export function conflictsFromDone(ev) {
  const items = Array.isArray(ev?.needs_rename) ? ev.needs_rename : flatten(ev?.summary)
  return items.map((it) => ({ ...it, name: it.suggested_name || '', state: 'pending', error: '' }))
}

export const shouldOpenRenameDialog = (ev) => conflictsFromDone(ev).length > 0

/** One word for the card: done | needs_rename | incomplete | failed. */
export function cardStatus(ev) {
  if (!ev) return 'failed'
  if (conflictsFromDone(ev).length) return 'needs_rename'
  const status = ev.status || (ev.code === 0 ? 'done' : 'failed')
  return status === 'done' && ev.left_on_card > 0 ? 'incomplete' : status
}

// What the run left on the card, by reason (offload.NOT_COPIED_LABELS). Every file
// the scan passes over is counted there — a .heic used to be dropped without a word
// and the card still read as complete. Only the OS's own files may stay behind.
const NOT_COPIED = {
  photos: () => tr('DCIM 中的相片（依設定留在卡上）'),
  heic: () => tr('.heic 相片（依設定不複製）'),
  mhl: () => tr('卡上原有的 MHL 校驗清單'),
  partial: () => tr('未複製完成的暫存檔（.partial）'),
  trash: () => tr('記憶卡垃圾桶中的檔案'),
  symlink: () => tr('指向資料夾的連結，或已失效的連結（不處理）'),
  special: () => tr('非一般檔案的項目'),
  unreadable: () => tr('無法讀取的資料夾或檔案'),
  os_metadata: () => tr('系統檔案（可忽略）'),
}

/** `not_copied` of a preview or done event → rows for the screen, blocking ones first. */
export function notCopiedRows(ev) {
  return Object.entries(ev?.not_copied || {})
    .map(([reason, item]) => ({
      reason, count: item?.count || 0, examples: item?.examples || [],
      label: NOT_COPIED[reason] ? NOT_COPIED[reason]() : reason, blocks: reason !== 'os_metadata',
    }))
    .filter((r) => r.count > 0)
    .sort((a, b) => Number(b.blocks) - Number(a.blocks) || b.count - a.count)
}

/** Every drive holds all it was given — ingesting from it is fine even when the card
 *  itself still has files on it. */
export const drivesComplete = (summary) => {
  const rows = Object.values(summary || {})
  return rows.length > 0 && rows.every((s) => !s.failed_files && !s.error && !s.skipped_unbacked?.length
    && (s.status === 'done' || s.status === 'incomplete'))
}

export const canFormat = (status) => status === 'done'

/** Did a run that is over fail? No summary means the server's `done` event never
 *  came (backend gone, connection dropped, request refused): that is a failure.
 *  The page used to read it as "nothing failed" and headed a half-copied card
 *  "Offload — complete" over a full bar. */
export const runFailed = ({ summary, code, card }) =>
  !summary || code !== 0 || !canFormat(card)
  || Object.values(summary).some((s) => s.failed_files > 0 || s.error)

export function statusLine(status, pending = 0, left = 0) {
  switch (status) {
    case 'done': return tr('✓ 收卡完成，所選來源的檔案均已通過校驗')
    case 'needs_rename': return tr('⚠ {n} 個檔案有同名衝突，須重新命名。記憶卡尚未完整備份，請勿格式化', { n: pending })
    case 'incomplete': return left > 0
      ? tr('✗ 卡上至少有 {n} 個檔案尚未備份，請勿格式化', { n: left })
      : tr('✗ 有檔案未備份（已略過）。記憶卡尚未完整備份，請勿格式化')
    default: return tr('✗ 收卡過程有檔案失敗，請勿格式化')
  }
}

// Mirrors offload._validate_new_name so the user hears about a bad name before
// a round-trip; the server is still the authority.
const BAD = /[\\/:*?"<>|\x00-\x1f\x7f]/
export function checkNewName(name) {
  const n = String(name ?? '')
  if (!n.trim()) return tr('檔名不可空白')
  if (n !== n.trim()) return tr('檔名前後不可有空白')
  if (BAD.test(n)) return tr('僅可輸入檔名，不可包含 / \\ : * ? " < > | 等字元')
  if (n.startsWith('.')) return tr('檔名不可以「.」開頭')
  const low = n.toLowerCase()
  if (low.endsWith('.partial') || low.endsWith('.mhl') || low === 'ascmhl') return tr('此副檔名保留供收卡流程使用')
  if (new TextEncoder().encode(n).length > 255) return tr('檔名過長')
  return ''
}

/** Fold one /api/offload/resolve reply into the rows + card status. */
export function applyResolveResult(rows, row, result) {
  const fileStatus = result?.file?.status
  const next = rows.map((r) => {
    if (r.dst !== row.dst || r.rel !== row.rel) return r
    if (fileStatus === 'verified') return { ...r, state: 'renamed', error: '', dst_rel: result.file.dst_rel }
    if (fileStatus === 'skipped_unbacked') return { ...r, state: 'skipped', error: '' }
    return { ...r, state: 'error', error: (result?.file?.error && tr(result.file.error)) || tr('重新複製失敗') }
  })
  return { rows: next, status: result?.status || 'failed', summary: result?.summary }
}
