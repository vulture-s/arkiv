// What a search hit shows under the clip's name.
//
// The indexed text of every clip starts with its file name in brackets
// ("[A001.MOV] …"), so that searching for a name finds it. The row already has
// that name as its title, so here it is only a repeat. A clip found by name
// alone has nothing else to say, and then the line stays empty.
export function cleanExcerpt(excerpt, filename) {
  const text = String(excerpt || '').trim()
  const name = String(filename || '')
  if (!name) return text
  const rest = text.startsWith(`[${name}]`) ? text.slice(name.length + 2).trim() : text
  return rest === name ? '' : rest
}

// The text cut into pieces for the highlight, [{ text, hit }]: `hit` wherever one of
// the words occurs. Upper and lower case count as the same ("robot" also marks
// "ROBOT") and the pieces keep the spelling of the text. The server compares Chinese
// by pairs of characters, so words overlap: 「寫東」 and 「東西」 give one piece 「寫東西」.
export function markWords(text, words) {
  const s = String(text || '')
  const on = new Array(s.length).fill(false)
  for (const word of words || []) {
    const w = String(word || '').trim()
    if (!w) continue
    const every = new RegExp(w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'giu')
    for (const m of s.matchAll(every)) on.fill(true, m.index, m.index + m[0].length)
  }
  const pieces = []
  for (let from = 0, i = 1; i <= s.length; i++) {
    if (i < s.length && on[i] === on[from]) continue
    pieces.push({ text: s.slice(from, i), hit: on[from] })
    from = i
  }
  return pieces
}
