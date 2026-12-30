from __future__ import annotations

import hashlib
import os
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).parent

# Backend product version. Keep in sync with the release tag + frontend
# version.js at release time. Served by GET /api/version and included in
# GET /api/health so a user/support can identify the build.
VERSION = "1.11.0"

# Codex Round-2 audit (J3): without bounds, ARKIV_PROXIES_DIR=/etc would have
# arkiv write generated proxy mp4 files into /etc on every HEVC ingest. Same
# risk for THUMBNAILS_DIR / CHROMA_PATH / DB_PATH (any operator-tunable
# writable path). Hard-fail when env override resolves under a system root.
_POSIX_SYSTEM_DENYLIST = (
    "/etc", "/usr", "/bin", "/sbin", "/sys", "/proc", "/dev",
    "/var/log", "/var/run", "/Library", "/System",
    "/private/etc", "/private/var/log", "/private/var/run",
)
# Windows system roots — same intent (never let an env override clobber the OS).
_WINDOWS_SYSTEM_DENYLIST = (
    r"C:\Windows", r"C:\Program Files", r"C:\Program Files (x86)", r"C:\ProgramData",
)
_SYSTEM_DIR_DENYLIST = _WINDOWS_SYSTEM_DENYLIST if os.name == "nt" else _POSIX_SYSTEM_DENYLIST


def _is_under(child: Path, prefix: str) -> bool:
    """True if `child` is at/under `prefix`. Uses os.path.normcase so the match is
    case-insensitive on Windows (C:\\WINDOWS == C:\\Windows) and separator-normal."""
    try:
        c = os.path.normcase(os.path.normpath(str(child)))
        p = os.path.normcase(os.path.normpath(str(Path(prefix))))
    except (TypeError, ValueError):
        return False
    return c == p or c.startswith(p + os.sep)


def _validate_writable_path(path: Path, env_var: str) -> Path:
    canonical = path.expanduser().resolve()
    for prefix in _SYSTEM_DIR_DENYLIST:
        if _is_under(canonical, prefix):
            raise ValueError(
                f"{env_var} 不可指向系統目錄：{canonical}（matched {prefix}; denylist={_SYSTEM_DIR_DENYLIST}）"
            )
    return path


# Codex Round-2 audit (J5): a malicious ARKIV_OLLAMA_URL like
# http://169.254.169.254/latest/meta-data/ would have arkiv server proxy cloud
# metadata queries on every embed / vision call (SSRF). Restrict to http/https
# + reject link-local. Tailscale 100.x is intentionally allowed (Ollama on NAS).
def _validate_http_url(url: str, env_var: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"{env_var} 必須是 http/https scheme：{url!r}")
    host = parsed.hostname or ""
    if host.startswith("169.254.") or host == "0.0.0.0":
        raise ValueError(
            f"{env_var} 不可指向 link-local / cloud metadata 位址：{url!r}"
        )
    return url


# Phase 8.0c: PROJECT_ROOT = single source of truth. 4 storage paths
# default to PROJECT_ROOT/.arkiv/<xxx>; explicit ARKIV_<X>_PATH env still
# overrides per-path. Before 8.0c, defaults were BASE_DIR/xxx so "moving
# PROJECT_ROOT" left thumbnails/proxies stranded at install location —
# the 2026-05-15 thumbnails→NAS symlink workaround was a band-aid for
# exactly this gap (server.py:70 also hardcoded ROOT, fixed in 2026-05-21).
PROJECT_ROOT = _validate_writable_path(
    Path(os.getenv("ARKIV_PROJECT_ROOT", str(BASE_DIR))), "ARKIV_PROJECT_ROOT"
)
_ARKIV_DIR = PROJECT_ROOT / ".arkiv"
_ASCMHL_DIR = PROJECT_ROOT / "ascmhl"
# The Tauri sidecar writes the backend's stdout/stderr here (src-tauri/src/main.rs);
# GET /api/logs/tail reads it for the in-app "Report a problem". Not created here —
# under bare uvicorn PROJECT_ROOT falls back to BASE_DIR and the dir simply won't exist.
LOGS_DIR = PROJECT_ROOT / "logs"

