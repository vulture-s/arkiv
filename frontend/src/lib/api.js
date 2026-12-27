// arkiv API client — thin fetch layer over the FastAPI backend (server.py).
// Dev: Vite proxies /api + /thumbnails → http://localhost:8501 (vite.config.js).
// Prod/Tauri: set VITE_API_URL to the backend origin.
// Loopback (127.0.0.1) is token-free (ARKIV_TRUST_LOOPBACK); remote needs a
// Bearer token — pass via setToken().
//
// Shapes confirmed against a live empty DB (2026-05-30):
//   /api/stats    → {total, with_transcript, with_thumb, total_duration_s,
//                    total_size_mb, langs:{}, rating:{good,ng,review,unrated}, top_tags:[]}
//   /api/projects → {projects:[], total}
//   /api/media    → {items:[], total, search:bool}
//   /api/tags     → []

import { get } from 'svelte/store'
import { tr, apiText, locale } from './i18n.js'

const BASE = import.meta.env?.VITE_API_URL ?? ''

let _token = null
export function setToken(t) {
  _token = t || null
  try {
    if (_token) localStorage.setItem('arkiv_token', _token)
    else localStorage.removeItem('arkiv_token')
  } catch (e) {}
}
export function initToken() {
  try {
    const fromUrl = new URLSearchParams(location.search).get('token')
    if (fromUrl) {
      setToken(fromUrl)
      const u = new URL(location.href)
      u.searchParams.delete('token')
      history.replaceState(null, '', u.pathname + u.search + u.hash)
      return
    }
    const stored = localStorage.getItem('arkiv_token')
    if (stored) setToken(stored)
  } catch (e) {}
}
initToken()

class ApiError extends Error {
  constructor(status, path, body) {
    // What the page shows (toasts, forms) is this message. When the server says in a
    // sentence what went wrong ({detail: "…"}, or a refusal's {detail: {code, message}}),
    // the message is that sentence, in the language of the interface (#634); the status and
    // the address stay on the error itself. Only without a sentence (a validation list, a
    // bare 500) is the technical line better than nothing.
    const detail = body && typeof body === 'object' ? body.detail : body
    const reason =
      detail && typeof detail === 'object' && typeof detail.message === 'string'
        ? tr(detail.message)
        : typeof detail === 'string' && detail && detail !== body
          ? apiText(body, 'detail')
          : ''
    const rest = detail ? `: ${typeof detail === 'string' ? detail : JSON.stringify(detail)}` : ''
    super(reason || `arkiv API ${status} on ${path}${rest}`)
    this.status = status
    this.path = path
    this.body = body
    // Machine-readable reason when the backend sent one ('project_limit',
    // 'cross_project'), null otherwise — so a caller can offer the right next
    // step without string-matching a localised sentence.
    this.code =
      detail && typeof detail === 'object' && typeof detail.code === 'string'
        ? detail.code
        : null
  }
}

async function req(path, { method = 'GET', body, signal } = {}) {
  const headers = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (_token) headers['Authorization'] = `Bearer ${_token}`
  const res = await fetch(`${BASE}${path}`, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal,
    // API responses are live data (reachability status, search hits, project
    // health) — never let the browser serve a heuristically-cached copy, or a
    // re-opened 精選集 shows stale reachability and the whole point (surfacing a
    // moved/offline source) is defeated.
    cache: 'no-store',
  })
  if (!res.ok) {
    let detail = null
    try { detail = await res.json() } catch { /* non-json */ }
    throw new ApiError(res.status, path, detail)
  }
  const ct = res.headers.get('content-type') || ''
  return ct.includes('application/json') ? res.json() : res.text()
}

const qs = (params = {}) => {
  const u = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === '') continue
    u.set(k, Array.isArray(v) ? v.join(',') : String(v))
  }
  const s = u.toString()
  return s ? `?${s}` : ''
}

