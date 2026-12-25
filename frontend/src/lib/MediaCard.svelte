<!-- One clip on the main page: its pictures side by side, name, sentence. Forwards
     click/hover events to parent (selection lives upstream). -->
<script>
  import { createEventDispatcher } from 'svelte'
  import Thumb from './Thumb.svelte'
  import Rating from './Rating.svelte'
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
  // The pictures to show (addresses), one slot of the page's grid for each. Without
  // one, and for one that does not load, the abstract Thumb stands in.
  export let shown = [null]
  // What stands at the right of the name.
  export let fact = ''
  // Multi-select for batch export. Off by default so mock screens are unchanged.
  export let selectable = false
  export let checked = false
  // True while anything in the grid is picked: every box shows, so adding the
  // next clip stays one click away. Otherwise a box appears only on hover.
  export let picking = false
  // Small-card density: no sentence.
  export let compact = false
  // 12.6: desktop-only native drag of the original file into Resolve / Finder.
  export let dragOut = false
  // Action that fetches the matching sentence of a search result (matchLines.js).
  export let watch = () => {}
  const dispatch = createEventDispatcher()
  let failed = {}
  let imgEl
  $: slots = shown.length
  // A video goes by its name alone; anything else says what it is.
  const shortName = (m) => (m.kind === 'video' ? m.name.replace(/\.[A-Za-z0-9]{2,4}$/, '') : m.name)
  function onEnter() {
    if (dragOut) prepare(m.id).catch(() => {}) // path must be ready before the drag starts
  }
  function onDragStart(e) {
    if (!dragOut) return
    e.preventDefault()
    if (!startDragOut(m.id, null, imgEl)) {
      prepare(m.id)
        .then(() => pushToast($t('已準備完成，請再拖曳一次')))
        .catch((err) => pushToast(err?.message || String(err), 'error'))
    }
  }
</script>

<!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
<div class="card" class:selected class:hover class:picking class:compact class:ng={m.rating === 'ng'} style:grid-column={slots > 1 ? `span ${slots}` : null}
  draggable={dragOut ? "true" : undefined} title={dragOut ? $t('可拖曳至剪輯軟體，或 Finder／檔案總管') : undefined}
  on:click on:mouseenter on:mouseenter={onEnter} on:mouseleave on:dragstart={onDragStart}
  use:watch={m.pending ? m.id : null}>
  <div class="strip">
    <div class="pictures">
      {#each shown as url, i (i)}
        {#if url && !failed[url]}
          {#if i === 0}
            <img bind:this={imgEl} src={url} alt={m.name} loading="lazy" decoding="async" draggable="false" on:error={() => (failed[url] = true)} />
          {:else}
            <img src={url} alt="" loading="lazy" decoding="async" draggable="false" on:error={() => (failed[url] = true)} />
          {/if}
        {:else}
          <div class="blank">{#if i === 0}<Thumb seed={m.id} kind={m.kind} {theme} />{/if}</div>
        {/if}
      {/each}
    </div>
    {#if selectable}
      <!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
      <div
        class="pick"
        class:on={checked}
        title={$t('加入匯出選取')}
        on:click|stopPropagation={() => dispatch('toggle', m.id)}
      >{checked ? '✓' : ''}</div>
    {/if}
    {#if selected}
      <CornerTick pos="tl" /><CornerTick pos="tr" /><CornerTick pos="bl" /><CornerTick pos="br" />
    {/if}
  </div>
  <div class="head">
    <span class="name" title={m.name}>{shortName(m)}</span>
    <!-- Unrated is the default state (most of a fresh library): a "—" chip on
         every clip was noise, so only a real rating draws a mark. -->
    {#if m.rating && m.rating !== 'none'}<Rating value={m.rating} />{/if}
    <span class="fact">{fact}</span>
  </div>
  <!-- What the clip shows, or for a search result the sentence that matched. A clip
       that has not been analysed has no line: nothing stands in for it. -->
  {#if m.line && !compact}
    <div class="line" title={m.line}>{#if m.at != null}<span class="at">▶ {fmtMatchTime(m.at)}</span>{/if}{#each markWords(m.line, m.words) as p}{#if p.hit}<b>{p.text}</b>{:else}{p.text}{/if}{/each}</div>
  {/if}
</div>

<style>
  .card { position: relative; cursor: pointer; min-width: 0; }
  .strip { position: relative; height: var(--picture-h, 111px); }
  .pictures { display: flex; gap: 1px; height: 100%; overflow: hidden; background: var(--bg); }
  .pictures img, .blank { flex: 1 1 0; min-width: 0; height: 100%; object-fit: cover; display: block; background: var(--surface-2); }
  .card.ng .pictures { opacity: 0.45; }
  /* The frame stands off the pictures by 4px, so it is on the page and never on a
     picture, where a bright one would swallow it. */
  .card.selected .strip::after {
    content: ''; position: absolute; inset: -4px; z-index: 2; pointer-events: none;
    border: 1px solid var(--invert);
  }
  .strip :global(.tick) { margin: -4px; border-width: 3px; }
  .card.hover:not(.selected) .strip { outline: 1px solid var(--rule-hi); outline-offset: 3px; }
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
  .head { display: flex; align-items: center; gap: 8px; margin-top: 8px; font-family: var(--ak-mono); min-height: 17px; }
  .name { font-size: 11.5px; color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
  .card.ng .name { text-decoration: line-through; color: var(--quiet); }
  .fact { margin-left: auto; font-size: 10.5px; color: var(--quiet); white-space: nowrap; }
  /* The small size: the name has a line to itself, so a rating never cuts it short. */
  .card.compact .head { flex-wrap: wrap; gap: 2px 6px; margin-top: 6px; }
  .card.compact .name { flex: 0 0 100%; }
  .card.compact .fact { margin-left: 0; }
  .line {
    word-spacing: 0.02px; /* at 0 WebKit swallows the space in front of a bold word */
    margin-top: 3px; font-size: 12.5px; line-height: 1.45; color: var(--ink-2); overflow: hidden;
    display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2;
  }
  .line b { color: var(--ink); font-weight: 600; }
  .at { font-family: var(--ak-mono); font-size: 10.5px; color: var(--ink); margin-right: 6px; }
</style>
