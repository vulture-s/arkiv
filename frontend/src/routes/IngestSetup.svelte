<!-- S1b — Ingest setup dialog, built to the redesign SSOT
     (docs/design/redesign-2026 op-01 · "B1 · Ingest setup dialog").
     Wired to the S1a backend: /api/ingest/scan → MANIFEST panel, and
     /api/ingest/ws with the engine options surfaced in S1a brick 1.

     Honest scope (per the design↔build reconcile): the offload half of op-01
     (COPY/MOVE/LINK · destination · on-conflict) and the model/language/tag-pool
     pickers + time estimates have NO backend yet (plan S1a brick 4) — they are
     shown as disabled "picker pending" rows, never faked. Everything enabled here
     is fully wired to a real endpoint. -->
<script>
  import { onMount } from 'svelte'
  import { VERSION } from '../lib/version.js'
  import { push } from 'svelte-spa-router'
  import * as api from '../lib/api.js'
  import ArkivLogo from '../lib/ArkivLogo.svelte'
  import PageBar from '../lib/PageBar.svelte'
  import Mono from '../lib/Mono.svelte'
  import Eyebrow from '../lib/Eyebrow.svelte'
  import { resolvedTheme } from '../lib/prefs.js'
  import { pickFolder, canPickFolder } from '../lib/pickFolder.js'
  import { pushToast } from '../lib/toast.js'
  import { t } from '../lib/i18n.js'
  import { presetName } from '../lib/whisperPresets.js'

  let path = ''
  let limit = 0
  // engine flags surfaced by S1a brick 1
  let opts = { skip_vision: false, refresh: false, recursive: false, skip_failed: false, no_embed: false, catch_up: true }
  let maxFailures = 0
  // brick 4 — real transcription pickers, options from /api/ingest/engines.
  // '' = use the backend default (no flag sent), so unchanged callers stay default.
  let engines = null
  // Source shortcuts: [{label, path}]. The browser build has no folder picker
  // (canPickFolder() needs window.__TAURI__), so without these the only way to
  // reach a long NAS path on the web UI is to retype it every single time.
  let presets = []
  let presetNote = ''
  let whisperGuard = '' // '' = default preset; else mode int as string
  let language = ''     // '' = library default (zh unless set); else whisper code
  // brick 4b — vision model picker. Unlike the per-run whisper preset above,
  // vision.model is a persisted library default (ingest reads settings.vision_model()
  // fresh each run), so selecting here writes the setting, matching SettingsLive.
  let visionModel = ''
  let visionNote = ''

  let manifest = null      // {video,audio,unsupported,total_size_mb}
  let total = 0, fresh = 0
  // From /api/ingest/scan: {seconds, budget_s, stall_s, probed, of}.
  // `seconds` is advisory — nothing is killed on it. What actually bounds
  // the run is budget_s plus a stall watchdog the UI cannot see.
  let estimate = null
  // {clips, seconds, budget_s}: clips earlier imports left without picture descriptions.
  // This import describes them first; budget_s is then the limit of the whole run.
  let owed = null
  let scanning = false, starting = false, err = '', notice = ''
  let scanNo = 0 // only the last scan started may write its result

  $: catchUp = owed?.clips && opts.catch_up && !opts.skip_vision ? owed : null
  // Nothing new in the folder: the run only completes earlier clips, so no size to show.
  $: onlyCatchUp = !!catchUp && !fresh && !opts.refresh
  $: gb = manifest ? (manifest.total_size_mb / 1024).toFixed(1) : null
  $: hhmm = (s) => {
    if (!s || s < 60) return $t('{n} 秒', { n: Math.max(1, Math.round(s || 0)) })
    const m = Math.round(s / 60)
    return m < 60 ? $t('{m} 分鐘', { m }) : $t('{h} 小時 {m} 分鐘', { h: Math.floor(m / 60), m: m % 60 })
  }

  // The header button has read "ESC · CANCEL" since this screen shipped, but the
  // key was never wired. Same fix as Offload's, minus its running-copy guard:
  // nothing here runs long enough to be worth interrupting with a confirm — Scan
  // is a single request, and the actual ingest happens on /ingest-live.
  //
  // No skip-when-focused-in-an-input guard on purpose: that belongs to printable
  // shortcuts (Inspector's onKey), not to Escape, which should close the dialog
  // from inside the path field too.
  function onKey(e) {
    if (e.key !== 'Escape') return
    if (e.metaKey || e.ctrlKey || e.altKey) return
    e.preventDefault()
    push('/')
  }

  // Native folder chooser, same contract as Offload's: desktop shell only, and a
  // cancel leaves the field alone rather than clearing a path someone typed.
  const canBrowse = canPickFolder()
  async function browsePath() {
    try {
      const p = await pickFolder(path)
      if (p) path = p
    } catch (e) {
      pushToast($t('無法開啟資料夾選擇視窗：{name} {error}', { name: e?.name || '', error: e?.message || e }), 'error')
    }
  }

  async function scan() {
    // Same rule as Offload's: a missing required path shouts, because pressing
    // the action with a blank field is the likeliest way to hit it and a line of
    // inline text is easy to miss. `err` stays for operation failures below, so
    // validation and runtime errors do not compete for the same slot.
    if (!path.trim()) {
      pushToast($t('請先填寫來源資料夾的路徑'), 'error')
      return
    }
    const mine = ++scanNo
    err = ''; notice = ''; scanning = true; manifest = null; estimate = null; owed = null
    try {
      const d = await api.scanMedia(path.trim(), opts)
      if (mine !== scanNo) return
      manifest = d.manifest; total = d.total; fresh = d.new; estimate = d.estimate || null; owed = d.catch_up || null
      const sub = d.in_subfolders || 0
      if (sub) notice = $t('子資料夾中另有 {n} 個媒體檔案，不在本次匯入範圍內。若要一併匯入，請開啟「包含子資料夾」。', { n: sub })
      else if (total === 0) notice = $t('此資料夾沒有可匯入的媒體檔案。')
    } catch (e) { if (mine === scanNo) err = e.message } finally { if (mine === scanNo) scanning = false }
  }

  // Both change which files the import takes, so the list and the estimate follow.
  function flip(key) {
    opts[key] = !opts[key]
    if ((key === 'recursive' || key === 'refresh') && (manifest || scanning)) scan()
  }

  async function start() {
    // Same shape as Offload's doRun: collect every unmet prerequisite and name
    // them in one message. "Scan first" and "that folder had nothing in it" are
    // different problems with the same symptom (total === 0), so they get
    // different sentences — manifest is null only before a scan has run.
    const missing = []
    if (!path.trim()) missing.push($t('來源資料夾的路徑'))
    if (manifest === null) missing.push($t('請先按「掃描」讀取來源資料夾'))
    else if (total === 0) missing.push($t('可匯入的媒體檔案（此資料夾掃描結果為 0 個）'))
    if (missing.length) {
      pushToast($t('無法開始匯入，尚缺：{list}', { list: missing.join($t('、')) }), 'error')
      return
    }
    err = ''; starting = true
    try {
      const body = { ...opts }
      if (maxFailures > 0) body.max_failures = Number(maxFailures)
      if (whisperGuard !== '') body.whisper_guard = Number(whisperGuard)
      if (language !== '') body.language = language
      await api.ingestWs(path.trim(), Number(limit) || 0, body)
      // hand off to the live progress route (the WS is already broadcasting)
      push('/ingest-live')
    } catch (e) { err = e.message; starting = false }
  }

  // Persist the chosen vision model as the library default (vision.model), the
  // same setting SettingsLive writes. The next ingest picks it up via
  // settings.vision_model(). No per-run flag exists for vision (by design).
  // Adding the shortcut from here rather than only in Settings: the moment you
  // know a path is worth keeping is right after you typed it, not later in
  // another screen.
  // `ingest.source_presets` is one flat string: entries split on ';', label and
  // path split on the first '|'. Neither character is escaped, and both are legal
  // in a macOS folder name — so a path containing one does not merely lose its
  // own shortcut. This writer re-serialises the WHOLE list from `presets`, and
  // `presets` came back through that same lossy parser, so adding any shortcut
  // rewrites every previously-mangled entry into its mangled form permanently.
  // The settings docstring's promise that "losing one shortcut is recoverable"
  // stops being true at exactly that point. Refuse the unrepresentable path
  // instead, and say which character is the problem.
  const PRESET_UNSAFE = /[;|]/
  async function savePreset() {
    const val = path.trim()
    if (!val) { presetNote = $t('請先填寫路徑'); return }
    if (presets.some((p) => p.path === val)) { presetNote = $t('此路徑已在捷徑中'); return }
    const bad = val.match(PRESET_UNSAFE)
    if (bad) { presetNote = $t('路徑包含「{ch}」，捷徑格式不支援此字元', { ch: bad[0] }); return }
    if (presets.some((p) => PRESET_UNSAFE.test(p.path) || PRESET_UNSAFE.test(p.label))) {
      // Writing now would persist the damage to the existing entries too.
      presetNote = $t('現有捷徑包含「;」或「|」，因此無法新增。請至「設定 → 進階」重設 ingest.source_presets（所有捷徑將一併清除），再重新加入。')
      return
    }
    const label = (val.replace(/\/+$/, '').split('/').pop() || val).slice(0, 24)
    const next = [...presets, { label, path: val }]
    presetNote = $t('儲存中…')
    try {
      await api.putSettings({
        'ingest.source_presets': next.map((p) => `${p.label}|${p.path}`).join('; '),
      })
      presets = next
      presetNote = $t('已加入捷徑「{label}」', { label })
    } catch (e) { presetNote = $t('儲存失敗') }
  }

  async function saveVisionModel() {
    visionNote = $t('儲存中…')
    try { await api.putSettings({ 'vision.model': visionModel }); visionNote = $t('已設為預設模型 ✓') }
    catch (e) { visionNote = $t('儲存失敗') }
  }

  // 2-phase DIT handoff: /offload sends the completed destination here as
  // #/ingest-setup?src=<path> so the user can ingest what they just offloaded.
  onMount(async () => {
    try {
      engines = await api.getIngestEngines()
      // G5③ — pre-fill the dialog from the persisted library defaults so the
      // operator's Settings choices are honored as the starting point here.
      if (engines && engines.default_language) language = engines.default_language
      if (engines && typeof engines.default_recursive === 'boolean' && engines.default_recursive !== opts.recursive) flip('recursive')
      if (engines && engines.vision_model) visionModel = engines.vision_model
      presets = engines?.source_presets ?? []
    } catch (e) { /* picker falls back to default-only */ }
    const h = window.location.hash
    const qi = h.indexOf('?')
    if (qi === -1) return
    const src = new URLSearchParams(h.slice(qi + 1)).get('src')
    // What was just offloaded keeps the card's folders, so take them all.
    if (src) { path = src; opts.recursive = true; scan() }
  })

  $: TOGGLES = [
    ['skip_vision', $t('略過畫面分析'), $t('僅轉錄，不產生 AI 畫面描述')],
    ...(owed?.clips && !opts.skip_vision ? [['catch_up', $t('先補齊先前匯入缺少的畫面描述'),
      $t('{n} 支素材，約需 {time}；完成後才開始匯入新檔案', { n: owed.clips, time: hhmm(owed.seconds) })]] : []),
    ['refresh', $t('重新處理素材庫中已有的檔案'), $t('重新擷取畫面並產生描述，360 素材會重新投影；沿用原有的逐字稿')],
    ['recursive', $t('包含子資料夾'), $t('掃描所有層級的子資料夾')],
    ['skip_failed', $t('容許畫面分析失敗'), $t('少數影格失敗時不中斷（適合整夜執行的匯入）')],
    ['no_embed', $t('不重建索引'), $t('匯入後不自動重建語意搜尋索引')],
  ]
