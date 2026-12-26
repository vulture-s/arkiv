<!-- Left sidebar: projects · smart pools · tags · storage. -->
<script>
  import Eyebrow from './Eyebrow.svelte'
  import Mono from './Mono.svelte'
  import { PROJECTS, TAGS } from './mockData.js'
  import { DAY_CAP } from './shotYear.js'
  import { t } from './i18n.js'
  // Live overrides — all default to mock so mock screens stay byte-identical.
  // `live` turns the mock fallback OFF: the product passes it, so while the real data
  // is still loading the sidebar is empty instead of showing the design mock's
  // invented libraries (2026-10-22: every user saw 「Furutech RCA spot」「vulture.s reels」
  // for ~3 s on a Windows cold start).
  export let live = false
  export let liveProjects = null // [{id,name,count,active,health?}]; count null = unknown
  export let entitlement = null // /api/entitlements; null -> the line is omitted entirely
  export let onProject = null // desktop only (#561): (row) => switch library; null → rows are plain text
  export let onAddLibrary = null // desktop only: ＋ 新增素材庫; null → button hidden
  export let onRemoveLibrary = null // (row) => void; ✕ on registered, non-open rows; null → hidden
  export let switching = false
  export let livePools = null // [[label, count, id], ...]; the id is what a click reports
  export let liveTags = null // [{name, count}]
  export let onTag = null // (name) => void; live tag-click → exact tag filter (toggle)
  export let activeTag = null // tag the grid is currently filtered to (chip highlight)
  export let liveCollections = null // [{key,title,count,items}]; null → section hidden
  export let allLoaded = false // the grid holds the whole library (it fits one page)
  export let onCollection = null // (collection) => void; click → filter to members
  export let activeCollection = null // currently-filtered collection key (row highlight)
  export let liveBins = null // [{id,name,item_count}] cross-library 精選集; null → section hidden
  export let onBin = null // (bin) => void; click → open the bin
  export let liveStorage = null // {pct, used_gb, total_gb} from /api/stats.disk; null → mock placeholder
  export let onPool = null // (id) => void; click a pool row → rating filter
  export let activePool = null // currently-active pool id (for row highlight)
  export let liveShotYears = null // [{year, count, label, days:[{date,count,label}]}]; null → section hidden
  export let onShotYear = null // (year) => void; click → filter the library to that shoot year
  export let activeShotYear = null // currently-filtered shoot year (also the expanded one)
  export let onShotDate = null // (isoDate) => void; click → narrow to that shoot day
  export let activeShotDate = null // currently-filtered shoot day (for row highlight)
  export let liveCameras = null // [{model, count}] normalized camera category; null → section hidden
  export let onCamera = null // (model) => void; click → filter grid to that camera category
  export let activeCamera = null // currently-filtered camera model (for row highlight)

  const MOCK_POOLS = [
    ['All media', 247],
    ['Needs review', 34],
    ['Orphans', 2],
    ['Recently ingested', 18],
    ['No transcript', 12],
  ]
  $: projects = liveProjects ?? (live ? [] : PROJECTS)
  // Says what the install is actually entitled to, from the endpoint that enforces
  // it. Omitted when unknown rather than guessed: a wrong tier label is worse than
  // no label, and the refusal itself already explains the cap when someone hits it.
  $: tierLine = !entitlement
    ? null
    : entitlement.grandfathered
      ? $t('此電腦上的 arkiv 已永久解除專案數量上限')
      : entitlement.pro
        ? $t('Pro · 無限專案')
        : $t('{used} / {limit} 個免費專案', { used: entitlement.projects_used, limit: entitlement.free_project_limit })
  $: pools = livePools ?? (live ? [] : MOCK_POOLS)
  $: tags = liveTags ?? (live ? [] : TAGS)
  // Cap the cloud so a long tail (74+ on a real library) doesn't bury the useful
  // ones. Tags arrive sorted by count desc, so the top slice is the most-used.
  const TAG_CAP = 24
  let showAllTags = false
  $: visibleTags = showAllTags ? tags : tags.slice(0, TAG_CAP)
  // Same treatment for collections. Uncapped, a project that derives a dozen
  // topical collections pushes Storage off the bottom of the sidebar; the tag
  // cloud already solved this, so reuse the shape rather than invent one.
  // Collections arrive count-desc from the API, so the head is the useful slice.
  const COLLECTION_CAP = 12
  let showAllCollections = false
  // The built-in "unrated" collection is the 未評分 row of the pools above, twice.
  // It only adds something when the library is larger than one page: that row
  // filters what is loaded, the collection lists every unrated clip.
  $: collections = (liveCollections || []).filter((c) => !(allLoaded && c.key === 'needs_review'))
  $: visibleCollections = showAllCollections ? collections : collections.slice(0, COLLECTION_CAP)
  // Day list expansion, capped like the tag cloud above. Only one year is open at a
  // time, so a single flag suffices — but it has to reset when the open year changes,
  // or a year with three days inherits "expanded" from the one with two hundred.
  let showAllDays = false
  $: if (activeShotYear !== null) showAllDays = false
  // Storage footer: real disk usage when wired (live), else the design placeholder.
  const gb = (n) => (n >= 1000 ? `${(n / 1000).toFixed(1)} TB` : `${Math.round(n)} GB`)
  $: storage = liveStorage
    ? { pct: liveStorage.pct, label: $t('磁碟已用 {used} / {total}', { used: gb(liveStorage.used_gb), total: gb(liveStorage.total_gb) }) }
    : live ? null : { pct: 40, label: '4.8 TB · 12 TB · NAS' }
