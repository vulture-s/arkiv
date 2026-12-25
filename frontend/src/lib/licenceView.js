// What Settings → 授權 says about the tier, from /api/entitlements. Kept out of
// the component so the wording for each state is testable without a DOM.
import { tr } from './i18n.js'

export function describeTier(ent) {
  if (!ent) return { label: '—', detail: tr('無法讀取授權狀態：arkiv 服務未回應。') }
  if (ent.pro && ent.licence) {
    const l = ent.licence
    return { label: 'Pro', detail: tr('授權對象：{licensee} · {key} · {issued}', { licensee: l.licensee, key: l.key, issued: l.issued }) }
  }
  if (ent.pro) return { label: 'Pro', detail: tr('由已安裝的 Pro 外掛授權') }
  if (ent.grandfathered) {
    return { label: tr('早期使用者'), detail: tr('此電腦在免費版開始限制專案數量之前就已使用 arkiv，因此可永久使用跨專案搜尋，專案數量也不受限制，不需要匯入授權檔。') }
  }
  return { label: tr('免費版'), detail: tr('最多 {limit} 個專案（目前 {used} 個）；跨專案搜尋需要 Pro 授權。', { limit: ent.free_project_limit, used: ent.projects_used }) }
}

// Read a picked file as a licence record. Rejects with a sentence a person can
// act on — a JSON parse error message is not one.
export async function readLicenceFile(file) {
  if (!file) throw new Error(tr('未選擇檔案'))
  if (file.size > 16 * 1024) throw new Error(tr('檔案過大，不是 arkiv 授權檔'))
  const text = await file.text()
  try { return JSON.parse(text) } catch { throw new Error(tr('此檔案不是 arkiv 授權檔（不是 JSON 格式）')) }
}

// The backend's reasons are written for support (English, exact); the buyer
// gets the same reason as a next step. Unknown reasons pass through verbatim
// rather than being guessed at. Each reason is a thunk so it is translated when
// the message is shown, not when the module loads.
const REASONS = [
  [/not signed/, () => tr('此授權檔沒有簽章。2026-10-08 以前發出的授權檔須重新簽發，請回覆購買時收到的信件，索取新的授權檔')],
  [/signature does not match/, () => tr('簽章不符，檔案可能曾遭修改。請使用收到的原始檔案')],
  [/unknown key/, () => tr('無法辨識簽署此授權的金鑰。請先將 arkiv 更新至最新版本，再匯入授權檔')],
  [/withdrawn/, () => tr('此授權已撤銷')],
  [/not a licence record|missing|malformed|unsupported/, () => tr('此檔案不是 arkiv 授權檔')],
  [/too large/, () => tr('檔案過大，不是 arkiv 授權檔')],
]
export function rejectReason(e) {
  const raw = e?.code === 'licence_rejected' ? e.body?.detail?.message : null
  if (!raw) return e?.message || String(e)
  const hit = REASONS.find(([re]) => re.test(raw))
  return hit ? hit[1]() : tr(raw)
}
