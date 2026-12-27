// Every transcription preset the backend offers has a name in both languages.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { get } from 'svelte/store'

import { presetName } from '../src/lib/whisperPresets.js'
import { translate, loadLocale } from '../src/lib/i18n.js'

await loadLocale('en')

const config = readFileSync(new URL('../../config.py', import.meta.url), 'utf8')
const block = config.slice(config.indexOf('WHISPER_GUARD_LAYERS = {'))
const presets = [...block.matchAll(/^    (\d+): \{\n        "name": "([^"]+)"/gm)].map((m) => ({ mode: Number(m[1]), name: m[2] }))

test('config.py presets were found', () => {
  assert.ok(presets.length >= 5, JSON.stringify(presets))
})

test('each preset has a name in both languages, with its own number', () => {
  const name = get(presetName)
  for (const p of presets) {
    assert.match(name(p), /[㐀-鿿]/, `preset ${p.mode} has no Chinese name`)
    assert.match(name(p), new RegExp(`^${p.mode} `))
    assert.match(translate('en', name(p)), new RegExp(`^${p.mode} [^㐀-鿿]+$`), `preset ${p.mode} has no English name`)
  }
})

test('an unknown preset keeps the name the backend sent; no preset is empty', () => {
  const name = get(presetName)
  assert.equal(name({ mode: 99, name: '99 +later' }), '99 +later')
  assert.equal(name(null), '')
})
