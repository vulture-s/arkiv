// How an import ended, as the import screen shows it. Pure, so it can be tested.

// A run the user stopped is not a failure. One that a time limit stopped is.
export function importFailed(complete, halted) {
  if (!complete || complete.missed) return false
  if (halted) return halted.reason !== 'cancelled'
  return !!complete.returncode || complete.failed > 0
}

// The `halted` notice for a `complete` message: what this screen already heard, or,
// when it was opened after the run was stopped, what `complete` carries about it.
export function haltedFrom(complete, heard) {
  if (heard || !complete.halted) return heard
  const { halted: reason, error, error_key, error_params } = complete
  return { reason, error, error_key, error_params }
}

// Once the run is over nothing is still running: a cell left on 'running' is
// where that clip stopped.
export function rowState(state, runOver) {
  return runOver && state === 'running' ? 'stopped' : state
}
