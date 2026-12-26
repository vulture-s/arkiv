// The transcription presets by name. /api/ingest/engines sends config.py's own
// names, which are English ("2 +zh hint"); a preset missing here keeps that name.
import { derived } from 'svelte/store'
import { t } from './i18n.js'

// $presetName(m) → text, for one of the API's {mode, name} rows.
export const presetName = derived(t, ($t) => {
  const names = {
    0: $t('0 基本（medium 模型）'),
    1: $t('1 ＋large-v3-turbo 模型'),
    2: $t('2 ＋中文提示'),
    3: $t('3 ＋防幻覺'),
    4: $t('4 ＋LLM 潤稿'),
  }
  return (m) => (m ? names[m.mode] || m.name : '')
})
