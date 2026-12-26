"""Media route group (R5-25 / round-5 #51 router split).

The clip-centric surface: the media list (`/api/media` — filtered/sorted/paginated
+ the semantic/SQL search branches), the single-record detail, and the per-clip
sub-resources (waveform, scenes, chapters, rating, tags, remotion-props,
single-clip retranscribe, transcript archive + activate, retry-vision).

Route ORDER matters here: `/api/media/pool` and `/api/media/position/{media_id}`
are declared BEFORE the dynamic `/api/media/{media_id}` — otherwise the typed-int
`{media_id}` route shadows the literal `pool` segment (media_id="pool" → 422).

The two bulk-fetch helpers this group shares with the search group live in the
leaf module mediarecords.py; path resolution in pathres.py; the ?ids= parser in
reqopts.py — all imported directly, no server import, no cycle. `BASE_DIR`
(config) replaces server.ROOT for the waveform cache dir.
"""
import json
import logging as _logging
import math
import os
import re as _re
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from apimsg import ApiError
from pydantic import BaseModel, field_validator, model_validator

import commands
import config
import corrections
import db
import framelines
import media_delete
import mediatypes
import progress
import search_syntax
import tag_quality
import transcript_compare
import transcript_time
from auth import require_scopes
from config import BASE_DIR
from mediarecords import _get_light_records_by_ids, _get_tags_bulk
from pathres import (_display_path, _proxy_ready, _resolve_frame,
                     _resolve_media_path, _resolve_record, editor_proxy_for)
from reqopts import _parse_ids_query
from scenes import _scenes_payload
from state import (_acquire_ingest_slot, _release_ingest_slot,
                   transcribe_jobs, vision_jobs)
from webguard import _assert_same_site

router = APIRouter()


# ── Models ───────────────────────────────────────────────────────────────────

class RatingUpdate(BaseModel):
    # Constrain to the stored vocabulary (or None to clear) — an arbitrary string
    # used to be persisted verbatim, corrupting rating stats and sort buckets.
    rating: Optional[Literal["good", "ng", "review"]] = None
    note: Optional[str] = None


class InOutUpdate(BaseModel):
    # Per-clip IN/OUT trim points in SECONDS (or None to clear). An arbitrary
    # NaN/inf/negative value would corrupt the export math downstream, so reject it.
    in_point: Optional[float] = None
    out_point: Optional[float] = None

    @field_validator("in_point", "out_point")
    @classmethod
    def _finite_nonneg(cls, v):
        if v is None:
            return v
        if not math.isfinite(v) or v < 0:
            raise ValueError("trim point must be a finite, non-negative number of seconds")
        return v


class CameraUpdate(BaseModel):
    # Per-clip multicam annotation (A-cam): which physical camera (camera_id,
    # e.g. "A"/"B"/"cam1") and its framing (angle, e.g. "wide"/"CU"). Free-form
    # editorial labels — a multicam rig's labelling convention is the operator's,
    # not ours — so validated only for sanity (trimmed + bounded). A blank string
    # normalizes to None, i.e. clears the mark, same as an explicit null.
    camera_id: Optional[str] = None
    angle: Optional[str] = None

    @field_validator("camera_id", "angle")
    @classmethod
    def _clean_label(cls, v):
        if v is None:
            return v
        v = v.strip()
        if not v:
            return None
        if len(v) > 64:
            raise ValueError("label too long (max 64 chars)")
        return v


class TagCreate(BaseModel):
    name: str
    # Public callers may not mint 'auto' tags — those are owned by the vision
    # pipeline and wiped on re-ingest, so a client-supplied source='auto' tag
    # would silently vanish. Force 'manual'.
    source: Literal["manual"] = "manual"

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str) -> str:
        # strip control chars (newlines etc.), collapse whitespace, reject empty,
        # cap length — an empty/whitespace/control-char/huge tag used to be stored.
        cleaned = " ".join("".join(c for c in (v or "") if c == " " or ord(c) >= 0x20 and c not in "\x7f").split())
        if not cleaned:
            raise ValueError("tag name must not be empty")
        if len(cleaned) > 100:
            raise ValueError("tag name too long (max 100)")
        return cleaned


class IdentityCreate(BaseModel):
    """A6 manual person annotation. Both times omitted/null = the whole clip;
    otherwise BOTH are required and start_s < end_s (seconds, finite, >= 0)."""
    name: str
    start_s: Optional[float] = None
    end_s: Optional[float] = None

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str) -> str:
        return db.normalize_identity_name(v)

    @field_validator("start_s", "end_s")
    @classmethod
    def _finite_nonneg_time(cls, v):
        if v is None:
            return v
        if not math.isfinite(v) or v < 0:
            raise ValueError("time must be a finite number >= 0")
        return float(v)

    @model_validator(mode="after")
    def _range(self):
        if (self.start_s is None) != (self.end_s is None):
            raise ValueError("start_s and end_s go together (both null = whole clip)")
        if self.start_s is not None and not self.start_s < self.end_s:
            raise ValueError("start_s must be < end_s")
        return self


class RetranscribeRequest(BaseModel):
    language: str = "zh"

    # audit M23: an arbitrary string used to flow straight into whisper → 500
    # with raw str(e) leaked to the client + a polluted lang column on partial
    # writes. Accept ISO-639-shaped codes only (whisper's set is 2-3 letters).
    @field_validator("language")
    @classmethod
    def _check_language(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if not _re.fullmatch(r"[a-z]{2,3}", v):
            raise ValueError("language must be a 2-3 letter ISO-639 code (e.g. 'zh', 'en')")
        return v


class ActivateLangRequest(BaseModel):
    lang: str


# audit H14: ext buckets mirror db._build_filter_clause's media_type sets so the
# search branch applies the SAME filter the SQL (non-search) path does. R5-24:
# both now come from the shared mediatypes source, so they can't drift apart.
_VIDEO_EXTS = mediatypes.VIDEO_EXT
_AUDIO_EXTS = mediatypes.AUDIO_EXT
_IMAGE_EXTS = mediatypes.IMAGE_EXT


@router.get("/api/media/position/{media_id}")
def media_position(
    media_id: int,
    sort: str = "date",
    lang: Optional[str] = None,
    rating: Optional[str] = None,
    media_type: Optional[str] = None,
    _tok: dict = Depends(require_scopes("videos_read")),
):
    """Find the row offset of a media item in the current sort/filter view."""
    filters = {}
    if lang:
        filters["lang"] = lang
    if rating:
        filters["rating"] = rating
    if media_type:
        filters["media_type"] = media_type
    where, params = db._build_filter_clause(**filters)
    order = db.SORT_MAP.get(sort, "id")
    # audit L12: single window-function query instead of fetching the whole view
    # into Python; and a clip NOT in the current view now says so explicitly
    # (in_view=false) instead of a fake offset 0 that is indistinguishable from
    # genuinely being first. offset stays 0 in that case so the existing UI
    # fallback (jump to page 0) keeps working.
    with db.get_conn() as conn:
        row = conn.execute(
            f"SELECT pos FROM (SELECT id, ROW_NUMBER() OVER (ORDER BY {order}) - 1 AS pos "
            f"FROM media WHERE {where}) ranked WHERE id = ?",
            (*params, media_id),
        ).fetchone()
    if row is None:
        return {"id": media_id, "offset": 0, "in_view": False}
    return {"id": media_id, "offset": row["pos"], "in_view": True}


@router.get("/api/media/pool")
def media_pool(
    _tok: dict = Depends(require_scopes("videos_read")),
):
    """Lightweight full list for left sidebar media pool — grouped by folder.

    Carries `shot_date` (when it was SHOT), not `processed_at` (when it was
    ingested). The two are not interchangeable and the difference is not
    academic: measured on a real 62-clip library, 55 of the 56 dated clips were
    shot in a different year than they were ingested — the same measurement that
    settled it for the shoot-date facet below. An editor scanning a pool wants
    the day the camera rolled.

    `shot_date` is already the normalised ISO form of `creation_date`
    (`db.normalise_shot_date`), and it is None when the date could not be read
    rather than a plausible-looking guess — so an undated clip stays visibly
    undated instead of being filed under a year nobody verified.
    """
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT id, filename, ext, duration_s, rating, path, shot_date "
            "FROM media ORDER BY path, filename"
        ).fetchall()
    items = []
    for r in rows:
        p = r["path"] or ""
        # Use parent directory name as folder; skip generic names like "reels"
        parts = p.replace("\\", "/").rstrip("/").split("/")
        folder = parts[-2] if len(parts) >= 2 else ""
        if folder.lower() in ("reels", "clips", "raw", "media", "footage"):
            folder = parts[-3] if len(parts) >= 3 else folder
        items.append({
            "id": r["id"],
            "filename": r["filename"],
            "ext": r["ext"],
            "duration_s": r["duration_s"],
            "rating": r["rating"],
            "folder": folder,
            # None when the clip carries no readable shoot date — the caller
            # renders that as unknown, it does not fall back to ingest time.
            "shot_date": r["shot_date"],
        })
    return {"items": items, "total": len(items)}


