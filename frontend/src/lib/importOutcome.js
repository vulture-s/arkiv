// How an import ended, as the import screen shows it. Pure, so it can be tested.

// A run the user (or the watchdog) stopped has its own notice; it is not a failure.
export function importFailed(complete, halted) {
  if (!complete || complete.missed || halted) return false
  return !!complete.returncode || complete.failed > 0
}

// Once the run is over nothing is still running: a cell left on 'running' is
// where that clip stopped.
export function rowState(state, runOver) {
  return runOver && state === 'running' ? 'stopped' : state
}
