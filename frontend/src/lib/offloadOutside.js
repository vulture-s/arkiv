// What the card holds beside the chosen source folder (offload.folders_outside_source).
//
// An offload is about one folder. With DCIM/100MSDCF as the source, a run that ends
// "complete" says nothing about DCIM/101MSDCF, and the card gets formatted. So the page
// names what is left out: under the source before the start, and again in the result.
import { tr } from './i18n.js'
import { formatBytes } from './exportFeedback.js'

function whatItIs(item) {
  if (!item.loose) return item.path
  return item.path ? tr('直接放在 {path} 中的檔案', { path: item.path }) : tr('最上層的檔案')
}

// A number only when everything was counted: a part of it would read as all of it.
function howMuch(item) {
  if (item.state === 'cut') return tr('檔案較多，未計算完')
  if (item.state !== 'counted') return tr('無法完整讀取')
  return `${tr('{n} 個檔案', { n: item.files })} · ${formatBytes(item.bytes)}`
}

export const outsideRows = (outside) =>
  (outside?.items || []).map((item) => ({ name: whatItIs(item), amount: howMuch(item) }))

/** The line in the finished result. '' only when it is certain that nothing was left out. */
export function outsideLine(outside, most = 3) {
  if (!outside) return ''
  if (outside.checking) return tr('正在檢查卡上的其他檔案…')
  const names = outsideRows(outside).map((row) => row.name)
  const parts = []
  if (names.length) {
    const first = names.slice(0, most).join(tr('、'))
    const list = names.length > most ? tr('{list}，以及其他 {n} 項', { list: first, n: names.length - most }) : first
    parts.push(tr('本次過卡不包含：{list}。格式化記憶卡之前，請先確認這些檔案已備份。', { list }))
  }
  if (!outside.checked) parts.push(tr('無法確認卡上是否還有其他檔案。格式化記憶卡之前，請先自行確認。'))
  return parts.join(' ')
}