@router.get("/api/media/facets/shoot-date")
def shoot_date_facets(
    _tok: dict = Depends(require_scopes("videos_read")),
):
    """Year buckets — each carrying its shoot days — for browsing footage by when it
    was SHOT.

    Grouped on `creation_date` (EXIF CreateDate / XAVC sidecar), not `processed_at`.
    The two are not interchangeable: measured on a real 62-clip library, 55 of the 56
    dated clips were shot in a different year than they were ingested, and every row
    shares one `processed_at` year — so a facet built on the ingest date collapses to
    a single bucket and answers a question nobody asked.

    `unknown` is reported explicitly rather than omitted: 6 of those 62 clips carry no
    readable shoot date, and a facet whose counts don't reconcile with the library
    total is the kind of silent gap that reads as "nothing there".

    Each year also carries its `days` (newest first), filterable via `?shot_date=`.
    The year alone is too coarse to be the answer for the workflow that asked for
    this — footage shot across one season lands in a single bucket — and the days
    come free, since establishing the year already required normalising every row.
    """
    return db.get_shoot_date_facets()


def _attach_descriptions(records) -> dict:
    """`description`: one sentence of what the vision model saw, for the card. Absent
    on a clip that was never analysed. Returns all the sentences of these clips."""
    lines = framelines.lines_by_media([rec["id"] for rec in records])
    for rec in records:
        text = framelines.card_line(lines.get(rec["id"], ()), rec.get("duration_s"))
        if text:
            rec["description"] = text
    return lines


def _frame_match(rec, line, words=()) -> dict:
    """What a result shows for one frame: its sentence, the query's words in it, its
    picture and its time."""
    found = {"excerpt": line.text}
    if words:
        found["match_words"] = list(words)
    if line.thumb:
        found["match_thumbnail_path"] = _display_path(line.thumb)
    if (rec.get("ext") or "").lower() not in _IMAGE_EXTS:    # a still has no time to go to
        found["match_start_s"] = round(line.t, 2)
    return found


def _spoken_matches(items, semantic, q) -> dict:
    """{media id: (fields, whether the query itself is said there)} for the results
    that have a place in their transcript: where the query is said, or where the
    passage begins that matched by meaning. One query for the page."""
    passages = {mid: hit["excerpt"] for mid, hit in semantic.items()
                if hit.get("chunk_type") == "transcript" and hit.get("excerpt")}
    by_passage = [rec["id"] for rec in items if rec["id"] in passages]
    others = [rec["id"] for rec in items if rec["id"] not in passages]
    with db.get_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, transcript, segments_json FROM media "
            "WHERE id IN ({0}) OR (id IN ({1}) AND transcript LIKE ?)".format(
                ",".join("?" * len(by_passage)), ",".join("?" * len(others))),
            by_passage + others + ["%{0}%".format(q)],
        ).fetchall()]
    out = {}
    for row in rows:
        text = row["transcript"] or ""
        begins = transcript_time.find_text(text, passages.get(row["id"]))
        # Said in that passage or later, else said anywhere, else the passage itself.
        at = transcript_time.find_text(text, q, begins or 0)
        if at is None and begins:
            at = transcript_time.find_text(text, q)
        said = at is not None
        if not said:
            at = begins
        if at is None:
            continue
        found = {"excerpt": transcript_time.passage(text, at)}
        if said:
            found["match_words"] = [q]
        t = transcript_time.locate(text, row["segments_json"], at)
        if t is not None:
            found["match_start_s"] = round(t, 2)
        out[row["id"]] = (found, said)
    return out


def _attach_matches(items, lines, semantic, q):
    """Say what each result matched and where in the clip that is: `excerpt` is the
    sentence, `match_start_s` its time, `match_thumbnail_path` the picture it is
    about, `match_words` the query's words in it.

    The query's own words come first, said or described; when both, whichever the
    index matched. Then the passage that matched by meaning, then a sentence with
    most of the query's words. What is left was found by meaning alone, and picking
    its sentence costs an embedding per sentence: `match_pending` tells the page to
    ask for it (/api/media/match-lines) when the row comes into view. A result found
    by its file name or by a tag somebody typed has no place in the clip: no time."""
    try:
        spoken = _spoken_matches(items, semantic, q)
    except Exception as exc:  # a timestamp is a convenience; the results must still return
        _logging.getLogger(__name__).warning("match time lookup failed: %s", exc)
        spoken = {}
    asked = q.lower()
    for rec in items:
        mid = rec["id"]
        by_passage = semantic.get(mid, {}).get("chunk_type") == "transcript"
        passage, said = spoken.get(mid, (None, False))
        seen = framelines.words_match(q, lines.get(mid, ()))
        share = seen.score if seen else 0
        if not by_passage:
            rec["excerpt"] = rec.get("description") or rec["excerpt"]
        if said and (by_passage or share < 1):
            rec.update(passage)
        elif share == 1 or (share >= framelines.WORDS_DECIDE and not passage):
            rec.update(_frame_match(rec, seen.line, seen.words))
        elif passage:
            rec.update(passage)
        elif mid in semantic and not by_passage and lines.get(mid):
            named = asked in (rec.get("filename") or "").lower() or any(
                asked in tag["name"].lower() for tag in rec["tags"] if tag["source"] == "manual")
            if len(lines[mid]) == 1:
                rec.update(_frame_match(rec, lines[mid][0]))
            elif not named:
                rec["match_pending"] = True


