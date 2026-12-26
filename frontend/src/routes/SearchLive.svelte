<!-- Search screen wired to LIVE search. Two modes:
     • Current project (default) — same-DB semantic + lexical via /api/media?q=.
     • All projects — cross-project federation via /api/search/all, fanned out
       read-only across every project in ~/.arkiv-projects.json (managed in
       Settings). Federated rows live in OTHER projects' DBs, so this server can't
       stream/thumbnail/open them — they render read-only (no Open, placeholder
       thumb) and grouped by project. Toggle with the facet or arrive with ?all=1
       (the TopBar "All projects" button seeds it). -->
<script>
  import { onMount } from 'svelte'
  import * as api from '../lib/api.js'
  import ArkivLogo from '../lib/ArkivLogo.svelte'
  import PageBar from '../lib/PageBar.svelte'
  import Mono from '../lib/Mono.svelte'
  import Eyebrow from '../lib/Eyebrow.svelte'
  import Thumb from '../lib/Thumb.svelte'
  import { pushToast } from '../lib/toast.js'
  import { resolvedTheme } from '../lib/prefs.js'
  import { resultHref, fmtMatchTime } from '../lib/matchTime.js'
  import { markWords } from '../lib/excerpt.js'
  import { createLineAsker, withMatch } from '../lib/matchLines.js'
  import { t } from '../lib/i18n.js'

  $: theme = $resolvedTheme
  let query = ''
  let state = 'idle' // idle | loading | ok | error
  let err = ''
  let elapsedMs = 0
  // Unified render model: one group in current-project mode, N in federation mode.
  // { name, path, items:[…], count, openable, live }
  let groups = []
  let total = 0
  let offset = 0 // current-project search cursor (how many rows already loaded)
  let fedPerLimit = 50 // federation per-project cap; "Show more" raises it
  $: shown = groups.reduce((a, g) => a + g.items.length, 0)
  // Derived from the project registry when available; neutral label otherwise,
  // so results outside the demo project aren't mislabeled (Codex review P3).
  let projectName = $t('目前專案')

  // Cross-project federation. Off = current project only (/api/media). On = fan out
  // read-only across the registry (/api/search/all). Federation errors (a stalled
  // NAS mount, an unreadable project.db) surface per-project instead of failing the
  // whole search.
  let crossProject = false
  let projectCount = 0 // registered projects, for the "All projects · N" label
  let fedErrors = []
  let projectsQueried = 0
  let projectsFailed = 0

  // Multi-select of federated results → 加入精選集 (a cross-library bin). Only in
  // federation mode: an item's (project_name, media_id) is the identity a bin
  // stores. Ordered array (add order) + derived Set for O(1) membership — same
  // shape as MainLive's `picked`.
  let picks = [] // [{project_name, media_id, filename}]
  $: pickKeys = new Set(picks.map((p) => p.project_name + ':' + p.media_id))
  let binList = [] // [{id, name, item_count}]
  let targetBinId = ''
  let newBinName = ''

  function togglePick(project_name, media_id, filename) {
    const key = project_name + ':' + media_id
    picks = pickKeys.has(key)
      ? picks.filter((p) => p.project_name + ':' + p.media_id !== key)
      : [...picks, { project_name, media_id, filename }]
  }
  const clearPicks = () => (picks = [])

  async function loadBins() {
    try { binList = (await api.getBins()).bins || [] } catch (e) { /* no bins yet */ }
  }

  async function addPicksToBin() {
    let binId = targetBinId
    try {
      if (!binId && newBinName.trim()) {
        const b = await api.createBin(newBinName.trim())
        binId = b.id
        newBinName = ''
        await loadBins()
        targetBinId = binId
      }
      if (!binId) { pushToast($t('請選擇精選集，或輸入新名稱'), 'error'); return }
      const r = await api.addBinItems(binId, picks)
      const name = (binList.find((b) => b.id === binId) || {}).name || $t('精選集')
      pushToast($t('已加入「{name}」（共 {n} 支）', { name, n: r.item_count }))
      clearPicks()
      loadBins()
    } catch (e) { pushToast($t('加入精選集失敗：{error}', { error: e.message }), 'error') }
  }

  // Media-type facet — wired to /api/media?media_type= (real backend filter; audit
  // H14 made it apply on the semantic-search branch too). 'all' omits the param.
  // /api/search/all has no media_type filter, so the facet is disabled (not silently
  // ignored) in federation mode — evidence discipline over a fake toggle.
  let mediaType = 'all' // all | video | audio
  let counts = { all: null, video: null, audio: null } // library totals for labels
  $: FACETS = [
    { key: 'all', label: $t('全部') },
    { key: 'video', label: $t('影片') },
    { key: 'audio', label: $t('聲音') },
  ]
  const PAGE = 200 // rows per search page; "Show more" loads the next page via offset

  const fmtDur = (s) => {
    s = Math.round(s || 0)
    const m = Math.floor(s / 60), ss = s % 60
    const p = (n) => String(n).padStart(2, '0')
    return `${p(m)}:${p(ss)}`
  }

  // Update the hash so a query+facet+mode is shareable/reloadable (?q= seed plus
  // ?type= and ?all=1). replaceState avoids spamming history per keystroke.
  function syncHash() {
    const p = new URLSearchParams()
    if (query.trim()) p.set('q', query.trim())
    if (!crossProject && mediaType !== 'all') p.set('type', mediaType)
    if (crossProject) p.set('all', '1')
    const qs = p.toString()
    history.replaceState(null, '', `#/search-live${qs ? '?' + qs : ''}`)
  }

  function setType(key) {
    if (crossProject || mediaType === key) return // media_type doesn't apply to federation
    mediaType = key
    syncHash()
    if (query.trim()) runSearch()
  }

  function setCrossProject(on) {
    if (crossProject === on) return
    crossProject = on
    syncHash()
    if (query.trim()) runSearch()
  }

  // Current-project search (/api/media?q=) → one group of openable rows.
  // round-5 #36: monotonic search sequence. Toggling Current ↔ federated (or
  // re-searching) while a request is in flight must not let the STALE response
  // paint over the newer one — a slow /api/search/all resolving after a fast
  // Current-only search used to clobber `groups` with contradictory, unclickable
  // rows. Each run captures its seq and bails on assignment if superseded.
  let _searchSeq = 0

  // Rows found by meaning get their sentence and second when they come near the view.
  const asker = createLineAsker(api.matchLines, (found) => {
    const byId = new Map(found.map((it) => [it.id, it]))
    groups = groups.map((g) => (g.openable
      ? { ...g, items: g.items.map((r) => (byId.has(r.id) ? withMatch(r, byId.get(r.id)) : r)) }
      : g))
  }, '.results')

  async function runCurrent(q, mySeq, append = false) {
    const params = { q, limit: PAGE, offset: append ? offset : 0 }
    if (mediaType !== 'all') params.media_type = mediaType
    const r = await api.getMedia(params)
    if (mySeq !== _searchSeq) return  // superseded by a newer search
    const page = r.items || []
    const items = page.map((it) => withMatch({
      id: it.id,
      name: it.filename || `#${it.id}`,
      dur: fmtDur(it.duration_s),
      score: typeof it.score === 'number' ? it.score : null,
      matchType: it.match_type || null, // 'semantic' | 'text' — Direction 2 visibility
      lang: it.lang || '',
      thumb: api.thumbUrlFromPath(it.thumbnail_path),
      tags: (it.tags || []).map((t) => t.name).slice(0, 4),
    }, it))
    if (!append) asker.reset(q) // the old rows stay on screen, with the old query, until here
    total = r.total ?? (offset + items.length)
    if (append) offset += items.length
    else offset = items.length
    if (append && groups.length) {
      const g = groups[0]
      g.items = [...g.items, ...items]
      groups = [...groups]
    } else {
      groups = [{ name: projectName, path: '', items, count: total, openable: true, live: true }]
    }
    fedErrors = []
    projectsQueried = 0
    projectsFailed = 0
  }

  // Federated search (/api/search/all) → one group per project, read-only rows.
  // Federation has no offset, so "Show more" raises per_project_limit (capped) and
  // re-fans-out — simpler than incremental cursors across N remote DBs.
  async function runFederated(q, mySeq, append = false) {
    const perLimit = append ? Math.min(fedPerLimit + 50, 100) : fedPerLimit
    const r = await api.search(q, { limit: 200, per_project_limit: perLimit })
    if (mySeq !== _searchSeq) return  // superseded by a newer search
    total = r.total_results ?? (r.items || []).length
    if (append) fedPerLimit = Math.min(fedPerLimit + 50, 100)
    projectsQueried = r.projects_queried ?? 0
    projectsFailed = r.projects_failed ?? 0
    // The "no matching projects" preflight error means an empty registry — surface
    // it as guidance, not as a per-project failure row.
    fedErrors = (r.errors || []).filter((e) => e.stage !== 'preflight' || e.project_name)
    // Another project's database does not say which words matched: mark the query itself.
    const incoming = (r.items || []).map((it) => withMatch({
      id: it.media_id,
      name: it.filename || `#${it.media_id}`,
      dur: fmtDur(it.duration_s),
      score: typeof it.score === 'number' ? it.score : null,
      matchType: it.match_type || null,
      project_name: it.project_name || $t('（未命名專案）'),
      lang: it.lang || '',
      thumb: null, // cross-project: this server can't serve another project's thumbs
      tags: [],
    }, { ...it, match_words: [q] }))
    let byProject
    if (append && groups.length) {
      byProject = new Map(groups.map((g) => [g.name, g]))
    } else {
      byProject = new Map()
    }
    for (const it of incoming) {
      if (!byProject.has(it.project_name)) {
        byProject.set(it.project_name, { name: it.project_name, path: it.project_path || '', items: [], count: 0, openable: false, live: false })
        if (!groups.some((g) => g.name === it.project_name)) groups = [...groups, byProject.get(it.project_name)]
      }
      byProject.get(it.project_name).items.push(it)
    }
    for (const g of byProject.values()) g.count = g.items.length
    groups = [...byProject.values()]
  }

  async function runSearch() {
    const q = query.trim()
    if (!q) { _searchSeq++; state = 'idle'; groups = []; total = 0; fedErrors = []; return }
    offset = 0
    fedPerLimit = 50
    const mySeq = ++_searchSeq  // round-5 #36: claim this run's sequence
    state = 'loading'
    syncHash()
    const t0 = performance.now()
    try {
      if (crossProject) await runFederated(q, mySeq)
      else await runCurrent(q, mySeq)
      if (mySeq !== _searchSeq) return  // a newer search superseded us — don't flip state
      elapsedMs = Math.round(performance.now() - t0)
      state = 'ok'
    } catch (e) {
      if (mySeq !== _searchSeq) return
      state = 'error'
      err = e.message + (e.body ? ' · ' + JSON.stringify(e.body) : '')
    }
  }

  // "Show more" — load the next page without disturbing the live search seq
  // guard (a stale in-flight run still bails on assignment). Reuses the same
  // monotonic seq so a new typed query can't be clobbered by this fetch either.
  async function loadMore() {
    const q = query.trim()
    if (!q || state === 'loading' || shown >= total) return
    const mySeq = ++_searchSeq
    state = 'loading'
    try {
      if (crossProject) await runFederated(q, mySeq, true)
      else await runCurrent(q, mySeq, true)
      if (mySeq !== _searchSeq) return
      state = 'ok'
    } catch (e) {
      if (mySeq !== _searchSeq) return
      state = 'error'
      err = e.message + (e.body ? ' · ' + JSON.stringify(e.body) : '')
    }
  }

  // Real library totals for the facet labels (mock shows "Video · 124"). Cheap —
  // limit:1, we only read .total. Degrades silently to label-without-count.
  async function loadCounts() {
    const get = async (mt) => {
      try {
        const r = await api.getMedia(mt ? { media_type: mt, limit: 1 } : { limit: 1 })
        return r.total ?? null
      } catch { return null }
    }
    const [all, video, audio] = await Promise.all([get(null), get('video'), get('audio')])
    counts = { all, video, audio }
  }

  onMount(async () => {
    // label the current-project group + count the registry for the "All projects" facet
    try {
      const r = await api.getProjects()
      projectCount = r?.total ?? (r?.projects?.length ?? 0)
      const name = r?.projects?.find((p) => p.is_current)?.name
      if (name) projectName = name
    } catch (e) { /* no registry → keep neutral label, projectCount 0 */ }
    loadCounts()
    loadBins()
    // seed from the hash, e.g. #/search-live?q=餐廳&type=video  or  ?q=…&all=1
    const h = window.location.hash
    const qi = h.indexOf('?')
    if (qi !== -1) {
      const p = new URLSearchParams(h.slice(qi + 1))
      if (p.get('all') === '1') crossProject = true
      const t = p.get('type')
      if (!crossProject && (t === 'video' || t === 'audio')) mediaType = t
      const q = p.get('q')
      if (q) { query = q; runSearch() }
    }
  })