</script>

<svelte:window on:keydown={onKey} />

<div class="artboard" data-theme={$resolvedTheme}>
  <PageBar title={$t('匯入設定')} back={false} />

  <div class="dialog">
    <div class="dhead">
      <Eyebrow>{$t('本次設定')}</Eyebrow>
      <div class="ak-display title">{total ? (onlyCatchUp ? $t('補齊 {n} 支素材的畫面描述', { n: catchUp.clips }) : $t('匯入 {n} 個檔案', { n: opts.refresh ? total : fresh })) : $t('匯入素材')}{gb && !onlyCatchUp ? ` · ${gb} GB` : ''}</div>
      <button class="esc" on:click={() => push('/')}>ESC · {$t('取消')}</button>
    </div>

    <div class="body">
      <!-- LEFT — config -->
      <div class="col">
        <div class="field">
          <Eyebrow>{$t('來源資料夾')}</Eyebrow>
          <div class="srcrow">
            <input class="ak-input" placeholder={$t('/Volumes/CARD  或  ~/footage')} bind:value={path} spellcheck="false" on:keydown={(e)=>e.key==='Enter'&&scan()} />
            {#if canBrowse}
              <button class="seg" on:click={browsePath} disabled={scanning} title={$t('選擇資料夾')} aria-label={$t('選擇資料夾')}>⋯</button>
            {/if}
            <button class="ak-btn" on:click={scan} disabled={scanning}>{scanning ? $t('掃描中…') : $t('掃描')}</button>
          </div>
          <div class="presetrow">
            {#each presets as p (p.path)}
              <button class="seg preset" class:on={path.trim() === p.path}
                      title={p.path} on:click={() => { path = p.path; scan() }}>{p.label}</button>
            {/each}
            <button class="seg preset add" on:click={savePreset}
                    title={$t('將目前路徑儲存為捷徑')}>＋</button>
            {#if presetNote}<Mono dim style="font-size:9.5px;">{presetNote}</Mono>
            {:else if !presets.length}<Mono dim style="font-size:9.5px;">{$t('按 ＋ 可將常用路徑儲存為捷徑')}</Mono>{/if}
          </div>
        </div>

        <div class="field">
          <Eyebrow>{$t('匯入選項')}</Eyebrow>
          {#each TOGGLES as [key, label, hint]}
            <div class="optrow">
              <button class="seg" class:on={opts[key]} aria-pressed={!!opts[key]} on:click={() => flip(key)}>{opts[key] ? $t('開') : $t('關')}</button>
              <div class="optlabel"><span>{label}</span><Mono dim style="font-size:10px;">{hint}</Mono></div>
            </div>
          {/each}
          <div class="optrow">
            <input class="ak-input num" type="number" min="0" bind:value={maxFailures} title={$t('畫面分析失敗上限')} />
            <div class="optlabel"><span>{$t('畫面分析失敗上限')}</span><Mono dim style="font-size:10px;">{$t('可容許的失敗影格數，超過即停止（0 表示任一影格失敗即停止）')}</Mono></div>
          </div>
          <div class="optrow">
            <input class="ak-input num" type="number" min="0" bind:value={limit} title={$t('數量上限')} />
            <div class="optlabel"><span>{$t('數量上限')}</span><Mono dim style="font-size:10px;">{$t('僅處理前 N 個檔案（0 表示全部）')}</Mono></div>
          </div>
        </div>

        <!-- brick 4 — real transcription pickers (options from /api/ingest/engines) -->
        <div class="field">
          <Eyebrow>{$t('轉錄')} · Whisper</Eyebrow>
          <div class="optrow">
            <select class="ak-input sel" bind:value={whisperGuard} title={$t('轉錄品質')}>
              <option value="">{engines ? $t('預設（{name}）', { name: $presetName(engines.whisper_modes.find((m) => m.mode === engines.default_mode)) }) : $t('預設')}</option>
              {#each (engines?.whisper_modes ?? []) as m}
                <option value={String(m.mode)}>{$presetName(m)}</option>
              {/each}
            </select>
            <div class="optlabel"><span>{$t('模型 · 品質')}</span><Mono dim style="font-size:10px;">{$t('數字越大，處理步驟越多')}</Mono></div>
          </div>
          <div class="optrow">
            <select class="ak-input sel" bind:value={language} title={$t('語言')}>
              <option value="">{$t('系統預設（中文 zh）')}</option>
              {#each (engines?.languages ?? []) as l}
                <option value={l.code}>{l.label} · {l.code}</option>
              {/each}
            </select>
            <div class="optlabel"><span>{$t('語言')}</span><Mono dim style="font-size:10px;">{$t('不自動偵測語言。若素材不是中文，請在此選擇對應的語言。')}</Mono></div>
          </div>
        </div>

        <!-- brick 4b — vision model picker (options = installed vision-capable
             Ollama models from /api/ingest/engines). tag-pool / frames pickers
             still have no backend → shown as pending, never faked. -->
        <div class="field">
          <Eyebrow>{$t('畫面描述')} · Ollama</Eyebrow>
          <div class="optrow">
            <select class="ak-input sel" bind:value={visionModel} on:change={saveVisionModel}
                    title={$t('畫面描述模型')}
                    disabled={!engines || !(engines.vision_models?.length)}>
              {#each (engines?.vision_models ?? []) as m}
                <option value={m}>{m}</option>
              {/each}
            </select>
            <div class="optlabel"><span>{$t('模型')}{visionNote ? ` · ${visionNote}` : ''}</span><Mono dim style="font-size:10px;">{$t('選擇後立即儲存為預設值（與「設定 → 畫面描述」為同一項設定）')}{engines && !(engines.vision_models?.length) ? $t(' · 無法連線至 Ollama') : ''}</Mono></div>
          </div>
          <div class="pendrow"><Mono dim>{$t('標籤詞庫 · 擷取影格數')}</Mono><span class="pend">{$t('尚未開放選擇')}</span></div>
        </div>
      </div>

      <!-- RIGHT — manifest -->
      <div class="col manifest">
        <Eyebrow>{$t('檔案清單')}</Eyebrow>
        {#if !manifest}
          <div class="empty"><Mono dim>{scanning ? $t('掃描中…') : $t('填寫路徑並按「掃描」，即可檢視檔案清單')}</Mono></div>
        {:else}
          <div class="mtotal"><Mono>{$t('{n} 個檔案 · {gb} GB', { n: total, gb })}</Mono></div>
          <div class="mrow"><span>{$t('影片')}</span><Mono dim>{manifest.video.count}</Mono><Mono dim>{manifest.video.size_mb} MB</Mono></div>
          <div class="mrow"><span>{$t('聲音')}</span><Mono dim>{manifest.audio.count}</Mono><Mono dim>{manifest.audio.size_mb} MB</Mono></div>
          {#if manifest.unsupported.count}
            <div class="mrow skip"><span>{$t('不支援')}</span><Mono dim>{manifest.unsupported.count}</Mono><Mono dim>{$t('不會匯入')}</Mono></div>
          {/if}
          <div class="estimated">
            <Eyebrow>{$t('預估時間')}</Eyebrow>
            {#if estimate}
              <div class="estrow"><span>{$t('約需')}</span><Mono>{hhmm(estimate.seconds + (catchUp ? catchUp.seconds : 0))}</Mono></div>
              <div class="estrow dim"><span>{$t('時間上限')}</span><Mono dim>{hhmm(catchUp ? catchUp.budget_s : estimate.budget_s)}</Mono></div>
              <Mono dim style="font-size:9.5px;line-height:1.5;display:block;margin-top:4px;">
                {estimate.of === 0 ? $t('主要計入畫面分析的時間（取決於影格數，而非檔案數）。超過上限，或連續 {stall}沒有進度時，匯入會停止並說明原因；已寫入素材庫的素材會保留。', { stall: hhmm(estimate.stall_s) }) : $t('依 {probed}/{of} 支素材的實際長度推算，主要計入畫面分析的時間（取決於影格數，而非檔案數），未計入轉錄時間。超過上限，或連續 {stall}沒有進度時，匯入會停止並說明原因；已寫入素材庫的素材會保留。', { probed: estimate.probed, of: estimate.of, stall: hhmm(estimate.stall_s) })}
              </Mono>
            {:else}
              <span class="pend">{$t('掃描後顯示')}</span>
            {/if}
          </div>
        {/if}
        <div class="noticebox">
          <Mono dim style="font-size:10px;">◇ {$t('提醒')}<br/>{$t('檔案在此電腦上處理，不會上傳。只有 AI 模型設定為使用其他伺服器時，畫面與逐字稿才會傳送到那台伺服器。匯入與過卡都不會刪除來源檔案。')}</Mono>
        </div>
      </div>
    </div>

    <div class="footer">
      {#if err}<Mono style="font-size:11px;color:var(--ink);">⚠ {err}</Mono>{:else if notice}<Mono dim style="font-size:11px;">{notice}</Mono>{/if}
      <div class="grow"></div>
      <button class="ak-btn" on:click={() => push('/')}>{$t('取消')}</button>
      <!-- Disabled only while a start is actually in flight; every other refusal
           is a toast naming what is missing, same as Offload's Run. -->
      <button class="ak-btn ak-btn--primary" on:click={start} disabled={starting}
              title={total > 0 ? $t('開始匯入 {n} 個檔案', { n: total }) : $t('開始匯入')}>{starting ? $t('啟動中…') : $t('開始匯入 →')}</button>
    </div>
  </div>
</div>

<style>
  .artboard { width: 100%; max-width: 1920px; height: var(--win-h); background: var(--bg); color: var(--ink); display: grid; grid-template-rows: 52px 1fr; overflow: hidden; margin: 0 auto; }
  .grow { flex: 1; }

  /* Fit the window (was a fixed 1080px: the file list and the action row were clipped). */
  .dialog { margin: 40px auto; width: min(1080px, calc(var(--win-w) - 32px)); border: 1px solid var(--rule-hi); background: var(--surface); display: grid; grid-template-rows: auto 1fr auto; min-height: 0; max-height: calc(var(--win-h) - 132px); }
  .dhead { display: flex; align-items: baseline; gap: 20px; padding: 22px 28px; border-bottom: 1px solid var(--rule); }
  .title { font-size: 28px; letter-spacing: -0.03em; line-height: 1; }
  .esc { margin-left: auto; font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--quiet); background: none; border: none; cursor: pointer; min-height: 24px; }
  .esc:hover { color: var(--ink); }

  .body { display: grid; grid-template-columns: 1fr 320px; min-height: 0; overflow: auto; }
  .col { padding: 24px 28px; display: flex; flex-direction: column; gap: 22px; }
  .manifest { border-left: 1px solid var(--rule); gap: 12px; }

  .field { display: flex; flex-direction: column; gap: 10px; }
  .srcrow { display: flex; gap: 10px; align-items: flex-end; }
  /* same column as the 46px ON/OFF toggles above, so every option label starts
     on one line (was 80px: the last two labels sat 34px right of the rest) */
  .num { width: 46px; flex: 0 0 46px; text-align: center; }
  /* No `background` here on purpose: a class beats the bare `select` rule in
     app.css, so re-declaring `transparent` would put the grey-white default
     popup back. Colour comes from that global rule. */
  .sel { flex: 0 0 196px; width: 196px; }

  .optrow { display: flex; align-items: center; gap: 14px; }
  .presetrow { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; margin-top: 5px; }
  .preset { font-size: 10px; padding: 2px 8px; }
  .preset.add { font-weight: 600; }
  .optlabel { display: flex; flex-direction: column; gap: 1px; font-size: 12px; }
  .seg { font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.08em; width: 46px; flex: 0 0 46px; padding: 5px 0; min-height: 24px; border: 1px solid var(--rule-hi); background: transparent; color: var(--quiet); cursor: pointer; }
  .seg.on { background: var(--invert); color: var(--invert-ink); border-color: var(--invert); font-weight: 700; }

  .pendrow { display: flex; align-items: baseline; justify-content: space-between; }
  .pend { font-family: var(--ak-mono); font-size: 9.5px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--quiet-2); border: 1px dashed var(--rule-hi); padding: 1px 6px; }

  .empty { padding: 24px 0; }
  .mtotal { padding-bottom: 8px; border-bottom: 1px solid var(--rule); margin-bottom: 4px; }
  .mrow { display: grid; grid-template-columns: 1fr auto auto; gap: 14px; padding: 5px 0; font-size: 12px; align-items: baseline; }
  .mrow.skip { color: var(--quiet); }
  .estrow { display: flex; justify-content: space-between; align-items: baseline;
            gap: 8px; font-size: 11px; margin-top: 2px; }
  .estrow.dim { color: var(--quiet); }
  .estimated { margin-top: 10px; }
  .noticebox { margin-top: auto; border: 1px dashed var(--rule-hi); padding: 12px; line-height: 1.5; }

  .footer { display: flex; align-items: center; gap: 12px; padding: 16px 28px; border-top: 1px solid var(--rule); }
</style>
