<!-- B1 — main grid wired to LIVE backend data (real ingested media).
     Same chrome as MainDark; data from /api/media + /api/stats + /api/search/all.
     Field map verified vs live DB (2026-05-31): items carry filename,
     duration_s(number), size_mb(number), width/height/fps, has_audio, lang,
     thumbnail_path(abs fs path → /thumbnails/<basename>), rating(null), tags[]. -->
<script>
  import { onMount, tick } from 'svelte'
  import { createExportGuard, downloadedMsg } from '../lib/exportFeedback.js'
  import * as api from '../lib/api.js'
  import { fetchSidecar } from '../lib/sidecar.js'
  import { describeDelete } from '../lib/deleteOutcome.js'
  import { describeLearn } from '../lib/transcriptCorrect.js'
  import TopBar from '../lib/TopBar.svelte'
  import PoolSidebar from '../lib/PoolSidebar.svelte'
  import MediaCard from '../lib/MediaCard.svelte'
  import DayHead from '../lib/DayHead.svelte'
  import { clipFrames } from '../lib/timeline.js'
  import { SLOT_PX, slotsIn, pictureHeight, layOut, pictures, byDay, clipLength } from '../lib/clipRows.js'
  import Rating from '../lib/Rating.svelte'
  import FilterRow from '../lib/FilterRow.svelte'
  import ViewToggle from '../lib/ViewToggle.svelte'
  import Inspector from '../lib/Inspector.svelte'
  import Mono from '../lib/Mono.svelte'
  import Eyebrow from '../lib/Eyebrow.svelte'
  import ConfirmDialog from '../lib/ConfirmDialog.svelte'
  import TrashModal from '../lib/TrashModal.svelte'
  import { resolvedTheme, shell, closePoolOverlay, gridDensity, DENSITY_PX } from '../lib/prefs.js'
  import DensityToggle from '../lib/DensityToggle.svelte'
  import { pushToast } from '../lib/toast.js'
  import { canSwitchLibrary, libraryState, switchLibrary, shellErrorText, busyMessage, uniqueName, baseName, libraryRows } from '../lib/librarySwitch.js'
  import { pickFolder } from '../lib/pickFolder.js'
  import { addErrorMessage } from '../lib/projectsFirstRun.js'
  import { shouldShowWizard } from '../lib/setupWizard.js'
  import { canDragOut } from '../lib/dragOut.js'
  import { createViewGen } from '../lib/viewGen.js'
  import { shotYearRows, mediaParams } from '../lib/shotYear.js'
  import { parseStartParam, fmtMatchTime } from '../lib/matchTime.js'
  import { createLineAsker, withMatch } from '../lib/matchLines.js'
  import { sceneRows } from '../lib/seen.js'
  import { createIdentityNamesLoader } from '../lib/identityNames.js'
  import { rateMany } from '../lib/bulkRating.js'
  import { t, apiText } from '../lib/i18n.js'
  import { nextTagQuery, activeTagOf } from '../lib/tagQuery.js'
  import { POOL_SORTS, loadPoolSort, savePoolSort, nextColumnSort, columnArrow } from '../lib/poolSort.js'
  import { localTime } from '../lib/localTime.js'

  $: theme = $resolvedTheme
  let state = 'loading' // loading | ok | error
  let err = ''
  let items = []
  // Four paths replace the grid (load / runSearch / loadIds / picking a collection) and
  // three of them await the network first, so the response that lands last used to win
  // regardless of what the user asked for last — picking a collection while a search was
  // in flight left the sidebar highlighting the collection and the grid showing the
  // search. Each of them now carries a generation token across its awaits.
  const viewGen = createViewGen()
  // Clips a search found by meaning get their matching sentence when they come near
  // the view (see matchLines.js).
  const asker = createLineAsker(api.matchLines, (found) => {
    const byId = new Map(found.map((it) => [it.id, it]))
    items = items.map((m) => (byId.has(m.id) ? withMatch(m, byId.get(m.id)) : m))
  }, '.gridwrap')
  // Every path that REPLACES the grid (search, pool, collection, year, deep link,
  // reload) claims a new generation here — and drops the multi-selection with it
  // (in-browser filters are handled by the `visible` intersection further down).
  // Picks used to survive a view change, so a bulk delete / rating / timeline
  // export could act on clips no longer on screen: pick 3, search, pick 2, and
  // "delete 5" removed 3 you could not see. Paging (loadMore) extends the view and
  // does not come through here, so it keeps the selection.
  function beginView() {
    picked = []
    asker.reset(query)
    return viewGen.begin()
  }
  // R5-20 (#37): the grid used to cap at 500 with no indicator — clips 501+ were
  // unreachable from browse. `total` is the server-side pool count; `moreParams`
  // holds the request to re-issue with an incrementing offset (null = fully
  // loaded / not a paginated view, e.g. a Smart Collection or deep-link subset).
  const PAGE = 500
  let total = 0
  let moreParams = null
  // Totals of each shoot day, by date: the server's count of everything the request
  // matched, so a day that is only half loaded still says how much there is. null when
  // the list is not in shoot-date order, and then it is not divided by day.
  let dayTotals = null
  const keepDays = (r) => { dayTotals = r.days ? new Map(r.days.map((d) => [d.shot_date, d])) : null }
  function refreshDays() {
    if (!dayTotals) return
    const gen = viewGen.current
    api.getMedia({ ...moreParams, limit: 1 }).then((r) => viewGen.apply(gen, () => keepDays(r))).catch(() => {})
  }
  let loadingMore = false
  let stats = null
  let registryProjects = null // /api/projects rows; null = not loaded / unreachable
  let libState = null // desktop only: {active, default} from the shell (#561)
  let switching = false
  if (canSwitchLibrary()) libraryState().then((s) => (libState = s)).catch(() => {})
  let entitlement = null // /api/entitlements; null = not loaded (section then says nothing)
  // 9.8a: a first-run user (wizard never finished AND no media of their own) lands
  // on #/setup once per app start. Checked once — reloads of the grid must not
  // bounce someone who just pressed 略過 back into the wizard.
  let wizardChecked = false
  function maybeOpenWizard(st, si) {
    if (wizardChecked) return
    wizardChecked = true
    api.setupStatus()
      .then((setup) => { if (shouldShowWizard(setup, st, si)) window.location.hash = '#/setup' })
      .catch(() => {}) // an older backend without /api/setup: no wizard, nothing else changes
  }
  // First-run readiness gate: 'checking' until /api/health answers, then
  // 'ready' | 'notready' (deps missing, 503) | 'unreachable' (backend down).
  let health = null
  let readyState = 'checking'
  let seeding = false
  // A1 pre-built sample: {available, loaded, dismissed, media_ids}. Drives the
  // "範例素材" chip (shown when loaded) so a seeded demo reads as demo + is removable.
  let sampleInfo = null
  let removingSample = false
  let selectedId = null
  let hoverId = null
  let activeFilter = 'all'
  let activeRating = null
  let view = 'grid'
  let query = ''
  let activeCamera = null
  // Shoot-year browse. Unlike the camera pool below, this is a SERVER-side filter
  // (?shot_year=): the sidebar counts come from the whole library, so filtering only
  // the loaded page would leave the row claiming "2025 · 54" beside a grid holding
  // however many of those happened to fall inside the first PAGE rows.
  let activeShotYear = null
  // Server-side for the same reason as the shoot filters: the pool is paginated.
  let poolSort = loadPoolSort()
  // What the list on screen is ordered by: the menu's choice, how close each clip is to
  // the search ('match'), or its own fixed order ('fixed': a collection).
  let orderedBy = 'sort'
  $: shownSort = orderedBy === 'sort' ? poolSort : ''
  let activeShotDate = null // an ISO day inside activeShotYear; narrows it further
  let liveShotYears = null
  // #/main-live?ids=… is a narrowing with no sidebar row to represent it, so the
  // header has no other way to know the grid is a subset.
  let deepLinkSubset = false
  // Spread into every mediaParams() call, so the shoot filters (and the sort) cannot end up present
  // on one request path and missing on another — which is the whole failure this
  // feature's backend went out of its way to prevent.
  const shotArgs = () => ({ shotYear: activeShotYear, shotDate: activeShotDate, sort: poolSort })
  // Normalize a raw camera_model into a browsable machine category so the pool
  // groups clips by device (A7 V / FX30 / iPhone) instead of fragmenting on
  // per-focal-length model strings ("...iPhone 16 Pro 48mm" etc.).
  const camCategory = (model) => {
    if (!model) return null
    const m = model.toLowerCase()
    if (m.includes('ilce-7m5') || m.includes('a7')) return 'Sony A7 V'
    if (m.includes('fx30')) return 'Sony FX30'
    if (m.includes('iphone')) return 'iPhone'
    return model
  }

  const fmtDur = (s) => {
    s = Math.round(s || 0)
    if (!s) return '—' // a still, or a length nobody read
    const p = (n) => String(n).padStart(2, '0')
    return `${p(Math.floor(s / 3600))}:${p(Math.floor(s / 60) % 60)}:${p(s % 60)}`
  }
  // Library total for the toolbar: 482931 s says nothing, 134 h 8 min does.
  $: totalDur = (sec) => {
    const s = Math.round(sec || 0)
    if (s < 60) return $t('{n} 秒', { n: s })
    const m = Math.round(s / 60)
    return m < 60 ? $t('{m} 分鐘', { m }) : $t('{h} 小時 {m} 分鐘', { h: Math.floor(m / 60), m: m % 60 })
  }
  const fmtSize = (mb) => (
    mb == null ? '—'
      : mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB`
        : mb >= 1 || !mb ? `${Math.round(mb)} MB`
          : `${Math.max(1, Math.round(mb * 1024))} KB`
  )
  // What the header says after the library name. A list, not one string: when the
  // row is short the last items drop out whole (see .stats), and the tooltip still
  // has all of them.
  $: headStats = !stats
    ? [$t('載入中…')]
    : subsetTotal !== null
      ? [$t('{n} / {total} 支', { n: subsetTotal, total: stats.total }), $t('已篩選')]
      : [$t('{n} 支', { n: stats.total }), totalDur(stats.total_duration_s), fmtSize(stats.total_size_mb || 0)]
  // Width of the middle column. It depends on the window, on the UI scale and on
  // which panels are open, so it is measured, not derived from a breakpoint.
  let centerW = 0
  $: tight = centerW > 0 && centerW < 620 // toolbar: narrower buttons, still two rows
  $: shortList = centerW > 0 && centerW < 740 // list: the last columns move under the name
  $: shortBar = centerW > 0 && centerW < 700 // bar for picked clips: no group labels, still two rows
  // date columns for list view (拍攝日 shot_date／匯入日 processed_at) — YYYY-MM-DD slice
  const fmtDate = (iso) => (iso ? String(iso).slice(0, 10) : '—')
  const fmtRes = (m) => (m._raw?.width && m._raw?.height ? `${m._raw.width}×${m._raw.height}` : '')
  // The short list's second line: the values of the columns that are not shown.
  // A value nobody read is left out, the date keeps saying which date it is.
  $: shortCells = (m) => [
    fmtRes(m), m.size,
    m.shot && $t('拍攝 {date}', { date: fmtDate(m.shot) }),
    m._raw?.processed_at && $t('匯入 {date}', { date: fmtDate(localTime(m._raw.processed_at)) }),
  ].filter(Boolean)

  // backend rating value (good/ng/review/null) → UI value (good/ng/rev/none).
  const ratingToUi = (r) => (r === 'review' ? 'rev' : r || 'none')
  // API media item → MediaCard's expected shape.
  const IMG_EXTS = new Set(['.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg']);
  const toCard = (it) => {
    const ext = (it.ext || '').toLowerCase();
    const kind = IMG_EXTS.has(ext)
      ? 'image'
      : (it.has_audio && (it.width === 0 || !it.width) ? 'audio' : 'video');
    const card = {
      id: it.id,
      name: it.filename || `#${it.id}`,
      kind,
      rating: ratingToUi(it.rating),
      dur: fmtDur(kind === 'image' ? 0 : it.duration_s),
      sec: kind === 'image' ? 0 : it.duration_s || 0,
      size: fmtSize(it.size_mb),
      // 拍攝日，不是入庫日。null 就讓它是 null —— 卡片上不顯示，好過顯示
      // 一個沒人驗證過的日期。/api/media 一直有回這個欄位，只是沒人用。
      shot: it.shot_date || null,
      thumb: api.thumbUrlFromPath(it.thumbnail_path),
      strip: (it.strip || []).map(api.thumbUrlFromPath), // its pictures, when it has more than one
      line: it.description || '',
      _raw: it,
    };
    return it.excerpt ? withMatch(card, it) : card; // a search result names what matched
  };

  let liveTags = null
  let liveCollections = null
  let engineLangs = null // [{code,label}] for the inspector's retranscribe picker

  // Multi-select for batch timeline export. Click order = sequence order on the
  // exported timeline (what the user picks first lands first in Resolve).
  let picked = [] // array of media ids, in pick order
  $: pickedSet = new Set(picked)
  function togglePick(id) {
    picked = picked.includes(id) ? picked.filter((x) => x !== id) : [...picked, id]
  }
  const clearPicks = () => (picked = [])

  // Add the multi-selection to a cross-library 精選集 (bin). A bin item is keyed by
  // (registry project name, media_id); the current project's REGISTRY name comes
  // from stats.project_registered_name — null when this library isn't registered,
  // in which case a bin item couldn't be resolved back, so the add is disabled.
  let binList = []
  let targetBinId = ''
  let newBinName = ''
  $: projectRegName = stats && stats.project_registered_name
  async function loadBins() {
    try { binList = (await api.getBins()).bins || [] } catch (e) { /* none yet */ }
  }
  async function addPicksToBin() {
    if (!projectRegName) { pushToast($t('目前的素材庫不在專案清單中，無法加入精選集。請先至「設定 → 專案」加入清單。'), 'error'); return }
    const byId = new Map((items || []).map((m) => [m.id, m]))
    const refs = picked.map((id) => ({
      project_name: projectRegName,
      media_id: String(id),
      // 名字拿不到就送空字串，不要送 `#id`：它永遠不會等於真檔名，
      // 會讓後端的 id-reuse 比對每一支都誤判。顯示端本來就有 #id fallback。
      filename: (byId.get(id) || {}).name || '',
    }))
    let binId = targetBinId
    try {
      if (!binId && newBinName.trim()) {
        const b = await api.createBin(newBinName.trim())
        binId = b.id; newBinName = ''; await loadBins(); targetBinId = binId
      }
      if (!binId) { pushToast($t('請選擇精選集，或輸入新名稱'), 'error'); return }
      const r = await api.addBinItems(binId, refs)
      const name = (binList.find((b) => b.id === binId) || {}).name || $t('精選集')
      pushToast($t('已加入「{name}」（共 {n} 支）', { name, n: r.item_count }))
      clearPicks(); loadBins()
    } catch (e) { pushToast($t('加入精選集失敗：{error}', { error: e.message }), 'error') }
  }
  const EXPORT_FMTS = ['edl', 'fcpxml', 'srt']
  // One export in flight at a time; exportBusy = the running key (e.g.
  // 'timeline:edl') so the clicked button shows … and the rest disable (B11).
  let exportBusy = null
  const exportGuard = createExportGuard((b) => (exportBusy = b))
  function exportTimeline(fmt) {
    if (!picked.length) return
    const n = picked.length
    return exportGuard.run(`timeline:${fmt}`, async () => {
      try {
        const r = await api.downloadFile(api.exportTimelinePath(picked, fmt), `arkiv-timeline.${fmt}`)
        pushToast(downloadedMsg(r.filename, r.size, $t('時間軸 · {n} 支素材', { n })))
      } catch (e) {
        pushToast($t('時間軸 {fmt} 匯出失敗：{error}', { fmt: fmt.toUpperCase(), error: e.message }), 'error')
      }
    })
  }
  // DaVinci Resolve metadata CSV (auth-safe download). ids=null → whole library;
  // ids=picked → just the selected clips (camera-report / DIT handoff deliverable).
  function exportMetadataCsv(ids = null) {
    return exportGuard.run(ids ? 'csv:picked' : 'csv:all', async () => {
      try {
        const r = await api.downloadFile(api.metadataCsvPath(ids), 'arkiv_davinci_metadata.csv')
        pushToast(downloadedMsg(r.filename, r.size, ids ? $t('中繼資料 · {n} 支素材', { n: ids.length }) : $t('中繼資料 · 整個素材庫')))
      } catch (e) {
        pushToast($t('CSV 匯出失敗：{error}', { error: e.message }), 'error')
      }
    })
  }
  // ---- media delete (reversible: original moved to trash, metadata removed) ----
  // confirmDel holds the pending delete so the ConfirmDialog can show context and
  // trigger it; null = no dialog open. Both single (inspector) and bulk (picked)
  // funnel through here — the backend moves originals to trash, so this is safe.
  let confirmDel = null
  let delBusy = false
  let trashOpen = false
  function askDeleteSingle() {
    if (!selected) return
    confirmDel = { kind: 'single', ids: [selected.id], label: selected.name || `#${selected.id}` }
  }
  function askDeleteBulk() {
    if (!picked.length) return
    confirmDel = { kind: 'bulk', ids: [...picked], label: $t('{n} 支素材', { n: picked.length }) }
  }
  async function confirmDelete() {
    if (!confirmDel) return
    const ids = confirmDel.ids
    delBusy = true
    try {
      // describeDelete reads what the backend actually returns (file_deleted /
      // warning / not_trashed) — a metadata-only delete must not be announced as
      // 「已移至回收桶」 (audit 2026-10-09 K1).
      const r = confirmDel.kind === 'single'
        ? await api.deleteMedia(ids[0], true)
        : await api.bulkDeleteMedia(ids, true)
      const out = describeDelete(confirmDel.kind, r, confirmDel.label, ids)
      pushToast(out.msg, out.kind)
      // remove only the rows that are actually gone; a hard per-item error keeps its card
      const gone = new Set(out.removeIds)
      items = items.filter((m) => !gone.has(m.id))
      // The sidebar counts and "N / total" come from stats/total, not from items —
      // refresh them too, or the library still claims the deleted clips.
      total = Math.max(0, total - gone.size)
      if (gone.size) {
        api.getStats().then((st) => { stats = st }).catch(() => {})
        refreshDays()
      }
      if (confirmDel.kind === 'single' && selectedId === ids[0]) selectedId = null
      clearPicks()
      confirmDel = null
    } catch (e) {
      pushToast($t('刪除失敗：{error}', { error: e.message }), 'error')
      confirmDel = null
    } finally {
      delBusy = false
    }
  }

  // single-clip export from the inspector (auth-safe download).
  function exportClip(id, fmt, name, trim = null) {
    const stem = (name || `media_${id}`).replace(/\.[^.]+$/, '')
    // trim = {in_s, out_s?} from the inspector IN/OUT points → backend trims the export
    // trim.markers = 'transcript' → FCPXML/EDL markers from the transcript (8.2i)
    let path = api.exportPath(id, fmt)
    const q = []
    if (trim && trim.in_s != null) q.push(`in_s=${trim.in_s}`)
    if (trim && trim.out_s != null) q.push(`out_s=${trim.out_s}`)
    if (trim && trim.markers) q.push(`markers=${encodeURIComponent(trim.markers)}`)
    if (q.length) path += `?${q.join('&')}`
    const transcriptMarkers = !!(trim && trim.markers === 'transcript')
    const file = `${stem}${transcriptMarkers ? '.transcript' : ''}.${fmt}`
    return exportGuard.run(`clip:${fmt}${transcriptMarkers ? '.transcript' : ''}`, async () => {
      try {
        const r = await api.downloadFile(path, file)
        pushToast(downloadedMsg(r.filename, r.size))
      } catch (e) {
        pushToast($t('{fmt} 匯出失敗：{error}', { fmt: fmt.toUpperCase(), error: e.message }), 'error')
      }
    })
  }
  const _stem = (id, name) => (name || `media_${id}`).replace(/\.[^.]+$/, '')
  function exportChapters(id, name, format = 'youtube') {
    return exportGuard.run('chapters', async () => {
      try {
        const r = await api.getChapters(id, format)
        const d = api.downloadText(r.chapters || '', `${_stem(id, name)}.chapters.txt`)
        pushToast(downloadedMsg(d.filename, d.size, $t('章節')))
      } catch (e) { pushToast($t('章節匯出失敗：{error}', { error: e.message }), 'error') }
    })
  }
  function exportRemotion(id, name, trim = null) {
    return exportGuard.run('remotion', async () => {
      try {
        const r = await api.getRemotionProps(id, undefined, trim)
        const d = api.downloadText(JSON.stringify(r, null, 2), `${_stem(id, name)}.remotion.json`, 'application/json')
        pushToast(downloadedMsg(d.filename, d.size, 'Remotion props'))
      } catch (e) { pushToast($t('Remotion 匯出失敗：{error}', { error: e.message }), 'error') }
    })
  }
  async function revealFile(path, mediaId = null) {
    try { await api.openFile(path, true, undefined, mediaId) } catch (e) { pushToast($t('無法顯示檔案位置：{error}', { error: e.message }), 'error') }
  }

  // Poll /api/health, distinguishing deps-missing (503, immediate) from a still-
  // starting backend (fetch rejects → brief debounce before calling it unreachable).
  async function checkReady() {
    for (let i = 0; i < 3; i++) {
      health = await api.getHealth().catch(() => null)
      if (health) return health.ready ? 'ready' : 'notready' // got 200 or 503
      await new Promise((r) => setTimeout(r, 1000 * (i + 1)))
    }
    return 'unreachable'
  }

  async function onSeed() {
    if (seeding) return
    seeding = true
    try {
      // Prefer the instant pre-built load (zero re-ingest). Fall back to the v1
      // on-demand seed only when there's no artifact (404) or the project isn't
      // fresh (409) — there a merge isn't safe, so re-ingest adds fresh rows.
      if (sampleInfo?.available) {
        try { await api.loadSample(); await load(); return }
        catch (e) { if (e.status !== 404 && e.status !== 409) throw e }
      }
      const r = await api.seedSample()
      if (r.queued === 0) { await load(); return } // already loaded
      await pollSeed()
    } catch (e) {
      pushToast(e.status === 409 ? $t('匯入正在進行中，請在完成後再試') : $t('載入失敗：{error}', { error: e.message }), 'error')
    } finally { seeding = false }
  }

  async function removeSampleAction() {
    if (removingSample) return
    removingSample = true
    try {
      await api.removeSample()
      pushToast($t('已移除範例素材'))
      await load()
    } catch (e) {
      pushToast($t('移除失敗：{error}', { error: e.message }), 'error')
    } finally { removingSample = false }
  }

  async function pollSeed() {
    const t0 = Date.now()
    for (;;) {
      await new Promise((r) => setTimeout(r, 1500))
      let s = null
      try { s = await api.getSeedStatus() } catch { /* transient */ }
      if (s && !s.running) {
        if (s.ok) { pushToast($t('範例素材庫已載入，可嘗試搜尋「llama」')); await load() }
        else { pushToast($t('載入失敗，請至「設定 → 系統 · 關於」查看'), 'error') }
        return
      }
      if (Date.now() - t0 > 20 * 60 * 1000) { pushToast($t('範例素材載入逾時'), 'error'); return }
    }
  }

  // Shared by load() and loadIds() so the facet can't fail loudly on one path and
  // silently on the other. Hiding a browse entry point without a word is the B11
  // silent-failure shape — and the grid read the same DB successfully a moment
  // earlier, so a failure here is specific enough to be worth saying out loud.
  function applyShotYearFacets(f) {
    if (f && f._error) {
      liveShotYears = null
      pushToast($t('拍攝年份讀取失敗：{error}', { error: f._error }), 'error')
      return
    }
    liveShotYears = shotYearRows(f)
  }

  async function load() {
    // load() means "show the whole library again", so no collection is active.
    // Clearing here rather than in each caller keeps the highlight honest on
    // every path back out (search cleared, pool picked, initial mount).
    activeCollection = null
    const gen = beginView()
    state = 'loading'
    readyState = 'checking'
    const ready = await checkReady()
    // Guard every await, not only the last one: a readyState write from a superseded
    // load is as capable of contradicting the view on screen as an items write.
    if (!viewGen.isCurrent(gen)) return
    readyState = ready
    if (readyState === 'unreachable') { state = 'ok'; return } // panel renders via readyState
    // Not part of the Promise.all below: the tier line is sidebar garnish, and a
    // hung entitlements request must not keep the pool on "loading…".
    fetchSidecar(api.getEntitlements).then((ent) => viewGen.apply(gen, () => { entitlement = ent }))
    try {
      const [s, m, tagRows, c, si, f, pr] = await Promise.all([
        api.getStats(),
        api.getMedia(mediaParams({ limit: PAGE, ...shotArgs() })),
        api.getTags(), api.getCollections(),
        api.sampleStatus().catch(() => null), // non-fatal: chip just stays hidden
        api.getShootDateFacets().catch((e) => ({ _error: e.message })),
        // Non-fatal on purpose: the sidebar falls back to naming just the
        // open library, which is strictly what it showed before this existed.
        api.getProjects().catch(() => null),
      ])
      viewGen.apply(gen, () => {
        stats = s
        sampleInfo = si
        maybeOpenWizard(s, si)
        registryProjects = pr?.projects ?? null
        deepLinkSubset = false
        applyShotYearFacets(f)
        items = (m.items || []).map(toCard)
        keepDays(m)
        orderedBy = 'sort'
        total = m.total ?? items.length
        moreParams = mediaParams({ limit: PAGE, ...shotArgs() })
        liveTags = (tagRows || []).map((x) => ({ name: x.name, count: x.count }))
        liveCollections = (c?.collections || []).map((col) => ({
          key: col.key, title: col.title, count: col.count,
          items: col.items || [], // full member items (id/filename/thumb/duration_s/score)
        }))
        if (items.length && selectedId == null) selectedId = items[0].id
        state = 'ok'
      })
    } catch (e) {
      // The error banner is a claim about the view on screen, so a request nobody is
      // waiting for must not raise one.
      viewGen.apply(gen, () => {
        state = 'error'
        err = e.message + (e.body ? ' · ' + JSON.stringify(e.body) : '')
      })
    }
  }

  // R5-20 (#37): fetch the next offset page for the current view and append.
  // `moreParams` carries the same filters as the originating request; the id
  // dedupe guard keeps a concurrent ingest that shifts the window from
  // double-inserting a row. Silent failure was the B11 anti-pattern — surface it.
  async function loadMore() {
    if (!moreParams || loadingMore || items.length >= total) return
    // Paging EXTENDS the current view rather than replacing it, so it reads the
    // generation instead of claiming a new one — but it still has to check on the way
    // back, or a page of the old view gets stapled onto whatever replaced it.
    const gen = viewGen.current
    loadingMore = true
    // A clip a link opened stands ahead of its place, so it is no part of the pages read
    // so far: counting it would skip the clip after them.
    const ahead = items.find((x) => x.ahead)
    try {
      const r = await api.getMedia({ ...moreParams, offset: items.length - (ahead ? 1 : 0) })
      viewGen.apply(gen, () => {
        const seen = new Set(items.map((x) => x.id))
        const page = (r.items || []).map(toCard)
        if (ahead && page.some((x) => x.id === ahead.id)) ahead.ahead = false // now it is
        items = [...items, ...page.filter((x) => !seen.has(x.id))]
        total = r.total ?? total
      })
    } catch (e) {
      if (viewGen.isCurrent(gen)) pushToast($t('載入更多失敗：{error}', { error: e.message }), 'error')
    } finally {
      // Outside the guard on purpose: the spinner belongs to this component, not to
      // the view, and leaving it stuck true would disable the button for good.
      loadingMore = false
    }
  }

  // E1 — click a Smart Collection → show its members directly. /api/collections
  // already returns every member (classified over the FULL library server-side), so
  // there is no first-N cap (Codex review P2).
  let activeCollection = null
  // 機型 quick-browse: toggle a camera filter. Camera browse operates on the
  // full library, so if we're in a collection/search subset, reset to the full
  // pool first (that view carries camera_model; a collection subset doesn't).
  function onCameraClick(model) {
    const next = activeCamera === model ? null : model
    activeCamera = next
    if (next && (activeCollection || query)) { activeCollection = null; query = ''; load() }
  }
  // 拍攝日 quick-browse. Server-side, so it re-issues the request rather than
  // filtering what is already on screen — and it re-issues through whichever path
  // is current, keeping the date and a live search stacked instead of making the
  // user choose between them (the backend wired these into the search branches for
  // exactly this reason).
  function reloadForShotFilter() {
    if (query.trim()) runSearch()
    else load() // also clears any active collection, whose members carry no shoot date
  }
  function sortByColumn(col) {
    const next = nextColumnSort(col, poolSort)
    if (next === poolSort) return
    poolSort = next
    onPoolSortChange()
  }
  function onPoolSortChange() {
    savePoolSort(poolSort)
    // A collection / ?ids= subset is served whole in its own order; the choice is
    // kept and applies once the user is back on the library.
    if (activeCollection || deepLinkSubset) return
    reloadForShotFilter()
  }
  function onShotYearClick(year) {
    activeShotYear = activeShotYear === year ? null : year
    // Changing or closing the year always drops the day. The day rows belong to the
    // year that is open; keeping one selected after the year moved would leave the
    // grid filtered to a date that is no longer visible anywhere in the sidebar.
    activeShotDate = null
    reloadForShotFilter()
  }
  function onShotDateClick(date) {
    activeShotDate = activeShotDate === date ? null : date
    reloadForShotFilter()
  }
  // Pool rows → the rating dimension (shared with the toolbar FilterRow). The row
  // reports its id: 'all', or a rating the visible filter already handles ('none'
  // = unrated, ratingToUi(null)). Clicking the active pool toggles back to all.
  function onPoolClick(id) {
    activeCamera = null
    if (id === 'all') {
      activeRating = null
      activeFilter = 'all'
      // "All media" has to actually leave a collection. Clearing only the rating
      // filters left the grid showing the collection subset with its sidebar row
      // still highlighted, while the user had just asked for the whole library.
      // Same argument for the shoot year: it is a server-side subset, so leaving it
      // on would hand back one year while the pool row claims the whole library.
      const hadShotFilter = activeShotYear !== null || activeShotDate !== null
      activeShotYear = null
      activeShotDate = null
      if (activeCollection || query || hadShotFilter) { query = ''; load() }
      return
    }
    activeRating = activeRating === id ? null : id
  }
  // Derived pool highlight — kept in sync with activeRating so the sidebar and
  // the toolbar rating buttons never disagree.
  $: activePool = activeRating || 'all'
  async function onCollectionClick(col) {
    // Clicking the active collection toggles back to the full library, matching
    // onCameraClick / onPoolClick. Without this there is no way out of a
    // collection except picking a different filter — and with the sidebar row now
    // highlighted, a user reasonably expects clicking it again to undo it.
    if (activeCollection === col.key) {
      activeCollection = null
      query = ''
      load()
      return
    }
    query = ''
    activeCamera = null
    // A collection's member list is served whole, with no shoot-date path behind it —
    // a year or day left highlighted here would filter nothing while claiming to.
    activeShotYear = null
    activeShotDate = null
    deepLinkSubset = false // the collection is now what makes this a subset
    const gen = beginView()
    activeCollection = col.key
    // Collections arrive fully classified server-side (no cap) → nothing to page.
    moreParams = null
    dayTotals = null
    state = 'loading'
    // A member comes with one picture and its sentence. The rest of the clip (its other
    // pictures, size, camera, shoot date) is asked for, a page at a time; without an
    // answer the members are still there to browse.
    const members = col.items || []
    const pages = []
    for (let i = 0; i < members.length; i += PAGE) pages.push(members.slice(i, i + PAGE).map((it) => it.id).join(','))
    const answers = await Promise.all(pages.map((ids) => api.getMedia({ ids, limit: PAGE }).catch(() => null)))
    viewGen.apply(gen, () => {
      const whole = new Map(answers.flatMap((r) => r?.items || []).map((it) => [it.id, it]))
      items = members.map((it) => toCard(whole.get(it.id) || { ...it, thumbnail_path: it.thumb }))
      orderedBy = 'fixed'
      total = items.length
      selectedId = items.length ? items[0].id : null
      state = 'ok'
    })
  }

  // D — live sidebar derived data.
  $: livePools = stats
    ? [
        [$t('全部素材'), stats.total, 'all'],
        [$t('可用'), stats.rating?.good ?? 0, 'good'],
        [$t('待確認'), stats.rating?.review ?? 0, 'rev'],
        ['N·G', stats.rating?.ng ?? 0, 'ng'],
        [$t('未評分'), stats.rating?.unrated ?? 0, 'none'],
      ]
    : null
  $: projectName = (stats && stats.project) || $t('素材庫')
  // The sidebar's Projects list is the REGISTRY (~/.arkiv-projects.json), not the
  // open library. It used to be a single hardcoded row naming whatever library was
  // open, which meant a project you added in Settings never appeared here and the
  // header read "Projects · 1" no matter how many you had.
  //
  // The open library still gets a row, because it is what every other number on
  // this page describes — but it is only synthesised when no registry entry claims
  // to be it. `is_current` comes from the backend: it holds `config.PROJECT_ROOT`
  // and the frontend does not, so the frontend must not try to guess the match.
  //
  // Counts: only the open library has one here. A registry entry's item count would
  // need a query per project, and a wrong number is worse than no number.
  $: liveProjects = libraryRows({ registryProjects, stats, projectName, libState })

  // #561 — desktop only. Switching restarts the backend on another library and the
  // shell reloads this window onto it, so success never returns here.
  async function onProjectClick(p) {
    if (switching || p.active || !p.path || !canSwitchLibrary()) return
    try {
      const msg = busyMessage(await api.libraryBusy())
      if (msg) return pushToast(msg, 'error')
    } catch { /* the shell checks again before it stops anything */ }
    switching = true
    pushToast($t('正在切換至「{name}」…（arkiv 服務重新啟動中，最長約 45 秒）', { name: p.name }))
    try {
      await switchLibrary(p.path)
    } catch (e) {
      pushToast($t('未切換素材庫：{error}', { error: shellErrorText(e) }), 'error')
    } finally {
      switching = false
    }
  }

  // ＋ 新增素材庫: pick a folder → register it (free-tier cap applies, 403 shows why)
  // → switch to it. The backend creates `.arkiv/` there on first start.
  async function onAddLibrary() {
    if (switching) return
    // Busy check BEFORE registering: the switch below refuses while an import
    // runs, and registering first left an entry (using a free-tier slot) that the
    // user never got to open — and that the sidebar did not even show.
    try {
      const msg = busyMessage(await api.libraryBusy())
      if (msg) return pushToast(msg, 'error')
    } catch { /* the shell checks again before it stops anything */ }
    const path = await pickFolder()
    if (!path) return
    const names = (registryProjects || []).map((r) => r.name)
    const name = uniqueName(baseName(path), names)
    try {
      await api.addProject({ name, path })
    } catch (e) {
      // Already registered → it is a library the user owns; just open it.
      if (!/already registered/i.test(String(e?.body?.detail || e?.message || ''))) {
        return pushToast(addErrorMessage(e, name), 'error')
      }
    }
    // Refresh the list before switching: if the switch is refused or fails, the
    // new entry is still registered and must be visible (and removable) here.
    await refreshRegistry()
    await onProjectClick({ name, path, active: false })
  }
  async function refreshRegistry() {
    try { registryProjects = (await api.getProjects())?.projects ?? registryProjects } catch { /* keep the old list */ }
  }

  // ✕ on a sidebar library row → unregister it (Settings has the same action).
  // Only takes it off the list: the folder and its .arkiv/ stay on disk.
  let removeLib = null // row pending confirmation
  let removeLibBusy = false
  async function confirmRemoveLibrary() {
    if (!removeLib) return
    const name = removeLib.name
    removeLibBusy = true
    try {
      await api.deleteProject(name)
      pushToast($t('已移除 {name}', { name }))
      await refreshRegistry()
    } catch (e) {
      pushToast($t('移除失敗：{error}', { error: e.message }), 'error')
    } finally {
      removeLibBusy = false
      removeLib = null
    }
  }
  // real disk usage for the sidebar Storage footer (replaces the mock placeholder)
  $: liveStorage = stats?.disk ?? null
  // The header used to always read stats.total, so picking "2025 · 54" left the only
  // count on screen saying 62 while the sidebar and the grid both said 54 — and the
  // "顯示 N / total" line below is hidden once everything is loaded, so there was
  // nothing else to correct it.
  //
  // It reports `visible.length` — literally the cards being rendered — rather than the
  // server-side `total`. Those differ whenever a client-side filter is also on: pick
  // 2025 (54 rows server-side), then Rated good, and the grid shows 10 while `total`
  // is still 54. Counting what is drawn cannot disagree with what is drawn, and it
  // sidesteps the fact that `total` is itself only a bounded match count on the search
  // path (audit M19). How many rows are still unfetched is a different question, and
  // the 顯示 N / total line below already answers it.
  //
  // Gated on an explicit "is anything narrowing this" rather than on the counts
  // differing: in a library larger than one page they differ with no filter at all,
  // and reading 篩選中 then would be a new lie in place of the old one.
  $: isFiltered = !!(
    query.trim() || activeShotYear || activeShotDate || activeCollection ||
    activeRating || activeCamera || activeFilter !== 'all' || deepLinkSubset
  )
  $: subsetTotal = stats && state === 'ok' && isFiltered ? visible.length : null
  // tag click → exact `tag:` filter (toggle); see tagQuery.js for why not free text
  function onTagClick(name) {
    query = nextTagQuery(query, name)
    runSearch()
  }
  $: activeTag = activeTagOf(query)

  async function runSearch() {
    if (!query.trim()) return load()
    activeCamera = null
    // Leaving the collection view: clear the highlight too, or the sidebar keeps
    // claiming a collection is active while the grid shows search results.
    activeCollection = null
    deepLinkSubset = false // searching replaces a ?ids= subset with a real query
    const gen = beginView()
    state = 'loading'
    try {
      // Same-DB search via /api/media?q= → {items, total, search:true}.
      // NOT /api/search/all — that's cross-project federation over the
      // ~/.arkiv-projects.json registry, which is empty here → 0 results.
      const r = await api.getMedia(mediaParams({ limit: PAGE, query, ...shotArgs() }))
      // Also fixes two searches in a row resolving out of order: the slower first
      // query used to repaint the grid while the box already read the second one.
      viewGen.apply(gen, () => {
        items = (r.items || []).map(toCard)
        keepDays(r)
        orderedBy = r.ranked ? 'match' : 'sort'
        total = r.total ?? items.length
        moreParams = mediaParams({ limit: PAGE, query, ...shotArgs() })
        selectedId = items.length ? items[0].id : null
        state = 'ok'
      })
    } catch (e) {
      viewGen.apply(gen, () => {
        state = 'error'
        err = e.message
      })
    }
  }

  // Deep-link from the ranked search screen: #/main-live?sel=<id> selects that
  // clip. If it's outside the first page, fetch it by id and prepend so the grid
  // + inspector show it instead of silently falling back to the default (Codex
  // review P2).
  function readHashParam(name) {
    const h = window.location.hash
    const qi = h.indexOf('?')
    if (qi === -1) return null
    return new URLSearchParams(h.slice(qi + 1)).get(name)
  }
  function readSelParam() {
    const v = readHashParam('sel')
    const id = v == null ? null : Number(v)
    return Number.isFinite(id) ? id : null
  }
  // Chat deep-link: #/main-live?ids=2,5,9 shows exactly that relevant subset
  // (not the full library) via the backend's ?ids= filter.
  async function loadIds(ids) {
    const gen = beginView()
    state = 'loading'
    try {
      // Load the sidebar data (stats/tags/collections) too — otherwise the
      // deep-link path leaves stats=null and the whole sidebar (projects + pools)
      // silently falls back to mock data. Grid items come from the ?ids= subset.
      const [s, m, tagRows, c, f] = await Promise.all([
        api.getStats(), api.getMedia({ ids, limit: PAGE }), api.getTags(), api.getCollections(),
        // The year section is sidebar data like tags and collections, so it belongs
        // on this path too — otherwise arriving from chat silently loses the time
        // entry point until the user navigates back out.
        api.getShootDateFacets().catch((e) => ({ _error: e.message })),
      ])
      viewGen.apply(gen, () => {
        stats = s
        applyShotYearFacets(f)
        deepLinkSubset = true
        items = (m.items || []).map(toCard)
        keepDays(m)
        orderedBy = 'match' // the assistant lists the closest clip first
        // A deep-link ?ids= subset is exactly the returned rows — no further pages.
        total = items.length
        moreParams = null
        liveTags = (tagRows || []).map((x) => ({ name: x.name, count: x.count }))
        liveCollections = (c?.collections || []).map((col) => ({
          key: col.key, title: col.title, count: col.count, items: col.items || [],
        }))
        selectedId = items.length ? items[0].id : null
        state = 'ok'
      })
    } catch (e) {
      viewGen.apply(gen, () => {
        state = 'error'
        err = e.message
      })
    }
  }
  // Where the Inspector opens the selected clip (it seeks once the player has metadata):
  // at the matched second of a row this page's own search found, else at the one a link
  // from the search page carries (#/main-live?sel=<id>&t=<sec>), while that clip stays
  // selected.
  let linkStart = null
  $: if (linkStart && selected && selected.id !== linkStart.id) linkStart = null
  $: startAt = selected && selected.at != null ? { id: selected.id, t: selected.at, soft: true } : linkStart
  // The list goes to the clip a link opened, among what was shot that day. Not before the
  // width is known: until then every clip has a row of its own.
  let goTo = null
  $: if (goTo != null && gridW) goToLinked()
  async function goToLinked() {
    goTo = null
    await tick()
    document.querySelector('.clips .card.selected')?.scrollIntoView({ block: 'center' })
  }
  async function selectFromParam() {
    const sel = readSelParam()
    if (sel == null) return
    const startT = parseStartParam(readHashParam('t'))
    const open = () => {
      selectedId = goTo = sel
      linkStart = startT == null ? null : { id: sel, t: startT }
    }
    if (items.find((m) => m.id === sel)) { open(); return }
    // Prepending into whatever view is current: if the user moved on while the detail
    // fetch was in flight, this would splice an unrelated clip into the new grid.
    const gen = viewGen.current
    try {
      const d = await api.getMediaDetail(sel)
      if (d && d.id != null) {
        viewGen.apply(gen, () => { items = [{ ...toCard(d), ahead: true }, ...items]; open() })
      }
    } catch (e) { /* unknown id → keep default selection */ }
  }
  // Engine languages for the retranscribe picker — non-fatal (mock fallback in UI).
  async function loadEngines() {
    try {
      const e = await api.getIngestEngines()
      engineLangs = e?.languages || null
    } catch (e) { /* picker falls back to its built-in zh/en list */ }
  }
  // log → Rec.709 preview profiles for the inspector picker (best-effort: an older
  // backend without the route just hides the picker's options).
  let colorProfiles = []
  async function loadColorProfiles() {
    try { colorProfiles = (await api.getColorProfiles()).profiles || [] } catch { colorProfiles = [] }
  }
  // The poster is rebuilt in place under the same filename, so the inspector's
  // <img> needs a cache-bust after a profile change.
  let thumbBust = {}
  async function setColorProfileLive(pid) {
    if (!selected) return
    const id = selected.id
    await api.setColorProfile(id, pid)
    if (detail && detail.id === id) detail = { ...detail, color_profile: pid }
    thumbBust = { ...thumbBust, [id]: Date.now() }
  }
  async function importLutLive(file) {
    const r = await api.importLut(file)
    await loadColorProfiles()
    pushToast($t('已匯入 LUT：{name}', { name: file.name }))
    return r.id
  }
  onMount(async () => {
    loadColorProfiles()
    // Deep-link from chat: #/main-live?ids=<csv>&sel=<id> filters the grid to that
    // relevant subset (not the full library) before selecting the clicked clip.
    const ids = readHashParam('ids')
    if (ids && ids.trim()) {
      await loadIds(ids)
    } else {
      await load()
    }
    await selectFromParam()
    loadEngines()
    loadBins()
  })

  $: visible = items.filter((m) => {
    if (activeFilter === 'video' && m.kind !== 'video') return false
    if (activeFilter === 'audio' && m.kind !== 'audio') return false
    if (activeFilter === 'image' && m.kind !== 'image') return false
    if (activeRating && m.rating !== activeRating) return false
    if (activeCamera && camCategory(m._raw && m._raw.camera_model) !== activeCamera) return false
    return true
  })
  // How the clips are laid out: see clipRows.js. A search shows the one picture that
  // matched, so it keeps the wider cards of one picture each; so does a list in which
  // no clip has a second one.
  let gridW = 0
  let samplebarH = 0 // it stays at the top too; a day's heading stops below it
  $: slotPx = (visible.some((m) => m.strip.length) ? SLOT_PX : DENSITY_PX)[$gridDensity]
  $: slots = slotsIn(gridW, slotPx)
  // The small size is there to see many clips at once: one picture each.
  $: widest = $gridDensity === 's' ? 1 : slots
  $: days = dayTotals ? byDay(visible) : [{ date: null, clips: visible }]
  // One heading that says nothing but "no shoot date" is not worth its place.
  $: headed = dayTotals && days.some((d) => d.date)
  $: narrowed = !!(activeRating || activeCamera || activeFilter !== 'all') // in the browser only
  $: dayFacts = (day) => {
    const all = !narrowed && dayTotals.get(day.date)
    const here = !all || day.clips.length >= all.clips // every clip of the day is on the page
    const good = here ? day.clips.filter((m) => m.rating === 'good').length : all.good
    return [
      $t('{n} 支', { n: here ? day.clips.length : all.clips }),
      totalDur(here ? day.clips.reduce((sum, m) => sum + m.sec, 0) : all.seconds),
      all && all.spoken && $t('有對白 {n}', { n: all.spoken }),
      good && $t('可用 {n}', { n: good }),
    ].filter(Boolean)
  }
  // The selection only ever covers clips on screen. The pool / rating / type /
  // camera filters narrow `visible` in the browser without replacing the view, so
  // beginView() never sees them — this drops any pick they hide, so a bulk action
  // can't reach a clip the user can no longer see.
  $: {
    const onScreen = new Set(visible.map((m) => m.id))
    if (picked.some((id) => !onScreen.has(id))) picked = picked.filter((id) => onScreen.has(id))
  }
  // Camera categories present in the current pool, for the sidebar 機型 browser.
  $: liveCameras = (() => {
    const c = {}
    for (const m of items) {
      const cat = camCategory(m._raw && m._raw.camera_model)
      if (cat) c[cat] = (c[cat] || 0) + 1
    }
    const arr = Object.entries(c).map(([model, count]) => ({ model, count })).sort((a, b) => b.count - a.count)
    return arr.length ? arr : null
  })()
  $: selected = items.find((m) => m.id === selectedId) || items[0] || null

  // 0 is what a camera writes when it does not know, e.g. for a lens without contacts.
  const reading = (v, show) => (Number(v) > 0 ? show(+Number(v).toFixed(1)) : null)
  // Inspector base (from grid item; always available so panel renders instantly).
  $: inspectorMedia = selected
    ? {
        id: selected.id, name: selected.name, kind: selected.kind,
        dur: selected.dur, sec: selected.sec, size: selected.size,
        fps: selected._raw.fps ? Math.round(selected._raw.fps) : null,
        // Precise, unrounded fps for frame-exact IN/OUT. Rounding 23.976→24
        // would drift frame boundaries over a long clip, so keep the raw value
        // separate from the display `fps` above. null → frame features off.
        fpsExact: selected._raw.fps || null,
        res: selected._raw.width ? `${selected._raw.width}×${selected._raw.height}` : null,
        cam: [selected._raw.camera_make, selected._raw.camera_model].filter(Boolean).join(' ') || null,
        lens: selected._raw.lens_model || null,
        tc: selected._raw.start_tc || null,
        iso: reading(selected._raw.iso, (n) => n),
        ap: reading(selected._raw.aperture, (n) => `f/${n}`),
        fl: reading(selected._raw.focal_length, (n) => `${n} mm`),
        rating: selected.rating,
        seen: !!selected._raw.description, // analysed: its sentences come with the detail
      }
    : null

  // Live detail: fetch /api/media/{id} on selection change for transcript + vision.
  // Detail carries segments_json (transcript) + frame_tags_parsed (vision).
  let detail = null
  let detailId = null
  async function fetchDetail(id) {
    detailId = id
    detail = null
    try {
      const d = await api.getMediaDetail(id)
      // Ignore a stale response: if the selection moved on (e.g. deep-link
      // selecting a clip while the default's fetch was still in flight) the
      // current detailId no longer matches, and assigning would leave the
      // inspector showing nothing for the now-selected clip (Codex review P2).
      if (detailId === id) detail = d
    } catch (e) {
      if (detailId === id) detail = null
    }
  }
  $: if (selected && selected.id !== detailId) fetchDetail(selected.id)

  // G2: per-language transcripts for the inspector's language tabs.
  let transcriptsData = null // {active_lang, transcripts:[{lang, segments_json, active}]}
  let transcriptsId = null
  let viewLang = null
  async function fetchTranscripts(id) {
    transcriptsId = id; transcriptsData = null; viewLang = null
    try {
      const d = await api.getTranscripts(id)
      if (transcriptsId === id) { transcriptsData = d; viewLang = d.active_lang }
    } catch { if (transcriptsId === id) transcriptsData = null }
  }
  $: if (selected && selected.id !== transcriptsId) fetchTranscripts(selected.id)
  function onViewLang(lang) { viewLang = lang }
  async function onActivateLang(lang) {
    if (!selected) return
    try {
      await api.activateTranscript(selected.id, lang)
      await Promise.all([fetchDetail(selected.id), fetchTranscripts(selected.id)])
    } catch (e) { pushToast($t('切換主要語言失敗：{error}', { error: e.message }), 'error') }  // round-5 #43
  }

  // 選字 → 校正: teach the project dictionary one correction (POST
  // /api/corrections/learn) and, when asked, rewrite every stored transcript with
  // it; then reload THIS clip so the inspector shows the corrected text. Throws on
  // failure so the inspector keeps its form open with the error.
  async function correctTranscript(from, to, apply) {
    const id = selected && selected.id
    let res
    try {
      res = await api.learnCorrection({ from, to }, apply)
    } catch (e) {
      pushToast($t('校正失敗：{error}', { error: e.message }), 'error')
      throw e
    }
    pushToast(describeLearn(res, apply), 'ok', 6000)
    if (id != null && apply) await Promise.all([fetchDetail(id), fetchTranscripts(id)])
  }
  // Only the ACTIVE language is correctable: recorrect rewrites media.* (the
  // active transcript); archived languages would silently not change.
  $: canCorrect = !!selected && (!tdLive || !viewLang || !!(_viewedRow && _viewedRow.active))

  // Real audio waveform peaks (0..1) from the backend ffmpeg endpoint — fetched
  // per clip, for the strip under the player.
  let wavePeaks = null
  let waveId = null
  async function fetchWaveform(id) {
    waveId = id; wavePeaks = null
    try {
      const w = await api.getWaveform(id)
      if (waveId === id) wavePeaks = (w && w.peaks) || null
    } catch (e) { if (waveId === id) wavePeaks = null }
  }
  $: if (selected && selected.id !== waveId) fetchWaveform(selected.id)
  $: inspPeaks = waveId === (selected && selected.id) ? wavePeaks : null

  const parseJson = (v) => {
    if (!v) return null
    if (typeof v !== 'string') return v
    try { return JSON.parse(v) } catch { return null }
  }
  $: detailLive = detail && detail.id === (selected && selected.id) ? detail : null
  // G2: language tabs + the segments of whichever language is being viewed.
  $: tdLive = transcriptsData && transcriptsId === (selected && selected.id) ? transcriptsData : null
  $: transcriptLangs = tdLive ? tdLive.transcripts.map((tx) => ({ lang: tx.lang, active: !!tx.active })) : null
  // transcript: show the viewed language's segments_json when tabs are loaded,
  // else fall back to the live detail's active transcript.
  $: _viewedRow = (tdLive && viewLang)
    ? (tdLive.transcripts.find((tx) => tx.lang === viewLang) || null)
    : null
  $: _displaySegs = (tdLive && viewLang)
    ? (parseJson((_viewedRow || {}).segments_json) || [])
    : (detailLive ? (parseJson(detailLive.segments_json) || []) : null)
  // 語氣詞 count/density for the viewed language. Computed server-side so the
  // marker set has exactly one definition; absent (null) when the server declines
  // to answer — a non-CJK transcript would score a structural 0, which reads as a
  // measurement and is not one.
  $: particleStat = _viewedRow && _viewedRow.particle_count != null
    ? { count: _viewedRow.particle_count, density: _viewedRow.particle_density }
    : null
  $: inspTranscript = _displaySegs
    ? _displaySegs.map((sg) => [fmtMatchTime(sg.start || 0), sg.text, false, sg.start])
    : null
  // What the vision model saw, frame by frame, at the second each frame was taken.
  $: inspScenes = detailLive ? sceneRows(detailLive) : null
  $: inspThumb = selected
    ? (selected.thumb && thumbBust[selected.id]
        ? `${selected.thumb}${selected.thumb.includes('?') ? '&' : '?'}v=${thumbBust[selected.id]}`
        : selected.thumb)
    : null
  // Real playback stream for the inspector player (loopback = token-free; remote
  // carries ?token). Inspector turns this into a <video>/<audio> element.
  $: inspVideoSrc = selected ? api.streamUrl(selected._raw) : null
  $: inspPath = detailLive ? detailLive.path : null
  // tags: detail carries the quality-filtered tag list [{id,name,source}].
  $: inspTags = detailLive ? (detailLive.tags || []) : null
  // LLM-canonicalized tags (string[]) when the canonicalize pass has run; null otherwise.
  $: inspCanonTags = detailLive ? (detailLive.canonical_tags || null) : null

  // Tag editing. Both endpoints return the full updated tag list, so reconcile
  // `detail.tags` from the response (reassign detail so detailLive recomputes).
  async function addTag(name) {
    const n = (name || '').trim()
    if (!n || !selected) return
    const id = selected.id
    try {
      const r = await api.addTag(id, n)
      if (detail && detail.id === id) detail = { ...detail, tags: r.tags }
    } catch (e) {
      pushToast($t('新增標籤失敗：{error}', { error: e.message }), 'error')  // round-5 #43
    }
  }
  async function removeTag(name) {
    if (!selected) return
    const id = selected.id
    const prev = detail && detail.id === id ? detail.tags : null
    // optimistic: drop it immediately, reconcile (or revert) when the call lands
    if (detail && detail.id === id) {
      detail = { ...detail, tags: (detail.tags || []).filter((tg) => tg.name !== name) }
    }
    try {
      const r = await api.removeTag(id, name)
      if (detail && detail.id === id) detail = { ...detail, tags: r.tags }
    } catch (e) {
      if (detail && detail.id === id && prev) detail = { ...detail, tags: prev }
      pushToast($t('刪除標籤失敗：{error}', { error: e.message }), 'error')  // round-5 #43 — was a silent revert
    }
  }

  // A6 person annotations. Fetched per clip alongside the detail; the names list
  // (autocomplete) is library-wide and refreshed after every successful add.
  let identities = null
  let identitiesId = null
  let identityNames = []
  async function fetchIdentities(id) {
    identitiesId = id
    identities = null
    try {
      const r = await api.getIdentities(id)
      if (identitiesId === id) identities = r.identities || []
    } catch (e) {
      if (identitiesId === id) identities = null
    }
  }
  // Fetched ONCE per page (then again after each add/remove) — see lib/identityNames.js
  // for why "while the list is empty" looped (#572). The reactive line below depends
  // only on `selected`, so assigning identityNames cannot re-run it.
  const identityNamesLoader = createIdentityNamesLoader(
    () => api.getIdentityNames(),
    (names) => { identityNames = names },
  )
  const fetchIdentityNames = identityNamesLoader.refresh
  $: if (selected && selected.id !== identitiesId) fetchIdentities(selected.id)
  $: if (selected) identityNamesLoader.ensure()
  async function addIdentity(name, range) {
    if (!selected) return false
    const id = selected.id
    try {
      const r = await api.addIdentity(id, { name, ...(range || {}) })
      if (identitiesId === id) identities = r.identities
      pushToast($t('已標註：{name}', { name: r.identity.name }))
      fetchIdentityNames()
      return true
    } catch (e) {
      pushToast($t('標註人物失敗：{error}', { error: e.message }), 'error')
      return false
    }
  }
  async function removeIdentity(identityId) {
    if (!selected) return
    const id = selected.id
    try {
      const r = await api.removeIdentity(id, identityId)
      if (identitiesId === id) identities = r.identities
      pushToast($t('已移除人物標註'))
      fetchIdentityNames()
    } catch (e) {
      pushToast($t('移除人物標註失敗：{error}', { error: e.message }), 'error')
    }
  }

  // Live progress label for the running per-clip action ('12/40'), '' when idle.
  let reProgress = ''

  // Stage labels, not a progress bar: whisper decoding is a single opaque call and
  // a percentage would be invented. Naming the stage is the honest version.
  // Thunks so the label follows the UI language at the moment it is shown.
  const TRANSCRIBE_STAGES = {
    queued: () => $t('排隊中'), extracting: () => $t('擷取音軌'), vad: () => $t('偵測語音'),
    decoding: () => $t('辨識中'), polishing: () => $t('潤稿中'), diarizing: () => $t('分辨說話者'),
  }

  // Poll `endpoint` every second and show `labels[stage]`. Shared by the two
  // per-clip jobs that report stages rather than counts.
  function pollStage(id, endpoint, labels) {
    let alive = true
    let timer = null
    const tick = async () => {
      if (!alive) return
      try {
        const s = await endpoint(id)
        if (alive && s && s.state === 'running' && Object.prototype.hasOwnProperty.call(labels, s.stage)) reProgress = labels[s.stage]()
      } catch (_) {}
      if (alive) timer = setTimeout(tick, 1000)
    }
    timer = setTimeout(tick, 1000)
    return () => {
      alive = false
      if (timer) clearTimeout(timer)
      reProgress = ''
    }
  }

  // Returns a stop function. A failed poll is ignored on purpose: the job is the
  // POST, not this, and a status blip must never turn a working run into an error.
  function pollVisionProgress(id) {
    let alive = true
    let timer = null
    const tick = async () => {
      if (!alive) return
      try {
        const s = await api.retryVisionStatus(id)
        if (alive && s && s.state === 'running' && s.total) {
          const phase = s.phase === 'fallback' ? $t('備援 ') : ''
          reProgress = `${phase}${s.done || 0}/${s.total}`
        }
      } catch (_) {}
      if (alive) timer = setTimeout(tick, 1000)
    }
    timer = setTimeout(tick, 1000)
    return () => {
      alive = false
      if (timer) clearTimeout(timer)
      reProgress = ''
    }
  }

  // Per-clip re-processing. Returns {ok, message} for the inspector to surface;
  // throws bubble up to the inspector's catch. Refetch detail on success so the
  // transcript / vision / tags reflect the new run.
  async function reprocess(action, opts = {}) {
    if (!selected) return { ok: false, message: $t('未選取素材') }
    const id = selected.id
    if (action === 'retranscribe') {
      const stopPolling = pollStage(id, api.retranscribeStatus, TRANSCRIBE_STAGES)
      let r
      try {
        r = await api.retranscribe(id, opts.language || 'zh')
      } finally {
        stopPolling()
      }
      if (detailId === id) await fetchDetail(id)
      await fetchTranscripts(id)  // G2: surface the (possibly new) language as a tab
      return { ok: r.ok, message: $t('轉錄完成 · {chars} 字 · {lang}', { chars: r.transcript_length, lang: r.language }) }
    }
    if (action === 'retry-vision') {
      // Poll for progress while the POST is still open. The request contract is
      // untouched — this only makes the middle of a multi-minute call visible.
      const stopPolling = pollVisionProgress(id)
      let r
      try {
        r = await api.retryVision(id)
      } finally {
        stopPolling()
      }
      if (detailId === id) await fetchDetail(id)
      return {
        ok: r.ok,
        message: apiText(r) || $t('畫面描述已補上 {patched}/{total} 個影格，尚餘 {left} 個', { patched: r.patched, total: r.total_frames, left: r.still_empty }),
      }
    }
    if (action === 'reingest') {
      const r = await api.reingest(id)
      if (detailId === id) await fetchDetail(id)
      return { ok: r.ok, message: r.ok ? $t('畫面分析已重做，索引已更新') : $t('重建失敗，原因請見 arkiv 服務的執行紀錄') }
    }
    if (action === 'proxy') {
      // background build — returns immediately, no detail change to refetch
      const r = await api.buildProxyOne(id)
      return { ok: true, message: apiText(r) || $t('已排入背景工作：建立 proxy') }
    }
    if (action === 'editor-proxy') {
      // ProRes into <source dir>/Proxy/ for the NLE. The POST only queues, so wait
      // for the batch here — the button stays busy and ends on a real answer
      // (written / already there / why it failed) instead of "queued".
      await api.buildEditorProxies([id])
      const deadline = Date.now() + 60 * 60 * 1000
      let s = null
      while (Date.now() < deadline) {
        await new Promise((res) => setTimeout(res, 1500))
        try {
          s = await api.editorProxyStatus()
        } catch (_) {
          continue
        }
        if (s && !s.running) break
        if (s && s.total) reProgress = `${s.done || 0}/${s.total}`
      }
      reProgress = ''
      const res = s && (s.results || []).find((x) => x.media_id === id)
      if (!s || s.running || !res) return { ok: false, message: $t('尚未收到完成訊號，可能仍在背景建立。請稍後查看原始檔旁的 Proxy/ 資料夾。') }
      if (res.status === 'created') return { ok: true, message: $t('已寫入 {path}', { path: res.path }) }
      if (res.status === 'exists') return { ok: true, message: $t('Proxy/ 資料夾中已有同名檔案，未覆寫：{path}', { path: res.path }) }
      if (res.status === 'skipped') return { ok: false, message: $t('不是影片，已略過') }
      return { ok: false, message: $t('失敗：{reason}', { reason: res.reason || $t('原因請見 arkiv 服務的執行紀錄') }) }
    }
    return { ok: false, message: $t('無法辨識的動作：{action}', { action }) }
  }

  // C — rating write. UI value → backend value (db.set_rating: good/ng/review/None).
  const RATING_MAP = { good: 'good', rev: 'review', ng: 'ng', none: null }
  async function rate(uiRating) {
    if (!selected) return
    const backendVal = RATING_MAP[uiRating] ?? null
    const id = selected.id
    // Rating only — no note. The backend is PATCH (omitted = untouched), and the
    // UI has no note editor; sending `detailLive?.rating_note ?? null` wiped the
    // stored note whenever the detail had not loaded yet (audit 2026-10-09 K1).
    // optimistic: reflect immediately in grid + inspector (which both read item.rating)
    const prev = selected.rating
    items = items.map((m) => (m.id === id ? { ...m, rating: uiRating } : m))
    try {
      await api.setRating(id, backendVal)
      if (items.length < total) refreshDays() // a day that is not all on the page is counted by the server
    } catch (e) {
      // revert on failure
      items = items.map((m) => (m.id === id ? { ...m, rating: prev } : m))
      pushToast($t('無法儲存評分：{error}', { error: e.message }), 'error')  // round-5 #43 — was a silent revert
    }
  }

  // Batch rating for the multi-select bar — same optimistic/revert shape as rate(),
  // but per clip: only the rows whose PATCH failed go back to their old rating.
  let bulkRateBusy = false
  async function rateBulk(uiRating) {
    if (!picked.length || bulkRateBusy) return
    const ids = [...picked]
    const want = new Set(ids)
    const prev = new Map(items.filter((m) => want.has(m.id)).map((m) => [m.id, m.rating]))
    items = items.map((m) => (want.has(m.id) ? { ...m, rating: uiRating } : m))
    bulkRateBusy = true
    try {
      const { failed } = await rateMany(ids, RATING_MAP[uiRating] ?? null, api.setRating)
      if (failed.length) {
        const bad = new Set(failed.map((f) => f.id))
        items = items.map((m) => (bad.has(m.id) && prev.has(m.id) ? { ...m, rating: prev.get(m.id) } : m))
        pushToast($t('{n} 支素材中有 {failed} 支無法儲存評分：{error}', { failed: failed.length, n: ids.length, error: failed[0].error }), 'error')
      } else {
        pushToast($t('已將 {n} 支素材設為「{label}」', { n: ids.length, label: RATE_LABELS[uiRating] }))
      }
      if (items.length < total) refreshDays()
    } finally {
      bulkRateBusy = false
    }
  }
  $: RATE_LABELS = { good: $t('可用'), rev: $t('待確認'), ng: 'N·G', none: $t('未評分') }

  // Persist the inspector's IN/OUT marks (debounced upstream in the inspector).
  // Optimistically fold into the local detail so re-opening the clip restores the
  // range without a refetch; toast on write failure.
  async function saveInOut(id, inS, outS) {
    if (detail && detail.id === id) detail = { ...detail, in_point: inS ?? null, out_point: outS ?? null }
    try {
      await api.setInOut(id, inS ?? null, outS ?? null)
    } catch (e) {
      pushToast($t('無法儲存 IN/OUT：{error}', { error: e.message }), 'error')
    }
  }
