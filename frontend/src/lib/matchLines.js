// Which sentence of a clip a search result is about, and at which second.
import { cleanExcerpt } from './excerpt.js'
import { thumbUrlFromPath } from './api.js'

// A row or card with what the server says about its match: `it` is an item of
// /api/media?q=, or later one of /api/media/match-lines for the same clip.
//   line     the sentence ('' when the clip was found by its file name alone)
//   at       the second it belongs to, null when there is none
//   words    the words of it that carry the match, for the highlight
//   pending  the sentence is only the clip's own one so far; match-lines knows better
//   thumb    the frame the sentence describes, else the clip's usual picture
export function withMatch(row, it) {
  return {
    ...row,
    line: cleanExcerpt(it.excerpt, row.name),
    at: typeof it.match_start_s === 'number' ? it.match_start_s : null,
    words: it.match_words || [],
    pending: !!it.match_pending,
    thumb: it.match_thumbnail_path ? thumbUrlFromPath(it.match_thumbnail_path) : row.thumb,
  }
}

// A clip that was found by meaning alone comes back marked `match_pending`: which of
// its sentences it was takes the server an embedding per sentence. So the page asks
// for the results somebody is looking at, a few clips at a time, one request after
// the other.
//
//   ask(query, ids) → the body of /api/media/match-lines
//   onLines(items)  → put them into the rows; never called for an earlier search
//   scroller        → selector of the element the rows scroll in
export function createLineAsker(ask, onLines, scroller, size = 5) {
  let query = ''
  let run = 0             // a newer search makes every answer still on its way worthless
  let asked = new Set()
  let queue = []
  let busy = false
  let off = false         // the server cannot answer; the next search tries again
  const rows = new Set()  // one function per watched row: look again where it stands

  async function work() {
    if (busy) return
    busy = true
    while (queue.length) {
      const mine = run
      const ids = queue.splice(0, size)
      let body = null
      try { body = await ask(query, ids) } catch { /* the rows keep what they have */ }
      if (mine !== run) continue
      if (body && body.items && body.items.length) onLines(body.items)
      if (!body || body.search_degraded) {
        off = true
        queue = []
      }
    }
    busy = false
  }

  // A row came near the view. The timeout lets rows that appear together travel together.
  function near(id) {
    if (off || asked.has(id)) return
    asked.add(id)
    queue.push(id)
    setTimeout(work, 0)
  }

  // The rows on the page now belong to this query. A clip that both searches found keeps
  // its row, so the rows that are already there have to be looked at again.
  function reset(q) {
    run++
    query = q
    asked = new Set()
    queue = []
    off = false
    for (const lookAgain of rows) lookAgain()
  }

  // Svelte action: `use:asker.watch={id}` asks for the row once it is within a screen
  // of the view, so that the sentence is usually there before the row is. null = there
  // is nothing to ask for this row.
  function watch(node, id) {
    let observer = null
    function look() {
      if (observer) observer.disconnect()
      observer = null
      if (id == null) return
      const mine = new IntersectionObserver((entries) => {
        // An entry can still arrive after disconnect(), when the row is already another.
        if (mine !== observer || !entries.some((e) => e.isIntersecting)) return
        mine.disconnect()
        near(id)
      }, { root: node.closest(scroller), rootMargin: '100% 0px' })
      observer = mine
      mine.observe(node)
    }
    rows.add(look)
    look()
    return {
      update(next) { id = next; look() },
      destroy() { id = null; look(); rows.delete(look) },
    }
  }

  return { near, reset, watch }
}
