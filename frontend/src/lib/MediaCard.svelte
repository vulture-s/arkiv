<!-- Grid card. Forwards click/hover events to parent (selection lives upstream). -->
<script>
  import { createEventDispatcher } from 'svelte'
  import Thumb from './Thumb.svelte'
  import Rating from './Rating.svelte'
  import Mono from './Mono.svelte'
  import CornerTick from './CornerTick.svelte'
  import { markWords } from './excerpt.js'
  import { fmtMatchTime } from './matchTime.js'
  import { prepare, startDragOut } from './dragOut.js'
  import { pushToast } from './toast.js'
  import { t } from './i18n.js'
  export let m
  export let theme = 'dark'
  export let selected = false
  export let hover = false
  // Optional real thumbnail URL (live data). Falls back to abstract Thumb.
  export let thumbUrl = null
  // Multi-select for batch export. Off by default so mock screens are unchanged.
  export let selectable = false
  export let checked = false
  // True while anything in the grid is picked: every box shows, so adding the
  // next clip stays one click away. Otherwise a box appears only on hover.
  export let picking = false
  // Small-card density: no sentence, no shoot date, so name + rating + size still fit.
  export let compact = false
  // 12.6: desktop-only native drag of the original file into Resolve / Finder.
  export let dragOut = false
  // Action that fetches the matching sentence of a search result (matchLines.js).
  export let watch = () => {}
  const dispatch = createEventDispatcher()
  let imgFailed = false
  let imgEl
  function onEnter() {
    if (dragOut) prepare(m.id).catch(() => {}) // path must be ready before the drag starts
  }
  function onDragStart(e) {
    if (!dragOut) return
    e.preventDefault()
    if (!startDragOut(m.id, null, imgEl)) {
      prepare(m.id)
        .then(() => pushToast($t('準備好了，再拖一次')))
        .catch((err) => pushToast(err?.message || String(err), 'error'))
    }
  }
</script>

<!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
<div class="card" class:selected class:hover class:picking draggable={dragOut ? "true" : undefined} title={dragOut ? $t('可拖到剪輯軟體或 Finder') : undefined}
  on:click on:mouseenter on:mouseenter={onEnter} on:mouseleave on:dragstart={onDragStart}
  use:watch={m.pending ? m.id : null}>
  <div class="thumbarea">
    {#if thumbUrl && !imgFailed}
      <img class="thumbimg" bind:this={imgEl} src={thumbUrl} alt={m.name} loading="lazy" draggable="false" on:error={() => (imgFailed = true)} />
    {:else}
      <Thumb seed={m.id} kind={m.kind} {theme} />
    {/if}
    <div class="dur">{m.dur}</div>
    {#if selectable}
      <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
      <div
        class="pick"
        class:on={checked}
        title={$t('加入匯出選取')}
        on:click|stopPropagation={() => dispatch('toggle', m.id)}
      >{checked ? '✓' : ''}</div>
    {/if}
  </div>
  {#if selected}
    <CornerTick pos="tl" /><CornerTick pos="tr" /><CornerTick pos="bl" /><CornerTick pos="br" />
  {/if}
  <div class="meta">
    <div class="name" class:ng={m.rating === 'ng'}>{m.name}</div>
    <!-- What the clip shows, or for a search result the sentence that matched. A clip
         that has not been analysed has no line: nothing stands in for it. -->
    {#if m.line && !compact}
      <div class="line" title={m.line}>{#if m.at != null}<span class="at">▶ {fmtMatchTime(m.at)}</span>{/if}{#each markWords(m.line, m.words) as p}{#if p.hit}<b>{p.text}</b>{:else}{p.text}{/if}{/each}</div>
    {/if}
    <div class="row">
      <!-- Unrated is the default state (most of a fresh library): a "—" chip on
           every card was noise, so only a real rating draws a mark. -->
      {#if m.rating && m.rating !== 'none'}<Rating value={m.rating} />{:else}<span></span>{/if}
      <span class="tail">
        <!-- 拍攝日：讀不到就整個不顯示。列一個 fallback 到入庫時間的日期，
             會讓整格看起來很權威而且是錯的。 -->
        {#if m.shot && !compact}<Mono dim style="font-size:10px;">{m.shot}</Mono>{/if}
        <Mono dim style="font-size:10px;">{m.size}</Mono>
      </span>
    </div>
  </div>
</div>

<style>
  /* Cards of one row are equally high; the last line sits at the bottom of each. */
  .card { background: var(--bg); position: relative; cursor: pointer; display: flex; flex-direction: column; }
  /* The frame is an overlay sitting ON the 1px grid gutter (inset -1px), not an inset
     shadow: the thumbnail paints over an inset shadow, so it only showed round the meta
     row, and there it ran beside the gutter rule as two parallel lines. The corner ticks
     hang off the card for the same reason — inside .thumbarea (overflow hidden) they
     were clipped and the bottom pair sat at the thumbnail's edge, mid-card. */
  .card.selected { z-index: 1; }
  .card.selected::after {
    content: ''; position: absolute; inset: -1px; z-index: 2; pointer-events: none;
    border: 1px solid var(--invert);
  }
  .card.hover:not(.selected) { outline: 1px solid var(--rule-hi); outline-offset: -1px; }
  .thumbarea { position: relative; width: 100%; aspect-ratio: 16 / 9; flex-shrink: 0; background: var(--surface-2); overflow: hidden; }
  .thumbimg { width: 100%; height: 100%; object-fit: cover; display: block; }
  .dur {
    position: absolute; bottom: 6px; right: 6px;
    font-family: var(--ak-mono); font-size: 10.5px; letter-spacing: 0.02em;
    color: #f3f2ee; background: rgba(10, 10, 12, 0.78); padding: 2px 5px; line-height: 1;
  }
  .pick {
    position: absolute; top: 6px; left: 6px; width: 18px; height: 18px;
    display: flex; align-items: center; justify-content: center;
    font-family: var(--ak-mono); font-size: 11px; line-height: 1; cursor: pointer;
    background: rgba(10, 10, 12, 0.7); color: #f3f2ee;
    border: 1px solid rgba(243, 242, 238, 0.5);
  }
  /* 24px to click; the box itself stays 18 so it doesn't cover the picture */
  .pick::before { content: ''; position: absolute; inset: -4px; }
  .pick { opacity: 0; transition: opacity 80ms linear; }
  .card:hover .pick, .card.picking .pick, .pick.on { opacity: 1; }
  .pick.on { background: var(--invert); color: var(--invert-ink); border-color: var(--invert); font-weight: 700; }
  .meta { padding: 8px 10px 10px; display: flex; flex-direction: column; gap: 4px; flex: 1; }
  .name {
    font-family: var(--ak-mono); font-size: 11.5px; color: var(--ink);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .name.ng { text-decoration: line-through; color: var(--quiet); }
  .line {
    word-spacing: 0.02px; /* at 0 WebKit swallows the space in front of a bold word */
    font-size: 12px; line-height: 1.45; color: var(--ink-2); overflow: hidden;
    display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2;
  }
  .line b { color: var(--ink); font-weight: 600; }
  .at { font-family: var(--ak-mono); font-size: 10.5px; color: var(--ink); margin-right: 6px; }
  .row { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-top: auto; }
  .tail { display: flex; align-items: center; gap: 8px; flex: 0 0 auto; }
</style>