@router.get("/api/media")
def list_media(
    offset: int = 0,
    limit: int = 50,
    sort: str = "date",
    lang: Optional[str] = None,
    rating: Optional[str] = None,
    media_type: Optional[str] = None,
    shot_year: Optional[str] = None,
    shot_date: Optional[str] = None,
    q: Optional[str] = None,
    ids: Optional[str] = None,
    _tok: dict = Depends(require_scopes("videos_read")),
):
    """List media with filters, sorting, and pagination."""
    # Clamp pagination: a negative limit becomes SQLite LIMIT -1 (unbounded full
    # dump) and a huge limit blows up the vector-search n_results.
    limit = max(1, min(500, limit))
    offset = max(0, offset)
    # Deep-link from chat: #/main-live?ids=2,5,9 shows EXACTLY the relevant clips
    # chat returned (a filtered subset), in order. _parse_ids_query raises 400 on
    # malformed ids and returns None when no filter is requested (absent/empty ?ids=,
    # same convention as the export endpoints); [] means "filter, but no rows". Cap
    # so a huge ?ids can't unbound the batched fetch (H16).
    id_list = _parse_ids_query(ids)
    if id_list is not None:
        records = _get_light_records_by_ids(id_list[:500])
        for rec in records:
            _resolve_record(rec)
        tags_by_id = _get_tags_bulk([rec["id"] for rec in records])
        for rec in records:
            rec["tags"] = tags_by_id.get(rec["id"], [])
        _attach_descriptions(records)
        return {"items": records, "total": len(records), "search": True}
    # `camera:a7s3 tag:海邊 …` in the search box → typed filters (search_syntax).
    # `q` is narrowed to the free text; the filters become one SQL predicate that
    # both legs below must satisfy, so they cannot drift apart.
    conditions: list = []
    cond_ids = None
    parsed = None
    if q:
        try:
            q, conditions = search_syntax.parse(q)
        except search_syntax.QueryError as exc:
            raise HTTPException(422, str(exc))
        parsed = search_syntax.describe(q, conditions)
        if conditions:
            with db.get_conn() as conn:
                cond_ids = search_syntax.matching_ids(conn, conditions)
    if q or conditions:
        search_warning = None
        import vectordb as vdb
        # audit M19: search MUST paginate correctly. `total` is the STABLE number
        # of matches (independent of `offset`), and only the requested page's light
        # records are returned. SEARCH_CAP bounds the candidate set so a huge
        # ?offset can't inflate the vector scan / SQL table scan (audit H13-class
        # DoS); hits past 2000 are noise anyway.
        SEARCH_CAP = 2000

        def _passes_filters(rec: dict) -> bool:
            if cond_ids is not None and rec["id"] not in cond_ids:
                return False
            # Applied to the ENRICHED record (which has real lang/rating), not the
            # raw vector hit — vectordb results carry no `rating`, so filtering on
            # them dropped every semantic hit under `rating=good` and silently fell
            # through to an unfiltered SQL LIKE (H8).
            if lang and rec.get("lang") != lang:
                return False
            rv = rec.get("rating")
            if rating == "unrated" and rv is not None:
                return False
            if rating and rating != "unrated" and rv != rating:
                return False
            # audit H14: media_type was silently ignored on the search branch
            # (?q=...&media_type=video still returned audio). Mirror the SQL
            # path's ext buckets.
            ext = (rec.get("ext") or "").lower()
            if media_type == "video" and ext not in _VIDEO_EXTS:
                return False
            if media_type == "audio" and ext not in _AUDIO_EXTS:
                return False
            if media_type == "image" and ext not in _IMAGE_EXTS:
                return False
            # Same class as H8/H14: a filter honoured only on the SQL path silently
            # stops applying the moment the user types a query.
            # Both read `shot_date`, the column the facet groups on and the other two
            # branches compare against — not a re-parse of the raw text. Re-deriving
            # it here would make this a second implementation of the same rule, which
            # is precisely how this filter drifted between branches before.
            day = rec.get("shot_date")
            if shot_year:
                if shot_year == db.UNKNOWN_SHOT_YEAR:
                    if day is not None:
                        return False
                elif (day or "")[:4] != str(shot_year):
                    return False
            if shot_date:
                if shot_date == db.UNKNOWN_SHOT_YEAR:
                    if day is not None:
                        return False
                elif day != str(shot_date):
                    return False
            return True

        # Semantic pass: ALL vector nearest-neighbours up to SEARCH_CAP (ids +
        # scores + excerpt). May be empty on degradation (search_warning set).
        semantic: dict = {}
        try:
            # Filters only, no text: nothing to rank by meaning.
            raw = vdb.search(q, n_results=SEARCH_CAP) if q else []
            seen = set()
            for r in raw:
                mid = int(r["media_id"])
                if mid in seen:
                    continue
                seen.add(mid)
                semantic[mid] = {"score": r.get("score", 0), "excerpt": r.get("excerpt", ""),
                                 "chunk_type": r.get("chunk_type")}
        except vdb.EmbeddingDimensionMismatch as exc:
            # Don't silently SQL-degrade a dim mismatch — log it and surface a hint
            # so the operator knows semantic search is off until they rebuild.
            _logging.getLogger(__name__).warning("semantic search degraded: %s", exc)
            search_warning = str(exc)
        except Exception as exc:
            # audit L8: was a bare `except: pass` — Ollama being down degraded to
            # SQL search with zero signal anywhere. Log + flag the degradation.
            _logging.getLogger(__name__).warning(
                "semantic search failed, falling back to SQL: %s", exc
            )
            search_warning = "semantic search unavailable (SQL fallback used)"

        # Lexical pass (Direction 2): literal substring matches in filename /
        # transcript / tags ALWAYS surface, even when their embedding ranks low by
        # vector distance — so a clip that literally contains the query term is
        # never invisible. Bounded by SEARCH_CAP (audit H17); the active filters
        # are pushed into WHERE so the SQL path honours them too.
        like = f"%{q}%"
        filter_sql = ""
        filter_params: list = []
        if lang:
            filter_sql += " AND lang = ?"
            filter_params.append(lang)
        if rating == "unrated":
            filter_sql += " AND rating IS NULL"
        elif rating:
            filter_sql += " AND rating = ?"
            filter_params.append(rating)
        if media_type == "video":
            filter_sql += " AND ext IN ({0})".format(",".join("?" * len(_VIDEO_EXTS)))
            filter_params.extend(sorted(_VIDEO_EXTS))
        elif media_type == "audio":
            filter_sql += " AND ext IN ({0})".format(",".join("?" * len(_AUDIO_EXTS)))
            filter_params.extend(sorted(_AUDIO_EXTS))
        elif media_type == "image":
            filter_sql += " AND ext IN ({0})".format(",".join("?" * len(_IMAGE_EXTS)))
            filter_params.extend(sorted(_IMAGE_EXTS))
        shot_sql, shot_params = db.shot_window_clause(shot_year=shot_year, shot_date=shot_date)
        if shot_sql:
            filter_sql += " AND " + shot_sql
            filter_params.extend(shot_params)
        lexical_ids: list = []
        if q:
            with db.get_conn() as conn:
                rows = conn.execute(
                    "SELECT id FROM media "
                    "WHERE (filename LIKE ? OR transcript LIKE ?)" + filter_sql +
                    " ORDER BY id LIMIT ?",
                    (like, like, *filter_params, SEARCH_CAP),
                ).fetchall()
                lexical_ids = [dict(r)["id"] for r in rows]
                tag_rows = conn.execute(
                    "SELECT DISTINCT media_id FROM tags WHERE name LIKE ? LIMIT ?",
                    (like, SEARCH_CAP),
                ).fetchall()
            for tr in tag_rows:
                tid = dict(tr)["media_id"]
                if tid not in lexical_ids:
                    lexical_ids.append(tid)
        else:
            # Filters only, no text: the matching set IS the result, newest first.
            lexical_ids = sorted(cond_ids, reverse=True)[:SEARCH_CAP]

        # Stable, offset-independent ordering: semantic hits by score desc, then
        # lexical hits in id order, de-duplicated. Capped at SEARCH_CAP.
        sem_ids = list(semantic.keys())
        sem_ids.sort(key=lambda mid: semantic[mid]["score"], reverse=True)
        seen_sem = set(sem_ids)
        lex_filtered = [mid for mid in lexical_ids if mid not in seen_sem]
        ordered_ids = (sem_ids + lex_filtered)[:SEARCH_CAP]

        # One bulk fetch of the candidate light records (bounded by SEARCH_CAP),
        # apply the filters the SQL path can't (semantic hits carry no rating/
        # lang), then slice the requested page. Tags fetched once for the page.
        records_by_id: dict = {}
        for rec in _get_light_records_by_ids(ordered_ids):
            if not _passes_filters(rec):
                continue
            _resolve_record(rec)
            mid = rec["id"]
            if mid in semantic:
                rec["score"] = semantic[mid]["score"]
                rec["excerpt"] = semantic[mid]["excerpt"]
                rec["match_type"] = "semantic"
            else:
                rec["score"] = None
                rec["excerpt"] = rec.get("filename") or ""
                rec["match_type"] = "text"
            records_by_id[mid] = rec
        ordered = [records_by_id[mid] for mid in ordered_ids if mid in records_by_id]
        total = len(ordered)
        items = ordered[offset:offset + limit]
        tags_by_id = _get_tags_bulk([rec["id"] for rec in items])
        for rec in items:
            rec["tags"] = tags_by_id.get(rec["id"], [])
        lines = _attach_descriptions(items)
        if q:
            _attach_matches(items, lines, semantic, q)
        resp = {"items": items, "total": total, "search": True}
        if parsed is not None:
            resp["parsed"] = parsed
        if search_warning:
            resp["search_degraded"] = True
            resp["warning"] = search_warning
        return resp

    filters = {}
    if lang:
        filters["lang"] = lang
    if rating:
        filters["rating"] = rating
    if media_type:
        filters["media_type"] = media_type
    if shot_year:
        filters["shot_year"] = shot_year
    if shot_date:
        filters["shot_date"] = shot_date

    records, total = db.get_media_filtered(
        offset=offset, limit=limit, sort=sort, **filters,
    )
    # Attach tags to each record — one bulk query for the page instead of one
    # SQLite connection per row (audit H15).
    tags_by_id = _get_tags_bulk([rec["id"] for rec in records])
    for rec in records:
        _resolve_record(rec)
        rec["tags"] = tags_by_id.get(rec["id"], [])
    _attach_descriptions(records)

    return {"items": records, "total": total, "search": False}