DB_PATH = _validate_writable_path(
    Path(os.getenv("ARKIV_DB_PATH", str(_ARKIV_DIR / "project.db"))), "ARKIV_DB_PATH"
)
CHROMA_PATH = _validate_writable_path(
    Path(os.getenv("ARKIV_CHROMA_PATH", str(_ARKIV_DIR / "chroma_db"))), "ARKIV_CHROMA_PATH"
)
THUMBNAILS_DIR = _validate_writable_path(
    Path(os.getenv("ARKIV_THUMBNAILS_DIR", str(_ARKIV_DIR / "thumbnails"))), "ARKIV_THUMBNAILS_DIR"
)
PROXIES_DIR = _validate_writable_path(
    Path(os.getenv("ARKIV_PROXIES_DIR", str(_ARKIV_DIR / "proxies"))), "ARKIV_PROXIES_DIR"
)
# Phase 14.5: trash (recycle bin) for deleted media originals — a destructive
# delete moves the source file here instead of unlinking, so a mistaken removal
# is recoverable for ARKIV_TRASH_TTL_DAYS days.
TRASH_DIR = _ARKIV_DIR / "trash"
# Extra filesystem roots the delete endpoint is permitted to physically remove
# files from (comma-separated). Empty by default → only PROJECT_ROOT is allowed,
# so offload cold-storage / external-absolute / federated paths are metadata-only.
MEDIA_ROOTS = [
    p.strip() for p in os.getenv("ARKIV_MEDIA_ROOTS", "").split(",") if p.strip()
]
TRASH_TTL_DAYS = int(os.getenv("ARKIV_TRASH_TTL_DAYS", "30"))
# Waveform cache lives under BASE_DIR/waveforms (see routers/media.py waveform);
# kept here so delete + prune can clean it by media id.
WAVEFORMS_DIR = BASE_DIR / "waveforms"
# Colour tables made from the published log curves (color_profiles.py) and the timings of
# the last import (ingest.py). Both used to go beside the code. That folder cannot be
# written to in an .msi install, when the app runs straight from the .dmg, or for anybody
# but the person who installed it: there every S-Log3 clip failed to import, and a finished
# import ended with an error. On a Mac a new file in it also breaks the app's signature.
# Nothing writes below BASE_DIR any more (tests/test_program_folder_stays_untouched.py).
LUTS_DIR = _ARKIV_DIR / "luts"
IMPORT_TIMINGS_PATH = _ARKIV_DIR / "bench_ingest.json"
# Reviewed library tag alias map (tag_aliases.py) + its proposal staging file.
# Plain JSON in the project data dir — reviewable, version-controllable, per-project.
TAG_ALIASES_PATH = _ARKIV_DIR / "tag_aliases.json"
TAG_ALIASES_PROPOSED_PATH = _ARKIV_DIR / "tag_aliases.proposed.json"
# Per-project smart-collection definitions (collection_defs.py) + proposal staging.
# Same shape of contract as the alias pair above: plain JSON the operator can read,
# diff and hand-edit. This is where a project gets the topical collections PR #92
# had to delete from the shipped defaults — scoped to the project that wants them,
# so one shoot's vocabulary can never classify another's.
COLLECTIONS_PATH = _ARKIV_DIR / "collections.json"
COLLECTIONS_PROPOSED_PATH = _ARKIV_DIR / "collections.proposed.json"

# Auth bootstrap (auth-tokens-1b handover).
ARKIV_ADMIN_BOOTSTRAP_TOKEN = os.getenv("ARKIV_ADMIN_BOOTSTRAP_TOKEN", "").strip()
# Phase 16.1: when set, access tokens are stored as HMAC-SHA256(key, token)
# instead of bare SHA-256. Dual-read keeps existing sha256 tokens valid and
# upgrades them on next use. Keep this key safe — losing it invalidates every
# HMAC token (re-mint required), the same failure mode as losing the DB.
ARKIV_TOKEN_HMAC_KEY = os.getenv("ARKIV_TOKEN_HMAC_KEY", "").strip()


def proxy_path_for(media_id: int, abs_source_path: str) -> Path:
    # media_id alone is not enough — a proxies/ dir copied between
    # installations would serve another user's content for the same id.
    # Scoping by a hash of the absolute source path makes collisions
    # across machines impossible.
    digest = hashlib.sha1(str(abs_source_path).encode("utf-8")).hexdigest()[:10]
    return PROXIES_DIR / f"{media_id}_{digest}.mp4"