// ---- reads ----
export const getStats = (opts) => req('/api/stats', opts)
export const getProjects = (opts) => req('/api/projects', opts)
export const getProjectsHealth = (opts) => req('/api/projects/health', opts)
export const libraryBusy = (opts) => req('/api/library/busy', opts)
// 12.6 drag-out: absolute path of the original, or of an IN/OUT sub-clip the backend cuts
export const dragSource = (id, body, opts) => req(`/api/media/${id}/drag-source`, { method: 'POST', body, ...opts })
// GET /api/entitlements -> {armed, pro, grandfathered, free_project_limit,
// projects_used, can_add_project, add_project_reason, cross_project, ...}.
// Read from the code that ENFORCES the tier - a second copy of the rules in
// the frontend drifts, and the drift shows up as a user promised one thing
// and refused another.
export const getEntitlements = (opts) => req('/api/entitlements', opts)
// POST /api/licence <- the licence JSON as issued; returns the fresh entitlement
// state. 400 {code:'licence_rejected', message} leaves the current licence alone.
export const installLicence = (record, opts) => req('/api/licence', { method: 'POST', body: record, ...opts })
// ---- first-run: version / sample seed / log tail ----
export const getVersion = (opts) => req('/api/version', opts)
// opt-in check for a newer release -> {enabled, current, latest, newer, checked_at, failed}
export const getUpdateCheck = (opts) => req('/api/update-check', opts)
export const setUpdateCheck = (body, opts) => req('/api/update-check', { method: 'POST', body, ...opts })
export const seedSample = (opts) => req('/api/sample/seed', { method: 'POST', ...opts })
export const getSeedStatus = (opts) => req('/api/sample/seed/status', opts)
// A1 pre-built (instant) sample library — distinct from seedSample (re-ingest).
export const sampleStatus = (opts) => req('/api/sample/status', opts)
export const loadSample = (opts) => req('/api/sample/load', { method: 'POST', ...opts })
// 9.8a first-run setup wizard
export const setupStatus = (opts) => req('/api/setup/status', opts)
export const setupPull = (body, opts) => req('/api/setup/models/pull', { method: 'POST', body, ...opts })
export const setupPullStatus = (opts) => req('/api/setup/models/pull', opts)
export const setupComplete = (body, opts) => req('/api/setup/complete', { method: 'POST', body, ...opts })
export const setupReset = (opts) => req('/api/setup/reset', { method: 'POST', ...opts })
export const removeSample = (opts) => req('/api/sample/remove', { method: 'POST', ...opts })
export const getLogsTail = (n = 200, opts) => req(`/api/logs/tail${qs({ n })}`, opts)

// /api/health returns 503 when deps are missing — req() would throw ApiError and
// collapse "not ready" into "server down". Bespoke fetch so 200 AND 503 both
// surface `checks`; a fetch rejection distinguishes an unreachable backend.
export async function getHealth({ signal } = {}) {
  const res = await fetch(`${BASE}/api/health`, { cache: 'no-store', signal })
  let body = null
  try { body = await res.json() } catch { /* non-json */ }
  return { ok: res.ok, status: res.status, ...(body || {}) }
}
// ---- project registry mutations (projects_write; token-free on loopback) ----
// POST /api/projects {name, path, tags} → project dict (409 if name exists).
export const addProject = (body, opts) => req('/api/projects', { method: 'POST', body, ...opts })
// DELETE /api/projects/{name} → removed project dict (404 if unknown).
export const deleteProject = (name, opts) => req(`/api/projects/${encodeURIComponent(name)}`, { method: 'DELETE', ...opts })
// POST /api/projects/sync → {projects, total} (refresh last_indexed_at from DB).
export const syncProjects = (opts) => req('/api/projects/sync', { method: 'POST', ...opts })
// ---- cross-library 精選集 (bins): persistent named selections spanning projects ----
// A bin references clips by (project_name, media_id) — the identity that survives
// federation's path sanitization. GET /api/bins/{id} returns each item with a
// reachability `status` (ok | project_unregistered | db_missing | nas_unmounted |
// inaccessible | row_missing | file_missing | …) — never an absolute path (Phase 16.2).
export const getBins = (opts) => req('/api/bins', opts)
export const createBin = (name, opts) => req('/api/bins', { method: 'POST', body: { name }, ...opts })
export const getBin = (id, opts) => req(`/api/bins/${encodeURIComponent(id)}`, opts)
export const renameBin = (id, name, opts) =>
  req(`/api/bins/${encodeURIComponent(id)}`, { method: 'PATCH', body: { name }, ...opts })
export const deleteBin = (id, opts) =>
  req(`/api/bins/${encodeURIComponent(id)}`, { method: 'DELETE', ...opts })
// items = [{project_name, media_id, filename?}] — deduped server-side by (project,media).
export const addBinItems = (id, items, opts) =>
  req(`/api/bins/${encodeURIComponent(id)}/items`, { method: 'POST', body: { items }, ...opts })
export const removeBinItem = (id, project_name, media_id, opts) =>
  req(`/api/bins/${encodeURIComponent(id)}/items`, { method: 'DELETE', body: { project_name, media_id }, ...opts })
