// Transcript 「選字 → 校正」 — the pure half of the inspector's correction flow.
//
// The inspector turns a DOM selection into plain facts (which segment each end of
// the selection sits in, the selected string, that segment's text) and hands them
// here; everything that decides *what gets sent* to POST /api/corrections/learn
// lives in this file so it can be tested without a DOM.
//
// Contract with the backend (corrections.learn): `from` must be non-empty and
// differ from `to`; the rule is upserted on `from`. A global rule rewrites EVERY
// occurrence of `from` in the project, so the `from` we send must be exactly the
// characters the user selected inside one segment — never text spliced across two
// segments (no stored segment contains that string, so it would be a rule that
// can never fire on the text the user was looking at).

import { tr } from './i18n.js'

export const MAX_FROM = 120
export const MAX_TO = 200
const CROSS = () => tr('選取範圍跨越兩段以上，每次僅能校正同一段落內的文字')

// sel: { startSeg, endSeg, text, segText }
//   startSeg / endSeg — segment index of each end of the selection, or null when
//                       that end is outside any transcript text node (timecode
//                       column, another panel…)
//   text              — window.getSelection().toString()
//   segText           — the text of segment startSeg as rendered
// → { ok: true, from, seg } | { ok: false, reason }   (reason is user-facing)
export function selectionToFrom(sel) {
  if (!sel) return { ok: false, reason: 'empty' }
  const raw = typeof sel.text === 'string' ? sel.text : ''
  if (!raw.trim()) return { ok: false, reason: 'empty' }
  const { startSeg, endSeg } = sel
  if (startSeg == null || endSeg == null) {
    // One end landed outside the text spans. If the selection spans a line
    // break it ran into another segment; otherwise it grabbed the timecode.
    if (/[\r\n]/.test(raw.trim())) {
      return { ok: false, reason: CROSS() }
    }
    return { ok: false, reason: tr('請僅選取逐字稿文字，不要包含時間碼') }
  }
  if (startSeg !== endSeg) {
    return { ok: false, reason: CROSS() }
  }
  // Selections pick up stray whitespace/newlines at the edges (double-click on a
  // word followed by a space, triple-click a line). Trim them; anything inside
  // is kept verbatim because the rule matches literally.
  const from = raw.replace(/^\s+|\s+$/g, '')
  if (/[\r\n]/.test(from)) {
    return { ok: false, reason: CROSS() }
  }
  if (typeof sel.segText === 'string' && !sel.segText.includes(from)) {
    // Defensive: the DOM said one segment but the string isn't in it (e.g. the
    // segment re-rendered under the selection). Sending it would teach a rule
    // that matches nothing the user can see.
    return { ok: false, reason: tr('選取的文字不在此段落內，請重新選取') }
  }
  if (from.length > MAX_FROM) {
    return { ok: false, reason: tr('選取範圍過長（{n} 字）。請選取一個詞或較短的文字，最多 {max} 字。', { n: from.length, max: MAX_FROM }) }
  }
  return { ok: true, from, seg: startSeg }
}

// → { ok: true, from, to } | { ok: false, reason }
export function validateCorrection(from, to) {
  const f = typeof from === 'string' ? from.trim() : ''
  const t = typeof to === 'string' ? to.trim() : ''
  if (!f) return { ok: false, reason: tr('未選取要校正的文字') }
  if (!t) return { ok: false, reason: tr('請輸入正確寫法') }
  if (t === f) return { ok: false, reason: tr('正確寫法與原文相同') }
  if (t.length > MAX_TO) return { ok: false, reason: tr('正確寫法過長（最多 {max} 字）', { max: MAX_TO }) }
  return { ok: true, from: f, to: t }
}

// Toast text for a successful learn response.
// res: { rule:{from,to}, created, hotword, applied?:{media_updated,total_hits} }
export function describeLearn(res, applyRequested) {
  const r = (res && res.rule) || {}
  const parts = [tr('已新增規則：「{from}」→「{to}」', { from: r.from, to: r.to }) + (res && res.created === false ? tr('（更新既有規則）') : '')]
  if (res && res.hotword) parts.push(tr('下次轉錄時將提供給模型參考'))
  if (applyRequested) {
    const a = res && res.applied
    if (!a) parts.push(tr('（未回報改寫結果）'))
    else if (!a.media_updated) parts.push(tr('素材庫的逐字稿中沒有符合的文字，未修改'))
    else parts.push(tr('已修改 {n} 支素材，共 {hits} 處（可在「設定 → 進階 → 批次套用」還原）', { n: a.media_updated, hits: a.total_hits }))
  } else {
    parts.push(tr('未修改既有逐字稿'))
  }
  return parts.join(tr('；'))
}