# ── Ollama ───────────────────────────────────────────────────────────────────
OLLAMA_URL = _validate_http_url(
    # 127.0.0.1, not localhost: on Windows `localhost` resolves to ::1 first and Ollama
    # listens on IPv4 only, so every call paid a ~2 s IPv6 connect timeout before the
    # fallback (measured 2026-10-22: /api/tags 2.2 s → instant). Same server elsewhere.
    os.getenv("ARKIV_OLLAMA_URL", "http://127.0.0.1:11434"), "ARKIV_OLLAMA_URL"
)
ARKIV_CHAT_MODEL = os.getenv("ARKIV_CHAT_MODEL", "qwen2.5:14b")
# Intent classification reuses the chat model by default so a single
# `ollama pull` covers chat end-to-end. Override with a smaller/faster model
# (e.g. qwen2.5:7b-instruct) only if it is actually installed on the host.
ARKIV_INTENT_MODEL = os.getenv("ARKIV_INTENT_MODEL", ARKIV_CHAT_MODEL)
OLLAMA_CHAT_MODEL = os.getenv(
    "ARKIV_OLLAMA_CHAT_MODEL",
    ARKIV_CHAT_MODEL,
)
OLLAMA_EMBED_MODEL = os.getenv(
    "ARKIV_OLLAMA_EMBED_MODEL",
    os.getenv("ARKIV_EMBED_MODEL", "bge-m3"),
)
# Default vision model. qwen2.5-vl:7b, NOT qwen3-vl:8b: Qwen3-VL's vision path
# (DeepStack / interleaved-MRoPE) is 7-8x slower than Qwen2.5-VL under Ollama and
# frequently offloads the vision encoder to CPU — measured ~60s/frame vs ~8s/frame
# on an M2 Max for the same frames (Ollama issues #12854 / #12882 / #14548). At
# ~2000 frames that's the difference between ~33h and ~4.4h, at comparable tag
# quality. Override with ARKIV_OLLAMA_VISION_MODEL=qwen3-vl:8b for the higher
# ceiling once Ollama fixes the regression.
OLLAMA_VISION_MODEL = os.getenv(
    "ARKIV_OLLAMA_VISION_MODEL",
    os.getenv("ARKIV_VISION_MODEL", "qwen2.5vl:7b"),
)
EMBED_MODEL = OLLAMA_EMBED_MODEL
VISION_MODEL = OLLAMA_VISION_MODEL

# Lighter model retried on frames the primary leaves empty (issue #48 vision
# resilience). Configurable, and skipped gracefully when not installed (the frame
# is left empty for a later --vision-only retry) instead of erroring per frame.
# install.sh pulls it so the fallback path works out of the box. Previously this
# was hardcoded — and inconsistently: ingest used minicpm-v, the server used
# moondream2, and install.sh pulled neither, so every fresh install's fallback
# 404'd silently.
OLLAMA_VISION_FALLBACK_MODEL = os.getenv(
    "ARKIV_OLLAMA_VISION_FALLBACK_MODEL", "minicpm-v:latest"
)
VISION_FALLBACK_MODEL = OLLAMA_VISION_FALLBACK_MODEL

# Optional OpenAI-compatible vision server (blank = Ollama, the default). When set,
# primary frame descriptions go to {base}/chat/completions instead of Ollama's
# /api/generate. Measured 2026-12-10 on an M2 Max: the same Qwen3-VL-8B (4-bit)
# served by mlx-vlm answers in 3–7 s/frame vs 54–245 s/frame under Ollama (the
# regression above), and in two 20-frame side-by-sides it misread fewer frames than
# qwen2.5vl:7b. Apple-Silicon only for MLX — but any OpenAI-compatible server works
# (mlx-vlm `python -m mlx_vlm.server`, LM Studio, llama.cpp server), which is why
# this is a URL and not an "MLX" switch. The model name comes from vision.model.
# The fallback model (above) always runs on Ollama.
VISION_BASE_URL = os.getenv("ARKIV_VISION_BASE_URL", "").strip().rstrip("/")

# Cap the vision model's context window so it fits in GPU VRAM. qwen3-vl's
# default context balloons the model to ~28 GB, which on a 12 GB GPU (e.g.
# RTX 4070) offloads ~75% to CPU and drops vision to minutes/frame. 16384 is
# large enough to hold a 720p frame's image tokens + prompt + response without
# truncating perception, while keeping the model fully resident on GPU
# (~9.4 GB) → seconds/frame. Raise for bigger frames; lower if VRAM-starved.
def _read_vision_num_ctx() -> int:
    """Parse ARKIV_OLLAMA_VISION_NUM_CTX, falling back to the default on a
    missing / non-integer / non-positive value so a malformed env var can't
    crash import or silently load the vision model with an unusable context."""
    raw = os.getenv("ARKIV_OLLAMA_VISION_NUM_CTX", "16384")
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return 16384
    return val if val > 0 else 16384


OLLAMA_VISION_NUM_CTX = _read_vision_num_ctx()


# Caption line width, in CJK units (a Latin char counts as 1/3). 14 is the
# Netflix zh-Hant spec and subtitle.wrap()'s own default. It used to be hard-coded
# in four places — the engine's default, the CLI flag, and two call sites — which
# is three chances to disagree.
def _read_subtitle_max_cjk() -> int:
    raw = os.getenv("ARKIV_SUBTITLE_MAX_CJK", "14")
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return 14
    return val if 8 <= val <= 40 else 14


SUBTITLE_MAX_CJK = _read_subtitle_max_cjk()


