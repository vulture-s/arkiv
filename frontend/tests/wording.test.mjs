// The app's Chinese is formal written Traditional Chinese (Taiwan). The rules and the one
// word for each thing are in src/lib/i18n/WORDING.md; this is the part a machine can check.
import test from 'node:test'
import assert from 'node:assert/strict'

import { FRAGMENTS } from '../src/lib/i18n/en/index.js'

const HAN = '\\u3400-\\u9fff'
const RULES = [
  ['addresses the reader', /[你您妳]/, 'leave the person out'],
  ['a dash', /—|–(?!\d)/, '，。：'],
  ['half-width punctuation after Chinese', new RegExp(`[${HAN}）」』}][:;,?!]`), '：；，？！'],
  ['half-width bracket next to Chinese', new RegExp(`[${HAN}]\\(|\\)[${HAN}]`), '（）'],
  ['three dots', /\.\.\./, '…'],
  ['spoken "not yet"', /還沒|還缺|還在|還要/, '尚未, 尚缺, 仍在'],
  ['spoken "cannot"', /播不|讀不|連不|打不開|認不|對不上|找不著|不能/, '無法 …, 不一致, 無法辨識'],
  ['spoken verb', /跑|蓋掉|關掉|砍|丟掉|拿掉|弄|搞|改名|跳過|打開|裝好|重裝/, '執行, 覆寫, 關閉, 移除, 重新命名, 略過, 開啟, 安裝'],
  ['spoken ending', /好了|完了|[吧呢啊喔囉啦](?!、)/, '…完成'],
  ['spoken adverb', /就(?!緒)|都|太|蠻|超級/, '即, 均, 過'],
  ['another word for a frame', /幀/, '影格'],
  ['another word for a folder', /目錄/, '資料夾'],
  ['another word for registering', /註冊/, '登記'],
  ['another word for copying', /拷貝/, '複製'],
  ['another word for a background job', /任務/, '背景工作'],
  ['another word for the library', /媒體庫|片庫|此庫|這個庫|素材夾/, '素材庫 (Resolve\'s own is its 媒體池)'],
  ['another word for the timeline', /時間線/, '時間軸'],
  ['another word for the picture analysis', /視覺/, '畫面分析, 畫面描述'],
  ['another word for semantic search', /語義/, '語意'],
  ['the inside of the program', /後端|前端/, 'arkiv 服務, 介面'],
  ['mainland wording', /默認|質量|視頻|軟件|硬件|信息|網絡|用戶|加載|激活|支持|導出|導入|屏幕|鼠標|內存|文件夾|打印|數據/, 'Taiwan wording'],
]

const hits = (text) => RULES.filter(([, re]) => re.test(text)).map(([name, re, use]) => `${name} (${text.match(re)[0]}) → ${use}`)

test('the rules see what they are for', () => {
  assert.equal(hits('你還沒選資料夾').length, 2)
  assert.equal(hits('掃描失敗: {error}').length, 1)
  assert.equal(hits('已就緒，共 {n} 支素材（{m} 支無法讀取）').length, 0)
})

test('every text of the app keeps to them', () => {
  const bad = []
  for (const [name, frag] of Object.entries(FRAGMENTS)) {
    for (const zh of Object.keys(frag)) for (const h of hits(zh)) bad.push(`${name} 「${zh}」 ${h}`)
  }
  assert.deepEqual(bad, [], `${bad.length} against src/lib/i18n/WORDING.md:\n${bad.join('\n')}`)
})
