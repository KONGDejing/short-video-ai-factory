"""Read-only news collection, independent of the factory release queue."""
import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, is_zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from services.factory_source_directory import BEIJING, desk_review

STORE = ROOT / ".runtime" / "news-discovery"
HEADLINES = ROOT / "采编资料" / "最新一手线索.csv"
CACHE_DAYS = 14
REFRESH_INTERVAL = timedelta(hours=3)
ARCHIVE = re.compile(r"(?:(?:press|intl)(\d{8})[0-2]\d0000|(\d{8}))")


def read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def write(path, callback):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8",
                                         newline="", delete=False) as out:
            temp = Path(out.name)
            callback(out)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def dump(path, value):
    write(path, lambda f: json.dump(value, f, ensure_ascii=False, indent=2))


def source_day(value):
    # A date-only value stays a publisher's calendar date until verified.
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (when.astimezone(BEIJING) if when.tzinfo else when).date()
    except (ValueError, OverflowError):
        return None


def update(history, batches, now):
    day = now.astimezone(BEIJING).date()
    start = day - timedelta(days=CACHE_DAYS-1)
    entries = {k: v for k, v in history.items() if start.isoformat() <= v["day"] <= day.isoformat()}
    new = changed = 0
    for desk, batch in batches.items():
        for raw in batch.get("sources", []):
            pub = source_day(raw.get("published_at"))
            link = raw.get("url")
            if not isinstance(link, str):
                continue
            title = " ".join(str(raw.get("title") or "").split())[:300]
            try:
                url = urlsplit(link)
                if url.port not in (443, None):
                    continue
                if pub:
                    stamp = datetime.fromisoformat(raw["published_at"].replace("Z", "+00:00"))
                    if stamp.tzinfo and stamp > now:
                        continue
            except ValueError:
                continue
            if (not pub or not start <= pub <= day or not title or not url.hostname
                    or url.scheme != "https" or "@" in url.netloc or "\\" in link or re.search(r"\s",link)
                    or re.search(r"[\x00-\x1f]|[?&](?:access_token|token|sig|signature|key|session|auth)=",
                                 unquote(link), re.I)):
                continue
            link = url._replace(fragment="").geturl()
            old = entries.get(link, {})
            if not old:
                new += 1
            elif old["title"] != title or old["day"] != pub.isoformat():
                changed += 1
            entries[link] = dict(url=link, day=pub.isoformat(), title=title[:300],
                                 publisher=raw.get("publisher") or url.hostname, desk=desk,
                                 discovery_only=True, first_seen=old.get("first_seen", now.isoformat()),
                                 last_seen=now.isoformat(), date_basis=raw.get("date_basis", "列表标示日期"))
    return entries, new, changed


def export(path, entries):
    def generate(out):
        out.write("\ufeff")
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["来源标示日", "发布主体", "标题线索", "原站网址", "发现人", "首次看到（北京时间）", "最近看到", "核验状态"])
        for row in sorted(entries.values(), key=lambda r: (r["day"], r["first_seen"]), reverse=True):
            values = [row[k] for k in ("day", "publisher", "title", "url", "desk", "first_seen", "last_seen")]
            writer.writerow([str(v).lstrip(" \t\r\n=+-@") for v in values] + ["仅线索，另核原文、事件及影像时间"])
    write(path, generate)


def firsthand(now):
    from services.factory_firsthand_watch import collect_firsthand
    return collect_firsthand(now)


def world(now):
    from services.factory_world_sources import collect_world_sources
    return collect_world_sources(now=now, limit=42)


