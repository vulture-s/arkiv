// Settings → Projects: first-run guidance + human-readable registry feedback.
//
// Why this exists (2026-10-20 Windows first-run walkthrough): a new user opened
// the desktop app, saw the "ADD PROJECT" form (name / path / tags) and read it as
// "start a new project here". They registered a NAS folder of raw footage. But
// the registry only records OTHER, already-built arkiv libraries so search can
// span them — it never creates a library and never imports media. The real way
// to start is + INGEST. These helpers decide when to say so, and translate the
// backend's terse registry errors / health codes into sentences a user can act on.
import { tr, apiErrorText } from './i18n.js'

/** Media the user brought in themselves: `total` minus the bundled sample clips
 *  (the server auto-seeds a fresh library with them, so total > 0 does NOT mean
 *  "this person has started"). null when the total is unknown — callers must not
 *  show first-run guidance on a guess. */
export function ownMediaCount(stats, sample) {
  const total = stats && Number.isFinite(stats.total) ? stats.total : null
  if (total === null) return null
  const sampleN = sample && sample.loaded && Array.isArray(sample.media_ids) ? sample.media_ids.length : 0
  return Math.max(0, total - sampleN)
}

/** True only when we KNOW the open library holds none of the user's own media. */
export function needsIngestHint(stats, sample) {
  return ownMediaCount(stats, sample) === 0
}

/** Health code (from /api/projects/health) → short user-facing label. */
// A function, not a constant: labels resolve in the current UI language at call time.
const healthLabels = () => ({
  ok: tr('正常'),
  path_not_found: tr('找不到資料夾'),
  db_missing: tr('不是 arkiv 素材庫'),
  chroma_missing: tr('索引不完整'),
  nas_unmounted: tr('NAS 未連線'),
  timeout: tr('逾時'),
})
export function healthLabel(status) {
  if (!status) return '—'
  return healthLabels()[status] || status
}

/** Follow-up note after a successful add, based on the new entry's health. The
 *  backend only checks that the path EXISTS — a plain footage folder registers
 *  fine but is not a library. Say so instead of a cheerful "已加入". */
export function addedMessage(name, status) {
  if (status === 'db_missing') {
    return tr('已加入 {name}，但此資料夾中沒有 arkiv 素材庫（找不到 .arkiv/），因此不會出現在搜尋結果中。若要匯入素材，請回到素材庫頁面按「＋ 匯入」；此項目可以從清單移除。', { name })
  }
  if (status === 'path_not_found') return tr('已加入 {name}，但目前找不到此資料夾。', { name })
  if (status === 'nas_unmounted') return tr('已加入 {name}，但 NAS 目前未連線，連線後才能搜尋。', { name })
  return tr('已加入 {name}', { name })
}

/** ApiError from POST /api/projects → sentence. */
export function addErrorMessage(err, name) {
  const status = err && err.status
  // Prefer the backend's own detail over ApiError's "arkiv API 400 on …：" wrapper.
  const d = err && err.body && typeof err.body === 'object' ? err.body.detail : null
  const msg = (d && typeof d === 'object' ? d.message : d) || (err && err.message) || ''
  if (status === 409) return tr('已有名稱為「{name}」的專案，請改用其他名稱。', { name })
  // Matching runs on the raw text (English registry phrases); what is SHOWN
  // goes through the dictionary (#634).
  const shown = d ? apiErrorText(err) : msg
  if (status === 403) return shown || tr('目前的方案無法再新增專案。')
  if (/project path not found/i.test(msg)) return tr('找不到此資料夾。請確認路徑正確，且 NAS 已連線。')
  if (/already registered/i.test(msg)) return tr('此資料夾已在專案清單中。')
  return tr('新增失敗：{msg}', { msg: shown || tr('不明錯誤') })
}
