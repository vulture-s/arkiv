<!-- Rating — type weight + border only. No shapes, no color. -->
<script>
  import { t } from './i18n.js'
  export let value // 'good' | 'ng' | 'rev' | 'none'
</script>

{#if value === 'good'}
  <span class="ak-rate ak-rate--good">{$t('可用')}</span>
{:else if value === 'ng'}
  <span class="ak-rate ak-rate--ng">N·G</span>
{:else if value === 'rev'}
  <span class="ak-rate ak-rate--rev">{$t('待確認')}</span>
{:else}
  <span class="ak-rate ak-rate--none">—</span>
{/if}
