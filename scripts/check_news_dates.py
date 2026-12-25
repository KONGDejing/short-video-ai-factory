"""按投稿当天的北京时间，核验新闻和素材日期。近七天优先，近十四天补充，最多三十天。

输入 JSON 文件中的 items 列表需列出 id、kind、url、event_date 和 published_date。
kind 为 report 或 footage，实拍还须提供 captured_date。日期由编辑先转为北京时间
的 YYYY-MM-DD。程序只检查清单和日期范围，来源及拍摄时间仍由编辑核对原件。
第 15 至 30 天的材料须在 selection_reason 中注明对当前事件有什么补充价值。
"""
import argparse
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


def _source_url(value):
    if not isinstance(value, str) or not value or any(c.isspace() for c in value):
        return False
    try:
        parts = urlsplit(value)
        return (parts.scheme in ("http", "https") and bool(parts.hostname)
                and parts.port != 0)
    except ValueError:
        return False


def check(plan, *, today=None):
    """Return a JSON-compatible report. Tests may supply a fixed local date."""
    if today is None:
        today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    if type(today) is not date:
        raise TypeError("today 必须为北京时间的日期")
    first = today - timedelta(days=29)
    errors = []
    tiers = {}
    items = plan.get("items") if isinstance(plan, dict) else None
    if not isinstance(items, list) or not items:
        errors.append("items 必须是非空列表")
        items = []

    seen = {}
    for index, row in enumerate(items):
        path = f"items[{index}]"
        if not isinstance(row, dict):
            errors.append(f"{path} 必须是对象")
            continue
        key = row.get("id")
        if not isinstance(key, str) or not key.strip():
            errors.append(f"{path}.id 必须是非空字符串")
        elif key.strip() in seen:
            errors.append(f"{path}.id 与 {seen[key.strip()]}.id 重复")
        else:
            seen[key.strip()] = path
        if not _source_url(row.get("url")):
            errors.append(f"{path}.url 缺少有效的 HTTP 或 HTTPS 来源网址")
        kind = row.get("kind")
        if kind not in ("report", "footage"):
            errors.append(f"{path}.kind 必须为 report 或 footage")
        fields = ["event_date", "published_date"]
        if kind == "footage" or "captured_date" in row:
            fields.append("captured_date")
        age = 0
        for field in fields:
            value = row.get(field)
            if not isinstance(value, str) or not value.strip():
                errors.append(f"{path}.{field} 缺少日期")
                continue
            try:
                day = date.fromisoformat(value)
            except ValueError:
                day = None
            # fromisoformat also accepts compact dates and ISO week dates.
            if day is None or day.isoformat() != value:
                errors.append(f"{path}.{field} 必须是有效的 YYYY-MM-DD 日期")
            elif day < first:
                errors.append(f"{path}.{field} 为 {day}，早于允许的最早日期 {first}")
            elif day > today:
                errors.append(f"{path}.{field} 为 {day}，晚于投稿日期 {today}")

            else:
                age = max(age, (today - day).days + 1)
        if age and isinstance(key, str):
            tiers[key] = "近7天优先" if age <= 7 else "近14天补充" if age <= 14 else "月内精选"
            reason = row.get("selection_reason")
            if age > 14 and not (isinstance(reason, str) and reason.strip()):
                errors.append(f"{path}.selection_reason 须说明第15至30天材料的补充价值")
    return {"passed": not errors, "errors": errors, "tiers": tiers,
            "priority_start": (today - timedelta(days=6)).isoformat(),
            "supplement_start": (today - timedelta(days=13)).isoformat(),
            "window_start": first.isoformat(), "window_end": today.isoformat()}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main():
    parser = _Parser(description=__doc__)
    parser.add_argument("plan", type=Path, help="新闻素材清单 JSON 文件")
    try:
        path = parser.parse_args().plan
        result = check(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, RecursionError) as exc:
        result = {"passed": False, "errors": [f"无法读取新闻清单：{exc}"]}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
