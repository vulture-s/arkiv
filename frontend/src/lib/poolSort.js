import { readPref, writePref } from './prefStore.js'

// Media pool sort order. Keys are the backend's db.SORT_MAP keys — the list is
// paginated server-side, so sorting only the loaded page would be wrong.
// (tests/test_db.py checks every key here exists in SORT_MAP.)
// Labels are zh-TW i18n keys (#581); `t` only marks them for the coverage scan —
// the component renders them with $t(label) so they follow a locale switch.
const t = (s) => s
export const POOL_SORTS = [
  ['date', t('匯入 新→舊')],
  ['date_old', t('匯入 舊→新')],
  ['shot_new', t('拍攝 新→舊')],
  ['shot_old', t('拍攝 舊→新')],
  ['name', t('檔名 A→Z')],
  ['name_desc', t('檔名 Z→A')],
  ['duration', t('長度 長→短')],
  ['duration_asc', t('長度 短→長')],
  ['size', t('檔案大小 大→小')],
  ['size_asc', t('檔案大小 小→大')],
  ['rating', t('評分')],
]
// The page is divided by shoot day in the two shoot-date orders, so it opens in one.
export const DEFAULT_POOL_SORT = 'shot_new'
const KEY = 'arkiv.poolsort'
const VALID = new Set(POOL_SORTS.map(([k]) => k))

// List-view column headers → their sorts, first = the direction a first click
// picks (newest / largest / longest first; names A→Z). A column with one entry
// only turns on.
export const COLUMN_SORTS = {
  name: ['name', t('name_desc')],
  rating: ['rating'],
  duration: ['duration', t('duration_asc')],
  size: ['size', t('size_asc')],
  shot: ['shot_new', t('shot_old')],
  date: ['date', t('date_old')],
}
// Which way each sort runs, for the header arrow.
const ASCENDING = new Set(['date_old', 'shot_old', 'name', 'duration_asc', 'size_asc'])

// Clicking a header: another column → its first direction; the active column →
// the other direction.
export function nextColumnSort(column, current) {
  const opts = COLUMN_SORTS[column]
  if (!opts) return current
  const i = opts.indexOf(current)
  return i < 0 ? opts[0] : opts[(i + 1) % opts.length]
}

// '↑' / '↓' when `column` is the active sort, '' otherwise.
export function columnArrow(column, current) {
  const opts = COLUMN_SORTS[column]
  if (!opts || !opts.includes(current)) return ''
  if (column === 'rating') return '↓'
  return ASCENDING.has(current) ? '↑' : '↓'
}

export function loadPoolSort() {
  const v = readPref(KEY)
  return VALID.has(v) ? v : DEFAULT_POOL_SORT
}

export function savePoolSort(v) {
  if (VALID.has(v)) writePref(KEY, v)
}
