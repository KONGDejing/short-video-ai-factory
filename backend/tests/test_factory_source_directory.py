"""Directory selection, publication windows and evidence boundaries."""
import csv
from datetime import datetime, timezone
import gzip
import json

import pytest

from services import factory_source_directory as directory
from services.factory_newsroom import validate_packet

NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)


def test_directory_queries_never_fetch_or_count_a_host_twice(tmp_path):
    path = tmp_path / "leads.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        w = csv.writer(stream)
        w.writerow("编号 分组 方向 来源名称 入口网址 地区或语区 检索语言 资料角色 用途 主页检查".split())
        for i, (name, host, language) in enumerate([
            ("海军", "navy.example", "英语"), ("航母", "www.navy.example", "英语"),
            ("航母防务", "desk.example", "中文"), ("无关", "space.example", "英语"),
            ("航母", "user@private.example", "中文")
        ]):
            w.writerow([str(i), "机构", name, name, "https://" + host, "亚洲", language, "报道", name, "未单测"])
    res = directory.shortlist("航母", directory=path, now=NOW, days=14)
    assert res["window"] == ["2026-12-12", "2026-12-25"]
    assert res["scanned"] == 3 and res["matched"] == 2
    assert [lead["id"] for lead in res["leads"]] == ["2", "0"]
    assert all(lead["discovery_only"] for lead in res["leads"])
    assert directory.shortlist("航母", directory=path, language="英语", exclude=["0"])["matched"] == 0
    with pytest.raises(ValueError):
        directory.shortlist("航母", directory=path, days=31)


def test_article_paths_are_index_clues_and_never_confuse_dates(tmp_path):
    p = tmp_path / "links.gz"
    with gzip.open(p, "wt", encoding="utf-8") as stream:
        for host, day, event in [("a", "12-25", "1"), ("b", "12-24", "1"), ("a", "12-23", "2"),
                                 ("c", "12-17", "3"), ("d", "12-02", "4"), ("e", "11-25", "5")]:
            stream.write(json.dumps([host, "2026-" + day, event, f"https://{host}.example/aircraft-carrier-{day}"]) + "\n")
    for days, count in ((7, 1), (14, 2), (30, 3)):
        result = directory.article_links(["aircraft carrier"], index=p, now=NOW, days=days)
        assert len(result["leads"]) == count
        assert result["priority_paths"] == 3
        assert result["discovery_only"]
    assert directory.article_links(["未找到"], index=p, now=NOW)["leads"] == []


def test_missing_directory_degrades_without_promoting_leads(tmp_path, monkeypatch):
    monkeypatch.setattr(directory, "DIRECTORY", tmp_path / "absent")
    monkeypatch.setattr(directory, "article_links", lambda *a, **kw: {"status": "unavailable", "leads": []})
    report = directory.desk_review(NOW)
    assert report["directory"]["status"] == "unavailable"
    assert "sources" not in report and report["warnings"]


def test_newsroom_checks_publication_and_event_dates_independently():
    quote = "An original statement with details"
    source = dict(id="a", text=quote, kind="news", url="https://a.example/news", published_at="2026-12-21")
    packet = dict(facts=[dict(claim="报道发布了新消息", source_id="a", evidence_quote=quote)],
                  event_date="2026-12-17", limitations="仅核实公开报道",
                  visual_requests=[dict(source_id="a", needed_picture="实拍")])
    assert validate_packet(packet, [source], now=NOW)
    for change in (dict(discovery_only=True), dict(evidence_scope="feed_lead"),
                   dict(published_at="2026-11-25"), dict(published_at=None)):
        with pytest.raises(ValueError):
            validate_packet(packet, [{**source, **change}], now=NOW)
    for day in ("未确认", "2026-12-26", "2026-11-25", "2026-12-11"):
        with pytest.raises(ValueError):
            validate_packet({**packet, "event_date": day}, [source], now=NOW)
    assert validate_packet({**packet, "event_date": "2026-11-26", "selection_reason": "首发实拍"}, [source], now=NOW)