</script>

<svelte:window on:keydown={(e) => e.key === 'Escape' && $shell.poolMode === 'overlay' && closePoolOverlay()} />

<div class="artboard" data-theme={theme}>
  <TopBar panels bind:query onSearch={() => runSearch()} />
  <div class="body" class:overlay={$shell.poolMode === 'overlay'}>
    {#if $shell.poolMode === 'overlay'}
      <button class="pooldim" aria-label={$t('關閉側邊欄')} on:click={closePoolOverlay}></button>
    {/if}
    {#if $shell.poolMode !== 'hidden'}
    <!-- Narrow window: the pool floats over the grid; picking anything in it
         (a project, pool, tag…) closes the drawer so the result is visible. -->
    <!-- svelte-ignore a11y_click_events_have_key_events a11y_no_static_element_interactions -->
    <div class="poolslot" on:click={(e) => e.target.closest('.proj.switchable, .poolrow, .tag') && closePoolOverlay()}>
    <PoolSidebar live {liveProjects} {entitlement} onProject={canSwitchLibrary() ? onProjectClick : null} onAddLibrary={canSwitchLibrary() ? onAddLibrary : null} onRemoveLibrary={(p) => (removeLib = p)} {switching} {livePools} {liveTags} {liveCollections} allLoaded={!!stats && stats.total <= PAGE} {liveStorage} {liveCameras} {liveShotYears} onTag={onTagClick} {activeTag} onCollection={onCollectionClick} {activeCollection} onCamera={onCameraClick} {activeCamera} onShotYear={onShotYearClick} {activeShotYear} onShotDate={onShotDateClick} {activeShotDate} onPool={onPoolClick} {activePool} liveBins={binList} onBin={() => (window.location.hash = '#/bins')} />
    </div>
    {/if}

    <main class="center" class:tight bind:clientWidth={centerW}>
      <div class="toolrow">
        <div class="tr-main">
          <!-- One line: the library name already sits in the sidebar's PROJECTS list
               and the top-bar logo; a 28px display title here cost a whole row. -->
          <div class="proj" title={[projectName, ...headStats].join(' · ')}>
            <span class="projname">{projectName}</span>
            <span class="stats">{#each headStats as s}<span>· {s}</span>{/each}</span>
          </div>
          <div class="tr-end">
            <a
              class="ak-btn tbtn"
              href={query.trim() ? `#/search-live?q=${encodeURIComponent(query.trim())}` : '#/search-live'}
              title={$t('排名檢視（顯示分數與摘要）')}
            >{$t('排名 →')}</a>
            <!-- List view sorts from its column headers; the grid has none, and the
                 short list hides some of them, so both keep the menu. -->
            {#if view !== 'list' || shortList}
              {#if orderedBy === 'sort'}
              <select class="ak-input poolsort" bind:value={poolSort} on:change={onPoolSortChange}
                      title={$t('排序方式（搜尋結果依相關度排序；無拍攝日期的素材排在最後）')} aria-label={$t('排序')}>
                {#each POOL_SORTS as [key, label]}<option value={key}>{$t(label)}</option>{/each}
              </select>
              {:else if orderedBy === 'match'}
              <select class="ak-input poolsort" disabled aria-label={$t('排序')}><option>{$t('依相關度')}</option></select>
              {/if}
            {/if}
            <button
              class="ak-btn tbtn metacsv"
              on:click={() => exportMetadataCsv(null)}
              disabled={!!exportBusy}
              aria-busy={exportBusy === 'csv:all'}
              title={$t('匯出整個素材庫的中繼資料（CSV，供 DaVinci Resolve 匯入）')}
            >{exportBusy === 'csv:all' ? 'CSV …' : 'CSV ↓'}</button>
            <button class="ak-btn tbtn" on:click={() => (trashOpen = true)} title={$t('回收桶（已刪除、仍可還原的原始檔）')}>{$t('回收桶')}</button>
          </div>
        </div>
        <div class="tr-sub">
          <FilterRow bind:activeFilter bind:activeRating />
          <div class="tr-end">
            {#if view !== 'list'}<DensityToggle />{/if}
            <ViewToggle bind:view />
          </div>
        </div>
      </div>

      {#if picked.length}
        <div class="exportbar" class:short={shortBar}>
          <div class="bargroups">
            <div class="bargroup">
              <Mono style="font-size:11px;letter-spacing:0.04em;white-space:nowrap;">{$t('已選取 {n} 支', { n: picked.length })}</Mono>
            </div>
            <div class="bargroup" role="group" aria-label={$t('評分')}>
              <span class="barlabel">{$t('評分')}</span>
              {#each ['good', 'rev', 'ng', 'none'] as r}
                <button class="ak-btn expbtn" on:click={() => rateBulk(r)} disabled={bulkRateBusy}
                        title={r === 'none' ? $t('清除所選素材的評分') : $t('將所選素材設為「{label}」', { label: RATE_LABELS[r] })}
                >{r === 'none' ? '—' : RATE_LABELS[r]}</button>
              {/each}
            </div>
            <div class="bargroup" role="group" aria-label={$t('時間軸')}>
              <span class="barlabel">{$t('時間軸')}</span>
              {#each EXPORT_FMTS as fmt}
                <button class="ak-btn expbtn" on:click={() => exportTimeline(fmt)}
                        disabled={!!exportBusy} aria-busy={exportBusy === `timeline:${fmt}`}
                >{fmt.toUpperCase()}{exportBusy === `timeline:${fmt}` ? ' …' : ''}</button>
              {/each}
              <button class="ak-btn expbtn" on:click={() => exportMetadataCsv(picked)} title={$t('匯出所選素材的中繼資料（CSV，供 DaVinci Resolve 匯入）')}
                      disabled={!!exportBusy} aria-busy={exportBusy === 'csv:picked'}
              >CSV{exportBusy === 'csv:picked' ? ' …' : ''}</button>
            </div>
            <div class="bargroup" role="group" aria-label={$t('精選集')}>
              <span class="barlabel">{$t('精選集')}</span>
              <select class="ak-input binsel" bind:value={targetBinId} disabled={!projectRegName}
                      title={projectRegName ? '' : $t('目前的素材庫不在專案清單中，無法加入精選集')}>
                <option value="">{$t('選擇精選集…')}</option>
                {#each binList as b}<option value={b.id}>{b.name} · {b.item_count}</option>{/each}
              </select>
              <input class="ak-input binnew" placeholder={$t('新增精選集…')} bind:value={newBinName} disabled={!projectRegName}
                     on:keydown={(e) => e.key === 'Enter' && addPicksToBin()} />
              <button class="ak-btn expbtn" on:click={addPicksToBin} disabled={!projectRegName}
                      title={projectRegName ? $t('加入跨素材庫的精選集') : $t('此素材庫不在專案清單中，請先至「設定 → 專案」加入清單')}>{$t('加入精選集')}</button>
              <a class="ak-btn expbtn" href="#/bins" title={$t('檢視精選集')}>★</a>
            </div>
            <div class="bargroup">
              <button class="ak-btn expbtn danger" on:click={askDeleteBulk} title={$t('刪除所選素材（素材庫資料夾內的原始檔會移至回收桶）')}>{$t('刪除')}</button>
              <button class="ak-btn expbtn clear" on:click={clearPicks}>{$t('清除')}</button>
            </div>
          </div>
        </div>
      {/if}

      <div class="gridwrap">
        {#if sampleInfo?.loaded && stats?.total}
          <div class="samplebar" bind:offsetHeight={samplebarH}>
            <Mono dim>{$t('範例素材 · {n} 支 CC BY 授權的示範影片，匯入實際素材後可移除', { n: sampleInfo.media_ids?.length || 4 })}</Mono>
            <button class="ak-btn sm" on:click={removeSampleAction} disabled={removingSample}>
              {removingSample ? $t('移除中…') : $t('移除範例素材')}
            </button>
          </div>
        {/if}
        {#if state === 'loading'}
          <div class="msg"><Mono dim>{$t('載入中…')}</Mono></div>
        {:else if readyState === 'unreachable'}
          <div class="msg readypanel">
            <Eyebrow>◇ {$t('arkiv 服務沒有回應')}</Eyebrow>
            <Mono dim>{$t('arkiv 服務可能正在啟動，或尚未執行。')}</Mono>
            <div class="readyactions"><button class="ak-btn" on:click={load}>{$t('重試')}</button></div>
          </div>
        {:else if readyState === 'notready' && !stats?.total}
          <div class="msg readypanel">
            <Eyebrow>◇ {$t('設定尚未完成')}</Eyebrow>
            <Mono dim>{$t('索引與搜尋功能需要下列項目：')}</Mono>
            <ul class="checklist">
              {#each Object.entries(health?.checks || {}) as [name, c]}
                {#if !c.ok}
                  <li><Mono>✗ {name}{c.detail ? ' — ' + c.detail : ''}</Mono></li>
                {/if}
              {/each}
            </ul>
            <div class="readyactions">
              <button class="ak-btn" on:click={load}>{$t('重新檢查')}</button>
              <a class="ak-btn" href="#/settings">{$t('設定')}</a>
            </div>
          </div>
        {:else if state === 'error'}
          <div class="msg"><Mono>{$t('錯誤：{error}', { error: err })}</Mono></div>
        {:else if readyState === 'ready' && stats?.total === 0}
          <div class="msg readypanel">
            <Eyebrow>{$t('素材庫中尚無素材')}</Eyebrow>
            <Mono dim>{$t('輸入一句中文或英文，即可搜尋整個素材庫。可先載入範例素材庫試用。')}</Mono>
            <div class="readyactions">
              <button class="ak-btn" on:click={onSeed} disabled={seeding}>{seeding ? $t('載入中…') : $t('載入範例素材庫')}</button>
              <a class="ak-btn" href="#/ingest-setup">{$t('或匯入素材')}</a>
            </div>
          </div>
        {:else if visible.length === 0}
          <div class="msg"><Eyebrow>{$t('沒有符合的素材')}</Eyebrow><Mono dim>{$t('請清除搜尋文字或篩選條件。')}</Mono></div>
        {:else if view === 'list'}
          <table class="medialist" class:picking={picked.length > 0}>
            <thead>
              <tr>
                <th class="c-thumb"></th>
                <th class="c-name"><button class="sorth" class:on={columnArrow('name', shownSort)} disabled={!shownSort} on:click={() => sortByColumn('name')} title={$t('依檔名排序（再按一次改為反向）')}>{$t('檔名')}<span class="arrow">{columnArrow('name', shownSort)}</span></button></th>
                <th><button class="sorth" class:on={columnArrow('rating', shownSort)} disabled={!shownSort} on:click={() => sortByColumn('rating')} title={$t('依評分排序（可用 → 待確認 → N·G → 未評分）')}>{$t('評分')}<span class="arrow">{columnArrow('rating', shownSort)}</span></button></th>
                {#if !shortList}<th>{$t('解析度')}</th>{/if}
                <th><button class="sorth" class:on={columnArrow('duration', shownSort)} disabled={!shownSort} on:click={() => sortByColumn('duration')} title={$t('依長度排序（再按一次改為反向）')}>{$t('長度')}<span class="arrow">{columnArrow('duration', shownSort)}</span></button></th>
                {#if !shortList}
                <th><button class="sorth" class:on={columnArrow('size', shownSort)} disabled={!shownSort} on:click={() => sortByColumn('size')} title={$t('依檔案大小排序（再按一次改為反向）')}>{$t('大小')}<span class="arrow">{columnArrow('size', shownSort)}</span></button></th>
                <th><button class="sorth" class:on={columnArrow('shot', shownSort)} disabled={!shownSort} on:click={() => sortByColumn('shot')} title={$t('依拍攝日期排序（再按一次改為反向；無拍攝日期的素材排在最後）')}>{$t('拍攝日期')}<span class="arrow">{columnArrow('shot', shownSort)}</span></button></th>
                <th><button class="sorth" class:on={columnArrow('date', shownSort)} disabled={!shownSort} on:click={() => sortByColumn('date')} title={$t('依匯入日期排序（再按一次改為反向）')}>{$t('匯入日期')}<span class="arrow">{columnArrow('date', shownSort)}</span></button></th>
                {/if}
              </tr>
            </thead>
            <tbody>
              {#each visible as m (m.id)}
                <tr
                  class:sel={m.id === selectedId}
                  class:ng={m.rating === 'ng'}
                  use:asker.watch={m.pending ? m.id : null}
                  on:click={() => (selectedId = m.id)}
                >
                  <td class="c-thumb">
                    <input
                      type="checkbox"
                      class="lpick"
                      title={$t('選取此素材')}
                      aria-label={$t('選取此素材')}
                      checked={pickedSet.has(m.id)}
                      on:click|stopPropagation={() => togglePick(m.id)}
                    />
                    {#if m.thumb}<img src={m.thumb} alt="" />{:else}<div class="lthumbph" class:audio={m.kind === 'audio'}></div>{/if}
                  </td>
                  <td class="c-name" title={m.name}>
                    <span class="lname">{m.name}</span>
                    {#if shortList}<span class="lsub">{#each shortCells(m) as c}<span>{c}</span>{/each}</span>{/if}
                  </td>
                  <td><Rating value={m.rating} /></td>
                  {#if !shortList}<td class="mono">{fmtRes(m) || '—'}</td>{/if}
                  <td class="mono">{m.dur}</td>
                  {#if !shortList}
                  <td class="mono">{m.size}</td>
                  <!-- 拍攝日讀不到就顯示「—」，不 fallback 到入庫日（理由見 toCard 的 shot） -->
                  <td class="mono">{fmtDate(m.shot)}</td>
                  <td class="mono">{fmtDate(localTime(m._raw?.processed_at))}</td>
                  {/if}
                </tr>
              {/each}
            </tbody>
          </table>
        {:else}
          <div class="clips" bind:clientWidth={gridW} style="--slots:{slots};--picture-h:{pictureHeight(gridW, slots)}px;--dayhead-top:{sampleInfo?.loaded && stats?.total ? samplebarH : 0}px">
            {#each days as day (day.clips[0].id)}
              {#if headed}<DayHead date={day.date} facts={dayFacts(day)} />{/if}
              <div class="cliprow" class:small={$gridDensity === 's'}>
                {#each layOut(day.clips, widest) as { m, n } (m.id)}
                  <MediaCard
                    {m}
                    {theme}
                    shown={pictures(m, n)}
                    fact={shownSort.startsWith('size') ? m.size : clipLength(m.sec)}
                    selected={m.id === selectedId}
                    hover={m.id === hoverId}
                    selectable={true}
                    dragOut={canDragOut()}
                    checked={pickedSet.has(m.id)}
                    picking={picked.length > 0}
                    compact={$gridDensity === 's'}
                    watch={asker.watch}
                    on:toggle={(e) => togglePick(e.detail)}
                    on:click={() => (selectedId = m.id)}
                    on:mouseenter={() => (hoverId = m.id)}
                    on:mouseleave={() => (hoverId = null)}
                  />
                {/each}
              </div>
            {/each}
          </div>
        {/if}

        {#if state === 'ok' && moreParams && items.length < total}
          <div class="loadmore">
            <Mono dim>{$t('顯示 {shown} / {total} 支', { shown: items.length, total })}</Mono>
            <button class="ak-btn" on:click={loadMore} disabled={loadingMore}>
              {loadingMore ? $t('載入中…') : $t('載入更多（+{n}）', { n: Math.min(PAGE, total - items.length) })}
            </button>
          </div>
        {/if}
      </div>
    </main>

    {#if inspectorMedia && $shell.inspOpen}
      <Inspector
        media={inspectorMedia}
        {theme}
        live={true}
        thumbUrl={inspThumb}
        videoSrc={inspVideoSrc}
        fps={inspectorMedia ? inspectorMedia.fpsExact : null}
        peaks={inspPeaks}
        frames={detailLive && clipFrames(detailLive, api.thumbUrlFromPath)}
        segments={_displaySegs}
        pathLabel={inspPath}
        transcriptLines={inspTranscript}
        {startAt}
        {particleStat}
        {transcriptLangs}
        {viewLang}
        {onViewLang}
        {onActivateLang}
        onCorrect={canCorrect ? correctTranscript : null}
        frameScenes={inspScenes}
        tags={inspTags}
        canonicalTags={inspCanonTags}
        onAddTag={selected ? addTag : null}
        onRemoveTag={selected ? removeTag : null}
        {identities}
        {identityNames}
        onAddIdentity={selected ? addIdentity : null}
        onRemoveIdentity={selected ? removeIdentity : null}
        onReprocess={selected ? reprocess : null}
        colorProfile={detailLive ? detailLive.color_profile : null}
        {colorProfiles}
        onSetColorProfile={selected && colorProfiles.length ? setColorProfileLive : null}
        onImportLut={importLutLive}
        getCube={api.getColorCube}
        {reProgress}
        languages={engineLangs}
        mediaLang={detailLive ? detailLive.lang : null}
        onExport={selected ? (fmt, trim) => exportClip(selected.id, fmt, selected.name, trim) : null}
        onChapters={selected ? (fmt) => exportChapters(selected.id, selected.name, fmt) : null}
        onRemotion={selected ? (trim) => exportRemotion(selected.id, selected.name, trim) : null}
        {exportBusy}
        onReveal={inspPath ? () => revealFile(inspPath, selected && selected.id) : null}
        onDelete={selected ? askDeleteSingle : null}
        onRate={rate}
        inPoint={detailLive ? detailLive.in_point : null}
        outPoint={detailLive ? detailLive.out_point : null}
        onInOut={selected ? (inS, outS, id) => saveInOut(id ?? selected.id, inS, outS) : null}
      />
    {/if}
  </div>

  <ConfirmDialog
    open={!!confirmDel}
    title={confirmDel ? (confirmDel.kind === 'bulk' ? $t('刪除所選素材') : $t('刪除素材')) : $t('確認')}
    message={confirmDel
      ? $t('要刪除「{label}」嗎？', { label: confirmDel.label }) + '\n' +
        $t('原始檔若位於素材庫資料夾內，會移至回收桶，之後可還原；若位於其他位置，則保留在原處。') + '\n' +
        $t('標籤、評分、備註、人物標註、IN/OUT、逐字稿與精選集中的項目會一併刪除，且無法還原。')
      : ''}
    confirmLabel={$t('刪除')}
    danger={true}
    busy={delBusy}
    on:confirm={confirmDelete}
    on:cancel={() => (confirmDel = null)}
  />

  <ConfirmDialog
    open={!!removeLib}
    title={removeLib ? $t('要從清單移除「{name}」嗎？', { name: removeLib.name }) : null}
    message={$t('僅從專案清單移除，資料夾與其中的檔案都不受影響，之後可重新加入。移除後，精選集中來自此素材庫的項目會顯示「不在專案清單」；以相同名稱重新加入後即恢復。')}
    confirmLabel={$t('移除')}
    busy={removeLibBusy}
    on:confirm={confirmRemoveLibrary}
    on:cancel={() => (removeLib = null)}
  />

  <TrashModal open={trashOpen} on:close={() => (trashOpen = false)} />
</div>

<style>
  .artboard { width: 100%; max-width: 1920px; height: var(--win-h); position: relative; display: grid; grid-template-rows: 52px 1fr; background: var(--bg); color: var(--ink); overflow: hidden; margin: 0 auto; }
  /* Column widths come from prefs.js `shell` (window width → shellLayout.js).
     Children are placed explicitly so a hidden panel (0-width column, element
     not rendered) can't pull the grid into its slot. */
  .body { display: grid; grid-template-columns: var(--pool-w) minmax(0, 1fr) var(--inspector-w); min-height: 0; position: relative; }
  .poolslot { grid-column: 1; grid-row: 1; display: flex; flex-direction: column; min-height: 0; min-width: 0; }
  .poolslot > :global(.pool) { flex: 1; }
  .body > .center { grid-column: 2; grid-row: 1; }
  .body > :global(.inspector) { grid-column: 3; grid-row: 1; }
  /* Narrow: the pool is a drawer over the grid, with a dim layer to close it. */
  .body.overlay .poolslot {
    position: absolute; top: 0; left: 0; bottom: 0; z-index: 20; width: 260px;
    background: var(--bg); box-shadow: 1px 0 0 var(--rule-hi);
  }
  .pooldim {
    position: absolute; inset: 0; z-index: 19; border: 0; padding: 0; margin: 0;
    background: var(--bg); opacity: 0.55; cursor: pointer;
  }
  .center { display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
  /* Row 1: which library this is, and what to do with all of it (ranked search,
     sort, CSV, trash). Row 2: what the grid shows (kind, rating) and how (card
     size, grid / list). With the filters on row 1 the title had 130px left at
     1440 and the whole bar took three rows at 1120. Both rows can still wrap
     rather than clip (the artboard is overflow:hidden).
     Every control is --tb-h tall so they share a baseline. */
  .toolrow { --tb-h: 26px; display: flex; flex-direction: column; gap: 10px; padding: 14px 22px 10px; border-bottom: 1px solid var(--rule); }
  .tr-main, .tr-sub { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 10px; }
  .tr-main { gap: 10px 14px; }
  /* A narrow middle column (both panels open at 1100-1280): the same buttons with
     less air. FilterRow, DensityToggle and ViewToggle read these three. */
  .tight .toolrow { --tb-pad: 6px; --tb-track: 0.02em; --tb-gap: 2px; }
  .tight .tr-end { gap: 8px 6px; }
  .tight .tbtn { padding: 0 8px; letter-spacing: 0.04em; }
  .tight .poolsort { padding: 0 20px 0 7px; letter-spacing: 0; background-position: calc(100% - 10px) 50%, calc(100% - 6px) 50%; }
  /* Right-hand groups wrap as a unit and stay on the right edge. */
  .tr-end { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 8px 10px; margin-left: auto; }
  /* The title block takes what the buttons leave. The name keeps its width (up to
     60% of the block); of the stats after it, the ones that don't fit wrap to a
     second line that is cut off: a whole value goes, never half of one. */
  .proj { flex: 1 1 0; min-width: 110px; display: flex; align-items: baseline; gap: 6px; white-space: nowrap; }
  .projname { font-family: var(--ak-sans); font-size: 14px; font-weight: 600; letter-spacing: -0.01em; color: var(--ink); flex: 0 0 auto; max-width: 60%; overflow: hidden; text-overflow: ellipsis; }
  .stats {
    flex: 1 1 0; min-width: 0; display: flex; flex-wrap: wrap; column-gap: 6px; height: 16px; overflow: hidden;
    font-family: var(--ak-mono); font-size: 11px; line-height: 16px; letter-spacing: 0.04em; color: var(--quiet);
  }
  .tbtn { font-size: 10px; height: var(--tb-h); box-sizing: border-box; padding: 0 12px; display: inline-flex; align-items: center; white-space: nowrap; text-decoration: none; }
  /* A <select> is not covered by input.ak-input, so WKWebView drew its own rounded
     control; square it off to match the buttons beside it. */
  .poolsort {
    appearance: none; -webkit-appearance: none; border-radius: 0;
    font-family: var(--ak-mono); font-size: 10.5px; letter-spacing: 0.04em; color: var(--ink-2);
    height: var(--tb-h); box-sizing: border-box; padding: 0 24px 0 9px; width: auto;
    border: 1px solid var(--rule); background-color: transparent; cursor: pointer;
    background-image: linear-gradient(45deg, transparent 50%, var(--ink-2) 50%), linear-gradient(135deg, var(--ink-2) 50%, transparent 50%);
    background-position: calc(100% - 12px) 50%, calc(100% - 8px) 50%;
    background-size: 4px 4px; background-repeat: no-repeat;
  }
  .expbtn.danger { color: var(--danger); border-color: var(--danger); }
  .expbtn.danger:hover { background: var(--danger); color: var(--danger-ink); }
  .gridwrap { flex: 1; overflow: auto; position: relative; }
  /* A1: pre-built sample demo bar — flags the seeded clips as demo + one-click remove */
  .samplebar {
    position: sticky; top: 0; z-index: 3;
    display: flex; align-items: center; justify-content: space-between; gap: 14px;
    padding: 8px 22px; border-bottom: 1px solid var(--rule); background: var(--surface-2);
  }
  .samplebar .ak-btn.sm { padding: 3px 10px; font-size: 11px; }
  /* A clip spans one slot per picture (MediaCard), so every full row ends flush. */
  .clips { margin: 0 22px; }
  .cliprow {
    display: grid; grid-template-columns: repeat(var(--slots, 5), minmax(0, 1fr));
    gap: 18px 14px; padding: 16px 0 22px;
  }
  .cliprow.small { row-gap: 12px; padding: 14px 0 18px; }

  /* G1 list view — design 01a: 16:9 thumbs at 110px, mono throughout, values in
     the quiet tone with only the filename at full ink, selection as a 2px left bar
     on the raised surface (not a full inverted row), N·G rows dimmed. */
  .medialist { width: 100%; border-collapse: collapse; font-family: var(--ak-mono); font-size: 11px; }
  .medialist thead th {
    position: sticky; top: 0; z-index: 1; background: var(--bg);
    text-align: left; padding: 5px 7px 3px; border-bottom: 1px solid var(--rule);
    font-size: 9.5px; letter-spacing: 0.12em; text-transform: uppercase;
    color: var(--quiet); font-weight: 400; white-space: nowrap;
  }
  .medialist th:first-child, .medialist td:first-child { padding-left: 22px; }
  .medialist th:last-child, .medialist td:last-child { padding-right: 22px; }
  /* Sortable headers: the whole label is the button; the arrow slot is always
     there (fixed width) so switching the active column doesn't shift labels. */
  .sorth {
    font: inherit; letter-spacing: inherit; text-transform: inherit; color: inherit;
    background: none; border: none; padding: 0; margin: 0; cursor: pointer; min-height: 24px;
    display: inline-flex; align-items: center; gap: 3px; white-space: nowrap;
  }
  .sorth:hover, .sorth.on { color: var(--ink); }
  .sorth:disabled { color: inherit; cursor: default; }
  .sorth .arrow { display: inline-block; width: 8px; text-align: center; }
  .medialist tbody tr { cursor: pointer; border-bottom: 1px solid var(--rule); }
  .medialist tbody tr:hover { background: var(--surface); }
  .medialist tbody tr.sel { background: var(--surface); box-shadow: inset 2px 0 0 var(--invert); }
  /* N·G steps back by its picture and a struck-out name; fading the whole row took
     its text down to 2:1. */
  .medialist tbody tr.ng .c-thumb img, .medialist tbody tr.ng .lthumbph { opacity: 0.45; }
  .medialist tbody tr.ng .lname { color: var(--quiet); text-decoration: line-through; }
  .medialist td { padding: 7px; vertical-align: middle; white-space: nowrap; color: var(--quiet); }
  /* max-width:0 + width:100% lets the name column absorb the slack and ellipsize,
     so the date columns stay on screen at 1400px instead of being cut off. */
  .medialist td.c-name { color: var(--ink); font-size: 11.5px; max-width: 0; width: 100%; }
  .lname { display: block; overflow: hidden; text-overflow: ellipsis; }
  .lsub { display: flex; flex-wrap: wrap; column-gap: 10px; margin-top: 3px; font-size: 10.5px; color: var(--quiet); }
  /* The design has no checkbox column — a column of its own pushed the thumbnails
     27px right of the 22px line the title and toolbar sit on. The box rides on the
     thumbnail's top-left corner instead (as on a grid card) and shows on hover, when
     checked, or while anything is picked, so multi-select stays one click away. */
  .c-thumb { width: 110px; position: relative; }
  /* The input is the 24px target, the box in it is drawn like a card's. */
  .medialist td.c-thumb .lpick {
    position: absolute; top: 8px; left: 23px; z-index: 1; margin: 0; opacity: 0;
    appearance: none; -webkit-appearance: none; width: 24px; height: 24px; cursor: pointer;
    display: flex; align-items: center; justify-content: center; background: none; border: none;
  }
  .lpick::before {
    content: ''; width: 18px; height: 18px; box-sizing: border-box; border: 1px solid rgba(243, 242, 238, 0.5);
    background: rgba(10, 10, 12, 0.7); font: 700 11px/16px var(--ak-mono); text-align: center;
  }
  .lpick:checked::before { content: '✓'; background: var(--invert); color: var(--invert-ink); border-color: var(--invert); }
  .medialist tr:hover .lpick, .medialist .lpick:checked, .medialist .lpick:focus-visible, .medialist.picking .lpick { opacity: 1; }
  .medialist td.c-thumb img, .medialist td.c-thumb .lthumbph {
    width: 110px; height: 62px; object-fit: cover; display: block; background: var(--surface-2);
  }
  .lthumbph.audio { background: repeating-linear-gradient(90deg, var(--rule-hi) 0 2px, transparent 2px 4px); }

  .msg { padding: 40px 22px; display: flex; flex-direction: column; gap: 8px; }
  .readypanel { align-items: flex-start; max-width: 580px; gap: 12px; }
  .readypanel .checklist { list-style: none; margin: 2px 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
  .readyactions { display: flex; gap: 10px; margin-top: 6px; flex-wrap: wrap; align-items: center; }
  .readyactions .ak-btn { text-decoration: none; }
  .loadmore { display: flex; align-items: center; justify-content: center; gap: 14px; padding: 20px 22px; border-top: 1px solid var(--rule); }
  .exportbar { padding: 9px 22px; border-bottom: 1px solid var(--rule); background: var(--surface-2); }
  /* A group stays in one piece when the bar wraps. The rule between two groups hangs in the gap
     on the left of the second one: at the start of a row that is outside the box and clipped, so
     no row begins or ends with a stray rule. The 3px keep the focus outline from being clipped. */
  .bargroups { display: flex; flex-wrap: wrap; gap: 6px 22px; margin: -3px; padding: 3px; overflow: hidden; }
  .bargroup { display: flex; align-items: center; gap: 6px; position: relative; min-height: 24px; }
  .bargroup + .bargroup::before {
    content: ''; position: absolute; left: -12px; top: 4px; bottom: 4px; width: 1px; background: var(--rule-hi);
  }
  .short .barlabel { display: none; }
  .short .expbtn { padding: 5px 8px; }
  .expbtn { font-size: 10px; padding: 5px 10px; text-decoration: none; display: inline-flex; align-items: center; justify-content: center; min-height: 24px; box-sizing: border-box; }
  .expbtn.clear { color: var(--quiet); }
  .expbtn:disabled { opacity: 0.4; cursor: default; }
  /* B11: other exports dim while one runs; the running one stays legible */
  .expbtn[aria-busy='true'] { opacity: 1; cursor: progress; }
  .metacsv:disabled { opacity: 0.4; cursor: default; }
  .metacsv[aria-busy='true'] { opacity: 1; cursor: progress; }
  .barlabel { font-family: var(--ak-mono); font-size: 9px; letter-spacing: 0.1em; text-transform: uppercase; color: var(--quiet); }
  .binsel, .binnew { font-size: 10px; min-height: 24px; box-sizing: border-box; }
  .binnew { padding: 4px 6px; }
  .binsel { padding: 4px 20px 4px 6px; }
  .binnew { width: 110px; }
  .binsel:disabled, .binnew:disabled { opacity: 0.4; }
</style>
