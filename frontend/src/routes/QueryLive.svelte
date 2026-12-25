<!-- Phase 9.7 G6 — structured query builder, wired LIVE to POST /api/search/query.
     The Flows.svelte B2 artboard is the design baseline; this is its functional
     twin. Typed field conditions combined by AND/OR, with an optional semantic
     (vector) leg. Empty / no-result states are honest, not faked. -->
<script>
  import { onMount } from 'svelte'
  import * as api from '../lib/api.js'
  import ArkivLogo from '../lib/ArkivLogo.svelte'
  import PageBar from '../lib/PageBar.svelte'
  import Mono from '../lib/Mono.svelte'
  import Eyebrow from '../lib/Eyebrow.svelte'
  import Thumb from '../lib/Thumb.svelte'
  import { resolvedTheme } from '../lib/prefs.js'
  import { t, apiErrorText } from '../lib/i18n.js'

  $: theme = $resolvedTheme

  // Field catalogue — mirrors query_builder._FIELDS on the backend. `kind` drives
  // which input renders; `ops` are the operators the backend accepts per field.
  const FIELDS = [
    { key: 'semantic', ops: ['contains'], kind: 'text' },
    { key: 'transcript', ops: ['contains'], kind: 'text' },
    { key: 'tag', ops: ['contains', 'eq'], kind: 'text' },
    { key: 'who', ops: ['contains'], kind: 'text' },
    { key: 'filename', ops: ['contains', 'eq'], kind: 'text' },
    { key: 'camera', ops: ['contains', 'eq'], kind: 'text' },
    { key: 'content_type', ops: ['contains', 'eq'], kind: 'text' },
    { key: 'lang', ops: ['eq'], kind: 'text' },
    { key: 'rating', ops: ['eq'], kind: 'enum', options: ['good', 'ng', 'review', 'unrated'] },
    { key: 'media_type', ops: ['eq'], kind: 'enum', options: ['video', 'audio', 'image'] },
    { key: 'duration', ops: ['range'], kind: 'range' },
    { key: 'iso', ops: ['range'], kind: 'range' },
    { key: 'shot', ops: ['range'], kind: 'daterange' },
    { key: 'date', ops: ['range'], kind: 'daterange' },
  ]
  const fieldMeta = (k) => FIELDS.find((f) => f.key === k) || FIELDS[0]

  $: fieldLabel = {
    semantic: $t('語意相近'), transcript: $t('逐字稿'), tag: $t('標籤'), who: $t('人物'), filename: $t('檔案名稱'),
    camera: $t('攝影機型號'), content_type: $t('內容類型'), lang: $t('語言'), rating: $t('評分'),
    media_type: $t('媒體類型'), duration: $t('時長（秒）'), iso: 'ISO',
    shot: $t('拍攝日期'), date: $t('匯入日期'),
  }
  $: opLabel = { contains: $t('包含'), eq: $t('等於'), range: $t('介於') }
  $: optLabel = {
    good: $t('可用'), ng: 'N·G', review: $t('待確認'), unrated: $t('未評分'),
    video: $t('影片'), audio: $t('聲音'), image: $t('圖片'),
  }

  let match = 'all' // all | any
  // each condition: {field, op, value, vmin, vmax}
  let conditions = [{ field: 'semantic', op: 'contains', value: '', vmin: '', vmax: '' }]

  let state = 'idle' // idle | loading | ok | error
  let err = ''
  let results = []
  let total = 0
  let elapsedMs = 0
  let degraded = ''

  function addCondition() {
    conditions = [...conditions, { field: 'transcript', op: 'contains', value: '', vmin: '', vmax: '' }]
  }
  function removeCondition(i) {
    conditions = conditions.filter((_, idx) => idx !== i)
  }
  function onFieldChange(i) {
    // reset op to the field's first valid op when the field changes
    const c = conditions[i]
    c.op = fieldMeta(c.field).ops[0]
    c.value = ''; c.vmin = ''; c.vmax = ''
    conditions = conditions
  }

  const fmtDur = (s) => {
    s = Math.round(s || 0)
    const m = Math.floor(s / 60), ss = s % 60
    const p = (n) => String(n).padStart(2, '0')
    return `${p(m)}:${p(ss)}`
  }

  // Build the API spec from the UI rows, dropping empty conditions.
  function buildSpec() {
    const out = []
    for (const c of conditions) {
      const meta = fieldMeta(c.field)
      if (meta.kind === 'range' || meta.kind === 'daterange') {
        const lo = c.vmin === '' ? null : (meta.kind === 'range' ? Number(c.vmin) : c.vmin)
        const hi = c.vmax === '' ? null : (meta.kind === 'range' ? Number(c.vmax) : c.vmax)
        if (lo === null && hi === null) continue
        out.push({ field: c.field, op: 'range', value: [lo, hi] })
      } else {
        if (!String(c.value).trim()) continue
        out.push({ field: c.field, op: c.op, value: String(c.value).trim() })
      }
    }
    return out
  }

  async function run() {
    const spec = buildSpec()
    if (!spec.length) { state = 'idle'; results = []; total = 0; err = $t('至少須填寫一個條件'); return }
    err = ''; degraded = ''; state = 'loading'
    const t0 = performance.now()
    try {
      const r = await api.structuredQuery({ match, conditions: spec, limit: 60 })
      elapsedMs = Math.round(performance.now() - t0)
      total = r.total ?? (r.items || []).length
      if (r.search_degraded) degraded = $t('目前無法使用語意搜尋，本次結果可能不完整')
      results = (r.items || []).map((it) => ({
        id: it.id,
        name: it.filename || `#${it.id}`,
        dur: fmtDur(it.duration_s),
        thumb: api.thumbUrlFromPath(it.thumbnail_path),
        rating: it.rating || null,
        tags: (it.tags || []).map((t) => t.name).slice(0, 4),
      }))
      state = 'ok'
    } catch (e) {
      state = 'error'
      err = apiErrorText(e)
    }
  }
