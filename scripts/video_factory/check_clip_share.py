"""Measure source usage in an edit decision list before publishing.

Input JSON uses seconds. Set "sources" to a list of {id, seconds, cuts}.
Each cut is [source_in, source_out, edit_in, edit_out]. Use one canonical
id per original across all URLs, speed changes, overlays and excerpts.
A production made without borrowed footage uses an explicit empty list.
Adjacent or overlapping appearances of one original form one continuous run,
even if their source timecodes jump. The run limit is an editorial review
trigger. This check cannot establish originality or identify unlisted footage.
"""
import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path


DEFAULT_RUN_SECONDS = 10


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, float)):
        raise ValueError("Duration and timecodes must be numbers")
    value = Decimal(str(value))
    if not value.is_finite() or value < 0:
        raise ValueError("Invalid timecode")
    # The report serializes seconds as floats. Neither Infinity nor a positive
    # limit rounded down to zero can describe the check that was run.
    if value and not 0 < float(value) < float("inf"):
        raise ValueError("Timecode outside the supported numeric range")
    return value


def _runs(intervals):
    """Yield each union interval and the number of edits contributing to it."""
    count = 0
    for start, stop in sorted(intervals):
        if not count or start > end:
            if count:
                yield begin, end, count
            begin, end, count = start, stop, 1
        else:
            end = max(end, stop)
            count += 1
    if count:
        yield begin, end, count


def _coverage(intervals):
    return sum((end - begin for begin, end, _ in _runs(intervals)), Decimal(0))


def check(plan, *, max_continuous_seconds=DEFAULT_RUN_SECONDS):
    limit = _seconds(max_continuous_seconds)
    if not limit:
        raise ValueError("Expected a positive continuous duration")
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
    rows, review, all_edits = [], [], []
    for key, (total, original, output) in grouped.items():
        all_edits.extend(output)
        used = _coverage(original)
        runs = list(_runs(output))
        durations = [end - begin for begin, end, _ in runs]
        visible = sum(durations)
        longest = max(durations)
        share_ok = 2 * used <= total and 2 * visible <= length
        for begin, end, count in runs:
            if end - begin > limit:
                review.append(dict(id=key, edit_in=float(begin), edit_out=float(end),
                                   seconds=float(end - begin), cuts=count))
        rows.append(dict(id=key, source_percent=float(100 * used / total),
                         edit_percent=float(100 * visible / length),
                         longest_run_seconds=float(longest), share_passed=share_ok,
                         passed=share_ok and longest <= limit))
    return dict(passed=all(row["passed"] for row in rows),
                share_passed=all(row["share_passed"] for row in rows),
                listed_edit_percent=float(100 * _coverage(all_edits) / length),
                max_continuous_seconds=float(limit),
                long_runs=sorted(review, key=lambda run: run["edit_in"]), sources=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, help="JSON edit decision list")
    parser.add_argument("--max-continuous-seconds", default=str(DEFAULT_RUN_SECONDS),
                        help="Flag same-source runs longer than this many seconds (default %(default)s)")
    args = parser.parse_args()
    try:
        plan = json.loads(args.plan.read_text(encoding="utf-8"), parse_float=Decimal)
        result = check(plan, max_continuous_seconds=Decimal(args.max_continuous_seconds))
    except (OSError, KeyError, ValueError, TypeError, InvalidOperation) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
