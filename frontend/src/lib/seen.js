// What the vision model saw in a clip, frame by frame, for the inspector.

// The sentence, or '' when the stored text is not one: "[skipped: unusable frame]"
// for a black or blurred frame, or the first character of a cut-off JSON answer in
// older rows. The same rule as framelines.readable() in the backend.
export function readable(description) {
  const text = String(description || '').trim()
  return /^[[\]{}]/.test(text) ? '' : text
}

// One row per sampled frame. The time is the one the frame was taken at. A library
// analysed before frames had their own table only has the notes, without times, and
// then `t` is null: an evenly spaced guess would look exactly like a real time.
export function sceneRows(detail) {
  const frames = (detail && detail.frames) || []
  const rows = frames.length ? frames : (detail && detail.frame_tags_parsed) || []
  return rows.map((f) => ({
    t: frames.length && Number.isFinite(f.timestamp_s) ? f.timestamp_s : null,
    description: readable(f.description),
    content_type: f.content_type || null,
    atmosphere: f.atmosphere || null,
    energy: f.energy || null,
    edit_position: f.edit_position || null,
    edit_reason: f.edit_reason || null,
    focus_score: f.focus_score ?? null,
  }))
}

// The few sentences there is room for under the player: the first `n`, or the `n`
// around the second the clip was opened at, so the sentence a search found is
// always among them.
export function linesNear(lines, at, n) {
  let i = 0
  if (at != null) {
    lines.forEach((line, k) => { if (Math.abs(line.t - at) < Math.abs(lines[i].t - at)) i = k })
  }
  const from = Math.max(0, Math.min(i - Math.floor(n / 2), lines.length - n))
  return lines.slice(from, from + n)
}

// Index of the sentence for the picture on screen: the last one that has begun.
// Frames are 0.1 s apart at the closest, and a seek lands a few hundredths early.
export function lineAt(lines, now) {
  let found = -1
  lines.forEach((line, i) => { if (line.t != null && line.t <= now + 0.05) found = i })
  return found
}