# Before /api/media/{media_id}, or that route takes "match-lines" for an id.
@router.get("/api/media/match-lines")
def match_lines(
    q: str,
    ids: str,
    _tok: dict = Depends(require_scopes("videos_read")),
):
    """For search results marked `match_pending`: which of each clip's sentences is
    nearest to the query in meaning, in the fields the search itself uses. A clip
    with nothing to show is left out; at most 8 clips per call."""
    try:
        text, _ = search_syntax.parse(q)
    except search_syntax.QueryError as exc:
        raise HTTPException(422, str(exc))
    records = _get_light_records_by_ids((_parse_ids_query(ids) or [])[:8])
    lines = framelines.lines_by_media([rec["id"] for rec in records])
    if not text or not lines:
        return {"items": []}
    try:
        nearest = framelines.closest_lines(text, lines)
    except Exception as exc:    # no embedding service: the rows keep what they have
        _logging.getLogger(__name__).warning("match line lookup failed: %s", exc)
        return {"items": [], "search_degraded": True}
    items = []
    for rec in records:
        line = nearest.get(rec["id"])
        if line:
            shared = framelines.words_match(text, [line])
            items.append(dict(_frame_match(rec, line, shared.words if shared else ()), id=rec["id"]))
    return {"items": items}


@router.get("/api/media/{media_id}")
def get_media_detail(
    media_id: int,
    _tok: dict = Depends(require_scopes("videos_read")),
):
    """Get full media record with tags and frames."""
    rec = db.get_record_by_id(media_id)
    if not rec:
        raise HTTPException(404, "找不到")
    _resolve_record(rec)
    _attach_descriptions([rec])
    # Structured frame analysis data
    rec["frames"] = [_resolve_frame(frame) for frame in db.get_frames(media_id)]
    if rec.get("editability_score") is None:
        for frame in rec["frames"]:
            if frame.get("focus_score") is not None:
                rec["editability_score"] = db.compute_editability(frame)
                break
    # Legacy frame_tags_parsed for backwards compat
    if rec.get("frame_tags"):
        try:
            rec["frame_tags_parsed"] = json.loads(rec["frame_tags"])
        except Exception:
            rec["frame_tags_parsed"] = []
    # User-facing tags: show BOTH manual (user-added) and auto (vision) tags.
    # Only normalize/dedup via filter_tag_records (Simplified↔Traditional +
    # variant-char collapse + noise-artifact drop) — do NOT cap auto tags by the
    # top-N frame ranking, or manual tags (which never appear in that set) get
    # silently dropped from the inspector (regression: manual tags vanished).
    all_tags = tag_quality.filter_tag_records(db.get_tags(media_id))
    rec["tags"] = all_tags
    # Optional LLM-canonicalized tag list (populated by `ingest.py --canonicalize-tags`).
    # Returned alongside raw tags so the UI can toggle raw ↔ canonical; null until run.
    if rec.get("canonical_tags"):
        try:
            rec["canonical_tags"] = json.loads(rec["canonical_tags"])
        except Exception:
            rec["canonical_tags"] = None
    # fable-audit round-5 #26 (codex-verified): words_json (word-level timing JSON,
    # multi-MB) has NO frontend consumer here — the inspector's transcript seek uses
    # segments_json (kept), and word-level data is served separately via
    # /api/media/{id}/remotion-props. Drop only words_json from this per-click
    # response so it isn't shipped over NAS/Tailscale on every arrow-key. The shared
    # db.get_record_by_id is untouched (export/retranscribe/remotion still need it).
    rec.pop("words_json", None)
    return rec


@router.get("/api/media/{media_id}/waveform")
def get_media_waveform(
    media_id: int,
    bins: int = 60,
    _tok: dict = Depends(require_scopes("media_read")),
):
    """Return pre-computed audio peaks (0..1) for the inspector waveform.

    Cached per (id, bins, source) under `waveforms/<id>_<bins>_<p|o>.json`, where
    the last part records where the peaks came from: `p` arkiv proxy, `e` the
    cutting room's own sidecar proxy, `o` the original file."""
    rec = db.get_record_by_id(media_id)
    if not rec:
        raise HTTPException(404, "找不到")
    # Clamp BEFORE the no-audio early return — otherwise ?bins=999999 on a
    # no-audio clip allocates a ~8MB [0.0]*999999 list (DoS).
    bins = max(8, min(500, bins))
    if not rec.get("has_audio"):
        return {"media_id": media_id, "bins": bins, "peaks": [0.0] * bins}
    # Decode the proxy when there is one. /api/stream has done this since the
    # proxy feature shipped; the waveform never did, so drawing the inspector's
    # 60-bar strip meant a full ffmpeg decode of the 4K original — the single
    # slowest thing the inspector does, on a file we already have a small H.264
    # copy of. The proxy's AAC is a lossy re-encode, which moves a peak by less
    # than one pixel at 60 bins.
    resolved_src = _resolve_media_path(rec["path"])
    cache_dir = BASE_DIR / "waveforms"
    cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache(tag):
        return cache_dir / f"{media_id}_{bins}_{tag}.json"

    arkiv_proxy = config.proxy_path_for(media_id, resolved_src)
    if _proxy_ready(arkiv_proxy):
        file_path, source_tag = arkiv_proxy, "p"
    elif _cache("e").exists():
        # An editor-proxy answer we already computed. Served without re-probing:
        # finding that proxy costs an ffprobe, and paying it on every poll of an
        # already-cached waveform would undo the point of caching.
        file_path, source_tag = None, "e"
    else:
        editor = editor_proxy_for(resolved_src, rec.get("duration_s"), rec.get("fps"))
        if editor is not None:
            file_path, source_tag = editor, "e"
        else:
            file_path, source_tag = Path(resolved_src), "o"

    # The source tag is part of the key on purpose. The old `{id}_{bins}.json`
    # recorded nothing about WHERE the peaks came from, so the first cached answer
    # would be served forever — a clip drawn from its original before a proxy
    # existed would never be redrawn from the proxy, and vice versa.
    cache_path = _cache(source_tag)
    if cache_path.exists():
        try:
            return json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            cache_path.unlink(missing_ok=True)
    if file_path is None:
        # The 'e' cache we were about to serve turned out to be unreadable; find
        # the editor proxy again rather than 500 on a corrupt cache file.
        file_path = editor_proxy_for(resolved_src, rec.get("duration_s"), rec.get("fps"))
        if file_path is None:
            file_path, cache_path = Path(resolved_src), _cache("o")
    if not file_path.exists():
        raise HTTPException(404, "找不到檔案")
    peaks = _compute_waveform(str(file_path), bins)
    if peaks is None:
        raise HTTPException(500, "波形計算失敗")
    payload = {"media_id": media_id, "bins": bins, "peaks": peaks}
    try:
        # audit L5: atomic write (tmp + os.replace) — a direct write_text could
        # leave a concurrent reader a torn/partial JSON. pid-suffixed tmp name so
        # two concurrent writers don't tear each other's tmp file either.
        tmp_path = cache_path.with_name("{0}.{1}.tmp".format(cache_path.name, os.getpid()))
        tmp_path.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp_path, cache_path)
    except Exception:
        pass
    return payload


