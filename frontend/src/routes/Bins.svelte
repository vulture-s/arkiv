<!-- 精選集 (cross-library bins) — persistent named selections that reference clips
     scattered across MULTIPLE registered projects. Originals never move; a bin is
     pure reference (cross-library is read-only). Each item shows a reachability
     badge (✓ / ⚠ 庫離線 / ✗ 檔案不在 …) so a moved/offline source is never
     silently trusted. Rows are read-only — the clip lives in another project's DB,
     so this server can't stream/open it. Add items from the search screen's
     "加入精選集". Copy-into-project (the payoff) lands in the next PR. -->
<script>
  import { onMount } from 'svelte'
  import * as api from '../lib/api.js'
  import ArkivLogo from '../lib/ArkivLogo.svelte'
  import PageBar from '../lib/PageBar.svelte'
  import Mono from '../lib/Mono.svelte'
  import ConfirmDialog from '../lib/ConfirmDialog.svelte'
  import Eyebrow from '../lib/Eyebrow.svelte'
  import Thumb from '../lib/Thumb.svelte'
  import { pushToast } from '../lib/toast.js'
  import { createCopyTracker } from '../lib/binCopy.js'
  import { resolvedTheme } from '../lib/prefs.js'
  import { t } from '../lib/i18n.js'

  $: theme = $resolvedTheme
  let bins = []
  // null = not loaded yet / loaded; string = the last load failed (shown in the
  // list instead of 尚無精選集, which read as "you have none").
  let loadErr = null
  let delAsk = null // {id, name} while the delete confirm is open
  let activeId = null
  let detail = null // { id, name, item_count, reachable, items:[{project_name, media_id, filename, status}] }
  let loading = false
  let newName = ''

  // status → { label, sev }. sev: ok | warn | bad. Drives the badge colour.
  $: STATUS = {
    ok: { label: '✓', sev: 'ok' },
    project_unregistered: { label: $t('不在專案清單'), sev: 'warn' },
    db_missing: { label: $t('素材庫無索引'), sev: 'warn' },
    chroma_missing: { label: $t('無語意搜尋索引'), sev: 'warn' },
    nas_unmounted: { label: $t('素材庫離線'), sev: 'warn' },
    path_not_found: { label: $t('找不到素材庫'), sev: 'bad' },
    inaccessible: { label: $t('無法存取'), sev: 'warn' },
    timeout: { label: $t('逾時'), sev: 'warn' },
    row_missing: { label: $t('已從素材庫刪除'), sev: 'bad' },
    // 這個 id 現在是另一支素材了（SQLite 會把刪掉的 id 發給下一次匯入）。
    // 是壞的一種，不是「找不到」——標成 bad，並在 title 說清楚。
    id_reused: { label: $t('對應至其他素材'), sev: 'bad' },
    file_missing: { label: $t('找不到原始檔'), sev: 'bad' },
    error: { label: $t('錯誤'), sev: 'warn' },
  }
  $: badge = (s) => STATUS[s] || { label: s || '?', sev: 'warn' }

  // group a bin's items by project_name for display
  $: groups = (() => {
    if (!detail) return []
    const by = new Map()
    for (const it of detail.items || []) {
      if (!by.has(it.project_name)) by.set(it.project_name, { name: it.project_name, items: [] })
      by.get(it.project_name).items.push(it)
    }
    return [...by.values()]
  })()

  async function loadBins() {
    try {
      const r = await api.getBins()
      loadErr = null
      bins = r.bins || []
      if (!activeId && bins.length) select(bins[0].id)
      else if (activeId && !bins.find((b) => b.id === activeId)) { activeId = null; detail = null }
    } catch (e) { loadErr = e.message; pushToast($t('精選集讀取失敗：{msg}', { msg: e.message }), 'error') }
  }

  async function select(id) {
    activeId = id
    // A rename in progress belongs to the bin it was started on. Left set, it
    // carried over: ✎ on bin A, click bin B, Enter → B was renamed to A's name.
    renaming = false
    renameVal = ''
    detail = null
    loading = true
    try {
      const d = await api.getBin(id)
      // round-5 #35: ignore a stale response — if the user clicked another bin
      // while this one's (slow NAS) detail was in flight, activeId has moved on and
      // assigning would show bin A's items under bin B (and mutations would hit the
      // wrong bin). Mirrors MainLive.fetchDetail's guard.
      if (activeId === id) detail = d
    } catch (e) {
      if (activeId === id) { pushToast($t('精選集讀取失敗：{msg}', { msg: e.message }), 'error'); detail = null }
    }
    if (activeId === id) loading = false
  }

  async function create() {
    const name = newName.trim()
    if (!name) return
    try {
      const b = await api.createBin(name)
      newName = ''
      await loadBins()
      select(b.id)
      pushToast($t('已建立精選集「{name}」', { name }))
    } catch (e) { pushToast($t('建立失敗：{msg}', { msg: e.message }), 'error') }
  }

  async function removeItem(it) {
    // round-5 #35 (codex): act on the bin currently SHOWN (detail.id), and ignore
    // the response if the user switched bins mid-removal — else the old bin's
    // updated detail renders under the newer selection.
    const id = detail && detail.id
    if (!id) return
    try {
      const d = await api.removeBinItem(id, it.project_name, it.media_id)
      if (activeId === id) detail = d
      loadBins() // refresh counts
    } catch (e) { pushToast($t('移除失敗：{msg}', { msg: e.message }), 'error') }
  }

  // ── copy-into-project dialog ──
  let copyOpen = false
  let copyMode = 'reference' // reference | copy
  let destKind = 'new' // new | existing
  let destPath = ''
  let destName = ''
  let existingProj = ''
  let projList = []
  let fastMode = false // skip vision + embedding (clips are already analysed in source)
  let copyRunning = false
  let copyLog = []
  let copySummary = null

  async function openCopy() {
    copyOpen = true
    copyLog = []; copySummary = null
    try { projList = (await api.getProjects()).projects || [] } catch (e) { projList = [] }
    if (!existingProj && projList.length) existingProj = projList[0].name
  }

  function _pushLog(line) { copyLog = [...copyLog.slice(-80), line] }

  // Event → log line + final verdict live in lib/binCopy.js (node:test-pinned):
  // an index pass skipped as "busy", a non-zero ingest exit, a refused
  // registration or a stream cut off before `done` all used to read as success
  // (audit 2026-10-09 K1).
  let copyTracker = null
  function handleCopyEvent(ev) {
    const line = copyTracker.handle(ev)
    if (line) _pushLog(line)
    if (ev && ev.type === 'done') copySummary = ev.summary
  }

  async function runCopy() {
    const body = { mode: copyMode, create_new: destKind === 'new', skip_vision: fastMode, no_embed: fastMode }
    if (destKind === 'new') {
      if (!destPath.trim()) { pushToast($t('請填寫新專案的路徑'), 'error'); return }
      body.dest = destPath.trim()
      if (destName.trim()) body.dest_name = destName.trim()
    } else {
      if (!existingProj) { pushToast($t('請選擇目的地專案'), 'error'); return }
      body.dest = existingProj
    }
    // round-5 #35 (codex): copy the bin whose detail is OPEN (detail.id), not
    // whichever bin happens to be active at click time.
    const binId = detail && detail.id
    if (!binId) { pushToast($t('請先選擇精選集'), 'error'); return }
    copyRunning = true; copyLog = []; copySummary = null
    copyTracker = createCopyTracker()
    try {
      const res = await api.copyBin(binId, body)
      const reader = res.body.getReader()
      const dec = new TextDecoder()
      let buf = ''
      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buf += dec.decode(value, { stream: true })
        let nl
        while ((nl = buf.indexOf('\n')) >= 0) {
          const line = buf.slice(0, nl).trim()
          buf = buf.slice(nl + 1)
          if (line) { try { handleCopyEvent(JSON.parse(line)) } catch (e) { /* skip */ } }
        }
      }
      const out = copyTracker.outcome()
      pushToast(out.msg, out.kind)
      loadBins(); select(binId)
    } catch (e) { pushToast($t('複製失敗：{msg}', { msg: e.message }), 'error') }
    copyRunning = false
  }

  let renaming = false
  let renameVal = ''
  function startRename() { renameVal = detail.name; renaming = true }
  async function saveRename() {
    // round-5 #35 (codex): rename the bin being edited (detail.id), not whichever
    // bin is active if the user switched selection while the rename box was open.
    const binId = detail && detail.id
    const name = renameVal.trim()
    if (!binId || !name || name === detail.name) { renaming = false; return }
    try {
      await api.renameBin(binId, name)
      renaming = false
      await loadBins(); await select(binId)
      pushToast($t('已重新命名'))
    } catch (e) { pushToast($t('重新命名失敗：{msg}', { msg: e.message }), 'error') }
  }

  // Was the browser's native confirm() — the only one in an app that already has
  // a styled ConfirmDialog.
  function del(id, name) { delAsk = { id, name } }
  async function doDel() {
    const { id } = delAsk
    try {
      await api.deleteBin(id)
      if (activeId === id) { activeId = null; detail = null }
      await loadBins()
      pushToast($t('已刪除精選集'))
    } catch (e) { pushToast($t('刪除失敗：{msg}', { msg: e.message }), 'error') }
    finally { delAsk = null }
  }

  onMount(loadBins)
