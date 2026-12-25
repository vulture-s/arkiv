<!-- First-run setup wizard (roadmap 9.8a). Layout follows the C4 onboarding artboard
     in routes/Edge.svelte: a step rail on the left, one step's detail on the right.
     Three steps: ① this computer ② AI models ③ footage. Skippable at every point;
     Settings → System can open it again. -->
<script>
  import { onMount, onDestroy } from 'svelte'
  import { push } from 'svelte-spa-router'
  import ArkivLogo from '../lib/ArkivLogo.svelte'
  import PageBar from '../lib/PageBar.svelte'
  import Eyebrow from '../lib/Eyebrow.svelte'
  import Mono from '../lib/Mono.svelte'
  import * as api from '../lib/api.js'
  import { pushToast } from '../lib/toast.js'
  import { modelRows, blockers, pullLine } from '../lib/setupWizard.js'
  import { win } from '../lib/prefs.js'
  import { t, apiText } from '../lib/i18n.js'

  let setup = null
  let error = null
  let step = 1
  let pulling = false
  let timer = null

  async function refresh() {
    try {
      setup = await api.setupStatus()
      error = null
      pulling = !!setup.pull?.running
    } catch (e) {
      error = e?.message || String(e)
    }
  }

  async function poll() {
    try {
      const p = await api.setupPullStatus()
      setup = { ...setup, pull: p }
      if (!p.running) {
        clearInterval(timer)
        timer = null
        pulling = false
        await refresh()
        if (p.message && p.message !== 'done') pushToast(apiText(p), 'error')
      }
    } catch { /* keep polling; a blip must not freeze the bar */ }
  }

  async function startPull() {
    try {
      const r = await api.setupPull({})
      if (!r.queued) return pushToast(apiText(r) || $t('所有模型均已就緒'))
      pulling = true
      timer = setInterval(poll, 1500)
      poll()
    } catch (e) {
      pushToast(e?.message || String(e), 'error')
    }
  }

  async function finish(skipped) {
    try {
      await api.setupComplete({ skipped })
    } catch (e) {
      return pushToast(e?.message || String(e), 'error')
    }
    push(skipped ? '/' : '/ingest-setup')
  }

  onMount(async () => {
    await refresh()
    if (pulling) timer = setInterval(poll, 1500)
  })
  onDestroy(() => timer && clearInterval(timer))

  $: hw = setup?.hardware
  $: rows = modelRows(setup)
  $: missing = rows.filter((r) => !r.present)
  $: problems = blockers(setup)
  $: pullItems = setup?.pull?.items || []
  $: itemFor = (name) => pullItems.find((i) => i.name === name)
  $: steps = [
    { n: 1, title: $t('檢查此電腦'), sub: $t('硬體、轉錄裝置、ffmpeg') },
    { n: 2, title: $t('下載 AI 模型'), sub: missing.length ? $t('尚缺 {n} 個', { n: missing.length }) : $t('均已就緒') },
    { n: 3, title: $t('加入素材'), sub: $t('選擇資料夾並開始匯入') },
  ].map((s) => ({ ...s, status: s.n < step ? 'done' : s.n === step ? 'active' : 'pending' }))
</script>