# Quiet recordings lose whole passages before whisper ever sees them: VAD reads a
# low-level track as silence and drops it. Normalising was supposed to fix that,
# gated on a measured level so healthy audio is left alone.
#
# **Measured 2026-08-28 on 13 clips that all sit below the gate — and it does not
# do that. Default is now OFF.**
#
#   8 identical with and without · 5 WORSE with it · 0 better
#
# The three quietest clips in the sample (-55.0, -39.9, -39.7 dB) — precisely
# where recovering lost speech was the whole point — produced nothing either way.
# Where it changed the answer it added text rather than recovering it: one clip
# went from 3 segments to 10 by repeating the same sentence three times, another
# grew a segment sitting at 0.04 of the clip's peak, and one produced a DIFFERENT
# transcript on two runs of the same input (`謝謝大家` then `感謝觀看` — the model
# generating, not transcribing) while the un-normalised run was identical both
# times. One clip lost a real line to it.
#
# The mechanism is the one the old comment already named as the risk: dynaudnorm
# lifts the noise floor, VAD then keeps far more audio (measured 7% → 22% on one
# clip), and whisper hallucinates over the extra. The -30 dB gate does not prevent
# that, because the material this fires on IS mostly noise floor — in one library
# 42 of 51 clips sit below the gate, so it was the common path, not a rescue.
#
# The code stays and the env var turns it back on: 13 clips from two libraries is
# not every kind of audio, and the premise may hold for material this sample does
# not contain. What is not defensible is shipping it ON by default on evidence
# that never showed a single recovery.
AUDIO_NORMALISE = os.getenv("ARKIV_AUDIO_NORMALISE", "0").strip().lower() not in ("0", "false", "no", "off")
AUDIO_NORMALISE_BELOW_DB = float(os.getenv("ARKIV_AUDIO_NORMALISE_BELOW_DB", "-30"))

def _detect_exiftool() -> str:
    """Resolve ExifTool binary path via fallback chain.

    Priority: ARKIV_EXIFTOOL_PATH env > shutil.which('exiftool') > common
    per-platform install paths. Returns "exiftool" literal as last resort
    so subprocess fails loudly (WinError 2 / FileNotFoundError).

    Background: winget/scoop/chocolatey on Windows don't add ExifTool to
    PATH by default. Before this, fresh PC install would silent-skip every
    exiftool_extract() call.
    """
    import shutil as _shutil

    env_val = os.getenv("ARKIV_EXIFTOOL_PATH")
    if env_val:
        return env_val

    which = _shutil.which("exiftool")
    if which:
        return which

    candidates = [
        # Windows
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "ExifTool" / "exiftool.exe",
        Path("C:/Program Files/exiftool/exiftool.exe"),
        Path("C:/ProgramData/chocolatey/bin/exiftool.exe"),
        Path(os.environ.get("USERPROFILE", "")) / "scoop" / "shims" / "exiftool.exe",
        Path("C:/Strawberry/perl/bin/exiftool.bat"),  # Strawberry Perl install
        # macOS
        Path("/opt/homebrew/bin/exiftool"),
        Path("/usr/local/bin/exiftool"),  # Intel brew / Linux manual / Arch / NixOS
        # Linux
        Path("/usr/bin/exiftool"),  # apt default
        Path.home() / ".local" / "bin" / "exiftool",  # pipx / user install
    ]
    for c in candidates:
        try:
            if c.exists():
                return str(c)
        except OSError:
            continue

    return "exiftool"


EXIFTOOL_PATH = _detect_exiftool()


def _is_app_exec_alias(p: str) -> bool:
    """True if `p` is a Windows App Execution Alias / WinGet 'Links' shim.

    Those are reparse points (not real .exe files); launching one from a
    non-interactive session (headless service / SSH) raises [WinError 448]
    "cannot be performed on a file with a user-mapped section open". We must
    skip them and resolve a real binary instead.
    """
    low = p.replace("\\", "/").lower()
    return "/winget/links/" in low or "/microsoft/windowsapps/" in low


