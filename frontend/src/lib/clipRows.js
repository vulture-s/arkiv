// How the main page lays clips out. The page is a grid of equal slots; a clip takes one
// slot for every picture it shows, so a longer clip is wider, and every full row ends at
// the right edge. The server chooses the pictures (filmstrip.py): five at most, without
// the ones that look the same, so a fixed camera has one picture however long it ran.

// Width of a slot by card size, and the space between two clips.
export const SLOT_PX = { s: 118, m: 155, l: 220 }
export const GAP = 14

export const slotsIn = (width, slotPx) => Math.max(1, Math.round((width + GAP) / (slotPx + GAP)))

// Height of a picture: 16:9 of one slot.
export const pictureHeight = (width, slots) =>
  Math.max(1, Math.round(((width - GAP * (slots - 1)) / slots) * (9 / 16)))

// How many pictures a clip of this length would like.
const wanted = (sec) => (sec < 10 ? 1 : sec < 20 ? 2 : sec < 60 ? 3 : 4)

// Give the slots that are left at the end of a row to the clips in it that have more
// pictures, first to the one whose pictures stand for the most seconds. False, and
// nothing changed, when they do not have that many.
function widen(row, left) {
  if (row.reduce((sum, c) => sum + c.most - c.n, 0) < left) return false
  for (let i = 0; i < left; i++) {
    row.filter((c) => c.n < c.most).sort((a, b) => b.m.sec / b.n - a.m.sec / a.n)[0].n++
  }
  return true
}

// [{ m, n }]: each clip and its number of slots, in the order given. The last row keeps
// the sizes the clips asked for.
export function layOut(clips, slots) {
  const out = []
  let row = []
  let left = slots
  const next = () => { out.push(...row); row = []; left = slots }
  for (const m of clips) {
    if (!left) next()
    const most = Math.min(slots, m.strip?.length || 1)
    let n = Math.min(most, wanted(m.sec || 0))
    if (n > left) {
      if (n - left > 1 && widen(row, left)) next()
      else n = left
    }
    row.push({ m, n, most })
    left -= n
  }
  next()
  return out.map(({ m, n }) => ({ m, n }))
}

// The pictures for n slots, spread over the clip. One slot shows the poster, which is
// the picture the clip's sentence is about.
export function pictures(m, n) {
  if (n < 2) return [m.thumb]
  const all = m.strip
  return Array.from({ length: n }, (_, i) => all[Math.floor(((i + 0.5) * all.length) / n)])
}

// [{ date, clips }] in the order given. `date` is null for clips without one.
export function byDay(clips) {
  const days = []
  for (const m of clips) {
    const last = days[days.length - 1]
    if (last && last.date === m.shot) last.clips.push(m)
    else days.push({ date: m.shot, clips: [m] })
  }
  return days
}

// "2026-11-09" → { big: '11.09', weekday: '週一', year: '' }. The year is written only
// when it is not this one.
export function dayTitle(date, locale, today = new Date()) {
  const [y, m, d] = date.split('-').map(Number)
  return {
    big: date.slice(5).replace('-', '.'),
    weekday: new Date(y, m - 1, d).toLocaleDateString(locale, { weekday: 'short' }),
    year: y === today.getFullYear() ? '' : String(y),
  }
}

// 0:17, 12:05, 1:02:33. '' for a still and for a length nobody read.
export function clipLength(sec) {
  const s = Math.round(sec || 0)
  if (s < 1) return sec > 0 ? '0:01' : ''
  const p = (n) => String(n).padStart(2, '0')
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  return h ? `${h}:${p(m)}:${p(s % 60)}` : `${m}:${p(s % 60)}`
}
