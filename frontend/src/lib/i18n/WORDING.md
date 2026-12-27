# 介面用語

App 的中文是正式、好讀的書面語，用臺灣習慣的說法。中文原文就是字典的鍵，所以改一句話要同時改畫面上的 `$t('…')`、
`en/*.js` 的鍵，以及後端會送出這句話的地方；`npm test` 會指出漏改的。
機器查得出來的部分在 `tests/wording.test.mjs`，其餘看這一頁。

## 怎麼寫

- 說清楚按下去會發生什麼、影響哪些檔案、能不能復原。寫實際會發生的事，不寫預期。
- 不稱呼使用者，不用語氣詞，不用口語動詞（跑、砍、弄、蓋掉）。
- 說明句以「。」結尾。標籤、按鈕、一個詞組的提示，以及會接進別句的片段不加句號。
- 不用破折號，改用「，」「。」「：」。冒號和括號用全形。中文和英文、數字之間空一格。
- 執行中的狀態以「…」結尾；前往另一頁的按鈕以「→」結尾。
- 確認視窗的標題寫「要＋動作＋嗎？」，內文寫後果。
- 忙碌時寫「…正在進行中，請在完成後再試」。選填欄位寫「留空則…」，多行欄位寫「（每行一個）」。
- 正式不等於文言：寫「都、在、就會、不是」，不寫「均、於、即、並非」。「位於、用於、關於、取決於」照常。
- IN/OUT、EDL、FCPXML、SRT、LUT、TC、N·G 保留原文。

## 常用說法

| 要說的 | 寫 | 不寫 |
|---|---|---|
| 還沒發生 | 尚未 | 還沒 |
| 做不到 | 無法播放、無法讀取、無法連線、無法開啟、無法辨識 | 播不了、讀不到、連不上、打不開、認不得 |
| 不見了 | 找不到 | 不見了 |
| 不一樣 | 不一致 | 對不上 |
| 執行 | 執行、重新執行 | 跑、重跑 |
| 覆寫 | 覆寫 | 蓋掉 |
| 做完 | 完成 | 好了 |
| 不處理 | 略過 | 跳過 |
| 指目前這一支 | 此素材 | 這支 |
| 按鈕、按鍵 | 按 | 點 |
| 畫面、時間軸 | 按一下、拖曳 | 點一下、拉 |
| 比對兩份檔案 | 驗證 | 校驗 |
| 影片多長 | 長度 | 時長 |
| 檔案多大 | 檔案大小（欄名「大小」） | 容量 |
| 按鍵組合 | 快速鍵 | 快捷鍵 |
| 主題、語言跟著電腦 | 使用系統設定 | 跟隨系統 |
| 建立一個新的 | 新增 | 新建 |
| 磁碟、NAS 沒接上 | 未連線 | 未掛載 |
| 展開之後 | 收合 | 收起 |
| 素材的量詞 | 支 | 筆 |

## 一件事一個名稱

| 名稱 | 指的是 | English |
|---|---|---|
| 素材庫 | 一個有 `.arkiv/` 的資料夾 | library |
| 專案 | 方案的專案數、「專案」頁、「目前專案／所有專案」、由精選集建立的新專案 | project |
| 素材 | 一個影片、聲音或圖片檔 | clip |
| 影格、關鍵影格 | 單一畫面；分析時取樣的畫面 | frame, keyframe |
| 過卡 | 把記憶卡複製到備份磁碟並驗證的功能 | offload |
| 記憶卡、備份磁碟 | 過卡的來源、目的地 | card, backup drive |
| 匯入 | 讀取檔案、轉錄、分析並寫入素材庫 | import |
| 專案清單、加入清單 | 「設定 → 專案」的表；跨專案搜尋與精選集使用 | project list, add to list |
| 複製、驗證 | 產生另一份檔案；比對兩份是否相同 | copy, verify |
| 參照原始檔 | 新專案不複製檔案，只記錄位置 | reference the originals |
| 重新轉錄 | 以原始檔再產生一次逐字稿 | re-transcribe |
| 畫面分析、畫面描述 | 過程；寫下來的結果 | picture analysis, description |
| 重做畫面分析 | 重新取樣影格、寫描述並更新索引 | redo picture analysis |
| 說話者 | 逐字稿裡分辨出來的人 | speaker |
| 語意搜尋索引 | 依意思找素材用的索引 | semantic search index |
| 背景工作 | 在背景執行的處理 | background job |
| 刪除、移除 | 資料不再存在；只從清單或集合拿掉 | delete, remove |
| arkiv 服務 | arkiv 自己在背景執行的程式 | arkiv service |
| 模型伺服器 | 執行 AI 模型的程式（Ollama、相容 OpenAI 的伺服器） | model server |
| 媒體池 | DaVinci Resolve 裡的 Media Pool | Media Pool |
| 側邊欄、資訊面板 | 左側的清單；右側顯示素材資訊的面板 | sidebar, inspector |
| 機型 | 拍攝的攝影機 | camera |
| 中繼資料 | 每支素材的欄位；匯出時是 CSV | metadata |
| 標籤詞庫 | 自動標籤可以使用的詞 | tag list |
| 首次設定 | 第一次開啟時的三個步驟 | setup |
| 執行紀錄 | arkiv 服務寫下的紀錄檔 | log |

## English

Plain American English, written for editors, camera assistants and DITs.

- Use the names in the table above, always the same one. "Import", not "ingest" (in Premiere an ingest copies files, and arkiv does not); "picture analysis" and "description", not "vision".
- "click" for anything on screen, "press" for a key. Button names go in “ ”.
- Say what happened and what to do: "Could not save the rating", "Try again when it has finished." No "please", no "Failed to", no contractions.
- A text with a full stop inside ends with one; a label or a single phrase does not. No spaced dashes.
- If the Chinese says 可能, the English says "may".
- A number before a noun has both forms: `'{n} 支'` → `'{n} {n|clip|clips}'` shows "1 clip" and "3 clips". The same form covers a verb that changes with the number: `{n|is|are}`.
- A reason found in the backend below the routers (a `ValueError`, a return value) is a `Text("<template>", name=value)` from `msgtext.py`, not a finished sentence. Otherwise the page cannot translate it.
