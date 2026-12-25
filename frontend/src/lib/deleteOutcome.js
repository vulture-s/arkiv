// Turn a delete response into the toast the user should actually read.
//
// Audit 2026-10-09 K1: the toast used to read `r.external` / `r.filename`,
// fields the backend never sends — DELETE /api/media/{id} answers
// {ok, media_id, file_deleted, warning}. So a metadata-only delete (the clip
// lives outside PROJECT_ROOT / ARKIV_MEDIA_ROOTS — every NAS /Volumes library
// by default — or the move into .arkiv/trash failed) was announced as
// 「已移至回收桶」, right under a confirm dialog promising 30-day restore. In
// that case nothing is in the recycle bin and the tags / rating / transcript are
// gone for good; the user has to be told, not reassured.
//
// Pure function so it can be pinned by node:test without mounting Svelte.
//   kind:      'single' | 'bulk'
//   r:         the API response
//   label:     what the confirm dialog called it (filename or "N 支素材")
//   requested: the ids that were sent
// → { msg, kind: 'ok' | 'error', removeIds }  (removeIds = rows that are gone)

import { tr } from './i18n.js'

// A function so it is translated when the toast is built, not at module load.
const notTrashedHint = () => tr('原始檔未移至回收桶，標籤、評分與逐字稿無法還原')

// What media_delete.py files as a warning (in its log as well, so the wording there
// stays); several can arrive joined with "; ". Anything else is shown as it came.
const WARNINGS = [
  [/^external path outside allowed roots/, () => tr('檔案位於素材庫資料夾以外，arkiv 不會移動該處的檔案')],
  [/^file move to trash failed/, () => tr('檔案無法移至回收桶，仍保留於原位置')],
  [/^其他素材列仍引用同一個檔案（id ([^）]*)）/, // i18n-ignore matches the server's text
    (m) => tr('另有素材使用同一個檔案（編號 {ids}），檔案保留於原位置', { ids: m[1] })],
  [/^精選集未能清除此素材（([^）]*)）/, // i18n-ignore matches the server's text
    (m) => tr('無法自精選集移除此素材（{error}）。此編號日後可能由其他素材使用，請檢查精選集的內容', { error: m[1] })],
]

export function deleteWarningText(w) {
  return String(w).split(/; (?!metadata removed)/).map((part) => {
    for (const [re, say] of WARNINGS) {
      const m = re.exec(part)
      if (m) return say(m)
    }
    return part
  }).join('；')
}

export function describeDelete(kind, r, label, requested = []) {
  r = r || {}
  if (kind === 'single') {
    const id = r.media_id != null ? r.media_id : requested[0]
    if (r.file_deleted) {
      if (r.warning) {
        return { msg: tr('已移至回收桶 · {label}（注意：{warning}）', { label, warning: deleteWarningText(r.warning) }), kind: 'error', removeIds: [id] }
      }
      return { msg: tr('已移至回收桶 · {label}', { label }), kind: 'ok', removeIds: [id] }
    }
    return {
      msg: tr('已從素材庫刪除「{label}」：{hint}', { label, hint: notTrashedHint() }) +
        (r.warning ? tr('（{warning}）', { warning: deleteWarningText(r.warning) }) : ''),
      kind: 'error',
      removeIds: [id],
    }
  }

  const deleted = r.deleted || []
  const skipped = r.skipped || [] // not found: already gone, safe to drop from the grid
  const errors = r.errors || []
  const notTrashed = r.not_trashed || []
  const notTrashedIds = new Set(notTrashed.map((x) => x.media_id))
  const otherWarnings = (r.warnings || []).filter((w) => !notTrashedIds.has(w.media_id))
  const trashed = deleted.length - notTrashed.length

  const parts = [tr('已將 {n} 支素材移至回收桶', { n: trashed })]
  if (notTrashed.length) parts.push(tr('{n} 支未移至回收桶（{hint}）', { n: notTrashed.length, hint: notTrashedHint() }))
  if (skipped.length) parts.push(tr('略過 {n} 支（找不到）', { n: skipped.length }))
  if (errors.length) parts.push(tr('{n} 支失敗', { n: errors.length }))
  if (otherWarnings.length) parts.push(tr('{n} 支有警告：{warning}', { n: otherWarnings.length, warning: deleteWarningText(otherWarnings[0].warning) }))

  return {
    msg: parts.join(' · '),
    kind: notTrashed.length || errors.length || otherWarnings.length ? 'error' : 'ok',
    removeIds: [...deleted, ...skipped],
  }
}
