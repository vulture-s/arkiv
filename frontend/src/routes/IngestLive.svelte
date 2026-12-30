<!-- S1b — IngestLive, layout aligned to the Ingest mock (docs/design/redesign-2026
     op-01 progress screen + frontend/src/routes/Ingest.svelte), wired to the real
     /ws/ingest stream. Since S1a brick 3 the protocol carries per-stage events
     ({type:"stage", stage, index, counts}, stage ∈ probe/transcribe/thumbnail/
     frames/vision) on top of per-file start/done/skipped + start/complete.

     Honest deviations from the mock (no backend source → not faked, per evidence
     discipline + plan S1b deviation):
       · GPU tile — PC-only (mini/Mac pipeline has none).
       · THROUGHPUT / per-file ETA — backend emits no timing yet (brick 3 deferred).
       · per-file SIZE — not in the WS events.
       · log warn/error levels — WS carries no structured log level.
     Queue rows only exist once a file starts (the backend names files as it
     reaches them; not-yet-started files are an honest "N queued" count, not faked
     rows). The mock's 5 internal stages map to its 3 user-facing columns:
     PROBE=probe · TRANSCRIBE=transcribe · TAG=vision (thumbnail/frames roll into
     the progress bar). Triggering lives in /ingest-setup (op-01); a compact
     trigger stays here as the empty state for standalone use. -->