</script>

<div class="artboard" data-theme={theme}>
  <PageBar title={$t('條件查詢')}>
    <a class="ak-btn" href="#/search-live">{$t('⌕ 簡易搜尋')}</a>
  </PageBar>

  <div class="main">
    <div class="builder">
      <div class="bhead">
        <Eyebrow style="margin-bottom:6px;">{$t('組合條件')}</Eyebrow>
        <div class="matchrow">
          <Mono dim style="font-size:11px;">{$t('找出符合')}</Mono>
          <div class="seg">
            <button class="segbtn" class:on={match === 'all'} on:click={() => (match = 'all')}>{$t('全部')}</button>
            <div class="segsep"></div>
            <button class="segbtn" class:on={match === 'any'} on:click={() => (match = 'any')}>{$t('任一')}</button>
          </div>
          <Mono dim style="font-size:11px;">{$t('條件的素材')}</Mono>
        </div>
      </div>

      <div class="clauses">
        {#each conditions as c, i}
          {@const meta = fieldMeta(c.field)}
          <div class="clause">
            <select class="ak-input sel cfield" bind:value={c.field} on:change={() => onFieldChange(i)}>
              {#each FIELDS as f}<option value={f.key}>{fieldLabel[f.key]}</option>{/each}
            </select>

            {#if meta.ops.length > 1}
              <select class="ak-input sel cop" bind:value={c.op}>
                {#each meta.ops as op}<option value={op}>{opLabel[op]}</option>{/each}
              </select>
            {:else}
              <span class="cop static">{opLabel[meta.ops[0]]}</span>
            {/if}

            {#if meta.kind === 'range'}
              <span class="rangewrap">
                <input class="ak-input num" type="number" placeholder={$t('最小')} bind:value={c.vmin} />
                <Mono dim style="font-size:11px;">—</Mono>
                <input class="ak-input num" type="number" placeholder={$t('最大')} bind:value={c.vmax} />
              </span>
            {:else if meta.kind === 'daterange'}
              <span class="rangewrap">
                <input class="ak-input" type="date" bind:value={c.vmin} />
                <Mono dim style="font-size:11px;">→</Mono>
                <input class="ak-input" type="date" bind:value={c.vmax} />
              </span>
            {:else if meta.kind === 'enum'}
              <select class="ak-input sel cvalue" bind:value={c.value}>
                <option value="" disabled selected>{$t('選擇…')}</option>
                {#each meta.options as o}<option value={o}>{optLabel[o]}</option>{/each}
              </select>
            {:else}
              <input class="ak-input cvalue" placeholder={$t('值…')} bind:value={c.value}
                     on:keydown={(e) => e.key === 'Enter' && run()} spellcheck="false" />
            {/if}

            <button class="cx" title={$t('移除')} aria-label={$t('移除')} on:click={() => removeCondition(i)} disabled={conditions.length === 1}>✕</button>
          </div>
        {/each}
        <button class="addclause" on:click={addCondition}>{$t('+ 新增條件')}</button>
      </div>

      <div class="brun">
        <button class="ak-btn ak-btn--primary" on:click={run} disabled={state === 'loading'}>
          {state === 'loading' ? $t('查詢中…') : $t('執行查詢 →')}
        </button>
        {#if state === 'ok'}
          <Mono dim style="font-size:10.5px;">{$t('{n} 筆符合', { n: total })} · {elapsedMs}ms</Mono>
        {:else if state === 'error'}
          <Mono style="font-size:10.5px;color:var(--ink);">⚠ {$t('查詢失敗：{msg}', { msg: err })}</Mono>
        {:else if err}
          <Mono dim style="font-size:10.5px;">{err}</Mono>
        {/if}
        {#if degraded}<Mono style="font-size:10px;color:var(--ink);">⚠ {degraded}</Mono>{/if}
      </div>
    </div>

    <div class="results">
      {#if state === 'ok' && results.length === 0}
        <div class="emptyresult">{$t('沒有符合條件的素材')}</div>
      {:else if results.length}
        <section class="rgroup">
          <div class="ghead">
            <Mono dim style="font-size:10px;letter-spacing:0.1em;text-transform:uppercase;">{$t('結果')}</Mono>
            <Mono dim style="font-size:10.5px;">{$t('{n} / {total} 支', { n: results.length, total })}</Mono>
          </div>
          <div class="rows">
            {#each results as r, i (r.id)}
              <a class="rrow" class:first={i === 0} href={`#/main-live?sel=${r.id}`}>
                <div class="rthumb">
                  {#if r.thumb}
                    <img class="rthumbimg" src={r.thumb} alt={r.name} loading="lazy" />
                  {:else}
                    <Thumb seed={r.id} kind="video" {theme} />
                  {/if}
                  <Mono style="position:absolute;bottom:2px;right:3px;font-size:9px;color:#f3f2ee;background:rgba(10,10,12,.78);padding:1px 3px;">{r.dur}</Mono>
                </div>
                <div class="rcontent">
                  <div class="rtop">
                    <Mono style="font-size:11.5px;font-weight:500;color:var(--ink);">{r.name}</Mono>
                    <div class="rtags">{#each r.tags as t}<span class="rtag">{t}</span>{/each}</div>
                  </div>
                </div>
                {#if r.rating}<div class="rrating"><Mono dim style="font-size:9px;letter-spacing:0.08em;text-transform:uppercase;">{optLabel[r.rating] || r.rating}</Mono></div>{/if}
                <div class="raction"><span class="ak-btn openbtn">{$t('開啟 →')}</span></div>
              </a>
            {/each}
          </div>
        </section>
      {/if}
    </div>
  </div>
</div>

<style>
  .artboard { width: 100%; max-width: 1920px; height: var(--win-h); background: var(--bg); color: var(--ink); display: grid; grid-template-rows: 52px 1fr; overflow: hidden; margin: 0 auto; }
  .main { display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
  .builder { padding: 22px clamp(16px, calc(var(--win-w) * 0.04), 64px) 16px; border-bottom: 1px solid var(--rule); }
  .matchrow { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  .seg { display: flex; border: 1px solid var(--rule); width: fit-content; }
  .segsep { width: 1px; background: var(--rule); }
  .segbtn { font-family: var(--ak-mono); font-size: 10.5px; letter-spacing: 0.06em; text-transform: uppercase; padding: 5px 12px; min-height: 24px; background: transparent; color: var(--ink-2); border: none; cursor: pointer; line-height: 1; }
  .segbtn.on { background: var(--invert); color: var(--invert-ink); font-weight: 700; }
  .clauses { display: flex; flex-direction: column; gap: 8px; margin-top: 14px; }
  .clause { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  /* one row: field | op | value (takes the slack) | ✕ — at 900px the fixed
     190+110+240 min widths wrapped the value and ✕ onto their own lines */
  .clause { flex-wrap: nowrap; }
  .cfield { min-width: 150px; flex: 0 1 190px; }
  .cop { min-width: 90px; flex: 0 1 110px; }
  .cop.static { font-family: var(--ak-mono); font-size: 10.5px; letter-spacing: 0.05em; color: var(--quiet); padding: 0 8px; min-width: 110px; }
  .cvalue { min-width: 120px; flex: 1 1 240px; }
  .rangewrap { display: flex; align-items: center; gap: 8px; }
  .rangewrap .num { width: 110px; }
  .cx { background: transparent; border: 1px solid var(--rule); color: var(--quiet); cursor: pointer; width: 26px; height: 26px; line-height: 1; }
  .cx:hover:not(:disabled) { border-color: var(--ink); color: var(--ink); }
  .cx:disabled { opacity: 0.4; cursor: default; }
  .addclause { margin-top: 4px; align-self: flex-start; font-family: var(--ak-mono); font-size: 10.5px; letter-spacing: 0.06em; text-transform: uppercase; background: transparent; border: 1px dashed var(--rule-hi); color: var(--ink-2); padding: 6px 12px; cursor: pointer; }
  .addclause:hover { border-style: solid; }
  .brun { display: flex; align-items: center; gap: 14px; margin-top: 16px; }
  .results { flex: 1; overflow: auto; padding: 14px 64px 18px; }
  .rgroup { margin-bottom: 16px; }
  .ghead { display: flex; align-items: baseline; gap: 12px; margin-bottom: 8px; padding-bottom: 6px; border-bottom: 1px solid var(--rule); }
  .emptyresult { padding: 24px 16px; font-family: var(--ak-mono); font-size: 11px; color: var(--quiet); text-align: center; letter-spacing: 0.05em; }
  .rrow { display: grid; grid-template-columns: 100px 1fr 70px 78px; gap: 14px; align-items: center; padding: 5px 0; border-top: 1px solid var(--rule); cursor: pointer; text-decoration: none; color: inherit; }
  .rrow.first { border-top: none; }
  .rrow:hover { background: var(--surface-2); }
  .rthumb { position: relative; aspect-ratio: 16 / 9; background: var(--surface-2); overflow: hidden; }
  .rthumbimg { width: 100%; height: 100%; object-fit: cover; display: block; }
  .rcontent { min-width: 0; }
  .rtop { display: flex; align-items: baseline; gap: 8px; }
  .rtags { display: flex; gap: 4px; }
  .rtag { font-family: var(--ak-mono); font-size: 9px; padding: 1px 4px; border: 1px solid var(--rule); color: var(--quiet); line-height: 1.2; }
  .rrating { text-align: right; }
  .raction { display: flex; justify-content: flex-end; }
  .openbtn { padding: 5px 9px; }
</style>
