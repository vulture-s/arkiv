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

// The text split around the first place the query occurs, for the highlight:
// { b: before, m: the match, a: after }. Upper and lower case count as the same
// ("robot" also marks "ROBOT"), and m keeps the spelling of the text. A clip that
// was found by meaning has no match: m is empty and nothing gets marked.
export function splitHit(text, query) {
  const s = String(text || '')
  const q = String(query || '').trim()
  const hit = q ? new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'iu').exec(s) : null
  if (!hit) return { b: s, m: '', a: '' }
  return { b: s.slice(0, hit.index), m: hit[0], a: s.slice(hit.index + hit[0].length) }
}
