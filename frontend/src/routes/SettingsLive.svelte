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
  import { presetName } from '../lib/whisperPresets.js'

  import { VERSION } from '../lib/version.js'
  import { describeTier, readLicenceFile, rejectReason } from '../lib/licenceView.js'
  import { fetchSidecar } from '../lib/sidecar.js'
  import { updateState, loadUpdateState, setUpdateCheck, describeUpdate, RELEASES_PAGE } from '../lib/updateCheck.js'
  import { localTime } from '../lib/localTime.js'
  // G5 step ①: nav expanded to the design's tab set. Real-backed tabs are
  // interactive; tabs without backend (vision/export) show honest pending rows.
  let section = 'general'
  $: nav = [
    ['general', $t('一般')],
    ['ingest', $t('匯入')],
    ['transcription', $t('轉錄')],
    ['vision', $t('畫面描述')],
    ['export', $t('匯出預設值')],
    ['storage', $t('儲存空間 · Proxy')],
    ['projects', $t('專案')],
    ['advanced', $t('進階')],
    ['system', $t('系統 · 關於')],
  ]
  $: themeOpts = [['dark', $t('深色')], ['light', $t('淺色')], ['system', $t('使用系統設定')]]
  // the API's own words are the keys: where a value comes from, and where a correction rule matches
  $: sourceLabel = { default: $t('預設'), global: $t('自訂'), project: $t('目前專案') }
  $: scopeLabel = { global: $t('任何位置'), word: $t('單獨出現'), line: $t('行首') }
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
    try { await api.resetSetting(key); await loadSettings(); settingsMsg = $t('已重設為預設值 ✓') }
    catch (e) { settingsMsg = $t('重設失敗：{msg}', { msg: apiErrorText(e) }) }
    finally { settingsBusy = false }
  }
  // mcp.full_paths: mcp_server.py reads it on every call, so nothing has to be restarted.
  let mcpErr = ''
  $: mcpPaths = settingsList.find((s) => s.key === 'mcp.full_paths')
  async function toggleMcpPaths(ev) {
    const box = ev.currentTarget
    mcpErr = ''
    await saveSetting({ 'mcp.full_paths': box.checked })
    const saved = settingMeta('mcp.full_paths')?.value === true
    mcpErr = saved === box.checked ? '' : settingsMsg
    box.checked = saved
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
    } catch (e) { licMsg = $t('授權檔未安裝：{reason}。原有授權不受影響。', { reason: rejectReason(e) }) }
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
    if (!name || !path) { projMsg = $t('請填寫名稱與路徑'); return }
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
    // which goes stale (no 不在專案清單 badge) when the open library is the one removed.
    try { await api.deleteProject(name); await loadProjects(); api.getStats().then((st) => { stats = st }).catch(() => {}); projMsg = $t('已移除 {name}', { name }) }
    catch (e) { projMsg = $t('失敗：{msg}', { msg: e.message }); projErr = true } finally { projBusy = false }
  }
  async function syncProj() {
    if (projBusy) return
    projBusy = true; projMsg = ''
    try { await api.syncProjects(); await loadProjects(); projMsg = $t('已更新索引時間') }
    catch (e) { projMsg = $t('失敗：{msg}', { msg: e.message }); projErr = true } finally { projBusy = false }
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
    try { await setUpdateCheck(on) } catch (e) { updMsg = e.body ? apiErrorText(e) : $t('儲存失敗：{msg}', { msg: e.message }) } finally { updBusy = false }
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
      if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(text); diagMsg = $t('已複製 ✓') }
      else { api.downloadText(text, 'arkiv-diagnostic.txt', 'text/plain'); diagMsg = $t('已下載 ✓') }
    } catch (e) { diagMsg = $t('失敗：{msg}', { msg: e.message }) } finally { diagBusy = false }
  }
  async function downloadDiagnostic() {
    diagBusy = true; diagMsg = ''
    try { api.downloadText(await buildDiagnostic(), 'arkiv-diagnostic.txt', 'text/plain'); diagMsg = $t('已下載 ✓') }
    catch (e) { diagMsg = $t('失敗：{msg}', { msg: e.message }) } finally { diagBusy = false }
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
      proxyMsg = apiText(r) || $t('已排入 {n} 項工作', { n: r.queued })
      setTimeout(loadProxy, 2000)
      setTimeout(loadProxy, 8000)
    } catch (e) {
      proxyMsg = $t('失敗：{msg}', { msg: e.message })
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
    ask = { title: $t('要清除縮圖與搜尋索引嗎？'), danger: true, label: $t('全部清除'),
      message: $t('將刪除所有縮圖、關鍵影格圖片、波形與語意搜尋索引。縮圖不會自動恢復，須重新處理素材才會再次產生；語意搜尋須重建索引後才能使用。原始檔與 proxy 不受影響。'),
      run: () => runClearCache('all') }
  }
  function askDelProj(name) {
    ask = { title: $t('要從清單移除「{name}」嗎？', { name }), danger: false, label: $t('移除'),
      message: $t('僅從專案清單移除，資料夾與其中的檔案都不受影響，之後可重新加入。移除後，精選集中來自此素材庫的項目會顯示「不在專案清單」；以相同名稱重新加入後即恢復。'),
      run: () => delProj(name) }
  }
  function askRetranscribeAll() {
    ask = { title: $t('要重新轉錄整個素材庫嗎？'), danger: true, label: $t('開始重新轉錄'),
      message: $t('將以目前的模型與所選語言，重新轉錄所有有聲音的素材，並覆寫既有逐字稿（包括手動修正的內容）。開始前會先備份；畫面上僅能還原最近一次的備份，之後若再套用校正或重新轉錄，就無法還原至此版本。素材較多時需要較長時間。'),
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
      cacheMsg = apiText(r) || $t('已清除')
      setTimeout(loadCache, 800)
    } catch (e) { cacheMsg = $t('失敗：{msg}', { msg: e.message }); cacheErr = true } finally { cacheBusy = false }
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
    if (!vocabCanSave) { vocabMsg = $t('尚未成功讀取字典，因此暫停儲存。請重新整理後再試。'); return }
    vocabBusy = true; vocabMsg = ''
    try {
      const res = await api.putCorrections(rules.filter((r) => (r.from || '').trim()))
      rules = (res.rules || []).map(normRule)
      vocabMsg = $t('已儲存 {n} 條規則', { n: res.count })
      preview = null
    } catch (e) { vocabMsg = $t('失敗：{msg}', { msg: e.message }) } finally { vocabBusy = false }
  }
  async function runPreview() {
    if (vocabBusy) return
    vocabBusy = true; vocabMsg = ''; applyResult = null
    try { preview = await api.recorrectPreview() }
    catch (e) { vocabMsg = $t('預覽失敗：{msg}', { msg: e.message }) } finally { vocabBusy = false }
  }
  async function runApply() {
    if (vocabBusy) return
    vocabBusy = true; vocabMsg = ''
    try {
      applyResult = await api.recorrectApply(doRebuild)
      preview = null
      backups = (await api.getRecorrectBackups()).backups || []
      vocabMsg = $t('已套用：更新 {n} 支素材，替換 {hits} 處', { n: applyResult.media_updated, hits: applyResult.total_hits })
    } catch (e) { vocabMsg = $t('套用失敗：{msg}', { msg: e.message }) } finally { vocabBusy = false }
  }
  // Reverting rewrites transcripts in place, so it confirms — naming the backup it
  // will use, and then passing exactly that name, so what the dialog promised is
  // what runs even if a new backup lands in between. The list also holds the
  // backups a library-wide retranscribe makes, so "the latest" is not always the
  // last vocabulary apply.
  function askRevert() {
    const name = backups[0]
    if (!name || vocabBusy) return
    ask = { title: $t('要從備份還原逐字稿嗎？'), danger: true, label: $t('還原'),
      message: $t('將以備份「{name}」覆寫其中記錄的所有逐字稿。備份之後所做的修改（包含手動修正）將會遺失。', { name }),
      run: () => runRevert(name) }
  }
  async function runRevert(name = null) {
    if (vocabBusy) return
    vocabBusy = true; vocabMsg = ''
    try {
      const r = await api.recorrectRevert(name)
      applyResult = null
      vocabMsg = r.error ? $t('還原失敗：{msg}', { msg: r.error }) : $t('已還原 {n} 支素材（{backup}）', { n: r.restored, backup: r.backup })
      backups = (await api.getRecorrectBackups()).backups || []
    } catch (e) { vocabMsg = $t('還原失敗：{msg}', { msg: e.message }) } finally { vocabBusy = false }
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
      if (!r.queued) { vocabMsg = apiText(r) || $t('沒有可重新轉錄的素材'); return }
      retr = { total: r.queued, done: 0, failed: 0, current: null, running: true, backup: null }
      pollRetr()
    } catch (e) { vocabMsg = e.status === 409 ? $t('批次重新轉錄已在進行中') : $t('重新轉錄失敗：{msg}', { msg: e.message }) }
  }
  onDestroy(() => { if (retrTimer) clearTimeout(retrTimer) })

  onMount(() => { loadEntitlement(); loadSystem(); loadProxy(); loadAnalytics(); loadCache(); loadVocab(); loadEngines(); loadProjects(); loadSettings(); loadSampleStatus(); loadUpdateState() })

  const shortDate = (s) => (s ? String(s).slice(0, 10) : '—')

  const gb = (n) => (n == null ? '—' : n >= 1000 ? `${(n / 1000).toFixed(1)} TB` : `${Math.round(n)} GB`)
  const mb = (n) => (n == null ? '—' : n >= 1000 ? `${(n / 1000).toFixed(1)} GB` : `${Math.round(n)} MB`)
  const hms = (s) => {
    s = Math.round(s || 0)
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60)
    return h ? $t('{h} 小時 {m} 分鐘', { h, m }) : $t('{m} 分鐘', { m })
  }
  $: disk = stats?.disk ?? null
  // What 「清全部」 frees. The API's total_mb also counts the playback proxies and this computer's
  // AI models (HuggingFace, Ollama), which no button here removes: next to one it read as "frees 40 GB".
  const CLEARABLE = ['thumbnails', 'chromadb', 'waveforms', 'pycache']
  $: clearableMb = cache?.caches ? CLEARABLE.reduce((sum, k) => sum + (cache.caches[k]?.size_mb || 0), 0) : null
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
        <div class="ak-display mtitlebig">{$t('設定')}</div>
      </div>
      <button class="mclose" on:click={() => push('/')}>ESC · {$t('關閉')}</button>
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
              <Eyebrow style="margin-bottom:4px;">{$t('外觀與語言')}</Eyebrow>
              <div class="ak-display fstitle">{$t('一般')}</div>
              <div class="fsdesc">{$t('主題會套用到整個 App，下次開啟時仍會保留。選擇「使用系統設定」時，會依照此電腦的外觀設定顯示。')}</div>
            </div>
            <div class="frows">
              <div class="frow">
                <Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('主題')}</Mono>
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
                    <button class="segbtn" class:on={$localePref === id} aria-pressed={$localePref === id} on:click={() => localePref.set(id)}>{label ?? $t('使用系統設定')}</button>
                  {/each}
                </div>
              </div>
              <div class="frow">
                <Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('介面縮放')}</Mono>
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
              <Eyebrow style="margin-bottom:4px;">{$t('目前的設定值')}</Eyebrow>
              <div class="ak-display fstitle">{$t('進階')}</div>
              <div class="fsdesc">{$t('顯示各項設定目前使用的值及其來源。已變更的項目可按 ↺ 還原為預設值。')}</div>
            </div>
            {#if settingsList.length}
              <div class="settbl">
                <div class="settbl-h"><span>{$t('項目')}</span><span>{$t('值')}</span><span>{$t('來源')}</span><span></span></div>
                {#each settingsList as s}
                  <div class="settbl-r">
                    <span class="setk" title={$t && apiText(s, 'label')}>{s.key}</span>
                    <span class="setv">{s.value === '' ? '—' : s.value}</span>
                    <span class="srctag" class:srcset={s.source !== 'default'}>{sourceLabel[s.source] || s.source}</span>
                    <span>{#if s.source !== 'default'}<button class="vx" title={$t('重設為預設值')} aria-label={$t('重設為預設值')} on:click={() => resetSettingKey(s.key)} disabled={settingsBusy}>↺</button>{/if}</span>
                  </div>
                {/each}
              </div>
            {/if}
            <div class="fshead" style="margin-top:24px;">
              <div class="ak-display fstitle" style="font-size:15px;">{$t('AI 助理（MCP）')}</div>
              <div class="fsdesc">{$t('連接 arkiv 的 AI 助理，預設僅能取得素材在素材庫內的相對路徑（素材庫資料夾以外的素材僅提供檔名）。若要由助理將搜尋結果交給 DaVinci Resolve 等剪輯軟體，請開啟此選項：結果會附上檔案在此電腦的完整路徑，資料夾名稱也會一併傳送至所使用的 AI 服務。此選項僅對此電腦上的助理有效，不適用於區域網路連線，且各素材庫分別設定。')}</div>
            </div>
            <div class="setctl">
              <label class="vchk"><input class="vcb" type="checkbox" checked={mcpPaths?.value === true} disabled={settingsBusy || !mcpPaths} on:change={toggleMcpPaths} /> {$t('在結果中附上完整路徑')}</label>
              {#if mcpPaths}<span class="srctag" class:srcset={mcpPaths.source !== 'default'}>{sourceLabel[mcpPaths.source] || mcpPaths.source}</span>{/if}
              {#if mcpErr}<span class="setmsg" role="alert">⚠ {mcpErr}</span>{/if}
            </div>
            <div class="fshead" style="margin-top:24px;">
              <div class="ak-display fstitle" style="font-size:15px;">{$t('校正字典')}</div>
              <div class="fsdesc">{$t('在此加入轉錄時經常出錯的人名與品牌名稱。每個素材庫有自己的字典。勾選「轉錄前」：轉錄時將該詞提供給模型參考。勾選「轉錄後」：替換已儲存逐字稿中的錯字，僅修改文字，不重新轉錄。字典儲存在 ')}<code>.arkiv/corrections.json</code>{$t('。')}</div>
            </div>

            <div class="vrules">
              <div class="vhead"><span>{$t('辨識結果')}</span><span>{$t('更正為')}</span><span>{$t('範圍')}</span><span>{$t('轉錄前')}</span><span>{$t('轉錄後')}</span><span></span></div>
              {#each rules as r, i}
                <div class="crow">
                  <input class="vin" bind:value={r.from} placeholder={SAMPLE_FROM} />
                  <input class="vin" bind:value={r.to} placeholder="Furutech" />
                  <select class="vsel" bind:value={r.scope} title={$t('任何位置：只要出現就替換。單獨出現：前後未與其他文字相連時才替換。行首：僅替換位於逐字稿開頭或各時間段開頭的文字。')}>
                    <option value="global">{scopeLabel.global}</option>
                    <option value="word">{scopeLabel.word}</option>
                    <option value="line">{scopeLabel.line}</option>
                  </select>
                  <label class="vcell" title={$t('轉錄時將該詞提供給模型參考（限 16 個字元以內，且不含標點符號）')}><input class="vcb" type="checkbox" bind:checked={r.pre} aria-label={$t('轉錄前')} /></label>
                  <label class="vcell" title={$t('替換已儲存逐字稿中的錯字')}><input class="vcb" type="checkbox" bind:checked={r.post} aria-label={$t('轉錄後')} /></label>
                  <button class="vx" on:click={() => removeRule(i)} title={$t('移除')} aria-label={$t('移除')}>✕</button>
                </div>
              {/each}
              {#if !rules.length}<div class="vempty">{$t('尚無規則。請按下方的「新增規則」。')}</div>{/if}
            </div>

            <div class="vctl">
              <button class="ak-btn" on:click={addRule}>+ {$t('新增規則')}</button>
              <button class="ak-btn" on:click={saveVocab} disabled={vocabBusy || !vocabCanSave}>{$t('儲存字典')}</button>
            </div>

            <div class="vdiv"></div>

            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('批次套用')}</Eyebrow>
              <div class="fsdesc">{$t('將已勾選「轉錄後」的規則套用至整個素材庫目前使用的逐字稿，全文與時間軸同步更新。')}<b>{$t('預覽不會寫入資料')}</b>{$t('；套用前會自動備份，可還原。')}</div>
            </div>
            <div class="vctl">
              <button class="ak-btn" on:click={runPreview} disabled={vocabBusy}>{$t('預覽符合項目')}</button>
              <label class="vchk"><input class="vcb" type="checkbox" bind:checked={doRebuild} /> {$t('套用後重建語意搜尋索引')}</label>
              <button class="ak-btn" on:click={runApply} disabled={vocabBusy || !preview || !preview.total_hits}>{$t('套用校正')}</button>
              {#if backups.length}<button class="ak-btn" on:click={askRevert} disabled={vocabBusy}>{$t('還原最近一次備份')}</button>{/if}
            </div>

            {#if preview}
              <div class="vresult">
                <Mono style="font-size:12px;color:var(--ink);">{$t('預覽：{n} 支素材 · 替換 {hits} 處', { n: preview.media_affected, hits: preview.total_hits })}</Mono>
                {#each preview.rules.filter((x) => x.hits) as x}
                  <Mono dim style="font-size:11px;">· {x.from} → {x.to || $t('（刪除）')} [{scopeLabel[x.scope] || x.scope}] ×{x.hits}</Mono>
                {/each}
                {#if !preview.total_hits}<Mono dim style="font-size:11px;">{$t('沒有符合的內容：規則未勾選「轉錄後」，或逐字稿中沒有這些詞。請先按「儲存字典」，再進行預覽。')}</Mono>{/if}
              </div>
            {/if}
            {#if applyResult}
              <div class="vresult">
                <Mono style="font-size:12px;color:var(--ink);">✓ {$t('已套用：更新 {n} 支素材 · 替換 {hits} 處', { n: applyResult.media_updated, hits: applyResult.total_hits })}{applyResult.embed_rebuild_started ? ' · ' + $t('語意搜尋索引重建中') : ''}</Mono>
                {#if applyResult.backup}<Mono dim style="font-size:11px;">{$t('備份 {name}，可還原', { name: applyResult.backup })}</Mono>{/if}
              </div>
            {/if}
            {#if vocabMsg}<div class="vmsg"><Mono dim style="font-size:11px;">{vocabMsg}</Mono></div>{/if}

            <div class="vdiv"></div>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('批次重新轉錄')}</Eyebrow>
              <div class="fsdesc">{$t('重新轉錄整個素材庫，讓已勾選「轉錄前」的新詞生效。此作業')}<b>{$t('耗時且占用大量運算資源')}</b>{$t('，建議僅在某個詞被辨識為完全不同的內容、批次套用無法修正時使用。重新轉錄前會自動備份，可還原。')}</div>
            </div>
            <div class="vctl">
              <select class="ak-input" bind:value={retrLang} disabled={retr && retr.running} title={$t('批次重新轉錄的語言（強制指定，不自動偵測）')} style="max-width:170px;">
                {#each (engines?.languages ?? LANG_FALLBACK) as l}
                  <option value={l.code}>{l.label} · {l.code}</option>
                {/each}
              </select>
              <button class="ak-btn" on:click={askRetranscribeAll} disabled={retr && retr.running}>{retr && retr.running ? $t('重新轉錄中…') : $t('批次重新轉錄')}</button>
              {#if retr}
                <Mono dim style="font-size:11px;">{$t('已完成 {done}/{total}', { done: retr.done, total: retr.total })}{retr.failed ? ' · ' + $t('失敗 {n}', { n: retr.failed }) : ''}{retr.running ? '…' : ' · ' + $t('完成')}</Mono>
              {/if}
            </div>
          </section>
        {:else if section === 'ingest'}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('匯入')}</Eyebrow>
              <div class="ak-display fstitle">{$t('額外允許的資料夾')}</div>
              <div class="fsdesc">{$t('arkiv 預設僅讀取目前素材庫的資料夾、桌面、文件、影片、圖片等資料夾，以及已連線的磁碟：在 Mac 為 /Volumes 下的所有磁碟，在 Windows 為已對應磁碟機代號的網路磁碟機（例如 Z:）。在 Windows 上匯入外接硬碟或記憶卡中的素材，或以 ')}<code>{$t('\\\\伺服器\\共用資料夾\\…')}</code>{$t(' 這類網路路徑匯入 NAS 資料夾之前，請先在此新增該資料夾。')}{$t('不可加入整顆本機磁碟（例如 C:\\）。')}</div>
            </div>
            <div class="frows">
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('額外允許的資料夾（每行一個）')}</Mono>
                <div class="setctl">
                  <textarea class="ak-input" rows="4" bind:value={extraRoots} spellcheck="false"
                            placeholder={'\\\\NAS\\home\\Photos\nD:\\Footage'}></textarea>
                  {#if settingMeta('ingest.extra_roots')}<span class="srctag">{sourceLabel[settingMeta('ingest.extra_roots').source]}</span>{/if}
                </div>
              </div>
              <div class="frow"><span></span>
                <div class="setctl">
                  <button class="ak-btn" on:click={() => saveSetting({ 'ingest.extra_roots': extraRoots.split('\n').map((x) => x.trim()).filter(Boolean).join('; ') })} disabled={settingsBusy}>{$t('儲存')}</button>
                  <button class="ak-btn" on:click={() => resetSettingKey('ingest.extra_roots')} disabled={settingsBusy}>{$t('重設')}</button>
                  {#if settingsMsg}<span class="setmsg">{settingsMsg}</span>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('自動監看的資料夾與記憶卡（每行一個）')}</Mono>
                <div class="setctl">
                  <textarea class="ak-input" rows="3" bind:value={watchRoots} spellcheck="false"
                            placeholder={'~/Movies/inbox\n/Volumes/SDCARD*'}></textarea>
                  {#if settingMeta('watch.roots')}<span class="srctag">{sourceLabel[settingMeta('watch.roots').source]}</span>{/if}
                </div>
              </div>
              <div class="frow"><span></span>
                <div class="setctl">
                  <button class="ak-btn" on:click={() => saveSetting({ 'watch.roots': watchRoots.split('\n').map((x) => x.trim()).filter(Boolean).join('; ') })} disabled={settingsBusy}>{$t('儲存')}</button>
                  <button class="ak-btn" on:click={() => resetSettingKey('watch.roots')} disabled={settingsBusy}>{$t('重設')}</button>
                  <span class="setmsg">{$t('監看程式必須另行啟動，僅填寫此欄不會自動匯入。啟動後，新檔案放入上述資料夾，或插入名稱符合的記憶卡時，就會自動匯入。記憶卡路徑的最後一段請使用 *（例如 /Volumes/*）；變更此清單後，必須重新啟動監看程式。以原始碼安裝的版本，可在 Mac 上設為登入時自動啟動：')}<code>python watch_launchd.py install --from-settings</code></span>
                </div>
              </div>
            </div>
          </section>
        {:else if section === 'transcription'}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('品質與語言')}</Eyebrow>
              <div class="ak-display fstitle">{$t('轉錄')}</div>
              <div class="fsdesc">{$t('轉錄品質與語言在每次匯入時選擇。此處列出可選項目與目前的預設值。')}</div>
            </div>
            {#if engines}
              <div class="frows">
                <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('品質')}</Mono>
                  <div class="chips">
                    {#each engines.whisper_modes as m}
                      <span class="chip" class:chipon={m.mode === engines.default_mode}>{$presetName(m)}{m.mode === engines.default_mode ? ' ●' : ''}</span>
                    {/each}
                  </div>
                </div>
                <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('語言')}</Mono>
                  <div class="chips">
                    {#each engines.languages as l}<span class="chip">{l.label} · {l.code}</span>{/each}
                  </div>
                </div>
                <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('目前預設值')}</Mono><Mono style="font-size:12px;color:var(--ink);">{$presetName(engines.whisper_modes.find((m) => m.mode === engines.default_mode))} · {$t('語言')} {engines.default_language || DEFAULT_LANG_LABEL}</Mono></div>
              </div>
            {:else}
              <span class="pend">{$t('無法讀取轉錄選項：arkiv 服務未回應。')}</span>
            {/if}
          </section>
        {:else if section === 'vision'}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('AI 模型')}</Eyebrow>
              <div class="ak-display fstitle">{$t('畫面描述')}</div>
              <div class="fsdesc">{$t('選擇用於分析畫面並產生描述與標籤的 AI 模型。每次匯入都使用此設定。')}</div>
            </div>
            <div class="frows">
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('模型')}</Mono>
                <div class="setctl">
                  <input class="ak-input" bind:value={visModel} placeholder="qwen2.5vl:7b" spellcheck="false" />
                  {#if settingMeta('vision.model')}<span class="srctag">{sourceLabel[settingMeta('vision.model').source]}</span>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('模型伺服器網址（OpenAI 相容）')}</Mono>
                <div class="setctl">
                  <input class="ak-input" bind:value={visBaseUrl} placeholder={$t('留空則使用 Ollama · 例如 http://127.0.0.1:8010/v1')} spellcheck="false" />
                  {#if settingMeta('vision.base_url')}<span class="srctag">{sourceLabel[settingMeta('vision.base_url').source]}</span>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('上下文長度（num_ctx）')}</Mono>
                <div class="setctl">
                  <input class="ak-input num" type="number" min="512" max="131072" bind:value={visNumCtx} />
                  {#if settingMeta('vision.num_ctx')}<span class="srctag">{sourceLabel[settingMeta('vision.num_ctx').source]}</span>{/if}
                </div>
              </div>
              <div class="frow"><span></span>
                <div class="setctl">
                  <button class="ak-btn" on:click={() => saveSetting({ 'vision.model': visModel, 'vision.base_url': visBaseUrl.trim(), 'vision.num_ctx': Number(visNumCtx) })} disabled={settingsBusy}>{$t('儲存為素材庫預設值')}</button>
                  <button class="ak-btn" on:click={() => { resetSettingKey('vision.model'); resetSettingKey('vision.base_url'); resetSettingKey('vision.num_ctx') }} disabled={settingsBusy}>{$t('重設')}</button>
                  {#if settingsMsg}<span class="setmsg">{settingsMsg}</span>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('標籤詞庫 · 可信度')}</Mono><span class="pend">{$t('尚未開放設定')}</span></div>
            </div>
          </section>
        {:else if section === 'export'}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('匯出')}</Eyebrow>
              <div class="ak-display fstitle">{$t('匯出預設值')}</div>
              <div class="fsdesc">{$t('字幕行寬適用於所有 SRT 與 VTT 匯出。「預設匯出資料夾」僅在透過 API 匯出中繼資料（CSV）且未指定位置時使用；在 arkiv 介面匯出的檔案，一律儲存至一般的下載位置，不受此設定影響。')}</div>
            </div>
            <div class="frows">
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('預設匯出資料夾（API）')}</Mono>
                <div class="setctl">
                  <input class="ak-input" bind:value={expDir} placeholder="~/Desktop/arkiv-exports" spellcheck="false" />
                  {#if settingMeta('export.default_dir')}<span class="srctag">{sourceLabel[settingMeta('export.default_dir').source]}</span>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('字幕行寬（中文字數）')}</Mono>
                <div class="setctl">
                  <input class="ak-input" type="number" min="8" max="40" bind:value={subMaxCjk}
                         title={$t('每行字幕的中文字數上限（英文字母與數字以 1/3 字計算），預設值為 14')} />
                  {#if settingMeta('export.subtitle_max_cjk')}<span class="srctag">{sourceLabel[settingMeta('export.subtitle_max_cjk').source]}</span>{/if}
                </div>
              </div>
              <div class="frow"><span></span>
                <div class="setctl">
                  <button class="ak-btn" on:click={() => saveSetting({ 'export.default_dir': expDir, 'export.subtitle_max_cjk': Number(subMaxCjk) })} disabled={settingsBusy}>{$t('儲存')}</button>
                  <button class="ak-btn" on:click={() => { resetSettingKey('export.default_dir'); resetSettingKey('export.subtitle_max_cjk') }} disabled={settingsBusy}>{$t('重設')}</button>
                  {#if settingsMsg}<span class="setmsg">{settingsMsg}</span>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('EDL 影格率 · Drop-frame')}</Mono><span class="pend">{$t('依各素材的影格率與時間碼；多支素材合併為單一時間軸時，以第一支素材為準')}</span></div>
            </div>
          </section>
        {:else if section === 'storage'}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('Proxy · 快取 · 用量')}</Eyebrow>
              <div class="ak-display fstitle">{$t('儲存空間 · Proxy')}</div>
              <div class="fsdesc">{$t('顯示播放用 proxy 的建立數量、快取用量、各語言的總長度，以及各格式的檔案大小。')}</div>
            </div>
            <div class="frows">
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('播放用 proxy')}</Mono>
                {#if proxy}<Mono style="font-size:12px;color:var(--ink);">{$t('已建立 {n}/{total}', { n: proxy.proxied, total: proxy.total })} · {proxy.size_mb} MB</Mono>{:else}<Mono dim style="font-size:12px;">—</Mono>{/if}
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('批次建立 proxy')}</Mono>
                <div class="proxyctl">
                  <button class="ak-btn" on:click={runProxyBuild} disabled={proxyBusy} title={$t('供 arkiv 播放的小型檔案。無法直接播放的素材，匯入時會自動建立 proxy；此處則為所有尚無 proxy 的素材建立，包含可直接播放的素材。')}>{proxyBusy ? $t('排入佇列中…') : $t('建立尚缺的 proxy')}</button>
                  {#if proxyMsg}<Mono dim style="font-size:10.5px;">{proxyMsg}</Mono>{/if}
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('各語言長度')}</Mono>
                {#if durLang && durLang.length}<Mono style="font-size:12px;color:var(--ink);">{durLang.slice(0, 4).map((d) => `${d.lang} ${hms(d.total_s)}`).join(' · ')}</Mono>{:else}<Mono dim style="font-size:12px;">—</Mono>{/if}
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('各格式的檔案大小')}</Mono>
                {#if sizeExt && sizeExt.length}<Mono style="font-size:12px;color:var(--ink);">{sizeExt.slice(0, 4).map((s) => `${s.ext || '?'} ${mb(s.total_mb)}`).join(' · ')}</Mono>{:else}<Mono dim style="font-size:12px;">—</Mono>{/if}
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('快取')}</Mono>
                <div class="proxyctl">
                  <Mono style="font-size:12px;color:var(--ink);">{mb(clearableMb)}</Mono>
                  <button class="ak-btn" on:click={() => runClearCache('app')} disabled={cacheBusy} title={$t('波形圖將在下次開啟素材時重新產生')}>{$t('清除波形圖')}</button>
                  <button class="ak-btn" on:click={askClearAll} disabled={cacheBusy}>{$t('全部清除')}</button>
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
                  <div class="pstarttitle">{$t('若要開始使用 arkiv，請回到素材庫頁面，按右上角的「＋ 匯入」')}</div>
                  <div class="pstartsub">{$t('素材無法從此頁匯入。請在匯入頁選擇素材所在的資料夾；arkiv 只會建立索引，不會移動檔案。')}</div>
                </div>
                <button class="ak-btn ak-btn--primary" on:click={() => push('/ingest-setup')}>{$t('＋ 匯入')}</button>
              </div>
            {/if}
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('授權')}</Eyebrow>
            </div>
            <div class="lic" data-testid="licence">
              <div class="lictier"><span class="liclabel">{describeTier(entitlement).label}</span><span class="licdetail">{describeTier(entitlement).detail}</span></div>
              {#if entitlement?.licence_problem}<div class="licprob">{$t('授權檔無效：{problem}', { problem: entitlement.licence_problem })}</div>{/if}
              <div class="vctl">
                <input type="file" accept=".json,application/json" bind:this={licInput} on:change={importLicence} hidden />
                <button class="ak-btn" on:click={() => licInput.click()} disabled={licBusy}>{$t('匯入授權檔…')}</button>
                {#if licMsg}<Mono dim style="font-size:11px;">{licMsg}</Mono>{/if}
              </div>
              <div class="paddnote">{$t('請選擇購買後收到的 ')}<code>arkiv-licence-….json</code>{$t('。授權在此電腦離線驗證，不需要網路連線；檔案儲存在 ')}<code>~/.arkiv/pro-license.json</code>{$t('。')}</div>
            </div>
            <div class="vdiv"></div>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('專案清單')}</Eyebrow>
              <div class="ak-display fstitle">{$t('專案')}</div>
              <div class="fsdesc">{$t('若其他位置已有 arkiv 素材庫（例如另一顆硬碟或 NAS），可在此加入清單，以便進行跨專案搜尋（需要 Pro 授權）。一個專案對應一個素材庫資料夾。')}<br /><strong>{$t('此處不會建立新的素材庫，也不會匯入素材')}</strong>{$t('。若要加入素材，請回到素材庫頁面，按右上角的「＋ 匯入」。')}</div>
              <details class="pdetails">
                <summary>{$t('技術資訊')}</summary>
                <div>{$t('清單儲存在 ')}<code>~/.arkiv-projects.json</code>{$t('；狀態取自 ')}<code>/api/projects/health</code>{$t('。此清單用於跨專案搜尋，精選集也以其中的名稱標示素材來源。arkiv 一次只開啟一個素材庫：在桌面版可由側邊欄切換；在瀏覽器中使用時，必須以另一個素材庫的路徑重新啟動 arkiv 服務（')}<code>ARKIV_PROJECT_ROOT</code>{$t('）。')}</div>
              </details>
            </div>

            <div class="pactive">
              <span class="pactlabel">{$t('目前開啟')}</span>
              <span class="pactname">{stats?.project_registered_name || stats?.project || '—'}</span>
              {#if stats && !stats.project_registered_name}<span class="pactwarn" title={$t('目前開啟的素材庫不在下方的專案清單中。瀏覽與搜尋不受影響，但無法將其素材加入精選集。')}>{$t('不在專案清單')}</span>{/if}
            </div>
            <div class="pacthint">{$t('此為 arkiv 目前開啟的素材庫。在下表新增或移除其他素材庫，不影響此列。')}</div>

            <div class="ptable">
              <div class="phead"><span>{$t('名稱')}</span><span>{$t('路徑')}</span><span>{$t('上次索引')}</span><span>{$t('狀態')}</span><span></span></div>
              {#each projects as p}
                <div class="prow" class:pcurrent={!!stats?.project_registered_name && p.name === stats.project_registered_name}>
                  <span class="pname">{p.name}{#if !!stats?.project_registered_name && p.name === stats.project_registered_name}<span class="pdot" title={$t('目前開啟')}>●</span>{/if}</span>
                  <span class="ppath" title={p.path}>{p.path}</span>
                  <Mono dim style="font-size:10.5px;">{shortDate(localTime(p.last_indexed_at))}</Mono>
                  <span class="phealth" class:ok={projHealth[p.name] === 'ok'} title={projHealth[p.name] || ''}>{healthLabel(projHealth[p.name])}</span>
                  <button class="vx" on:click={() => askDelProj(p.name)} disabled={projBusy} title={$t('移除')} aria-label={$t('移除')}>✕</button>
                </div>
              {/each}
              {#if !projects.length}<div class="vempty">{$t('專案清單是空的。若不使用精選集與跨專案搜尋，可保持空白。')}</div>{/if}
            </div>

            <div class="vdiv"></div>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('加入既有素材庫')}</Eyebrow>
            </div>
            <div class="paddrow">
              <input class="vin" bind:value={newName} placeholder={$t('專案名稱')} />
              <input class="vin" bind:value={newPath} placeholder={$t('素材庫資料夾路徑（內含 .arkiv/）')} />
              <input class="vin" bind:value={newTags} placeholder={$t('標籤（以逗號分隔，選填）')} />
            </div>
            <div class="vctl">
              <button class="ak-btn" on:click={addProj} disabled={projBusy}>+ {$t('加入清單')}</button>
              <button class="ak-btn" on:click={syncProj} disabled={projBusy}>{$t('更新索引時間')}</button>
              {#if projMsg}<Mono dim={!projErr} style="font-size:11px;">{projErr ? '⚠ ' : ''}{projMsg}</Mono>{/if}
            </div>
            <div class="paddnote">{$t('在此加入既有的 arkiv 素材庫資料夾（必須包含 ')}<code>.arkiv/</code>{$t('）。若為一般素材資料夾，請按「＋ 匯入」。')}</div>
          </section>
        {:else}
          <section>
            <div class="fshead">
              <Eyebrow style="margin-bottom:4px;">{$t('執行狀態')}</Eyebrow>
              <div class="ak-display fstitle">{$t('系統')}</div>
            </div>
            <div class="frows">
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('版本')}</Mono><Mono style="font-size:12px;color:var(--ink);">arkiv {VERSION}</Mono></div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('arkiv 服務')}</Mono>
                {#if sys === 'loading'}<Mono dim style="font-size:12px;">{$t('檢查中…')}</Mono>
                {:else if sys === 'ok'}<Mono style="font-size:12px;color:var(--ink);"><span class="livedot">●</span> {$t('已連線')}</Mono>
                {:else}<Mono style="font-size:12px;color:var(--ink);">⚠ {$t('無法連線')}</Mono>{/if}
              </div>
              {#if sys === 'ok' && stats}
                <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('素材庫')}</Mono><Mono style="font-size:12px;color:var(--ink);">{$t('{n} 支素材 · {gb} GB', { n: stats.total, gb: Math.round((stats.total_size_mb || 0) / 1024) })}</Mono></div>
                <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('磁碟')}</Mono>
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
                      {#if $updateState.newer}<a class="ak-btn" href={RELEASES_PAGE} target="_blank" rel="noreferrer">{$t('前往下載頁')}</a>{/if}
                    </div>
                    <div class="paddnote">{$t('預設不檢查。選擇「每天檢查」後，arkiv 執行期間每天最多向 GitHub 查詢一次最新版號。僅查詢版號，不會自動下載，也不會傳送素材或使用紀錄。')}</div>
                  </div>
                </div>
              {/if}
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('隱私')}</Mono><Mono dim style="font-size:11.5px;">{$t('素材都在此電腦上處理，不會傳送到外部，但有兩種例外：AI 模型設定為使用其他伺服器，或允許雲端 AI 透過 MCP 讀取素材庫。')}</Mono></div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('首次設定')}</Mono>
                <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
                  <button class="ak-btn" on:click={() => api.setupReset().then(() => (window.location.hash = '#/setup')).catch((e) => (diagMsg = e.message))}>{$t('重新執行首次設定')}</button>
                </div>
              </div>
              <div class="frow"><Mono dim style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">{$t('回報問題')}</Mono>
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
  .artboard { width: 100%; max-width: 1920px; height: var(--win-h); background: var(--bg); color: var(--ink); position: relative; overflow: hidden; margin: 0 auto; }
  .scrim { position: absolute; inset: 0; background: rgba(10, 10, 12, 0.55); }

  .modal { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); width: min(960px, calc(var(--win-w) - 32px)); height: min(640px, calc(var(--win-h) - 32px)); background: var(--bg); box-shadow: inset 0 0 0 1px var(--invert); display: grid; grid-template-rows: 56px 1fr; }
  .mhead { display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid var(--invert); padding: 0 24px; }
  .mtitle { display: flex; align-items: baseline; gap: 16px; }
  .mtitlebig { font-size: 22px; letter-spacing: -0.03em; line-height: 1; color: var(--ink); }
  .mclose { font-family: var(--ak-mono); font-size: 11px; letter-spacing: 0.08em; text-transform: uppercase; background: transparent; border: none; color: var(--ink-2); cursor: pointer; padding: 0; min-height: 24px; }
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
  .frow { display: grid; grid-template-columns: minmax(80px, 140px) 1fr; align-items: center; gap: 16px; }
  .seg { display: flex; border: 1px solid var(--rule); width: fit-content; }
  .segsep { width: 1px; background: var(--rule); }
  .segbtn { font-family: var(--ak-mono); font-size: 10.5px; letter-spacing: 0.06em; text-transform: uppercase; padding: 5px 12px; background: transparent; color: var(--ink-2); border: none; cursor: pointer; line-height: 1; font-weight: 400; min-height: 24px; white-space: nowrap; }
  .segbtn.on { background: var(--invert); color: var(--invert-ink); font-weight: 700; }
  .pend { font-family: var(--ak-mono); font-size: 9.5px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--quiet-2); border: 1px dashed var(--rule-hi); padding: 2px 7px; width: fit-content; }
  .livedot { color: var(--cyan); font-size: 9px; }
  /* G5②③ settings controls */
  .setctl { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .setctl .ak-input { min-width: 220px; }
  .setctl .ak-input.num { min-width: 110px; }
  .setmsg { font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.04em; color: var(--ink-2); }
  .srctag { font-family: var(--ak-mono); font-size: 9px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--quiet-2); border: 1px solid var(--rule); padding: 1px 6px; justify-self: start; }
  .srctag.srcset { color: var(--ink); border-color: var(--rule-hi); }
  .settbl { display: flex; flex-direction: column; border: 1px solid var(--rule); }
  .settbl-h, .settbl-r { display: grid; grid-template-columns: 1.6fr 1.4fr 0.7fr 32px; align-items: center; gap: 10px; padding: 7px 10px; }
  .settbl-h { font-family: var(--ak-mono); font-size: 9px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--quiet-2); border-bottom: 1px solid var(--rule); }
  .settbl-r { border-bottom: 1px solid var(--rule-lo, var(--rule)); }
  .settbl-r:last-child { border-bottom: none; }
  .setk { font-family: var(--ak-mono); font-size: 11px; color: var(--ink-2); }
  .setv { font-family: var(--ak-mono); font-size: 11px; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .proxyctl { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .scalectl { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  .scalerange { width: 180px; height: 24px; margin: 0; accent-color: var(--invert); cursor: pointer; }

  /* correction dictionary (Phase 9.6c) */
  .vrules { display: flex; flex-direction: column; gap: 6px; margin-bottom: 14px; }
  .vhead, .crow { display: grid; grid-template-columns: 1fr 1fr 88px 36px 36px 28px; align-items: center; gap: 8px; }
  .vhead { font-family: var(--ak-mono); font-size: 9px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--quiet-2); padding: 0 2px; }
  .vhead span { text-align: center; }
  .vhead span:nth-child(1), .vhead span:nth-child(2) { text-align: left; }
  .vin { font-family: inherit; font-size: 13px; color: var(--ink); background: transparent; border: 1px solid var(--rule); padding: 6px 9px; outline: none; }
  .vin:focus-visible, .vsel:focus-visible { border-color: var(--ink); }
  .vin:focus { border-color: var(--invert); }
  .vin::placeholder { color: var(--quiet); opacity: 1; }
  .vsel { font-family: var(--ak-mono); font-size: 10.5px; color: var(--ink); background: transparent; border: 1px solid var(--rule); padding: 5px 4px; outline: none; }
  .vcell { display: flex; align-items: center; justify-content: center; min-height: 24px; cursor: pointer; }
  .vcb { margin: 0; accent-color: var(--invert); cursor: pointer; }
  .vx { background: transparent; border: none; color: var(--quiet); cursor: pointer; font-size: 12px; padding: 4px; min-width: 24px; min-height: 24px; }
  .vx:hover { color: var(--ink); }
  .vempty { font-size: 12px; color: var(--quiet); padding: 8px 2px; }
  .vctl { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 4px; }
  .vchk { display: flex; align-items: center; min-height: 24px; gap: 6px; font-size: 11.5px; color: var(--ink-2); cursor: pointer; }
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
  .pdetails summary { cursor: pointer; line-height: 24px; font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--quiet-2); }
  .pdetails div { margin-top: 4px; }
  .paddnote { font-size: 11px; color: var(--quiet); margin-top: 8px; line-height: 1.5; max-width: 520px; }
  /* G5 project registry table */
  .ptable { display: flex; flex-direction: column; gap: 6px; margin-bottom: 14px; }
  .phead, .prow { display: grid; grid-template-columns: 1.2fr 2fr 78px 64px 28px; align-items: center; gap: 10px; }
  .phead { font-family: var(--ak-mono); font-size: 9px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--quiet-2); padding: 0 2px; }
  .prow { padding: 5px 2px; border-bottom: 1px solid var(--rule); }
  .pname { font-size: 13px; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ppath { font-family: var(--ak-mono); font-size: 10.5px; color: var(--quiet); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .phealth { font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.04em; text-transform: uppercase; color: var(--quiet-2); }
  .phealth.ok { color: var(--ink-2); }
  .paddrow { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
  .paddrow .vin { min-width: 0; flex: 1.2 1 130px; }
  .paddrow .vin:nth-child(2) { flex: 2 1 220px; }
  .paddrow .vin:nth-child(3) { flex: 1.4 1 150px; }
  .pactive { display: flex; align-items: baseline; gap: 8px; margin-bottom: 4px; }
  .pactlabel { font-family: var(--ak-mono); font-size: 9px; letter-spacing: 0.08em; color: var(--quiet-2); text-transform: uppercase; }
  .pactname { font-size: 13px; color: var(--ink); }
  .pactwarn { font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.04em; color: var(--quiet-2); text-transform: uppercase; }
  .pacthint { font-size: 11px; color: var(--quiet); margin-bottom: 10px; line-height: 1.5; }
  .prow.pcurrent .pname { font-weight: 600; }
  .pdot { color: var(--ink); font-size: 9px; margin-left: 5px; vertical-align: middle; }
  .lic { margin-bottom: 8px; }
  .lictier { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; margin-bottom: 8px; }
  .liclabel { font-family: var(--ak-mono); font-size: 11px; letter-spacing: 0.1em; text-transform: uppercase; color: var(--ink); border: 1px solid var(--rule-hi); padding: 3px 8px; }
  .licdetail { font-size: 12.5px; color: var(--ink-2); }
  .licprob { font-size: 12px; color: var(--ink); margin-bottom: 8px; }
</style>
