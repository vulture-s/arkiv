# arkiv API — 驗證與 Chat（繁體中文）

> 這頁是 day-2 內容：先看 [README](../README.zh-TW.md) 把 arkiv 跑起來、匯入素材，再回來接 API。
> English: [docs/api.md](api.md)

---

## API 驗證

所有 `/api/*` 端點都需要帶有正確 scope 的 Bearer token。這種以 scope 為基礎的 token 可以把整個機器群組拆開管理：只讀審片機可用 `videos_read` 或 `media_read`，匯入機可用 `ingest_write`，管理機可用 `admin`。

第一次啟動時先做 bootstrap：

```bash
export ARKIV_ADMIN_BOOTSTRAP_TOKEN=$(openssl rand -base64 32)
python server.py
```

第一次啟動時，server 會用這個 env var 建立一組 `admin` token。先用它建立各機器專用 token，之後再移除該 env 並撤銷 bootstrap token。

直接用 CLI 建立與管理 token：

```bash
python arkiv_token.py create --name "PC-dev" --scopes videos_read,videos_write --ip-allowlist 127.0.0.1/32,100.64.0.0/10 --expires-in 90
python arkiv_token.py list
python arkiv_token.py show <token-id>
python arkiv_token.py revoke <token-id>
```

在請求中使用 token：

```bash
curl -H "Authorization: Bearer <token>" http://localhost:8501/api/media
```

可用 scopes：`videos_read`、`videos_write`、`media_read`、`collections_read`、`collections_write`、`projects_read`、`projects_write`、`ingest_write`、`chat_read`、`chat_write`、`media_delete`、`admin`

`media_delete` 跟 `videos_write` 是分開的 scope，守 `DELETE /api/media/{id}` 與 `POST /api/media/bulk-delete`。`PROJECT_ROOT` 內的原始檔會移進 `.arkiv/trash`，不是直接刪除；`PROJECT_ROOT` 外的檔只刪資料庫紀錄。

`GET /api/media/{id}/original`（scope `videos_read`）只回原檔，原檔讀不到就回 404，不會拿代理檔代替。`GET /api/stream/{id}` 是給播放用的，可能回低解析代理檔。兩個端點都用 `X-Arkiv-Source` 標頭說明送出的是 `original` 還是 `proxy`。

### Chat API — 素材庫 RAG 問答

你可以用自然語言詢問素材庫。分類器會把每個 prompt 交給五個 handler 其中之一：

| Intent | 範例 | 做什麼 |
|--------|------|--------|
| `compilation` | 「給我五月所有黃昏鏡頭」 | 語意搜尋 → 排序後的 scene 清單 |
| `refinement` | 「只要室內的」 | 在對話中對*上一輪結果*再篩選 |
| `similarity` | 「找跟 scene 42 類似的」 | 對參考鏡頭做向量最近鄰 |
| `analytics` | 「這個月總共拍了幾小時？」 | 對素材庫做統計查詢 |
| `general` | 「你能幫我做什麼？」 | 純 LLM 問答，不查庫 |

對話歷史（最近 10 則）會帶入每次後續回應，所以 `refinement` 是對上一輪傳回的結果做篩選。

**模型需求**：chat 用 `ARKIV_CHAT_MODEL`（預設 `qwen2.5:14b`）同時處理*意圖分類與回答* —— 一個 `ollama pull qwen2.5:14b` 就夠。只有當較小模型（例如 `qwen2.5:7b-instruct`）確實已裝在 Ollama 主機上時，才設 `ARKIV_INTENT_MODEL`。模型缺失時 `/api/chat` 會回清楚的「請 ollama pull …」訊息而非 500。

**回答的語言**：傳 `"lang": "en"` 以英文回答，`"lang": "zh-TW"` 以繁體中文回答（未傳時為繁體中文）。App 會傳送介面目前使用的語言。

**前置條件 —— 先 ingest + 建索引**：chat 查的是*已建索引*的素材庫，不是獨立聊天機器人。先 ingest 素材（Step 1）+ 跑 `python embed.py` 建索引（Step 2）再用 chat。`compilation` / `refinement` / `similarity` 需要向量索引；`analytics` 只要 ingest 過；`general` 是唯一空庫也能用的 intent。空庫 / 未建索引時 chat 不會報錯，只會回「找到 0 個」。

```bash
# 建立對話
curl -X POST http://localhost:8501/api/chat \
  -H "Authorization: Bearer $ARKIV_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "給我所有黃昏鏡頭"}'
# → {"conversation_id":"…", "assistant_text":"…", "scene_ids":[…], "intent":"compilation", …}

# 延續同一個對話 —— refinement 會對上一輪結果操作
curl -X POST http://localhost:8501/api/chat \
  -H "Authorization: Bearer $ARKIV_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "只要室內的", "conversation_id": "abc123"}'

# 把對話限定在特定 project
curl -X POST http://localhost:8501/api/chat -H "Authorization: Bearer $ARKIV_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "寬景鏡頭", "project_scope": ["client-acme"]}'
```

