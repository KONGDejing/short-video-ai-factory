"""Show the research desk frames from this run's public preflight footage."""
import hashlib
import json
import re
import subprocess
import time
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageFont
from services.factory_branding import file_sha256


def _intake_files(intake, source_id):
    """Derive filenames from approved media URLs, never from a supplied local path."""
    from services.factory_visuals import MAX_FILE_BYTES, _url
    if not re.fullmatch(r"[a-f0-9]{20}", source_id):
        return {}
    folder = intake / source_id
    manifest = folder / "manifest.json"
    if (not manifest.is_file() or manifest.is_symlink() or folder.is_symlink() or intake.is_symlink()
            or manifest.stat().st_size > 2_000_000):
        return {}
    result = {}
    for asset in json.loads(manifest.read_text(encoding="utf-8"))["assets"]:
        if not asset.get("motion_verified"):
            continue
        try:
            url = _url(asset.get("url"), media=True)
        except ValueError:
            continue
        extension = urlsplit(url).path.rsplit(".", 1)[-1].lower()
        if extension not in {"mp4", "mov", "webm", "mkv"}:
            continue
        identifier = hashlib.sha256(url.encode()).hexdigest()[:20]
        path = folder / (identifier + "." + extension)
        if (identifier == asset.get("id") and path.is_file() and not path.is_symlink()
                and 0 < path.stat().st_size <= MAX_FILE_BYTES):
            result[asset["sha256"]] = path
    return result


def _sample(path, clip, timeout):
    width, height = 288, 162
    start = clip["start"]
    span = clip["end"] - start
    # Record the decoded PTS, including the offset of the input seek. A missing
    # or truncated window is left unobserved rather than padded with duplicate frames.
    filters = (f"select='gte(t,(selected_n+0.5)*{span}/4)',showinfo,"
               f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
               f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2")
    proc = subprocess.run([
        "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-threads", "1", "-filter_threads", "1",
        "-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,matroska,webm",
        "-ss", str(start), "-t", str(span), "-i", str(path), "-map", "0:v:0", "-an",
        "-vf", filters, "-vsync", "0", "-frames:v", "4", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
    ], check=True, capture_output=True, timeout=timeout)
    positions = re.findall(rb"\bpts_time:\s*([0-9.+eE-]+)", proc.stderr)
    times = [round(start + float(v), 3) for v in positions[:4]]
    size = width * height * 3
    if (len(proc.stdout) != 4 * size or len(set(times)) != 4 or times != sorted(times)
            or not all(start <= t < clip["end"] for t in times)):
        return None
    row = Image.new("RGB", (4 * width, height + 26), "#141a27")
    draw = ImageDraw.Draw(row)
    try:
        font = ImageFont.load_default(size=16)
    except TypeError:  # Pillow 10.0
        font = ImageFont.load_default()
    for i, t in enumerate(times):
        frame = Image.frombytes("RGB", (width, height), proc.stdout[i*size:(i+1)*size])
        row.paste(frame, (i * width, 26))
        draw.text((i * width + 8, 4), f"{clip['shot_key']}   {t:.3f}s", fill="white", font=font)
    return row, times


def sample_shots(intake, clips, output, check):
    """Bounded evidence for one existing model call. Caller owns the temporary directory."""
    rows, images, files, hashes = [], [], {}, {}
    deadline = time.monotonic() + 20
    # Give distinct videos priority over multiple excerpts of the same file.
    first = {}
    for clip in clips:
        first.setdefault(clip["sha256"], clip["shot_key"])
    ordered = sorted(clips, key=lambda c: (c.get("reviewed", False), first[c["sha256"]] != c["shot_key"]))
    for clip in ordered:
        if len(rows) == 12 or time.monotonic() >= deadline:
            break
        source, digest = clip["source_id"], clip["sha256"]
        try:
            if source not in files:
                files[source] = _intake_files(intake, source)
            path = files[source].get(digest)
            if not path:
                continue
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            continue
        check()
        try:
            if path not in hashes:
                hashes[path] = file_sha256(path)
            if hashes[path] != digest:
                continue
            sample = _sample(path, clip, max(0.1, min(5, deadline - time.monotonic())))
        except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError):
            continue
        if sample:
            row, clip["sample_times"] = sample
            rows.append(row)
    for i in range(0, len(rows), 3):
        width, height = rows[i].size
        batch = rows[i:i+3]
        sheet = Image.new("RGB", (width, len(batch) * height))
        for j, row in enumerate(batch):
            sheet.paste(row, (0, j * height))
        path = output / f"samples-{i // 3}.jpg"
        sheet.save(path, quality=90, subsampling=0)
        images.append(path)
    return images
