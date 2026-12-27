<!-- E2 — chat wired to live /api/chat. Natural-language → 5-intent classifier
     → vector search → LLM response. When the assistant returns scene_ids
     (compilation intent), resolve them to media items and show thumbnails
     inline. Requires chat_write scope (token-free on loopback). -->
<script>
  import { onMount, onDestroy, tick } from 'svelte'
  import { push } from 'svelte-spa-router'
  import { VERSION } from '../lib/version.js'
  import * as api from '../lib/api.js'
  import ArkivLogo from '../lib/ArkivLogo.svelte'
  import PageBar from '../lib/PageBar.svelte'
  import Mono from '../lib/Mono.svelte'
  import Eyebrow from '../lib/Eyebrow.svelte'
  import { resolvedTheme } from '../lib/prefs.js'
  import { pushToast } from '../lib/toast.js'
  import { createExportGuard, downloadedMsg } from '../lib/exportFeedback.js'
  import { t } from '../lib/i18n.js'
  import Thumb from '../lib/Thumb.svelte'
  import { localTime } from '../lib/localTime.js'

  $: theme = $resolvedTheme
  // what the question was read as (chat.py KNOWN_INTENTS)
  $: intentLabel = {
    compilation: $t('尋找片段'), refinement: $t('縮小範圍'), similarity: $t('尋找相似'),
    analytics: $t('統計'), general: $t('一般問題'),
  }
  let messages = [] // {role:'user'|'assistant', text, intent?, scenes?:[{id,name,thumb}]}
  let input = ''
  let busy = false
  let abortController = null // in-flight chat request; Esc aborts it
  let convId = null
  let err = ''
  let mediaById = new Map() // id → {filename, thumb} for scene resolution
  let scroller
  let conversations = [] // [{id, title, updated_at, …}] — past chats (newest first)

  const fmtTime = (s) => localTime(s).slice(5, 16)
  const parseSceneIds = (json) => {
    if (!json) return []
    try { const v = JSON.parse(json); return Array.isArray(v) ? v : [] } catch { return [] }
  }

  // Non-fatal, but say so: an empty list on failure read as "no history".
  let convErr = false
  async function loadConversations() {
    try {
      const r = await api.listConversations()
      conversations = r.conversations || []
      convErr = false
    } catch (e) { convErr = true }
  }

  // Restore a past conversation: rebuild the thread from stored messages,
  // resolving each assistant turn's scene_ids back to thumbnails. Sets convId
  // so the next prompt continues this conversation.
  async function openConversation(id) {
    if (busy) return
    err = ''
    try {
      const r = await api.getChatHistory(id)
      convId = (r.conversation && r.conversation.id) || id
      const rebuilt = []
      for (const m of r.messages || []) {
        if (m.role === 'user') {
          rebuilt.push({ role: 'user', text: m.content })
        } else {
          const scenes = await resolveScenes(parseSceneIds(m.scene_ids_json))
          rebuilt.push({ role: 'assistant', text: m.content || '', intent: m.intent, scenes })
        }
      }
      messages = rebuilt
      scrollDown()
    } catch (e) {
      err = e.status === 404 ? $t('找不到此對話') : e.message
    }
  }

  function newChat() {
    if (busy) return
    convId = null
    messages = []
    err = ''
  }

  // Honest phrasing — chat finds candidate clips, it does NOT cut a final video.
  // Sample prompts come from this library's own top tags — the old fixed three
  // (生肉切割 / 店內空景 / 餐廳) only made sense for one restaurant library.
  // Generic prompts until /api/tags answers (or if it has nothing).
  let topTags = []
  async function loadTopTags() {
    try {
      const r = await api.getTags()
      const list = Array.isArray(r) ? r : (r.tags || [])
      topTags = list.slice().sort((a, b) => (b.count || 0) - (a.count || 0)).slice(0, 3).map((x) => x.name).filter(Boolean)
    } catch { topTags = [] }
  }
  $: suggestions = topTags.length
    ? topTags.map((name) => $t('尋找有「{tag}」的鏡頭', { tag: name }))
    : [$t('尋找室外的空景'), $t('有人說話的片段'), $t('最近匯入的素材有哪些')]
  const EXPORTS = ['edl', 'fcpxml', 'srt']
  // Authenticated download — a plain <a href> can't carry the Bearer token, so
  // exports would 401 on a tokened backend (Codex review P2 pattern).
  // One export in flight at a time (B11): exportBusy = `${id}:${fmt}` while running.
  let exportBusy = null
  const exportGuard = createExportGuard((b) => (exportBusy = b))
  function exportScene(sc, fmt) {
    const stem = (sc.name || `media_${sc.id}`).replace(/\.[^.]+$/, '')
    return exportGuard.run(`${sc.id}:${fmt}`, async () => {
      try {
        const r = await api.downloadFile(api.exportPath(sc.id, fmt), `${stem}.${fmt}`)
        pushToast(downloadedMsg(r.filename, r.size))
      } catch (e) {
        console.error('export failed', e)
        pushToast($t('{fmt} 匯出失敗：{error}', { fmt: fmt.toUpperCase(), error: e.message }), 'error')
      }
    })
  }

  // Prefetch the first page as a cheap cache; misses are resolved by id below
  // (so scene_ids outside the first page still get a thumbnail — Codex review P2).
  async function loadMediaIndex() {
    try {
      const m = await api.getMedia({ limit: 200 })
      mediaById = new Map(
        (m.items || []).map((it) => [
          String(it.id),
          { filename: it.filename || it.name, thumb: it.thumbnail_path ? api.thumbUrlFromPath(it.thumbnail_path) : it.thumb },
        ])
      )
    } catch (e) {
      /* non-fatal — resolveScenes will fetch by id */
    }
  }

  // Resolve each scene id: index hit first, else fetch /api/media/{id} detail.
  // Never permanently fails for ids outside the prefetched page.
  async function resolveScenes(ids) {
    return Promise.all(
      (ids || []).map(async (id) => {
        const key = String(id)
        let m = mediaById.get(key)
        if (!m) {
          try {
            const d = await api.getMediaDetail(id)
            m = {
              filename: d.filename || d.name,
              thumb: d.thumbnail_path ? api.thumbUrlFromPath(d.thumbnail_path) : d.thumb,
            }
            mediaById.set(key, m) // cache for next time
          } catch (e) {
            m = null
          }
        }
        return { id, name: m?.filename || `#${id}`, thumb: m?.thumb || null }
      })
    )
  }

  async function scrollDown() {
    await tick()
    if (scroller) scroller.scrollTop = scroller.scrollHeight
  }

  async function send(text) {
    const prompt = (text ?? input).trim()
    if (!prompt || busy) return
    err = ''
    input = ''
    messages = [...messages, { role: 'user', text: prompt }]
    busy = true
    scrollDown()
    const wasNew = convId == null
    abortController = new AbortController()
    try {
      const r = await api.chat(prompt, convId, { signal: abortController.signal })
      convId = r.conversation_id || convId
      // a brand-new conversation now exists server-side → refresh the sidebar
      if (wasNew) loadConversations()
      const scenes = await resolveScenes(r.scene_ids)
      messages = [
        ...messages,
        {
          role: 'assistant',
          text: r.assistant_text || '',
          intent: r.intent,
          scenes,
        },
      ]
    } catch (e) {
      if (e.name === 'AbortError') {
        messages = [...messages, { role: 'assistant', text: $t('（已中斷）'), error: true }]
      } else {
        err = e.status === 401 ? $t('從其他電腦使用對話功能，需要具備 chat_write 權限的 token；在此電腦上使用則不需要') : e.message
        messages = [...messages, { role: 'assistant', text: `⚠ ${err}`, error: true }]
      }
    } finally {
      busy = false
      abortController = null
      scrollDown()
    }
  }

  // Esc during a running request aborts it (the in-flight LLM generation).
  function abort() {
    if (abortController) abortController.abort()
  }

  function onKey(e) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      send()
    }
  }

  // Global Esc. Same rule the ingest and offload dialogs use: if something is
  // running, interrupt it; otherwise leave the screen. Previously Esc did the
  // first half only, so on an idle chat the key silently did nothing while the
  // same key closed every other screen.
  //
  // "Leave" here means this view's own exit — the "← 回到素材庫" link, i.e.
  // /main-live — not home, the way the dialogs' Esc matches their own
  // ESC · CANCEL button rather than a hardcoded destination.
  //
  // No confirm on the busy branch, unlike offload's: a chat turn is seconds and
  // is already abortable by a visible button, so asking would cost more than the
  // interruption does. Offload guards because a stray key there can drop a
  // 30-minute card copy.
  function onGlobalKey(e) {
    if (e.key !== 'Escape') return
    if (e.metaKey || e.ctrlKey || e.altKey) return
    e.preventDefault()
    if (busy) { abort(); return }
    push('/main-live')
  }

  onMount(() => {
    loadMediaIndex()
    loadConversations()
    loadTopTags()
    window.addEventListener('keydown', onGlobalKey)
  })
  onDestroy(() => window.removeEventListener('keydown', onGlobalKey))