// Copy a bin's reachable clips into a project → ndjson stream of
// {type:"gate"|"copy"|"index"|"log"|"registered"|"done", …}. req() can't stream,
// so return the raw Response for the caller to read line-by-line (same as offloadRun).
// body: {dest, create_new, dest_name?, mode:'reference'|'copy', skip_vision?, no_embed?}
export async function copyBin(id, body, { signal } = {}) {
  const headers = { 'Content-Type': 'application/json' }
  if (_token) headers['Authorization'] = `Bearer ${_token}`
  const res = await fetch(`${BASE}/api/bins/${encodeURIComponent(id)}/copy`, {
    method: 'POST', headers, body: JSON.stringify(body), signal, cache: 'no-store',
  })
  if (!res.ok) {
    let detail = null
    try { detail = await res.json() } catch { /* non-json */ }
    throw new ApiError(res.status, `/api/bins/${id}/copy`, detail)
  }
  return res
}

export const getTags = (opts) => req('/api/tags', opts)
// /api/collections → {collections:[{key,title,category,count,items:[{id,filename,thumb,processed_at,score}]}], total}
export const getCollections = (opts) => req('/api/collections', opts)

// POST /api/chat {prompt, conversation_id?, project_scope?, lang?} →
//   {conversation_id, assistant_text, scene_ids[], intent, tokens_used, latency_ms}
// Requires chat_write scope (token-free on loopback).
export const chat = (prompt, conversationId = null, opts) =>
  req('/api/chat', { method: 'POST', body: { prompt, conversation_id: conversationId, lang: get(locale) }, ...opts })

// Chat history. Requires chat_read (token-free on loopback; remote sees only its
// own conversations).
// GET /api/chat/conversations?limit → {conversations:[{id,title,project_scope_json,created_at,updated_at}]}
export const listConversations = (limit = 50, opts) =>
  req(`/api/chat/conversations${qs({ limit })}`, opts)
// GET /api/chat/history/{id}?limit → {conversation:{…}, messages:[{role,content,intent,scene_ids_json,…}]}
export const getChatHistory = (id, limit = 200, opts) =>
  req(`/api/chat/history/${id}${qs({ limit })}`, opts)

// POST /api/ingest/scan {path, recursive, refresh} — quick scan, no processing; the two
// options mean what they mean for the import. Returns {total, new, in_subfolders,
// manifest:{video,audio,unsupported,total_size_mb}, files:[…]}.
// Powers the setup dialog's MANIFEST panel. Requires ingest_write.
export const scanMedia = (path, { recursive = false, refresh = false } = {}, opts) =>
  req('/api/ingest/scan', { method: 'POST', body: { path, recursive, refresh }, ...opts })

// GET /api/ingest/engines (brick 4) — real transcription picker options:
// {whisper_modes:[{mode,name}], default_mode, languages:[{code,label}]}.
export const getIngestEngines = (opts) => req('/api/ingest/engines', opts)

// ---- correction dictionary (Phase 9.6) ----
// One per-project dictionary, two paths: pre-rules feed the Whisper hotword
// list; post-rules batch-rewrite stored transcripts (recorrect).
// GET → {rules:[{from,to,scope,pre,post}]}
export const getCorrections = (opts) => req('/api/corrections', opts)
// PUT replaces the whole dictionary → {ok, rules, count}
export const putCorrections = (rules, opts) =>
  req('/api/corrections', { method: 'PUT', body: { rules }, ...opts })
// "Fix it once, remember it": upsert one rule (pre on when `to` is term-shaped,
// post on, learned_at stamped). apply=true also rewrites stored transcripts with
// THIS rule only (backup first). → {ok, rule, created, hotword, applied?}
export const learnCorrection = (rule, apply = false, opts) =>
  req('/api/corrections/learn', { method: 'POST', body: { rule, apply }, ...opts })
// POST recorrect, dry-run by default — preview only, writes nothing.
// → {dry_run:true, rules:[{from,to,scope,hits}], media_affected, total_hits, affected:[…]}
export const recorrectPreview = (opts) =>
  req('/api/recorrect', { method: 'POST', ...opts })
// Apply (dry_run=0); rebuild=1 chains the embedding rebuild.
// → {dry_run:false, media_updated, total_hits, backup, embed_rebuild_started}
export const recorrectApply = (rebuild = false, opts) =>
  req(`/api/recorrect${qs({ dry_run: 0, rebuild: rebuild ? 1 : 0 })}`, { method: 'POST', ...opts })