def _detect_ffmpeg_tool(tool: str, env_var: str) -> str:
    """Resolve an ffmpeg-family binary (``ffmpeg`` / ``ffprobe``).

    Priority: ``ARKIV_<TOOL>_PATH`` env > ``shutil.which()`` (skipping App
    Execution Alias shims) > common per-platform install paths > the literal
    name (so subprocess fails loudly with WinError 2 / FileNotFoundError).

    Background: on Windows, ``winget install`` exposes ffmpeg as an App
    Execution Alias under ``WinGet\\Links`` / ``WindowsApps``. Those raise
    [WinError 448] when launched from a non-interactive session, so every
    headless / SSH ingest died at the first ``ffprobe`` probe. Preferring a
    real .exe (Gyan full build, choco, scoop) fixes headless ingest while
    leaving interactive runs and macOS/Linux (where ``which`` already returns a
    real path) unchanged.
    """
    import shutil as _shutil

    env_val = os.getenv(env_var)
    if env_val:
        return env_val

    which = _shutil.which(tool)
    if which and not _is_app_exec_alias(which):
        return which

    candidates = []
    localappdata = os.environ.get("LOCALAPPDATA", "")
    if localappdata:
        pkgs = Path(localappdata) / "Microsoft" / "WinGet" / "Packages"
        try:
            # versioned dir → glob; newest first
            candidates += sorted(
                pkgs.glob("Gyan.FFmpeg*/ffmpeg-*/bin/{0}.exe".format(tool)),
                reverse=True,
            )
        except OSError:
            pass
    candidates += [
        # Windows
        Path("C:/ffmpeg/bin/{0}.exe".format(tool)),
        Path("C:/ProgramData/chocolatey/bin/{0}.exe".format(tool)),
        Path(os.environ.get("USERPROFILE", "")) / "scoop" / "shims" / "{0}.exe".format(tool),
        # macOS
        Path("/opt/homebrew/bin/{0}".format(tool)),
        Path("/usr/local/bin/{0}".format(tool)),
        # Linux
        Path("/usr/bin/{0}".format(tool)),
    ]
    for c in candidates:
        try:
            if c.exists():
                return str(c)
        except OSError:
            continue

    # Last resort: the literal name. NEVER the alias shim even if `which` found
    # one — handing back a known-bad WinGet/WindowsApps reparse point would
    # re-trigger [WinError 448] headless. The bare name defers to runtime PATH
    # resolution (which may surface a real binary the import-time scan missed)
    # and otherwise fails loudly via the caller (probe() now reports the error).
    return tool


FFMPEG_PATH = _detect_ffmpeg_tool("ffmpeg", "ARKIV_FFMPEG_PATH")

# Ignore the container's rotation metadata (display matrix / tags.rotate).
#
# Cameras write that flag from an orientation sensor, and the sensor can be
# wrong — a body on a gimbal, or pointed steeply up/down, can record a 90°
# flag over footage that is already correctly framed landscape. Honouring it
# then rotates good footage into a sideways, pillarboxed mess, and because the
# swap happens at ingest every downstream artifact inherits it: stored
# width/height, thumbnails, the frames vision reads, and proxies. Nothing
# errors — the vision descriptions come back plausible-sounding for a sideways
# image, so the damage is invisible in the data.
#
# Off by default: genuinely vertical footage exists and its flag is correct.
# Turn it on per-ingest for a shoot you have confirmed is mis-flagged.
IGNORE_ROTATION = os.getenv("ARKIV_IGNORE_ROTATION", "0").lower() in ("1", "true", "yes")
FFPROBE_PATH = _detect_ffmpeg_tool("ffprobe", "ARKIV_FFPROBE_PATH")

import platform as _plat

_IS_MLX = _plat.system() == "Darwin" and _plat.machine() == "arm64"

# Proxy generation (D3). PROXY_HEIGHT = the browser-playback proxy's height (the
# resolution selector in Settings drives this once wired). PROXY_HWDECODE_DEFAULT:
# use Apple Silicon VideoToolbox for hardware DECODE of the 4K source — that decode
# is the proxy bottleneck, NOT the 720p encode (measured on M2 Max: 26% wall / 59%
# CPU off a 140 Mbps 4K clip; the videotoolbox *encoder* was slower and far larger,
# so encode stays libx264). Defaults on for arm64 macOS, off elsewhere; the encoder
# retries in software if a source's codec/pix_fmt isn't hardware-decodable.
PROXY_HEIGHT = int(os.getenv("ARKIV_PROXY_HEIGHT", "720"))
# Issue #558: whether ingest Phase 3 builds browser-playback proxies at all.
#   auto  = today's behaviour — every clip a browser cannot decode gets one.
#   never = skip Phase 3. For a library only watched where the original plays
#           (the macOS app / Safari decode HEVC), proxies are pure cost: measured
#           ~5 h and ~9 GB on 871 phone clips, half of the whole ingest.
# A per-library override lives in settings (`ingest.proxies`), and `ingest.py
# --proxies` / `--skip-proxies` beats both. An unrecognised value falls back to
# auto: a typo must not be the thing that silently stops proxies being built.
PROXIES_MODES = ("auto", "never")
PROXIES_MODE = os.getenv("ARKIV_PROXIES", "auto").strip().lower()
if PROXIES_MODE not in PROXIES_MODES:
    PROXIES_MODE = "auto"
# Editing proxy (editor_proxy.py): ProRes Proxy written to <source dir>/Proxy/ for
# the NLE. Separate from PROXY_HEIGHT on purpose — the browser proxy wants small,
# an editing proxy wants enough picture to cut on. Never upscales.
EDITOR_PROXY_HEIGHT = int(os.getenv("ARKIV_EDITOR_PROXY_HEIGHT", "1080"))
_hwd = os.getenv("ARKIV_PROXY_HWDECODE", "auto").strip().lower()
PROXY_HWDECODE_DEFAULT = _IS_MLX if _hwd in ("", "auto") else _hwd in ("1", "true", "yes", "on")