<div class="wiz" class:narrow={$win.w <= 900}>
  <PageBar title={$t('首次設定')} home={false} back={false}>
    <button class="ak-btn" on:click={() => finish(true)}>{$t('略過設定，直接開始')}</button>
  </PageBar>

  <div class="body">
    <div class="stepper">
      <Eyebrow style="margin-bottom:28px;">{$t('首次設定 · {n}/3', { n: step })}</Eyebrow>
      <div class="steps">
        {#each steps as s}
          <button class="step" aria-current={s.status === 'active' ? 'step' : undefined} on:click={() => (step = s.n)}>
            <span class="stepn" class:active={s.status === 'active'} class:done={s.status === 'done'}>{s.status === 'done' ? '✓' : s.n}</span>
            <span class="stepbody">
              <span class="ak-display steptitle" class:dim={s.status === 'pending'}>{s.title}</span>
              <Mono dim style="font-size:11px;margin-top:4px;display:block;">{s.sub}</Mono>
            </span>
          </button>
        {/each}
      </div>
      <div class="grow"></div>
      <div class="stepnote"><Mono dim style="font-size:10.5px;line-height:1.6;">{$t('所有處理均在此電腦上執行。arkiv 僅下載模型，不會上傳素材。')}</Mono></div>
    </div>

    <div class="detail">
      {#if error}
        <Mono>{$t('無法讀取設定狀態：{error}', { error })}</Mono>
        <button class="ak-btn" style="margin-top:12px;" on:click={refresh}>{$t('重試')}</button>
      {:else if !setup}
        <Mono dim>{$t('檢查中…')}</Mono>
      {:else if step === 1}
        <Eyebrow style="margin-bottom:10px;">{$t('步驟 {n}/3', { n: 1 })} · {$t('此電腦')}</Eyebrow>
        <div class="ak-display big">{$t('檢查此電腦的')}<br />{$t('硬體。')}</div>
        <div class="grid2">
          <Mono dim>{$t('系統')}</Mono><Mono>{hw.os} · {hw.arch}</Mono>
          <Mono dim>{$t('處理器')}</Mono><Mono>{hw.cpu} · {$t('{n} 核心', { n: hw.cores })}</Mono>
          <Mono dim>{$t('記憶體')}</Mono><Mono>{hw.ram_gb != null ? `${hw.ram_gb} GB` : $t('未知')}</Mono>
          <Mono dim>{$t('顯示卡')}</Mono><Mono>{hw.gpu ? `${apiText(hw.gpu, 'name')}${hw.gpu.vram_gb && !hw.apple_silicon ? ` · ${hw.gpu.vram_gb} GB` : ''}` : $t('未偵測到 NVIDIA 顯示卡')}</Mono>
          <Mono dim>{$t('轉錄裝置')}</Mono><Mono>{setup.transcribe.label}{setup.transcribe.note ? ` — ${apiText(setup.transcribe, 'note')}` : ''}</Mono>
          <Mono dim>ffmpeg</Mono><Mono>{setup.ffmpeg ? $t('已安裝') : $t('無')}</Mono>
        </div>
        {#if problems.length}
          <div class="warn">
            {#each problems as p}<Mono style="display:block;">◇ {p}</Mono>{/each}
            <button class="ak-btn" style="margin-top:10px;" on:click={refresh}>{$t('已處理，重新檢查')}</button>
          </div>
        {/if}
        <div class="grow"></div>
        <div class="nav"><button class="ak-btn ak-btn--primary" on:click={() => (step = 2)}>{$t('下一步：AI 模型')}</button></div>
      {:else if step === 2}
        <Eyebrow style="margin-bottom:10px;">{$t('步驟 {n}/3', { n: 2 })} · {$t('AI 模型')}</Eyebrow>
        <div class="ak-display big">{$t('在本機執行的')}<br />{$t('模型。')}</div>
        {#if !setup.ollama.running}
          <div class="warn">
            <Mono style="display:block;">◇ {$t('Ollama 未執行。畫面描述、語意搜尋與對話功能均需要 Ollama：請至 ollama.com 下載並安裝，開啟後按「重新檢查」。')}</Mono>
            <Mono dim style="display:block;margin-top:4px;">{$t('未安裝 Ollama 時仍可匯入與轉錄，但無法使用上述三項功能，逐字稿也不會經過 AI 潤稿。')}</Mono>
            <button class="ak-btn" style="margin-top:10px;" on:click={refresh}>{$t('重新檢查')}</button>
          </div>
        {/if}
        <div class="models">
          {#each rows as r (r.key)}
            <div class="model">
              <Eyebrow>{r.label}</Eyebrow>
              <div class="mname">{r.name}</div>
              <Mono dim style="font-size:11px;">
                {#if r.present}{$t('已下載')}{:else if itemFor(r.name)}{pullLine(itemFor(r.name))}{:else}{$t('未下載')} · {r.size}{/if}
              </Mono>
            </div>
          {/each}
        </div>
        <div class="dlbox">
          {#if missing.length}
            <Mono>{$t('尚缺 {n} 個模型，請先下載。匯入時僅會自動下載 Whisper 語音模型。', { n: missing.length })}</Mono>
            <div class="grow"></div>
            <button class="ak-btn ak-btn--primary" disabled={pulling} on:click={startPull}>{pulling ? $t('下載中…') : $t('立即下載')}</button>
            <button class="ak-btn" on:click={() => (step = 3)}>{$t('稍後下載')}</button>
          {:else}
            <Mono>{$t('所有模型均已就緒。')}</Mono>
            <div class="grow"></div>
            <button class="ak-btn ak-btn--primary" on:click={() => (step = 3)}>{$t('下一步：加入素材')}</button>
          {/if}
        </div>
        <div class="grow"></div>
        <Mono dim style="font-size:10.5px;margin-top:16px;">{$t('如需更換畫面描述模型，請至「設定 → 畫面描述」。關閉此頁後，下載仍會在背景繼續。')}</Mono>
      {:else}
        <Eyebrow style="margin-bottom:10px;">{$t('步驟 {n}/3', { n: 3 })} · {$t('加入素材')}</Eyebrow>
        <div class="ak-display big">{$t('選擇素材的')}<br />{$t('存放位置。')}</div>
        <Mono dim style="font-size:13px;margin-top:14px;line-height:1.65;max-width:640px;display:block;">
          {$t('arkiv 不會移動或複製素材檔案，僅在原位置建立索引。若資料夾位於 NAS，請先於 Finder 連線（Mac），或對應為網路磁碟機（Windows），再於匯入畫面選擇。')}
        </Mono>
        <div class="grow"></div>
        <div class="nav">
          <button class="ak-btn" on:click={() => finish(true)}>{$t('先以範例影片試用')}</button>
          <button class="ak-btn ak-btn--primary" on:click={() => finish(false)}>{$t('前往匯入')}</button>
        </div>
      {/if}
    </div>
  </div>
</div>

<style>
  .wiz { height: var(--win-h); display: grid; grid-template-rows: 52px 1fr; background: var(--bg); color: var(--ink); }
  .grow { flex: 1; }
  .body { display: grid; grid-template-columns: 320px 1fr; min-height: 0; }
  .stepper { border-right: 1px solid var(--rule); padding: 40px 32px; display: flex; flex-direction: column; }
  .steps { display: flex; flex-direction: column; gap: 22px; }
  .step { display: grid; grid-template-columns: 32px 1fr; gap: 14px; align-items: baseline; cursor: pointer;
    /* a <button> now (keyboard-reachable): strip the UA button look */
    background: none; border: none; padding: 0; margin: 0; font: inherit; color: inherit; text-align: left; width: 100%; }
  .stepbody { display: block; }
  .stepbody .steptitle { display: block; }
  .stepn { font-family: var(--ak-mono); font-size: 11px; width: 24px; height: 24px; color: var(--quiet); border: 1px solid var(--rule); display: inline-flex; align-items: center; justify-content: center; }
  .stepn.done { color: var(--ink); border-color: var(--ink); }
  .stepn.active { background: var(--invert); color: var(--invert-ink); border: none; font-weight: 700; }
  .steptitle { font-size: 18px; letter-spacing: -0.02em; line-height: 1.1; }
  .steptitle.dim { color: var(--quiet); }
  .stepnote { padding-top: 24px; border-top: 1px solid var(--rule); }
  .detail { padding: 40px 60px 30px; overflow: auto; display: flex; flex-direction: column; }
  .big { font-size: 56px; letter-spacing: -0.04em; line-height: 0.95; }
  .grid2 { margin-top: 32px; display: grid; grid-template-columns: 110px 1fr; row-gap: 10px; column-gap: 16px; font-size: 13px; max-width: 760px; }
  .warn { margin-top: 24px; padding: 14px 18px; border: 1px dashed var(--rule-hi); max-width: 760px; }
  .models { margin-top: 28px; display: grid; grid-template-columns: 1fr 1fr; gap: 18px; max-width: 900px; }
  .model { padding: 16px 18px; border: 1px solid var(--rule-hi); background: var(--surface); display: flex; flex-direction: column; gap: 8px; }
  .mname { font-family: var(--ak-mono); font-size: 15px; font-weight: 600; }
  .dlbox { margin-top: 24px; padding: 14px 18px; border: 1px dashed var(--rule-hi); display: flex; align-items: center; gap: 14px; max-width: 900px; }
  .nav { display: flex; gap: 12px; justify-content: flex-end; margin-top: 24px; }
  /* a class and not @media, which ignores the interface zoom */
  .narrow .body { grid-template-columns: 1fr; }
  .narrow .stepper { display: none; }
  .narrow .detail { padding: 24px 16px; }
  .narrow .big { font-size: 40px; }
  .narrow .models { grid-template-columns: 1fr; }
</style>