// GET → {backups:[name]} (newest first)
export const getRecorrectBackups = (opts) => req('/api/recorrect/backups', opts)
// POST restore from a backup (latest if name omitted) → {restored, backup}
export const recorrectRevert = (backup = null, opts) =>
  req('/api/recorrect/revert', { method: 'POST', body: { backup }, ...opts })

// Batch retranscribe (2a, Phase 9.6d) — re-run Whisper across the whole project
// so new hotwords take effect. Long-running + single-flight; poll status.
// → {queued} | 409 if already running
export const retranscribeAll = (backup = true, language = null, opts) =>
  req('/api/retranscribe-all', { method: 'POST', body: { backup, language }, ...opts })
// → {total, done, failed, current, running, backup}
export const retranscribeAllStatus = (opts) => req('/api/retranscribe-all/status', opts)

// ---- per-language transcripts (Phase 9.7 G2) ----
// → {active_lang, transcripts:[{lang, transcript, segments_json, words_json, active}]}
export const getTranscripts = (id, opts) => req(`/api/media/${id}/transcripts`, opts)
// Make an archived language the active (indexed/exported) transcript → {ok, active_lang}
export const activateTranscript = (id, lang, opts) =>
  req(`/api/media/${id}/transcript/activate`, { method: 'POST', body: { lang }, ...opts })

// POST /api/ingest/ws {path, limit, …options} — trigger ingest with WS progress.
// `options` forwards the engine flags the setup dialog exposes (skip_vision,
// refresh, recursive, max_failures, skip_failed, no_embed, catch_up); omitted keys keep
// the backend defaults. Requires ingest_write (token-free on loopback; the dev
// proxy injects the header). Goes through req() so a setToken() token is attached
// in direct remote deployments — a raw fetch here would 401 once auth was required.
// Stop the running import-screen ingest (409 when nothing is running).
export const cancelIngest = (opts) => req('/api/ingest/cancel', { method: 'POST', ...opts })
export const ingestWs = (path, limit = 0, options = {}, opts) =>
  req('/api/ingest/ws', { method: 'POST', body: { path, limit, ...options }, ...opts })

// POST /api/ingest/upload (multipart) — upload one or more files into the
// ingest source dir. Collision-safe on the backend: a same-name file is renamed
// (<stem>__<YYYYMMDD-HHMMSS><ext>) instead of overwriting an indexed clip.
// The response carries {saved:[…], renamed:[{from,to}]}; surface `renamed` so
// the user knows both copies were kept. Requires ingest_write.
export const uploadFiles = (files, opts) => {
  const form = new FormData()
  for (const f of files) form.append('files', f)
  return req('/api/ingest/upload', { method: 'POST', body: form, ...opts })
}

// POST /api/embed/rebuild — drop + rebuild the ChromaDB semantic index from all
// media (runs in the background). Requires ingest_write (token-free on loopback).
// → {message, queued}
export const rebuildEmbedIndex = (opts) =>
  req('/api/embed/rebuild', { method: 'POST', ...opts })

// GET /api/embed/status — how many clips the semantic index has gone stale on
// (text/tags changed after embedding) or never indexed. Requires videos_read.
// → {total_media, fresh_media, stale_media, unindexed_media, rebuild_running}
export const getEmbedStatus = (opts) => req('/api/embed/status', opts)

// ---- DIT offload (card → backup) ----
// POST /api/offload/preview {src, organize?, include_heic?, limit?} → read-only
// layout {src, count, organize, files:[{source, rel, size_mb}], not_copied, left_on_card}.
// include_heic defaults to true; not_copied = {reason: {count, examples}}. videos_write.
export const offloadPreview = (body, opts) =>
  req('/api/offload/preview', { method: 'POST', body, ...opts })

// POST /api/offload/outside {src} → {root, checked, items:[{path, loose, files, bytes, state}]}:
// what the card holds beside the chosen folder. Apart from the preview, so that counting a
// full card holds nothing up.
export const offloadOutside = (body, opts) =>
  req('/api/offload/outside', { method: 'POST', body, ...opts })

// POST /api/offload {src, dst:[…], organize?, include_heic?} → ndjson stream of
// {type:"dst_start"|"file"|"done", …}; `done` carries not_copied / left_on_card, and
// its status is only "done" when nothing stayed on the card. req() can't stream, so return the raw
// Response for the caller to read line-by-line; auth header attached when set
// (token-free on loopback). Throws ApiError on a non-OK status (e.g. bad path).
export async function offloadRun(body, { signal } = {}) {
  const headers = { 'Content-Type': 'application/json' }
  if (_token) headers['Authorization'] = `Bearer ${_token}`
  const res = await fetch(`${BASE}/api/offload`, {
    method: 'POST', headers, body: JSON.stringify(body), signal,
  })
  if (!res.ok) {
    let detail = null
    try { detail = await res.json() } catch { /* non-json */ }
    throw new ApiError(res.status, '/api/offload', detail)
  }
  return res
}

