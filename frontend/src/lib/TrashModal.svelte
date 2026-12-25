<!-- Trash (recycle bin) browser. Lists trashed originals, restores one back, or
     purges expired / all. Requires admin scope on remote; token-free on loopback.
     Opened via `open`; close via on:close. -->
<script>
  import { createEventDispatcher } from 'svelte'
  import * as api from './api.js'
  import Eyebrow from './Eyebrow.svelte'
  import Mono from './Mono.svelte'
  import ConfirmDialog from './ConfirmDialog.svelte'
  import { t } from './i18n.js'
  import { localTime } from './localTime.js'
  export let open = false
  const dispatch = createEventDispatcher()

  let items = []
  let loading = false
  let busyId = null
  let msg = ''
  let _wasOpen = false

  // (re)load whenever the modal is (re)opened
  $: if (open && !_wasOpen) { _wasOpen = true; load() }
  $: if (!open) { _wasOpen = false }

  async function load() {
    loading = true
    msg = ''
    try {
      const r = await api.getTrash()
      items = (r && r.trash) || []
    } catch (e) {
      msg = $t('回收桶讀取失敗：{error}', { error: e.message })
    } finally {
      loading = false
    }
  }

  async function restore(item) {
    busyId = item.id
    msg = ''
    try {
      const r = await api.restoreTrash(item.id)
      msg =
        r.ingest === 'triggered'
          ? $t('已還原：{name}（已排入重新匯入）', { name: r.restored_to || item.filename })
          : $t('已還原：{name}', { name: r.restored_to || item.filename })
      items = items.filter((x) => x.id !== item.id)
    } catch (e) {
      msg = $t('還原失敗：{error}', { error: e.message })
    } finally {
      busyId = null
    }
  }

  async function purge(ttlDays) {
    busyId = 'purge'
    msg = ''
    try {
      const r = await api.purgeTrash(ttlDays)
      msg = $t('已清除 {n} 個項目', { n: r.purged })
      items = ttlDays ? [] : items
      await load()
    } catch (e) {
      msg = $t('清空失敗：{error}', { error: e.message })
    } finally {
      busyId = null
    }
  }

  // "清空全部" permanently unlinks every trashed ORIGINAL — the one irreversible
  // action in this modal — so it goes through the same ConfirmDialog the
  // (reversible) delete uses, with the count and total size spelled out.
  let confirmPurgeAll = false
  const fmtBytes = (n) =>
    n >= 1073741824 ? (n / 1073741824).toFixed(1) + ' GB'
      : n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB'
      : Math.max(0, Math.round((n || 0) / 1024)) + ' KB'
  $: purgeAllBytes = items.reduce((a, it) => a + (it.size_bytes || 0), 0)
  // 「清空過期」 is just as permanent as 「清空全部」 for the files it hits, so it
  // confirms too, with the count. "Expired" mirrors the backend's cutoff
  // (deleted_at older than the TTL ≈ expires_at already passed).
  let confirmPurgeExpired = false
  $: expiredItems = items.filter((it) => it.expires_at && Date.parse(it.expires_at) <= Date.now())
  $: purgeExpiredBytes = expiredItems.reduce((a, it) => a + (it.size_bytes || 0), 0)
  function askPurgeExpired() {
    if (!expiredItems.length) { msg = $t('目前沒有超過保留期限的項目'); return }
    confirmPurgeExpired = true
  }

  const fmt = (s) => localTime(s).slice(0, 16) || '—'
  // Esc on the window (the modal's keydown stops propagation, so the backdrop
  // never saw it). While the purge confirm is up, Esc belongs to that dialog.
  function onWinKey(e) {
    if (open && !confirmPurgeAll && e.key === 'Escape') { e.preventDefault(); dispatch('close') }
  }
  const autofocus = (node) => { node.focus() }
  // Focus starts inside the modal and its keydown stops propagation (page
  // shortcuts must not fire), so the window listener never sees Esc from here.
  function onModalKey(e) {
    if (e.key === 'Escape' && open && !confirmPurgeAll) { e.preventDefault(); dispatch('close') }
    e.stopPropagation()
  }
</script>

<svelte:window on:keydown={onWinKey} />

