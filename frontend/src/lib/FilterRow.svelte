<!-- kind filter (all/video/audio) + rating filter (good/rev/ng, toggle). Bindable. -->
<script>
  import { t } from './i18n.js'
  export let activeFilter = 'all'
  export let activeRating = null
  $: filters = [['all', $t('全部')], ['video', $t('影片')], ['audio', $t('聲音')], ['image', $t('圖片')]]
  $: ratings = [['good', $t('可用')], ['rev', $t('待確認')], ['ng', 'N·G']]
</script>

<div class="filters">
  {#each filters as [key, label]}
    <button class="fbtn" class:active={activeFilter === key} on:click={() => (activeFilter = key)}>{label}</button>
  {/each}
  <div class="vrule"></div>
  {#each ratings as [key, label]}
    <button
      class="fbtn"
      class:active={activeRating === key}
      on:click={() => (activeRating = activeRating === key ? null : key)}
    >{label}</button>
  {/each}
</div>

<style>
  /* wrap so the last kind/rating chip (N·G) doesn't clip in a narrow center column */
  .filters { display: flex; flex-wrap: wrap; gap: var(--tb-gap, 4px); }
  .fbtn {
    font-family: var(--ak-mono); font-size: 10.5px; letter-spacing: var(--tb-track, 0.08em); text-transform: uppercase;
    padding: 4px var(--tb-pad, 9px); background: transparent; color: var(--ink-2);
    border: 1px solid var(--rule); cursor: pointer; line-height: 1;
    height: var(--tb-h, auto); box-sizing: border-box; white-space: nowrap;
  }
  .fbtn.active { background: var(--invert); color: var(--invert-ink); border-color: var(--invert); }
  .vrule { width: 1px; background: var(--rule); margin: 0 var(--tb-gap, 4px); }
</style>