// POST /api/offload/resolve {src, dst, rel, action:"rename"|"skip", new_name?, confirm?}
// → {status, summary, file}. Settles ONE same-name conflict of a finished
// offload: copy that clip under a new name (hash-verified, never overwrites) or —
// confirmed — skip it (NOT backed up; the card can then never read as done).
export const offloadResolve = (body, opts) =>
  req('/api/offload/resolve', { method: 'POST', body, ...opts })

// /api/media?limit&offset&projects&tag&rating  → {items, total, search}
export const getMedia = (params = {}, opts) => req(`/api/media${qs(params)}`, opts)
// For results marked `match_pending`: which sentence of the clip is nearest to the
// query → {items:[{id, excerpt, match_words?, match_start_s?, match_thumbnail_path?}]}
export const matchLines = (q, ids, opts) => req(`/api/media/match-lines${qs({ q, ids })}`, opts)
// /api/media/facets/shoot-date → {years:[{year,count}], unknown, total}
// Grouped on the EXIF/sidecar shoot date, not the ingest date — see #291.
export const getShootDateFacets = (opts) => req('/api/media/facets/shoot-date', opts)
export const getMediaDetail = (id, opts) => req(`/api/media/${id}`, opts)
export const getWaveform = (id, opts) => req(`/api/media/${id}/waveform?bins=120`, opts)
export const getScenes = (id, opts) => req(`/api/media/${id}/scenes`, opts)
export const getMediaTags = (id, opts) => req(`/api/media/${id}/tags`, opts)

// /api/search/all?q&projects&tag
export const search = (q, params = {}, opts) =>
  req(`/api/search/all${qs({ q, ...params })}`, opts)

// G6 — structured query (typed conditions, AND/OR, optional semantic leg)
export const structuredQuery = (body, opts) =>
  req('/api/search/query', { method: 'POST', body, ...opts })

// G5② — persisted settings (curated overrides; default ← global ← project)
export const getSettings = (scope = 'global', opts) =>
  req(`/api/settings${qs({ scope })}`, opts)
export const putSettings = (values, scope = 'global', opts) =>
  req('/api/settings', { method: 'PUT', body: { scope, values }, ...opts })
export const resetSetting = (key, scope = 'global', opts) =>
  req(`/api/settings/${encodeURIComponent(key)}${qs({ scope })}`, { method: 'DELETE', ...opts })

// ---- asset URLs (no fetch — for <img>/<video src>) ----
// Thumbnails are served by a static mount at /thumbnails/<basename>, NOT a
// per-id route. /api/media items carry `thumbnail_path` (absolute fs path);
// derive the served URL from its basename. Verified: /thumbnails/C3742.jpg → 200.
// Split on both / and \ so Windows paths (C:\…\thumbnails\foo.jpg) extract the basename.
// /thumbnails now requires videos_read (audit M12). An <img src> can't send an
// Authorization header, so carry the token as ?token= when set — no-op on loopback
// (token unset), same as streamUrl(). Without this, remote token deployments 401.
export const thumbUrlFromPath = (thumbnailPath) =>
  thumbnailPath ? appendToken(`${BASE}/thumbnails/${thumbnailPath.split(/[/\\]/).pop()}`) : null
// Append ?token= to a URL when a token is set — for WebSocket / media-asset URLs
// that can't send an Authorization header. No-op on loopback / behind the dev
// proxy (token unset there).
export const appendToken = (url) =>
  _token ? `${url}${url.includes('?') ? '&' : '?'}token=${encodeURIComponent(_token)}` : url
// /api/stream now requires videos_read. A <video src> can't send an Authorization
// header, so when a token is set (direct remote deployment) carry it as ?token=.
// `v` says which file, not only which number: numbers start over in every library and are
// reused after a delete, and Chrome replays what it already has under the same address.
export const streamUrl = (clip) => {
  const v = clip.processed_at ? `?v=${encodeURIComponent(clip.processed_at)}` : ''
  return appendToken(`${BASE}/api/stream/${clip.id}${v}`)
}
// EDL/FCPXML/SRT/VTT/CSV export download URL for a clip (optional in/out trim).
export const exportUrl = (id, fmt) => `${BASE}/api/media/${id}/export/${fmt}`
// Batch timeline export: lay several clips end-to-end on one timeline.
// ids = array of media ids (order preserved). fmt ∈ edl|srt|fcpxml.
export const exportTimelineUrl = (ids, fmt) =>
  `${BASE}/api/export/timeline/${fmt}?ids=${ids.join(',')}`

