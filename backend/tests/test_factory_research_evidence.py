"""Offline regressions for the handoff from news discovery to production."""
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from services import factory_news_intake as intake, factory_research as research


NOW = datetime(2026, 12, 25, 10, tzinfo=timezone.utc)
RECORD = {
    "title": "Test CEO transition",
    "kind": "news",
    "url": "https://openai.com/index/test-only/",
    "published_at": "2026-12-25T09:00:00Z",
    "excerpt": "Unverified feed description. " * 20,
}


@pytest.mark.parametrize("kind", ["news", "paper"])
def test_long_feed_summary_cannot_replace_unavailable_original(kind):
    with patch.object(research, "_fetch_url", side_effect=OSError("offline")):
        source, warning = research._load_source({**RECORD, "kind": kind})
    assert source is None
    assert "正文不可用" in warning
    assert RECORD["excerpt"] not in warning


def test_short_article_cannot_send_long_summary_to_production():
    with (patch.object(intake, "COMPANY_SOURCES", [("OpenAI", "feed", "test")]),
          patch.object(research, "_utcnow", return_value=NOW),
          patch.object(research, "_load_feed", return_value=([RECORD], None)),
          patch.object(research, "_fetch_url", return_value=("<main>Not enough text</main>", RECORD["url"]))):
        result = intake.collect_company_news(limit=1)
    assert result["discovered_candidate_count"] == 1
    assert result["article_check_count"] == 1
    assert result["sources"] == []
    assert "正文不可用" in result["warnings"][0]


@pytest.mark.parametrize("marker", [
    {"discovery_only": True},
    {"evidence_scope": "feed_lead"},
    {"date_basis": "feed_updated"},
])
def test_discovery_flags_cannot_be_stripped_by_dated_or_undated_intake(marker):
    record = {**RECORD, **marker}
    assert not research.is_major_event(record)
    with patch.object(research, "_fetch_url") as fetch:
        assert research._load_source(record)[0] is None
        assert intake._article(record, NOW)[0] is None
        assert intake._article({**record, "published_at": None}, NOW)[0] is None
        fetch.assert_not_called()


def test_ordinary_feed_link_uses_only_retrieved_original_text():
    body = "Test article body retrieved from the publisher. " * 12
    with patch.object(research, "_fetch_url", return_value=(f"<main>{body}</main>", RECORD["url"])):
        source, warning = intake._article(RECORD, NOW)
    assert warning is None
    assert research.is_major_event(source)
    assert source["text"].strip() == body.strip()
    assert "excerpt" not in source


@pytest.mark.parametrize(("stamp", "window"), [
    ("2026-12-25T10:00:01Z", None),
    ("2026-12-18T16:00:00Z", 7),
    ("2026-12-18T15:59:59Z", 14),
    ("2026-12-11T16:00:00Z", 14),
    ("2026-12-11T15:59:59Z", 30),
    ("2026-11-25T16:00:00Z", 30),
    ("2026-11-25T15:59:59Z", None),
    (None, None),
])
def test_beijing_calendar_windows(stamp, window):
    published = research._parse_date(stamp)
    assert research.publication_window(published, NOW) == window
    assert research.recent_publication(published, NOW) == (window in (7, 14))
    assert research.recent_publication(published, NOW, days=7) == (window == 7)
    assert research.recent_publication(published, NOW, days=30) == (window is not None)
    assert not research.recent_publication(published, NOW, days=31)


@pytest.mark.parametrize("limit", [1, 2])
def test_fresh_news_precedes_older_major_events_and_monthly_leads_remain_separate(limit):
    rows = [{**RECORD, "url": RECORD["url"] + day, "published_at": day + "T00:00:00Z",
             "title": "Ordinary release" if day == "2026-12-21" else "CEO transition"}
            for day in ("2026-12-03", "2026-12-14", "2026-12-21", "2026-11-25")]
    with (patch.object(research, "_utcnow", return_value=NOW),
          patch.object(research, "_load_feed", return_value=(rows, None)),
          patch.object(research, "_load_daily_papers", return_value=([], None)),
          patch.object(research, "_load_equipment_leads", return_value=([], None)),
          patch.object(research, "VISUAL_SOURCE_URLS", []),
          patch.object(research, "_fetch_url", side_effect=OSError("index unavailable")),
          patch.object(research, "_load_source", side_effect=lambda r: ({**r, "id": r["url"]}, None)) as load):
        result = research.collect_sources(limit)
    assert [r["url"] for r in result["sources"]] == [rows[2]["url"], rows[1]["url"]][:limit]
    assert load.call_count == limit
    [manual] = result["manual_leads"]
    assert manual["url"] == rows[0]["url"]
    assert "excerpt" not in manual and "text" not in manual
    assert not research.is_major_event(manual)
    assert research._load_source(manual)[0] is None


def test_feed_filters_expired_links_and_keeps_month_only_as_metadata():
    items = "".join(f"""<item><title>Test</title><link>{RECORD['url']}{day}</link>
                         <pubDate>{day}T00:00:00Z</pubDate><description>summary</description></item>"""
                    for day in ("2026-11-25", "2026-11-26", "2026-12-12", "2026-12-19"))
    rows = research._parse_feed(f"<rss><channel>{items}</channel></rss>", RECORD["url"], NOW)
    assert len(rows) == 3
    assert [bool(r.get("manual_only")) for r in rows] == [False, False, True]
    assert "excerpt" not in rows[-1]
