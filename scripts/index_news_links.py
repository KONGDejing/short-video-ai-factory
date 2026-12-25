"""Index public GDELT URL observations against the newsroom directory.

Accept daily exports and hourly English and multilingual mentions. Use --refresh
to retrieve missing files from GDELT. An observed link is never publishable
evidence without opening the article and checking the event and media dates.
"""
import argparse
import csv
from datetime import datetime, timedelta, timezone
import gzip
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.parse import urlsplit, urlunsplit
from urllib.request import urlopen
from zipfile import ZipFile, BadZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from services.factory_source_directory import BEIJING, DIRECTORY, LINK_INDEX


def batches(now, days=7):
    """Select UTC index files. Article, event and camera dates are verified separately."""
    if days not in (7, 14, 30):
        raise ValueError("选择近 7、14 或 30 个自然日")
    today = now.astimezone(timezone.utc).date()
    first = today - timedelta(days=days - 1)
    for delta in range(days):
        day = first + timedelta(days=delta)
        stamp = day.strftime("%Y%m%d")
        if day < today:
            yield stamp, f"https://data.gdeltproject.org/events/{stamp}.export.CSV.zip"
        # Sample throughout the day, not just English-language news hours.
        for hour in range(24):
            timestamp = stamp + f"{hour:02}0000"
            if datetime.combine(day, datetime.min.time(), timezone.utc) + timedelta(hours=hour, minutes=15) > now:
                continue
            yield "intl" + timestamp, f"https://data.gdeltproject.org/gdeltv2/{timestamp}.translation.mentions.CSV.zip"
            yield "press" + timestamp, f"https://data.gdeltproject.org/gdeltv2/{timestamp}.mentions.CSV.zip"


def download(url, path):
    with urlopen(url, timeout=45) as src, tempfile.NamedTemporaryFile(dir=path.parent) as out:
        if urlsplit(src.geturl()).hostname != "data.gdeltproject.org":
            raise ValueError("Unexpected redirect")
        total = 0
        while block := src.read(65536):
            total += len(block)
            if total > 32 * 1024 * 1024:
                raise ValueError("Oversized public index")
            out.write(block)
        out.flush()
        with ZipFile(out.name) as archive:
            if any(info.file_size > 200_000_000 for info in archive.infolist()) or archive.testzip():
                raise ValueError("Invalid archive")
        shutil.copyfile(out.name, path)


def collect(path, keys, counts):
    mentions = path.name.startswith(('intl', 'press'))
    day = path.name.removeprefix('intl').removeprefix('press')[:8]
    date = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    with ZipFile(path) as archive:
        file, = archive.infolist()
        if file.file_size > 200_000_000:
            raise ValueError("Unexpected public index size")
        with archive.open(file) as stream:
            for raw in stream:
                counts["index_rows"] += 1
                row = raw.decode("utf-8", errors="replace").rstrip().split("\t")
                if len(row) < 6:
                    continue
                url = row[5] if mentions else row[-1]
                if not url.startswith('https://') or len(url) > 600 or any(c.isspace() for c in url):
                    continue
                try:
                    parts = urlsplit(url)
                    host = (parts.hostname or "").lower().removeprefix("www.")
                except ValueError:
                    continue
                if host not in keys or ":" in parts.netloc or "@" in parts.netloc or len(parts.path) < 8:
                    continue
                # No tracking parameters, fragments, login details or URL tokens.
                if any(t in parts.path.lower() for t in ('/token/', '/password/', '/login', '/auth/', '@', '%40')):
                    continue
                link = urlunsplit(("https", parts.hostname, parts.path, "", ""))
                event = row[0] if mentions and row[0].isdigit() else ''
                yield link, (host, date, event)


def build(root, refresh=False, directory=DIRECTORY, destination=LINK_INDEX, now=None, days=7):
    now = now or datetime.now(BEIJING)
    root.mkdir(parents=True, exist_ok=True)
    with directory.open(encoding="utf-8-sig", newline="") as f:
        hosts = {r["主机名"] for r in csv.DictReader(f)}
    counts = dict(days=days, index_zone="UTC", directory_hosts=len(hosts), index_rows=0, loaded=0,
                  missing=[], observed_urls=0)
    records = {}
    for key, url in batches(now, days):
        path = root / key
        try:
            if refresh and not path.exists():
                download(url, path)
            for link, values in collect(path, hosts, counts):
                if link not in records or records[link][1] < values[1] or values[2]:
                    records[link] = values
            counts["loaded"] += 1
        except (BadZipFile, ValueError, OSError) as exc:
            counts["missing"].append([key, type(exc).__name__])
    if not counts["loaded"] or not records:
        raise ValueError("未取得有效索引，保留原有记录")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(".part")
    with gzip.open(temp, "wt", encoding="utf-8", compresslevel=2) as out:
        for link, values in sorted(records.items(), key=lambda v: v[1][1], reverse=True):
            out.write(json.dumps([*values, link], ensure_ascii=False) + "\n")
    os.replace(temp, destination)
    counts.update(observed_urls=len(records), matched_hosts=len({v[0] for v in records.values()}))
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=LINK_INDEX.parent / 'gdelt')
    parser.add_argument('--refresh', action='store_true')
    parser.add_argument('--days', type=int, choices=(7, 14, 30), default=7)
    args = parser.parse_args()
    print(json.dumps(build(args.cache, args.refresh, days=args.days), ensure_ascii=False))
