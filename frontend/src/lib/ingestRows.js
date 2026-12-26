// How far each file of a running import has come, from the events the server sends.
// `complete` is a parameter, not a variable of the page: a template redraws only for what it
// can see it uses, and the last row used to stay "in progress" after the run had ended.

export const STAGES = ['probe', 'transcribe', 'thumbnail', 'frames', 'vision']
const VISION = STAGES.indexOf('vision')

// Reached index in the canonical pipeline for a row: -1 (none) up to 4 (vision).
// A "done" file (phase 1 complete) has cleared probe→frames even if its last
// event was an earlier stage; vision only lights up once its own event lands.
export function reached(r) {
  const idx = r.stage ? STAGES.indexOf(r.stage) : -1
  return r.status === 'done' && idx < VISION - 1 ? VISION - 1 : idx
}

// State of one column. `shown` = the stages that have a column, in order.
export function stageState(si, r, complete, shown) {
  if (r.status === 'skipped' || r.status === 'moved') return r.status
  const R = reached(r)
  if (si === VISION && r.missing) return 'failed'
  // The run is over. Pictures are described after all files were read, so a file that never got
  // that far (analysis switched off or stopped, or sound only) has no description.
  if (complete && r.status === 'done') return si === VISION && R < VISION ? 'skipped' : 'done'
  if (r.status === 'failed') {
    // The column the file stopped in; frames has none, so that is the next one.
    const at = shown.findIndex((s) => s >= R)
    const own = shown.indexOf(si)
    return own < at ? 'done' : own === at ? 'failed' : 'queued'
  }
  if (R > si) return 'done'
  if (R === si) return r.status === 'done' && si < VISION ? 'done' : 'running'
  return 'queued'
}

// Progress of one row (probe 20% … vision 100%).
export function rowPercent(r, complete) {
  if (r.status === 'skipped' || r.status === 'moved') return 100
  if (complete && r.status === 'done') return 100
  const R = reached(r)
  return R < 0 ? 0 : Math.round(((R + 1) / STAGES.length) * 100)
}
