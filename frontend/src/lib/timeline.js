// The numbers behind the strip under the player (ClipTimeline.svelte): the clip's
// pictures, its sound and where somebody speaks, all on the clip's own length.

// What the strip needs from a clip's detail: every sampled frame that has a picture,
// and the seconds at which a cut was detected. Frames taken at even distances
// ("fixed-sample") are not cuts and get no line.
export function clipFrames(detail, toUrl) {
  return ((detail && detail.frames) || [])
    .filter((f) => f.thumbnail_path && Number.isFinite(f.timestamp_s))
    .map((f) => ({
      t: f.timestamp_s,
      url: toUrl(f.thumbnail_path),
      cut: f.boundary_source === 'scene-detect' || f.boundary_source === 'dissolve',
    }))
    .sort((a, b) => a.t - b.t)
}

// The picture for each of n equal stretches of the clip: the frame nearest to the
// middle of the stretch.
export function cells(frames, length, n) {
  if (!frames.length || !(length > 0)) return []
  return Array.from({ length: n }, (_, i) => {
    const middle = ((i + 0.5) / n) * length
    return frames.reduce((best, f) => (Math.abs(f.t - middle) < Math.abs(best.t - middle) ? f : best))
  })
}

// Stretches of speech as fractions of the clip, from the transcript's segments. Two
// that touch are one.
export function speechParts(segments, length) {
  if (!(length > 0)) return []
  const parts = []
  for (const s of segments || []) {
    const from = Math.max(0, s.start / length)
    const to = Math.min(1, s.end / length)
    if (!(to > from)) continue
    const last = parts[parts.length - 1]
    if (last && from - last.to < 0.004) last.to = Math.max(last.to, to)
    else parts.push({ from, to })
  }
  return parts
}

// n bars, 0..1 high. `spoken` is null when there is no transcript to say so.
export function bars(peaks, n, speech) {
  return Array.from({ length: n }, (_, i) => {
    const at = (i + 0.5) / n
    return {
      h: (peaks && peaks.length && peaks[Math.min(peaks.length - 1, Math.floor(at * peaks.length))]) || 0,
      spoken: speech.length ? speech.some((p) => at >= p.from && at < p.to) : null,
    }
  })
}