def _compute_waveform(path: str, bins: int):
    """Decode mono 8kHz PCM via ffmpeg and return `bins` peak-amplitude values 0..1."""
    import subprocess
    import numpy as np
    cmd = [
        config.FFMPEG_PATH, "-v", "quiet", "-i", path,
        "-ac", "1", "-ar", "8000", "-f", "s16le", "-",
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=120)
        if r.returncode != 0 or not r.stdout:
            return None
        samples = np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32)
        if samples.size == 0:
            return [0.0] * bins
        splits = np.array_split(samples, bins)
        return [float(np.abs(s).max()) / 32768.0 if s.size else 0.0 for s in splits]
    except Exception:
        return None


@router.get("/api/media/{media_id}/scenes")
def get_media_scenes(
    media_id: int,
    _tok: dict = Depends(require_scopes("media_read")),
):
    # Per-scene derivation lives in the scenes leaf — mcp_server needs the same
    # shape and cannot import this module (it refuses `server`/fastapi), so a
    # copy here would fork the contract. See scenes.py; the body is byte-frozen
    # by tests/test_scenes_contract.py.
    rec = db.get_record_by_id(media_id)
    if not rec:
        raise HTTPException(404, "找不到")
    return _scenes_payload(media_id, rec, db.get_frames(media_id),
                           db.get_identities(media_id))


def _segments_payload(segments_json):
    """Project the stored `segments_json` TEXT column onto the stable
    {start,end,text} subset. Never raises — a corrupt column degrades to [] rather
    than 500ing (mirrors mcp_server._json_rows and export.py's defensive parse)."""
    if not segments_json:
        return []
    try:
        rows = json.loads(segments_json)
    except (ValueError, TypeError):
        return []
    if not isinstance(rows, list):
        return []
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        seg = {"start": r.get("start"), "end": r.get("end"), "text": r.get("text")}
        # A4: surface speaker_id only when present, so non-diarized clips keep the
        # exact {start,end,text} shape (backward-compatible with existing consumers).
        if r.get("speaker_id"):
            seg["speaker_id"] = r.get("speaker_id")
        out.append(seg)
    return out


@router.get("/api/media/{media_id}/segments")
def get_media_segments(
    media_id: int,
    _tok: dict = Depends(require_scopes("videos_read")),
):
    """Sentence-level transcript timecodes for one clip: `[{start,end,text}]`.

    The lightweight cutting surface for downstream edit agents (smart-edit). The
    detail route ships `segments_json` only as a raw string and drops words_json
    for transport size, so an agent that just needs to place an in/out on a quote
    had to re-parse the whole record. This returns the projected segment array and
    NOTHING else — no words (word-level lives in /remotion-props), no frames/tags.
    Sentence granularity is enough to locate and cut a line; word-level would only
    bloat the payload (the same reason MCP get_transcript defaults words off)."""
    rec = db.get_record_by_id(media_id)
    if not rec:
        raise HTTPException(404, "找不到")
    return _segments_payload(rec.get("segments_json"))


@router.get("/api/media/{media_id}/chapters")
def get_media_chapters(
    media_id: int,
    format: str = "youtube",
    _tok: dict = Depends(require_scopes("media_read")),
):
    """ProChapter-style chapter markers from the clip's scene frames.

    `format=youtube`   → `MM:SS Title` lines (first marker forced to 0:00).
    `format=ffmetadata` → ffmpeg chapter file (embed with -map_metadata).
    """
    if format not in ("youtube", "ffmetadata"):
        raise HTTPException(422, "format must be 'youtube' or 'ffmetadata'")
    rec = db.get_record_by_id(media_id)
    if not rec:
        raise HTTPException(404, "找不到")
    import export
    text = export.build_chapters(media_id, fmt=format)
    count = text.count("[CHAPTER]") if format == "ffmetadata" else (len(text.splitlines()) if text else 0)
    return {"media_id": media_id, "format": format, "chapters": text, "count": count}


def _sent(body: BaseModel) -> dict:
    """Only the fields the client actually sent — the PATCH contract that
    commands.py's setters take (omitted = untouched, explicit null = clear)."""
    return {field: getattr(body, field) for field in body.model_fields_set}


@router.patch("/api/media/{media_id}/rating")
def update_rating(
    media_id: int,
    body: RatingUpdate,
    _tok: dict = Depends(require_scopes("videos_write")),
):
    """Set or clear rating for a media asset.

    PATCH semantics (audit M20): a field OMITTED from the body is left
    untouched; an explicit null clears it. PATCH {rating:'good'} used to
    silently wipe the stored note (PUT semantics in a PATCH endpoint).
    """
    try:
        out = commands.set_rating(media_id, _sent(body), _tok)
    except commands.NotFound:
        raise HTTPException(404, "找不到")
    return {"ok": True, **out}

@router.patch("/api/media/{media_id}/inout")
def update_inout(
    media_id: int,
    body: InOutUpdate,
    _tok: dict = Depends(require_scopes("videos_write")),
):
    """Persist the inspector IN/OUT trim points (seconds) for a clip.

    The marks were UI-ephemeral — lost on clip-switch, and invisible to the
    timeline export. Persisting them lets the inspector restore a clip's range on
    re-open and lets the multi-clip export (D2) assemble a cut list from the marked
    sub-clips. PATCH semantics (same as rating): an OMITTED field is left untouched;
    an explicit null clears that mark.
    """
    try:
        out = commands.set_inout(media_id, _sent(body), _tok)
    except commands.NotFound:
        raise HTTPException(404, "找不到")
    except commands.Invalid as e:
        raise HTTPException(422, str(e))
    return {"ok": True, **out}

@router.patch("/api/media/{media_id}/camera")
def update_camera(
    media_id: int,
    body: CameraUpdate,
    _tok: dict = Depends(require_scopes("videos_write")),
):
    """Persist a clip's multicam annotation: camera_id + angle (A-cam).

    arkiv already carries camera *identity* (make/model/reel) but not which angle
    a clip is in a multicam shoot — that is editorial, so it's a human/API mark,
    the data premise for multicam edit decisions (S-cam). PATCH semantics (same as
    inout/rating): an OMITTED field is left untouched; an explicit null (or blank)
    clears it. Kept out of _ALLOWED_COLS so a re-ingest never overwrites the mark.
    """
    try:
        out = commands.set_camera(media_id, _sent(body), _tok)
    except commands.NotFound:
        raise HTTPException(404, "找不到")
    return {"ok": True, **out}

@router.get("/api/media/{media_id}/tags")
def get_tags(
    media_id: int,
    _tok: dict = Depends(require_scopes("videos_read")),
):
    return db.get_tags(media_id)


@router.post("/api/media/{media_id}/tags")
def add_tag(
    media_id: int,
    body: TagCreate,
    _tok: dict = Depends(require_scopes("videos_write")),
):
    try:
        tags = commands.add_tag(media_id, body.name, body.source, _tok)
    except commands.NotFound:
        raise HTTPException(404, "找不到")
    return {"ok": True, "tags": tags}


@router.delete("/api/media/{media_id}/tags/{tag_name}")
def remove_tag(
    media_id: int,
    tag_name: str,
    _tok: dict = Depends(require_scopes("videos_write")),
):
    return {"ok": True, "tags": commands.remove_tag(media_id, tag_name, _tok)}


# ── A6: manual person annotations (identities) ──────────────────────────────
# Human-entered names only; no face/biometric data is computed or stored. Same
# scopes as tags (videos_read / videos_write); the same-site write guard is the
# global SameSiteWriteGuard middleware, as for every other write.

@router.get("/api/media/{media_id}/identities")
def list_identities(
    media_id: int,
    _tok: dict = Depends(require_scopes("videos_read")),
):
    if not db.get_record_by_id(media_id):
        raise HTTPException(404, "找不到")
    return {"media_id": media_id, "identities": db.get_identities(media_id)}