// Authenticated file download. A plain <a href> can't carry the Bearer token,
// so when a token is set (non-loopback backend without a proxy that injects it)
// the export endpoints would 401 (Codex review P2). Fetch with auth → blob →
// save. Works in every mode: loopback (token-free), proxy (proxy injects), and
// direct backend + setToken (this path adds the header).
export async function downloadFile(path, filename) {
  const headers = {}
  if (_token) headers['Authorization'] = `Bearer ${_token}`
  const res = await fetch(`${BASE}${path}`, { headers })
  if (!res.ok) {
    let detail = null
    try { detail = await res.json() } catch { /* non-json */ }
    throw new ApiError(res.status, path, detail)
  }
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  // Defer revoke: in WKWebView (Tauri) the download starts asynchronously, so
  // revoking immediately can invalidate the blob before WebKit reads it →
  // empty/failed saves (Codex review P2). A short delay lets the click settle.
  setTimeout(() => URL.revokeObjectURL(url), 10000)
  // What landed, for the success toast (B11). The save location is not knowable
  // from a blob download (browser or WKWebView), so only name + size.
  return { filename, size: blob.size }
}
// Path-only builders (no BASE) for downloadFile, which prepends BASE itself.
export const exportPath = (id, fmt) => `/api/media/${id}/export/${fmt}`
export const exportTimelinePath = (ids, fmt) =>
  `/api/export/timeline/${fmt}?ids=${ids.join(',')}`

// ---- chapters / remotion / reveal-in-finder / cache / analytics ----
// /api/media/{id}/chapters?format=youtube|ffmetadata → {chapters: text, count}
export const getChapters = (id, format = 'youtube', opts) =>
  req(`/api/media/${id}/chapters?format=${format}`, opts)
// /api/media/{id}/remotion-props → word-level caption props (JSON)
// trim = {in_s, out_s?} (inspector IN/OUT) → captions limited to the window, rebased to 0 = IN
export const getRemotionProps = (id, opts, trim = null) => {
  const q = []
  if (trim && trim.in_s != null) q.push(`in_s=${trim.in_s}`)
  if (trim && trim.out_s != null) q.push(`out_s=${trim.out_s}`)
  return req(`/api/media/${id}/remotion-props${q.length ? `?${q.join('&')}` : ''}`, opts)
}
// POST /api/open-file {path?, media_id?, reveal} → reveal in Finder/Explorer or open.
// Send media_id whenever it is known: a library indexed before the relative-path
// migration reports only a basename as its path, which the server cannot match back
// to a row — every reveal on such a library 403s.
export const openFile = (path, reveal = true, opts, mediaId = null) =>
  req('/api/open-file', {
    method: 'POST',
    body: mediaId != null ? { media_id: mediaId, reveal } : { path, reveal },
    ...opts,
  })
// /api/cache/info → {caches:{...}}; POST /api/cache/clear?target=app|thumbnails|chromadb|waveforms|all
export const cacheInfo = (opts) => req('/api/cache/info', opts)
export const clearCache = (target = 'app', opts) =>
  req(`/api/cache/clear?target=${target}`, { method: 'POST', ...opts })
// analytics breakdowns
export const durationByLang = (opts) => req('/api/duration-by-lang', opts)
export const sizeByExt = (opts) => req('/api/size-by-ext', opts)

// Save an in-memory string as a downloaded file (chapters text / remotion json).
export function downloadText(text, filename, mime = 'text/plain') {
  const blob = new Blob([text], { type: mime })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 10000)
  return { filename, size: blob.size }
}
// DaVinci Resolve metadata CSV (File → Import Metadata from CSV). ids optional
// (CSV of media ids) → batch-scoped; omitted/empty → whole library.
export const metadataCsvPath = (ids = null) =>
  `/api/export/metadata-csv${ids && ids.length ? `?ids=${ids.join(',')}` : ''}`

// ---- writes ----
// PATCH semantics (backend audit M20): an OMITTED field is left untouched, an
// explicit null clears it. So `note` is only sent when the caller passes one —
// the old "always send the current note" workaround sent `note: null` whenever
// the clip's detail had not loaded yet, wiping the stored note (audit
// 2026-10-09 K1). Pass `null` explicitly to clear.
export const setRating = (id, rating, note = undefined, opts) =>
  req(`/api/media/${id}/rating`, {
    method: 'PATCH',
    body: note === undefined ? { rating } : { rating, note },
    ...opts,
  })

