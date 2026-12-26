// Desktop library switching (#561).
//
// The desktop app used to have exactly one library (app_local_data_dir/arkiv).
// Switching means restarting the backend on another root, which only the Tauri
// shell can do — so the commands live in main.rs (`library_state`,
// `switch_library`) and are reached through `window.__TAURI__.core.invoke`, the
// same global pickFolder.js uses. In a plain browser none of this exists and the
// sidebar stays the read-only list it always was.

/** True only inside the desktop shell. */
import { tr, apiText } from './i18n.js'

export function canSwitchLibrary() {
  return typeof window !== 'undefined' && !!window.__TAURI__?.core?.invoke
}

/** {active, default} absolute paths, or null outside the desktop shell. */
export async function libraryState() {
  if (!canSwitchLibrary()) return null
  return window.__TAURI__.core.invoke('library_state')
}

/** Restart the backend on `path`. On success the shell reloads the window onto
 *  the new backend, so the promise may never resolve; on refusal it rejects with
 *  the reason (busy, missing folder, new backend did not start) — show it through
 *  shellErrorText(). */
export async function switchLibrary(path) {
  if (!canSwitchLibrary()) throw new Error(tr('只有桌面版可以切換素材庫'))
  return window.__TAURI__.core.invoke('switch_library', { path })
}

/** What the shell refused with → the sentence in the UI language. The shell sends
 *  what the API sends (main.rs `Msg`: message, message_key, message_params); a value
 *  can itself be such a message. Anything else (an Error, a plain string) as it is. */
export function shellErrorText(e) {
  if (!e?.message_key) return String(e?.message ?? e ?? '')
  const params = Object.entries(e.message_params || {}).map(([k, v]) => [k, v && typeof v === 'object' ? shellErrorText(v) : v])
  return apiText({ ...e, message_params: Object.fromEntries(params) })
}

// Thunks so each label is translated when the message is built, not at module load.
const JOB_LABELS = {
  ingest: () => tr('匯入'),
  offload: () => tr('過卡'),
  embed_rebuild: () => tr('重建語意搜尋索引'),
  retranscribe: () => tr('重新轉錄'),
  proxy_build: () => tr('批次建立 proxy'),
  editor_proxy_build: () => tr('建立剪輯用 proxy'),
  sample_seed: () => tr('載入範例素材'),
  model_pull: () => tr('下載 AI 模型'),
  vision: () => tr('畫面描述'),
  bin_copy: () => tr('將精選集加入專案'),
}

/** /api/library/busy → the sentence shown instead of switching. null = not busy. */
export function busyMessage(busy) {
  if (!busy || !busy.busy) return null
  const names = (busy.jobs || []).map((j) => (Object.prototype.hasOwnProperty.call(JOB_LABELS, j) ? JOB_LABELS[j]() : j))
  return tr('下列工作正在進行中：{jobs}。請在完成後再切換素材庫（切換時 arkiv 服務會重新啟動，進行中的工作會中斷）。', {
    jobs: names.join(tr('、')) || tr('背景工作'),
  })
}

const norm = (p) => String(p || '').replace(/[\\/]+$/, '').toLowerCase()

/** Last path segment, for both separators. */
export function baseName(path) {
  const parts = String(path || '').split(/[\\/]+/).filter(Boolean)
  return parts.length ? parts[parts.length - 1] : tr('素材庫')
}

/** `base`, or `base 2`, `base 3`… — the registry refuses duplicate names (409). */
export function uniqueName(base, existing) {
  const taken = new Set((existing || []).map((n) => String(n)))
  if (!taken.has(base)) return base
  for (let i = 2; ; i++) if (!taken.has(`${base} ${i}`)) return `${base} ${i}`
}

/**
 * Sidebar rows. Registry entries come first as before; `is_current` is the
 * backend's answer to "which one is open" (it holds PROJECT_ROOT, we don't).
 * In the desktop shell the built-in library also gets a row when the registry
 * does not list it — otherwise switching away from it leaves no way back.
 */
export function libraryRows({ registryProjects, stats, projectName, libState }) {
  if (!stats) return null
  const open = { id: 'cur', name: projectName, count: stats.total, active: true, path: libState?.active ?? null }
  const reg = registryProjects || []
  const rows = reg.map((p) => ({
    id: `reg:${p.name}`,
    name: p.name,
    count: p.is_current ? stats.total : null,
    active: !!p.is_current,
    path: p.path || null,
  }))
  const out = rows.some((r) => r.active) ? rows : [open, ...rows]
  if (libState?.default) {
    const known = out.some((r) => r.path && norm(r.path) === norm(libState.default))
    const openIsDefault = norm(libState.active) === norm(libState.default)
    if (!known && !openIsDefault) {
      out.push({ id: 'builtin', name: tr('內建素材庫'), count: null, active: false, path: libState.default })
    }
  }
  return out
}