_DEFAULT_WHISPER = "mlx-community/whisper-large-v3-turbo" if _IS_MLX else "large-v3-turbo"
WHISPER_MODEL = os.getenv("ARKIV_WHISPER_MODEL", _DEFAULT_WHISPER)

# Speaker diarization (A4) — attach a speaker_id to each transcript segment via
# the speaker-align package. OFF by default: it needs the optional speaker-align
# (+ pyannote) install and a HuggingFace token, and it roughly doubles transcribe
# time. When off, transcription is byte-for-byte unchanged. Soft dependency —
# transcribe.py degrades to no speaker_id if speaker-align/pyannote/token is absent.
_diar = os.getenv("ARKIV_DIARIZATION_ENABLED", "").strip().lower()
DIARIZATION_ENABLED = _diar in ("1", "true", "yes", "on")
PYANNOTE_TOKEN = os.getenv("ARKIV_PYANNOTE_TOKEN", "").strip()

# Silero's own default. Exposed because it is the one VAD knob that changes BOTH
# what audio reaches whisper and the offset map used to put its timestamps back on
# the media timeline — so changing it invalidates timings stored under the old
# value. Deliberately not a whisper-guard layer key: those layers are a benchmark
# ladder that gets serialised into run snapshots, and this is an operator override.
VAD_THRESHOLD = float(os.getenv("ARKIV_VAD_THRESHOLD", "0.5"))

WHISPER_GUARD_DEFAULT_MODE = 4
WHISPER_GUARD_LAYERS = {
    0: {
        "name": "0 baseline",
        "model": "medium",
        "beam_size": 1,
        "language_hint": None,
        "vad_enabled": True,
        "condition_on_previous_text": True,
        "compression_ratio_threshold": None,
        "logprob_threshold": None,
        "llm_polish": False,
        "llm_model": None,
        "mlx_whisper": {
            "path_or_hf_repo": "mlx-community/whisper-medium",
            "beam_size": 1,
            "condition_on_previous_text": True,
            "compression_ratio_threshold": None,
            "logprob_threshold": None,
        },
        "whisperx": {
            "batch_size": 16,
            "beam_size": 1,
            "condition_on_previous_text": True,
            "compression_ratio_threshold": None,
            "log_prob_threshold": None,
        },
    },
    1: {
        "name": "1 +large-v3-turbo",
        "model": "large-v3-turbo",
        "beam_size": 1,
        "language_hint": None,
        "vad_enabled": True,
        "condition_on_previous_text": True,
        "compression_ratio_threshold": None,
        "logprob_threshold": None,
        "llm_polish": False,
        "llm_model": None,
        "mlx_whisper": {
            "path_or_hf_repo": "mlx-community/whisper-large-v3-turbo",
            "beam_size": 1,
            "condition_on_previous_text": True,
            "compression_ratio_threshold": None,
            "logprob_threshold": None,
        },
        "whisperx": {
            "batch_size": 16,
            "beam_size": 1,
            "condition_on_previous_text": True,
            "compression_ratio_threshold": None,
            "log_prob_threshold": None,
        },
    },
    2: {
        "name": "2 +zh hint",
        "model": "large-v3-turbo",
        "beam_size": 5,
        "language_hint": "zh",
        "vad_enabled": True,
        "condition_on_previous_text": True,
        "compression_ratio_threshold": None,
        "logprob_threshold": None,
        "llm_polish": False,
        "llm_model": None,
        "mlx_whisper": {
            "path_or_hf_repo": "mlx-community/whisper-large-v3-turbo",
            "beam_size": 5,
            "condition_on_previous_text": True,
            "compression_ratio_threshold": None,
            "logprob_threshold": None,
        },
        "whisperx": {
            "batch_size": 16,
            "beam_size": 5,
            "condition_on_previous_text": True,
            "compression_ratio_threshold": None,
            "log_prob_threshold": None,
        },
    },
    3: {
        "name": "3 +anti-hallucination",
        "model": "large-v3-turbo",
        "beam_size": 5,
        "language_hint": "zh",
        "vad_enabled": True,
        "condition_on_previous_text": False,
        "compression_ratio_threshold": 2.4,
        "logprob_threshold": -1.0,
        "llm_polish": False,
        "llm_model": None,
        "mlx_whisper": {
            "path_or_hf_repo": "mlx-community/whisper-large-v3-turbo",
            "beam_size": 5,
            "condition_on_previous_text": False,
            "compression_ratio_threshold": 2.4,
            "logprob_threshold": -1.0,
        },
        "whisperx": {
            "batch_size": 16,
            "beam_size": 5,
            "condition_on_previous_text": False,
            "compression_ratio_threshold": 2.4,
            "log_prob_threshold": -1.0,
        },
    },
    4: {
        "name": "4 +LLM polish",
        "model": "large-v3-turbo",
        "beam_size": 5,
        "language_hint": "zh",
        "vad_enabled": True,
        "condition_on_previous_text": False,
        "compression_ratio_threshold": 2.4,
        "logprob_threshold": -1.0,
        "llm_polish": True,
        "llm_model": "qwen2.5:14b",
        "mlx_whisper": {
            "path_or_hf_repo": "mlx-community/whisper-large-v3-turbo",
            "beam_size": 5,
            "condition_on_previous_text": False,
            "compression_ratio_threshold": 2.4,
            "logprob_threshold": -1.0,
        },
        "whisperx": {
            "batch_size": 16,
            "beam_size": 5,
            "condition_on_previous_text": False,
            "compression_ratio_threshold": 2.4,
            "log_prob_threshold": -1.0,
        },
    },
}

