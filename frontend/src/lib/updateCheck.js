// The opt-in check for a newer release (Settings → System; backend: update_check.py).
// One store, so the top bar and the Settings row cannot disagree. Kept out of the
// components so the wording for each state is testable without a DOM.
import { writable } from 'svelte/store'
import * as api from './api.js'
import { tr } from './i18n.js'

// A constant on purpose: the link never comes from what GitHub answered.
export const RELEASES_PAGE = 'https://github.com/vulture-s/arkiv/releases/latest'

export const updateState = writable(null) // null = not known (backend down, or older than this UI)

// Cheap enough for every screen: the backend answers from its own file, and asks
// GitHub only when the switch is on and the last answer is a day old.
export async function loadUpdateState() {
  try { updateState.set(await api.getUpdateCheck()) } catch { /* no answer = nothing to show */ }
}

export async function setUpdateCheck(enabled) {
  updateState.set(await api.setUpdateCheck({ enabled }))
}

const two = (n) => String(n).padStart(2, '0')
function stamp(seconds) {
  const d = new Date(seconds * 1000)
  return `${two(d.getMonth() + 1)}-${two(d.getDate())} ${two(d.getHours())}:${two(d.getMinutes())}`
}

// What the Settings row says next to the switch; '' while it is off.
export function describeUpdate(s) {
  if (!s?.enabled) return ''
  const parts = []
  if (s.newer) parts.push(tr('有新版 {v}', { v: s.latest }))
  else if (s.latest) parts.push(tr('已是最新版本（{when} 檢查）', { when: stamp(s.checked_at) }))
  if (s.failed) parts.push(tr('無法取得最新版號，稍後會再試一次'))
  return parts.join(' · ')
}