// PATCH /api/media/{id}/inout {in_point, out_point} → persist the IN/OUT trim
// window (seconds; null clears a mark). Lets the inspector restore a clip's range
// on re-open instead of losing it on clip-switch. Requires videos_write.
export const setInOut = (id, in_point, out_point, opts) =>
  req(`/api/media/${id}/inout`, { method: 'PATCH', body: { in_point, out_point }, ...opts })

// ---- tag editing ----
// POST /api/media/{id}/tags {name, source:'manual'} → {ok, tags:[{id,name,source}]}
// Backend forces source='manual' for user-added tags (only vision mints 'auto').
// Requires videos_write (token-free on loopback). Returns the full updated tag list.
export const addTag = (id, name, opts) =>
  req(`/api/media/${id}/tags`, { method: 'POST', body: { name }, ...opts })
// DELETE /api/media/{id}/tags/{name} → {ok, tags:[...]}. Removes by name (any
// source). encodeURIComponent so spaces / CJK tag names survive the path.
export const removeTag = (id, name, opts) =>
  req(`/api/media/${id}/tags/${encodeURIComponent(name)}`, { method: 'DELETE', ...opts })

// ---- A6 person annotations (manual; never face recognition) ----
// GET /api/media/{id}/identities → {media_id, identities:[{id,name,start_s,end_s,source}]}
export const getIdentities = (id, opts) => req(`/api/media/${id}/identities`, opts)
// POST {name, start_s?, end_s?} (both omitted = whole clip) → {ok, identity, identities}.
// Same name overlapping/touching an existing range on this clip is merged server-side.
export const addIdentity = (id, body, opts) =>
  req(`/api/media/${id}/identities`, { method: 'POST', body, ...opts })
export const removeIdentity = (id, identityId, opts) =>
  req(`/api/media/${id}/identities/${identityId}`, { method: 'DELETE', ...opts })
// GET /api/identities/names → [{name, count}] (count = clips) for autocomplete
export const getIdentityNames = (opts) => req('/api/identities/names', opts)

// ---- per-clip re-processing (all SYNCHRONOUS — the request blocks until done,
// so callers must show a busy state; reingest can run up to ~10 min) ----
// POST /api/media/{id}/retranscribe {language} → {ok, transcript_length, language}
export const retranscribe = (id, language = 'zh', opts) =>
  req(`/api/media/${id}/retranscribe`, { method: 'POST', body: { language }, ...opts })
// POST /api/media/{id}/retry-vision → {ok, patched, still_empty, total_frames, message?}
export const retryVision = (id, opts) =>
  req(`/api/media/${id}/retry-vision`, { method: 'POST', ...opts })
// GET .../retry-vision/status → {state:'running'|'done'|'error'|'idle', phase, done, total}
// Polled WHILE the POST above is still open — the POST contract is unchanged.
export const retryVisionStatus = (id, opts) =>
  req(`/api/media/${id}/retry-vision/status`, opts)
// GET .../retranscribe/status → {state, stage:'extracting'|'vad'|'decoding'|…}
// Stage only — whisper decoding is one opaque call, so there is no percentage.
export const retranscribeStatus = (id, opts) =>
  req(`/api/media/${id}/retranscribe/status`, opts)
// POST /api/media/{id}/reingest → {ok, stdout, stderr}. 409 if an ingest is
// already running (single-flight guard); 504 on the 10-min server timeout.
export const reingest = (id, opts) =>
  req(`/api/media/${id}/reingest`, { method: 'POST', ...opts })

// ---- media delete (reversible trash + orphan cleanup) ----
// DELETE /api/media/{id}?allow_file_delete=1 → moves the original file into the
// trash (recoverable) and removes all metadata; files outside PROJECT_ROOT are
// metadata-only. Requires media_delete scope (token-free on loopback).
// → {media_id, filename, trashed, moved_to?, external?, message?}
export const deleteMedia = (id, allowFileDelete = true, opts) =>
  req(`/api/media/${id}${qs({ allow_file_delete: allowFileDelete ? 1 : 0 })}`, {
    method: 'DELETE',
    ...opts,
  })
// POST /api/media/bulk-delete {ids, allow_file_delete} →
//   {deleted:[id…], skipped:[id…], errors:[{id, error}]}
export const bulkDeleteMedia = (ids, allowFileDelete = true, opts) =>
  req('/api/media/bulk-delete', {
    method: 'POST',
    body: { ids, allow_file_delete: allowFileDelete },
    ...opts,
  })
