<!-- The whole clip in one strip under the player: pictures, sound, and where somebody
     speaks. Click to play from there; drag over a stretch to set IN and OUT, or take
     hold of one of the two marks and move it. -->
<script>
  import { createEventDispatcher } from 'svelte'
  import { t } from './i18n.js'
  import { clipLength } from './clipRows.js'
  import { cells, speechParts, bars } from './timeline.js'
  export let frames = null // clipFrames(); null while they load
  export let peaks = null // number[] 0..1 from /api/media/{id}/waveform, or null
  export let segments = null // transcript segments [{start, end}], or null
  export let length = 0 // seconds
  export let progress = 0 // 0..1 playhead position
  export let inFrac = null // 0..1, or null
  export let outFrac = null
  export let playable = true // false: nothing to jump to, the marks still work
  export let clip = null // its id: a drag ends with the clip it began on
  const dispatch = createEventDispatcher()

  const STEP = 3 // px from one bar to the next
  const pct = (f) => Math.min(100, Math.max(0, f * 100))
  let width = 0
  $: speech = speechParts(segments, length)
  $: shown = cells(frames || [], length, Math.max(1, Math.round(width / 68)))
  $: sound = bars(peaks, Math.floor(width / STEP), speech)
  $: marked = inFrac != null || outFrac != null
  $: from = inFrac ?? 0
  $: to = outFrac ?? 1

  // One pointer, three jobs: 'in' and 'out' move a mark, 'range' draws a new stretch.
  // Up to 4px of movement is a click.
  let lane
  let drag = null
  const letGo = () => { drag = null }
  $: letGo(clip)
  const at = (e) => {
    const r = lane.getBoundingClientRect()
    return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width))
  }
  function down(e, what) {
    if (e.button) return
    lane.setPointerCapture?.(e.pointerId)
    drag = { what, x: e.clientX, start: at(e), moved: false }
  }
  function move(e) {
    if (!drag || (!drag.moved && Math.abs(e.clientX - drag.x) < 4)) return
    drag.moved = true
    const now = at(e)
    if (drag.what === 'range') dispatch('range', { inFrac: Math.min(drag.start, now), outFrac: Math.max(drag.start, now), at: now })
    else dispatch('trim', { which: drag.what, frac: now })
  }
  function up(e) {
    if (drag && !drag.moved && drag.what === 'range' && playable) dispatch('seek', at(e))
    drag = null
  }
</script>

<div class="timeline">
  <!-- svelte-ignore a11y-no-static-element-interactions -->
  <div class="lane" bind:this={lane} bind:clientWidth={width} title={$t('按一下就從該處播放，拖曳可設定 IN/OUT 範圍')}
    on:pointerdown={(e) => down(e, 'range')} on:pointermove={move} on:pointerup={up} on:pointercancel={() => (drag = null)}>
    {#if !frames || frames.length}
      <div class="pictures">
        {#each shown as f, i (i)}<img src={f.url} alt="" draggable="false" />{/each}
      </div>
    {/if}
    <svg class="sound" viewBox="0 0 {Math.max(1, sound.length * STEP)} 62" preserveAspectRatio="none" aria-hidden="true">
      {#each sound as b, i}
        {@const h = Math.max(2, b.h * 56)}
        <rect x={i * STEP} y={31 - h / 2} width="1.6" height={h} class:quiet={b.spoken === false} />
      {/each}
    </svg>
    <div class="speech">
      {#each speech as p}<i style="left:{pct(p.from)}%;width:{pct(p.to - p.from)}%"></i>{/each}
    </div>
    {#each (frames || []).filter((f) => f.cut && f.t > 0) as f}<i class="cut" style="left:{pct(f.t / length)}%"></i>{/each}
    {#if marked}
      <i class="out-of-range" style="left:0;width:{pct(from)}%"></i>
      <i class="out-of-range" style="right:0;width:{100 - pct(to)}%"></i>
    {/if}
    {#if inFrac != null}
      <!-- svelte-ignore a11y-no-static-element-interactions -->
      <i class="mark in" style="left:{pct(inFrac)}%" on:pointerdown|stopPropagation={(e) => down(e, 'in')}></i>
    {/if}
    {#if outFrac != null}
      <!-- svelte-ignore a11y-no-static-element-interactions -->
      <i class="mark out" style="left:{pct(outFrac)}%" on:pointerdown|stopPropagation={(e) => down(e, 'out')}></i>
    {/if}
    {#if playable}<i class="playhead" style="left:{pct(progress)}%"></i>{/if}
  </div>
  <div class="foot">
    {#if marked}
      <span>IN {clipLength(from * length) || '0:00'} · OUT {clipLength(to * length)}</span>
      <button class="ak-btn clear" on:click={() => dispatch('clear')} title={$t('清除 IN/OUT')}>{$t('清除')}</button>
    {:else}
      <span>0:00</span>
      {#if speech.length}<span class="legend">{$t('橫條為有人說話的段落')}</span>{/if}
      <span>{clipLength(length)}</span>
    {/if}
  </div>
</div>

<style>
  .timeline { padding: 14px 18px 12px; border-bottom: 1px solid var(--rule); }
  .lane { position: relative; cursor: pointer; touch-action: none; user-select: none; -webkit-user-select: none; }
  .pictures { display: flex; gap: 1px; height: 38px; overflow: hidden; background: var(--surface-2); }
  .pictures img { flex: 1 1 0; min-width: 0; height: 100%; object-fit: cover; display: block; background: var(--surface-2); }
  .sound { display: block; width: 100%; height: 62px; }
  .sound rect { fill: var(--ink); }
  .sound rect.quiet { fill: var(--quiet-2); }
  .speech { position: relative; height: 5px; }
  .speech i { position: absolute; top: 0; bottom: 0; background: var(--ink); }
  .cut { position: absolute; top: 0; bottom: 5px; width: 1px; background: var(--rule-hi); pointer-events: none; }
  /* What an export leaves out goes dark; what it takes keeps its light. */
  .out-of-range { position: absolute; top: 0; bottom: 0; background: var(--bg); opacity: 0.68; pointer-events: none; }
  .playhead { position: absolute; top: -4px; bottom: -4px; width: 1px; background: var(--ink); pointer-events: none; }
  .mark { position: absolute; top: -4px; bottom: -4px; width: 2px; margin-left: -1px; background: var(--invert); cursor: ew-resize; }
  .mark::before { content: ''; position: absolute; top: 0; width: 7px; height: 6px; background: var(--invert); }
  .mark.out::before { right: 0; }
  .mark::after { content: ''; position: absolute; inset: -4px -8px; } /* wide enough to take hold of */
  .foot {
    display: flex; align-items: center; justify-content: space-between; gap: 10px; min-height: 24px; margin-top: 6px;
    font-family: var(--ak-mono); font-size: 10.5px; color: var(--quiet); white-space: nowrap;
  }
  .legend { overflow: hidden; text-overflow: ellipsis; }
  .clear { padding: 2px 10px; font-size: 10.5px; }
</style>
