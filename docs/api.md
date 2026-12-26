# arkiv API — Authentication & Chat

> Day-2 material: get arkiv running and ingest some footage first (see the [README](../README.md)), then come back for the API.
> 繁體中文: [docs/api.zh-TW.md](api.zh-TW.md)

---

## API Authentication

All `/api/*` endpoints require a Bearer token with the correct scope. Scope-based tokens let you split a fleet by machine role: read-only review stations can use `videos_read` or `media_read`, ingest machines can use `ingest_write`, and admin machines can manage tokens.

First-time bootstrap:

```bash
export ARKIV_ADMIN_BOOTSTRAP_TOKEN=$(openssl rand -base64 32)
python server.py
```

On first startup, the server seeds a single `admin` token from that env var. Use it once to create per-machine tokens, then unset it and revoke the bootstrap token.

Create and manage tokens directly with the CLI:

```bash
python arkiv_token.py create --name "PC-dev" --scopes videos_read,videos_write --ip-allowlist 127.0.0.1/32,100.64.0.0/10 --expires-in 90
python arkiv_token.py list
python arkiv_token.py show <token-id>
python arkiv_token.py revoke <token-id>
```

Use the token in requests:

```bash
curl -H "Authorization: Bearer <token>" http://localhost:8501/api/media
```

Available scopes: `videos_read`, `videos_write`, `media_read`, `collections_read`, `collections_write`, `projects_read`, `projects_write`, `ingest_write`, `chat_read`, `chat_write`, `media_delete`, `admin`

`media_delete` is separate from `videos_write` and guards `DELETE /api/media/{id}` and `POST /api/media/bulk-delete`. Source files inside `PROJECT_ROOT` are moved to `.arkiv/trash`, not unlinked; files outside it are metadata-only.

`GET /api/media/{id}/original` (scope `videos_read`) returns the original file, or 404 when it is out of reach; it never returns a proxy. `GET /api/stream/{id}` is for playback and may return a low-resolution proxy. Both say what they sent in the `X-Arkiv-Source` header (`original` or `proxy`).

### Chat API — RAG over your video library

Ask natural-language questions about your archive. The classifier routes each prompt to one of five handlers:

| Intent | Example | What it does |
|--------|---------|--------------|
| `compilation` | "Give me all sunset shots from May" | Semantic search → ranked scene list |
| `refinement` | "Only the indoor ones" | Filters the *previous* result, in-conversation |
| `similarity` | "Similar to scene 42" | Vector nearest-neighbours to a reference clip |
| `analytics` | "How many hours did I shoot this month?" | Aggregate query over the library |
| `general` | "What can you help me with?" | Plain LLM chat, no search |

Conversation history (last 10 messages) is threaded into each follow-up, so `refinement` acts on what the previous turn returned.

**Model requirement:** chat uses `ARKIV_CHAT_MODEL` (default `qwen2.5:14b`) for *both* intent classification and answers — a single `ollama pull qwen2.5:14b` covers it. Only set `ARKIV_INTENT_MODEL` to a smaller model (e.g. `qwen2.5:7b-instruct`) if that model is actually installed on the Ollama host. If the model is missing, `/api/chat` returns a clear "run ollama pull …" message instead of a 500.

**Language of the answers:** send `"lang": "en"` for English or `"lang": "zh-TW"` for Traditional Chinese (the default when the field is missing). The app sends the language it is shown in.

**Prerequisite — ingest + index first:** chat queries your *indexed* library, not a standalone chatbot. Ingest media (Step 1) and build the index with `python embed.py` (Step 2) before chatting. `compilation` / `refinement` / `similarity` need the vector index; `analytics` needs ingested media only; `general` is the only intent that works on an empty library. On an empty/unindexed library chat does not error — it just returns "0 results".

