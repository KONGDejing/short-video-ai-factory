"""Bounded candidate intake and rejection audit; no network/model/live database."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, null
from sqlalchemy.orm import sessionmaker

from database import Base
from models.factory import FactoryEvent, FactoryItem, FactoryRelease, FactoryRun
from services import factory_research as research, factory_service as service, factory_visuals as visuals


def source(identifier, **extra):
    return {"id": identifier, "title": identifier, "url": "https://openai.com/news/" + identifier,
            "text": "Original source paragraph. " * 20, "kind": "evergreen", **extra}


def asset(number):
    return {"id": f"asset-{number}", "sha256": f"{number:064x}", "description": "Verified official demonstration"}


def test_direct_demo_does_not_require_auxiliary_visual_reason():
    official = source('launch', visual_ready=True, visual_assets=[asset(i) for i in range(3)])
    background = source('background', visual_ready=True, visual_assets=[asset(i) for i in range(3, 6)])
    brief = {'title': '厂商发布实测演示', 'source_ids': ['launch'], 'visual_source_ids': ['launch']}
    assert service._eligible_candidates([brief], [official, background], 'tech_montage') == [brief]

    auxiliary = {**brief, 'visual_source_ids': ['launch', 'background']}
    candidates, diagnostics = service._eligible_candidates([auxiliary], [official, background],
                                                            'tech_montage', with_diagnostics=True)
    assert not candidates
    assert diagnostics[0]['reasons'][0]['code'] == 'missing_visual_support_reason'


def test_already_reported_news_needs_new_fact_source_for_followup():
    flight = source("flight", kind="news", published_at="2026-11-14", visual_ready=True)
    update = source("update", kind="news", published_at="2026-11-29")
    background = source("archive", visual_ready=True)
    repeated = {"title": "星舰回塔后怎么了", "source_ids": ["flight", "archive"]}
    updated = {"title": "星舰发布飞行调查结果", "source_ids": ["flight", "update"]}
    evergreen = {"title": "归档演示讲解", "source_ids": ["archive"]}

    candidates, diagnostics = service._eligible_candidates(
        [repeated, updated, evergreen], [flight, update, background], "tech_montage",
        with_diagnostics=True, reported_news_ids={"flight", "archive"},
    )

    assert candidates == [updated, evergreen]
    assert diagnostics[0]["reasons"][0]["code"] == "already_reported_news"
    assert diagnostics[0]["reasons"][0]["ids"] == ["flight"]


def test_normal_intake_keeps_catalogue_tail_and_prioritizes_dated_model_news(monkeypatch):
    now = datetime(2026, 11, 11, tzinfo=timezone.utc)
    news = [source(f"news-{i}", kind="news", published_at=now.isoformat()) for i in range(8)]
    news[-1].update(title="Introducing GPT-9 test fixture", published_at=(now - timedelta(days=10)).isoformat())
    papers = [source(f"paper-{i}", kind="paper", published_at=now.isoformat()) for i in range(4)]
    monkeypatch.setattr(research, "_utcnow", lambda: now)
    monkeypatch.setattr(research, "_load_feed", lambda *args: (news, None))
    monkeypatch.setattr(research, "_load_daily_papers", lambda now: (papers, None))
    monkeypatch.setattr(research, "_fetch_url", Mock(side_effect=RuntimeError("offline index fixture")))
    fetch = Mock(side_effect=lambda row: (dict(row), None))
    monkeypatch.setattr(research, "_load_source", fetch)
    result = research.collect_sources(18)
    urls = {row["url"] for row in result["sources"]}
    assert all(url in urls for _, url in research.VISUAL_SOURCE_URLS[-2:])
    assert news[-1]["url"] in urls
    assert result["large_model_search"]["source_ids"] == [news[-1]["id"]]
    assert sum(url in urls for _, url in research.VISUAL_SOURCE_URLS) <= 6
    assert any(row["kind"] == "news" for row in result["sources"])
    assert any(row["kind"] == "paper" for row in result["sources"])
    assert len(result["sources"]) <= 18 and fetch.call_count <= 18


def test_paper_project_slots_rotate_without_starving_catalogue_tail(monkeypatch):
    monkeypatch.setattr(research, "_load_feed", lambda *args: ([], None))
    monkeypatch.setattr(research, "_load_daily_papers", lambda now: ([], None))
    monkeypatch.setattr(research, "_fetch_url", Mock(side_effect=RuntimeError("offline index fixture")))
    monkeypatch.setattr(research, "_load_source", lambda row: (dict(row), None))
    seen = set()
    for day in range(len(research.VISUAL_SOURCE_URLS)):
        monkeypatch.setattr(research, "_utcnow", lambda day=day: datetime(2026, 11, 1, tzinfo=timezone.utc) + timedelta(days=day))
        result = research.collect_sources(12)
        assert len(result["sources"]) <= 12
        assert result["large_model_search"]["status"] == "gap"
        seen.update(row["url"] for row in result["sources"])
    assert all(url in seen for title, url in research.VISUAL_SOURCE_URLS if "论文作者" in title)
    assert all(url in seen for _, url in research.VISUAL_SOURCE_URLS[-2:])


def test_official_model_index_reads_at_most_two_articles_and_requires_original_date(monkeypatch):
    now = datetime(2026, 11, 11, tzinfo=timezone.utc)
    index = 'https://www.anthropic.com/news'
    first = 'https://www.anthropic.com/claude-fixture-7'
    undated = 'https://www.anthropic.com/news/claude-fixture-8'
    pages = {
        index: '<a href="/claude-fixture-7">Claude Fixture 7</a><a href="/news/claude-fixture-8">Claude Fixture 8</a><a href="/news/claude-fixture-9">Claude Fixture 9</a>',
        first: '<title>Claude Fixture 7</title><main><time datetime="2026-11-09T00:00:00Z"></time>' + 'Official dated model evidence. ' * 20 + '</main>',
        undated: '<title>Claude Fixture 8</title><main>' + 'Undated model page. ' * 20 + '</main>',
    }
    fetch = Mock(side_effect=lambda url: (pages[url], url))
    monkeypatch.setattr(research, '_fetch_url', fetch)
    monkeypatch.setattr(research, '_utcnow', lambda: now)
    monkeypatch.setattr(research, '_load_equipment_leads', lambda now: ([], None))
    monkeypatch.setattr(research, '_load_feed', lambda *args: ([], None))
    monkeypatch.setattr(research, '_load_daily_papers', lambda now: ([], None))
    monkeypatch.setattr(research, '_load_source', lambda row: (dict(row), None))
    result = research.collect_sources(18)
    news = [row for row in result['sources'] if row['kind'] == 'news']
    assert len(news) == 1 and news[0]['url'] == first
    assert news[0]['published_at'] == '2026-11-09T00:00:00Z'
    assert [call.args[0] for call in fetch.call_args_list] == [index, first, undated]
    assert any('未取得近期明确日期' in warning for warning in result['warnings'])


def test_asset_ids_are_rejected_with_exact_source_id_hints():
    sources = [source("official-page", visual_ready=True, visual_assets=[asset(1)])]
    candidate = {"title": "Wrong ID namespace", "source_ids": ["asset-1"]}
    eligible, rows = service._eligible_candidates([candidate], sources, "tech_montage", with_diagnostics=True)
    assert eligible == []
    reason = rows[0]["reasons"][0]
    assert reason["code"] == "asset_ids_used_as_source_ids"
    assert reason["source_id_hints"] == {"asset-1": ["official-page"]}


def test_related_pages_can_supply_three_unique_originals_but_not_duplicate_or_uncited_assets():
    left = source("left", visual_assets=[asset(1), asset(2)])
    right = source("right", visual_assets=[asset(3)])
    unrelated = source("unrelated", visual_assets=[asset(4)])
    candidate = {"title": "Same official demonstration", "source_ids": ["left", "right"]}
    assert service._eligible_candidates([candidate], [left, right], "tech_montage") == [candidate]
    duplicate = {**right, "visual_assets": [asset(2)]}
    for sources in ([left, duplicate], [left, duplicate, unrelated]):
        eligible, rows = service._eligible_candidates([candidate], sources, "tech_montage", with_diagnostics=True)
        assert eligible == []
        assert rows[0]["reasons"][0]["verified_unique_assets"] == 2
        assert rows[0]["reasons"][0]["required"] == 3
    auxiliary = {"title": "With supporting picture", "source_ids": ["left"], "visual_source_ids": ["right"]}
    assert service._eligible_candidates([auxiliary], [left, right], "tech_montage") == []


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(service, "SessionLocal", factory)
    monkeypatch.setattr(service, "FACTORY_DIR", tmp_path / "factory")
    monkeypatch.setattr(service, "ensure_memory_available", lambda: None)
    yield factory
    engine.dispose()


def seed(sessions, sources, *, style="tech_montage", target=1):
    with sessions() as db:
        run = FactoryRun(target_count=target, sources=deepcopy(sources), settings_snapshot={"visual_style": style})
        db.add(run); db.commit()
        return run.id


def test_preflight_reaches_new_newsroom_handoff_after_old_catalogue(sessions, monkeypatch):
    old = [source(f"old-{i}", url=url) for i, (_, url) in enumerate(research.VISUAL_SOURCE_URLS)]
    fresh = source("new-hardware", kind="news", editor_id="producer3")
    run_id = seed(sessions, [*old, fresh])
    fetched = []
    def collect(rows, path, *, limit):
        fetched.append(rows[0]["id"])
        assert limit == 16
        return {"status": "ready", "assets": [asset(1), asset(2), asset(3)]}
    monkeypatch.setattr(visuals, "collect_visuals", collect)
    candidate = {"title": "Hardware announcement", "category": "科技热点", "source_ids": [fresh["id"]]}
    calls = Mock(side_effect=[{"candidates": [candidate]}, {"selected": [{"candidate_index": 0}]}])
    monkeypatch.setattr(service, "call_agent", calls)
    service._make_plan(run_id)
    assert fresh["id"] in fetched[:3] and len(fetched) <= 6
    payload = calls.call_args_list[0].args[2]
    assert "source_id" in payload["source_id_contract"] and "asset_id" in payload["source_id_contract"]
    assert next(row for row in payload["source_catalog"] if row["source_id"] == fresh["id"])["editor_hint"] == "producer3"
    with sessions() as db:
        run = db.get(FactoryRun, run_id)
        assert any(row["visual_preflight"]["status"] == "not_checked" for row in run.sources)
        event = db.query(FactoryEvent).filter_by(run_id=run_id, stage="candidate_validation").one()
        assert event.detail["raw_candidates"] == [candidate]
        assert event.detail["diagnostics"][0]["accepted"] is True
        assert db.query(FactoryItem).filter_by(run_id=run_id).count() == 1


def test_partial_per_page_preflight_preserves_valid_joint_evidence(sessions, monkeypatch):
    sources = [source("left", kind="news"), source("right", kind="news")]
    run_id = seed(sessions, sources)
    monkeypatch.setattr(visuals, "collect_visuals", lambda rows, path, limit: {"status": "insufficient",
        "assets": [asset(1), asset(2)] if rows[0]["id"] == "left" else [asset(3)]})
    candidate = {"title": "Joint evidence", "category": "科技热点", "source_ids": ["left", "right"]}
    monkeypatch.setattr(service, "call_agent", Mock(side_effect=[{"candidates": [candidate]}, {"selected": [{"candidate_index": 0}]}]))
    service._make_plan(run_id)
    with sessions() as db:
        run = db.get(FactoryRun, run_id)
        assert all(row["visual_ready"] is False for row in run.sources)
        assert run.plan["candidates"] == [candidate]


def test_material_only_rejection_is_saved_without_model_retry(sessions, monkeypatch):
    run_id = seed(sessions, [source("empty"), source("other")])
    monkeypatch.setattr(visuals, "collect_visuals", lambda rows, path, limit: {"status": "insufficient", "assets": []}
        if rows[0]["id"] == "empty" else {"status": "ready", "assets": [asset(1), asset(2), asset(3)]})
    candidate = {"title": "No matching visual evidence", "source_ids": ["empty"]}
    calls = Mock(return_value={"candidates": [candidate]})
    monkeypatch.setattr(service, "call_agent", calls)
    with pytest.raises(ValueError, match="有效选题0"):
        service._make_plan(run_id)
    assert calls.call_count == 1
    with sessions() as db:
        event = db.query(FactoryEvent).filter_by(run_id=run_id, stage="candidate_validation").one()
        assert event.detail["raw_candidates"] == [candidate]
        assert event.detail["diagnostics"][0]["reasons"][0]["code"] == "insufficient_verified_visuals"
        assert db.query(FactoryItem).count() == 0


def test_clock_tech_editor_checks_dated_product_news_and_can_choose_ready_alternative(sessions, monkeypatch):
    day = "2026-11-20"
    records = [source("text-only-launch", kind="news", published_at=day),
               source("product-demo", kind="news", published_at=day),
               source("financing", kind="news", published_at=day, title="Company prices initial public offering")]
    run_id = seed(sessions, records)
    with sessions() as db:
        run = db.get(FactoryRun, run_id)
        run.trigger = "release_clock"
        run.settings_snapshot = {**run.settings_snapshot, "production_day": day, "news_first": True,
                                 "editor_quotas": {"producer": 1, "producer2": 0, "producer3": 0}}
        db.commit()
    collect = Mock(side_effect=lambda rows, path, limit: {"status": "ready", "assets": [asset(1), asset(2), asset(3)]}
                   if rows[0]["id"] == "product-demo" else {"status": "insufficient", "assets": []})
    monkeypatch.setattr(visuals, "collect_visuals", collect)
    text_only = {"title": "Product launch", "freshness": "news", "source_ids": ["text-only-launch"]}
    demo = {"title": "Product demo", "freshness": "news", "source_ids": ["product-demo"]}
    calls = Mock(side_effect=[{"candidates": [text_only]}, {"candidates": [demo]},
                              {"selected": [{"candidate_index": 0}]}])
    monkeypatch.setattr(service, "call_agent", calls)

    service._make_plan(run_id)

    assert [call.args[0][0]["id"] for call in collect.call_args_list] == ["text-only-launch", "product-demo"]
    assert [call.args[1] for call in calls.call_args_list] == ["researcher", "researcher", "director"]
    with sessions() as db:
        item = db.query(FactoryItem).filter_by(run_id=run_id).one()
        assert item.brief["source_ids"] == ["product-demo"]


@pytest.mark.parametrize(("prior_platform", "space_ready", "major", "chosen"), [
    (None, True, False, "space"),
    (None, False, False, "demo"),
    (None, True, True, "demo"),
    ("kuaishou", True, False, "demo"),
    ("douyin", True, False, "space"),
])
def test_clock_space_focus_prioritizes_verified_new_topics_per_platform(
        sessions, monkeypatch, prior_platform, space_ready, major, chosen):
    # Exercise the opt-in slot policy independently of the current on-demand defaults.
    policy = service.editorial_policy()
    policy['production']['space_focus_per_platform']['kuaishou'] = 1
    monkeypatch.setattr(service, 'editorial_policy', lambda: policy)
    day = "2026-11-27"
    space = source("space", title="Voyager 1 reaches a deep space milestone", kind="news",
                   published_at="2026-11-24", url="https://www.nasa.gov/missions/voyager/fixture/")
    demo = source("demo", title="Company acquisition" if major else "Product demo",
                  kind="news", published_at=day, editor_id="producer")
    run_id = seed(sessions, [demo, space])
    with sessions() as db:
        slot = FactoryRelease(due_at=datetime(2026, 11, 27), platforms=["kuaishou"])
        db.add(slot)
        db.flush()
        run = db.get(FactoryRun, run_id)
        run.trigger = "release_clock"
        run.settings_snapshot = {**run.settings_snapshot, "production_day": day, "news_first": True,
                                 "release_slot_ids": [slot.id],
                                 "editor_quotas": {"producer": 1, "producer2": 0, "producer3": 0}}
        if prior_platform:
            prior = FactoryRun(target_count=1, status="completed", active_slot=null())
            db.add(prior)
            db.flush()
            db.add(FactoryItem(run_id=prior.id, position=0, status="completed", brief={
                "title": "星舰返回时发生了什么", "source_ids": ["prior-launch"],
                "distribution": {"day": day, "platform": prior_platform},
            }))
        db.commit()

    def collect(rows, path, *, limit):
        if rows[0]["id"] == "space" and not space_ready:
            return {"status": "insufficient", "assets": []}
        return {"status": "ready", "assets": [asset(1), asset(2), asset(3)]}

    briefs = [
        {"title": "产品演示看什么", "freshness": "news", "source_ids": ["demo"]},
        {"title": "旅行者1号飞进深空", "freshness": "news", "source_ids": ["space"]},
    ]
    monkeypatch.setattr(visuals, "collect_visuals", collect)
    calls = Mock(side_effect=[{"candidates": briefs}, {"selected": [{"candidate_index": 0}]}])
    monkeypatch.setattr(service, "call_agent", calls)

    service._make_plan(run_id)

    with sessions() as db:
        item = db.query(FactoryItem).filter_by(run_id=run_id).one()
        assert item.brief["source_ids"] == [chosen]
        priority = db.get(FactoryRun, run_id).plan["editorial_priority"]
        assert priority["space_focus_due"] is (prior_platform != "kuaishou")
        assert priority["space_candidate_indices"] == ([1] if space_ready and prior_platform != "kuaishou" else [])


def test_saved_material_shortfall_plans_ready_editors_without_second_selection(sessions, monkeypatch):
    day = "2026-11-19"
    records = [source("demo"), source("launch"), source("paper")]
    records[1].update(kind="news", published_at=day)
    briefs = [
        {"title": "Demo", "editor_track": "technology_scenes", "source_ids": ["demo"]},
        {"title": "Launch", "editor_track": "technology_scenes", "source_ids": ["launch"], "freshness": "news"},
        {"title": "Paper", "editor_track": "paper_explainer", "source_ids": ["paper"]},
    ]
    run_id = seed(sessions, records, target=6)
    with sessions() as db:
        run = db.get(FactoryRun, run_id)
        run.settings_snapshot = {**run.settings_snapshot, "production_day": day, "news_first": True,
                                 "editor_quotas": {"producer": 4, "producer2": 0, "producer3": 2}}
        run.plan = {"candidates": briefs, "production_quotas": {"producer": 2, "producer2": 0, "producer3": 0},
                    "material_shortfall": {"producer": 2, "producer2": 0, "producer3": 2}}
        db.commit()
    director = Mock()
    monkeypatch.setattr(service, "call_agent", director)
    service._make_plan(run_id)
    director.assert_not_called()
    with sessions() as db:
        run = db.get(FactoryRun, run_id)
        assert run.target_count == 6
        items = db.query(FactoryItem).filter_by(run_id=run_id).order_by(FactoryItem.position).all()
        assert [item.brief["title"] for item in items] == ["Launch", "Demo"]
        assert all(item.brief["editor_id"] == "producer" for item in items)


def test_id_format_retry_has_exact_feedback_and_stops_after_two_attempts(sessions, monkeypatch):
    run_id = seed(sessions, [source("page", visual_assets=[asset(1)])], style="cards")
    candidate = {"title": "Mislabelled reference", "source_ids": ["asset-1"]}
    calls = Mock(return_value={"candidates": [candidate]})
    monkeypatch.setattr(service, "call_agent", calls)
    with pytest.raises(ValueError, match="有效选题0"):
        service._make_plan(run_id)
    assert calls.call_count == 2
    feedback = calls.call_args_list[1].args[2]["candidate_feedback"]
    assert feedback[0]["reasons"][0]["source_id_hints"] == {"asset-1": ["page"]}
    with sessions() as db:
        events = db.query(FactoryEvent).filter_by(run_id=run_id, stage="candidate_validation").all()
        assert len(events) == 2 and all(event.detail["raw_candidates"] == [candidate] for event in events)
        assert db.query(FactoryItem).count() == 0


def test_coverage_uses_cited_original_evidence_not_model_tags_or_edge_app_labels(sessions, monkeypatch):
    run_id = seed(sessions, [source("phonon", title="Phonon端侧语音合成", text="On-device speech synthesis application; runs offline on Apple M4 CPU and NPU at 40 TOPS.")], style="cards")
    candidate = {"title": "Phonon端侧语音合成应用", "category": "AI工具应用", "source_ids": ["phonon"],
                 "topics": ["大模型", "端侧芯片", "算力基础设施"]}
    calls = Mock(side_effect=[{"candidates": [candidate]}, {"selected": [{"candidate_index": 0}]}])
    monkeypatch.setattr(service, "call_agent", calls)
    service._make_plan(run_id)
    with sessions() as db:
        coverage = db.get(FactoryRun, run_id).plan["topic_coverage"]
        assert coverage["candidate_topics"]["AI工具应用"]
        assert {"大模型", "端侧芯片", "算力基础设施"} <= set(coverage["candidate_gaps"])
        assert {"大模型", "端侧芯片", "算力基础设施"} <= set(coverage["source_gaps"])
        event = db.query(FactoryEvent).filter_by(run_id=run_id, stage="topic_coverage").one()
        assert "航天与宇宙" in event.detail["source_topics"]
    assert "每日必须主动检查通用大模型" in calls.call_args_list[0].args[2]["coverage_instruction"]


def test_one_candidate_can_cover_multiple_topics_only_with_cited_text(sessions, monkeypatch):
    record = source("model-chip", title="GPT-9 model release and Snapdragon 8 fixture chip architecture", kind="news",
        published_at="2026-11-11T00:00:00Z", text="Introducing GPT-9 fixture model. The Snapdragon 8 fixture chip has 3 nm silicon and 40 TOPS.")
    run_id = seed(sessions, [record], style="cards")
    candidate = {"title": "大语言模型与Snapdragon 8芯片", "source_ids": [record["id"]]}
    monkeypatch.setattr(service, "call_agent", Mock(side_effect=[{"candidates": [candidate]}, {"selected": [{"candidate_index": 0}]}]))
    service._make_plan(run_id)
    with sessions() as db:
        coverage = db.get(FactoryRun, run_id).plan["topic_coverage"]
        assert coverage["candidate_topics"]["大模型"][0]["candidate_index"] == 0
        assert coverage["candidate_topics"]["端侧芯片"][0]["candidate_index"] == 0
        assert "40 TOPS" in coverage["source_topics"]["端侧芯片"][0]["evidence"]


def test_generic_gemini_or_world_model_is_not_large_model_evolution(sessions, monkeypatch):
    record = source("genie", title="Genie world model uses Gemini", text="This world model demonstration mentions Gemini and model performance.",
                    published_at="2026-11-11T00:00:00Z", kind="news")
    run_id = seed(sessions, [record], style="cards")
    candidate = {"title": "Gemini模型世界演示", "source_ids": [record["id"]], "topics": ["大模型"]}
    monkeypatch.setattr(service, "call_agent", Mock(side_effect=[{"candidates": [candidate]}, {"selected": [{"candidate_index": 0}]}]))
    service._make_plan(run_id)
    with sessions() as db:
        coverage = db.get(FactoryRun, run_id).plan["topic_coverage"]
        assert "大模型" in coverage["source_gaps"] and "大模型" in coverage["candidate_gaps"]


def test_second_editor_requires_real_dynamic_materials_and_no_paper_shortcut():
    evidence = source('launch')
    brief = {'title':'新装备真实动作', 'category':'科技成果', 'editor_id':'producer2',
             'editor_track':'technology_scenes', 'source_ids':['launch']}
    accepted, diagnostics = service._eligible_candidates([brief], [evidence], 'tech_montage', with_diagnostics=True)
    assert accepted == []
    assert {r['code'] for r in diagnostics[0]['reasons']} == {'insufficient_verified_visuals'}
    evidence['visual_assets'] = [asset(i) for i in range(3)]
    assert service._eligible_candidates([brief], [evidence], 'tech_montage') == [brief]
    paper = {**brief, 'category':'论文讲解', 'editor_track':'paper_explainer'}
    accepted, diagnostics = service._eligible_candidates([paper], [evidence], 'tech_montage', with_diagnostics=True)
    assert accepted == []
    assert 'paper_track_retired' in {r['code'] for r in diagnostics[0]['reasons']}