</script>

<div class="artboard" data-theme={theme}>
  <PageBar title={$t('對話')} back={false}>
    <!-- Same affordance the ingest and offload dialogs use, so Esc looks the same
         everywhere it works. The label is dynamic because Esc genuinely does two
         different things here: a static "回到素材庫" would be a lie mid-answer,
         when the key aborts instead of navigating. -->
    <button class="esc" on:click={() => (busy ? abort() : push('/main-live'))}>ESC · {busy ? $t('中斷回覆') : $t('回到素材庫')}</button>
  </PageBar>

  <div class="body">
    <aside class="convs">
      <div class="convhead">
        <Eyebrow>{$t('對話紀錄')}</Eyebrow>
        <button class="ak-btn newchat" on:click={newChat} disabled={busy}>＋ {$t('新對話')}</button>
      </div>
      <div class="convlist">
        {#each conversations as c (c.id)}
          <button class="convitem" class:active={c.id === convId} on:click={() => openConversation(c.id)} disabled={busy}>
            <span class="convtitle">{c.title || $t('未命名對話')}</span>
            <Mono dim style="font-size:9px;letter-spacing:0.04em;">{fmtTime(c.updated_at)}</Mono>
          </button>
        {/each}
        {#if convErr}
          <button class="ak-btn" style="font-size:10.5px;margin:8px 2px;" on:click={loadConversations}>⚠ {$t('紀錄讀取失敗 · 重試')}</button>
        {:else if conversations.length === 0}
          <Mono dim style="font-size:10.5px;padding:8px 2px;display:block;">{$t('尚無紀錄')}</Mono>
        {/if}
      </div>
    </aside>

    <div class="chatmain">
    <div class="thread" bind:this={scroller} aria-live="polite">
      {#if messages.length === 0}
        <div class="empty">
          <Eyebrow>{$t('對話')}</Eyebrow>
          <div class="ak-display emptytitle">{$t('向素材庫提問')}</div>
          <Mono dim style="font-size:12px;line-height:1.6;max-width:440px;">
            {$t('以一句話提問，例如「找有人說話的片段」。arkiv 會判斷意圖、進行語意搜尋並回答；若有符合的素材，會一併列出。')}
          </Mono>
          <div class="suggest">
            {#each suggestions as s}
              <button class="ak-btn sg" on:click={() => send(s)}>{s}</button>
            {/each}
          </div>
        </div>
      {/if}

      {#each messages as m}
        <div class="msg {m.role}" class:error={m.error}>
          <Mono dim style="font-size:9.5px;letter-spacing:0.1em;text-transform:uppercase;">
            {m.role === 'user' ? $t('提問') : 'arkiv'}{#if m.intent}{' · '}{intentLabel[m.intent] || m.intent}{/if}
          </Mono>
          <div class="text">{m.text}</div>
          {#if m.scenes && m.scenes.length}
            <Mono dim style="font-size:9px;letter-spacing:0.1em;margin-top:4px;display:block;">{$t('候選素材 · {n} 段 · 可匯出 EDL、FCPXML、SRT 供 Resolve 使用', { n: m.scenes.length })}</Mono>
            <div class="scenes">
              {#each m.scenes as sc (sc.id)}
                <div class="scene">
                  <a class="scenelink" href={`#/main-live?ids=${m.scenes.map((s) => s.id).join(',')}&sel=${sc.id}`} title={$t('在素材庫開啟（僅列出這批素材）')}>
                    <div class="scenethumb">
                      {#if sc.thumb}<img src={sc.thumb} alt={sc.name} loading="lazy" />{:else}<Thumb seed={sc.id} kind="video" {theme} />{/if}
                    </div>
                    <Mono dim style="font-size:9.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;display:block;">{sc.name}</Mono>
                  </a>
                  <div class="exports">
                    {#each EXPORTS as fmt}
                      <button class="exp" on:click={() => exportScene(sc, fmt)}
                              disabled={!!exportBusy} aria-busy={exportBusy === `${sc.id}:${fmt}`}
                      >{fmt.toUpperCase()}{exportBusy === `${sc.id}:${fmt}` ? ' …' : ''}</button>
                    {/each}
                  </div>
                </div>
              {/each}
            </div>
          {/if}
        </div>
      {/each}

      {#if busy}
        <div class="msg assistant"><Mono style="font-size:11px;color:var(--ink);">● {$t('建立中…')}　<span class="escnote">{$t('Esc 中斷')}</span></Mono></div>
      {/if}
    </div>

    <div class="composer">
      <input
        class="ak-input chatinput"
        placeholder={$t('輸入問題…（按 Enter 送出）')}
        bind:value={input}
        on:keydown={onKey}
        disabled={busy}
      />
      <button class="ak-btn ak-btn--primary" on:click={() => send()} disabled={busy || !input.trim()}>{$t('送出 →')}</button>
    </div>
    </div>
  </div>
</div>

<style>
  .artboard { width: 100%; max-width: 1920px; height: var(--win-h); background: var(--bg); color: var(--ink); display: grid; grid-template-rows: 52px 1fr; overflow: hidden; margin: 0 auto; }
  .grow { flex: 1; }
  /* Verbatim from the ingest/offload dialogs, minus their `margin-left: auto` —
     this topbar already pushes with .grow. Keeping the two in sync matters more
     than saving the duplication: Esc is one gesture and should not look like
     two different controls depending on which screen you are on. */
  .esc { font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--quiet); background: none; border: none; cursor: pointer; white-space: nowrap; min-height: 24px; }
  .esc:hover { color: var(--ink); }
  .escnote { color: var(--quiet); }
  .body { display: grid; grid-template-columns: 240px 1fr; min-height: 0; }
  .convs { border-right: 1px solid var(--rule); display: flex; flex-direction: column; min-height: 0; }
  .convhead { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 14px 16px; border-bottom: 1px solid var(--rule); }
  .newchat { font-size: 9.5px; padding: 5px 8px; white-space: nowrap; }
  .convlist { flex: 1; overflow: auto; padding: 8px; display: flex; flex-direction: column; gap: 2px; }
  .convitem {
    display: flex; flex-direction: column; gap: 3px; align-items: flex-start;
    text-align: left; padding: 8px 10px; background: transparent; border: none;
    border-left: 2px solid transparent; cursor: pointer; font-family: inherit; width: 100%;
  }
  .convitem:hover { background: var(--surface-2); }
  .convitem.active { border-left-color: var(--invert); background: var(--surface-2); }
  .convitem:disabled { cursor: default; opacity: 0.6; }
  /* B11: other exports dim while one runs; the running one stays legible */
  .exp:disabled { opacity: 0.45; cursor: default; }
  .exp[aria-busy='true'] { opacity: 1; cursor: progress; }
  .convtitle {
    font-size: 12px; color: var(--ink); line-height: 1.3; width: 100%;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .chatmain { display: flex; flex-direction: column; min-height: 0; }
  .thread { flex: 1; overflow: auto; padding: 24px 10%; display: flex; flex-direction: column; gap: 20px; }
  .empty { display: flex; flex-direction: column; gap: 10px; padding-top: 40px; }
  .emptytitle { font-size: var(--fs-display-sm); color: var(--ink); margin: 4px 0; }
  .suggest { display: flex; flex-direction: column; gap: 8px; margin-top: 16px; align-items: flex-start; }
  .sg { text-align: left; text-transform: none; letter-spacing: 0; font-family: var(--ak-sans); }
  .msg { display: flex; flex-direction: column; gap: 6px; }
  .msg.user { align-items: flex-end; }
  .msg.user .text { background: var(--surface-2); padding: 10px 14px; max-width: 80%; }
  .msg.assistant .text { color: var(--ink-2); line-height: 1.6; max-width: 80%; }
  /* errors: ink + rule, never cyan (cyan = progress/hover in this system) */
  .msg.error .text { color: var(--ink); border-left: 2px solid var(--ink); padding-left: 8px; }
  .text { font-size: 13.5px; white-space: pre-wrap; }
  .scenes { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 8px; margin-top: 6px; max-width: 640px; }
  .scene { display: flex; flex-direction: column; gap: 4px; }
  .scenelink { display: flex; flex-direction: column; gap: 4px; text-decoration: none; color: inherit; cursor: pointer; }
  .scenelink:hover .scenethumb { box-shadow: inset 0 0 0 1px var(--ink); }
  .scenethumb { aspect-ratio: 16 / 9; background: var(--surface-2); overflow: hidden; box-shadow: inset 0 0 0 1px var(--rule); }
  .scenethumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .exports { display: flex; gap: 4px; margin-top: 2px; }
  .exp {
    font-family: var(--ak-mono); font-size: 10px; letter-spacing: 0.06em;
    color: var(--quiet); text-decoration: none; padding: 3px 6px;
    border: 1px solid var(--rule); line-height: 1.3; min-height: 24px;
    background: transparent; cursor: pointer; appearance: none;
  }
  .exp:hover { color: var(--ink); border-color: var(--ink); }
  .composer { border-top: 1px solid var(--rule); padding: 16px 10%; display: flex; gap: 10px; align-items: center; }
  .chatinput { flex: 1; font-size: 13px; }
</style>