@router.post("/api/media/{media_id}/identities")
def add_identity(
    media_id: int,
    body: IdentityCreate,
    _tok: dict = Depends(require_scopes("videos_write")),
):
    """Annotate a person on the whole clip (no times) or on [start_s, end_s).
    Same name on the same clip merges with overlapping/touching ranges; the
    response's `identity` is the row that now covers the request."""
    try:
        out = commands.add_identity(media_id, body.name, body.start_s, body.end_s, _tok)
    except commands.NotFound:
        raise HTTPException(404, "找不到")
    except commands.Invalid as e:
        raise HTTPException(422, str(e))
    return {"ok": True, **out}


@router.delete("/api/media/{media_id}/identities/{identity_id}")
def remove_identity(
    media_id: int,
    identity_id: int,
    _tok: dict = Depends(require_scopes("videos_write")),
):
    try:
        rows = commands.remove_identity(media_id, identity_id, _tok)
    except commands.NotFound:
        raise HTTPException(404, "找不到")
    return {"ok": True, "identities": rows}


@router.get("/api/identities/names")
def identity_names(
    _tok: dict = Depends(require_scopes("videos_read")),
):
    """Every annotated name in this library with its clip count (autocomplete)."""
    return db.get_identity_names()


@router.get("/api/media/{media_id}/remotion-props")
def get_remotion_props(
    media_id: int,
    in_s: Optional[float] = None,
    out_s: Optional[float] = None,
    _tok: dict = Depends(require_scopes("media_read")),
):
    """Export word-level timestamps as Remotion CellPhoneReel props.

    Optional ``in_s`` / ``out_s`` (seconds, same query params as
    /api/media/{id}/export/{fmt}) limit the props to the IN/OUT window: words
    are filtered, clipped and rebased so 0 = IN, and ``duration`` becomes the
    window length. The window rule is transcript_time.trim_window/trim_rebase —
    the very one the trim export uses. Without a window (or with one that
    covers the whole clip) the payload is unchanged.
    """
    rec = db.get_record_by_id(media_id)
    if not rec:
        raise HTTPException(404, "找不到")
    words = json.loads(rec.get("words_json") or "[]")
    if in_s is not None or out_s is not None:
        full = rec.get("duration_s", 0) or 0
        trim_in, trim_out, has_trim = transcript_time.trim_window(in_s, out_s, full)
        if has_trim:
            words = [w for w in words if isinstance(w, dict)]
            clipped = transcript_time.trim_rebase(words, trim_in, trim_out)
            return {
                "captions": [{"word": w.get("word", ""), "start": w["start"], "end": w["end"]}
                             for w in clipped],
                "duration": trim_out - trim_in,
                "filename": rec.get("filename", ""),
                # where the window sits in the source file, so a renderer can
                # seek the media to IN (captions are already relative to it)
                "trim": {"in_s": trim_in, "out_s": trim_out},
            }
    return {
        "captions": [{"word": w["word"], "start": w["start"], "end": w["end"]} for w in words],
        "duration": rec.get("duration_s", 0),
        "filename": rec.get("filename", ""),
    }


@router.post("/api/media/{media_id}/retranscribe")
def retranscribe_media(
    media_id: int,
    body: RetranscribeRequest,
    _tok: dict = Depends(require_scopes("ingest_write")),
):
    """Re-run Whisper with specified language."""
    rec = db.get_record_by_id(media_id)
    if not rec:
        raise HTTPException(404, "找不到")
    media_path = _resolve_media_path(rec.get("path", ""))
    if not Path(media_path).exists():
        # fable-audit 2026-07-12: don't leak the resolved absolute path in the
        # error body — surface the PROJECT_ROOT-relative/basename form (Phase 16.2).
        raise ApiError(400, "找不到媒體檔案：{path}", path=_display_path(rec.get('path') or ''))
    # The ingest slot (audit H3) exists to stop two whisper decodes running at
    # once — that is the OOM guard on a 16 GB box. Every batch path takes it;
    # this one never did. So starting a batch and then clicking one clip's
    # retranscribe put two decodes side by side, which is precisely the case the
    # slot was added for. The batch paths already answer 409 the other way round.
    # Two different guards, both needed. The ingest slot is process-wide and stops
    # a second whisper loading at all; the per-id claim stops the SAME clip being
    # retranscribed twice, which the slot would happily allow once the first one
    # finished. The per-id one is also what gives the status endpoint an identity.
    if not transcribe_jobs.start(media_id, stage="queued"):
        raise HTTPException(409, "這支素材的轉錄正在進行中")
    if not _acquire_ingest_slot():
        transcribe_jobs.finish(media_id, state="idle")
        raise HTTPException(409, "已有匯入或轉錄任務進行中，請稍候")
    try:
        import transcribe as tr
        with progress.capture(lambda ev: transcribe_jobs.update(media_id, **ev)):
            text, lang, segments, words = tr.transcribe(media_path, language=body.language)
    except Exception as e:
        # Extraction/transcription failed — leave the existing transcript untouched
        # rather than blanking it (audit H1/H2).
        transcribe_jobs.finish(media_id, state="error")
        raise ApiError(500, "重新轉錄失敗：{error}", error=e)
    finally:
        # Released as soon as whisper is done: the DB writes below are milliseconds
        # and hold no model in memory, and keeping the slot across them would make
        # the queue wait on sqlite for no reason.
        _release_ingest_slot()
    # An empty result means "no speech"; for a clip that already has a transcript
    # that's almost always a regression (transient decode failure), not intent —
    # refuse to overwrite a good transcript with nothing (audit H1).
    if not (text or "").strip() and (rec.get("transcript") or "").strip():
        transcribe_jobs.finish(media_id, state="error")
        raise HTTPException(422, "沒有轉錄出任何文字，沒有蓋掉原本的逐字稿（可能是聲音沒有取出來）")
    active_lang = lang or body.language
    seg_json = json.dumps(segments, ensure_ascii=False) if segments else None
    words_json = json.dumps(words, ensure_ascii=False) if words else None
    # fable-audit round-5 #17: when retranscribing into the SAME language, the G2
    # archive-outgoing below writes the old text to transcripts[(id, lang)] and then
    # the new-active archive overwrites that very row — so a hand-corrected transcript
    # would be destroyed with no recoverable copy. Snapshot it to the durable
    # correction-backups first (restorable via the same revert). Cross-language
    # retranscribes are already safe (the outgoing language's archive row survives).
    backup_name = None
    if active_lang == rec.get("lang") and (rec.get("transcript") or "").strip():
        backup_name = corrections._write_backup(
            [{"id": media_id, "transcript": rec.get("transcript"),
              "segments_json": rec.get("segments_json"),
              "words_json": rec.get("words_json"), "lang": rec.get("lang")}],
            [{"op": "retranscribe", "language": active_lang}],
        )
    with db.get_conn() as conn:
        # G2: archive the OUTGOING transcript first so retranscribing into a
        # different language preserves the previous one (else zh→en would lose zh).
        if (rec.get("transcript") or "").strip() and rec.get("lang"):
            db.upsert_transcript(media_id, rec["lang"], rec.get("transcript"),
                                 rec.get("segments_json"), rec.get("words_json"), _conn=conn)
        conn.execute(
            "UPDATE media SET transcript=?, lang=?, segments_json=?, words_json=? WHERE id=?",
            (text, active_lang, seg_json, words_json, media_id),
        )
        # archive the new active language too (its row mirrors media.*).
        db.upsert_transcript(media_id, active_lang, text, seg_json, words_json, _conn=conn)
    transcribe_jobs.finish(media_id, stage="done", transcript_length=len(text),
                           language=active_lang)
    return {"ok": True, "transcript_length": len(text), "language": active_lang, "backup": backup_name}


