<!-- What the card holds beside the chosen source folder, shown under the source before the
     start (lib/offloadOutside.js). Black and white: red is for files that failed. -->
<script>
  import { createEventDispatcher } from 'svelte'
  import Mono from './Mono.svelte'
  import { t } from './i18n.js'
  import { outsideRows } from './offloadOutside.js'

  export let outside // {root, checked, items}
  export let busy = false

  const dispatch = createEventDispatcher()
  const FEW = 4
  let all = false
  $: rows = outsideRows(outside)
  $: shown = all ? rows : rows.slice(0, FEW)
</script>

<div class="outside" role="status">
  {#if rows.length}
    <div class="head">{$t('卡上還有下列檔案，本次不會複製')}</div>
    <div class="rows">
      {#each shown as row}
        <div class="row">
          <Mono style="font-size:11px;min-width:0;overflow-wrap:anywhere;">{row.name}</Mono>
          <Mono dim style="font-size:10.5px;white-space:nowrap;">{row.amount}</Mono>
        </div>
      {/each}
    </div>
  {/if}
  {#if !outside.checked}
    <div class="unsure">{$t('無法確認卡上是否還有其他檔案。格式化記憶卡之前，請先自行確認。')}</div>
  {/if}
  {#if outside.root || rows.length > FEW}
    <div class="acts">
      {#if outside.root}
        <button class="ak-btn" on:click={() => dispatch('whole')} disabled={busy}
                title={$t('將來源改為 {path}，並重新預覽', { path: outside.root })}>{$t('改為整張記憶卡')}</button>
      {/if}
      {#if rows.length > FEW}
        <button class="more" aria-expanded={all} on:click={() => (all = !all)}>{all ? $t('收合') : $t('顯示其他 {n} 項', { n: rows.length - FEW })}</button>
      {/if}
    </div>
  {/if}
</div>

<style>
  .outside { border: 1px solid var(--ink); padding: 10px 12px; display: flex; flex-direction: column; gap: 8px; }
  .head, .unsure { font-size: 12.5px; line-height: 1.5; color: var(--ink); }
  .head { font-weight: 700; }
  .rows { max-height: 180px; overflow: auto; }
  .row { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; padding: 3px 0; border-top: 1px solid var(--rule); }
  .acts { display: flex; align-items: center; gap: 14px; }
  .more { background: none; border: none; padding: 6px 0; font-size: 12px; color: var(--quiet); text-decoration: underline; cursor: pointer; }
  .more:hover { color: var(--ink); }
</style>