{#if open}
  <div
    class="backdrop"
    role="button"
    tabindex="-1"
    on:click={() => dispatch('close')}
    on:keydown={(e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault()
        dispatch('close')
      }
    }}
  >
    <div
      class="modal"
      role="dialog"
      aria-modal="true"
      aria-label={$t('回收桶')}
      tabindex="-1"
      use:autofocus
      on:click|stopPropagation
      on:keydown={onModalKey}
    >
      <div class="head">
        <Eyebrow>{$t('回收桶')}</Eyebrow>
        <div class="head-actions">
          <button class="ak-btn" on:click={askPurgeExpired} disabled={busyId === 'purge' || !items.length} title={$t('清除超過保留期限的原始檔')}>{$t('清除過期項目')}</button>
          <button class="ak-btn danger" on:click={() => (confirmPurgeAll = true)} disabled={busyId === 'purge' || !items.length} title={$t('立即清空全部')}>{$t('清空全部')}</button>
          <button class="ak-btn" on:click={() => dispatch('close')}>{$t('關閉')}</button>
        </div>
      </div>

      {#if msg}<div class="msg"><Mono>{msg}</Mono></div>{/if}

      {#if loading}
        <div class="empty"><Mono dim>{$t('讀取中…')}</Mono></div>
      {:else if items.length === 0}
        <div class="empty"><Mono dim>{$t('回收桶中沒有項目。')}</Mono></div>
      {:else}
        <div class="rows">
          {#each items as item (item.id)}
            <div class="row">
              <div class="meta">
                <div class="fname">{item.filename}</div>
                <Mono dim style="font-size:10px;">{$t('刪除日期 {deleted} · 保留至 {expires}', { deleted: fmt(item.deleted_at), expires: fmt(item.expires_at) })}</Mono>
              </div>
              <button class="ak-btn" on:click={() => restore(item)} disabled={busyId === item.id}>{$t('還原')}</button>
            </div>
          {/each}
        </div>
      {/if}
    </div>
  </div>
{/if}

<!-- after the modal in DOM order: same z-index, so this paints on top -->
<ConfirmDialog
  open={confirmPurgeAll}
  danger
  title={$t('要永久清空回收桶嗎？')}
  message={$t('將永久刪除 {n} 個原始檔（共 {size}），無法復原。', { n: items.length, size: fmtBytes(purgeAllBytes) })}
  confirmLabel={$t('永久刪除')}
  busy={busyId === 'purge'}
  on:cancel={() => (confirmPurgeAll = false)}
  on:confirm={async () => { await purge(0); confirmPurgeAll = false }}
/>

<ConfirmDialog
  open={confirmPurgeExpired}
  danger
  title={$t('要清除超過保留期限的項目嗎？')}
  message={$t('將永久刪除 {n} 個超過保留期限的原始檔（共 {size}），無法復原。', { n: expiredItems.length, size: fmtBytes(purgeExpiredBytes) })}
  confirmLabel={$t('永久刪除')}
  busy={busyId === 'purge'}
  on:cancel={() => (confirmPurgeExpired = false)}
  on:confirm={async () => { await purge(null); confirmPurgeExpired = false }}
/>

<style>
  .backdrop {
    position: fixed; inset: 0; background: rgba(0, 0, 0, 0.5);
    display: flex; align-items: center; justify-content: center; z-index: 1000;
  }
  .modal {
    background: var(--bg); color: var(--ink); width: 560px; max-width: calc(var(--win-w) * 0.92);
    max-height: calc(var(--win-h) * 0.8); padding: 18px; box-shadow: inset 0 0 0 1px var(--invert);
    display: flex; flex-direction: column; gap: 12px; overflow: hidden;
  }
  .head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  .head-actions { display: flex; gap: 6px; }
  .msg { font-size: 11.5px; }
  .empty { padding: 24px 0; text-align: center; }
  .rows { overflow-y: auto; display: flex; flex-direction: column; gap: 1px; background: var(--rule); }
  .row {
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    background: var(--bg); padding: 8px 12px;
  }
  .meta { min-width: 0; }
  .fname { font-size: 12.5px; font-weight: 500; word-break: break-all; }
  .danger { background: var(--danger); color: var(--danger-ink); border-color: var(--danger); }
</style>
