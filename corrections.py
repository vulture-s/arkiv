"""Per-project correction dictionary — one dictionary, two application paths.

A correction rule (``{from, to, scope, pre, post}``) lives in
``PROJECT_ROOT/.arkiv/corrections.json`` (beside ``vocabulary.txt``). One
dictionary feeds two paths so a name like 富田→Furutech is maintained once:

  pre  — the ``to`` term enters the Whisper hotword list (``initial_prompt``),
         preventing the mis-hearing in *future* transcriptions. This is the
         FatSub "專有名詞" path; arkiv already hot-reloads ``vocabulary.txt``,
         so ``hotword_terms()`` just merges the dictionary's pre-terms in.

  post — ``from``→``to`` is applied to *already-stored* transcripts (batch
         recorrect). Fixes the entire NAS backlog's search recall in seconds
         without touching audio — the cheap, default, arkiv-native path
         (Phase 9.6b). Stronger than FatSub's search-replace, which only
         auto-applies to future clips; this rewrites the past library.

Why one dictionary instead of FatSub's two unrelated lists: a proper-noun fix
usually wants BOTH — feed the hotword AND repair the old clips. One row, two
switches (``pre`` / ``post``).

RP-4 discipline (no silent destruction): batch recorrect is preview-first
(``scan()`` lists every hit, writes nothing) and reversible (``apply()`` writes
a timestamped backup of the pre-correction transcript/segments/words before any
UPDATE; ``revert()`` restores it exactly).

Scope semantics (per rule, default ``global``):
  global — substring replace anywhere. The workhorse for distinctive multi-char
           renames (富田→Furutech). The dry-run preview is the safety net.
  word   — standalone occurrence only: the match must NOT be flanked by another
           CJK ideograph or word char on either side. The guard for short /
           ambiguous terms so a rule never bleeds into a longer word
           (e.g. a 松→鬆 rule must not touch 馬拉松 — the tag-dedup red line).
  line   — segment/line-initial only (after optional leading whitespace).

All operations target the ACTIVE project (``config.PROJECT_ROOT`` /
``db.get_conn()``), matching every other arkiv endpoint. Batch-targeting an
arbitrary project DB is deferred (no such entry point exists anywhere yet).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import config
from msgtext import Text

SCOPES = ("global", "word", "line")

# A "word"/"line" boundary char: another CJK ideograph or an ASCII word char.
# A match flanked by one of these is part of a longer token, so word-scope skips
# it. CJK range covers the common ideograph block qwen/Whisper emit.
_BOUNDARY = r"\w一-鿿"


def corrections_path() -> Path:
    """``PROJECT_ROOT/.arkiv/corrections.json`` for the active project."""
    return Path(config.PROJECT_ROOT) / ".arkiv" / "corrections.json"


def _backups_dir() -> Path:
    return Path(config.PROJECT_ROOT) / ".arkiv" / "corrections-backups"


# ── rule load / save / validate ──────────────────────────────────────────────

def _clean_rule(raw: Dict) -> Optional[Dict]:
    """Validate + normalize one raw rule. Returns None if unusable.

    A rule needs a non-empty ``from``; ``to`` may be empty (a deletion). ``scope``
    falls back to ``global``; ``pre`` defaults off (don't silently grow the
    hotword list), ``post`` defaults on (recorrect is the rule's main job).
    """
    if not isinstance(raw, dict):
        return None
    frm = raw.get("from")
    to = raw.get("to", "")
    if not isinstance(frm, str) or not frm:
        return None
    if not isinstance(to, str):
        return None
    scope = raw.get("scope", "global")
    if scope not in SCOPES:
        scope = "global"
    out = {
        "from": frm,
        "to": to,
        "scope": scope,
        "pre": bool(raw.get("pre", False)),
        "post": bool(raw.get("post", True)),
    }
    # Optional: when :func:`learn` last touched this rule (UTC ISO-8601). Drives
    # hotword priority (newest first) when the prompt budget can't fit them all.
    learned_at = raw.get("learned_at")
    if isinstance(learned_at, str) and learned_at:
        out["learned_at"] = learned_at
    return out


def load_rules_checked() -> Tuple[List[Dict], Optional[str]]:
    """Like :func:`load_rules`, but also says WHY the list is empty when the file
    exists and could not be used. A missing file is a genuinely empty dictionary
    (error None); an unreadable / corrupt one is not, and an editor that shows it
    as empty invites the user to save over it (audit 2026-10-09 K1)."""
    path = corrections_path()
    if not path.exists():
        return [], None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [], Text("無法讀取 corrections.json（{error}）",
                        error="{0}: {1}".format(type(exc).__name__, exc))
    raw_rules = data.get("rules") if isinstance(data, dict) else data
    if not isinstance(raw_rules, list):
        return [], Text("corrections.json 格式不正確：找不到 rules 清單")
    out = []
    for raw in raw_rules:
        rule = _clean_rule(raw)
        if rule is not None:
            out.append(rule)
    return out, None


def load_rules() -> List[Dict]:
    """Read + validate rules from ``corrections.json``. Missing / corrupt → []
    (non-fatal, matching ``vocabulary.txt`` tolerance — the ingest/hotword path
    must not fail on a bad dictionary). Editors use :func:`load_rules_checked`."""
    return load_rules_checked()[0]


def save_rules(rules: Iterable[Dict]) -> List[Dict]:
    """Validate + atomically write rules. Returns the cleaned list that was
    persisted (caller can echo it back)."""
    cleaned = [r for r in (_clean_rule(x) for x in rules) if r is not None]
    path = corrections_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Keep the previous dictionary (byte-for-byte, even if corrupt) one save
    # back: a PUT replaces the WHOLE file, so an editor that loaded the wrong
    # thing would otherwise destroy curated rules with no way back.
    if path.exists():
        # `.bak` is one generation deep, so a file that does not parse (a hand
        # edit with a stray comma — the case the editor warns about and still
        # lets you save over) would be lost on the SECOND save. Park it under a
        # name no later save overwrites (Claude review 1009 R1).
        if load_rules_checked()[1] is not None:
            from datetime import datetime
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            shutil.copy2(str(path), str(path.with_name(path.name + ".corrupt-" + stamp)))
        shutil.copy2(str(path), str(path.with_name(path.name + ".bak")))
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps({"version": 1, "rules": cleaned}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(path)  # atomic on POSIX + Windows
    return cleaned


# A hotword must be a proper noun / term, never a sentence: Whisper treats the
# initial_prompt as "the text that came before", so a sentence there is the kind
# of thing it will happily re-emit (prompt hallucination). Anything with sentence
# punctuation, a line break, more than a few space-separated words, or longer
# than this many characters is kept as a post (recorrect) rule only.
MAX_HOTWORD_CHARS = 16
_SENTENCE_PUNCT = set("。，、！？；：…「」『』,.!?;:\"\n\r\t")


def is_hotword_term(term: str) -> bool:
    """True if ``term`` is short and term-shaped enough to feed Whisper as a hotword."""
    if not isinstance(term, str):
        return False
    term = term.strip()
    if not term or len(term) > MAX_HOTWORD_CHARS:
        return False
    if any(ch in _SENTENCE_PUNCT for ch in term):
        return False
    return len(term.split()) <= 3


def hotword_terms() -> List[str]:
    """The ``to`` terms of rules with ``pre=True`` — merged into the Whisper
    hotword list by ``transcribe._custom_terms()``. De-duplicated.

    Order = priority when the prompt budget is short (``transcribe`` drops from
    the tail): rules carrying ``learned_at`` come first, newest first; rules
    without it (hand-written, older) follow in file order. Sentence-shaped
    ``to`` values are skipped even if flagged ``pre`` (see :func:`is_hotword_term`)."""
    rules = [r for r in load_rules() if r.get("pre") and is_hotword_term(r["to"])]
    stamped = sorted((r for r in rules if r.get("learned_at")),
                     key=lambda r: r["learned_at"], reverse=True)
    unstamped = [r for r in rules if not r.get("learned_at")]
    seen = set()
    out = []
    for r in stamped + unstamped:
        term = r["to"].strip()
        if term not in seen:
            seen.add(term)
            out.append(term)
    return out


def learn(frm: str, to: str, scope: str = "global") -> Dict:
    """"Fix it once, remember it": record one correction the user just made.

    Upserts the rule keyed on ``from`` (an existing rule for the same mis-hearing
    is updated, not duplicated), turns ``post`` on so the fix can be applied to the
    rest of the project, turns ``pre`` on when ``to`` is term-shaped so the NEXT
    transcription is prompted with it, and stamps ``learned_at`` (hotword
    priority). Returns ``{"rule", "created", "hotword"}``; raises ``ValueError``
    on an unusable rule."""
    from datetime import datetime, timezone
    frm = (frm or "").strip() if isinstance(frm, str) else ""
    to = to.strip() if isinstance(to, str) else None
    if not frm or to is None:
        raise ValueError(Text("規則的原文字不可空白，替換文字必須為文字格式"))
    if frm == to:
        raise ValueError(Text("規則的原文字與替換文字相同"))
    rules, load_error = load_rules_checked()
    if load_error is not None:
        # Same rule as the editor: never build a new dictionary on top of a file
        # we couldn't read — the save would silently drop every curated rule.
        raise ValueError(load_error)
    hotword = is_hotword_term(to)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    rule = {"from": frm, "to": to, "scope": scope if scope in SCOPES else "global",
            "pre": hotword, "post": True, "learned_at": stamp}
    created = True
    for i, r in enumerate(rules):
        if r["from"] == frm:
            rules[i] = rule  # same mis-hearing → update in place, no duplicate
            created = False
            break
    else:
        rules.append(rule)
    saved = save_rules(rules)
    persisted = next(r for r in saved if r["from"] == frm)
    return {"rule": persisted, "created": created, "hotword": hotword}


# ── correction application (pure, testable) ──────────────────────────────────

def _apply_rule(text: str, rule: Dict) -> Tuple[str, int]:
    """Apply one rule to one text blob. Returns ``(new_text, n_hits)``."""
    frm, to, scope = rule["from"], rule["to"], rule.get("scope", "global")
    if not text or not frm or frm == to:
        return text, 0
    if scope == "global":
        n = text.count(frm)
        return (text.replace(frm, to), n) if n else (text, 0)
    if scope == "word":
        pat = re.compile(
            r"(?<![" + _BOUNDARY + r"])" + re.escape(frm) + r"(?![" + _BOUNDARY + r"])"
        )
    else:  # line — segment/line-initial, after optional leading whitespace
        pat = re.compile(r"(?m)^([ \t]*)" + re.escape(frm))
    matches = pat.findall(text)
    if not matches:
        return text, 0
    if scope == "line":
        new = pat.sub(lambda m: m.group(1) + to, text)
    else:
        new = pat.sub(to, text)
    return new, len(matches)


def apply_rules_to_text(text: str, rules: Iterable[Dict]) -> Tuple[str, int]:
    """Apply every (post) rule in order. Returns ``(new_text, total_hits)``."""
    total = 0
    for rule in rules:
        text, n = _apply_rule(text, rule)
        total += n
    return text, total


def _correct_segments(segments_json: Optional[str], rules: List[Dict]) -> Tuple[Optional[str], int]:
    """Apply rules to each segment's ``text`` field, preserving timestamps.
    Returns ``(new_json_or_unchanged, hits)``. Malformed JSON is left untouched."""
    if not segments_json:
        return segments_json, 0
    try:
        segs = json.loads(segments_json)
    except ValueError:
        return segments_json, 0
    if not isinstance(segs, list):
        return segments_json, 0
    hits = 0
    changed = False
    for seg in segs:
        if isinstance(seg, dict) and isinstance(seg.get("text"), str):
            new_text, n = apply_rules_to_text(seg["text"], rules)
            if n:
                seg["text"] = new_text
                hits += n
                changed = True
    if not changed:
        return segments_json, 0
    return json.dumps(segs, ensure_ascii=False), hits


def _correct_words(words_json: Optional[str], rules: List[Dict]) -> Tuple[Optional[str], int]:
    """Whole-token rename in ``words_json`` only — replace a word token that
    EXACTLY equals a rule's ``from`` (after strip). Multi-token names (富田 split
    across tokens) are deliberately left as-is: the handoff blesses words_json as
    "近似可接受", and a partial token rewrite would corrupt the timing array.
    Search/SRT use transcript+segments, not words, so this is cosmetic."""
    if not words_json:
        return words_json, 0
    try:
        words = json.loads(words_json)
    except ValueError:
        return words_json, 0
    if not isinstance(words, list):
        return words_json, 0
    # exact whole-token map from rules (later rule wins, matching ordered apply)
    swap = {}
    for r in rules:
        swap[r["from"]] = r["to"]
    hits = 0
    changed = False
    for w in words:
        if isinstance(w, dict) and isinstance(w.get("word"), str):
            key = w["word"].strip()
            if key in swap and swap[key] != w["word"].strip():
                # preserve surrounding whitespace the tokenizer kept
                w["word"] = w["word"].replace(key, swap[key])
                hits += 1
                changed = True
    if not changed:
        return words_json, 0
    return json.dumps(words, ensure_ascii=False), hits


# ── DB-facing scan / apply / revert ──────────────────────────────────────────

def _iter_transcribed():
    """Yield ``(id, filename, transcript, segments_json, words_json)`` for every
    media row with a non-empty transcript in the active project DB."""
    import db
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT id, filename, transcript, segments_json, words_json "
            "FROM media WHERE transcript IS NOT NULL AND transcript != ''"
        ).fetchall()
    for row in rows:
        yield row


def scan(rules: Optional[List[Dict]] = None) -> Dict:
    """Dry-run preview. Counts hits per rule and per media WITHOUT writing.
    Hit count is measured on the transcript blob (what search matches on)."""
    rules = [r for r in (rules if rules is not None else load_rules()) if r.get("post")]
    per_rule = {i: 0 for i in range(len(rules))}
    affected = []  # [{id, filename, hits, samples:[{rule, before, after}]}]
    for row in _iter_transcribed():
        transcript = row["transcript"] or ""
        media_hits = 0
        samples = []
        for i, rule in enumerate(rules):
            _, n = _apply_rule(transcript, rule)
            if n:
                per_rule[i] += n
                media_hits += n
                samples.append({"from": rule["from"], "to": rule["to"], "count": n})
        if media_hits:
            affected.append({
                "id": row["id"],
                "filename": row["filename"],
                "hits": media_hits,
                "rules": samples,
            })
    return {
        "rules": [
            {"from": rules[i]["from"], "to": rules[i]["to"],
             "scope": rules[i]["scope"], "hits": per_rule[i]}
            for i in range(len(rules))
        ],
        "media_affected": len(affected),
        "total_hits": sum(per_rule.values()),
        "affected": affected,
    }


def _write_backup(rows: List[Dict], rules: List[Dict]) -> str:
    """Persist pre-correction state of the affected rows. Returns backup name.

    Each row also records the clip's stored `path`. `media.id` has no
    AUTOINCREMENT, so a deleted clip's id is handed to the next ingest; without
    the path, `revert` would write this clip's transcript onto that newcomer."""
    import time
    rows = _with_paths(rows)
    name = "recorrect-{0}.json".format(time.strftime("%Y%m%dT%H%M%S", time.gmtime()))
    bdir = _backups_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    payload = {
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "rules": rules,
        "media": rows,
    }
    path = bdir / name
    # if two applies land in the same second, suffix to avoid clobbering a backup
    n = 1
    while path.exists():
        path = bdir / name.replace(".json", "-{0}.json".format(n))
        n += 1
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path.name


