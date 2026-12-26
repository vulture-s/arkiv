// The app's Chinese is formal but plain written Traditional Chinese, in the words people in
// Taiwan use. The rules and the one word for each thing are in src/lib/i18n/WORDING.md; this
// is the part a machine can check.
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
  ['spoken adverb', /太|蠻|超級/, 'leave it out'],
  ['classical written style', /均(?!勻|衡|值|速)|並非|請於|於背景|留空即|方可|予以/, '都, 不是, 請在, 在背景, 留空則'],
  ['another word for a frame', /幀/, '影格'],
  ['another word for a folder', /目錄/, '資料夾'],
  ['another word for the project list', /註冊|登記/, '專案清單, 加入清單'],
  ['another word for the offload', /收卡|拷卡/, '過卡'],
  ['another word for copying', /拷貝/, '複製'],
  ['another word for a background job', /任務/, '背景工作'],
  ['another word for the library', /媒體庫|片庫|此庫|這個庫|素材夾/, '素材庫 (Resolve\'s own is its 媒體池)'],
  ['another word for the timeline', /時間線/, '時間軸'],
  ['another word for the picture analysis', /視覺/, '畫面分析, 畫面描述'],
  ['another word for semantic search', /語義/, '語意'],
  ['the inside of the program', /後端|前端/, 'arkiv 服務, 介面'],
  ['mainland wording', /默認|質量|視頻|軟件|硬件|信息|網絡|用戶|加載|激活|支持|導出|導入|屏幕|鼠標|內存|文件夾|打印|數據|校驗|時長|側欄|快捷鍵|新建|跟隨|語者/, 'Taiwan wording'],
]

const EN_RULES = [
  ['another word for import', /(?<![\w./-])ingest(?![._]\w)/i, 'import'],
  ['another word for the picture analysis', /\bvision\b/i, 'picture analysis, description'],
  ['British spelling', /\blicence|\bcolour/i, 'license, color'],
  ['asks the reader to wait', /\bplease\b/i, 'Try again when it has finished'],
  ['the inside of the program', /\b(backend|frontend)\b/i, 'arkiv service, interface'],
  ['another way to say it did not work', /\b(failed|unable) to\b|n['’]t\b/i, 'could not'],
  ['a key for something on screen', /\bpress\b(?! (Enter|Esc|Space))/i, 'click'],
  ['a dash', / [—–] /, '. , :'],
]

const hits = (text, rules = RULES) => rules.filter(([, re]) => re.test(text)).map(([name, re, use]) => `${name} (${text.match(re)[0]}) → ${use}`)

test('the rules see what they are for', () => {
  assert.equal(hits('你還沒選資料夾').length, 2)
  assert.equal(hits('掃描失敗: {error}').length, 1)
  assert.equal(hits('已就緒，共 {n} 支素材（{m} 支無法讀取）').length, 0)
  assert.equal(hits('校驗均已完成，請於完成後再試').length, 2)
  assert.equal(hits('Failed to ingest — please wait', EN_RULES).length, 4)
  assert.equal(hits('Connect to /ws/ingest, or run `ingest.py`; needs ingest_write', EN_RULES).length, 0)
})

test('every text of the app keeps to them', () => {
  const bad = []
  for (const [name, frag] of Object.entries(FRAGMENTS)) {
    for (const zh of Object.keys(frag)) for (const h of hits(zh)) bad.push(`${name} 「${zh}」 ${h}`)
  }
  assert.deepEqual(bad, [], `${bad.length} against src/lib/i18n/WORDING.md:\n${bad.join('\n')}`)
})

test('and so does every English text', () => {
  const bad = []
  for (const [name, frag] of Object.entries(FRAGMENTS)) {
    for (const en of Object.values(frag)) for (const h of hits(en, EN_RULES)) bad.push(`${name} "${en}" ${h}`)
  }
  assert.deepEqual(bad, [], `${bad.length} against src/lib/i18n/WORDING.md:\n${bad.join('\n')}`)
})
