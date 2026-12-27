import { test } from 'node:test'
import assert from 'node:assert/strict'
import { cleanExcerpt, markWords } from '../src/lib/excerpt.js'

test('the file name in front of the indexed text is dropped', () => {
  assert.equal(cleanExcerpt('[A001.MOV] 一個人走進廚房', 'A001.MOV'), '一個人走進廚房')
  assert.equal(cleanExcerpt('[a (1) [v2].mp4] text', 'a (1) [v2].mp4'), 'text')
})

test('a hit on the name alone shows no second copy of it', () => {
  assert.equal(cleanExcerpt('A001.MOV', 'A001.MOV'), '')
  assert.equal(cleanExcerpt('[A001.MOV]', 'A001.MOV'), '')
})

test('everything else is left as it is', () => {
  assert.equal(cleanExcerpt('他說 [A001.MOV] 不能用', 'A001.MOV'), '他說 [A001.MOV] 不能用')
  assert.equal(cleanExcerpt('[B002.MOV] text', 'A001.MOV'), '[B002.MOV] text')
  assert.equal(cleanExcerpt('text', ''), 'text')
  assert.equal(cleanExcerpt(null, 'A001.MOV'), '')
  assert.equal(cleanExcerpt(undefined, undefined), '')
})

// The pieces as one line, the marked ones in 【】.
const marked = (text, words) => markWords(text, words).map((p) => (p.hit ? `【${p.text}】` : p.text)).join('')

test('every place a word occurs is marked, upper and lower case alike, in the spelling of the text', () => {
  assert.equal(marked('You have your robotics', ['robot']), 'You have your 【robot】ics')
  assert.equal(marked('印有「KILLER ROBOT」的報紙', [' robot ']), '印有「KILLER 【ROBOT】」的報紙')
  assert.equal(marked('紅色衣服，紅色帽子', ['紅色']), '【紅色】衣服，【紅色】帽子')
})

test('words that overlap or touch become one mark', () => {
  assert.equal(marked('一隻卡通貓在機械室裡寫東西', ['隻貓', '寫東', '東西']), '一隻卡通貓在機械室裡【寫東西】')
  assert.equal(marked('白髮男子', ['白髮', '男子']), '【白髮男子】')
})

test('without a word in it the text is one plain piece', () => {
  assert.deepEqual(markWords('Look, see.', ['robot']), [{ text: 'Look, see.', hit: false }])
  assert.deepEqual(markWords('text', []), [{ text: 'text', hit: false }])
  assert.deepEqual(markWords('text', undefined), [{ text: 'text', hit: false }])
  assert.deepEqual(markWords('text', ['', null]), [{ text: 'text', hit: false }])
  assert.deepEqual(markWords(null, ['robot']), [])
})

test('the pieces always add up to the text', () => {
  // İ is two characters in lower case: marking by position in a lower-cased copy would shift
  const text = 'İstanbul 的 robot，👩‍🚀 robot'
  const pieces = markWords(text, ['robot'])
  assert.equal(pieces.map((p) => p.text).join(''), text)
  assert.deepEqual(pieces.filter((p) => p.hit).map((p) => p.text), ['robot', 'robot'])
})

test('signs in a word are text, not a pattern', () => {
  assert.equal(marked('take (2) [ok] a.b*', ['(2) [ok]']), 'take 【(2) [ok]】 a.b*')
  assert.equal(marked('axb', ['a.b']), 'axb')
  assert.equal(marked('C:\\clips', ['\\']), 'C:【\\】clips')
})
