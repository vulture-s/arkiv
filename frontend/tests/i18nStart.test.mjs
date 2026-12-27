// The English dictionary is loaded on demand. An English page has to be English in its first
// paint: main.js mounts when `ready` resolves, so by then the language must have changed.
import test from 'node:test'
import assert from 'node:assert/strict'
import { get } from 'svelte/store'

globalThis.localStorage = { getItem: (k) => (k === 'arkiv.locale' ? 'en' : null), setItem() {} }
const { locale, localePref, ready, t } = await import('../src/lib/i18n.js')

test('Chinese until the dictionary is here, English by the time `ready` resolves', async () => {
  assert.equal(get(locale), 'zh-TW')
  assert.equal(get(t)('重設'), '重設')
  await ready
  assert.equal(get(locale), 'en')
  assert.equal(get(t)('重設'), 'Reset')
})

test('once loaded, switching is immediate in both directions', () => {
  localePref.set('zh-TW')
  assert.equal(get(t)('重設'), '重設')
  localePref.set('en')
  assert.equal(get(t)('重設'), 'Reset')
})
