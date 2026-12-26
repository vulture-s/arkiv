<!-- S4 — DIT Offload, ported into the SPA (was the standalone /dit island:
     dit-offload.html, which couldn't @fontsource-bundle, had inline-only tokens,
     and lived outside the router). This route uses app.css tokens + the shared
     primitives, so it inherits dual-theme + bundled faces for free.

     Built to the LOCKED interaction draft (plan §DIT, 2026-06-15):
       1. Human gate — Preview (read-only layout) must run first; Run is the
          explicit second click. No auto-run.
       2. offload ↔ ingest is two phases — offload (copy + xxh3 verify + ascMHL)
          completes on its own, then offers "接著 ingest →" handing the destination
          to /ingest-setup. Not one button to the end.
       3. Error red is the sanctioned exception — copy/checksum failures get a red
          signal (data-safety); every other state stays the brutalist B&W (+ cyan
          for in-progress). Reverses PR #59's pure-mono rule for failures only.

     Safety: offload.py copies + verifies, NEVER deletes the source. -->
<script>
  import { push } from 'svelte-spa-router'
  import { VERSION } from '../lib/version.js'
  import { onDestroy } from 'svelte'
  import * as api from '../lib/api.js'
  import ArkivLogo from '../lib/ArkivLogo.svelte'
  import PageBar from '../lib/PageBar.svelte'
  import Mono from '../lib/Mono.svelte'
  import ConfirmDialog from '../lib/ConfirmDialog.svelte'
  import Eyebrow from '../lib/Eyebrow.svelte'
  import { resolvedTheme } from '../lib/prefs.js'
  import { pickFolder, canPickFolder } from '../lib/pickFolder.js'
  import { pushToast } from '../lib/toast.js'
  import { t, apiErrorText } from '../lib/i18n.js'
  import OffloadRenameDialog from '../lib/OffloadRenameDialog.svelte'
  import OffloadOutside from '../lib/OffloadOutside.svelte'
  import { outsideLine } from '../lib/offloadOutside.js'
  import {
    conflictsFromDone, shouldOpenRenameDialog, cardStatus, statusLine, applyResolveResult,
    notCopiedRows, drivesComplete, runFailed,
  } from '../lib/offloadConflicts.js'

  let src = ''
  let organize = ''
  let dsts = [''] // one or more backup destinations (one-click multi-backup)
  let includeHeic = true

  let phase = 'idle' // idle | previewing | preview | running | done
  let preview = null // {src, count, organize, files:[{source, rel, size_mb}], not_copied, left_on_card}
  let err = ''

  // run progress
  let curDst = ''
  // Which post-copy pass is running. The copy bar hits N/N long before the
  // offload is finished — the MHL write and verify each re-read every byte
  // and emit nothing of their own, so without this the UI looks hung.
  let stage = '' // '' | 'mhl_write' | 'mhl_verify'
  let stageFiles = 0
  let pTotal = 0
  let pDone = 0
  let pFailed = 0
  let pConflicts = 0 // same name, other content: waits for a new name
  let conflictToasted = false
  let recent = [] // [{name, status, mibs}] — last handful of files, failed flagged; mibs = copy MiB/s (#537)
  let summary = null // {dst: {verified_files, failed_files, mhl_path, status}}
  let doneCode = null
  // R5-17 (#45): a running offload used to be uncancellable — Cancel just navigated
  // away and left the fetch (and the server-side copy) running orphaned. Hold the
  // AbortController so Stop / navigate-away can drop the connection; the server
  // already terminates the copy subprocess on disconnect (offload_run GeneratorExit).
  let abortCtl = null
  let stopped = false

  // Same-name conflicts (Hevin 2026-10-09 23:14): the run ends needs_rename and
  // the rename dialog opens by itself. `card` is the one status that decides
  // whether this card may be formatted — only 'done' may (lib/offloadConflicts.js).
  let card = '' // '' | done | needs_rename | incomplete | failed
  let renameRows = []
  let renameOpen = false
  let renameBusy = ''
  let runSrc = '' // the card the conflicts belong to (src may be edited after the run)
  let runHeic = true
  let doneEvent = null // the last `done` event: what stayed on the card (not_copied / left_on_card)
  $: leftRows = notCopiedRows(phase === 'preview' ? preview : doneEvent)
  $: leftOnCard = doneEvent?.left_on_card || 0
  $: renamePending = renameRows.filter((r) => r.state === 'pending' || r.state === 'error').length

  // What the card holds beside the chosen folder, by source path: the notice belongs to the
  // source in the field, the line in the result to the source that was copied. Asked for on
  // its own, so counting a full card never holds up the preview or the start.
  let outsideBySrc = {}
  let runOutside // stays as it was at the run: the card may be ejected or swapped by the next check
  $: outside = outsideBySrc[src.trim()]
  $: notIncluded = phase === 'done' ? outsideLine(runOutside) : ''
  async function checkOutside(path) {
    if (!path || outsideBySrc[path]?.checking) return
    const keep = (answer) => {
      // The run was waiting for this very answer.
      if (runOutside?.checking && runOutside === outsideBySrc[path]) runOutside = answer
      outsideBySrc = { ...outsideBySrc, [path]: answer }
    }
    keep({ root: null, checked: true, items: [], checking: true })
    try {
      keep(await api.offloadOutside({ src: path }))
    } catch (e) {
      // 400: there is no such folder, which the preview says. Anything else must not pass in silence.
      keep(e?.status === 400 ? null : { root: null, checked: false, items: [] })
    }
  }
  function useWholeCard() {
    src = outside.root
    doPreview()
  }

  $: liveDsts = dsts.map((d) => d.trim()).filter(Boolean)
  // Run is armed after a Preview; also re-armed after a Stop so the user can
  // Resume directly — the backend keeps a per-source state file and picks up from
  // the last verified file (R5-17 #19), no re-Preview needed.
  // The human gate (Preview must precede Run, plan §DIT rule 1) is unchanged as
  // a RULE — what changed is how it refuses. It used to be folded into the
  // button's `disabled` along with the destination check, so a user with a blank
  // form got one greyed-out button and no way to tell which of the two things it
  // wanted. Now the button is pressable whenever a run isn't already going, and
  // every refusal names its reason.
  $: previewed = phase === 'preview' || (phase === 'done' && stopped)
  $: pct = pTotal ? Math.min(100, Math.round((pDone / pTotal) * 100)) : 0
  // A stopped run without a summary is "stopped", not "failed".
  $: anyFailed = phase === 'done' && (!stopped || !!summary) && runFailed({ summary, code: doneCode, card })
  const base = (p) => String(p).split(/[\\/]/).pop()

  function addDst() { dsts = [...dsts, ''] }
  function removeDst(i) { dsts = dsts.filter((_, j) => j !== i); if (!dsts.length) dsts = [''] }

  // Browse buttons only exist in the desktop shell (see lib/pickFolder.js).
  // Cancel returns null and must leave the field untouched — a card path someone
  // typed is not worth losing to a stray Escape.
  //
  // Errors are toasted rather than left to an unhandled rejection. The first cut
  // had no catch, so when the chooser did not come up the button looked simply
  // dead: no dialog, no message, nothing in the UI to act on. A picker that
  // fails must say so — silence is the one outcome that cannot be debugged.
  const canBrowse = canPickFolder()
  async function browse(current) {
    try {
      return await pickFolder(current)
    } catch (e) {
      pushToast($t('無法開啟資料夾選擇視窗：{name} {msg}', { name: e?.name || '', msg: e?.message || e }), 'error')
      return null
    }
  }
  async function browseSrc() {
    const p = await browse(src)
    if (p) { src = p; checkOutside(p) }
  }
  async function browseDst(i) {
    const p = await browse(dsts[i])
    if (p) dsts[i] = p
  }

  // Required-path guards. These toast rather than only setting `err`, because a
  // line of inline text is easy to miss and the failure it reports is the one a
  // user is most likely to hit: pressing the action with a field still blank.
  // `err` stays the channel for operation failures (a copy that broke), so the
  // two do not compete: validation shouts, runtime errors stay on the page.
  //
  // A toast, not a native alert(): a modal blocks the whole webview, and in a
  // Tauri window a blocked webview stops responding to everything else.
  // Collects EVERY unmet prerequisite, not just the first. Reporting them one at
  // a time turns the form into a guessing game: you fill the source, press
  // again, and only then find out a destination was blank too.
  function blockers({ needDst, needPreview }) {
    const missing = []
    if (!src.trim()) missing.push($t('來源路徑'))
    if (needDst && liveDsts.length === 0) missing.push($t('至少一個備份目的地'))
    if (needPreview && !previewed) missing.push($t('來源檔案清單（請先按「預覽」）'))
    return missing
  }

  async function doPreview() {
    const missing = blockers({ needDst: false, needPreview: false })
    if (missing.length) { pushToast($t('無法預覽，尚缺：{list}', { list: missing.join($t('、')) }), 'error'); return }
    err = ''; phase = 'previewing'; preview = null
    checkOutside(src.trim())
    try {
      preview = await api.offloadPreview({
        src: src.trim(), organize: organize.trim() || null, include_heic: includeHeic,
      })
      phase = 'preview'
    } catch (e) {
      err = apiErrorText(e)
      phase = 'idle'
    }
  }

  async function doRun() {
    if (phase === 'running') return
    const missing = blockers({ needDst: true, needPreview: true })
    if (missing.length) { pushToast($t('無法開始複製，尚缺：{list}', { list: missing.join($t('、')) }), 'error'); return }
    err = ''; phase = 'running'; stopped = false
    curDst = ''; pTotal = 0; pDone = 0; pFailed = 0; pConflicts = 0; recent = []; summary = null; doneCode = null; conflictToasted = false
    stage = ''; stageFiles = 0
    card = ''; renameRows = []; renameOpen = false; renameBusy = ''; doneEvent = null
    runSrc = src.trim(); runHeic = includeHeic
    if (!outsideBySrc[runSrc]) checkOutside(runSrc)
    runOutside = outsideBySrc[runSrc]
    abortCtl = new AbortController()
    try {
      const res = await api.offloadRun({
        src: src.trim(), dst: liveDsts,
        organize: organize.trim() || null, include_heic: includeHeic,
      }, { signal: abortCtl.signal })
      const reader = res.body.getReader()
      const dec = new TextDecoder()
      let buf = ''
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        buf += dec.decode(value, { stream: true })
        let nl
        while ((nl = buf.indexOf('\n')) >= 0) {
          const line = buf.slice(0, nl).trim(); buf = buf.slice(nl + 1)
          if (!line) continue
          let ev; try { ev = JSON.parse(line) } catch { continue }
          if (ev.type === 'dst_start') {
            // stage/stageFiles belong to the destination that just ENDED. With
            // more than one --dst (card → two drives, the normal DIT setup) the
            // last event of drive 1 is phase:mhl_verify, so leaving it set makes
            // drive 2's copy render as "Verifying MHL manifest" until drive 2
            // emits a phase of its own — a stuck label over live file progress.
            curDst = ev.dst; pTotal = ev.total; pDone = 0; pFailed = 0; pConflicts = 0
            stage = ''; stageFiles = 0
          } else if (ev.type === 'file') {
            pDone++
            if (ev.status === 'failed') pFailed++
            else if (ev.status === 'needs_rename') pConflicts++ // nothing failed: it waits for a name
            recent = [{ name: ev.name, status: ev.status, reason: ev.reason, mibs: ev.copy_mib_s ?? null }, ...recent].slice(0, 8)
            // reason:'conflict' = a DIFFERENT file with this name is already on the
            // backup drive (e.g. a second card's C0001). It was NOT overwritten.
            // One toast per run, not per file: a wrong destination can collide
            // on hundreds of names (#497 review N1). Count shows in the summary.
            if (ev.reason === 'conflict' && !conflictToasted) {
              conflictToasted = true
              pushToast($t('目的地已有同名但內容不同的檔案（{name} 等），未覆寫。請在過卡結束後重新命名。', { name: ev.name }), 'error')
            }
          } else if (ev.type === 'phase') {
            // mhl_failed is terminal for this destination: keep the row's own
            // error visible rather than showing a hashing pass that already died.
            stage = ev.phase; stageFiles = ev.files || 0
            if (ev.phase === 'mhl_failed') pushToast($t('MHL 處理失敗 · {dst}：{error}', { dst: ev.dst, error: ev.error || '' }), 'error')
          } else if (ev.type === 'done') {
            stage = ''
            doneCode = ev.code
            summary = ev.summary || {}
            card = cardStatus(ev); doneEvent = ev
            renameRows = conflictsFromDone(ev)
            // Open the dialog ourselves — an EXISTS tag in the list is too easy
            // to read past, and the card is NOT fully backed up until this is done.
            renameOpen = shouldOpenRenameDialog(ev)
            phase = 'done'
          }
        }
      }
      if (phase !== 'done') {
        // The stream ended without a `done` event — say so, or "failed" has no reason.
        phase = 'done'; doneCode = doneCode ?? 1; card = card || 'failed'
        err = $t('連線中斷，未收到本次過卡的結果。請重新預覽後再執行一次。')
      }
    } catch (e) {
      if (stopped || e.name === 'AbortError') {
        // User stopped it (or navigated away): the copy is resumable, so this is
        // not a failure — verified files are kept and re-Run continues from here.
        phase = 'done'; doneCode = doneCode ?? 130; err = ''
      } else if (!summary) { // with the `done` event in hand the result is known; a broken tail changes nothing
        // a refusal carries the server's own words; anything else is the connection
        err = e?.status ? apiErrorText(e)
          : `${$t('連線中斷，未收到本次過卡的結果。請重新預覽後再執行一次。')} (${e?.message || e})`
        phase = 'done'; doneCode = doneCode ?? 1; card = 'failed'
      }
    } finally {
      abortCtl = null
      stage = '' // no manifest pass is running any more, however the run ended
    }
  }

  async function resolveRow(row, action) {
    renameBusy = `${row.dst}\u0000${row.rel}`
    try {
      const res = await api.offloadResolve({
        src: runSrc, dst: row.dst, rel: row.rel, action, include_heic: runHeic,
        ...(action === 'rename' ? { new_name: row.name } : { confirm: true }),
      })
      const next = applyResolveResult(renameRows, row, res)
      renameRows = next.rows
      card = next.status
      if (next.summary && Object.keys(next.summary).length) summary = next.summary
      doneCode = card === 'done' ? 0 : (doneCode || 3)
      if (card === 'done') { pushToast($t('同名衝突都已處理，驗證通過'), 'ok'); renameOpen = false }
    } catch (e) {
      const msg = apiErrorText(e)
      renameRows = renameRows.map((r) => (r.dst === row.dst && r.rel === row.rel ? { ...r, state: 'error', error: msg } : r))
    } finally {
      renameBusy = ''
    }
  }

  // R5-17 (#45): stop a running offload. Aborting the fetch drops the HTTP
  // connection, which trips the server's terminate-on-disconnect; the per-source
  // state file is preserved so a later Run resumes from the last verified file.
  // The confirm is the app's ConfirmDialog now (was the browser's native
  // confirm()); answering no still leaves the transfer running.
  let stopAsk = false
  function stopRun() {
    if (phase !== 'running' || !abortCtl) return
    stopAsk = true
  }
  function doStop() {
    stopAsk = false
    if (phase !== 'running' || !abortCtl) return
    stopped = true
    abortCtl.abort()
  }

  // Navigating away mid-copy must also stop the server-side copy, not orphan it.
  onDestroy(() => { if (abortCtl) abortCtl.abort() })

  // The header button has read "ESC · CANCEL" since this screen shipped, but the
  // key itself was never wired — the label advertised a shortcut that did not
  // exist. It now does the same thing the button does.
  //
  // Note this deliberately does NOT skip when focus is in an input, the way
  // Inspector's onKey does. That guard is there because its shortcuts are
  // printable letters; Escape is not, and closing a dialog from inside its own
  // text field is exactly what the key is for.
  //
  // The one divergence from the button: while a copy is running, Escape asks
  // first, reusing Stop's confirm. Clicking the button has to be aimed at;
  // a key does not, and this dialog is the one place in the app where a stray
  // keystroke can interrupt a 30-minute card copy. Answering no leaves the
  // transfer running rather than closing the screen.
  // One function behind both the key and the button that is named after it.
  // They were briefly allowed to diverge — the key confirmed before stopping a
  // running copy while the button still navigated away silently — which is worse
  // than either behaviour alone: a control labelled ESC has to do what ESC does.
  function escAction() {
    if (phase === 'running') { stopRun(); return }
    push('/')
  }
  function onKey(e) {
    if (e.key !== 'Escape') return
    // While the stop confirm is open, Esc is its Cancel. defaultPrevented covers
    // the case where the dialog's window listener ran first and already closed it.
    if (stopAsk || e.defaultPrevented) return
    if (e.metaKey || e.ctrlKey || e.altKey) return
    e.preventDefault()
    escAction()
  }

  // 2-phase handoff — ingest the first destination we just offloaded.
  function ingestNext() {
    const target = (summary && Object.keys(summary)[0]) || liveDsts[0]
    if (target) push(`/ingest-setup?src=${encodeURIComponent(target)}`)
  }
