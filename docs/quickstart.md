# arkiv — Quickstart

> ← [回產品頁](index.html)

**Offload the card, and it goes through every clip for you. When you're ready to cut, one sentence finds the shot.**

arkiv attaches AI metadata (transcript, vision tags, atmosphere, edit position) to your footage and surfaces clips via natural-language search in Chinese, Japanese, or English.

---

## 5 steps to first search

**Step 1 — Install dependencies (macOS)**

```bash
brew install python ffmpeg ollama
```

Linux / Windows: see [install.md](install.md).

**Step 2 — Clone and set up**

```bash
git clone https://github.com/vulture-s/arkiv.git && cd arkiv
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -c constraints.txt
pip install mlx-whisper          # Apple Silicon
# pip install faster-whisper torch  # NVIDIA GPU
```

**Step 3 — Pull Ollama models**

```bash
ollama pull bge-m3               # required
ollama pull qwen2.5vl:7b         # optional: vision tags
ollama pull qwen2.5:14b          # optional: transcript polish
```

**Step 4 — Ingest media**

```bash
python ingest.py --dir /path/to/footage
python embed.py
```

**Step 5 — Search**

```bash
uvicorn server:app --host 0.0.0.0 --port 8501
# Open http://localhost:8501
```

---

## Verify setup

```bash
python health.py   # all required checks should PASS
```

---

## Links

- [Full install guide](install.md) — Linux, Windows, Docker
- [FAQ](faq.md) — common questions
- [Architecture](architecture-anti-hallucination-guard.md) — Whisper 4-layer guard

---

*Source-available under the [PolyForm Perimeter License 1.0.1](../LICENSE) — arkiv is free
to use for any purpose, commercial work included, and what you make with it is yours without
restriction; the one prohibited use is providing others with a competing product.
Self-hosted, no cloud, no telemetry.*