<script>
  import { onMount, onDestroy } from 'svelte'
  import { VERSION } from '../lib/version.js'
  import { push } from 'svelte-spa-router'
  import * as api from '../lib/api.js'
  import ArkivLogo from '../lib/ArkivLogo.svelte'
  import PageBar from '../lib/PageBar.svelte'
  import ConfirmDialog from '../lib/ConfirmDialog.svelte'
  import Mono from '../lib/Mono.svelte'
  import Eyebrow from '../lib/Eyebrow.svelte'
  import { resolvedTheme } from '../lib/prefs.js'
  import { t, locale, apiText } from '../lib/i18n.js'
  import { importFailed, rowState } from '../lib/importOutcome.js'

  $: theme = $resolvedTheme
  const BASE = import.meta.env?.VITE_API_URL ?? ''
  // FILE / PROBE / TRANSCRIBE / TAG / PROGRESS — SIZE+ETA dropped (no backend source).
  const cols = '1fr 76px 92px 76px 1.3fr'

  let ws = null
  let conn = 'connecting' // connecting | open | closed
  let path = ''
  let limit = 3
  let total = 0
  let files = {} // index → {filename, status, stage}
  let stageCounts = {} // aggregate per-stage tally from the backend (counts dict)
  let complete = null // {ok, skipped, failed}
  // Set when the server's watchdog stopped the run. Two kinds, and they need
  // different words: 'stall' = no output for the threshold, probably wedged;
  // 'budget' = still talking but past the estimated cap, probably just slow.
  let halted = null // {reason, idle_s, elapsed_s, stall_s, budget_s}; reason ∈ stall | budget | cancelled
  // {message, …} about the whole run, e.g. speech recognition fell back to the CPU.
  let notice = null
  // Is an import running on the server right now? Set by the stream's own events
  // and reconciled against /api/library/busy on every (re)connect — the server
  // sends no snapshot on connect, so a 'complete' that fired while the socket was
  // down never arrived and `busy` stayed true for good (the start button sat on
  // 「匯入中…」 until you left the page).
  let serverRunning = false
  let triggering = false // POST /api/ingest/ws in flight: don't reconcile under it
  let stopAsk = false
  let stopping = false
  let log = [] // [{t, stage, text}]
  let busy = false
  let rebuilding = false
  // Index freshness for the line under 重建索引. null = not loaded / failed —
  // the line is simply absent then; it is a hint, not a gate.
  let embedStatus = null
  let err = ''
  let startedAt = 0 // ms — set when the run's 'start' event arrives (for elapsed)
  let endedAt = 0 // ms — freezes the elapsed clock once the run is over
  let joinedLate = false // true when startedAt was seeded by a mid-run join, not 'start'
  let now = Date.now() // kept fresh by the 1s tick; seeded so countdowns never read 0
  let tick = null
  // edge-state C1 (redesign essay 08) — auto-reconnect with backoff when the ws
  // drops. The ingest runs as a detached server task and writes to the DB per
  // file, so a dropped socket pauses only the live VIEW, not the work; reconnecting
  // rejoins the broadcast. retry>0 means we've seen at least one close.
  let retry = 0
  const MAX_RETRY = 8
  let reconnectAt = 0 // ms timestamp of the next auto attempt (0 = none scheduled)
  let closedByUs = false // set on unmount so we don't reconnect a teardown
  $: reconnectIn = reconnectAt && now ? Math.max(0, Math.ceil((reconnectAt - now) / 1000)) : 0
  $: disconnected = conn === 'closed' && retry > 0 && !closedByUs

  function scheduleReconnect() {
    if (closedByUs || retry >= MAX_RETRY) { reconnectAt = 0; return }
    const delaySec = Math.min(8, 2 ** Math.min(retry, 3)) // 2 → 4 → 8 → 8…
    reconnectAt = Date.now() + delaySec * 1000
  }

  // Canonical pipeline order (matches ingest.py _stage calls). probe→frames run
  // in phase 1 (file ends "done"); vision streams in a phase-2 pass, so a file can
  // receive a vision event after it already read "done" — handled below.
  const STAGES = ['probe', 'transcribe', 'thumbnail', 'frames', 'vision']
  // Mock's 3 user-facing columns → canonical stage index.
  const COLS = [
    { head: 'PROBE', si: 0 },
    { head: 'TRANSCRIBE', si: 1 },
    { head: 'TAG', si: 4 },
  ]
  const stageText = { done: 'OK', running: 'RUN', stopped: 'STOP', queued: '·' }

  const wsUrl = () => {
    // /ws/ingest requires ingest_write; a WebSocket can't send an Authorization
    // header, so carry the token as ?token= when one is set (direct remote
    // deployment). No-op on loopback / behind the dev proxy.
    const base = BASE
      ? BASE.replace(/^http/, 'ws') + '/ws/ingest'
      : `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/ingest`
    return api.appendToken(base)
  }

  // A client that connects mid-run never saw 'start', and the server sends no
  // snapshot on connect. Everything the header shows is seeded there, so a
  // late join (a reload, the auto-reconnect below, a second tab) rendered
  // 0 files / 0% / blank elapsed over a live import — and `remaining` went to
  // 0 because it is total minus the rows we happen to have seen. Every per-file
  // and per-stage event already carries `total`, so adopt it from the first one
  // that arrives instead of adding a protocol round-trip. The 'complete'
  // handler already does this for `halted` — same gap, one field wide.
  function adoptRunHeader(msg) {
    if (!total && msg.total) total = msg.total
    if (!startedAt) {
      // We do not know when the run began, only when we joined. Showing that
      // number as ELAPSED would be a wrong figure where there is currently a
      // blank one, so it is flagged and labelled "+MM:SS (since joined)".
      startedAt = Date.now()
      joinedLate = true
    }
  }

  function pushLog(text, stage = '') {
    const t = new Date().toLocaleTimeString()
    log = [{ t, stage, text }, ...log].slice(0, 60)
  }

  function connect() {
    try {
      ws = new WebSocket(wsUrl())
    } catch (e) {
      conn = 'closed'
      err = String(e)
      return
    }
    ws.onopen = () => { conn = 'open'; retry = 0; reconnectAt = 0; reconcileBusy() }
    ws.onclose = () => { conn = 'closed'; retry += 1; scheduleReconnect() }
    ws.onerror = () => { conn = 'closed' }
    ws.onmessage = (ev) => {
      let msg
      try { msg = JSON.parse(ev.data) } catch { return }
      if (msg.type === 'start' || msg.type === 'file' || msg.type === 'stage') serverRunning = true
      if (msg.notice) notice = msg.notice
      if (msg.type === 'notice') {
        notice = msg
        pushLog(apiText(msg))
      } else if (msg.type === 'start') {
        notice = msg.notice || null
        total = msg.total || 0
        files = {}
        stageCounts = {}
        complete = null
        halted = null
        err = ''
        endedAt = 0
        startedAt = Date.now()
        joinedLate = false
        pushLog(`start · ${total} files`)
      } else if (msg.type === 'file') {
        adoptRunHeader(msg)
        // Preserve any stage already recorded for this file (e.g. a vision event
        // can land after the "done" file event in phase 2 — don't clobber it).
        const prev = files[msg.index] || {}
        files[msg.index] = { ...prev, filename: msg.filename, status: msg.status }
        files = files // trigger reactivity
        pushLog(`[${msg.index}/${msg.total}] ${msg.filename} · ${msg.status}`)
      } else if (msg.type === 'stage') {
        adoptRunHeader(msg)
        // Per-stage event (S1a brick 3): attribute to the in-flight file by index
        // and refresh the aggregate tally the backend keeps for us.
        const prev = files[msg.index] || { filename: msg.filename, status: 'transcribing' }
        files[msg.index] = { ...prev, filename: prev.filename || msg.filename, stage: msg.stage }
        files = files // trigger reactivity
        if (msg.counts) stageCounts = msg.counts
        pushLog(`${msg.filename}`, msg.stage)
      } else if (msg.type === 'halted') {
        halted = msg
        pushLog(msg.reason === 'cancelled' ? $t('HALTED · 已手動停止')
          : msg.reason === 'stall'
          ? $t('HALTED · 已 {idle} 分鐘沒有進度（門檻 {stall} 分）', { idle: Math.round(msg.idle_s / 60), stall: Math.round(msg.stall_s / 60) })
          : $t('HALTED · 已跑 {elapsed} 分，超過上限 {budget} 分', { elapsed: Math.round(msg.elapsed_s / 60), budget: Math.round(msg.budget_s / 60) }))
      } else if (msg.type === 'complete') {
        complete = { ok: msg.ok, skipped: msg.skipped, failed: msg.failed, returncode: msg.returncode, error: msg.error }
        busy = false
        endedAt = Date.now()
        err = '' // e.g. the "already running" refusal from while this run was live
        serverRunning = false
        // A late-joining client never saw the 'halted' event; without this it
        // would read a cut-short run as a finished one.
        if (msg.halted && !halted) halted = { reason: msg.halted }
        pushLog(importFailed(complete, halted) ? `failed · ${msg.error || `exit ${msg.returncode}`}`
          : `complete · ok=${msg.ok} skipped=${msg.skipped} failed=${msg.failed}`)
        loadEmbedStatus()
      }
    }
  }

  async function reconcileBusy() {
    if (triggering) return
    let b
    try { b = await api.libraryBusy() } catch { return } // unknown → leave the view as it is
    if (triggering) return
    const running = !!(b && b.busy && (b.jobs || []).includes('ingest'))
    serverRunning = running
    if (!running && busy) {
      // The run ended while we were not listening. Its tallies are gone with the
      // missed event, so say that instead of inventing numbers.
      busy = false
      endedAt = Date.now()
      if (!complete && !halted) complete = { missed: true }
    }
  }

  async function stopIngest() {
    if (stopping) return
    stopping = true
    try {
      await api.cancelIngest()
      pushLog($t('已要求停止匯入'))
    } catch (e) {
      err = e.message
      // 409 = nothing running: the run ended on its own; re-sync the view.
      reconcileBusy()
    } finally {
      stopping = false
      stopAsk = false
    }
  }

  async function trigger() {
    if (!path.trim()) { err = $t('請填要 ingest 的資料夾路徑'); return }
    err = ''
    busy = true
    triggering = true
    files = {}
    stageCounts = {}
    halted = null
    complete = null
    try {
      // Through the authenticated API layer (adds the Bearer token when set) —
      // /api/ingest/ws requires ingest_write; a raw fetch would 401 on a tokened
      // remote backend.
      await api.ingestWs(path.trim(), Number(limit) || 0)
      serverRunning = true
      pushLog(`triggered ingest: ${path} (limit ${limit})`)
    } catch (e) {
      err = e.message
      busy = false
    } finally {
      triggering = false
    }
    // Refused because one is already running: show that run, not the empty form.
    if (err) reconcileBusy()
  }

  // Rebuild the semantic index — independent of the ingest WS (plain POST,
  // background task on the server). Kept on its own flag so it never collides
  // with the ws ingest's busy/complete lifecycle.
  async function rebuildIndex() {
    err = ''
    rebuilding = true
    try {
      const res = await api.rebuildEmbedIndex()
      pushLog(apiText(res) || $t('重建向量索引：已排入背景'))
    } catch (e) {
      err = e.message
    } finally {
      rebuilding = false
    }
  }

  async function loadEmbedStatus() {
    try {
      embedStatus = await api.getEmbedStatus()
    } catch (e) {
      embedStatus = null
    }
  }

  // Manual "Reconnect now" — also used by the auto-retry tick.
  function reconnectNow() {
    reconnectAt = 0
    if (conn === 'open') return
    connect()
  }

  onMount(() => {
    connect()
    loadEmbedStatus()
    tick = setInterval(() => {
      now = Date.now()
      if (reconnectAt && now >= reconnectAt && conn === 'closed' && !closedByUs) reconnectNow()
    }, 1000)
  })
  onDestroy(() => {
    closedByUs = true
    ws && ws.close()
    tick && clearInterval(tick)
  })

  $: rows = Object.entries(files)
    .map(([i, f]) => ({ index: Number(i), ...f }))
    .sort((a, b) => a.index - b.index)
  $: doneCount = rows.filter((r) => r.status === 'done').length
  $: pct = total ? Math.round((doneCount / total) * 100) : 0
  $: remaining = Math.max(0, total - rows.length)
  $: active = busy || serverRunning || rows.length > 0 || complete
  $: failed = importFailed(complete, halted)
  // Real aggregate metrics from the stage tally (mock's PROBED/TRANSCRIBED/TAGGED).
  $: metrics = [
    ['PROBED', stageCounts.probe || 0],
    ['TRANSCRIBED', stageCounts.transcribe || 0],
    ['TAGGED', stageCounts.vision || 0],
  ]
  $: elapsed = startedAt && now ? (joinedLate ? '+' : '') + fmtDur((endedAt || now) - startedAt) : ''

  function fmtDur(ms) {
    const s = Math.floor(ms / 1000)
    const m = Math.floor(s / 60)
    return `${String(m).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
  }

  // Reached index in the canonical pipeline for a row: -1 (none) up to 4 (vision).
  // A "done" file (phase 1 complete) has cleared probe→frames even if its last
  // event was an earlier stage; vision only lights up once its own event lands.
  function reached(r) {
    let idx = r.stage ? STAGES.indexOf(r.stage) : -1
    if (r.status === 'done' && idx < 3) idx = 3 // probe..frames done in phase 1
    return idx
  }
  // Per-column state for the mock's 3 stage columns (PROBE/TRANSCRIBE/TAG).
  function colState(si, r) {
    if (r.status === 'skipped') return 'queued'
    if (complete && r.status === 'done') return 'done' // run finished → all cleared
    const R = reached(r)
    if (R > si) return 'done'
    if (R === si) return (r.status === 'done' && si < 4) ? 'done' : 'running'
    return 'queued'
  }
  // Per-row progress from real stage progression (probe 20% … vision 100%).
  function rowPct(r) {
    if (r.status === 'skipped') return 100
    if (complete && r.status === 'done') return 100
    const R = reached(r)
    return R < 0 ? 0 : Math.round(((R + 1) / STAGES.length) * 100)
  }
</script>

<div class="artboard" data-theme={theme}>
  <PageBar title={$t('匯入')}>
    <Mono dim style="font-size:11px;">{$t('即時連線')} · <span class:on={conn === 'open'} class:off={conn !== 'open'}>{conn === 'open' ? $t('已連線') : $t('未連線')}</span></Mono>
    <button class="ak-btn" on:click={() => push('/ingest-setup')}>{$t('新的匯入 →')}</button>
  </PageBar>

  {#if disconnected}
    <div class="dbanner">
      <div class="dbtext">
        <div class="dbhead">
          <Eyebrow style="color:var(--ink);">◇ STREAM DISCONNECTED</Eyebrow>
          {#if retry < MAX_RETRY}
            <Mono dim style="font-size:10px;">retry {retry} of {MAX_RETRY}{reconnectIn ? ` · next in 00:${String(reconnectIn).padStart(2, '0')}` : ' · reconnecting…'}</Mono>
          {:else}
            <Mono dim style="font-size:10px;">auto-retry gave up · reconnect manually</Mono>
          {/if}
        </div>
        <Mono dim style="font-size:11px;line-height:1.5;display:block;margin-top:4px;">
          The ingest keeps running on the server and writes each file to the library as it finishes — the dropped socket only pauses this live view. Reconnecting rejoins the stream.
        </Mono>
      </div>
      <button class="ak-btn ak-btn--primary" on:click={reconnectNow}>Reconnect now</button>
    </div>
  {/if}

  <div class="split">
    <!-- LEFT -->
    <div class="left">
      <div class="hero">
        <div class="herohead">
          <Eyebrow>Ingest · live</Eyebrow>
          <Mono dim style="font-size:10.5px;">{#if startedAt}{elapsed} {joinedLate ? $t('（自加入起）') : $t('已經過')}{/if}</Mono>
        </div>

        {#if active}
          <div class="herobig">
            <div class="ak-display bignum">{doneCount}<span class="quiet">/{total || '—'}</span></div>
            <div class="herometa">
              <Mono dim style="font-size:11px;letter-spacing:0.05em;">FILES PROCESSED</Mono>
              <Mono style="font-size:13px;font-weight:500;display:block;margin-top:4px;">{path || '— folder import in progress —'}</Mono>
              <Mono dim style="font-size:10.5px;display:block;margin-top:2px;">
                {#if complete && complete.missed}{$t('已結束 · 結束時連線中斷，結果請到素材庫查看')}
                {:else if failed && complete.ok == null}{$t('匯入失敗')}
                {:else if complete}{failed ? $t('匯入失敗') : 'done'} · ok={complete.ok} skip={complete.skipped} fail={complete.failed}
                {:else}{remaining} queued · {rows.length} seen{/if}
              </Mono>
              {#if serverRunning && !complete && !halted}
                <button class="ak-btn stopbtn" on:click={() => (stopAsk = true)} disabled={stopping}>
                  {stopping ? $t('停止中…') : $t('停止匯入')}
                </button>
              {/if}
            </div>
          </div>
        {:else}
          <!-- empty state: trigger here for standalone use (op-01 is the main path) -->
          <div class="herobig">
            <div class="ak-display bignum quiet">—</div>
            <div class="trigger">
              <input class="ak-input pathinput" placeholder={$t('ingest 資料夾路徑（例 ~/Desktop/Test）')} bind:value={path} disabled={busy} />
              <div class="triggerrow">
                <label class="limitlbl"><Mono dim style="font-size:10px;letter-spacing:0.08em;">{$t('上限')}</Mono>
                <input class="ak-input limitinput" type="number" min="0" bind:value={limit} disabled={busy} title={$t('最多處理幾支（0 = 全部）')} aria-label={$t('最多處理幾支（0 = 全部）')} /></label>
                <button class="ak-btn ak-btn--primary" on:click={trigger} disabled={busy || conn !== 'open'}>{busy ? $t('匯入中…') : $t('開始匯入 →')}</button>
                <button class="ak-btn" on:click={rebuildIndex} disabled={rebuilding || busy} title={$t('重建語意搜尋索引（背景執行）')}>{rebuilding ? $t('排入中…') : $t('重建索引')}</button>
              </div>
              {#if embedStatus && (embedStatus.stale_media || embedStatus.unindexed_media)}
                <!-- Stale = text/tags changed after embedding; search on those clips is
                     out of date until the next ingest or a rebuild. -->
                <Mono style="font-size:11px;color:var(--quiet);margin-top:6px;display:block;">{$t('索引：{stale} 支內容已變更待更新 · {unindexed} 支尚未索引', { stale: embedStatus.stale_media, unindexed: embedStatus.unindexed_media })}</Mono>
              {/if}
            </div>
          </div>
        {/if}
        {#if err}<Mono style="font-size:11px;color:var(--ink);margin-top:8px;display:block;">⚠ {err}</Mono>{/if}
        {#if notice}<Mono style="font-size:11px;color:var(--ink);margin-top:8px;display:block;overflow-wrap:anywhere;">⚠ {$locale && apiText(notice)}</Mono>{/if}

        {#if halted}
          <!-- The run was stopped by the server-side watchdog. This has to be
               loud: the previous behaviour was that a wedged import simply sat
               there, and "still working" looked exactly like "dead". -->
          <div class="haltbox" role="alert">
            <div class="halthead">
              <Mono style="font-size:11px;font-weight:600;">
                {halted.reason === 'cancelled' ? $t('匯入已停止 · 手動停止')
                  : halted.reason === 'stall' ? $t('匯入已停止 · 研判卡住') : $t('匯入已停止 · 超過預估上限')}
              </Mono>
            </div>
            <Mono dim style="font-size:10.5px;line-height:1.65;display:block;">
              {#if halted.reason === 'cancelled'}
                {$t('你停止了這一批，處理中的那支沒有寫入。')}
              {:else if halted.reason === 'stall'}
                {$t('已 {idle} 分鐘沒有任何進度輸出（門檻 {stall} 分鐘），整個處理程序已被停止。', { idle: Math.round((halted.idle_s || 0) / 60), stall: Math.round((halted.stall_s || 0) / 60) })}
                {$t('可能是 ffmpeg 或視覺模型沒有回應 —— 先確認 ollama 還活著再重跑。')}
              {:else}
                {$t('已跑 {elapsed} 分鐘，超過本次的上限 {budget} 分鐘。它當時仍在輸出進度，', { elapsed: Math.round((halted.elapsed_s || 0) / 60), budget: Math.round((halted.budget_s || 0) / 60) })}
                {$t('所以多半只是估值偏低而不是卡住。')}
              {/if}
              <br/><b>{$t('已完成的素材都已寫進素材庫，重跑會從中斷處接續。')}</b>
            </Mono>
          </div>
        {/if}

        {#if failed}
          <div class="haltbox" role="alert">
            <Mono style="font-size:11px;font-weight:600;display:block;">{$t('匯入失敗')}</Mono>
            <Mono dim style="font-size:10.5px;line-height:1.65;display:block;overflow-wrap:anywhere;">
              {complete.error || `exit ${complete.returncode}`}
              <br/>{$t('已完成的素材都在素材庫裡。完整紀錄在素材庫資料夾的 logs/backend.log。')}
            </Mono>
          </div>
        {/if}

        <div class="aggwrap">
          <div class="aggrow"><Mono dim style="font-size:10px;">AGGREGATE</Mono><Mono style="font-size:11px;font-weight:600;color:var(--cyan);">{pct}%</Mono></div>
          <div class="aggbar"><div class="aggfill" style="width:{pct}%;"></div><div class="aggmark" style="left:{pct}%;"></div></div>
          <div class="metrics">
            {#each metrics as [label, value]}
              <div class="metric">
                <Mono dim style="font-size:9.5px;letter-spacing:0.1em;display:block;margin-bottom:3px;">{label}</Mono>
                <span class="metricval">{value}</span><Mono dim style="font-size:10px;margin-left:4px;">/ {total || '—'}</Mono>
              </div>
            {/each}
          </div>
        </div>
      </div>

      <div class="queue">
        <div class="qhead">
          <Eyebrow>Queue {#if total}· {remaining} queued{/if}</Eyebrow>
          {#if startedAt}<Mono dim style="font-size:10.5px;">{rows.length} of {total} started</Mono>{/if}
        </div>
        {#if rows.length === 0}
          <div class="empty"><Mono dim>{$t('等待 ingest 觸發…（填路徑按 Start，或用 New ingest）')}</Mono></div>
        {:else}
          <div class="qrow qheadrow" style="grid-template-columns:{cols};">
            {#each ['FILE', 'PROBE', 'TRANSCRIBE', 'TAG', 'PROGRESS'] as h}<Mono dim style="font-size:9.5px;letter-spacing:0.1em;">{h}</Mono>{/each}
          </div>
          <div class="qrows">
            {#each rows as r (r.index)}
              <div class="qrow" class:done={r.status === 'done'} style="grid-template-columns:{cols};">
                <Mono style="font-size:11.5px;color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{r.filename}</Mono>
                {#each COLS as c}
                  {@const st = r.status === 'skipped' ? 'skipped' : rowState(colState(c.si, r), !!(complete || halted))}
                  <span class="stage {st}">{r.status === 'skipped' ? 'SKIP' : stageText[st]}</span>
                {/each}
                <div class="pbar"><div class="pfill" class:full={rowPct(r) === 100} style="width:{rowPct(r)}%;"></div></div>
              </div>
            {/each}
          </div>
        {/if}
      </div>
    </div>

    <!-- RIGHT: log -->
    <div class="right">
      <div class="loghead">
        <div class="logheadrow"><Eyebrow>Live log · ws stream</Eyebrow><span class="livedot" class:on={conn === 'open'}>● {conn === 'open' ? 'LIVE' : conn.toUpperCase()}</span></div>
        <Mono dim style="font-size:10px;margin-top:4px;">{log.length} events</Mono>
      </div>
      <div class="logbody">
        {#each log as ln}
          <div class="logline">
            <span class="logt">{ln.t}</span>
            <span class="logstage">{ln.stage}</span>
            <span class="logmsg">{ln.text}</span>
          </div>
        {/each}
      </div>
    </div>
  </div>
</div>

<ConfirmDialog
  open={stopAsk}
  danger
  title={$t('停止匯入？')}
  message={$t('會停止目前這一批。已完成的素材會留在素材庫，正在處理的那支不會寫入；之後重跑同一個資料夾會從中斷處接續。')}
  confirmLabel={$t('停止匯入')}
  busy={stopping}
  on:confirm={stopIngest}
  on:cancel={() => (stopAsk = false)}
/>

<style>
  .artboard { width: 100%; max-width: 1920px; height: 100vh; height: 100dvh; background: var(--bg); color: var(--ink); display: flex; flex-direction: column; overflow: hidden; margin: 0 auto; }
  .grow { flex: 1; }
  .quiet { color: var(--quiet); }
  .on { color: var(--cyan); }
  .off { color: var(--quiet); }
  /* edge-state C1 — disconnect banner (B&W + dashed; not the red reserved for
     data-safety failures). ◇ glyph + ink top rule = the redesign's alert motif. */
  .dbanner { flex: 0 0 auto; display: flex; align-items: center; gap: 28px; padding: 14px 40px; border-top: 1px solid var(--ink); border-bottom: 1px dashed var(--rule-hi); background: var(--surface); }
  .dbtext { flex: 1; min-width: 0; }
  .dbhead { display: flex; align-items: baseline; gap: 12px; }
  .split { flex: 1; display: grid; grid-template-columns: 1fr 380px; min-height: 0; overflow: hidden; }
  .left { display: flex; flex-direction: column; min-height: 0; border-right: 1px solid var(--rule); }
  .hero { padding: 32px 40px 28px; border-bottom: 1px solid var(--rule); }
  .herohead { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 14px; }
  .herobig { display: flex; align-items: baseline; gap: 18px; }
  .bignum { font-size: 80px; letter-spacing: -0.04em; line-height: 1; color: var(--ink); }
  /* idle placeholder: .bignum came after .quiet at equal weight and painted the
     80px dash full ink — it looked like a broken widget */
  .bignum.quiet { color: var(--quiet-2); }
  .herometa { flex: 1; }
  .trigger { flex: 1; display: flex; flex-direction: column; gap: 8px; align-self: center; }
  .pathinput { font-size: 12px; }
  .triggerrow { display: flex; gap: 8px; align-items: center; }
  .limitinput { width: 70px; font-size: 12px; }
  .limitlbl { display: inline-flex; align-items: center; gap: 6px; }
  /* a halt is an alert, not progress: square, ink rule on top (was the app's only
     rounded box, tinted cyan) */
  .haltbox { margin-top: 10px; padding: 10px 12px; border-top: 1px solid var(--ink); background: var(--surface); }
  .halthead { margin-bottom: 4px; }
  .aggwrap { margin-top: 22px; }
  .aggrow { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 6px; }
  .aggbar { height: 4px; background: var(--surface-3); position: relative; }
  .aggfill { position: absolute; left: 0; top: 0; bottom: 0; background: var(--cyan); transition: width 0.2s; }
  .aggmark { position: absolute; top: -2px; width: 1px; height: 8px; background: var(--cyan); }
  .metrics { display: flex; gap: 32px; margin-top: 14px; }
  .metricval { font-family: var(--ak-mono); font-size: 18px; font-weight: 600; color: var(--ink); }
  .queue { flex: 1; padding: 14px 40px 20px; overflow: hidden; display: flex; flex-direction: column; }
  .qhead { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 12px; }
  .empty { padding: 30px 0; }
  .qrow { display: grid; gap: 14px; align-items: center; padding: 7px 0; border-bottom: 1px solid var(--rule); }
  .qrow.qheadrow { align-items: baseline; padding: 6px 0 8px; }
  .qrow.done { opacity: 0.55; }
  .qrows { flex: 1; overflow: auto; }
  .stage { font-family: var(--ak-mono); font-size: 10.5px; letter-spacing: 0.08em; padding: 2px 6px; width: fit-content; text-align: center; line-height: 1.1; color: var(--quiet); font-weight: 400; border: 1px solid var(--rule); }
  .stage.done { color: var(--ink); font-weight: 600; border-color: var(--ink); }
  .stage.running { color: var(--cyan); font-weight: 700; border-color: var(--cyan); }
  .stage.stopped { color: var(--ink); border-style: dashed; border-color: var(--ink); }
  .stage.skipped { color: var(--quiet); border-style: dashed; }
  .pbar { position: relative; height: 3px; background: var(--surface-3); }
  .pfill { position: absolute; left: 0; top: 0; bottom: 0; background: var(--cyan); transition: width 0.2s; }
  .pfill.full { background: var(--quiet); }
  .right { display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
  .loghead { padding: 16px 20px 12px; border-bottom: 1px solid var(--rule); }
  .logheadrow { display: flex; justify-content: space-between; align-items: baseline; }
  .livedot { font-family: var(--ak-mono); font-size: 10.5px; letter-spacing: 0.08em; color: var(--quiet); }
  .livedot.on { color: var(--cyan); }
  .logbody { flex: 1; overflow: auto; padding: 14px 20px; display: flex; flex-direction: column; gap: 7px; }
  .logline { display: flex; gap: 8px; font-family: var(--ak-mono); font-size: 10.5px; line-height: 1.35; }
  .logt { color: var(--quiet); flex: 0 0 64px; }
  .logstage { color: var(--quiet); flex: 0 0 64px; text-transform: uppercase; letter-spacing: 0.05em; }
  .logmsg { color: var(--ink-2); flex: 1; word-break: break-word; }
  .stopbtn { margin-top: 8px; }
</style>