</script>

<aside class="pool">
  <section>
    <Eyebrow style="margin-bottom:{tierLine ? '3px' : '10px'};">{$t('專案 · {n}', { n: projects.length })}</Eyebrow>
    {#if tierLine}
      <Mono dim style="font-size:9.5px;letter-spacing:0.06em;display:block;margin-bottom:9px;">{tierLine}</Mono>
    {/if}
    <div class="col">
      {#each projects as p (p.id)}
        <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
        <div class="proj" class:active={p.active} class:switchable={onProject && !p.active && p.path && !switching} class:away={!!p.health}
          title={onProject && !p.active && p.path ? $t('切換至「{name}」', { name: p.name }) : ''}
          on:click={() => onProject && !p.active && p.path && onProject(p)}>
          <div class="projrow">
            <span class="projname" class:activename={p.active}>{p.name}</span>
            {#if p.count != null}
              <Mono dim style="font-size:10px;flex:0 0 auto;">{p.count}</Mono>
            {/if}
            <!-- Remove sits next to ＋ 新增素材庫 instead of only in Settings. Only
                 registry rows that are not open: the open library is what this
                 screen is showing, and the synthesised rows are not in the list. -->
            {#if onRemoveLibrary && !p.active && String(p.id).startsWith('reg:')}
              <button class="projx" disabled={switching} title={$t('從清單移除「{name}」', { name: p.name })}
                aria-label={$t('從清單移除「{name}」', { name: p.name })}
                on:click|stopPropagation={() => onRemoveLibrary(p)}>✕</button>
            {/if}
          </div>
          {#if p.health}
            <Mono dim style="font-size:9.5px;letter-spacing:0.06em;display:block;margin-top:1px;">◇ {p.health}</Mono>
          {/if}
        </div>
      {/each}
      {#if onAddLibrary}
        <button class="addlib" disabled={switching} on:click={onAddLibrary}>{$t('＋ 新增素材庫')}</button>
      {/if}
    </div>
  </section>

  <section>
    <Eyebrow style="margin-bottom:10px;">{$t('素材')}</Eyebrow>
    <div class="col">
      {#each pools as [label, count, id]}
        <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
        <div class="poolrow" class:clickpool={onPool} class:activepool={onPool && activePool === (id ?? label)}
          on:click={() => onPool && onPool(id ?? label)}>
          <span class="ellip">{label}</span>
          <Mono dim style="font-size:10px;flex:0 0 auto;">{count}</Mono>
        </div>
      {/each}
    </div>
  </section>

  {#if live}
    <!-- The pages that work on the library but had no way in from it: the query page
         could only be opened from the search page, the bins page only once a bin
         existed. Links, so they can be reached by keyboard and opened in a tab. -->
    <section>
      <Eyebrow style="margin-bottom:10px;">{$t('工具')}</Eyebrow>
      <div class="col">
        <a class="poolrow linkrow" href="#/bins">
          <span class="ellip">{$t('精選集')}</span>
          {#if liveBins && liveBins.length}<Mono dim style="font-size:10px;flex:0 0 auto;">{liveBins.length}</Mono>{/if}
        </a>
        <a class="poolrow linkrow" href="#/query-live"><span class="ellip">{$t('條件查詢')}</span></a>
      </div>
    </section>
  {/if}

  {#if liveShotYears && liveShotYears.length}
    <section>
      <Eyebrow style="margin-bottom:10px;">{$t('拍攝日')}</Eyebrow>
      <div class="col">
        {#each liveShotYears as y (y.year)}
          <!-- Picking a year both filters to it and opens its days: one affordance,
               because a separate disclosure control would be a second way to say the
               same thing in a column that already has one idiom for everything. -->
          <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
          <div class="poolrow yearrow" class:activeyear={activeShotYear === y.year}
            on:click={() => onShotYear && onShotYear(y.year)}>
            <span class="ellip">
              {#if y.days.length}<span class="caret">{activeShotYear === y.year ? '▾' : '▸'}</span>{/if}{$t(y.label)}
            </span>
            <Mono dim style="font-size:10px;flex:0 0 auto;">{y.count}</Mono>
          </div>
          {#if activeShotYear === y.year && y.days.length}
            {#each showAllDays ? y.days : y.days.slice(0, DAY_CAP) as d (d.date)}
              <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
              <div class="poolrow dayrow" class:activeday={activeShotDate === d.date}
                on:click={() => onShotDate && onShotDate(d.date)}>
                <span class="ellip">{d.label}</span>
                <Mono dim style="font-size:10px;flex:0 0 auto;">{d.count}</Mono>
              </div>
            {/each}
            {#if y.days.length > DAY_CAP}
              <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
              <span class="moretag daymore" on:click={() => (showAllDays = !showAllDays)}>
                {showAllDays ? $t('收合') : $t('其他 {n} 項', { n: y.days.length - DAY_CAP })}
              </span>
            {/if}
          {/if}
        {/each}
      </div>
    </section>
  {/if}

  {#if liveCameras && liveCameras.length}
    <section>
      <Eyebrow style="margin-bottom:10px;">{$t('機型')}</Eyebrow>
      <div class="col">
        {#each liveCameras as c (c.model)}
          <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
          <div class="poolrow camrow" class:activecam={activeCamera === c.model}
            on:click={() => onCamera && onCamera(c.model)}>
            <span class="ellip">{c.model}</span>
            <Mono dim style="font-size:10px;flex:0 0 auto;">{c.count}</Mono>
          </div>
        {/each}
      </div>
    </section>
  {/if}

  {#if collections.length}
    <section>
      <Eyebrow style="margin-bottom:10px;">{$t('自動分類')}</Eyebrow>
      <div class="col">
        {#each visibleCollections as c (c.key)}
          <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
          <div class="poolrow collrow" class:activecoll={activeCollection === c.key}
            on:click={() => onCollection && onCollection(c)}>
            <span class="ellip">{$t(c.title)}</span>
            <Mono dim style="font-size:10px;flex:0 0 auto;">{c.count}</Mono>
          </div>
        {/each}
      </div>
      {#if collections.length > COLLECTION_CAP}
        <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
        <span class="moretag" on:click={() => (showAllCollections = !showAllCollections)}>
          {showAllCollections ? $t('收合') : $t('其他 {n} 項', { n: collections.length - COLLECTION_CAP })}
        </span>
      {/if}
    </section>
  {/if}

  {#if liveBins && liveBins.length}
    <section>
      <Eyebrow style="margin-bottom:10px;">{$t('精選集 · 跨素材庫')}</Eyebrow>
      <div class="col">
        {#each liveBins as bn (bn.id)}
          <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
          <div class="poolrow collrow" on:click={() => onBin && onBin(bn)}>
            <span class="ellip">★ {bn.name}</span>
            <Mono dim style="font-size:10px;flex:0 0 auto;">{bn.item_count}</Mono>
          </div>
        {/each}
      </div>
    </section>
  {/if}

  <section class="tagsec">
    <Eyebrow style="margin-bottom:10px;">{$t('自動標籤 · {n}', { n: tags.length })}</Eyebrow>
    <div class="tags">
      {#each visibleTags as tag (tag.name)}
        <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
        <span class="tag" class:clickable={onTag} class:activetag={activeTag !== null && activeTag.toLowerCase() === tag.name.toLowerCase()} class:folded={tag.aliases && tag.aliases.length}
          title={tag.aliases && tag.aliases.length ? $t('含別名：{aliases}', { aliases: tag.aliases.join($t('、')) }) : null}
          on:click={() => onTag && onTag(tag.name)}>{tag.name} <span class="tagcount">{tag.count}</span></span>
      {/each}
    </div>
    {#if tags.length > TAG_CAP}
      <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
      <span class="moretag" on:click={() => (showAllTags = !showAllTags)}>
        {showAllTags ? $t('收合') : $t('其他 {n} 項', { n: tags.length - TAG_CAP })}
      </span>
    {/if}
  </section>

  <div class="spacer"></div>

  {#if storage}
  <section class="storage">
    <div class="strow">
      <Eyebrow>{$t('儲存空間')}</Eyebrow>
      <Mono dim style="font-size:10px;">{storage.pct}%</Mono>
    </div>
    <div class="bar"><div class="barfill" style="width:{storage.pct}%;"></div></div>
    <Mono dim style="font-size:10.5px;margin-top:5px;letter-spacing:0.02em;">{storage.label}</Mono>
  </section>
  {/if}
</aside>

<style>
  .pool {
    border-right: 1px solid var(--rule); padding: 20px 14px 14px 16px;
    /* scroll the whole sidebar — projects + pools + collections + tag cloud +
       storage can exceed the viewport; overflow:hidden clipped the bottom with
       no way to reach it (same bug as the inspector). */
    display: flex; flex-direction: column; gap: 20px; min-height: 0; overflow-y: auto;
  }
  .col { display: flex; flex-direction: column; }
  .proj {
    padding: 5px 6px 5px 0; border-left: 2px solid transparent;
    padding-left: 10px; cursor: pointer;
  }
  .proj.active { border-left-color: var(--invert); padding-left: 8px; }
  .projrow { display: flex; justify-content: space-between; align-items: baseline; gap: 6px; }
  .projname {
    font-size: 12.5px; font-weight: 400; color: var(--ink-2);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0;
  }
  .projname.activename { font-weight: 600; color: var(--ink); }
  .proj.away .projname { color: var(--quiet); }
  .poolrow {
    display: flex; justify-content: space-between; align-items: baseline; gap: 6px;
    padding: 4px 10px; font-size: 12.5px; color: var(--ink-2); cursor: pointer;
  }
  .ellip { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
  .clickpool { border-left: 2px solid transparent; }
  .clickpool:hover { color: var(--ink); }
  .poolrow.activepool { border-left-color: var(--invert); color: var(--ink); font-weight: 600; }
  .linkrow { border-left: 2px solid transparent; text-decoration: none; }
  .linkrow:hover { color: var(--ink); }
  .collrow { border-left: 2px solid transparent; }
  .collrow:hover { color: var(--ink); }
  .collrow.activecoll { border-left-color: var(--invert); color: var(--ink); font-weight: 600; }
  .yearrow { border-left: 2px solid transparent; }
  .yearrow:hover { color: var(--ink); }
  .yearrow.activeyear { border-left-color: var(--invert); color: var(--ink); font-weight: 600; }
  /* Fixed-width so the year labels stay aligned whether or not a row has a caret. */
  .caret { display: inline-block; width: 11px; color: var(--quiet); font-size: 9px; }
  .dayrow {
    border-left: 2px solid transparent; padding-left: 26px;
    font-family: var(--ak-mono); font-size: 11px; line-height: 16px;
  }
  .dayrow:hover { color: var(--ink); }
  .dayrow.activeday { border-left-color: var(--invert); color: var(--ink); font-weight: 600; }
  .daymore { margin-top: 0; padding-left: 28px; }
  .camrow { border-left: 2px solid transparent; }
  .camrow:hover { color: var(--ink); }
  .camrow.activecam { border-left-color: var(--invert); color: var(--ink); font-weight: 600; }
  /* Don't let the tag section shrink below its content: as a flex item with
     min-height:0 it collapsed to a short box while the (expanded, 700+) tag
     cloud overflowed unclipped and painted over the Storage footer below.
     flex-shrink:0 keeps it full-height so the whole sidebar scrolls as one
     column and Storage flows after the tags instead of colliding. */
  .tagsec { flex-shrink: 0; }
  .tags { display: flex; flex-wrap: wrap; gap: 4px; }
  .tag {
    font-family: var(--ak-mono); font-size: 10.5px; line-height: 16px; padding: 3px 6px;
    border: 1px solid var(--rule); color: var(--ink-2); cursor: pointer; white-space: nowrap;
  }
  .tagcount { color: var(--quiet); }
  .tag.clickable:hover { border-color: var(--ink); color: var(--ink); }
  /* folded = absorbed near-synonyms via the alias map; subtle dotted underline. */
  .tag.folded { border-style: dashed; }
  /* active = inverted, the system's one "selected" treatment (no colour) */
  .tag.activetag { background: var(--invert); color: var(--invert-ink); border-color: var(--invert); }
  .tag.activetag :global(.tagcount) { color: inherit; opacity: 0.7; }
  .moretag {
    display: inline-block; margin-top: 4px; padding: 4px 8px 4px 0; font-family: var(--ak-mono);
    font-size: 10.5px; line-height: 16px; color: var(--quiet); cursor: pointer;
  }
  .moretag:hover { color: var(--ink); }
  .spacer { flex: 1; }
  .storage { border-top: 1px solid var(--rule); padding-top: 12px; }
  .strow { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 6px; }
  .bar { height: 2px; background: var(--surface-3); position: relative; }
  .barfill { position: absolute; left: 0; top: 0; bottom: 0; background: var(--ink); transition: width 0.2s; }
  .switchable { cursor: pointer; }
  .switchable:hover .projname { text-decoration: underline; }
  .addlib {
    margin-top: 4px; padding: 0; min-height: 24px; background: none; border: 0; text-align: left;
    font: inherit; font-size: 11px; color: var(--quiet); cursor: pointer;
  }
  .addlib:hover:not(:disabled) { color: var(--ink); }
  .addlib:disabled { cursor: default; opacity: 0.4; }
  .projx { flex: 0 0 auto; margin-left: auto; background: none; border: none; padding: 0 2px; cursor: pointer;
    color: var(--ink-2); font-size: 10px; line-height: 1; opacity: 0; position: relative; }
  /* 24px to click, without making the row higher for a mark that shows on hover */
  .projx::before { content: ''; position: absolute; inset: -7px; }
  .proj:hover .projx, .projx:focus-visible { opacity: 0.7; }
  .projx:hover { opacity: 1; color: var(--danger); }
  .projx:disabled { cursor: default; opacity: 0; }
</style>