CUSTOM_VOCABULARY = os.getenv("ARKIV_CUSTOM_VOCABULARY", "")
FILTER_WORDS = os.getenv("ARKIV_FILTER_WORDS", "")


def _default_vocab_file() -> str:
    """PROJECT_ROOT/.arkiv/vocabulary.txt when present, else ''."""
    try:
        cand = _ARKIV_DIR / "vocabulary.txt"
        return str(cand) if cand.exists() else ""
    except OSError:
        return ""


# Optional newline-delimited vocabulary file (one hotword/term per line; blank
# lines and '#' comments ignored). Lets editors keep a long persistent jargon /
# name list (people, places, product names) instead of cramming a single env
# var — the wordlist workflow FatSub validated with Taiwanese editors. Terms are
# merged with (and appended after) the comma-separated ARKIV_CUSTOM_VOCABULARY.
VOCABULARY_FILE = os.getenv("ARKIV_VOCABULARY_FILE", "") or _default_vocab_file()

# Default to loopback: the safe posture is "nobody can reach it unless the owner
# opts in". Binding 0.0.0.0 exposes the API to the whole LAN/tailnet, where the
# access token becomes the only thing between a caller and full admin — that is a
# deliberate decision (`ARKIV_HOST=0.0.0.0`), not a default. The packaged desktop
# app already binds 127.0.0.1 explicitly (src-tauri/src/main.rs); this makes the
# same choice the default for every other entry point.
HOST = os.getenv("ARKIV_HOST", "127.0.0.1")
PORT = int(os.getenv("ARKIV_PORT", "8501"))

# --- Phase 11.5 resource-aware pipeline ---
# Backpressure trigger: ingest waits when memory pressure exceeds this fraction
# (GPU VRAM % on nvidia, unified-memory % on Apple Silicon). Clamped to (0, 1].
try:
    GPU_MEM_THRESHOLD = float(os.getenv("ARKIV_GPU_MEM_THRESHOLD", "0.8"))
except ValueError:
    GPU_MEM_THRESHOLD = 0.8
if not (0.0 < GPU_MEM_THRESHOLD <= 1.0):
    GPU_MEM_THRESHOLD = 0.8
# A/B-tuned in Phase 11.5d (live GPU). Default 1 = no Ollama-side parallelism.
try:
    OLLAMA_NUM_PARALLEL = max(1, int(os.getenv("OLLAMA_NUM_PARALLEL", "1")))
except ValueError:
    OLLAMA_NUM_PARALLEL = 1
# Client-side: how many vision requests describe_frames keeps in flight. This is
# NOT Ollama's server setting above (that one is read by `ollama serve`, not by
# arkiv). Default 1 = the original strictly serial loop. Opt-in: 2 against a
# server at NUM_PARALLEL=1 measured +26% frames/min on a dedicated M2 Max server
# (docs/bench/2026-10-17-ollama-num-parallel-ab.md), but a re-measure through
# describe_frames on an everyday server saw no gain (#555) — raise it only after
# timing it on your own machine. Clamped to [1, 8] by vision.py.
try:
    VISION_CONCURRENCY = max(1, int(os.getenv("ARKIV_VISION_CONCURRENCY", "1")))
except ValueError:
    VISION_CONCURRENCY = 1

def discover_projects():
    from projects import discover_projects as _discover_projects

    return _discover_projects()


COLLECTION_NAME = "media_assets"
EMBED_DIM = 1024  # bge-m3 default; informational only — ChromaDB infers dim from first vector

