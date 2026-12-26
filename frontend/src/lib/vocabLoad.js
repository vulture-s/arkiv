// Correction-dictionary load → what the editor may show and whether it may save.
//
// Audit 2026-10-09 K1: a failed GET used to become `rules = []` with no
// message, and Save PUTs the on-screen list over the WHOLE dictionary — so a
// backend blip at page-open turned "add one rule" into "delete every rule".
//   res: GET /api/corrections body ({rules, load_error}) or null
//   err: the thrown error, or null
// → { rules, canSave, msg }
import { apiText, tr } from './i18n.js'

export function vocabLoadState(res, err) {
  if (err) {
    return {
      rules: [],
      canSave: false,
      msg: tr('無法讀取字典（{err}）。為避免覆寫既有規則，已暫停儲存，請重新整理後再試。', { err: err.message || err }),
    }
  }
  const rules = (res && res.rules) || []
  if (res && res.load_error) {
    return {
      rules,
      canSave: true,
      msg: tr('⚠ {err}。目前畫面顯示的不是原有規則；儲存會改寫字典，舊檔保留為 corrections.json.bak，無法解析的原始檔另存為 corrections.json.corrupt-<時間>，之後儲存不會覆寫該檔。', { err: apiText(res, 'load_error') }),
    }
  }
  return { rules, canSave: true, msg: '' }
}