def _with_paths(rows: List[Dict]) -> List[Dict]:
    """Fill in `path` for rows that lack it (retranscribe-all passes id-only rows)."""
    missing = [r["id"] for r in rows if isinstance(r, dict) and "id" in r and not r.get("path")]
    if not missing:
        return rows
    import db
    with db.get_conn() as conn:
        found = {}
        for i in range(0, len(missing), 500):
            chunk = missing[i:i + 500]
            for r in conn.execute(
                "SELECT id, path FROM media WHERE id IN ({0})".format(",".join("?" * len(chunk))),
                chunk,
            ).fetchall():
                found[r[0]] = r[1]
    out = []
    for r in rows:
        if isinstance(r, dict) and "id" in r and not r.get("path") and found.get(r["id"]):
            r = dict(r, path=found[r["id"]])
        out.append(r)
    return out


def apply(rules: Optional[List[Dict]] = None) -> Dict:
    """Apply post-rules to transcript + segments_json (+ whole-token words_json)
    for every affected media, in ONE transaction. Writes a backup of the
    pre-correction state first (RP-4 reversibility). Returns a summary including
    the backup name to feed ``revert()``."""
    import db
    rules = [r for r in (rules if rules is not None else load_rules()) if r.get("post")]
    if not rules:
        return {"media_updated": 0, "total_hits": 0, "backup": None, "rule_count": 0}

    backup_rows = []   # pre-correction snapshot
    updates = []       # (id, new_transcript, new_segments, new_words)
    total_hits = 0
    for row in _iter_transcribed():
        new_t, n_t = apply_rules_to_text(row["transcript"] or "", rules)
        new_s, n_s = _correct_segments(row["segments_json"], rules)
        new_w, _n_w = _correct_words(row["words_json"], rules)
        if n_t or n_s:  # transcript or segments changed → this row is affected
            backup_rows.append({
                "id": row["id"],
                "transcript": row["transcript"],
                "segments_json": row["segments_json"],
                "words_json": row["words_json"],
            })
            updates.append((row["id"], new_t, new_s, new_w))
            total_hits += n_t

    if not updates:
        return {"media_updated": 0, "total_hits": 0, "backup": None,
                "rule_count": len(rules)}

    backup_name = _write_backup(backup_rows, rules)
    with db.get_conn() as conn:
        conn.executemany(
            "UPDATE media SET transcript=?, segments_json=?, words_json=? WHERE id=?",
            [(t, s, w, mid) for (mid, t, s, w) in updates],
        )
    return {
        "media_updated": len(updates),
        "total_hits": total_hits,
        "backup": backup_name,
        "rule_count": len(rules),
    }


