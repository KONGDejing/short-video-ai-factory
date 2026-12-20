"""Measure source usage in an edit decision list before publishing.

Input JSON uses seconds. Set "sources" to a list of {id, seconds, cuts}.
Each cut is [source_in, source_out, edit_in, edit_out]. Use one canonical
id per original across all URLs, speed changes, overlays and excerpts.
A production made without borrowed footage uses an explicit empty list.
"""
import argparse
import json
from decimal import Decimal
from pathlib import Path


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, float)):
        raise ValueError("Duration and timecodes must be numbers")
    value = Decimal(str(value))
    if not value.is_finite() or value < 0:
        raise ValueError("Invalid timecode")
    return value


def _coverage(intervals):
    covered = end = Decimal(0)
    for start, stop in sorted(intervals):
        covered += max(Decimal(0), stop - max(end, start))
        end = max(end, stop)
    return covered


def check(plan):
    length = _seconds(plan["seconds"])
    if not length or not isinstance(plan["sources"], list):
        raise ValueError("Expected positive edit length and explicit source list")
    grouped = {}
    for source in plan["sources"]:
        key = source["id"]
        total = _seconds(source["seconds"])
        if not isinstance(key, str) or not key.strip() or not total:
            raise ValueError("Missing source id or duration")
        if not isinstance(source["cuts"], list) or not source["cuts"]:
            raise ValueError("Missing source cuts")
        previous, original, output = grouped.setdefault(key.strip(), (total, [], []))
        if previous != total:
            raise ValueError("Conflicting durations for one original")
        for cut in source["cuts"]:
            a, b, c, d = map(_seconds, cut)
            if not (a < b <= total and c < d <= length):
                raise ValueError("Invalid source or edit interval")
            original.append((a, b))
            output.append((c, d))
    rows = []
    for key, (total, original, output) in grouped.items():
        used, visible = _coverage(original), _coverage(output)
        rows.append(dict(id=key, source_percent=float(100 * used / total),
                         edit_percent=float(100 * visible / length),
                         passed=2 * used <= total and 2 * visible <= length))
    return dict(passed=all(row["passed"] for row in rows), sources=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, help="JSON edit decision list")
    args = parser.parse_args()
    try:
        result = check(json.loads(args.plan.read_text(encoding="utf-8"), parse_float=Decimal))
    except (OSError, KeyError, ValueError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
