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