def list_backups() -> List[str]:
    """Backup names, newest first."""
    bdir = _backups_dir()
    if not bdir.exists():
        return []
    return sorted((p.name for p in bdir.glob("recorrect-*.json")), reverse=True)


def revert(backup_name: Optional[str] = None) -> Dict:
    """Restore transcript/segments/words from a backup (latest if unspecified).
    Exact inverse of the UPDATE ``apply()`` performed."""
    import db
    backups = list_backups()
    if not backups:
        return {"restored": 0, "backup": None, "error": "no backups"}
    name = backup_name or backups[0]
    path = _backups_dir() / name
    if not path.exists() or name not in backups:
        return {"restored": 0, "backup": None, "error": "backup not found"}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"restored": 0, "backup": name, "error": "backup unreadable"}
    media = payload.get("media", [])
    # fable-audit round-5 #14: restore lang too, but tolerate OLD backups that predate
    # the lang field — COALESCE(?, lang) keeps the current lang when the backup has
    # none, instead of nulling/guessing it (codex footgun). retranscribe-all backups
    # now carry lang; correction-apply backups don't (apply never changes lang), so
    # COALESCE leaves lang untouched there — correct in both cases.
    entries = [m for m in media if isinstance(m, dict) and "id" in m]
    rows = []
    skipped = []
    with db.get_conn() as conn:
        current = {}
        ids = [m["id"] for m in entries]
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in conn.execute(
                "SELECT id, path FROM media WHERE id IN ({0})".format(",".join("?" * len(chunk))),
                chunk,
            ).fetchall():
                current[r[0]] = r[1]
        for m in entries:
            # A backup that recorded the clip's path only restores onto that same
            # clip: the id alone may now belong to a different one (no AUTOINCREMENT).
            # Backups from before paths were recorded can't be checked and keep the
            # old id-only behaviour rather than becoming un-revertable.
            if m.get("path") and current.get(m["id"]) != m["path"]:
                skipped.append(m["id"])
                continue
            rows.append((m.get("transcript"), m.get("segments_json"), m.get("words_json"),
                         m.get("lang"), m["id"]))
        if rows:
            conn.executemany(
                "UPDATE media SET transcript=?, segments_json=?, words_json=?, "
                "lang=COALESCE(?, lang) WHERE id=?",
                rows,
            )
    return {"restored": len(rows), "backup": name, "skipped": skipped}