# ── Vector backend selection (向量庫整併 / pgvector consolidation) ──────────────
# "chroma" (default) = per-install ChromaDB at CHROMA_PATH — existing behavior,
# fully non-breaking. "pg" = shared NAS pgvector-rag store (24/7 always-on),
# letting arkiv/media/OpenClaw converge onto one vector DB instead of scattered
# per-machine chroma dirs. DSN carries the password — supply it via env, never
# hardcode. Fails loud at import if pg is selected without a DSN.
VECTOR_BACKEND = os.getenv("ARKIV_VECTOR_BACKEND", "chroma").strip().lower()
if VECTOR_BACKEND not in ("chroma", "pg"):
    raise ValueError(
        f"ARKIV_VECTOR_BACKEND must be 'chroma' or 'pg', got {VECTOR_BACKEND!r}"
    )
ARKIV_PG_DSN = os.getenv("ARKIV_PG_DSN", "").strip()
if VECTOR_BACKEND == "pg" and not ARKIV_PG_DSN:
    raise ValueError(
        "ARKIV_VECTOR_BACKEND=pg requires ARKIV_PG_DSN "
        "(e.g. postgresql://rag:PASSWORD@100.64.0.10:5433/rag)"
    )

# ── Ingest 的兩道截止線（見 ingest_budget.py 的完整推導）─────────────────────
# 係數來自 2026-09-06 的 200 支現場實測迴歸（n=33）：單檔秒 ≈ 5.0 + 5.6 × 幀數，
# R² = 0.88。⚠️ M2 Max + qwen2.5vl:7b 上量的，換機器要重新量 —— 所以可用環境變數覆寫。
def _ingest_num(name, default, lo=None):
    """Read a tuning constant without letting a typo take down the process.

    These are bare `float(os.getenv(...))` at import time, and every module in
    the codebase imports config — so `ARKIV_INGEST_BUDGET_FLOOR=30m` does not
    produce a bad budget, it produces an API that will not start, with a
    ValueError from config.py as the only clue. This file already solves that
    three other ways (see _read_vision_num_ctx / _read_subtitle_max_cjk / the
    GPU_MEM_THRESHOLD try-except); this matches them.

    `lo` also guards the values that are nonsense rather than unparseable:
    a BUDGET_FACTOR below 1.0 makes the budget smaller than the estimate it is
    supposed to be a safety margin over.
    """
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        print("[config] {0}={1!r} is not a number — using {2}".format(name, raw, default))
        return default
    if lo is not None and v < lo:
        print("[config] {0}={1} below the {2} floor — using {2}".format(name, v, lo))
        return lo
    return v


INGEST_PER_FILE_SECONDS = _ingest_num("ARKIV_INGEST_PER_FILE_SECONDS", 5.0, lo=0.0)
INGEST_PER_FRAME_SECONDS = _ingest_num("ARKIV_INGEST_PER_FRAME_SECONDS", 5.6, lo=0.0)
# 語音辨識：每秒素材要幾秒（顯示卡上的量級；改用 CPU 時的 1.22 由下面的係數吸收）。
INGEST_TRANSCRIBE_RTF = _ingest_num("ARKIV_INGEST_TRANSCRIBE_RTF", 0.15, lo=0.0)
# 60 秒以上的片會整支解碼兩次（找硬切、找溶接）。RTX 4070 的 PC 上，60 秒的
# 4K60 10-bit 素材在 frames 這一步花了 66 秒 —— 兩次合計約 1.1 倍片長。
INGEST_DECODE_RTF = _ingest_num("ARKIV_INGEST_DECODE_RTF", 1.1, lo=0.0)
# 載入語音辨識和視覺模型，一次匯入只付一次。
INGEST_MODEL_LOAD_SECONDS = _ingest_num("ARKIV_INGEST_MODEL_LOAD_SECONDS", 300, lo=0.0)
# 預算 = 模型載入 + 估值 × 這個係數。估值不是死線，這個結果才是。
# 4 倍而不是 2 倍：卡住由 stall 抓，預算只擋「永遠跑不完」，所以要容得下慢四倍的電腦。
INGEST_BUDGET_FACTOR = _ingest_num("ARKIV_INGEST_BUDGET_FACTOR", 4.0, lo=1.0)
# 下限：模型暖機一次就 ~100 秒，沒有下限的話最小的匯入反而最容易被誤殺。
INGEST_BUDGET_FLOOR_SECONDS = _ingest_num("ARKIV_INGEST_BUDGET_FLOOR", 1800, lo=0.0)
# 可以沉默多久才算卡住。整支解碼、逐句辨識、逐幀分析時 ingest.py 會報平安
# （liveness.py），但 mlx / whisperx 的辨識是一次不透明呼叫，仍然完全不出聲；
# 最慢的實測 RTF 是 1.22 —— 門檻要隨最長的素材放大。
INGEST_STALL_FLOOR_SECONDS = _ingest_num("ARKIV_INGEST_STALL_FLOOR", 600, lo=0.0)
INGEST_STALL_RTF = _ingest_num("ARKIV_INGEST_STALL_RTF", 1.3, lo=0.0)
