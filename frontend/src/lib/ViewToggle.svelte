<!-- grid / list view toggle. Bindable. -->
<script>
  import { t } from './i18n.js'
  export let view = 'grid'
</script>

<div class="vt">
  <button class="vbtn" class:active={view === 'grid'} on:click={() => (view = 'grid')}>{$t('格狀')}</button>
  <div class="sep"></div>
  <button class="vbtn" class:active={view === 'list'} on:click={() => (view = 'list')}>{$t('清單')}</button>
</div>

<style>
  .vt { display: flex; border: 1px solid var(--rule); }
  .vbtn {
    font-family: var(--ak-mono); font-size: 10.5px; letter-spacing: var(--tb-track, 0.08em); text-transform: uppercase;
    padding: 4px var(--tb-pad, 9px); background: transparent; color: var(--ink-2); border: none; cursor: pointer; line-height: 1;
    height: var(--tb-h, auto); box-sizing: border-box;
  }
  .vbtn.active { background: var(--invert); color: var(--invert-ink); }
  .sep { width: 1px; background: var(--rule); }
</style>