</script>

<ConfirmDialog open={!!delAsk} danger title={$t('要刪除精選集「{name}」嗎？', { name: delAsk?.name || '' })}
  message={$t('僅刪除此清單，原始素材不受影響。')} confirmLabel={$t('刪除')}
  on:cancel={() => (delAsk = null)} on:confirm={doDel} />

<div class="artboard" data-theme={theme}>
  <PageBar title={$t('精選集')}>
    <a class="ak-btn" href="#/search-live">{$t('⌕ 搜尋並加入素材')}</a>
  </PageBar>

  <div class="body">
    <!-- left: bin list + create -->
    <aside class="side">
      <Eyebrow style="margin-bottom:10px;">{$t('精選集 · 跨素材庫')}</Eyebrow>
      <div class="createrow">
        <input class="ak-input newname" placeholder={$t('新精選集名稱…')} bind:value={newName}
               on:keydown={(e) => e.key === 'Enter' && create()} />
        <button class="ak-btn" on:click={create} title={$t('新增精選集')} aria-label={$t('新增精選集')}>＋</button>
      </div>
      <div class="binlist">
        {#each bins as b (b.id)}
          <button class="binrow" class:on={activeId === b.id} on:click={() => select(b.id)}>
            <span class="bname">{b.name}</span>
            <Mono dim style="font-size:10px;">{b.item_count}</Mono>
          </button>
        {/each}
        {#if loadErr}
          <div class="loaderr">
            <Mono style="font-size:10.5px;display:block;">⚠ {$t('精選集讀取失敗：{msg}', { msg: loadErr })}</Mono>
            <button class="ak-btn retry" on:click={loadBins}>{$t('重試')}</button>
          </div>
        {:else if !bins.length}
          <Mono dim style="font-size:10.5px;display:block;padding:8px 2px;">{$t('尚無精選集。請在上方新增，或在素材庫、搜尋頁選取素材後加入。')}</Mono>
        {/if}
      </div>
    </aside>

    <!-- right: active bin detail -->
    <main class="detail">
      {#if !detail}
        <div class="empty">{bins.length ? $t('選擇精選集') : $t('精選集是手動挑選的清單，可以跨素材庫。請在搜尋結果或素材庫選取素材後加入。')}</div>
      {:else}
        <div class="dhead">
          {#if renaming}
            <!-- the rename field intentionally focuses when it opens (inline-edit UX) -->
            <!-- svelte-ignore a11y-autofocus -->
            <input class="ak-input renameinput" bind:value={renameVal} autofocus
                   on:keydown={(e) => { if (e.key === 'Enter') saveRename(); if (e.key === 'Escape') renaming = false }} />
            <button class="ak-btn" on:click={saveRename}>{$t('儲存')}</button>
          {:else}
            <div class="ak-display dname">{detail.name}</div>
            <button class="ak-btn renamebtn" title={$t('重新命名')} aria-label={$t('重新命名')} on:click={startRename}>✎</button>
          {/if}
          <Mono dim style="font-size:10.5px;">{$t('{reachable}/{total} 可讀取', { reachable: detail.reachable, total: detail.item_count })}</Mono>
          <div class="grow"></div>
          {#if detail.item_count}
            <button class="ak-btn ak-btn--primary" on:click={openCopy}>{$t('加入專案 →')}</button>
          {/if}
          <button class="ak-btn danger" on:click={() => del(detail.id, detail.name)}>{$t('刪除精選集')}</button>
        </div>

        {#if copyOpen}
          <div class="copypanel">
            <div class="cprow">
              <Mono dim style="font-size:10px;letter-spacing:0.08em;">{$t('目的地')}</Mono>
              <label class="radio"><input type="radio" bind:group={destKind} value="new" /> {$t('新專案')}</label>
              <label class="radio"><input type="radio" bind:group={destKind} value="existing" /> {$t('現有專案')}</label>
            </div>
            {#if destKind === 'new'}
              <div class="cprow">
                <input class="ak-input" style="flex:1" placeholder={$t('新專案的資料夾路徑（例如 /Volumes/NAS/新專案）')} bind:value={destPath} />
                <input class="ak-input" style="flex:0 1 160px" placeholder={$t('專案名稱（選填）')} bind:value={destName} />
              </div>
            {:else}
              <div class="cprow">
                <select class="ak-input" style="flex:1" bind:value={existingProj}>
                  {#each projList as p}<option value={p.name}>{p.name}</option>{/each}
                </select>
              </div>
            {/if}
            <div class="cprow">
              <Mono dim style="font-size:10px;letter-spacing:0.08em;">{$t('方式')}</Mono>
              <label class="radio" title={$t('新專案僅記錄原始檔的位置，不複製檔案；仍會產生縮圖與 proxy。原素材庫離線時無法讀取原始檔。')}>
                <input type="radio" bind:group={copyMode} value="reference" /> {$t('參照原始檔（不複製）')}
              </label>
              <label class="radio" title={$t('將檔案複製至新專案並驗證。可單獨攜帶，不受原素材庫離線影響，但會占用額外空間。')}>
                <input type="radio" bind:group={copyMode} value="copy" /> {$t('複製檔案')}
              </label>
            </div>
            <div class="cprow">
              <label class="radio" title={$t('僅重新轉錄，不產生畫面描述，也不建立語意搜尋索引。原素材庫的分析結果不會帶入新專案；如有需要，之後請在新專案中重新處理素材。')}>
                <input type="checkbox" bind:checked={fastMode} /> {$t('快速（僅轉錄，不分析畫面）')}
              </label>
              <div class="grow"></div>
              <button class="ak-btn" on:click={() => (copyOpen = false)} disabled={copyRunning}>{$t('取消')}</button>
              <button class="ak-btn ak-btn--primary" on:click={runCopy} disabled={copyRunning}>
                {copyRunning ? $t('複製中…') : $t('開始複製')}
              </button>
            </div>
            {#if copyLog.length || copySummary}
              <div class="cplog">
                {#each copyLog as l}<div class="cplogline">{l}</div>{/each}
              </div>
            {/if}
            {#if copySummary}
              <div class="cpsummary">
                <Mono style="font-size:11px;font-weight:600;">{$t('完成 → {dest}：{n} 支（{mode}）', { dest: copySummary.dest, n: copySummary.copied, mode: copySummary.mode === 'copy' ? $t('檔案已複製') : $t('參照原始檔') })}</Mono>
                {#if copySummary.index_skipped_busy}
                  <Mono style="font-size:10px;font-weight:600;">{$t('✗ 尚未建立索引：另一項匯入正在進行中，目前無法在目的地專案搜尋這些素材。若方式為「複製檔案」，請稍後在目的地專案重新匯入；若為「參照原始檔」，請稍後重新執行一次。')}</Mono>
                {/if}
                {#if copySummary.skipped.length}
                  <Mono style="font-size:10px;color:var(--ink);">{$t('略過 {n} 支：{list}', { n: copySummary.skipped.length, list: copySummary.skipped.map((s) => s.project_name + '#' + s.media_id + '(' + s.status + ')').join($t('、')) })}</Mono>
                {/if}
              </div>
            {/if}
          </div>
        {/if}

        {#if loading}
          <Mono dim style="font-size:10.5px;">{$t('載入中…')}</Mono>
        {:else if !detail.item_count}
          <div class="empty">{$t('此精選集尚無素材。請至')} <a href="#/search-live">{$t('搜尋頁')}</a> {$t('，將搜尋範圍設為「所有專案」，選取素材後按「加入精選集」。')}</div>
        {:else}
          {#each groups as g (g.name)}
            <section class="rgroup">
              <div class="ghead">
                <Mono dim style="font-size:10px;letter-spacing:0.1em;text-transform:uppercase;">{$t('所屬專案')}</Mono>
                <div class="ak-display gproj">{g.name}</div>
                <Mono dim style="font-size:10.5px;">{g.items.length}</Mono>
                <div class="grow"></div>
                <Mono dim style="font-size:9.5px;letter-spacing:0.08em;" title={$t('素材位於各自的素材庫，此處僅供檢視，無法開啟或播放')}>{$t('唯讀 · 跨素材庫')}</Mono>
              </div>
              <div class="rows">
                {#each g.items as it (it.project_name + ':' + it.media_id)}
                  {@const bd = badge(it.status)}
                  <div class="rrow">
                    <div class="rthumb"><Thumb seed={it.media_id} kind="video" {theme} /></div>
                    <div class="rcontent">
                      <Mono style="font-size:11.5px;font-weight:500;color:var(--ink);">{it.filename || ('#' + it.media_id)}</Mono>
                    </div>
                    <div class="rbadge">
                      <span class="badge {bd.sev}"
                            title={it.status === 'id_reused'
                              ? $t('此編號目前對應另一支素材（加入時為 {file}）', { file: it.filename || '?' })
                              : it.status}>{bd.label}</span>
                    </div>
                    <div class="raction">
                      <button class="ak-btn xbtn" title={$t('從精選集移除（原始檔不受影響）')} aria-label={$t('從精選集移除（原始檔不受影響）')} on:click={() => removeItem(it)}>×</button>
                    </div>
                  </div>
                {/each}
              </div>
            </section>
          {/each}
        {/if}
      {/if}
    </main>
  </div>
</div>

<style>
  .artboard { width: 100%; max-width: 1920px; height: var(--win-h); background: var(--bg); color: var(--ink); display: grid; grid-template-rows: 52px 1fr; overflow: hidden; margin: 0 auto; }
  .grow { flex: 1; }
  .body { display: grid; grid-template-columns: 260px 1fr; min-height: 0; overflow: hidden; }
  .side { border-right: 1px solid var(--rule); padding: 18px 16px; overflow: auto; }
  .createrow { display: flex; gap: 6px; margin-bottom: 12px; }
  .newname { flex: 1; font-size: 12px; }
  .binlist { display: flex; flex-direction: column; gap: 2px; }
  .binrow { display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; text-align: left; padding: 7px 8px; background: transparent; border: 1px solid transparent; cursor: pointer; color: var(--ink-2); }
  .binrow:hover { background: var(--surface-2); }
  .binrow.on { background: var(--surface-2); border-color: var(--rule-hi); color: var(--ink); }
  .bname { font-size: 12.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .detail { padding: 18px 40px; overflow: auto; }
  .dhead { display: flex; align-items: baseline; gap: 12px; margin-bottom: 14px; padding-bottom: 8px; border-bottom: 1px solid var(--rule); }
  .dname { font-size: 22px; letter-spacing: -0.03em; color: var(--ink); }
  .renamebtn { padding: 3px 7px; color: var(--quiet); }
  .renamebtn:hover { color: var(--ink); }
  .renameinput { font-size: 18px; padding: 4px 8px; min-width: 220px; }
  .empty { padding: 40px 16px; font-family: var(--ak-mono); font-size: 11px; color: var(--quiet); text-align: center; letter-spacing: 0.05em; }
  .empty a, .detail a { color: var(--ink-2); }
  .rgroup { margin-bottom: 16px; }
  .ghead { display: flex; align-items: baseline; gap: 12px; margin-bottom: 8px; padding-bottom: 6px; border-bottom: 1px solid var(--rule); }
  .gproj { font-size: 18px; letter-spacing: -0.03em; line-height: 1; color: var(--ink); }
  .rrow { display: grid; grid-template-columns: 100px 1fr 96px 40px; gap: 14px; align-items: center; padding: 5px 0; border-top: 1px solid var(--rule); }
  .rthumb { position: relative; aspect-ratio: 16 / 9; background: var(--surface-2); overflow: hidden; }
  .rcontent { min-width: 0; }
  .rbadge { text-align: right; }
  .badge { font-family: var(--ak-mono); font-size: 9.5px; letter-spacing: 0.05em; padding: 2px 6px; border: 1px solid var(--rule); white-space: nowrap; }
  .badge.ok { color: var(--ink-2); border-color: var(--rule-hi); }
  .badge.warn { color: var(--ink); border: 1px dashed var(--rule-hi); }
  .badge.bad { color: var(--danger); border-color: var(--danger); }
  .raction { display: flex; justify-content: flex-end; }
  .xbtn { padding: 3px 8px; }
  .danger { color: var(--danger); border-color: var(--danger); }
  .danger:hover { background: var(--danger); color: var(--danger-ink); }
  .copypanel { border: 1px solid var(--rule-hi); background: var(--surface-2); padding: 12px 14px; margin-bottom: 16px; display: flex; flex-direction: column; gap: 10px; }
  .cprow { display: flex; align-items: center; gap: 12px; }
  .radio { display: flex; align-items: center; min-height: 24px; gap: 5px; font-family: var(--ak-mono); font-size: 11px; color: var(--ink-2); cursor: pointer; }
  .radio input { cursor: pointer; accent-color: var(--invert); }
  .cplog { max-height: 160px; overflow: auto; background: var(--bg); border: 1px solid var(--rule); padding: 6px 8px; font-family: var(--ak-mono); font-size: 10px; line-height: 1.5; color: var(--ink-2); }
  .cplogline { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .cpsummary { display: flex; flex-direction: column; gap: 2px; padding-top: 4px; }
  .loaderr { display: flex; flex-direction: column; gap: 8px; padding: 8px 2px; }
  .loaderr .retry { align-self: flex-start; font-size: 10.5px; padding: 3px 10px; }
</style>