@router.get("/api/media/{media_id}/retranscribe/status")
def retranscribe_status(
    media_id: int,
    _tok: dict = Depends(require_scopes("videos_read")),
):
    """Which stage a retranscribe is in: extracting / vad / decoding / polishing /
    diarizing. **No percentage** — whisper decoding is a single opaque call, and
    inventing a number for it would be a worse answer than naming the stage."""
    rec = transcribe_jobs.get(media_id)
    return rec if rec is not None else {"state": "idle"}


@router.get("/api/media/{media_id}/transcripts")
def list_transcripts(media_id: int, _tok: dict = Depends(require_scopes("videos_read"))):
    """All archived transcript languages for a clip (Phase 9.7 G2). The active
    language (media.lang) shows the LIVE media.* content; others show their
    archived content. Lazily backfills the active language on first read so
    pre-feature / ingest-created transcripts appear without an explicit retranscribe."""
    rec = db.get_record_by_id(media_id)
    if not rec:
        raise HTTPException(404, "找不到")
    active_lang = rec.get("lang")
    rows = db.get_transcripts(media_id)
    have = {r["lang"] for r in rows}
    if (rec.get("transcript") or "").strip() and active_lang and active_lang not in have:
        db.upsert_transcript(media_id, active_lang, rec.get("transcript"),
                             rec.get("segments_json"), rec.get("words_json"))
        rows = db.get_transcripts(media_id)
    for r in rows:
        if r["lang"] == active_lang:
            # the active row mirrors the live cache (authoritative for search/export)
            r["transcript"] = rec.get("transcript")
            r["segments_json"] = rec.get("segments_json")
            r["words_json"] = rec.get("words_json")
            r["active"] = True
        else:
            r["active"] = False
        # 語氣詞 reading for the inspector. Computed here rather than in the
        # frontend so the marker set has exactly one definition — a copy in JS
        # would drift the first time the set is corrected, and it has been
        # corrected twice already. Both fields are None when the module declines
        # to answer (no CJK), and `particle_density` alone is None when the
        # transcript is too short for a percentage to be anything but noise.
        reading = transcript_compare.particle_reading(r.get("transcript"))
        r["particle_count"] = reading["count"] if reading else None
        r["particle_density"] = reading["density"] if reading else None
    return {"active_lang": active_lang, "transcripts": rows}


@router.post("/api/media/{media_id}/transcript/activate")
def activate_transcript(
    media_id: int,
    body: ActivateLangRequest,
    request: Request,
    _tok: dict = Depends(require_scopes("ingest_write")),
):
    """Make an archived language the active transcript (Phase 9.7 G2) — copies it
    into media.* so search / export / subtitles use it. The previously-active
    language stays archived and switchable."""
    _assert_same_site(request)
    rec = db.get_record_by_id(media_id)
    if not rec:
        raise HTTPException(404, "找不到")
    row = db.get_transcript(media_id, body.lang)
    if not row:
        raise HTTPException(404, "該語言尚無轉錄")
    with db.get_conn() as conn:
        # Archive what is active NOW before replacing it. media.* can be newer than
        # its archive row — the correction dictionary (corrections.apply) rewrites
        # only media.* — so copying the archive over it without this step turned
        # zh(corrected) → en → zh back into the raw, uncorrected text.
        if (rec.get("transcript") or "").strip() and rec.get("lang"):
            db.upsert_transcript(media_id, rec["lang"], rec.get("transcript"),
                                 rec.get("segments_json"), rec.get("words_json"), _conn=conn)
            if rec["lang"] == body.lang:
                row = {"transcript": rec.get("transcript"), "lang": rec["lang"],
                       "segments_json": rec.get("segments_json"),
                       "words_json": rec.get("words_json")}
        conn.execute(
            "UPDATE media SET transcript=?, lang=?, segments_json=?, words_json=? WHERE id=?",
            (row["transcript"], row["lang"], row["segments_json"], row["words_json"], media_id),
        )
    return {"ok": True, "active_lang": body.lang}


@router.post("/api/media/{media_id}/retry-vision")
def retry_vision(
    media_id: int,
    _tok: dict = Depends(require_scopes("ingest_write")),
):
    """Retry vision analysis on frames with empty descriptions.
    Two-phase fallback: primary model → lighter fallback model."""
    rec = db.get_record_by_id(media_id)
    if not rec:
        raise HTTPException(404, "找不到")
    frames = db.get_frames(media_id)
    empty_frames = [f for f in frames if not f.get("description")]
    if not empty_frames:
        return {"ok": True, "message": "所有幀都已有描述", "patched": 0}

    import vision as vis
    frame_paths = [_resolve_media_path(f["thumbnail_path"]) for f in empty_frames]

    # Per-clip claim, not a process-wide one: two different clips may legitimately
    # be retried at once, but the same clip twice would have both runs writing the
    # same frame rows. The coarse OOM guard is the ingest slot, a separate thing.
    if not vision_jobs.start(media_id, phase="primary", done=0, total=len(empty_frames)):
        raise HTTPException(409, "這支素材的視覺重試正在進行中")
    try:
        # The sink is bound here and nowhere else: `vision.describe_frames` reports
        # into whatever context it happens to run in, and knows nothing about jobs,
        # ids, or HTTP. That is what keeps its signature unchanged.
        with progress.capture(lambda ev: vision_jobs.update(media_id, **ev)):
            # Phase 1: try primary vision model
            results = vis.describe_frames(frame_paths)
            failed = [i for i, r in enumerate(results) if r.get("error") or not r.get("description")]

            # Phase 2: fallback to lighter model for failed frames. Config-driven
            # (unified with ingest.py) and skipped gracefully when the fallback
            # model isn't installed, instead of 404-ing once per failed frame.
            if failed and config.VISION_FALLBACK_MODEL and vis.model_available(config.VISION_FALLBACK_MODEL):
                fallback_model = config.VISION_FALLBACK_MODEL
                vision_jobs.update(media_id, phase="fallback", done=0, total=len(failed))
                # round-5 #50: pass the fallback model straight through to
                # _call_vision. The old vis.VISION_MODEL global-swap was dead
                # (_call_vision re-read the model from settings) — and being a
                # module global it also raced across concurrent retry-vision calls.
                # Threading the arg fixes both.
                retry_paths = [frame_paths[i] for i in failed]
                retry_results = vis.describe_frames(retry_paths, model=fallback_model)
                for idx, retry_r in zip(failed, retry_results):
                    if retry_r.get("description") and not retry_r.get("error"):
                        results[idx] = retry_r
    except Exception:
        # A crash must clear the claim, or this clip can never be retried again
        # without restarting the server.
        vision_jobs.finish(media_id, state="error")
        raise

    # Write results to DB
    patched = 0
    with db.get_conn() as conn:
        for f, vr in zip(empty_frames, results):
            desc = vr.get("description", "")
            tags = ",".join(vr.get("tags", []))
            if desc:
                conn.execute(
                    """
                    UPDATE frames
                    SET description=?, tags=?, content_type=?, focus_score=?, exposure=?,
                        stability=?, audio_quality=?, atmosphere=?, energy=?,
                        edit_position=?, edit_reason=?
                    WHERE media_id=? AND frame_index=?
                    """,
                    (
                        desc,
                        tags,
                        vr.get("content_type"),
                        vr.get("focus_score"),
                        vr.get("exposure"),
                        vr.get("stability"),
                        vr.get("audio_quality"),
                        vr.get("atmosphere"),
                        vr.get("energy"),
                        vr.get("edit_position"),
                        vr.get("edit_reason"),
                        media_id,
                        f["frame_index"],
                    )
                )
                for tag_name in vr.get("tags", []):
                    tag_name = tag_name.strip()
                    if tag_name and tag_name != "```":
                        # _conn=conn: add_tag must reuse the open write txn, else it
                        # opens a 2nd connection that deadlocks on our own writer lock
                        # (audit C1 — 30s wait then the whole patch rolls back / 500).
                        db.add_tag(media_id, tag_name, source="auto", _conn=conn)
                patched += 1
        # Update legacy frame_tags. Read frames through the SAME conn so we see the
        # UPDATEs just written above, not a stale pre-txn snapshot (audit M1).
        all_frames = db.get_frames(media_id, _conn=conn)
        frame_tags = [{"description": f.get("description", ""), "tags": f.get("tags", "").split(",") if f.get("tags") else []} for f in all_frames]
        frame_tags_json = json.dumps(frame_tags, ensure_ascii=False)
        # max over all scored frames (not the first), and leave the prior score
        # untouched when nothing scored rather than nulling it (audit M1).
        scores = [db.compute_editability(fr) for fr in all_frames if fr.get("focus_score") is not None]
        editability_score = max(scores) if scores else None
        conn.execute(
            "UPDATE media SET frame_tags=?, editability_score=COALESCE(?, editability_score) WHERE id=?",
            (frame_tags_json, editability_score, media_id),
        )

    still_empty = sum(1 for vr in results if not vr.get("description") or vr.get("error"))
    vision_jobs.finish(media_id, patched=patched, still_empty=still_empty,
                       total=len(empty_frames))
    return {
        "ok": still_empty == 0,
        "patched": patched,
        "still_empty": still_empty,
        "total_frames": len(empty_frames),
    }