用 `GET /api/chat/history/{conversation_id}` 讀回歷史、`GET /api/chat/conversations` 列出對話（都需要 `chat_read`）。

## MCP on this computer（本機）

`mcp_server.py` 讓 AI 助理搜尋和閱讀你的素材庫：素材資料、場景、逐字稿、標籤、總數和曝光報告，只能讀、不能改。
它走 **stdio**：由 AI 工具自己啟動，不開連接埠，也不用 token。在 AI 工具的設定檔
（`claude_desktop_config.json`、`.mcp.json`）加上它之前，什麼都不會執行。
這一節適用於比 v1.11.0 新的版本。Mac 桌面 App 這樣寫：

```json
{
  "mcpServers": {
    "arkiv": {
      "command": "/Applications/arkiv.app/Contents/Resources/backend/python/bin/python3",
      "args": ["-B", "/Applications/arkiv.app/Contents/Resources/backend/src/mcp_server.py"],
      "env": {"ARKIV_PROJECT_ROOT": "/Users/you/your-library"}
    }
  }
}
```

`ARKIV_PROJECT_ROOT` 是要查的那個素材庫的資料夾，路徑要寫完整。桌面 App 自己的素材庫，Mac 在
`/Users/you/Library/Application Support/com.hevin.arkiv/arkiv`，Windows 在
`C:\\Users\\you\\AppData\\Local\\com.hevin.arkiv\\arkiv`（JSON 裡的反斜線要寫兩個）。
`-B` 讓 Python 不要把快取檔寫進 App 裡。其他安裝方式只差程式的兩個路徑：

| | `command` | `mcp_server.py` 所在的資料夾 |
|---|---|---|
| Windows 桌面 App（安裝檔 `.exe`） | `C:\\Users\\you\\AppData\\Local\\arkiv\\backend\\python\\python.exe` | `C:\\Users\\you\\AppData\\Local\\arkiv\\backend\\src` |
| 從原始碼安裝 | 虛擬環境裡的 `python` | arkiv 的資料夾 |

搜尋結果怎麼寫對上的地方：

| 欄位 | |
|---|---|
| `excerpt` | 對上的那一句 |
| `excerpt_source` | `transcript`（語音轉文字）或 `vision`（視覺模型看一格畫面寫的） |
| `match_start_s` | 那一句在第幾秒，從片頭算起 |
| `match_words` | 查詢的字裡，出現在那一句的。沒有這一欄，代表只是意思相近，不能當成真的拍到或講到 |

**完整路徑預設不附。** `path` 是素材在素材庫裡的相對路徑，搜尋和閱讀這樣就夠了。要讓助理把找到的片
交給 DaVinci Resolve 這類剪輯軟體，它得知道檔案在哪裡：開啟「設定 → 進階 → AI 助理（MCP）→ 在結果中附上完整路徑」，
搜尋結果、素材資料和清單就會多一個 `full_path`。資料夾名稱會跟著送到你用的 AI 服務。每個素材庫分開設定；下面的區網連線一律不附完整路徑。

## MCP over the LAN（區網連線）

預設的 MCP server 走 **stdio**，需要本機行程、也要能直接讀資料庫，兩者都過不了網路。
`mcp_http_server.py` 用 **HTTP/SSE** 提供同一組唯讀工具，讓另一台機器上的 client 也能查素材庫：

```bash
ARKIV_MCP_BIND=0.0.0.0 \
ARKIV_MCP_ALLOWED_HOSTS=192.168.1.50:8502 \
python mcp_http_server.py            # 或：docker compose 裡的 arkiv-mcp 服務
```

用 docker compose 時，連接埠預設只開在 `127.0.0.1`。要讓其他機器連得到，用
`ARKIV_BIND_HOST=0.0.0.0 docker compose up -d` 啟動。

MCP client 指向 `http://<host>:8502/sse`，帶 `Authorization: Bearer <token>` 標頭。
token 跟 REST API 用的是同一組，撤銷一個就全部失效。

> 🔴 **區網使用時 `ARKIV_MCP_ALLOWED_HOSTS` 不能省。** MCP SDK 內建 DNS rebinding 防護，
> 預設只允許 loopback，所以 `Host: 192.168.1.50:8502` 的請求會在進到 arkiv 之前就被回
> **421 Misdirected Request**。把 client 實際連的位址列進去即可；這些值是**加在** loopback
> 預設值上，`localhost` 照樣能用；設成 `*` 則整個關掉 host 檢查。
>
> 綁定位址預設是 `127.0.0.1` —— 把 MCP 端點開到網路上是一個決定，不是預設值。
