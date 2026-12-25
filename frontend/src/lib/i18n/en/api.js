// Backend API text (#634): HTTPException details and JSON `message`/`error`
// fields. Keys are the exact zh-TW strings (or templates) the backend emits —
// the full list is ../backend-keys.json, generated from the Python code by
// scripts/i18n_backend_keys.py; tests/i18nBackend.test.mjs requires every one
// of them to have an entry here (or in another fragment).
export default {
  // generic
  '找不到': 'Not found',
  '找不到媒體': 'Media not found',
  '找不到該媒體': 'Media not found',
  '找不到檔案': 'File not found',
  '找不到這支素材': 'Clip not found',
  '找不到素材：{ids}': 'Clips not found: {ids}',
  '找不到媒體檔案：{path}': 'Media file not found: {path}',
  '不是媒體檔案': 'Not a media file',
  '只能開啟已索引的媒體檔案': 'Only indexed media files can be opened',
  '原始檔不在原位（NAS 沒有連上，或檔案被移走了）': 'The original file is not at its recorded location (the NAS is not connected, or the file was moved)',
  'ids 不可為空': 'ids must not be empty',
  'ids 必須是整數 list': 'ids must be a list of integers',
  'ids 必須是逗號分隔的整數，例如 ids=3,1,7': 'ids must be comma-separated integers, e.g. ids=3,1,7',
  '無效的 media id: {raw}': 'Invalid media id: {raw}',
  '一次最多 500 支': 'At most 500 clips per request',
  'apply 需要 ingest_write scope': 'apply requires the ingest_write scope',

  // path access (health.path_access_message) — {fm} and {action} are words below
  '無法存取這個路徑（{reason}）。如果是網路磁碟，請先在{fm}開啟這個位置並登入，再回來{action}。':
    'Cannot access this path ({reason}). If it is a network drive, open this location in {fm} and sign in first, then come back and retry ({action}).',
  '檔案總管': 'File Explorer',
  '檔案管理員': 'the file manager',
  '匯出': 'Export',
  '加入': 'Add',

  // ingest
  '路徑不是有效的目錄': 'The path is not a valid folder',
  '路徑不是有效的目錄：{path}': 'The path is not a valid folder: {path}',
  '已有匯入任務進行中，請稍候': 'Another ingest is already running. Please wait',
  '已有匯入進行中，請等待完成後再試': 'An ingest is already running. Try again after it finishes',
  '已有匯入或轉錄任務進行中，請稍候': 'An ingest or transcription job is already running. Please wait',
  '已開始匯入 — 連線 /ws/ingest 取得進度': 'Ingest started — connect to /ws/ingest for progress',
  '匯入逾時': 'Ingest timed out',
  '匯入停滯：已 {idle} 分鐘沒有任何進度輸出（門檻 {limit} 分鐘），研判卡住，已停止整個處理程序。已完成的素材都已寫進素材庫，重跑會從中斷處接續。':
    'Ingest stalled: no progress output for {idle} min (limit {limit} min), so it was judged stuck and the whole process was stopped. Clips already processed are in the library; re-running resumes where it stopped.',
  '匯入超過預估時間的上限（{limit} 分鐘）並被停止 —— 它當時仍在輸出進度，所以多半只是估值偏低而非卡住。已完成的素材都已寫進素材庫，重跑會從中斷處接續。':
    'Ingest exceeded its estimated time limit ({limit} min) and was stopped. It was still reporting progress, so the estimate was most likely too low rather than the job being stuck. Clips already processed are in the library; re-running resumes where it stopped.',
  '重新處理逾時（>10 分鐘）': 'Reprocessing timed out (>10 min)',
  '上傳並發已達上限，請稍後再試': 'Too many uploads in progress. Try again later',
  '沒有收到任何檔案': 'No files were received',
  '檔案超過上傳上限（{mb} MB）：{name}': 'File exceeds the upload limit ({mb} MB): {name}',
  '非法檔名：{name}': 'Invalid file name: {name}',
  '不支援的檔案類型：{ext}（僅允許媒體格式）': 'Unsupported file type: {ext} (media formats only)',
  '非法路徑：{path}': 'Invalid path: {path}',
  '這個資料夾不在 arkiv 允許匯入的位置：{path}\n如果是 NAS／網路資料夾：在 Windows 上先把它對應成網路磁碟機（例如 Z:），或到 設定 → 匯入 → 額外允許的資料夾 加入這個路徑（Mac 上先在 Finder 連上伺服器，掛在 /Volumes 底下就能直接匯入）。\n預設允許：這個庫的資料夾、Desktop、Documents、Movies／Videos、Pictures、已連上的網路磁碟。進階：ARKIV_INGEST_ROOTS 環境變數可整份取代預設清單。':
    'This folder is not in a location arkiv is allowed to ingest from: {path}\nFor a NAS / network folder: on Windows, map it as a network drive first (e.g. Z:), or add this path under Settings → Ingest → Additional allowed folders (on a Mac, connect to the server in Finder first; anything mounted under /Volumes can be ingested directly).\nAllowed by default: this library’s folder, Desktop, Documents, Movies / Videos, Pictures, and connected network drives. Advanced: the ARKIV_INGEST_ROOTS environment variable replaces the default list entirely.',

  // transcription / vision / waveform
  '這支素材的轉錄正在進行中': 'Transcription for this clip is already in progress',
  '這支素材的視覺重試正在進行中': 'A vision retry for this clip is already in progress',
  '該語言尚無轉錄': 'No transcript in this language yet',
  '所有幀都已有描述': 'All frames already have descriptions',
  '波形計算失敗': 'Waveform computation failed',
  '沒有含音訊的素材可重轉錄': 'No clips with audio to re-transcribe',
  '批次重轉錄已在進行中，請稍候': 'Batch re-transcription is already running. Please wait',
  '這台機器讀不了這個庫的素材，批次不會有結果：\n{report}': 'This machine cannot read this library’s media, so the batch would produce no results:\n{report}',

  // export
  '不支援的格式：{fmt}。請使用 srt/vtt/txt/edl/edl-markers/fcpxml': 'Unsupported format: {fmt}. Use srt/vtt/txt/edl/edl-markers/fcpxml',
  'markers 必須是 {allowed}': 'markers must be one of {allowed}',
  'markers={markers} 只適用於 {fmts}': 'markers={markers} only applies to {fmts}',
  '批次匯出僅支援 edl / srt / fcpxml，收到：{fmt}': 'Batch export supports only edl / srt / fcpxml; received: {fmt}',
  '匯出路徑必須在批准的目錄下（Desktop / Documents / Downloads / Movies / Videos / temp，或 ARKIV_EXPORT_ROOTS 指定的目錄）':
    'The export path must be inside an approved folder (Desktop / Documents / Downloads / Movies / Videos / temp, or a folder listed in ARKIV_EXPORT_ROOTS)',
  '不允許的匯出副檔名：{ext}': 'Export file extension not allowed: {ext}',
  '無法取代 {path}：檔案正被其他程式開著，或是唯讀。關閉後再匯出一次；原本的檔案沒有被動到。':
    'Cannot replace {path}: another program has it open, or it is read-only. Close it and export again; the existing file was not touched.',
  '拒絕寫入系統敏感目錄（LaunchAgents / .ssh / cron / systemd 等）': 'Refusing to write to a sensitive system folder (LaunchAgents / .ssh / cron / systemd, etc.)',
  '拒絕寫入系統目錄': 'Refusing to write to a system folder',
  '子片段切不出來：{error}': 'Could not cut the subclip: {error}',

  // offload
  '來源路徑不存在': 'The source path does not exist',
  '來源路徑不存在（卡片要插著才能補拷）': 'The source path does not exist (the card must be inserted to re-copy)',
  '目的地不能是來源本身，也不能在來源底下（這樣不會有第二份備份）：{path}': 'The destination cannot be the source or a folder inside it (that would not make a second copy): {path}',
  '至少需要一個目的地 (dst)': 'At least one destination (dst) is required',
  '無法讀取來源：{error}': 'Cannot read the source: {error}',

  // bins / projects / sample
  '目的地已是既有專案（含 .arkiv/project.db）；請改選現有專案或換新路徑': 'The destination is already a project (contains .arkiv/project.db). Choose it as an existing project, or use a different path',
  '找不到目的專案：{dest}': 'Destination project not found: {dest}',
  '專案已有內容，請改用重新索引的範例載入': 'The project already has content. Use the re-indexing sample load instead',
  '找不到預建範例（尚未打包）': 'Prebuilt sample not found (not packaged yet)',

  // color / LUT
  '找不到這個 LUT': 'LUT not found',
  '未知的色彩設定檔：{profile}': 'Unknown color profile: {profile}',

  // proxies / index / cache
  '全部 proxy 已存在': 'All proxies already exist',
  'proxy 已存在': 'Proxy already exists',
  'proxy 生成已在進行中，請稍候': 'Proxy generation is already running. Please wait',
  '剪輯用 proxy 生成已在進行中，請稍候': 'Editing proxy generation is already running. Please wait',
  '開始生成 proxy（背景執行）': 'Generating proxy (in background)',
  '開始生成 {n} 個 proxy（背景執行）': 'Generating {n} proxies (in background)',
  '開始生成 {n} 個剪輯用 proxy（背景執行）': 'Generating {n} editing proxies (in background)',
  '這個庫關閉了 proxy（ingest.proxies = never），所以這支沒有可在瀏覽器播的版本。請用能直接播放原檔的播放器（macOS App／Safari），或只為這一支建立 proxy，或執行 `ingest.py --regenerate-proxies` 補齊整庫。':
    'Proxies are disabled for this library (ingest.proxies = never), so this clip has no browser-playable version. Use a player that can play the original file (macOS app / Safari), create a proxy for this clip only, or run `ingest.py --regenerate-proxies` to fill in the whole library.',
  '尚無素材可建立索引': 'No clips to index yet',
  '向量索引重建已在進行中，請稍候': 'Vector index rebuild is already running. Please wait',
  '開始重建向量索引（{n} 筆素材，背景執行）': 'Rebuilding vector index ({n} clips, in background)',
  '語意索引重建進行中，請待完成後再清除': 'Semantic index rebuild in progress. Clear it after the rebuild finishes',

  // model setup
  '模型下載已在進行中': 'A model download is already in progress',
  'Ollama 沒有在執行，無法下載它的模型——先安裝並開啟 Ollama': 'Ollama is not running, so its models cannot be downloaded — install and start Ollama first',
  '有 {n} 個模型下載失敗': '{n} model downloads failed',
  '找不到這個模型名稱——檢查設定裡的模型名稱': 'Model name not found — check the model name in Settings',
  '連不到下載伺服器——確認網路後再試一次': 'Cannot reach the download server — check the network and try again',
  '磁碟空間不足': 'Not enough disk space',
  '目前沒有進行中的匯入': 'No import is running',
  '已停止匯入': 'Import stopped',

  // ── built-in sidebar groups (smart_collections.py) ──
  '最近匯入': 'Recently ingested',
  '廢鏡 · 待汰': 'Rejects',
  'A-roll · 主軸': 'A-roll',
  'B-roll · 輔助': 'B-roll',

  // ── offload refusals ──
  '這個來源正在收卡，請稍候': 'An offload from this source is already in progress. Please wait',
  '找不到這張卡的收卡紀錄 — 請先收一次卡': 'No offload record for this card — run an offload first',

  // ── texts that mixed English into Chinese ──
  '已有匯入任務進行中，已複製檔案但略過索引；請稍後再匯入一次': 'Another ingest is running: files were copied but indexing was skipped. Run ingest again later',
  '範例片已經在載入了': 'The sample clips are already loading',
  '沒有轉錄出任何文字，沒有蓋掉原本的逐字稿（可能是聲音沒有取出來）': 'Transcription returned nothing; the existing transcript was not overwritten (audio extraction may have failed)',
  '重新轉錄失敗：{error}': 'Re-transcription failed: {error}',
  '清除搜尋索引失敗：{error}': 'Failed to clear the search index: {error}',

  // ── First-run page (setup_check.py) ──
  'Apple GPU（與 CPU 共用記憶體）': 'Apple GPU (shares memory with the CPU)',
  '沒偵測到 NVIDIA 顯示卡：請把 ARKIV_WHISPER_DEVICE 設成 cpu（會慢很多）': 'No NVIDIA graphics card found: set ARKIV_WHISPER_DEVICE to cpu (much slower)',
  '轉錄會比 GPU 慢數倍': 'transcription will be several times slower than on a GPU',
  '語意搜尋': 'Semantic search',
  '約 1.6 GB': 'about 1.6 GB',
  '約 1.2 GB': 'about 1.2 GB',
  '約 6 GB': 'about 6 GB',
  '約 9 GB': 'about 9 GB',

  // ── Settings → Advanced: what each key means (settings.py), in the words of the settings pages ──
  '預設的轉錄品質（0–4，0 最快，4 最準）': 'Default transcription quality (0–4: 0 fastest, 4 most accurate)',
  '預設的轉錄語言（空白＝中文；不會自動偵測）': 'Default transcription language (blank = Chinese; never auto-detected)',
  '畫面描述的伺服器網址，OpenAI 相容（空白＝用 Ollama）': 'Vision server URL, OpenAI-compatible (blank = Ollama)',
  '畫面描述的模型一次能讀的長度（num_ctx）': 'Vision context window (num_ctx)',
  '字幕行寬，每行最多幾個中文字': 'Subtitle line width (CJK units per line)',
  '畫面描述用的 Ollama 模型': 'Ollama vision model',
  '預設匯出資料夾（只有用 API 匯出素材資料表、又沒有指定位置時會用到）': 'Default export folder (used only when the metadata CSV is exported through the API without a location)',
  '匯入來源的捷徑，寫成「標籤|路徑」，用分號分隔，例：CARD|/Volumes/CARD/DCIM; NAS|/Volumes/home/Videos': 'Ingest source shortcuts as label|path, separated by semicolons, e.g. CARD|/Volumes/CARD/DCIM; NAS|/Volumes/home/Videos',
  '匯入時預設連子資料夾一起': 'Include subfolders by default',
  'AI 助理（MCP）的結果附上完整路徑': 'Include full paths in results for AI assistants (MCP)',
  '額外允許匯入的資料夾，一行一個或用分號分隔，例：\\\\nas\\home\\Photos; D:\\Footage': 'Extra folders ingest may read, one per line or separated by semicolons, e.g. \\\\nas\\home\\Photos; D:\\Footage',
  '自動監看的資料夾和記憶卡，一行一個或用分號分隔，最後一段可用 *，例：~/Movies/inbox; /Volumes/SDCARD*': 'Folders and cards to watch, one per line or separated by semicolons; the last part may use *, e.g. ~/Movies/inbox; /Volumes/SDCARD*',
  '播放用 proxy：auto＝瀏覽器播不了的檔案自動轉；never＝不轉，只用能直接播原檔的播放器': 'Playback proxies: auto = made for files the browser cannot play; never = none, for players that open the original',

  // ── Camera profiles and .cube import (color_profiles.py) ──
  '不是 D-Log M：DJI 沒有公開 D-Log M 的算式，請改匯入 DJI 的 .cube': 'Not D-Log M: DJI has not published its math, so import DJI’s own .cube for it',
  '照 2025 年 7 月修訂的曲線；較舊韌體拍的 I-Log 可能不同': 'Curve as revised in July 2025; I-Log from older firmware may differ',
  '不含 Apple Log 2（iPhone 17 Pro）：它的色域沒有公開': 'Apple Log 2 (iPhone 17 Pro) is not covered: its gamut is not published',
  '缺少 LUT_3D_SIZE': 'LUT_3D_SIZE is missing',
  'LUT_3D_SIZE 格式錯誤': 'LUT_3D_SIZE is malformed',
  'LUT_3D_SIZE 超出範圍（2–129）': 'LUT_3D_SIZE is out of range (2–129)',
  '只支援 3D LUT（這是 1D LUT）': 'Only 3D LUTs are supported (this is a 1D LUT)',
  '資料列格式錯誤：{line}': 'Malformed data row: {line}',
  '資料列不是數字：{line}': 'Data row is not numeric: {line}',
  '資料列數 {rows} ≠ {size}³': '{rows} data rows, but {size}³ expected',
  '檔案太大（上限 16 MB）': 'File too large (16 MB at most)',
  '不是文字格式的 .cube': 'Not a text .cube file',
}
