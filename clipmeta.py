"""clipmeta — per-clip camera metadata: ffprobe + ExifTool + Sony XAVC M01.XML sidecar.

Moved VERBATIM out of ingest.py (2026-12-20) so a light process can read the same
fields without importing ingest's heavy pipeline (transcribe / vision / mlx):
  * camera_report.py --from-dir  (camera report straight from offloaded files)
  * the standalone DIT app (dit-app/), which bundles only offload + mhl + this.
ingest.py re-exports every name below, so `ingest.probe` / `ingest.exiftool_extract`
/ `ingest.parse_xavc_sidecar` keep working for existing callers and tests.
Stdlib + config + mediatypes only — keep it that way (dit-app bundles no other deps).
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Dict, Optional

import config
import mediatypes

# Same logger name the code had inside ingest.py, so log filters / caplog that key on
# "ingest" see exactly what they saw before the move.
logger = logging.getLogger("ingest")

def _normalize_bmd_tag(value):
    if value is None:
        return None
    tag = str(value).strip().lower()
    return tag or None


def _shutter_angle_to_speed(angle, fps, path=None):
    try:
        angle_value = float(angle)
        fps_value = float(fps)
        if angle_value <= 0 or fps_value <= 0:
            raise ValueError
    except (TypeError, ValueError):
        logger.warning(
            "Blackmagic-designCameraShutterAngle parse failed for %s: angle=%r fps=%r",
            path or "media",
            angle,
            fps,
        )
        return None

    denominator = round((360.0 * fps_value) / angle_value)
    if denominator <= 0:
        logger.warning(
            "Blackmagic-designCameraShutterAngle parse failed for %s: angle=%r fps=%r",
            path or "media",
            angle,
            fps,
        )
        return None
    return "1/{0}".format(denominator)


def _white_balance_string(kelvin, tint, path=None):
    try:
        kelvin_value = float(kelvin)
        tint_value = float(tint)
    except (TypeError, ValueError):
        logger.warning(
            "Blackmagic-designCameraWhiteBalance parse failed for %s: kelvin=%r tint=%r",
            path or "media",
            kelvin,
            tint,
        )
        return None
    return "{0}K T{1}".format(int(round(kelvin_value)), int(round(tint_value)))


def _real_video_stream(path: str, streams) -> Optional[Dict]:
    """First video stream that is actual picture content (issue #521).

    Returns None for audio-extension files and skips `attached_pic` streams
    (embedded cover art), so codec / fps / width / height / start_tc are never
    read off an album cover.
    """
    if Path(path).suffix.lower() in mediatypes.AUDIO_EXT:
        return None
    for s in streams:
        if s.get("codec_type") != "video":
            continue
        if (s.get("disposition") or {}).get("attached_pic") == 1:
            continue
        return s
    return None


def probe(path: str) -> Optional[Dict]:
    # `-v error` (not `quiet`) so real ffprobe errors surface on stderr — a
    # silent `-v quiet` failure mid-ingest used to print only "[ffprobe failed]"
    # with no cause. Bounded timeout + one retry recovers from transient
    # subprocess-spawn / resource pressure (e.g. handle exhaustion under load)
    # that otherwise poisons every subsequent clip in a long batch.
    cmd = [
        config.FFPROBE_PATH, "-v", "error",
        "-print_format", "json",
        "-show_streams", "-show_format", path
    ]
    r = None
    last_err = ""
    for attempt in range(2):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=120)
            break
        except (OSError, subprocess.TimeoutExpired) as e:
            last_err = "{0}: {1}".format(type(e).__name__, e)
            if attempt == 0:
                time.sleep(2)  # let transient resource pressure clear, then retry
    if r is None:
        print("\n    [ffprobe spawn failed: {0}]".format(last_err))
        return None
    if r.returncode != 0:
        print("\n    [ffprobe rc={0}] {1}".format(r.returncode, (r.stderr or "").strip()[:300]))
        return None
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError as e:
        print("\n    [ffprobe bad json: {0}]".format(e))
        return None

    fmt = data.get("format", {})
    streams = data.get("streams", [])

    # Issue #521: an audio file's embedded cover art (ID3v2 APIC, m4a `covr`,
    # FLAC PICTURE) is reported by ffprobe as a VIDEO stream — `codec=mjpeg`,
    # `r_frame_rate=90000/1`, the cover's width/height — flagged only by
    # `disposition.attached_pic=1`. Taking "the first video stream" recorded that
    # picture as the file's picture track. Skip attached pictures, and never
    # read video geometry from an audio-extension file at all: whatever video
    # stream an audio container carries is artwork, not footage.
    video_stream = _real_video_stream(path, streams)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration = float(fmt.get("duration") or 0)
    size_mb = int(fmt.get("size") or 0) / 1024 / 1024

    fps = 0.0
    if video_stream:
        r_fps = video_stream.get("r_frame_rate", "0/1")
        try:
            num, den = r_fps.split("/")
            fps = float(num) / float(den)
        except (ValueError, ZeroDivisionError):
            fps = 0.0

    # Extract start timecode (camera body TC, may not start at 00:00:00:00)
    start_tc = None
    # Check video stream tags first (most cameras embed here)
    if video_stream:
        start_tc = (video_stream.get("tags") or {}).get("timecode")
    # Fallback: format-level tags
    if not start_tc:
        start_tc = (fmt.get("tags") or {}).get("timecode")
    # Fallback: check for timecode stream
    if not start_tc:
        tc_stream = next((s for s in streams if s.get("codec_tag_string") == "tmcd"), None)
        if tc_stream:
            start_tc = (tc_stream.get("tags") or {}).get("timecode")
    # Fallback: any other stream carrying a timecode tag. Sony XAVC HS/S-I in MP4
    # (A7 V, FX30…) has no tmcd track — ffprobe reports the start TC on the `rtmd`
    # real-time-metadata data stream instead, so stopping at tmcd left TC empty.
    if not start_tc:
        start_tc = next(((s.get("tags") or {}).get("timecode") for s in streams
                         if (s.get("tags") or {}).get("timecode")), None)

    # Handle rotation metadata — swap width/height for 90/270 degree rotation
    w = video_stream.get("width") if video_stream else None
    h = video_stream.get("height") if video_stream else None
    if video_stream and w and h:
        rot = 0
        # Check tags.rotate
        rot_str = (video_stream.get("tags") or {}).get("rotate", "")
        if rot_str:
            try: rot = int(rot_str)
            except ValueError: pass
        # Check side_data_list rotation
        if not rot:
            for sd in (video_stream.get("side_data_list") or []):
                if "rotation" in sd:
                    try: rot = abs(int(sd["rotation"]))
                    except (ValueError, TypeError): pass
        if rot:
            # Surfacing, not silence: a rotation flag is the one piece of
            # geometry we take on trust from the file, and when it is wrong
            # every artifact below it is wrong too with nothing to show for it.
            print("  [rotation] {0}: metadata says {1}° — {2}".format(
                os.path.basename(path), rot,
                "ignored (ARKIV_IGNORE_ROTATION=1)"
                if getattr(config, "IGNORE_ROTATION", False) else "applied"))
        if rot in (90, 270) and not getattr(config, "IGNORE_ROTATION", False):
            w, h = h, w

    return {
        "duration_s": round(duration, 2),
        "size_mb": round(size_mb, 2),
        "width": w,
        "height": h,
        "fps": round(fps, 2) if fps else None,
        "has_audio": 1 if audio_stream else 0,
        "start_tc": start_tc,
        # Persisted so Phase 3 can decide proxy need from the DB instead of
        # re-running ffprobe over the entire library every ingest (H1: the
        # mid-run ffprobe storm / ingest53 root cause).
        "codec": (video_stream.get("codec_name") or "").lower() or None if video_stream else None,
    }


# audit H11: once-only banner flag — a missing exiftool binary used to be
# swallowed per-file by a bare except, leaving the whole library's camera
# metadata silently NULL with zero signal.
_exiftool_missing_warned = False


def exiftool_extract(path: str, fps: Optional[float] = None) -> dict:
    """Extract EXIF metadata via exiftool -json. Returns dict of 12 fields."""
    global _exiftool_missing_warned
    cmd = [
        config.EXIFTOOL_PATH, "-json",
        "-Make", "-Model", "-LensModel",
        # issue #115: Sony XAVC (A7 V / FX30) leaves the standard Make/Model
        # blank and puts device identity in the embedded XML (NRT) block as
        # DeviceManufacturer / DeviceModelName. Read them in the SAME exiftool
        # call so sidecar-less clips still populate camera_make/model. Non-Sony
        # files simply don't have these tags → d.get() returns None → no effect.
        "-DeviceManufacturer", "-DeviceModelName", "-LensZoomModelName",
        # audit 2026-07-30: FX30 XAVC-S .mp4 puts the lens in the NRT XML block as
        # LensModelName (not the composite LensModel the standard tag maps to) → 548
        # FX30 clips had NULL lens_model; and iPhone 16 Pro ProRes leaves standard
        # Make blank, putting the maker in AppleProappsManufacturer → 88 clips had
        # NULL camera_make. (FX30 iso/shutter/aperture/focal are genuinely absent from
        # the file — the NRT AcquisitionRecord carries gamma/timecode but no exposure
        # triad — so those stay NULL by source, not by this mapping.)
        "-LensModelName", "-AppleProappsManufacturer",
        "-GPSLatitude", "-GPSLongitude",
        "-ColorSpace",
        "-ISO",
        "-ReelName", "-CameraReelName", "-Reel#", "-ReelNumber",
        "-ShutterSpeed", "-ExposureTime",
        "-FNumber", "-ApertureValue",
        "-FocalLength",
        "-CreateDate", "-DateTimeOriginal",
        "-Keys:CreationDate",
        # Blackmagic Cam app (iOS) writes per-vendor schema in [Keys] group.
        # Lens info goes to "Blackmagic-design Camera Lens Type" (short form
        # collapses spaces). Other BMD fields (ISO/Aperture/ShutterAngle/WB)
        # not consumed yet — see todo B10b3.
        "-Blackmagic-designCameraLensType",
        "-Blackmagic-designCameraIso",
        "-Blackmagic-designCameraAperture",
        "-Blackmagic-designCameraShutterAngle",
        "-Blackmagic-designCameraWhiteBalanceKelvin",
        "-Blackmagic-designCameraWhiteBalanceTint",
        "-Blackmagic-designCameraEnvironment",
        "-Blackmagic-designCameraDayNight",
        "-n",  # numeric output for GPS
        path,
    ]
    # audit H11: split the old bare `except Exception: return {}` so failures
    # are loud — metadata still degrades gracefully to {}, but with a cause.
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=30)
        if r.returncode != 0:
            print("\n    [exiftool rc={0}] {1}".format(
                r.returncode, (r.stderr or "").strip()[:200]))
            return {}
        data = json.loads(r.stdout)
        if not data:
            return {}
        d = data[0]
    except FileNotFoundError:
        if not _exiftool_missing_warned:
            _exiftool_missing_warned = True
            print("\n    [exiftool not found: {0} — camera metadata will be NULL"
                  " for this run]".format(config.EXIFTOOL_PATH))
        return {}
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
        print("\n    [exiftool failed: {0}: {1}]".format(type(e).__name__, e))
        return {}

    # Parse focal length (may be "50 mm" or numeric)
    fl_raw = d.get("FocalLength")
    fl = None
    if fl_raw is not None:
        try:
            fl = float(str(fl_raw).replace("mm", "").strip())
        except (ValueError, TypeError):
            pass

    # Parse shutter speed — prefer ExposureTime as string
    ss = d.get("ShutterSpeed") or d.get("ExposureTime")
    ss_str = str(ss) if ss else None
    if not ss_str and d.get("Blackmagic-designCameraShutterAngle") is not None:
        ss_str = _shutter_angle_to_speed(d.get("Blackmagic-designCameraShutterAngle"), fps, path=path)

    # Parse aperture — prefer FNumber
    ap_raw = d.get("FNumber") or d.get("ApertureValue")
    ap = None
    if ap_raw is not None:
        try:
            ap = float(ap_raw)
        except (ValueError, TypeError):
            logger.warning("Aperture parse failed for %s: value=%r", path, ap_raw)
    elif d.get("Blackmagic-designCameraAperture") is not None:
        ap = d.get("Blackmagic-designCameraAperture")

    # Creation date — prefer CreateDate, fallback DateTimeOriginal
    white_balance = None
    if d.get("Blackmagic-designCameraWhiteBalanceKelvin") is not None or d.get("Blackmagic-designCameraWhiteBalanceTint") is not None:
        white_balance = _white_balance_string(
            d.get("Blackmagic-designCameraWhiteBalanceKelvin"),
            d.get("Blackmagic-designCameraWhiteBalanceTint"),
            path=path,
        )

    auto_tags = []
    for tag_value in (
        d.get("Blackmagic-designCameraEnvironment"),
        d.get("Blackmagic-designCameraDayNight"),
    ):
        tag_name = _normalize_bmd_tag(tag_value)
        if tag_name and tag_name not in auto_tags:
            auto_tags.append(tag_name)

    cdate = d.get("CreateDate") or d.get("DateTimeOriginal") or d.get("CreationDate")
    cdate_str = str(cdate) if cdate else None

    return {
        # issue #115: fall back to embedded-XML device identity when the
        # standard EXIF Make/Model are blank (Sony XAVC without an M01.XML
        # sidecar). Standard tags still win when present.
        "camera_make": d.get("Make") or d.get("DeviceManufacturer") or d.get("AppleProappsManufacturer"),
        "camera_model": d.get("Model") or d.get("DeviceModelName"),
        "lens_model": (d.get("LensModel") or d.get("Blackmagic-designCameraLensType")
                       or d.get("LensZoomModelName") or d.get("LensModelName")),
        "gps_lat": d.get("GPSLatitude"),
        "gps_lon": d.get("GPSLongitude"),
        "color_space": str(d.get("ColorSpace")) if d.get("ColorSpace") else None,
        "iso": d.get("ISO") if d.get("ISO") is not None else d.get("Blackmagic-designCameraIso"),
        "shutter_speed": ss_str,
        "aperture": ap,
        "focal_length": fl,
        "creation_date": cdate_str,
        "reel_name": d.get("ReelName") or d.get("CameraReelName") or d.get("Reel#") or d.get("ReelNumber"),
        "white_balance": white_balance,
        "_auto_tags": auto_tags,
    }


def parse_xavc_sidecar(mp4_path: str) -> dict:
    from pathlib import Path
    import xml.etree.ElementTree as ET

    p = Path(mp4_path)
    sidecar = p.with_name(p.stem + "M01.XML")
    if not sidecar.exists():
        return {}
    try:
        tree = ET.parse(sidecar)
        root = tree.getroot()
        ns = {"x": root.tag.split("}")[0].lstrip("{")} if "}" in root.tag else {}
    except (ET.ParseError, OSError):
        return {}

    def find_attr(xpath_with_x, xpath_plain, attr):
        if ns:
            el = root.find(xpath_with_x, ns)
        else:
            el = root.find(xpath_plain)
        return el.get(attr) if el is not None else None

    return {
        "camera_make": find_attr(".//x:Device", ".//Device", "manufacturer"),
        "camera_model": find_attr(".//x:Device", ".//Device", "modelName"),
        "lens_model": find_attr(".//x:Lens", ".//Lens", "modelName"),
        "creation_date": find_attr(".//x:CreationDate", ".//CreationDate", "value"),
    }