</script>

<svelte:window on:keydown={onKey} />

<ConfirmDialog open={stopAsk} title={$t('要停止過卡嗎？')}
  message={$t('已複製並驗證的檔案會保留，之後可繼續過卡；正在複製的檔案須重新複製。')} confirmLabel={$t('停止')} cancelLabel={$t('繼續複製')}
  on:cancel={() => (stopAsk = false)} on:confirm={doStop} />

<div class="artboard" data-theme={$resolvedTheme}>
  <!-- logo goes through escAction: mid-copy it asks before leaving (navigating
       away aborts the copy). The dialog's own ESC · CANCEL is the back control. -->
  <PageBar title={$t('過卡')} onHome={escAction} back={false} />

  <div class="dialog">
    <div class="dhead">
      <Eyebrow>{$t('記憶卡 → 備份')}</Eyebrow>
      <div class="ak-display title">{preview ? $t('過卡 · {n} 個檔案', { n: preview.count }) : $t('過卡')}</div>
      <button class="esc" on:click={escAction}>ESC · {phase === 'running' ? $t('停止複製') : $t('取消')}</button>
    </div>

    <div class="body">
      <!-- LEFT — config -->
      <div class="col">
        <div class="field">
          <Eyebrow>{$t('來源 · 記憶卡或資料夾')}</Eyebrow>
          <div class="srcrow">
            <input class="ak-input" placeholder={$t('/Volumes/CARD  或  ~/footage')} bind:value={src} spellcheck="false" on:keydown={(e) => e.key === 'Enter' && doPreview()} on:change={() => checkOutside(src.trim())} />
            {#if canBrowse}
              <button class="seg" on:click={browseSrc} disabled={phase === 'running'} title={$t('選擇資料夾')} aria-label={$t('選擇資料夾')}>⋯</button>
            {/if}
            <button class="ak-btn" on:click={doPreview} disabled={phase === 'previewing' || phase === 'running'}>{phase === 'previewing' ? $t('讀取中…') : $t('預覽')}</button>
          </div>
          {#if outside && (outside.items.length || !outside.checked)}
            <OffloadOutside {outside} busy={phase === 'previewing' || phase === 'running'} on:whole={useWholeCard} />
          {:else if outside?.checking && phase !== 'idle' && phase !== 'previewing'}
            <Mono dim style="font-size:10px;">{$t('正在檢查卡上的其他檔案…')}</Mono>
          {/if}
        </div>

        <div class="field">
          <Eyebrow>{$t('整理規則（留空則沿用原本的資料夾結構）')}</Eyebrow>
          <input class="ak-input" placeholder="{'{date}/{camera}/{reel}'}" bind:value={organize} spellcheck="false" disabled={phase === 'running'} />
          <Mono dim style="font-size:9.5px;">{$t('可用欄位')} · {'{date} {camera} {reel} {stem} {ext}'}</Mono>
        </div>

        <div class="field">
          <Eyebrow>{$t('備份目的地（可同時寫入多個磁碟）')}</Eyebrow>
          {#each dsts as d, i}
            <div class="dstrow">
              <input class="ak-input" placeholder={`/Volumes/Backup${i + 1}`} bind:value={dsts[i]} spellcheck="false" disabled={phase === 'running'} />
              {#if canBrowse}
                <button class="seg" on:click={() => browseDst(i)} disabled={phase === 'running'} title={$t('選擇資料夾')} aria-label={$t('選擇資料夾')}>⋯</button>
              {/if}
              {#if i === dsts.length - 1}
                <button class="seg" on:click={addDst} disabled={phase === 'running'} title={$t('新增備份目的地')} aria-label={$t('新增備份目的地')}>+</button>
              {:else}
                <button class="seg" on:click={() => removeDst(i)} disabled={phase === 'running'} title={$t('移除此目的地')} aria-label={$t('移除此目的地')}>−</button>
              {/if}
            </div>
          {/each}
        </div>

        <div class="field">
          <Eyebrow>{$t('選項')}</Eyebrow>
          <div class="optrow">
            <button class="seg" class:on={includeHeic} aria-pressed={includeHeic} on:click={() => includeHeic = !includeHeic} disabled={phase === 'running'}>{includeHeic ? $t('開') : $t('關')}</button>
            <div class="optlabel"><span>{$t('包含 .heic')}</span><Mono dim style="font-size:10px;">{includeHeic ? $t('一併複製 .heic 相片') : $t('卡上若有 .heic 檔案，將不會複製，此記憶卡也不會標示為完整備份')}</Mono></div>
          </div>
        </div>
      </div>

      <!-- RIGHT — preview / progress / result -->
      <div class="col out">
        {#if phase === 'idle' || phase === 'previewing'}
          <Eyebrow>{$t('預覽')}</Eyebrow>
          <div class="empty"><Mono dim>{phase === 'previewing' ? $t('讀取中…') : $t('填寫來源後按「預覽」（僅讀取，不複製）')}</Mono></div>
        {:else if phase === 'preview'}
          <Eyebrow>{$t('整理結果')} · {preview.organize || $t('沿用原本的資料夾結構')}</Eyebrow>
          <Mono dim style="font-size:10px;">{base(preview.src)} · {$t('{n} 個檔案', { n: preview.count })}{preview.files.length < preview.count ? ' · ' + $t('顯示前 {n} 個', { n: preview.files.length }) : ''}</Mono>
          <div class="rowsbox">
            {#each preview.files as f}
              <div class="prow">
                <Mono style="font-size:10.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{base(f.source)}</Mono>
                <span class="arr">→</span>
                <Mono dim style="font-size:10.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{f.rel}</Mono>
                <Mono dim style="font-size:10px;">{f.size_mb ?? '—'}</Mono>
              </div>
            {/each}
          </div>
        {:else}
          <!-- running / done -->
          <Eyebrow>{phase === 'running' ? $t('複製中 · 驗證與 MHL') : (stopped ? $t('過卡已停止') : (card === 'incomplete' ? $t('過卡不完整') : anyFailed ? $t('過卡失敗') : $t('過卡完成')))}</Eyebrow>
          {#if notIncluded}<div class="notincluded" role="status">{notIncluded}</div>{/if}
          {#if curDst}<Mono dim style="font-size:10px;">→ {curDst}</Mono>{/if}
          <div class="bar"><div class="barfill" class:fail={anyFailed} style="width:{phase === 'done' && summary ? 100 : pct}%;"></div></div>
          <Mono dim style="font-size:10.5px;">{$t('{n} 個檔案', { n: pTotal ? `${pDone}/${pTotal}` : pDone })}{pFailed ? ' · ' + $t('{n} 個失敗', { n: pFailed }) : ''}{pConflicts ? ' · ' + $t('{n} 個同名衝突', { n: pConflicts }) : ''}</Mono>
          {#if stage === 'mhl_write' || stage === 'mhl_verify'}
            <div class="stagerow">
              <span class="spin"></span>
              <Mono style="font-size:10.5px;">
                {stage === 'mhl_write' ? $t('正在寫入 MHL 清單') : $t('正在驗證 MHL 清單')}
                — {$t('將重新讀取目的地資料夾中的所有檔案，包括這次複製的 {n} 個檔案與先前的備份。此步驟不會顯示各檔案的進度，時間可能比複製還長。', { n: stageFiles })}
              </Mono>
            </div>
          {/if}

          <div class="rowsbox">
            {#each recent as r}
              <div class="prow file" class:fail={r.status === 'failed' || r.status === 'needs_rename'}>
                <Mono style="font-size:10.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;min-width:0;">{r.name}</Mono>
                {#if r.mibs != null}<Mono dim style="font-size:10px;margin-left:auto;padding-right:8px;" title={$t('此檔案的複製速度（不含複製後重新讀取驗證的時間）')}>{r.mibs} MiB/s</Mono>{/if}
                <span class="st {r.status === 'needs_rename' ? 'failed' : r.status}" title={r.status === 'skipped' ? $t('此檔案先前已複製並驗證，本次不需要重新複製') : undefined}>{r.reason === 'conflict' ? $t('同名衝突') : r.status === 'failed' ? $t('失敗') : r.status === 'skipped' ? $t('先前已備份') : $t('已驗證')}</span>
              </div>
            {/each}
          </div>

          {#if phase === 'done' && summary}
            <div class="summary">
              {#each Object.entries(summary) as [dst, s]}
                <div class="srow" class:fail={s.failed_files > 0}>
                  <Mono style="font-size:10.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{base(dst)}</Mono>
                  <Mono dim style="font-size:10px;">{$t('{n} 個已驗證', { n: s.verified_files })}{s.failed_files ? ' · ' + $t('{n} 個失敗', { n: s.failed_files }) : ''}{s.conflict_files?.length ? ' · ' + $t('{n} 個檔案與既有備份同名但內容不同（未覆寫）', { n: s.conflict_files.length }) : ''}{s.mhl_path ? ' · MHL' : ''}{s.error ? ' · ' + $t('MHL 處理失敗：{error}', { error: s.error }) : ''}</Mono>
                </div>
              {/each}
            </div>
          {/if}
        {/if}

        {#if leftRows.length && (phase === 'preview' || phase === 'done')}
          <div class="summary">
            <Eyebrow>{phase === 'preview' ? $t('會留在卡上的檔案') : $t('未複製的檔案')}</Eyebrow>
            {#each leftRows as r}
              <div class="srow" class:fail={r.blocks} title={r.examples.join('\n')}>
                <Mono style="font-size:10.5px;">{r.label}</Mono>
                <Mono dim style="font-size:10px;">{r.count}</Mono>
              </div>
              {#if r.blocks}<Mono dim style="font-size:9.5px;overflow-wrap:anywhere;">{r.examples.join(' · ')}{r.count > r.examples.length ? ' …' : ''}</Mono>{/if}
            {/each}
          </div>
        {/if}

        <div class="noticebox">
          <Mono dim style="font-size:10px;">◇ {$t('複製並以 xxh3 驗證，同時產生 ascMHL 清單。不會刪除來源記憶卡上的檔案。')}</Mono>
        </div>
      </div>
    </div>

    <div class="footer">
      {#if err}<Mono style="font-size:11px;" class="errtext">{phase === 'done' ? `${statusLine('failed')} · ${err}` : err}</Mono>
      {:else if phase === 'done' && stopped}<Mono style="font-size:11px;">{$t('■ 已停止 · 已驗證的檔案會保留，可繼續過卡')}</Mono>
      {:else if phase === 'done' && card && card !== 'done'}<Mono style="font-size:11px;" class="errtext">{statusLine(card, renamePending, leftOnCard)}</Mono>
      {:else if phase === 'done'}<Mono style="font-size:11px;" class={anyFailed ? 'errtext' : ''}>{statusLine(anyFailed ? 'failed' : 'done')}</Mono>{/if}
      <div class="grow"></div>
      {#if phase === 'done' && renamePending}
        <button class="ak-btn" on:click={() => (renameOpen = true)}>{$t('處理同名衝突（{n}）', { n: renamePending })}</button>
      {/if}
      {#if phase === 'done' && !stopped && (!anyFailed || (card === 'incomplete' && drivesComplete(summary)))}
        <button class="ak-btn" on:click={ingestNext}>{$t('接著匯入 →')}</button>
      {/if}
      {#if phase === 'running'}
        <button class="ak-btn stopbtn" on:click={stopRun}>{$t('停止')}</button>
      {:else}
        <button class="ak-btn" on:click={() => push('/')}>{phase !== 'done' ? $t('取消') : anyFailed || stopped ? $t('回到素材庫') : $t('完成')}</button>
      {/if}
      <!-- Disabled only while a copy is actually in flight. Every other refusal
           is a toast naming what is missing, so the button is never mutely dead. -->
      <button class="ak-btn ak-btn--primary" on:click={doRun} disabled={phase === 'running'}
              title={$t('開始複製至所有目的地')}>{phase === 'running' ? $t('複製中…') : (stopped && phase === 'done' ? $t('繼續過卡 →') : $t('開始過卡 →'))}</button>
    </div>
  </div>
</div>

<OffloadRenameDialog
  open={renameOpen}
  bind:rows={renameRows}
  busyKey={renameBusy}
  on:rename={(e) => resolveRow(e.detail.row, 'rename')}
  on:skip={(e) => resolveRow(e.detail.row, 'skip')}
  on:close={() => (renameOpen = false)}
/>

<style>
  /* error red — the LOCKED exception to the B&W palette, failures only */
  .artboard { width: 100%; max-width: 1920px; height: var(--win-h); background: var(--bg); color: var(--ink); display: grid; grid-template-rows: 52px 1fr; overflow: hidden; margin: 0 auto; }
  .grow { flex: 1; }

  /* Fit the window (was a fixed 1080 × 820: at 900px wide the Start button was off-screen). */
  .dialog { margin: 40px auto; width: min(1080px, calc(var(--win-w) - 32px)); border: 1px solid var(--rule-hi); background: var(--surface); display: grid; grid-template-rows: auto 1fr auto; min-height: 0; max-height: calc(var(--win-h) - 132px); }
  .dhead { display: flex; align-items: baseline; gap: 20px; padding: 22px 28px; border-bottom: 1px solid var(--rule); }
  .title { font-size: 28px; letter-spacing: -0.03em; line-height: 1; }
  .esc { margin-left: auto; font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--quiet); background: none; border: none; cursor: pointer; min-height: 24px; }
  .esc:hover { color: var(--ink); }

  .body { display: grid; grid-template-columns: 1fr 360px; min-height: 0; overflow: hidden; }
  .col { padding: 24px 28px; display: flex; flex-direction: column; gap: 22px; overflow: auto; }
  .out { border-left: 1px solid var(--rule); gap: 10px; }

  .field { display: flex; flex-direction: column; gap: 8px; }
  .srcrow { display: flex; gap: 10px; align-items: flex-end; }
  .dstrow { display: flex; gap: 8px; align-items: center; }

  .optrow { display: flex; align-items: center; gap: 14px; }
  .optlabel { display: flex; flex-direction: column; gap: 1px; font-size: 12px; }
  .seg { font-family: var(--ak-mono); font-size: 11px; letter-spacing: 0.08em; width: 46px; flex: 0 0 46px; padding: 6px 0; border: 1px solid var(--rule-hi); background: transparent; color: var(--quiet); cursor: pointer; text-align: center; }
  .seg.on { background: var(--invert); color: var(--invert-ink); border-color: var(--invert); font-weight: 700; }
  .seg:disabled { opacity: 0.4; cursor: not-allowed; }

  .empty { padding: 24px 0; }
  .stagerow { display: flex; align-items: center; gap: 6px; margin-top: 6px; }
  .spin { width: 8px; height: 8px; border-radius: 50%; background: currentColor;
          opacity: .35; animation: pulse 1.2s ease-in-out infinite; flex: none; }
  @keyframes pulse { 0%, 100% { opacity: .2 } 50% { opacity: .8 } }
  /* never less than two rows: on the smallest window the column scrolls, a failed file stays in sight */
  .rowsbox { flex: 1 0 52px; overflow: auto; border-top: 1px solid var(--rule); margin-top: 2px; }
  .prow { display: grid; grid-template-columns: 1fr auto 1.1fr auto; gap: 8px; align-items: baseline; padding: 4px 0; border-bottom: 1px solid var(--surface-2); }
  .prow.file { display: flex; align-items: baseline; gap: 8px; }
  .arr { color: var(--quiet); font-family: var(--ak-mono); font-size: 10px; }
  .st { font-family: var(--ak-mono); font-size: 9.5px; letter-spacing: 0.06em; padding: 1px 6px; border: 1px solid var(--rule); color: var(--quiet); text-transform: uppercase; white-space: nowrap; flex: none; }
  .st.verified { color: var(--ink); border-color: var(--ink); }
  .st.skipped { color: var(--quiet); border-style: dashed; }
  .st.failed { color: var(--danger); border-color: var(--danger); font-weight: 700; }
  .prow.fail :global(*) { color: var(--danger); }

  .bar { flex: none; height: 6px; background: var(--surface-2); position: relative; margin-top: 4px; }
  .barfill { position: absolute; left: 0; top: 0; bottom: 0; background: var(--cyan); transition: width 0.2s; }
  .barfill.fail { background: var(--danger); }

  .summary { border-top: 1px solid var(--rule); padding-top: 8px; display: flex; flex-direction: column; gap: 4px; }
  .srow { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; }
  .srow.fail :global(*) { color: var(--danger); }
  .notincluded { border: 1px solid var(--ink); padding: 8px 10px; font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; }
  .noticebox { margin-top: auto; border: 1px dashed var(--rule-hi); padding: 10px 12px; line-height: 1.5; }

  .footer { display: flex; align-items: center; gap: 12px; padding: 16px 28px; border-top: 1px solid var(--rule); }
  .footer :global(.errtext) { color: var(--danger); }
  /* stop interrupts — ink outline, not cyan (cyan = progress, which the bar already shows) */
  .stopbtn { border-color: var(--ink); color: var(--ink); }
</style>