def scan(now):
    jobs = {"小探": firsthand, "小探3": world, "目录": desk_review}
    results, status = {}, {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        active = {pool.submit(job, now): name for name, job in jobs.items()}
        for future in as_completed(active):
            name = active[future]
            try:
                batch = future.result()
                if name == "目录":
                    status[name] = {"scanned": batch["directory"].get("scanned", 0),
                                    "indexed": batch["article_index"].get("scanned_urls", 0)}
                    dump(STORE / "desk.json", batch)
                    continue
                checks = batch["provider_checks"]
                status[name] = dict(checked=len(checks), responsive=sum(not x.get("warning") for x in checks),
                                    leads=len(batch["sources"]))
                dump(STORE / (name + ".json"), {"checks": checks, "checked_at": now.isoformat()})
                results[name] = batch
            except Exception as exc:
                status[name] = {"error": type(exc).__name__}
    path = STORE / "headlines.json"
    entries, new, changed = update(read(path), {k: results[k] for k in jobs if k in results}, now)
    dump(path, entries)
    export(HEADLINES, entries)
    event = dict(started=now.isoformat(), ended=datetime.now(BEIJING).isoformat(), desks=status,
                 added=new, changed=changed, total=len(entries))
    log = STORE / "scans.json"
    previous = read(log).get("runs", [])
    dump(log, {"runs": [*previous[-2879:], event]})
    print(json.dumps(event, ensure_ascii=False), flush=True)
    return all(status[name].get("responsive", 0) for name in ("小探", "小探3"))


def prune_cache(cache, now):
    """Remove only expired named GDELT packages in this monitor's own store."""
    if cache != STORE / "gdelt" or cache.is_symlink():
        raise ValueError("不允许清理其他缓存")
    cutoff = now.astimezone(timezone.utc).date() - timedelta(days=CACHE_DAYS-1)
    removed = 0
    for path in cache.iterdir():
        match = ARCHIVE.fullmatch(path.name)
        if not match or path.is_symlink() or not path.is_file():
            continue
        try:
            day = datetime.strptime(match[1] or match[2], "%Y%m%d").date()
        except ValueError:
            continue
        if day < cutoff and is_zipfile(path):
            path.unlink()
            removed += 1
    return removed


def cache_one(cache, pair):
    """Fetch one named GDELT batch, never an address found in an article."""
    from index_news_links import download
    key, url = pair
    path = cache / key
    if (path.is_symlink() or not ARCHIVE.fullmatch(key)
            or not url.startswith("https://data.gdeltproject.org/")):
        raise ValueError("非采集器缓存")
    # One staging path per worker slot would leave temporary files behind
    # after a power cut. Use a deterministic path per package instead.
    temp = cache / ("." + key + ".partial")
    try:
        temp.unlink(missing_ok=True)
        download(url, temp)
        temp.replace(path)
        return True
    except (BadZipFile, OSError, ValueError):
        return False
    finally:
        temp.unlink(missing_ok=True)


def refresh(now):
    """Bound catch-up attempts so an unavailable archive cannot stall both desks."""
    from index_news_links import batches, build
    report = STORE / "refresh.json"
    state = read(report)
    last = state.get("time")
    interval = timedelta(minutes=15) if state.get("missing") else REFRESH_INTERVAL
    if (last and (STORE / "observations.jsonl.gz").is_file()
            and timedelta(0) <= now - datetime.fromisoformat(last) < interval):
        return
    cache = STORE / "gdelt"
    if cache.is_symlink():
        raise ValueError("缓存不能指向其他目录")
    cache.mkdir(mode=0o700, exist_ok=True)
    pending = []
    for key, url in reversed(list(batches(now, days=CACHE_DAYS))):
        path = cache / key
        if path.is_symlink():
            raise ValueError("不读取外部链接缓存")
        if not is_zipfile(path):
            pending.append((key, url))
    with ThreadPoolExecutor(max_workers=4) as pool:
        fetched = sum(pool.map(lambda pair: cache_one(cache, pair), pending[:16]))
    counts = build(cache, refresh=False, destination=STORE / "observations.jsonl.gz",
                   now=now, days=CACHE_DAYS)
    removed = prune_cache(cache, now)
    dump(report, dict(time=now.isoformat(), downloaded=fetched, pruned=removed, **counts))
    print("GDELT", counts["loaded"], "missing", len(counts["missing"]), flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    STORE.mkdir(parents=True, exist_ok=True)
    with (STORE / "monitor.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        now = datetime.now(BEIJING).replace(microsecond=0)
        ok = scan(now)
        refresh(now)
        sys.exit(0 if ok else 1)
