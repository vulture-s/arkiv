import { test } from 'node:test'
import assert from 'node:assert/strict'
import { cleanExcerpt, splitHit } from '../src/lib/excerpt.js'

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

test('the first match is split out, upper and lower case alike, in the spelling of the text', () => {
  assert.deepEqual(splitHit('You have your robotics', 'robot'), { b: 'You have your ', m: 'robot', a: 'ics' })
  assert.deepEqual(splitHit('印有「KILLER ROBOT」的報紙', ' robot '), { b: '印有「KILLER ', m: 'ROBOT', a: '」的報紙' })
  assert.deepEqual(splitHit('紅色衣服，紅色帽子', '紅色'), { b: '', m: '紅色', a: '衣服，紅色帽子' })
})

test('a clip found by meaning marks nothing', () => {
  assert.deepEqual(splitHit('Look, see.', 'robot'), { b: 'Look, see.', m: '', a: '' })
  assert.deepEqual(splitHit('text', ''), { b: 'text', m: '', a: '' })
  assert.deepEqual(splitHit(null, 'robot'), { b: '', m: '', a: '' })
})

test('signs in the query are text, not a pattern', () => {
  assert.deepEqual(splitHit('take (2) [ok] a.b*', '(2) [ok]'), { b: 'take ', m: '(2) [ok]', a: ' a.b*' })
  assert.equal(splitHit('axb', 'a.b').m, '')
  assert.equal(splitHit('C:\\clips', '\\').m, '\\')
})
