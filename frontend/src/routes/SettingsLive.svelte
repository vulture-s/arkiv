<!-- Settings, ported to a live route (was mock-only Settings.svelte → /_design/settings).
     Honest scope — only what's genuinely backed is interactive:
       · Appearance · Theme — REAL: writes the prefs store (localStorage), re-themes
         the whole product live (app.css ships dark + light token sets).
       · UI scale / Type density — shown DISABLED: the app is px-based on a fixed
         1400×900 artboard, so a root font-size / density class has no effect.
         Faking a working control would violate the evidence discipline.
       · Engine (transcription / vision / export) — read-only current behaviour;
         model/format pickers have no API yet (plan brick 4), marked pending.
       · System — REAL: version + backend reachability + library totals + disk,
         from /api/stats. -->
<script>
  import { onMount, onDestroy } from 'svelte'
  import { push } from 'svelte-spa-router'
  import * as api from '../lib/api.js'
  import { vocabLoadState } from '../lib/vocabLoad.js'
  import { needsIngestHint, healthLabel, addedMessage, addErrorMessage } from '../lib/projectsFirstRun.js'
  import Mono from '../lib/Mono.svelte'
  import ConfirmDialog from '../lib/ConfirmDialog.svelte'
  import Eyebrow from '../lib/Eyebrow.svelte'
  import { themePref, resolvedTheme, uiScale, SCALE_MIN, SCALE_MAX } from '../lib/prefs.js'
  import { localePref, t, apiText, apiErrorText } from '../lib/i18n.js'

  import { VERSION } from '../lib/version.js'
  import { describeTier, readLicenceFile, rejectReason } from '../lib/licenceView.js'
  import { fetchSidecar } from '../lib/sidecar.js'
  import { updateState, loadUpdateState, setUpdateCheck, describeUpdate, RELEASES_PAGE } from '../lib/updateCheck.js'
  // G5 step ①: nav expanded to the design's tab set. Real-backed tabs are
  // interactive; tabs without backend (vision/export) show honest pending rows.
  let section = 'general'
  $: nav = [
    ['general', 'General'],
    ['ingest', $t('Ingest · 匯入')],
    ['transcription', 'Transcription'],
    ['vision', 'Vision tagging'],
    ['export', 'Export defaults'],
    ['storage', 'Storage · proxy'],
    ['projects', 'Projects'],
    ['advanced', 'Advanced'],
    ['system', 'System · about'],
  ]
  const themeOpts = [['dark', 'Dark'], ['light', 'Light'], ['system', 'System']]
  // Language names are shown in their own language; the sample is a real Chinese mishearing.
  const LANG_FALLBACK = [{ code: 'zh', label: '中文' }, { code: 'en', label: 'English' }] // i18n-ignore language names
  const DEFAULT_LANG_LABEL = '中文 zh' // i18n-ignore language name
  const SAMPLE_FROM = '富田' // i18n-ignore sample data: a Chinese mishearing of Furutech
  // Language names stay in their own language (a user who can't read the current UI still finds theirs).
  const localeOpts = [['system', null], ['zh-TW', '繁體中文'], ['en', 'English']] // i18n-ignore

  // Transcription engines (brick 4, PR #77) — real whisper quality presets +
  // forced-language set. We display the available options + current default; the
  // per-ingest picker lives in IngestSetup. Persisting a库-wide default = step ②.
  let engines = null // {whisper_modes:[{mode,name}], default_mode, languages:[{code,label}]}
  async function loadEngines() {
    try { engines = await api.getIngestEngines() } catch { engines = null }
  }

  // G5②③ — persisted settings (default ← global ← project). These are REAL:
  // vision.model / vision.num_ctx are read by the ingest run (vision.py /
  // ingest.py warm-up); export.default_dir is the fallback dest for the
  // server-write CSV export. We only expose controls that are genuinely consumed.
  let settingsList = []     // describe() output
  let settingsBusy = false
  let settingsMsg = ''
  let visModel = '', visBaseUrl = '', visNumCtx = 16384, expDir = '', subMaxCjk = 14  // local edit buffers
  // ingest.extra_roots — stored as one ';'-separated string, edited one per line.
  let extraRoots = ''
  // watch.roots (Phase 11.4) — same storage shape; read by watch.py --from-settings.
  let watchRoots = ''
  function settingMeta(key) { return settingsList.find((s) => s.key === key) || null }
  async function loadSettings() {
    try { settingsList = (await api.getSettings()).settings || [] } catch { settingsList = [] }
    const vm = settingMeta('vision.model'); if (vm) visModel = vm.value
    const vc = settingMeta('vision.num_ctx'); if (vc) visNumCtx = vc.value
    const vb = settingMeta('vision.base_url'); if (vb) visBaseUrl = vb.value || ''
    const ed = settingMeta('export.default_dir'); if (ed) expDir = ed.value
    const sm = settingMeta('export.subtitle_max_cjk'); if (sm) subMaxCjk = sm.value
    const er = settingMeta('ingest.extra_roots')
    if (er) extraRoots = String(er.value || '').split(/[;\n]/).map((x) => x.trim()).filter(Boolean).join('\n')
    const wr = settingMeta('watch.roots')
    if (wr) watchRoots = String(wr.value || '').split(/[;\n]/).map((x) => x.trim()).filter(Boolean).join('\n')
  }
  async function saveSetting(values) {
    settingsBusy = true; settingsMsg = ''
    try { await api.putSettings(values); await loadSettings(); settingsMsg = $t('已儲存 ✓') }
    catch (e) { settingsMsg = $t('儲存失敗：{msg}', { msg: apiErrorText(e) }) }
    finally { settingsBusy = false }
  }
  async function resetSettingKey(key) {
    settingsBusy = true; settingsMsg = ''
    try { await api.resetSetting(key); await loadSettings(); settingsMsg = $t('已重設為預設 ✓') }
    catch (e) { settingsMsg = $t('重設失敗：{msg}', { msg: apiErrorText(e) }) }
    finally { settingsBusy = false }
  }

  // Project registry — full CRUD (projects_read/write, token-free on loopback).
  let projects = [] // [{name, path, added_at, last_indexed_at, tags, source}]
  let projHealth = {} // name -> status string ("ok" | …)
  let projMsg = ''
  // Failure lines read like success lines (both dim) — flagged so they get ⚠ + ink.
  let projErr = false
  $: if (!projMsg) projErr = false
  // Settings → Projects → 授權: the buyer's way to install the licence file they
  // were sent, instead of copying it by hand into a hidden folder.
  let entitlement = null
  let licMsg = ''
  let licBusy = false
  let licInput
  async function loadEntitlement() {
    entitlement = await fetchSidecar(api.getEntitlements)
  }
  async function importLicence(ev) {
    const file = ev.currentTarget.files?.[0]
    ev.currentTarget.value = '' // picking the same file again must re-fire change
    if (!file || licBusy) return
    licBusy = true; licMsg = ''
    try {
      entitlement = await api.installLicence(await readLicenceFile(file))
      licMsg = $t('已安裝：{detail}', { detail: describeTier(entitlement).detail })
    } catch (e) { licMsg = $t('沒有安裝：{reason}（原本的授權不受影響）', { reason: rejectReason(e) }) }
    finally { licBusy = false }
  }
  let projBusy = false
  let newName = '', newPath = '', newTags = ''
  // First-run: an empty open library → point at + INGEST, not at this form.
  // sample status lets us discount the auto-seeded demo clips (see projectsFirstRun.js).
  let sample = null
  async function loadSampleStatus() {
    try { sample = await api.sampleStatus() } catch { sample = null }
  }
  $: showIngestHint = needsIngestHint(stats, sample)
  async function loadProjects() {
    try { projects = (await api.getProjects()).projects || [] } catch { projects = [] }
    try {
      const h = await api.getProjectsHealth()
      projHealth = Object.fromEntries((h.projects || []).map((p) => [p.name, p.status]))
    } catch { projHealth = {} }
  }
  async function addProj() {
    if (projBusy) return
    const name = newName.trim(), path = newPath.trim()
    if (!name || !path) { projMsg = $t('名稱與路徑都要填'); return }
    projBusy = true; projMsg = ''
    try {
      await api.addProject({ name, path, tags: newTags.split(',').map((t) => t.trim()).filter(Boolean) })
      newName = ''; newPath = ''; newTags = ''
      await loadProjects()
      projMsg = addedMessage(name, projHealth[name])
    } catch (e) { projMsg = addErrorMessage(e, name); projErr = true }
    finally { projBusy = false }
  }
  async function delProj(name) {
    if (projBusy) return
    projBusy = true; projMsg = ''
    // Refresh stats too: the 「目前開啟」 line reads stats.project_registered_name,
    // which goes stale (no 未登記 badge) when the open library is the one removed.
    try { await api.deleteProject(name); await loadProjects(); api.getStats().then((st) => { stats = st }).catch(() => {}); projMsg = $t('已移除 {name}', { name }) }
    catch (e) { projMsg = $t('失敗: {msg}', { msg: e.message }); projErr = true } finally { projBusy = false }
  }
  async function syncProj() {
    if (projBusy) return
    projBusy = true; projMsg = ''
    try { await api.syncProjects(); await loadProjects(); projMsg = $t('已同步索引時間') }
    catch (e) { projMsg = $t('失敗: {msg}', { msg: e.message }); projErr = true } finally { projBusy = false }
  }

  // System panel — real backend state.
  let sys = 'loading' // loading | ok | error
  let stats = null
  async function loadSystem() {
    sys = 'loading'
    try { stats = await api.getStats(); sys = 'ok' } catch { sys = 'error' }
  }

  // Update check — off until the user turns it on; turning it on asks GitHub at once.
  let updBusy = false
  let updMsg = ''
  $: updText = $t && describeUpdate($updateState) // $t: re-word on a language change
  async function switchUpdateCheck(on) {
    updBusy = true; updMsg = ''
    try { await setUpdateCheck(on) } catch (e) { updMsg = $t('失敗: {msg}', { msg: e.message }) } finally { updBusy = false }
  }

  // Editing proxies — status + background build (no completion signal, so we
  // re-poll the status a couple of times after kicking a build off).
  let proxy = null // {total, proxied, size_mb}
  let proxyMsg = ''

  // Report-a-problem: bundle version + health + backend.log tail into a diagnostic
  // the user can copy/download and send. Each fetch degrades independently.
  let diagBusy = false
  let diagMsg = ''
  async function buildDiagnostic() {
    const [v, h] = await Promise.all([api.getVersion().catch(() => null), api.getHealth().catch(() => null)])
    const logs = await api.getLogsTail(200).catch(() => null)
    const checks = Object.entries(h?.checks || {}).map(
      ([k, c]) => `  ${k}: ${c.ok ? 'ok' : 'FAIL'}${c.detail ? '  ' + c.detail : ''}`
    )
    return [
      `arkiv diagnostic — ${new Date().toISOString()}`,
      `frontend ${VERSION}   backend ${v?.version ?? '?'}   ready ${h?.ready ?? '?'}`,
      `library ${stats?.total ?? '?'} media`,
      'checks:',
      ...checks,
      '--- backend.log (last 200) ---',
      logs?.available ? (logs.lines || []).join('\n') : 'no log file available',
    ].join('\n')
  }
  async function copyDiagnostic() {
    diagBusy = true; diagMsg = ''
    try {
      const text = await buildDiagnostic()
      if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(text); diagMsg = 'copied ✓' }
      else { api.downloadText(text, 'arkiv-diagnostic.txt', 'text/plain'); diagMsg = 'downloaded ✓' }
    } catch (e) { diagMsg = 'failed: ' + e.message } finally { diagBusy = false }
  }
  async function downloadDiagnostic() {
    diagBusy = true; diagMsg = ''
    try { api.downloadText(await buildDiagnostic(), 'arkiv-diagnostic.txt', 'text/plain'); diagMsg = 'downloaded ✓' }
    catch (e) { diagMsg = 'failed: ' + e.message } finally { diagBusy = false }
  }
  let proxyBusy = false
  async function loadProxy() {
    try { proxy = await api.getProxyStatus() } catch { proxy = null }
  }
  async function runProxyBuild() {
    if (proxyBusy) return
    proxyBusy = true
    proxyMsg = ''
    try {
      const r = await api.buildProxies()
      proxyMsg = apiText(r) || $t('已排入 {n} 個', { n: r.queued })
      setTimeout(loadProxy, 2000)
      setTimeout(loadProxy, 8000)
    } catch (e) {
      proxyMsg = $t('失敗: {msg}', { msg: e.message })
    } finally {
      proxyBusy = false
    }
  }

  // Analytics breakdowns (real /api/duration-by-lang + /api/size-by-ext)
  let durLang = null // [{lang, total_s, count}]
  let sizeExt = null // [{ext, total_mb, count}]
  async function loadAnalytics() {
    try { durLang = await api.durationByLang() } catch { durLang = null }
    try { sizeExt = await api.sizeByExt() } catch { sizeExt = null }
  }
  // One confirm for the actions here that are costly or hard to undo. They used
  // to run on the first click. `ask` = {title, message, label, danger, run}.
  let ask = null
  let askBusy = false
  async function confirmAsk() {
    if (!ask) return
    askBusy = true
    try { await ask.run() } finally { askBusy = false; ask = null }
  }
  function askClearAll() {
    ask = { title: $t('清除全部快取？'), danger: true, label: $t('全部清除'),
      message: $t('會刪掉所有縮圖與語意搜尋索引：格線會暫時沒有縮圖，語意搜尋要重建索引後才能用。原始檔不受影響。'),
      run: () => runClearCache('all') }
  }
  function askDelProj(name) {
    ask = { title: $t('從清單移除「{name}」？', { name }), danger: false, label: $t('移除'),
      message: $t('只是從素材庫清單拿掉，資料夾與裡面的檔案都不會動，之後可以再加回來。移除後，精選集裡來自這個庫的項目會顯示「未登記」，直到再加回來。'),
      run: () => delProj(name) }
  }
  function askRetranscribeAll() {
    ask = { title: $t('重新轉錄整個素材庫？'), danger: true, label: $t('開始重轉錄'),
      message: $t('會用目前的模型重跑每一支的逐字稿並覆寫現有結果（含手動修正）。開始前會先備份，可以從備份還原。素材多時要跑很久。'),
      run: () => runRetranscribeAll() }
  }

  // Cache management (info + targeted clear)
  let cache = null // {caches:{name:{size_mb,count?}}, total_mb}
  let cacheMsg = ''
  let cacheErr = false
  let cacheBusy = false
  async function loadCache() {
    try { cache = await api.cacheInfo() } catch { cache = null }
  }
  async function runClearCache(target) {
    if (cacheBusy) return
    cacheBusy = true; cacheMsg = ''; cacheErr = false
    try {
      const r = await api.clearCache(target)
      cacheMsg = apiText(r) || $t('已清除 {target}', { target })
      setTimeout(loadCache, 800)
    } catch (e) { cacheMsg = $t('失敗: {msg}', { msg: e.message }); cacheErr = true } finally { cacheBusy = false }
  }

  // Correction dictionary (Phase 9.6) — one per-project dictionary, two paths:
  // pre-rules feed the Whisper hotword list; post-rules batch-rewrite stored
  // transcripts (recorrect). Editor here writes .arkiv/corrections.json.
  let rules = [] // [{from,to,scope,pre,post}]
  let vocabMsg = ''
  let vocabBusy = false
  let preview = null // dry-run result {media_affected,total_hits,rules:[{from,to,scope,hits}]}
  let applyResult = null // {media_updated,total_hits,backup,embed_rebuild_started}
  let backups = []
  let doRebuild = false
  // learned_at (set by POST /api/corrections/learn) is carried through untouched:
  // it orders hotword priority, and a Save from here must not erase it.
  const normRule = (r) => ({ from: r.from || '', to: r.to || '', scope: r.scope || 'global', pre: !!r.pre, post: r.post !== false, ...(r.learned_at ? { learned_at: r.learned_at } : {}) })
  // vocabLoadState: a failed load is NOT an empty dictionary — block Save so the
  // on-screen list can't be PUT over the real one (audit 2026-10-09 K1).
  let vocabCanSave = true
  async function loadVocab() {
    let res = null, loadErr = null
    try { res = await api.getCorrections() } catch (e) { loadErr = e }
    const st = vocabLoadState(res, loadErr)
    rules = st.rules.map(normRule); vocabCanSave = st.canSave
    if (st.msg) vocabMsg = st.msg
    try { backups = (await api.getRecorrectBackups()).backups || [] } catch { backups = [] }
  }
  function addRule() { rules = [...rules, { from: '', to: '', scope: 'global', pre: false, post: true }]; preview = null }
  function removeRule(i) { rules = rules.filter((_, j) => j !== i); preview = null }
  async function saveVocab() {
    if (vocabBusy) return
    if (!vocabCanSave) { vocabMsg = $t('字典尚未成功讀取，暫停儲存 — 重新整理後再試'); return }
    vocabBusy = true; vocabMsg = ''
    try {
      const res = await api.putCorrections(rules.filter((r) => (r.from || '').trim()))
      rules = (res.rules || []).map(normRule)
      vocabMsg = $t('已存 {n} 條規則', { n: res.count })
      preview = null
    } catch (e) { vocabMsg = $t('失敗: {msg}', { msg: e.message }) } finally { vocabBusy = false }
  }
  async function runPreview() {
    if (vocabBusy) return
    vocabBusy = true; vocabMsg = ''; applyResult = null
    try { preview = await api.recorrectPreview() }
    catch (e) { vocabMsg = $t('預覽失敗: {msg}', { msg: e.message }) } finally { vocabBusy = false }
  }
  async function runApply() {
    if (vocabBusy) return
    vocabBusy = true; vocabMsg = ''
    try {
      applyResult = await api.recorrectApply(doRebuild)
      preview = null
      backups = (await api.getRecorrectBackups()).backups || []
      vocabMsg = $t('已套用：更新 {n} 筆、{hits} 處替換', { n: applyResult.media_updated, hits: applyResult.total_hits })
    } catch (e) { vocabMsg = $t('套用失敗: {msg}', { msg: e.message }) } finally { vocabBusy = false }
  }
  // Reverting rewrites transcripts in place, so it confirms — naming the backup it
  // will use, and then passing exactly that name, so what the dialog promised is
  // what runs even if a new backup lands in between. The list also holds the
  // backups a library-wide retranscribe makes, so "the latest" is not always the
  // last vocabulary apply.
  function askRevert() {
    const name = backups[0]
    if (!name || vocabBusy) return
    ask = { title: $t('從備份還原逐字稿？'), danger: true, label: $t('還原'),
      message: $t('會用備份「{name}」覆寫裡面記錄到的每一支逐字稿，之後做的修改（含手動修正）會被蓋掉。', { name }),
      run: () => runRevert(name) }
  }
  async function runRevert(name = null) {
    if (vocabBusy) return
    vocabBusy = true; vocabMsg = ''
    try {
      const r = await api.recorrectRevert(name)
      applyResult = null
      vocabMsg = r.error ? $t('還原失敗: {msg}', { msg: r.error }) : $t('已還原 {n} 筆（{backup}）', { n: r.restored, backup: r.backup })
      backups = (await api.getRecorrectBackups()).backups || []
    } catch (e) { vocabMsg = $t('還原失敗: {msg}', { msg: e.message }) } finally { vocabBusy = false }
  }

  // Batch retranscribe (2a, 9.6d) — heavy upgrade path: re-runs Whisper across
  // the whole project so new hotwords take effect. Poll status while running.
  let retr = null // {total, done, failed, current, running, backup}
  let retrTimer = null
  // Batch retranscribe language — sent EXPLICITLY. The pipeline forces zh when no
  // language is given (transcribe.py coerces None→zh), so "auto-detect" isn't real;
  // the picker makes the language a deliberate choice, default zh.
  let retrLang = 'zh'
  async function pollRetr() {
    try {
      retr = await api.retranscribeAllStatus()
      if (retr && retr.running) retrTimer = setTimeout(pollRetr, 1500)
      else { backups = (await api.getRecorrectBackups()).backups || [] }
    } catch { /* ignore poll error */ }
  }
  async function runRetranscribeAll() {
    if (retr && retr.running) return
    vocabMsg = ''
    try {
      const r = await api.retranscribeAll(true, retrLang || 'zh')
      if (!r.queued) { vocabMsg = apiText(r) || $t('沒有可重轉錄的素材'); return }
      retr = { total: r.queued, done: 0, failed: 0, current: null, running: true, backup: null }
      pollRetr()
    } catch (e) { vocabMsg = e.status === 409 ? $t('批次重轉錄已在進行中') : $t('重轉錄失敗: {msg}', { msg: e.message }) }
  }
  onDestroy(() => { if (retrTimer) clearTimeout(retrTimer) })

  onMount(() => { loadEntitlement(); loadSystem(); loadProxy(); loadAnalytics(); loadCache(); loadVocab(); loadEngines(); loadProjects(); loadSettings(); loadSampleStatus(); loadUpdateState() })

  const shortDate = (s) => (s ? String(s).slice(0, 10) : '—')

  const gb = (n) => (n == null ? '—' : n >= 1000 ? `${(n / 1000).toFixed(1)} TB` : `${Math.round(n)} GB`)
  const mb = (n) => (n == null ? '—' : n >= 1000 ? `${(n / 1000).toFixed(1)} GB` : `${Math.round(n)} MB`)
  const hms = (s) => {
    s = Math.round(s || 0)
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60)
    return h ? `${h}h ${m}m` : `${m}m`
  }
  $: disk = stats?.disk ?? null
  $: cacheRows = cache?.caches ? Object.entries(cache.caches) : []
  // The header advertises ESC · CLOSE; nothing listened for it. Skip while a
  // field has focus so Esc can still cancel an IME composition / clear a box.
  function onWinKey(e) {
    if (e.key !== 'Escape' || e.isComposing) return
    if (ask) return // the open confirm owns Esc
    const tag = (e.target && e.target.tagName) || ''
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(tag)) { e.target.blur(); return }
    push('/')
  }