</script>

<div class="artboard" data-theme={theme}>
  <PageBar title={$t('搜尋')}>
    <a class="ak-btn" href="#/query-live">{$t('⊞ 條件查詢')}</a>
    <a class="ak-btn" href="#/bins">★ {$t('精選集')}</a>
  </PageBar>

  <div class="main">
    <div class="hero">
      <Eyebrow style="margin-bottom:10px;">
        {$t('搜尋')} · {$t('畫面、對白、標籤')}
      </Eyebrow>
      <div class="queryrow">
        <Mono dim style="font-size:26px;font-weight:400;">⌕</Mono>
        <input
          class="ak-input query"
          placeholder={$t('以一句話描述所需的鏡頭，例如：夜晚街景、人物特寫')}
          bind:value={query}
          on:keydown={(e) => e.key === 'Enter' && runSearch()}
        />
        <button class="ak-btn" on:click={runSearch}>{$t('搜尋')}</button>
      </div>
      <div class="facets">
        {#each FACETS as f}
          <button
            class="facet" class:active={!crossProject && mediaType === f.key}
            disabled={crossProject}
            title={crossProject ? $t('跨專案搜尋不支援依媒體類型篩選') : ''}
            on:click={() => setType(f.key)}
          >
            {f.label}{#if counts[f.key] != null}{' '}{counts[f.key]}{/if}
          </button>
        {/each}
        <div class="fvrule"></div>
        <button
          class="facet" class:active={!crossProject}
          title={$t('僅搜尋目前開啟的專案')}
          on:click={() => setCrossProject(false)}
        >{$t('目前專案')}</button>
        <button
          class="facet" class:active={crossProject}
          title={$t('同時搜尋專案清單中的所有專案（在「設定 → 專案」新增；免費版不適用）')}
          on:click={() => setCrossProject(true)}
        >{$t('所有專案')}{#if projectCount}{' '}{projectCount}{/if}</button>
        <div class="fvrule"></div>
        {#if state === 'ok'}
          <Mono dim style="font-size:10.5px;">
            {$t('{n} 筆符合', { n: total })} · {$t('{n} 秒', { n: Math.max(0.1, elapsedMs / 1000).toFixed(1) })}
            {#if crossProject}{$t('· {ok}/{n} 個專案', { ok: projectsQueried - projectsFailed, n: projectsQueried })}{/if}
          </Mono>
        {:else if state === 'loading'}
          <Mono dim style="font-size:10.5px;">{$t('搜尋中…')}</Mono>
        {:else if state === 'error'}
          <Mono style="font-size:10.5px;color:var(--ink);">⚠ {$t('錯誤：{error}', { error: err })}</Mono>
        {:else}
          <Mono dim style="font-size:10.5px;">{$t('輸入搜尋內容後按 Enter')}</Mono>
        {/if}
      </div>
    </div>

    <div class="results">
      {#if crossProject && state === 'ok' && projectsQueried === 0}
        <div class="emptyresult">
          {$t('專案清單是空的。請至')} <a href="#/settings">{$t('設定 → 專案')}</a> {$t('新增要一併搜尋的素材庫。')}
        </div>
      {/if}

      {#if crossProject && fedErrors.length}
        <div class="fedbanner">
          <Mono style="font-size:10px;letter-spacing:0.08em;color:var(--ink);">⚠ {$t('{n} 個專案查詢失敗', { n: fedErrors.length })}</Mono>
          {#each fedErrors as e}
            <Mono dim style="font-size:10px;">· {e.project_name || e.project_path || '?'}: {e.error}</Mono>
          {/each}
        </div>
      {/if}

      {#if crossProject && picks.length}
        <div class="pickbar">
          <Mono style="font-size:11px;font-weight:500;">{$t('已選取 {n} 支 →', { n: picks.length })}</Mono>
          <select class="ak-input binsel" bind:value={targetBinId}>
            <option value="">{$t('選擇精選集…')}</option>
            {#each binList as b}<option value={b.id}>{b.name}（{b.item_count}）</option>{/each}
          </select>
          <Mono dim style="font-size:10px;">{$t('或')}</Mono>
          <input class="ak-input newbin" placeholder={$t('新精選集名稱…')} bind:value={newBinName}
                 on:keydown={(e) => e.key === 'Enter' && addPicksToBin()} />
          <button class="ak-btn ak-btn--primary" on:click={addPicksToBin}>{$t('加入精選集')}</button>
          <button class="ak-btn" on:click={clearPicks}>{$t('清除')}</button>
        </div>
      {/if}

      {#if state === 'ok' && shown === 0 && !(crossProject && projectsQueried === 0)}
        <div class="emptyresult">{$t('沒有符合「{query}」的素材', { query })}</div>
      {:else if shown}
        {#each groups as g (g.name)}
          <section class="rgroup">
            <div class="ghead">
              <Mono dim style="font-size:10px;letter-spacing:0.1em;text-transform:uppercase;">{$t('所屬專案')}</Mono>
              <div class="ak-display gproj">{g.name}</div>
              <Mono dim style="font-size:10.5px;">{$t('{n} 支', { n: g.count })}</Mono>
              <div class="grow"></div>
              {#if !g.live}
                <Mono dim style="font-size:9.5px;letter-spacing:0.08em;" title={$t('素材位於各自的素材庫，此處僅供檢視，無法開啟或播放')}>{$t('唯讀 · 跨素材庫')}</Mono>
              {/if}
            </div>

            <div class="rows">
              {#each g.items as r, i (g.name + ':' + r.id)}
                <svelte:element
                  this={g.openable ? 'a' : 'div'}
                  class="rrow" class:first={i === 0} class:readonly={!g.openable}
                  href={g.openable ? resultHref(r.id, r.at) : undefined}
                  use:asker.watch={r.pending ? r.id : null}
                >
                  <div class="rthumb">
                    {#if r.thumb}
                      <img class="rthumbimg" src={r.thumb} alt={r.name} loading="lazy" />
                    {:else}
                      <Thumb seed={r.id} kind="video" {theme} />
                    {/if}
                    {#if !g.openable}
                      <!-- federated rows are read-only but pickable → 精選集 -->
                      <label class="pickbox" title={$t('選取以加入精選集')}>
                        <input type="checkbox" checked={pickKeys.has(g.name + ':' + r.id)}
                               on:change={() => togglePick(g.name, r.id, r.name)} />
                      </label>
                    {/if}
                    <Mono style="position:absolute;bottom:2px;right:3px;font-size:9px;color:#f3f2ee;background:rgba(10,10,12,.78);padding:1px 3px;">{r.dur}</Mono>
                  </div>
                  <div class="rcontent">
                    <div class="rtop">
                      <span class="rname" title={r.name}>{r.name}</span>
                      <div class="rtags">
                        {#each r.tags as t}<span class="rtag">{t}</span>{/each}
                        {#if !g.openable && r.lang}<span class="rtag">{r.lang}</span>{/if}
                      </div>
                    </div>
                    {#if r.line}<div class="snippet" title={r.line}>{#if r.at != null}<span class="mtime" title={$t('開啟後跳至此時間點')}>▶ {fmtMatchTime(r.at)}</span>{/if}{#each markWords(r.line, r.words) as p}{#if p.hit}<span class="mark">{p.text}</span>{:else}{p.text}{/if}{/each}</div>{/if}
                  </div>
                  <!-- A clip that contains the words has no score: it is not "0.00 alike". -->
                  <div class="rscore">
                    {#if r.matchType === 'text'}
                      <Mono dim style="font-size:9.5px;">{$t('關鍵字')}</Mono>
                    {:else if r.score != null}
                      <Mono style="font-size:13px;font-weight:600;color:var(--ink);display:block;">{r.score.toFixed(2)}</Mono>
                      <Mono dim style="font-size:9.5px;">{$t('相近')}</Mono>
                    {/if}
                  </div>
                  <div class="raction">
                    {#if g.openable}<span class="ak-btn openbtn">{$t('開啟 →')}</span>{/if}
                  </div>
                </svelte:element>
              {/each}
            </div>
          </section>
        {/each}
      {/if}

      {#if state === 'ok' && shown < total}
        <div class="loadmorewrap">
          <button class="ak-btn" on:click={loadMore}>{$t('顯示更多（{shown}/{total}）', { shown, total })}</button>
        </div>
      {/if}
    </div>
  </div>
</div>

<style>
  .artboard { width: 100%; max-width: 1920px; height: var(--win-h); background: var(--bg); color: var(--ink); display: grid; grid-template-rows: 52px 1fr; overflow: hidden; margin: 0 auto; }
  .grow { flex: 1; }
  .main { display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
  .hero { padding: 24px 64px 18px; border-bottom: 1px solid var(--rule); }
  .queryrow { display: flex; align-items: center; gap: 16px; margin-bottom: 12px; }
  .query { flex: 1; font-size: 20px; padding: 8px 4px; }
  .facets { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .facet { font-family: var(--ak-mono); font-size: 10.5px; letter-spacing: 0.08em; text-transform: uppercase; padding: 5px 10px; min-height: 24px; background: transparent; color: var(--ink-2); border: 1px solid var(--rule); cursor: pointer; line-height: 1; }
  .facet:hover:not(.active):not(:disabled) { border-color: var(--rule-hi); }
  .facet.active { background: var(--invert); color: var(--invert-ink); border-color: var(--invert); }
  .facet:disabled { cursor: default; opacity: 0.5; }
  .fvrule { width: 1px; height: 14px; background: var(--rule); margin: 0 4px; }
  .results { flex: 1; overflow: auto; padding: 14px 64px 18px; }
  .fedbanner { display: flex; flex-direction: column; gap: 2px; margin-bottom: 12px; padding: 8px 10px; border: 1px solid var(--rule); background: var(--surface-2); }
  .pickbar { position: sticky; top: 0; z-index: 5; display: flex; align-items: center; gap: 10px; margin-bottom: 12px; padding: 8px 12px; border: 1px solid var(--rule-hi); background: var(--bg); }
  .binsel, .newbin { font-size: 12px; padding: 4px 6px; }
  .newbin { flex: 0 1 180px; }
  .pickbox { position: absolute; top: 2px; left: 2px; z-index: 2; display: flex; align-items: center; justify-content: center; width: 24px; height: 24px; cursor: pointer; }
  .pickbox input { width: 15px; height: 15px; margin: 0; cursor: pointer; accent-color: var(--invert); }
  .rgroup { margin-bottom: 16px; }
  .ghead { display: flex; align-items: baseline; gap: 12px; margin-bottom: 8px; padding-bottom: 6px; border-bottom: 1px solid var(--rule); }
  .gproj { font-size: 18px; letter-spacing: -0.03em; line-height: 1; color: var(--ink); }
  .emptyresult { padding: 24px 16px; font-family: var(--ak-mono); font-size: 11px; color: var(--quiet); text-align: center; letter-spacing: 0.05em; }
  .emptyresult a { color: var(--ink-2); }
  .rrow { display: grid; grid-template-columns: 100px 1fr 60px 78px; gap: 14px; align-items: center; padding: 5px 0; border-top: 1px solid var(--rule); cursor: pointer; text-decoration: none; color: inherit; }
  .rrow.first { border-top: none; }
  .rrow:hover { background: var(--surface-2); }
  .rrow.readonly { cursor: default; }
  .rrow.readonly:hover { background: transparent; }
  .rthumb { position: relative; aspect-ratio: 16 / 9; background: var(--surface-2); overflow: hidden; }
  .rthumbimg { width: 100%; height: 100%; object-fit: cover; display: block; }
  .rcontent { min-width: 0; }
  .rtop { display: flex; align-items: center; gap: 8px; }
  .rname { flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: var(--ak-mono); font-size: 11.5px; font-weight: 500; color: var(--ink); }
  /* One line of whole tags: what does not fit wraps below the edge and is cut there. */
  .rtags { flex: 1 1 0; min-width: 0; display: flex; flex-wrap: wrap; gap: 6px 4px; height: 15px; overflow: hidden; }
  .rtag { font-family: var(--ak-mono); font-size: 9px; padding: 1px 4px; border: 1px solid var(--rule); color: var(--quiet); line-height: 11px; white-space: nowrap; }
  .mtime { font-family: var(--ak-mono); font-size: 11px; color: var(--ink); margin-right: 8px; }
  /* 0.02px: at 0 WebKit swallows the space in front of a bold word */
  .snippet { word-spacing: 0.02px; margin-top: 3px; font-size: 12.5px; color: var(--ink-2); line-height: 1.35; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .mark { color: var(--ink); font-weight: 600; }
  .rscore { text-align: right; }
  .loadmorewrap { display: flex; justify-content: center; padding: 18px 0 8px; }
  .loadmorewrap .ak-btn { padding: 8px 18px; font-size: 12px; }
  .raction { display: flex; justify-content: flex-end; }
  .openbtn { padding: 5px 9px; }
</style>
