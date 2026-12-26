// Where interface preferences are kept (language, theme, scale, panels, card size…).
//
// In a browser: localStorage. In the desktop app every launch and every library switch
// is a new origin (a new port), so localStorage is always empty there; the backend puts
// the saved values into the page instead and takes changes back (ui_prefs.py).
// One place at a time: when the page carries them, localStorage is not used at all.

function fromPage() {
  try {
    const v = JSON.parse(document.querySelector('meta[name="arkiv-ui-prefs"]').content)
    return v && typeof v === 'object' ? v : null
  } catch {
    return null // a browser, or no DOM (node:test)
  }
}
const saved = fromPage()

let pending = {}
let sending = false
// One request at a time, always with the newest values: two that overtake each other
// would leave the older choice in the file.
async function send() {
  if (sending) return
  sending = true
  while (Object.keys(pending).length) {
    const prefs = pending
    pending = {}
    try {
      await fetch('/api/ui-prefs', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prefs }),
        keepalive: true, // the window may close right after the click
      })
    } catch { /* backend gone: the choice still holds until the app closes */ }
  }
  sending = false
}

/** The saved text for `key`, or null. */
export function readPref(key) {
  if (saved) return typeof saved[key] === 'string' ? saved[key] : null
  try { return localStorage.getItem(key) } catch { return null }
}

export function writePref(key, value) {
  if (!saved) {
    try { localStorage.setItem(key, value) } catch { /* private mode / quota */ }
    return
  }
  if (saved[key] === value) return
  saved[key] = value
  pending[key] = value
  send()
}

/** Keep `store` under `key`. A svelte store calls a new subscriber at once with the value
 *  it starts with. That is not a choice, so the desktop app does not save it: today's
 *  defaults would be frozen for everybody who never touched the setting. */
export function persist(store, key, format = String) {
  let starting = true
  store.subscribe((v) => {
    if (!(starting && saved)) writePref(key, format(v))
    starting = false
  })
}