</script>

<svelte:window on:keydown={onWinKey} />

<ConfirmDialog open={!!ask} title={ask?.title} message={ask?.message || ''} confirmLabel={ask?.label}
  danger={!!ask?.danger} busy={askBusy} on:cancel={() => (ask = null)} on:confirm={confirmAsk} />

<div class="artboard" data-theme={$resolvedTheme}>
  <div class="scrim"></div>
  <div class="modal">
    <div class="mhead">
      <div class="mtitle">
        <Eyebrow style="color:var(--ink-2);">Settings</Eyebrow>
        <div class="ak-display mtitlebig">Preferences</div>
      </div>
      <button class="mclose" on:click={() => push('/')}>ESC · CLOSE</button>
    </div>

    <div class="mbody">
      <nav class="mnav">
        {#each nav as [id, label]}
          <button class="navbtn" class:active={section === id} on:click={() => (section = id)}>{label}</button>
        {/each}
      </nav>

      <div class="form">
        {#if section === 'general'}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">THEME · INTERFACE</Eyebrow>
              <div class="ak-display fstitle">General</div>
              <div class="fsdesc">Theme applies across the whole app and persists. System follows your OS.</div>
            </div>
            <div class="frows">
              <div class="frow">
                <Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Theme</Mono>
                <div class="seg">
                  {#each themeOpts as [id, label], i}
                    {#if i > 0}<div class="segsep"></div>{/if}
                    <button class="segbtn" class:on={$themePref === id} aria-pressed={$themePref === id} on:click={() => themePref.set(id)}>{label}</button>
                  {/each}
                </div>
              </div>
              <div class="frow">
                <Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('語言')}</Mono>
                <div class="seg">
                  {#each localeOpts as [id, label], i}
                    {#if i > 0}<div class="segsep"></div>{/if}
                    <button class="segbtn" class:on={$localePref === id} aria-pressed={$localePref === id} on:click={() => localePref.set(id)}>{label ?? $t('跟隨系統')}</button>
                  {/each}
                </div>
              </div>
              <div class="frow">
                <Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">UI scale</Mono>
                <div class="scalectl">
                  <input class="scalerange" type="range" min={SCALE_MIN} max={SCALE_MAX} step="0.05" bind:value={$uiScale} />
                  <Mono style="font-size:11px;color:var(--ink);min-width:38px;">{Math.round($uiScale * 100)}%</Mono>
                  <button class="ak-btn" on:click={() => uiScale.set(1)} disabled={$uiScale === 1}>{$t('重設')}</button>
                </div>
              </div>
            </div>
          </section>
        {:else if section === 'advanced'}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('EFFECTIVE SETTINGS · 生效設定')}</Eyebrow>
              <div class="ak-display fstitle">Advanced</div>
              <div class="fsdesc">{$t('所有持久化設定的')}<b>{$t('生效值')}</b>{$t('與來源（')}<code>default</code>{$t(' = config 預設／')}<code>global</code>{$t(' = 全庫覆寫）。可從這裡一鍵重設任一覆寫回預設。')}</div>
            </div>
            {#if settingsList.length}
              <div class="settbl">
                <div class="settbl-h"><span>KEY</span><span>VALUE</span><span>SOURCE</span><span></span></div>
                {#each settingsList as s}
                  <div class="settbl-r">
                    <span class="setk" title={s.label}>{s.key}</span>
                    <span class="setv">{s.value === '' ? '—' : s.value}</span>
                    <span class="srctag" class:srcset={s.source !== 'default'}>{s.source}</span>
                    <span>{#if s.source !== 'default'}<button class="vx" title={$t('重設為預設')} aria-label={$t('重設為預設')} on:click={() => resetSettingKey(s.key)} disabled={settingsBusy}>↺</button>{/if}</span>
                  </div>
                {/each}
              </div>
            {/if}
            <div class="fshead" style="margin-top:24px;">
              <Eyebrow style="margin-bottom:4px;">{$t('CORRECTION DICTIONARY · 校正字典')}</Eyebrow>
              <div class="ak-display fstitle" style="font-size:15px;">Correction dictionary</div>
              <div class="fsdesc">{$t('一本 per-project 字典，兩條路徑：')}<b>pre</b>{$t(' 把 ')}<code>to</code>{$t(' 詞餵 Whisper hotword（轉錄前防聽錯）；')}<b>post</b>{$t(' 把 ')}<code>from→to</code>{$t(' 套到已存逐字稿（批次校正，秒級修整庫搜尋召回、不碰音訊）。寫入 ')}<code>.arkiv/corrections.json</code>{$t('。')}</div>
            </div>

            <div class="vrules">
              <div class="vhead"><span>FROM</span><span>TO</span><span>SCOPE</span><span>PRE</span><span>POST</span><span></span></div>
              {#each rules as r, i}
                <div class="crow">
                  <input class="vin" bind:value={r.from} placeholder={SAMPLE_FROM} />
                  <input class="vin" bind:value={r.to} placeholder="Furutech" />
                  <select class="vsel" bind:value={r.scope}>
                    <option value="global">global</option>
                    <option value="word">word</option>
                    <option value="line">line</option>
                  </select>
                  <input class="vcb" type="checkbox" bind:checked={r.pre} title={$t('餵 hotword（轉錄前）')} />
                  <input class="vcb" type="checkbox" bind:checked={r.post} title={$t('套已存逐字稿（轉錄後）')} />
                  <button class="vx" on:click={() => removeRule(i)} title={$t('移除')} aria-label={$t('移除')}>✕</button>
                </div>
              {/each}
              {#if !rules.length}<div class="vempty">{$t('尚無規則 — 點下方「新增規則」。')}</div>{/if}
            </div>

            <div class="vctl">
              <button class="ak-btn" on:click={addRule}>+ {$t('新增規則')}</button>
              <button class="ak-btn" on:click={saveVocab} disabled={vocabBusy || !vocabCanSave}>{$t('儲存字典')}</button>
            </div>

            <div class="vdiv"></div>

            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('BATCH RECORRECT · 批次套用')}</Eyebrow>
              <div class="fsdesc">{$t('把 ')}<b>post</b>{$t(' 規則套到整個專案已存的逐字稿（transcript + 時間軸 segments 同步改）。')}<b>{$t('預覽不寫入')}</b>{$t('；套用前自動備份，可還原。')}</div>
            </div>
            <div class="vctl">
              <button class="ak-btn" on:click={runPreview} disabled={vocabBusy}>{$t('預覽命中')}</button>
              <label class="vchk"><input class="vcb" type="checkbox" bind:checked={doRebuild} /> {$t('套用後重建向量索引')}</label>
              <button class="ak-btn" on:click={runApply} disabled={vocabBusy || !preview || !preview.total_hits}>{$t('套用校正')}</button>
              {#if backups.length}<button class="ak-btn" on:click={askRevert} disabled={vocabBusy}>{$t('還原最近一次')}</button>{/if}
            </div>

            {#if preview}
              <div class="vresult">
                <Mono style="font-size:12px;color:var(--ink);">{$t('預覽：{n} 筆素材 · {hits} 處替換', { n: preview.media_affected, hits: preview.total_hits })}</Mono>
                {#each preview.rules.filter((x) => x.hits) as x}
                  <Mono dim style="font-size:11px;">· {x.from} → {x.to || $t('(刪除)')} [{x.scope}] ×{x.hits}</Mono>
                {/each}
                {#if !preview.total_hits}<Mono dim style="font-size:11px;">{$t('沒有命中（post 關閉、或無 transcript 含這些詞）。先「儲存字典」再預覽。')}</Mono>{/if}
              </div>
            {/if}
            {#if applyResult}
              <div class="vresult">
                <Mono style="font-size:12px;color:var(--ink);">✓ {$t('已套用：更新 {n} 筆 · {hits} 處', { n: applyResult.media_updated, hits: applyResult.total_hits })}{applyResult.embed_rebuild_started ? ' · ' + $t('向量索引重建中') : ''}</Mono>
                {#if applyResult.backup}<Mono dim style="font-size:11px;">{$t('備份 {name} — 可還原', { name: applyResult.backup })}</Mono>{/if}
              </div>
            {/if}
            {#if vocabMsg}<div class="vmsg"><Mono dim style="font-size:11px;">{vocabMsg}</Mono></div>{/if}

            <div class="vdiv"></div>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('BATCH RETRANSCRIBE · 批次重轉錄（2a · 升級）')}</Eyebrow>
              <div class="fsdesc">{$t('重跑整庫 Whisper，讓新加的 hotword 生效——')}<b>{$t('慢、耗資源')}</b>{$t('，只在某詞被聽成完全不同的東西、批次校正救不回時才用。重轉前自動備份，可還原。')}</div>
            </div>
            <div class="vctl">
              <select class="ak-input" bind:value={retrLang} disabled={retr && retr.running} title={$t('批次重轉錄語言（強制指定，非自動偵測）')} style="max-width:170px;">
                {#each (engines?.languages ?? LANG_FALLBACK) as l}
                  <option value={l.code}>{l.label} · {l.code}</option>
                {/each}
              </select>
              <button class="ak-btn" on:click={askRetranscribeAll} disabled={retr && retr.running}>{retr && retr.running ? $t('重轉錄中…') : $t('批次重轉錄')}</button>
              {#if retr}
                <Mono dim style="font-size:11px;">{$t('{done}/{total} 完成', { done: retr.done, total: retr.total })}{retr.failed ? ' · ' + $t('{n} 失敗', { n: retr.failed }) : ''}{retr.running ? '…' : ' · ' + $t('完成')}</Mono>
              {/if}
            </div>
          </section>
        {:else if section === 'ingest'}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">INGEST · ALLOWED FOLDERS</Eyebrow>
              <div class="ak-display fstitle">{$t('額外允許的資料夾')}</div>
              <div class="fsdesc">{$t('arkiv 預設只讀這個庫的資料夾、Desktop、Documents、Movies／Videos、Pictures，以及已連上的網路磁碟（Mac 的 /Volumes、Windows 對應的網路磁碟機如 Z:）。NAS 上的資料夾如果是 ')}<code>{$t('\\\\伺服器\\分享\\…')}</code>{$t(' 這種網路路徑，加在這裡就能匯入。')}<strong>{$t('真實生效')}</strong>{$t('：匯入前的路徑檢查會讀這裡（整顆本機磁碟如 C:\\ 不能加）。')}</div>
            </div>
            <div class="frows">
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('額外允許的資料夾 · 一行一個')}</Mono>
                <div class="setctl">
                  <textarea class="ak-input" rows="4" bind:value={extraRoots} spellcheck="false"
                            placeholder={'\\\\NAS\\home\\Photos\nD:\\Footage'}></textarea>
                  {#if settingMeta('ingest.extra_roots')}<span class="srctag">{settingMeta('ingest.extra_roots').source}</span>{/if}
                </div>
              </div>
              <div class="frow"><span></span>
                <div class="setctl">
                  <button class="ak-btn" on:click={() => saveSetting({ 'ingest.extra_roots': extraRoots.split('\n').map((x) => x.trim()).filter(Boolean).join('; ') })} disabled={settingsBusy}>{$t('儲存')}</button>
                  <button class="ak-btn" on:click={() => resetSettingKey('ingest.extra_roots')} disabled={settingsBusy}>{$t('重設')}</button>
                  {#if settingsMsg}<span class="setmsg">{settingsMsg}</span>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('自動監看的資料夾／記憶卡 · 一行一個')}</Mono>
                <div class="setctl">
                  <textarea class="ak-input" rows="3" bind:value={watchRoots} spellcheck="false"
                            placeholder={'~/Movies/inbox\n/Volumes/SDCARD*'}></textarea>
                  {#if settingMeta('watch.roots')}<span class="srctag">{settingMeta('watch.roots').source}</span>{/if}
                </div>
              </div>
              <div class="frow"><span></span>
                <div class="setctl">
                  <button class="ak-btn" on:click={() => saveSetting({ 'watch.roots': watchRoots.split('\n').map((x) => x.trim()).filter(Boolean).join('; ') })} disabled={settingsBusy}>{$t('儲存')}</button>
                  <button class="ak-btn" on:click={() => resetSettingKey('watch.roots')} disabled={settingsBusy}>{$t('重設')}</button>
                  <span class="setmsg">{$t('放進這些資料夾或插入符合名稱的記憶卡就會自動匯入。最後一段可用 *。開機自動啟動：')}<code>python watch_launchd.py install --from-settings</code></span>
                </div>
              </div>
            </div>
          </section>
        {:else if section === 'transcription'}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">WHISPER · GUARD PRESETS</Eyebrow>
              <div class="ak-display fstitle">Transcription</div>
              <div class="fsdesc">{$t('轉錄品質預設（whisper-guard 0–4）與強制語言，每次匯入於 setup 對話框選。此處顯示可用選項 + 目前預設；設成全庫預設＝下一步（settings 表）。')}</div>
            </div>
            {#if engines}
              <div class="frows">
                <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Quality presets</Mono>
                  <div class="chips">
                    {#each engines.whisper_modes as m}
                      <span class="chip" class:chipon={m.mode === engines.default_mode}>{m.mode} · {m.name}{m.mode === engines.default_mode ? ' ●' : ''}</span>
                    {/each}
                  </div>
                </div>
                <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Languages</Mono>
                  <div class="chips">
                    {#each engines.languages as l}<span class="chip">{l.label} · {l.code}</span>{/each}
                    <span class="chip">auto-detect</span>
                  </div>
                </div>
                <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Current default</Mono><Mono style="font-size:12px;color:var(--ink);">preset {engines.default_mode} · {$t('語言預設')} {engines.default_language || DEFAULT_LANG_LABEL}</Mono></div>
              </div>
            {:else}
              <span class="pend">engines endpoint unreachable</span>
            {/if}
          </section>
        {:else if section === 'vision'}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">VLM · LIBRARY DEFAULT</Eyebrow>
              <div class="ak-display fstitle">Vision tagging</div>
              <div class="fsdesc">{$t('視覺模型與 context window 的全庫預設。')}<strong>{$t('真實生效')}</strong>{$t('：每次 ingest 的 vision 標註與 warm-up 都讀這裡（未設＝沿用 config 預設）。Tag pool 約束仍待後端（brick 4b），不造假。')}</div>
            </div>
            <div class="frows">
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Vision model</Mono>
                <div class="setctl">
                  <input class="ak-input" bind:value={visModel} placeholder="qwen2.5vl:7b" spellcheck="false" />
                  {#if settingMeta('vision.model')}<span class="srctag">{settingMeta('vision.model').source}</span>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Server URL (OpenAI-compatible)</Mono>
                <div class="setctl">
                  <input class="ak-input" bind:value={visBaseUrl} placeholder="blank = Ollama · e.g. http://127.0.0.1:8010/v1" spellcheck="false" />
                  {#if settingMeta('vision.base_url')}<span class="srctag">{settingMeta('vision.base_url').source}</span>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Context window (num_ctx)</Mono>
                <div class="setctl">
                  <input class="ak-input num" type="number" min="512" max="131072" bind:value={visNumCtx} />
                  {#if settingMeta('vision.num_ctx')}<span class="srctag">{settingMeta('vision.num_ctx').source}</span>{/if}
                </div>
              </div>
              <div class="frow"><span></span>
                <div class="setctl">
                  <button class="ak-btn" on:click={() => saveSetting({ 'vision.model': visModel, 'vision.base_url': visBaseUrl.trim(), 'vision.num_ctx': Number(visNumCtx) })} disabled={settingsBusy}>{$t('儲存全庫預設')}</button>
                  <button class="ak-btn" on:click={() => { resetSettingKey('vision.model'); resetSettingKey('vision.base_url'); resetSettingKey('vision.num_ctx') }} disabled={settingsBusy}>{$t('重設')}</button>
                  {#if settingsMsg}<span class="setmsg">{settingsMsg}</span>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Tag pool · confidence</Mono><span class="pend">no config endpoint yet · brick 4b</span></div>
            </div>
          </section>
        {:else if section === 'export'}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">EXPORT · DEFAULT DEST</Eyebrow>
              <div class="ak-display fstitle">Export defaults</div>
              <div class="fsdesc">{$t('預設匯出資料夾。')}<strong>{$t('真實生效')}</strong>{$t('：server-write CSV 匯出（Tauri 存檔路徑）未指定時落這個目錄。字幕行寬')}<strong>{$t('真實生效')}</strong>{$t('：SRT/VTT（單支、批次、時間軸）與 CLI 都讀這個值。EDL fps / proxy 解析度 / drop-frame 仍每次呼叫帶入、無持久預設（待後端）。')}</div>
            </div>
            <div class="frows">
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Default export dir</Mono>
                <div class="setctl">
                  <input class="ak-input" bind:value={expDir} placeholder={$t('~/Desktop/arkiv-exports（空＝瀏覽器下載）')} spellcheck="false" />
                  {#if settingMeta('export.default_dir')}<span class="srctag">{settingMeta('export.default_dir').source}</span>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('字幕行寬 · CJK 單位')}</Mono>
                <div class="setctl">
                  <input class="ak-input" type="number" min="8" max="40" bind:value={subMaxCjk}
                         title={$t('一行字幕最多幾個中文字（拉丁字母算 1/3）。14 = Netflix 繁中規範')} />
                  {#if settingMeta('export.subtitle_max_cjk')}<span class="srctag">{settingMeta('export.subtitle_max_cjk').source}</span>{/if}
                </div>
              </div>
              <div class="frow"><span></span>
                <div class="setctl">
                  <button class="ak-btn" on:click={() => saveSetting({ 'export.default_dir': expDir, 'export.subtitle_max_cjk': Number(subMaxCjk) })} disabled={settingsBusy}>{$t('儲存')}</button>
                  <button class="ak-btn" on:click={() => { resetSettingKey('export.default_dir'); resetSettingKey('export.subtitle_max_cjk') }} disabled={settingsBusy}>{$t('重設')}</button>
                  {#if settingsMsg}<span class="setmsg">{settingsMsg}</span>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">EDL frame rate · proxy · drop-frame</Mono><span class="pend">default pending · per-call only</span></div>
            </div>
          </section>
        {:else if section === 'storage'}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">PROXY · CACHE · BREAKDOWN</Eyebrow>
              <div class="ak-display fstitle">Storage · proxy</div>
              <div class="fsdesc">{$t('編輯用 proxy 狀態與生成、快取清理，以及庫的語言時長 / 格式容量分布。')}</div>
            </div>
            <div class="frows">
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Proxies</Mono>
                {#if proxy}<Mono style="font-size:12px;color:var(--ink);">{proxy.proxied}/{proxy.total} built · {proxy.size_mb} MB</Mono>{:else}<Mono dim style="font-size:12px;">—</Mono>{/if}
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Build proxies</Mono>
                <div class="proxyctl">
                  <button class="ak-btn" on:click={runProxyBuild} disabled={proxyBusy}>{proxyBusy ? $t('排入中…') : $t('生成缺漏 proxy')}</button>
                  {#if proxyMsg}<Mono dim style="font-size:10.5px;">{proxyMsg}</Mono>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('語言時長')}</Mono>
                {#if durLang && durLang.length}<Mono style="font-size:12px;color:var(--ink);">{durLang.slice(0, 4).map((d) => `${d.lang} ${hms(d.total_s)}`).join(' · ')}</Mono>{:else}<Mono dim style="font-size:12px;">—</Mono>{/if}
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('格式容量')}</Mono>
                {#if sizeExt && sizeExt.length}<Mono style="font-size:12px;color:var(--ink);">{sizeExt.slice(0, 4).map((s) => `${s.ext || '?'} ${mb(s.total_mb)}`).join(' · ')}</Mono>{:else}<Mono dim style="font-size:12px;">—</Mono>{/if}
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('快取')}</Mono>
                <div class="proxyctl">
                  <Mono style="font-size:12px;color:var(--ink);">{mb(cache?.total_mb)}</Mono>
                  <button class="ak-btn" on:click={() => runClearCache('app')} disabled={cacheBusy}>{$t('清 app 快取')}</button>
                  <button class="ak-btn" on:click={askClearAll} disabled={cacheBusy}>{$t('清全部')}</button>
                  {#if cacheMsg}<Mono dim={!cacheErr} style="font-size:10.5px;">{cacheErr ? '⚠ ' : ''}{cacheMsg}</Mono>{/if}
                </div>
              </div>
            </div>
          </section>
        {:else if section === 'projects'}
          <section>
            {#if showIngestHint}
              <div class="pstart" data-testid="projects-ingest-hint">
                <div class="pstarttxt">
                  <div class="pstarttitle">{$t('要開始使用 arkiv，請按右上角 ＋ INGEST')}</div>
                  <div class="pstartsub">{$t('選擇你的素材資料夾，arkiv 會替它建立索引——素材不會被搬動。這一頁不是開始的地方。')}</div>
                </div>
                <button class="ak-btn ak-btn--primary" on:click={() => push('/ingest-setup')}>＋ Ingest</button>
              </div>
            {/if}
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('LICENCE · 授權')}</Eyebrow>
            </div>
            <div class="lic" data-testid="licence">
              <div class="lictier"><span class="liclabel">{describeTier(entitlement).label}</span><span class="licdetail">{describeTier(entitlement).detail}</span></div>
              {#if entitlement?.licence_problem}<div class="licprob">{$t('授權檔無效：{problem}', { problem: entitlement.licence_problem })}</div>{/if}
              <div class="vctl">
                <input type="file" accept=".json,application/json" bind:this={licInput} on:change={importLicence} hidden />
                <button class="ak-btn" on:click={() => licInput.click()} disabled={licBusy}>{$t('匯入授權檔…')}</button>
                {#if licMsg}<Mono dim style="font-size:11px;">{licMsg}</Mono>{/if}
              </div>
              <div class="paddnote">{$t('選購買後收到的 ')}<code>arkiv-licence-….json</code>{$t('。授權在這台電腦離線驗證，不連網；檔案存到 ')}<code>~/.arkiv/pro-license.json</code>{$t('。')}</div>
            </div>
            <div class="vdiv"></div>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('PROJECT REGISTRY · 專案註冊表')}</Eyebrow>
              <div class="ak-display fstitle">Projects</div>
              <div class="fsdesc">{$t('如果你在別處已經建好其他 arkiv 素材庫（例如另一顆硬碟或 NAS 上的庫），可以把它們登記在這裡，搜尋時就能一起找。')}<br /><strong>{$t('這裡不會建立新的素材庫，也不會匯入素材')}</strong>{$t('——要加入素材請用右上角 ＋ INGEST。')}</div>
              <details class="pdetails">
                <summary>{$t('技術細節')}</summary>
                <div>{$t('登記寫入 ')}<code>~/.arkiv-projects.json</code>{$t('；健康狀態來自 ')}<code>/api/projects/health</code>{$t('。註冊表讓跨庫搜尋與精選集能以名稱指認片段，不是素材庫的切換器——一個伺服器行程只服務一個素材庫；要改開別的庫，得用該路徑重新啟動後端（')}<code>ARKIV_PROJECT_ROOT</code>{$t('）。')}</div>
              </details>
            </div>

            <div class="pactive">
              <span class="pactlabel">{$t('目前開啟')}</span>
              <span class="pactname">{stats?.project_registered_name || stats?.project || '—'}</span>
              {#if stats && !stats.project_registered_name}<span class="pactwarn" title={$t('目前開啟的這個庫還沒登記在下表：瀏覽與搜尋照常，但不能把這裡的素材加入精選集')}>{$t('未登記')}</span>{/if}
            </div>
            <div class="pacthint">{$t('這是 arkiv 目前在用的素材庫。在下表新增或移除，不會改變這一行。')}</div>

            <div class="ptable">
              <div class="phead"><span>NAME</span><span>PATH</span><span>INDEXED</span><span>HEALTH</span><span></span></div>
              {#each projects as p}
                <div class="prow" class:pcurrent={!!stats?.project_registered_name && p.name === stats.project_registered_name}>
                  <span class="pname">{p.name}{#if !!stats?.project_registered_name && p.name === stats.project_registered_name}<span class="pdot" title={$t('目前開啟中')}>●</span>{/if}</span>
                  <span class="ppath" title={p.path}>{p.path}</span>
                  <Mono dim style="font-size:10.5px;">{shortDate(p.last_indexed_at)}</Mono>
                  <span class="phealth" class:ok={projHealth[p.name] === 'ok'} title={projHealth[p.name] || ''}>{healthLabel(projHealth[p.name])}</span>
                  <button class="vx" on:click={() => askDelProj(p.name)} disabled={projBusy} title={$t('移除')} aria-label={$t('移除')}>✕</button>
                </div>
              {/each}
              {#if !projects.length}<div class="vempty">{$t('還沒有登記其他素材庫。只用一個庫的話，這裡保持空白就好。')}</div>{/if}
            </div>

            <div class="vdiv"></div>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('ADD PROJECT · 登記既有素材庫')}</Eyebrow>
            </div>
            <div class="paddrow">
              <input class="vin" bind:value={newName} placeholder={$t('專案名稱')} />
              <input class="vin" bind:value={newPath} placeholder={$t('素材庫資料夾路徑（內含 .arkiv/）')} />
              <input class="vin" bind:value={newTags} placeholder={$t('tags（逗號分隔，可空）')} />
            </div>
            <div class="vctl">
              <button class="ak-btn" on:click={addProj} disabled={projBusy}>+ {$t('登記素材庫')}</button>
              <button class="ak-btn" on:click={syncProj} disabled={projBusy}>{$t('同步索引時間')}</button>
              {#if projMsg}<Mono dim={!projErr} style="font-size:11px;">{projErr ? '⚠ ' : ''}{projMsg}</Mono>{/if}
            </div>
            <div class="paddnote">{$t('登記一個已經存在的 arkiv 素材庫資料夾（裡面要有 ')}<code>.arkiv/</code>{$t('）。一般的素材資料夾請用 ＋ INGEST 匯入。')}</div>
          </section>
        {:else}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">RUNTIME</Eyebrow>
              <div class="ak-display fstitle">System</div>
            </div>
            <div class="frows">
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Version</Mono><Mono style="font-size:12px;color:var(--ink);">arkiv {VERSION}</Mono></div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Backend</Mono>
                {#if sys === 'loading'}<Mono dim style="font-size:12px;">checking…</Mono>
                {:else if sys === 'ok'}<Mono style="font-size:12px;color:var(--ink);"><span class="livedot">●</span> online</Mono>
                {:else}<Mono style="font-size:12px;color:var(--cyan);">unreachable</Mono>{/if}
              </div>
              {#if sys === 'ok' && stats}
                <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Library</Mono><Mono style="font-size:12px;color:var(--ink);">{stats.total} media · {Math.round((stats.total_size_mb || 0) / 1024)} GB indexed</Mono></div>
                <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Disk</Mono>
                  {#if disk}<Mono style="font-size:12px;color:var(--ink);">{gb(disk.used_gb)} / {gb(disk.total_gb)} · {disk.pct}%</Mono>{:else}<Mono dim style="font-size:12px;">—</Mono>{/if}
                </div>
              {/if}
              {#if $updateState}
                <div class="frow" style="align-items:start;"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;padding-top:6px;">{$t('檢查新版本')}</Mono>
                  <div>
                    <div class="setctl">
                      <div class="seg" role="group" aria-label={$t('檢查新版本')}>
                        <button class="segbtn" class:on={!$updateState.enabled} aria-pressed={!$updateState.enabled} disabled={updBusy} on:click={() => switchUpdateCheck(false)}>{$t('不檢查')}</button>
                        <div class="segsep"></div>
                        <button class="segbtn" class:on={$updateState.enabled} aria-pressed={$updateState.enabled} disabled={updBusy} on:click={() => switchUpdateCheck(true)}>{$t('每天檢查')}</button>
                      </div>
                      <Mono style="font-size:11.5px;color:var(--ink);">{updBusy ? $t('正在查詢…') : updMsg || updText}</Mono>
                      {#if $updateState.newer}<a class="ak-btn" href={RELEASES_PAGE} target="_blank" rel="noreferrer">{$t('到下載頁')}</a>{/if}
                    </div>
                    <div class="paddnote">{$t('預設不檢查。選「每天檢查」後，arkiv 開著時每天最多一次向 GitHub 查最新版號；只查版號，不會自動下載，也不會送出素材或使用紀錄。')}</div>
                  </div>
                </div>
              {/if}
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Privacy</Mono><Mono dim style="font-size:11.5px;">Everything runs locally. {$updateState?.enabled ? 'The update check reads a version number from GitHub and sends nothing about your library.' : 'Nothing leaves this machine.'}</Mono></div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Setup</Mono>
                <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
                  <button class="ak-btn" on:click={() => api.setupReset().then(() => (window.location.hash = '#/setup')).catch((e) => (diagMsg = e.message))}>{$t('重新執行設定精靈')}</button>
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Report a problem</Mono>
                <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
                  <button class="ak-btn" on:click={copyDiagnostic} disabled={diagBusy}>{$t('複製診斷資訊')}</button>
                  <button class="ak-btn" on:click={downloadDiagnostic} disabled={diagBusy}>{$t('下載')}</button>
                  {#if diagMsg}<Mono dim style="font-size:11.5px;">{diagMsg}</Mono>{/if}
                </div>
              </div>
            </div>
          </section>
        {/if}
      </div>
    </div>
  </div>
</div>

<style>
  .artboard { width: 100%; max-width: 1920px; height: 100vh; height: 100dvh; background: var(--bg); color: var(--ink); position: relative; overflow: hidden; margin: 0 auto; }
  .scrim { position: absolute; inset: 0; background: rgba(10, 10, 12, 0.55); }

  .modal { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); width: min(960px, calc(100vw - 32px)); height: min(640px, calc(100dvh - 32px)); background: var(--bg); box-shadow: inset 0 0 0 1px var(--invert); display: grid; grid-template-rows: 56px 1fr; }
  .mhead { display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid var(--invert); padding: 0 24px; }
  .mtitle { display: flex; align-items: baseline; gap: 16px; }
  .mtitlebig { font-size: 22px; letter-spacing: -0.03em; line-height: 1; color: var(--ink); }
  .mclose { font-family: var(--ak-mono); font-size: 11px; letter-spacing: 0.08em; background: transparent; border: none; color: var(--ink-2); cursor: pointer; padding: 0; }
  .mclose:hover { color: var(--ink); }
  .mbody { display: grid; grid-template-columns: 200px 1fr; min-height: 0; overflow: hidden; }
  .mnav { border-right: 1px solid var(--rule); padding: 20px 0; display: flex; flex-direction: column; }
  .navbtn { text-align: left; padding: 7px 24px; background: transparent; border: none; border-left: 2px solid transparent; color: var(--ink-2); font-size: 13px; font-weight: 400; cursor: pointer; font-family: inherit; }
  .navbtn.active { border-left-color: var(--invert); color: var(--ink); font-weight: 600; }
  .form { overflow: auto; padding: 24px 32px; }
  .fshead { margin-bottom: 14px; }
  .fstitle { font-size: 18px; letter-spacing: -0.02em; line-height: 1.1; color: var(--ink); }
  .fsdesc { font-size: 11.5px; color: var(--quiet); margin-top: 3px; max-width: 460px; line-height: 1.5; }
  .frows { display: flex; flex-direction: column; gap: 12px; }
  .frow { display: grid; grid-template-columns: 140px 1fr; align-items: center; gap: 16px; }
  .seg { display: flex; border: 1px solid var(--rule); width: fit-content; }
  .segsep { width: 1px; background: var(--rule); }
  .segbtn { font-family: var(--ak-mono); font-size: 10.5px; letter-spacing: 0.06em; text-transform: uppercase; padding: 5px 12px; background: transparent; color: var(--ink-2); border: none; cursor: pointer; line-height: 1; font-weight: 400; }
  .segbtn.on { background: var(--invert); color: var(--invert-ink); font-weight: 700; }
  .pend { font-family: var(--ak-mono); font-size: 9.5px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--quiet-2); border: 1px dashed var(--rule-hi); padding: 2px 7px; width: fit-content; }
  .livedot { color: var(--cyan); font-size: 9px; }
  /* G5②③ settings controls */
  .setctl { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .setctl .ak-input { min-width: 220px; }
  .setctl .ak-input.num { min-width: 110px; }
  .setmsg { font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.04em; color: var(--cyan); }
  .srctag { font-family: var(--ak-mono); font-size: 9px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--quiet-2); border: 1px solid var(--rule); padding: 1px 6px; }
  .srctag.srcset { color: var(--cyan); border-color: var(--cyan); }
  .settbl { display: flex; flex-direction: column; border: 1px solid var(--rule); }
  .settbl-h, .settbl-r { display: grid; grid-template-columns: 1.6fr 1.4fr 0.7fr 32px; align-items: center; gap: 10px; padding: 7px 10px; }
  .settbl-h { font-family: var(--ak-mono); font-size: 9px; letter-spacing: 0.08em; color: var(--quiet-2); border-bottom: 1px solid var(--rule); }
  .settbl-r { border-bottom: 1px solid var(--rule-lo, var(--rule)); }
  .settbl-r:last-child { border-bottom: none; }
  .setk { font-family: var(--ak-mono); font-size: 11px; color: var(--ink-2); }
  .setv { font-family: var(--ak-mono); font-size: 11px; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .proxyctl { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .scalectl { display: flex; align-items: center; gap: 12px; }
  .scalerange { width: 180px; accent-color: var(--invert); cursor: pointer; }

  /* correction dictionary (Phase 9.6c) */
  .vrules { display: flex; flex-direction: column; gap: 6px; margin-bottom: 14px; }
  .vhead, .crow { display: grid; grid-template-columns: 1fr 1fr 88px 36px 36px 28px; align-items: center; gap: 8px; }
  .vhead { font-family: var(--ak-mono); font-size: 9px; letter-spacing: 0.08em; color: var(--quiet-2); padding: 0 2px; }
  .vhead span { text-align: center; }
  .vhead span:nth-child(1), .vhead span:nth-child(2) { text-align: left; }
  .vin { font-family: inherit; font-size: 13px; color: var(--ink); background: transparent; border: 1px solid var(--rule); padding: 6px 9px; outline: none; }
  .vin:focus-visible, .vsel:focus-visible { border-color: var(--ink); }
  .vin:focus { border-color: var(--invert); }
  .vsel { font-family: var(--ak-mono); font-size: 10.5px; color: var(--ink); background: transparent; border: 1px solid var(--rule); padding: 5px 4px; outline: none; }
  .vcb { justify-self: center; accent-color: var(--invert); cursor: pointer; }
  .vx { background: transparent; border: none; color: var(--quiet); cursor: pointer; font-size: 12px; padding: 4px; }
  .vx:hover { color: var(--ink); }
  .vempty { font-size: 12px; color: var(--quiet); padding: 8px 2px; }
  .vctl { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 4px; }
  .vchk { display: flex; align-items: center; gap: 6px; font-size: 11.5px; color: var(--ink-2); cursor: pointer; }
  .vdiv { height: 1px; background: var(--rule); margin: 20px 0 16px; }
  .vresult { display: flex; flex-direction: column; gap: 3px; margin-top: 12px; padding: 10px 12px; box-shadow: inset 0 0 0 1px var(--rule); }
  .vmsg { margin-top: 8px; }

  /* G5 transcription engines (read-only chips) */
  .chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .chip { font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.04em; color: var(--ink-2); border: 1px solid var(--rule); padding: 3px 8px; line-height: 1.2; }
  .chip.chipon { background: var(--invert); color: var(--invert-ink); border-color: var(--invert); }

  /* Projects first-run guidance (empty library → + INGEST) */
  .pstart { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 14px 16px; margin-bottom: 18px; border: 1px solid var(--invert); background: var(--bg); }
  .pstarttitle { font-size: 14px; font-weight: 600; color: var(--ink); line-height: 1.3; }
  .pstartsub { font-size: 11.5px; color: var(--ink-2); margin-top: 4px; line-height: 1.5; }
  .pdetails { margin-top: 6px; max-width: 460px; font-size: 11px; color: var(--quiet); line-height: 1.5; }
  .pdetails summary { cursor: pointer; font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--quiet-2); }
  .pdetails div { margin-top: 4px; }
  .paddnote { font-size: 11px; color: var(--quiet); margin-top: 8px; line-height: 1.5; max-width: 520px; }
  /* G5 project registry table */
  .ptable { display: flex; flex-direction: column; gap: 6px; margin-bottom: 14px; }
  .phead, .prow { display: grid; grid-template-columns: 1.2fr 2fr 78px 64px 28px; align-items: center; gap: 10px; }
  .phead { font-family: var(--ak-mono); font-size: 9px; letter-spacing: 0.08em; color: var(--quiet-2); padding: 0 2px; }
  .prow { padding: 5px 2px; border-bottom: 1px solid var(--rule); }
  .pname { font-size: 13px; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ppath { font-family: var(--ak-mono); font-size: 10.5px; color: var(--quiet); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .phealth { font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.04em; text-transform: uppercase; color: var(--quiet-2); }
  .phealth.ok { color: var(--cyan); }
  .paddrow { display: grid; grid-template-columns: 1.2fr 2fr 1.4fr; gap: 8px; margin-bottom: 12px; }
  .pactive { display: flex; align-items: baseline; gap: 8px; margin-bottom: 4px; }
  .pactlabel { font-family: var(--ak-mono); font-size: 9px; letter-spacing: 0.08em; color: var(--quiet-2); text-transform: uppercase; }
  .pactname { font-size: 13px; color: var(--ink); }
  .pactwarn { font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.04em; color: var(--quiet-2); text-transform: uppercase; }
  .pacthint { font-size: 11px; color: var(--quiet); margin-bottom: 10px; line-height: 1.5; }
  .prow.pcurrent .pname { color: var(--cyan); }
  .pdot { color: var(--cyan); font-size: 9px; margin-left: 5px; vertical-align: middle; }
  .lic { margin-bottom: 8px; }
  .lictier { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; margin-bottom: 8px; }
  .liclabel { font-family: var(--ak-mono); font-size: 11px; letter-spacing: 0.1em; text-transform: uppercase; color: var(--ink); border: 1px solid var(--rule-hi); padding: 3px 8px; }
  .licdetail { font-size: 12.5px; color: var(--ink-2); }
  .licprob { font-size: 12px; color: var(--cyan); margin-bottom: 8px; }
</style>
