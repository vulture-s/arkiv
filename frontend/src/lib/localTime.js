// The server stores times in UTC, either as "2026-12-24T23:10:05.12+00:00" or, where
// SQLite wrote them, as "2026-12-24 23:10:05" without saying so. Printed as they are,
// everything done before eight in the morning in Taipei carries the day before.
// Not for shoot dates: a camera's clock has no zone, and those are shown as recorded.
const NO_ZONE = /^\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d+)?)?$/
const two = (n) => String(n).padStart(2, '0')

// → "2026-12-25 07:10:05", or '' for nothing. A text that is no time comes back unchanged.
export function localTime(stored) {
  if (!stored) return ''
  const text = String(stored)
  // Old WebKit reads neither the space nor more than three decimals.
  const iso = (NO_ZONE.test(text) ? text + 'Z' : text).replace(' ', 'T').replace(/(\.\d{3})\d+/, '$1')
  const d = new Date(iso)
  if (text.length < 16 || Number.isNaN(d.getTime())) return text
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())} ${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`
}