// GET /api/admin/trash → {trash:[{id, media_id, filename, original_path,
//   trash_path, deleted_at, expires_at}]}. Requires admin scope.
export const getTrash = (opts) => req('/api/admin/trash', opts)
// POST /api/admin/trash/purge {ttl_days?} → {ok, purged}. ttl_days=0 purges all.
export const purgeTrash = (ttlDays = null, opts) =>
  req('/api/admin/trash/purge', {
    method: 'POST',
    body: ttlDays == null ? {} : { ttl_days: ttlDays },
    ...opts,
  })
// POST /api/admin/trash/restore/{trash_id} → {ok, restored_to}. Requires admin.
export const restoreTrash = (trashId, opts) =>
  req(`/api/admin/trash/restore/${encodeURIComponent(trashId)}`, {
    method: 'POST',
    ...opts,
  })
// POST /api/media/prune-missing {dry_run} → {scanned, pruned, pruned_ids, dry_run}.
// Clears ghost rows whose source file was manually deleted. Requires media_delete.
// The endpoint takes a JSON body ({dry_run}); a query-string flag made every call
// 422. Response carries `unavailable_roots` (unmounted storage, never pruned).
export const pruneMissing = (dryRun = true, opts) =>
  req('/api/media/prune-missing', {
    method: 'POST',
    body: { dry_run: dryRun },
    ...opts,
  })

// ---- editing proxies ----
// GET /api/proxy/status → {total, proxied, size_mb}
export const getProxyStatus = (opts) => req('/api/proxy/status', opts)
// POST /api/proxy/build → {message, queued}. Queues proxy generation for every
// HEVC/ProRes without one; runs in the BACKGROUND (returns immediately, no
// completion signal — re-poll getProxyStatus). Requires ingest_write.
export const buildProxies = (opts) => req('/api/proxy/build', { method: 'POST', ...opts })
// POST /api/proxy/build/{id} → {message, queued, media_id, filename?}. Builds
// just one clip's proxy in the background.
export const buildProxyOne = (id, opts) =>
  req(`/api/proxy/build/${id}`, { method: 'POST', ...opts })
// Editing proxy (ProRes → <source dir>/Proxy/<stem>.mov, for the NLE). Separate
// from the browser proxy above. POST queues in the background (409 if a batch is
// already running); poll editorProxyStatus until running=false, then read
// results[] for where it wrote or why not. Never overwrites an existing file.
export const buildEditorProxies = (ids, opts) =>
  req('/api/proxy/editor', { method: 'POST', body: { ids }, ...opts })
export const editorProxyStatus = (opts) => req('/api/proxy/editor/status', opts)
export const editorProxyFor = (id, opts) => req(`/api/proxy/editor/${id}`, opts)

export { ApiError }

// ---- color profiles (log → Rec.709 preview) --------------------------------
// GET /api/color-profiles → {profiles:[{id,label,vendor,source:'builtin'|'user',note}], user_lut_dir}
export const getColorProfiles = (opts) => req('/api/color-profiles', opts)
// GET /api/color-profiles/{id}/cube → .cube text (the player applies it live in WebGL)
export const getColorCube = (id, opts) =>
  req(`/api/color-profiles/${encodeURIComponent(id)}/cube`, opts)
// PATCH /api/media/{id}/color-profile {color_profile} — a profile id, 'none' (not
// log; stops auto-detect) or null (forget). The poster is rebuilt with it.
export const setColorProfile = (id, color_profile, opts) =>
  req(`/api/media/${id}/color-profile`, { method: 'PATCH', body: { color_profile }, ...opts })
// POST /api/media/color-profile {ids, color_profile} → {updated, missing}; posters
// rebuild in the background.
export const setColorProfileBatch = (ids, color_profile, opts) =>
  req('/api/media/color-profile', { method: 'POST', body: { ids, color_profile }, ...opts })
// POST /api/color-profiles/import (multipart) → {id:'user:<name>'}. Bespoke fetch:
// req() always JSON-encodes its body, which would turn FormData into "{}".
export async function importLut(file, { signal } = {}) {
  const form = new FormData()
  form.append('file', file)
  const headers = {}
  if (_token) headers['Authorization'] = `Bearer ${_token}`
  const res = await fetch(`${BASE}/api/color-profiles/import`, { method: 'POST', headers, body: form, signal })
  let body = null
  try { body = await res.json() } catch { /* non-json */ }
  if (!res.ok) throw new ApiError(res.status, '/api/color-profiles/import', body)
  return body
}
