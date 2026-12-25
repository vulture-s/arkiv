// Backend API text (#634): HTTPException details and JSON `message`/`error`
// fields. Keys are the exact zh-TW strings (or templates) the backend emits —
// the full list is ../backend-keys.json, generated from the Python code by
// scripts/i18n_backend_keys.py; tests/i18nBackend.test.mjs requires every one
// of them to have an entry here (or in another fragment).
export default {
  // generic
  '找不到': 'Not found',
  '找不到素材': 'Clip not found',
  '找不到檔案': 'File not found',
  '找不到素材：{ids}': 'Clips not found: {ids}',
  '找不到素材檔案：{path}': 'Media file not found: {path}',
  '不是媒體檔案': 'Not a media file',
  '僅能開啟素材庫中的素材檔案': 'Only indexed media files can be opened',
  '找不到原始檔：NAS 可能未連線，或檔案已移動': 'The original file is not at its recorded location (the NAS is not connected, or the file was moved)',
  'ids 不可為空': 'ids must not be empty',
  'ids 必須是整數陣列': 'ids must be a list of integers',
  'ids 必須是以逗號分隔的整數，例如 ids=3,1,7': 'ids must be comma-separated integers, e.g. ids=3,1,7',
  '無效的 media id：{raw}': 'Invalid media id: {raw}',
  '單次最多處理 500 支素材': 'At most 500 clips per request',
  'apply 需要 ingest_write 權限': 'apply requires the ingest_write scope',

  // path access (health.path_access_message) — {fm} and {action} are words below
  '無法存取此路徑（{reason}）。若為網路磁碟，請先在{fm}開啟此位置並登入，再返回此處{action}。':
    'Cannot access this path ({reason}). If it is a network drive, open this location in {fm} and sign in first, then come back and retry ({action}).',
  '檔案總管': 'File Explorer',
  '檔案管理員': 'the file manager',
  '匯出': 'Export',
  '加入': 'Add',

  // ingest
  '此路徑不是有效的資料夾': 'The path is not a valid folder',
  '路徑不是有效的資料夾：{path}': 'The path is not a valid folder: {path}',
  '匯入正在進行中，請於完成後再試': 'An ingest is already running. Try again when it has finished.',
  '匯入或轉錄正在進行中，請於完成後再試': 'An ingest or transcription job is already running. Please wait',
  '已開始匯入，可連線 /ws/ingest 取得進度': 'Ingest started — connect to /ws/ingest for progress',
  '匯入逾時': 'Ingest timed out',
  '匯入已停止：連續 {idle} 分鐘沒有進度（上限 {limit} 分鐘），研判為停滯。已寫入素材庫的素材會保留；重新匯入同一資料夾時會略過這些素材。若其中有素材尚無畫面描述，請開啟「重新處理素材庫中已有的檔案」。':
    'Ingest stopped: no progress for {idle} minutes (limit {limit} minutes), so it was considered stalled. Clips already written to the library are kept, and importing the same folder again skips them. If some of them have no scene descriptions yet, turn on “Re-run files already in the library”.',
  '匯入已停止：超過時間上限（{limit} 分鐘）。停止時仍有進度，可能是預估時間偏低。已寫入素材庫的素材會保留；重新匯入同一資料夾時會略過這些素材。若其中有素材尚無畫面描述，請開啟「重新處理素材庫中已有的檔案」。':
    'Ingest stopped: it passed the time limit ({limit} minutes). It was still making progress, so the estimate was probably too low. Clips already written to the library are kept, and importing the same folder again skips them. If some of them have no scene descriptions yet, turn on “Re-run files already in the library”.',
  '重新處理逾時（超過 10 分鐘）': 'Reprocessing timed out (>10 min)',
  '同時上傳的數量已達上限，請稍後再試': 'Too many uploads in progress. Try again later',
  '未收到任何檔案': 'No files were received',
  '檔案超過上傳上限（{mb} MB）：{name}': 'File exceeds the upload limit ({mb} MB): {name}',
  '檔名無效：{name}': 'Invalid file name: {name}',
  '不支援的檔案類型：{ext}（僅接受媒體檔案）': 'Unsupported file type: {ext} (media formats only)',
  '路徑無效：{path}': 'Invalid path: {path}',
  '此資料夾不在 arkiv 允許匯入的範圍內：{path}\n若為 NAS 或網路資料夾：在 Windows 請先對應為網路磁碟機（例如 Z:）；在 Mac 請先於 Finder 連線伺服器，掛載於 /Volumes 後即可匯入。其他位置（包含 Windows 的外接硬碟與記憶卡）請至「設定 → 匯入 → 額外允許的資料夾」加入資料夾路徑。\n預設允許的範圍：目前素材庫的資料夾、桌面、文件、影片、圖片資料夾，以及已連線的網路磁碟。進階用法：環境變數 ARKIV_INGEST_ROOTS 可取代整份預設清單。':
    'This folder is outside the locations arkiv may ingest from: {path}\nNAS or network folder: on Windows map it to a drive letter first (for example Z:); on a Mac connect to the server in Finder, and once it is mounted under /Volumes you can ingest from it. For any other location (including external disks and cards on Windows) add the folder under Settings → Ingest → Extra allowed folders.\nAllowed by default: the folder of this library, Desktop, Documents, Movies/Videos, Pictures and connected network drives. Advanced: the ARKIV_INGEST_ROOTS environment variable replaces the whole default list.',

  // transcription / vision / waveform
  '此素材正在轉錄': 'Transcription for this clip is already in progress',
  '此素材正在重新分析畫面': 'A vision retry for this clip is already in progress',
  '該語言尚無逐字稿': 'No transcript in this language yet',
  '所有影格均已有描述': 'All frames already have descriptions',
  '波形計算失敗': 'Waveform computation failed',
  '沒有含音訊的素材可重新轉錄': 'No clips with audio to re-transcribe',
  '批次重新轉錄正在進行中，請於完成後再試': 'Batch re-transcription is already running. Please wait',
  '此電腦無法讀取素材庫中的素材檔案，批次作業不會產生結果：\n{report}': 'This machine cannot read this library’s media, so the batch would produce no results:\n{report}',

  // export
  '不支援的格式：{fmt}。可用格式：srt、vtt、txt、edl、edl-markers、fcpxml': 'Unsupported format: {fmt}. Use srt/vtt/txt/edl/edl-markers/fcpxml',
  'markers 的值必須為 {allowed}': 'markers must be one of {allowed}',
  'markers={markers} 僅適用於 {fmts}': 'markers={markers} only applies to {fmts}',
  '時間軸匯出僅支援 edl、srt、fcpxml，收到的格式為：{fmt}': 'Timeline export supports only edl, srt and fcpxml; received: {fmt}',
  '匯出位置必須在允許的資料夾內（桌面、文件、下載、影片或暫存資料夾；若已設定 ARKIV_EXPORT_ROOTS，則僅以該設定為準）':
    'The export path must be inside an allowed folder (Desktop, Documents, Downloads, Movies/Videos or temp; if ARKIV_EXPORT_ROOTS is set, only the folders listed there)',
  '不允許的匯出副檔名：{ext}': 'Export file extension not allowed: {ext}',
  '無法取代 {path}：檔案可能正由其他程式開啟，或為唯讀。請關閉後重新匯出；原有檔案未受影響。':
    'Cannot replace {path}: another program has it open, or it is read-only. Close it and export again; the existing file was not touched.',
  '不允許寫入系統資料夾（LaunchAgents、.ssh、cron、systemd 等）': 'Refusing to write to a sensitive system folder (LaunchAgents / .ssh / cron / systemd, etc.)',
  '不允許寫入系統資料夾': 'Refusing to write to a system folder',
  '無法擷取子片段：{error}': 'Could not cut the subclip: {error}',

  // offload
  '來源路徑不存在': 'The source path does not exist',
  '來源路徑不存在；重新複製時，記憶卡須保持連接': 'The source path does not exist (the card must be inserted to re-copy)',
  '備份目的地不可為來源資料夾或其子資料夾，否則無法形成獨立的備份：{path}': 'The destination cannot be the source or a folder inside it (that would not make a second copy): {path}',
  '至少需要一個備份目的地（dst）': 'At least one destination (dst) is required',
  '無法讀取來源：{error}': 'Cannot read the source: {error}',

  // bins / projects / sample
  '目的地已是既有專案（包含 .arkiv/project.db），請選擇既有專案或其他路徑': 'The destination is already a project (contains .arkiv/project.db). Choose it as an existing project, or use a different path',
  '找不到目的地專案：{dest}': 'Destination project not found: {dest}',
  '專案已有內容，請改以重新索引的方式載入範例': 'The project already has content. Use the re-indexing sample load instead',
  '找不到預先建立的範例素材庫（此版本未包含）': 'Prebuilt sample not found (not packaged yet)',

  // color / LUT
  '找不到此 LUT': 'LUT not found',
  '未知的色彩設定檔：{profile}': 'Unknown color profile: {profile}',

  // proxies / index / cache
  '所有 proxy 均已存在': 'All proxies already exist',
  'proxy 已存在': 'Proxy already exists',
  'proxy 正在建立中，請於完成後再試': 'Proxy generation is already running. Please wait',
  '剪輯用 proxy 正在建立中，請於完成後再試': 'Editing proxy generation is already running. Please wait',
  '已開始建立 proxy（於背景執行）': 'Generating proxy (in background)',
  '已開始建立 {n} 個 proxy（於背景執行）': 'Generating {n} proxies (in background)',
  '已開始建立 {n} 個剪輯用 proxy（於背景執行）': 'Generating {n} editing proxies (in background)',
  '此素材庫已停用 proxy（ingest.proxies = never），因此這支素材沒有可在瀏覽器播放的版本。請使用能直接播放原始檔的環境（macOS App 或 Safari）、僅為這支素材建立 proxy，或執行 `ingest.py --regenerate-proxies` 為整個素材庫建立。':
    'Proxies are disabled for this library (ingest.proxies = never), so this clip has no browser-playable version. Use a player that can play the original file (macOS app / Safari), create a proxy for this clip only, or run `ingest.py --regenerate-proxies` to fill in the whole library.',
  '尚無素材可建立索引': 'No clips to index yet',
  '語意搜尋索引正在重建，請於完成後再試': 'Vector index rebuild is already running. Please wait',
  '已開始重建語意搜尋索引（{n} 筆素材，於背景執行）': 'Rebuilding vector index ({n} clips, in background)',
  '語意搜尋索引正在重建，請於完成後再清除': 'Semantic index rebuild in progress. Clear it after the rebuild finishes',

  // model setup
  '模型下載已在進行中': 'A model download is already in progress',
  'Ollama 未執行，無法下載其模型。請先安裝並開啟 Ollama': 'Ollama is not running, so its models cannot be downloaded — install and start Ollama first',
  '{n} 個模型下載失敗': '{n} model downloads failed',
  '找不到此模型。若曾以環境變數指定模型名稱，請確認名稱正確': 'Model not found. If you set the model name with an environment variable, check the spelling',
  '無法連線至下載伺服器，請確認網路後重試': 'Cannot reach the download server — check the network and try again',
  '磁碟空間不足': 'Not enough disk space',
  '目前沒有進行中的匯入': 'No import is running',
  '已停止匯入': 'Import stopped',

  // ── built-in sidebar groups (smart_collections.py) ──
  '最近匯入': 'Recently ingested',
  '廢鏡 · 待汰': 'Rejects',
  'A-roll · 主軸': 'A-roll',
  'B-roll · 輔助': 'B-roll',

  // ── offload refusals ──
  '此來源正在收卡，請於完成後再試': 'An offload from this source is already in progress. Please wait',
  '找不到此記憶卡的收卡紀錄，請先完成一次收卡': 'No offload record for this card — run an offload first',

  // ── texts that mixed English into Chinese ──
  '另一項匯入正在進行中，請稍後重新匯入': 'another ingest is running. Run the ingest again later',
  '範例影片正在載入中': 'The sample clips are already loading',
  '未轉錄出任何文字，已保留原有的逐字稿（可能未能擷取音訊）': 'Transcription returned nothing; the existing transcript was not overwritten (audio extraction may have failed)',
  '重新轉錄失敗：{error}': 'Re-transcription failed: {error}',
  '清除語意搜尋索引失敗：{error}': 'Failed to clear the search index: {error}',

  // ── First-run page (setup_check.py) ──
  'Apple GPU（與 CPU 共用記憶體）': 'Apple GPU (shares memory with the CPU)',
  '未偵測到 NVIDIA 顯示卡：請將 ARKIV_WHISPER_DEVICE 設為 cpu（速度會明顯降低）': 'No NVIDIA graphics card found: set ARKIV_WHISPER_DEVICE to cpu (much slower)',
  '轉錄時間約為使用 GPU 的數倍': 'transcription will be several times slower than on a GPU',
  '語意搜尋': 'Semantic search',
  '約 1.6 GB': 'about 1.6 GB',
  '約 1.2 GB': 'about 1.2 GB',
  '約 6 GB': 'about 6 GB',
  '約 9 GB': 'about 9 GB',

  // ── Settings → Advanced: what each key means (settings.py), in the words of the settings pages ──
  '預設的轉錄品質（0–4，數字越大，處理步驟越多）': 'Default transcription quality (0–4; higher numbers run more steps)',
  '預設的轉錄語言（留空即為中文，不自動偵測）': 'Default transcription language (blank = Chinese; never auto-detected)',
  '畫面描述使用的模型伺服器網址，OpenAI 相容（留空即使用 Ollama）': 'Vision server URL, OpenAI-compatible (blank = Ollama)',
  '畫面描述模型的上下文長度（num_ctx）': 'Vision context window (num_ctx)',
  '字幕行寬（每行中文字數上限）': 'Subtitle line width (CJK units per line)',
  '畫面描述使用的模型名稱': 'Name of the model used for scene descriptions',
  '預設匯出資料夾（僅在透過 API 匯出素材資料表且未指定位置時使用）': 'Default export folder (used only when the metadata CSV is exported through the API without a location)',
  '匯入來源的捷徑，格式為「標籤|路徑」，以分號分隔，例如 CARD|/Volumes/CARD/DCIM; NAS|/Volumes/home/Videos': 'Ingest source shortcuts as label|path, separated by semicolons, e.g. CARD|/Volumes/CARD/DCIM; NAS|/Volumes/home/Videos',
  '匯入時預設包含子資料夾': 'Include subfolders by default',
  '在 AI 助理（MCP）的結果中附上完整路徑': 'Include full paths in results for AI assistants (MCP)',
  '額外允許匯入的資料夾，每行一個或以分號分隔，例如 \\\\nas\\home\\Photos; D:\\Footage': 'Extra folders ingest may read, one per line or separated by semicolons, e.g. \\\\nas\\home\\Photos; D:\\Footage',
  '自動監看的資料夾與記憶卡，每行一個或以分號分隔，最後一段可使用 *，例如 ~/Movies/inbox; /Volumes/SDCARD*': 'Folders and cards to watch, one per line or separated by semicolons; the last part may use *, e.g. ~/Movies/inbox; /Volumes/SDCARD*',
  '播放用 proxy：auto 為瀏覽器無法播放的檔案自動建立；never 為不建立，僅能使用可直接播放原始檔的環境': 'Playback proxies: auto = made for files the browser cannot play; never = none, for players that open the original',

  // ── Camera profiles and .cube import (color_profiles.py) ──
  '不適用於 D-Log M：DJI 未公開 D-Log M 的轉換公式，請改為匯入 DJI 提供的 .cube 檔': 'Not D-Log M: DJI has not published its math, so import DJI’s own .cube for it',
  '依據 2025 年 7 月修訂的曲線；較舊韌體拍攝的 I-Log 可能不同': 'Curve as revised in July 2025; I-Log from older firmware may differ',
  '不適用於 Apple Log 2（iPhone 17 Pro）：arkiv 尚未提供對應的設定檔': 'Does not cover Apple Log 2 (iPhone 17 Pro): arkiv has no profile for it yet',
  '缺少 LUT_3D_SIZE': 'LUT_3D_SIZE is missing',
  'LUT_3D_SIZE 格式錯誤': 'LUT_3D_SIZE is malformed',
  'LUT_3D_SIZE 超出範圍（2–129）': 'LUT_3D_SIZE is out of range (2–129)',
  '僅支援 3D LUT（此檔為 1D LUT）': 'Only 3D LUTs are supported (this is a 1D LUT)',
  '資料列格式錯誤：{line}': 'Malformed data row: {line}',
  '資料列不是數字：{line}': 'Data row is not numeric: {line}',
  '資料列數 {rows} ≠ {size}³': '{rows} data rows, but {size}³ expected',
  '檔案過大（上限 16 MB）': 'File too large (16 MB at most)',
  '並非文字格式的 .cube 檔': 'Not a text .cube file',
}