@router.get("/api/media/{media_id}/retry-vision/status")
def retry_vision_status(
    media_id: int,
    _tok: dict = Depends(require_scopes("videos_read")),
):
    """Where a retry-vision run has got to. Polled while the POST is still open.

    `idle` is a real answer, not an error: nothing is known about this id, either
    because it never ran or because it finished long enough ago to be evicted.
    """
    rec = vision_jobs.get(media_id)
    return rec if rec is not None else {"state": "idle"}


# ── Unified delete (Phase 14.5) ───────────────────────────────────────────────

class BulkDeleteBody(BaseModel):
    ids: list
    allow_file_delete: bool = True


@router.delete("/api/media/{media_id}")
def delete_media(
    media_id: int,
    allow_file_delete: bool = True,
    _tok: dict = Depends(require_scopes("media_delete")),
):
    """Delete one media record + all its artefacts. The original source file is
    moved to the recycle bin (.arkiv/trash), not unlinked; files outside
    PROJECT_ROOT are metadata-only (see media_delete.delete_media_full)."""
    result = media_delete.delete_media_full(
        media_id, allow_file_delete=allow_file_delete, token_info=_tok
    )
    if result is None:
        raise HTTPException(404, "找不到該媒體")
    return result


@router.post("/api/media/bulk-delete")
def bulk_delete_media(
    body: BulkDeleteBody,
    _tok: dict = Depends(require_scopes("media_delete")),
):
    """Delete several media records at once. Returns the ids that were deleted,
    skipped (e.g. not found), and any hard errors — matching the designed
    {deleted, skipped, errors} contract.

    Audit 2026-10-09 K1: `deleted` alone cannot tell a recoverable trash move
    from a metadata-only delete (clip outside PROJECT_ROOT/ARKIV_MEDIA_ROOTS, or
    a failed move) — and the UI promised 「可從回收桶還原」 for both. Each
    delete's outcome is kept: `not_trashed` lists rows whose original did NOT
    go into the recycle bin (their tags/rating/transcript are unrecoverable),
    `warnings` carries every per-item warning delete_media_full produced."""
    deleted, skipped, errors = [], [], []
    not_trashed, warnings = [], []
    for mid in body.ids:
        try:
            mid = int(mid)
        except (TypeError, ValueError):
            errors.append({"media_id": mid, "error": "bad id"})
            continue
        r = media_delete.delete_media_full(
            mid, allow_file_delete=body.allow_file_delete, token_info=_tok
        )
        if r is None:
            skipped.append(mid)
            continue
        deleted.append(mid)
        if not r.get("file_deleted"):
            not_trashed.append({"media_id": mid, "warning": r.get("warning")})
        if r.get("warning"):
            warnings.append({"media_id": mid, "warning": r["warning"]})
    return {
        "ok": True,
        "deleted": deleted,
        "skipped": skipped,
        "errors": errors,
        "not_trashed": not_trashed,
        "warnings": warnings,
    }


class PruneMissingBody(BaseModel):
    dry_run: bool = True
    force: bool = False  # override the ">= 90% of a storage looks missing" hold-back


@router.post("/api/media/prune-missing")
def prune_missing_media(
    body: PruneMissingBody,
    _tok: dict = Depends(require_scopes("media_delete")),
):
    """Remove media rows whose source file no longer exists on disk (the ghost
    records left by manually-deleted files). With dry_run=true (default) nothing
    is changed — only a count is returned. Moved out of routers/admin.py: a media
    data-integrity operation (delete_media_full over ghost rows), not a token
    /admin one (R5-25 route ownership)."""
    missing = db.iter_missing()
    # Audit 2026-10-09 (MED): a file is only "missing" if the storage it lives on
    # is actually there. An unmounted NAS / external drive made EVERY row on it
    # look deleted, and a real run dropped the whole library (tags, ratings,
    # transcripts — CASCADE, no trash row) with no way back.
    #  1. rows whose volume is not mounted are excluded (db.storage_status);
    #  2. second net for storage we can't classify (an NFS/SMB share mounted at an
    #     arbitrary path leaves an ordinary empty folder when it drops): if the
    #     rows under one nearest-existing folder would lose >= 90% (and >= 10
    #     rows), they are held back unless the caller passes force=true.
    # Every skipped row is reported (`skipped`, capped) so nothing is silent.
    prunable_by_root, unavailable, skipped = {}, {}, []
    status_cache = {}
    for m in missing:
        try:
            resolved = db.resolve_path(m["path"])
        except ValueError:
            resolved = m["path"]
        parent = str(Path(resolved).parent)
        if parent not in status_cache:
            status_cache[parent] = db.storage_status(resolved)
        st = status_cache[parent]
        if not st["available"]:
            unavailable[st["root"]] = unavailable.get(st["root"], 0) + 1
            skipped.append({"id": m["id"], "path": m["path"], "root": st["root"], "reason": st["reason"]})
            continue
        # Group by the nearest EXISTING folder, not the mount: on a single-disk
        # machine the mount is "/" and would lump the whole library together.
        prunable_by_root.setdefault(st.get("anchor") or st["root"], []).append(m)

    held_back = []
    prunable = []
    if prunable_by_root:
        def _under(rp, root):
            try:
                Path(rp).relative_to(root)
                return True
            except ValueError:
                return False

        totals = {}
        with db.get_conn() as conn:
            for r in conn.execute("SELECT path FROM media").fetchall():
                try:
                    rp = db.resolve_path(r["path"])
                except ValueError:
                    continue
                # deepest matching anchor wins (anchors may nest)
                hits = [root for root in prunable_by_root if _under(rp, root)]
                if hits:
                    best = max(hits, key=len)
                    totals[best] = totals.get(best, 0) + 1
        for root, rows in sorted(prunable_by_root.items()):
            total = max(totals.get(root, len(rows)), len(rows))
            if not body.force and len(rows) >= 10 and len(rows) >= 0.9 * total:
                held_back.append({"root": root, "count": len(rows), "total": total})
                for m in rows:
                    skipped.append({"id": m["id"], "path": m["path"], "root": root,
                                    "reason": "held back: {0}/{1} rows on this storage look missing "
                                              "(pass force=true if they really were deleted)".format(len(rows), total)})
                continue
            prunable.extend(rows)

    unavailable_roots = [{"root": r, "count": n} for r, n in sorted(unavailable.items())]
    report = {
        "scanned": len(missing),
        "prunable": len(prunable),
        "unavailable_roots": unavailable_roots,
        "held_back": held_back,
        "skipped_count": len(skipped),
        "skipped": skipped[:200],
    }
    if body.dry_run:
        return dict(report, pruned=0, pruned_ids=[], dry_run=True)
    pruned_ids = []
    for m in prunable:
        r = media_delete.delete_media_full(
            m["id"], allow_file_delete=False, token_info=_tok
        )
        if r is not None:
            pruned_ids.append(m["id"])
    return dict(report, pruned=len(pruned_ids), pruned_ids=pruned_ids, dry_run=False)