```bash
# Create a conversation
curl -X POST http://localhost:8501/api/chat \
  -H "Authorization: Bearer $ARKIV_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "Give me all sunset shots"}'
# → {"conversation_id":"…", "assistant_text":"…", "scene_ids":[…], "intent":"compilation", "tokens_used":…, "latency_ms":…}

# Continue the same conversation — refinement acts on the prior result
curl -X POST http://localhost:8501/api/chat \
  -H "Authorization: Bearer $ARKIV_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "Only indoor ones", "conversation_id": "abc123"}'

# Scope a conversation to specific projects
curl -X POST http://localhost:8501/api/chat -H "Authorization: Bearer $ARKIV_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "wide establishing shots", "project_scope": ["client-acme"]}'
```

Read history with `GET /api/chat/history/{conversation_id}` and list conversations with `GET /api/chat/conversations` (both need `chat_read`).

## MCP on this computer

`mcp_server.py` lets an AI assistant search and read your library: clip details, scenes,
transcripts, tags, totals and the exposure report. It is read-only. It speaks **stdio**: the
AI client starts it itself, so there is no port and no token, and nothing runs until you add
it to that client's configuration (`claude_desktop_config.json`, `.mcp.json`). This section
is about versions newer than v1.11.0. With the desktop app on a Mac:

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

`ARKIV_PROJECT_ROOT` is the folder of the library it answers for, written out in full. The
desktop app's own library is `/Users/you/Library/Application Support/com.hevin.arkiv/arkiv`
on a Mac and `C:\\Users\\you\\AppData\\Local\\com.hevin.arkiv\\arkiv` on Windows (backslashes
are doubled in JSON). `-B` keeps Python from writing cache files into the app. For the other
ways to install arkiv, only the two paths to the program differ:

| | `command` | folder of `mcp_server.py` |
|---|---|---|
| Windows app (setup `.exe`) | `C:\\Users\\you\\AppData\\Local\\arkiv\\backend\\python\\python.exe` | `C:\\Users\\you\\AppData\\Local\\arkiv\\backend\\src` |
| from source | the `python` in your virtual environment | your arkiv folder |

What a search result says about the match:

| Field | |
|---|---|
| `excerpt` | the sentence that matched |
| `excerpt_source` | `transcript` (speech-to-text) or `vision` (what the vision model wrote about one frame) |
| `match_start_s` | when that is, in seconds from the start of the clip |
| `match_words` | the words of the query that are in it. Left out when there are none: the clip was found by meaning, which is no proof that it shows or says what was asked |

**Full paths are off by default.** `path` is relative to the library, which is enough to
search and to read. An assistant that is to hand a clip to an editor such as DaVinci Resolve
needs to know where the file is: turn on Settings → Advanced → AI assistants (MCP) →
"Include full paths in results", and search results, clip details and lists also carry
`full_path`. The folder names then go to the AI service you use. The setting belongs to one
library, and the LAN server below never sends full paths.

## MCP over the LAN

The default MCP server speaks **stdio**, which needs a local process and local access to
the database — neither of which crosses a network. `mcp_http_server.py` serves the same
read-only tools over **HTTP/SSE** so a client on another machine can query the library:

```bash
ARKIV_MCP_BIND=0.0.0.0 \
ARKIV_MCP_ALLOWED_HOSTS=192.168.1.50:8502 \
python mcp_http_server.py            # or: the arkiv-mcp service in docker compose
```

With docker compose, the ports are published on `127.0.0.1` by default. Start it with
`ARKIV_BIND_HOST=0.0.0.0 docker compose up -d` to make them reachable from other machines.

Point your MCP client at `http://<host>:8502/sse` with an `Authorization: Bearer <token>`
header. Tokens are the same ones the REST API uses, so revoking one revokes it everywhere.

> 🔴 **`ARKIV_MCP_ALLOWED_HOSTS` is not optional for LAN use.** The MCP SDK ships DNS
> rebinding protection with a loopback-only allow-list, so a request arriving as
> `Host: 192.168.1.50:8502` is refused with **421 Misdirected Request** before arkiv sees
> it. List the address your clients dial. Values are *added* to the loopback defaults, so
> `localhost` keeps working; `*` switches the host check off entirely.
>
> The bind address defaults to `127.0.0.1` — publishing an MCP endpoint to the network is
> a decision, not a default.
