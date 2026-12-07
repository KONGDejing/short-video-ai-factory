"""Decode the entire delivery and inspect picture/audio at chapter boundaries."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from services.factory_branding import file_sha256


def require_chapter_continuity(media: dict) -> None:
    """Do not prepare or publish a compilation with missing/stale cut checks."""
    if media.get("renderer_kind") != "official_news_chapter_compilation":
        return
    quality = media.get("quality") or {}
    report = quality.get("chapter_continuity") or {}
    if (report.get("passed") is not True or quality.get("title_cards_seconds") != 0
            or report.get("timestamp_continuity_passed") is not True
            or not report.get("chapter_boundaries")
            or report.get("black_intervals") != []
            or report.get("silent_chapter_boundaries") != []
            or report.get("decode_errors") != []):
        raise ValueError("合集缺少通过的完整黑帧与章间静音检查，不能发布")
    try:
        digest = file_sha256(Path(media["video_path"]))
    except (KeyError, OSError, TypeError) as exc:
        raise ValueError("合集成片不存在，无法核对连续性检查") from exc
    if report.get("video_sha256") != digest:
        raise ValueError("合集成片已变化，必须重新检查黑帧与章间静音")


def check_chapter_continuity(path: str | Path, boundaries: list[float],
                             expected_duration: float, fps: int = 30) -> dict:
    """Flag dark frames, missing frames, and >=250ms silence across a cut.

    Silence elsewhere is reported for review, since a source may contain a
    natural pause. A passing result does not replace listening to the cuts.
    Downscaling preserves every decoded frame; this is not sparse sampling.
    """
    path = Path(path)
    if expected_duration <= 0 or fps <= 0:
        raise ValueError("Duration and frame rate must be positive")
    if any(not 0 <= cut < expected_duration for cut in boundaries):
        raise ValueError("Chapter boundary outside the delivery timeline")
    decoded = subprocess.run([
        "ffmpeg", "-hide_banner", "-nostats", "-v", "info", "-threads", "2",
        "-i", str(path), "-filter_threads", "1",
        "-vf", "scale=160:284,blackdetect=d=0.02:pic_th=0.97:pix_th=0.12",
        "-af", "silencedetect=n=-55dB:d=0.25", "-f", "null", "-",
    ], capture_output=True, text=True, timeout=max(120, expected_duration * 2), check=True)
    number = r"[-+\d.eE]+"
    blacks = [{"start": float(a), "end": float(b), "duration": float(c)}
              for a, b, c in re.findall(
                  rf"black_start:({number}) black_end:({number}) black_duration:({number})",
                  decoded.stderr)]
    silences, start = [], None
    for kind, value in re.findall(rf"silence_(start|end):\s*({number})", decoded.stderr):
        if kind == "start":
            start = max(0., float(value))
        elif start is not None:
            silences.append({"start": start, "end": float(value), "duration": float(value)-start})
            start = None
    if start is not None:
        silences.append({"start": start, "end": expected_duration,
                         "duration": expected_duration-start})
    near_cuts = [{**interval, "boundaries": [cut for cut in boundaries
                  if interval["start"] <= cut + .1 and interval["end"] >= cut - .1]}
                 for interval in silences if interval["duration"] >= .25]
    near_cuts = [interval for interval in near_cuts if interval["boundaries"]]
    frames = subprocess.run([
        "ffprobe", "-v", "error", "-threads", "2", "-select_streams", "v:0",
        "-show_frames", "-show_entries", "frame=best_effort_timestamp_time",
        "-of", "json", str(path),
    ], capture_output=True, text=True, timeout=max(120, expected_duration * 2), check=True)
    stamps = [float(f["best_effort_timestamp_time"])
              for f in json.loads(frames.stdout)["frames"]]
    timing_errors = [{"previous": a, "next": b} for a, b in zip(stamps, stamps[1:])
                     if abs(b - a - 1 / fps) > .002]
    timing_ok = (bool(stamps) and abs(stamps[0]) < .002
                 and abs(len(stamps) / fps - expected_duration) <= 1 / fps + .002
                 and not timing_errors)
    decode_errors = [line for line in decoded.stderr.splitlines()
                     if any(word in line.lower() for word in
                            ("error while decoding", "invalid nal", "corrupt decoded frame"))]
    return {
        "passed": timing_ok and not blacks and not near_cuts and not decode_errors,
        "video_sha256": file_sha256(path), "decoded_frames": len(stamps),
        "expected_duration": expected_duration, "fps": fps,
        "black_intervals": blacks, "silent_intervals": silences,
        "silent_chapter_boundaries": near_cuts, "chapter_boundaries": boundaries,
        "timestamp_continuity_passed": timing_ok, "timestamp_errors": timing_errors[:20],
        "decode_errors": decode_errors[:20],
        "method": "Every decoded frame; black >=97% pixels below 12%; silence <=-55dB for >=250ms; inspect every cut manually too.",
    }
