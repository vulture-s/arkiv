<!-- Heading of one shoot day on the main page. Stays at the top while its clips scroll. -->
<script>
  import { t, locale } from './i18n.js'
  import { dayTitle } from './clipRows.js'
  export let date = null // ISO day, or null for clips without a shoot date
  export let facts = [] // what the right side says
  $: title = date ? dayTitle(date, $locale) : null
</script>

<h2 class="dayhead">
  {#if title}
    <span class="ak-display big">{title.big}</span>
    <span class="weekday">{title.weekday}</span>
    {#if title.year}<span class="mono">{title.year}</span>{/if}
  {:else}
    <span class="none">{$t('無拍攝日期')}</span>
  {/if}
  <span class="mono facts">{facts.join(' · ')}</span>
</h2>

<style>
  .dayhead {
    position: sticky; top: var(--dayhead-top, 0px); z-index: 4; background: var(--bg);
    margin: 0; padding: 13px 0 8px; border-bottom: 1px solid var(--ink);
    display: flex; align-items: baseline; gap: 12px; font-weight: 400;
  }
  .big { font-size: 34px; line-height: 1; }
  .weekday { font-size: 13px; font-weight: 500; color: var(--ink-2); }
  .none { font-size: 17px; font-weight: 700; line-height: 34px; }
  .mono { font-family: var(--ak-mono); font-size: 11px; color: var(--quiet); }
  .facts { margin-left: auto; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
</style>
