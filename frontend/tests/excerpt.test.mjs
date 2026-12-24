import { test } from 'node:test'
import assert from 'node:assert/strict'
import { cleanExcerpt } from '../src/lib/excerpt.js'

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
