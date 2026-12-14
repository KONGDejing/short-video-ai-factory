"""Publication state and idempotency checks with no browser or network access."""
from pathlib import Path
import json
from types import SimpleNamespace
from unittest.mock import Mock
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models.factory import FactoryConfig, FactoryEvent, FactoryItem, FactoryPublication, FactoryRun, FactoryWorkOrder
from services import creator_connector, factory_publishing, factory_service, factory_resources, xiaohongshu_connector


@pytest.fixture
def publishing(tmp_path, monkeypatch):
    # These tests exercise publication state. Real history/visual collision
    # checks have their own isolated DB and encoded-video regression tests.
    monkeypatch.setattr(factory_publishing, 'require_fresh_publication', lambda *a: {'passed': True})
    from services import factory_topic_history
    monkeypatch.setattr(factory_topic_history, 'require_fresh_topic', lambda *a: {'passed': True})
    # These legacy tests isolate the existing upload/receipt state machine.
    # Current distribution/quota/manual-platform guards have dedicated tests.
    monkeypatch.setattr(factory_publishing, "guard_publication", lambda *args, **kwargs: None)
    monkeypatch.setattr(factory_publishing, "require_automation", lambda platform: None)
    monkeypatch.setattr(factory_publishing, 'require_owner_attribution', lambda variant: None)
    monkeypatch.setattr(factory_publishing, 'require_douyin_title', lambda variant: None)
    monkeypatch.setattr(factory_resources, "memory_state", lambda **kwargs: {"blocked": False})
    engine = create_engine(f"sqlite:///{tmp_path / 'publishing.db'}")
    Base.metadata.create_all(engine, tables=[FactoryConfig.__table__, FactoryRun.__table__, FactoryItem.__table__,
                                            FactoryPublication.__table__, FactoryEvent.__table__, FactoryWorkOrder.__table__])
    sessions = sessionmaker(bind=engine)
    results = {}

    def enqueue(action, payload=None):
        command_id = str(uuid.uuid4())
        result = {"command_id": command_id, "action": action, "status": "queued",
                  "message": "Test command queued"}
        results[command_id] = result
        return dict(result)

    submit = Mock(side_effect=enqueue)
    get_result = Mock(side_effect=lambda command_id: dict(results[command_id]))
    monkeypatch.setattr(factory_publishing, "SessionLocal", sessions)
    monkeypatch.setattr(factory_service, "SessionLocal", sessions)
    monkeypatch.setattr(xiaohongshu_connector, "submit_command", submit)
    monkeypatch.setattr(xiaohongshu_connector, "command_result", get_result)
    monkeypatch.setattr(xiaohongshu_connector, "connection_state", lambda: {"authenticated": True, "capabilities": {"prepare": True, "publish": True}})

    video, cover = tmp_path / "fixture.mp4", tmp_path / "cover.png"
    video.write_bytes(b"fixture, never uploaded")
    cover.write_bytes(b"fixture, never uploaded")
    with sessions() as db:
        db.add(FactoryConfig(id=1, auto_publish_xiaohongshu=True, platforms=["xiaohongshu", "douyin", "kuaishou", "bilibili"]))
        run = FactoryRun(status="completed", target_count=1, completed_count=1,
                         report={"production": {"completed": 1, "published": 0, "submitted": 0}})
        db.add(run)
        db.flush()
        item = FactoryItem(run_id=run.id, position=0, status="completed",
                           brief={"title": "AI 教程", "category": "教程"},
                           content={"title": "AI 教程", "script": "经过审核的测试文案"},
                           media={"video_path": str(video), "cover_path": str(cover)},
                           packages=[{"platform": "xiaohongshu", "title": "AI 教程",
                                      "caption": "使用指南", "tags": ["AI"],
                                      "status": "package_ready", "published": False}])
        db.add(item)
        db.commit()
        run_id, item_id = run.id, item.id
    yield SimpleNamespace(sessions=sessions, results=results, submit=submit, get_result=get_result,
                          run_id=run_id, item_id=item_id)
    engine.dispose()


def _prepared_job(env, db):
    job = factory_publishing.begin_publication(db, env.item_id, "prepare")
    env.results[job.command_id] = {"command_id": job.command_id, "status": "prepared",
                                   "message": "已上传并填写，未发布", "uploaded": True,
                                   "published": False, "ai_disclosure": "笔记含AI合成内容"}
    return factory_publishing.refresh_job(db, job)


def test_prepared_is_not_counted_as_submitted_or_public(publishing):
    env = publishing
    with env.sessions() as db:
        job = _prepared_job(env, db)
        item = db.get(FactoryItem, env.item_id)
        detail = factory_service.run_detail(db, db.get(FactoryRun, env.run_id))
        assert job.status == "prepared"
        assert item.packages[0]["status"] == "prepared"
        assert item.packages[0]["published"] is False
        assert "submission_evidence" not in item.packages[0]
        assert detail["report"]["production"]["submitted"] == 0
        assert detail["report"]["production"]["published"] == 0
        assert detail["items"][0]["xiaohongshu_job"]["status"] == "prepared"


def test_repeated_item_action_queues_only_one_command_across_sessions(publishing):
    env = publishing
    with env.sessions() as first:
        first_id = factory_publishing.begin_publication(first, env.item_id, "prepare").id
    with env.sessions() as second:
        repeated = factory_publishing.begin_publication(second, env.item_id, "prepare")
        assert repeated.id == first_id
        assert second.query(FactoryPublication).count() == 1
    env.submit.assert_called_once()
    assert env.submit.call_args.args[0] == "prepare"
    assert env.submit.call_args.args[1]["item_id"] == env.item_id


def test_media_quality_hold_prevents_any_upload_or_submission(publishing):
    env = publishing
    with env.sessions() as db:
        item = db.get(FactoryItem, env.item_id)
        item.media = {**item.media, "publication_hold": "型号口播待复核"}
        db.commit()
        for action in ("prepare", "publish"):
            with pytest.raises(ValueError, match="暂缓提交"):
                factory_publishing.begin_publication(db, env.item_id, action)
    env.submit.assert_not_called()


def test_single_source_news_blocks_before_reservation_and_connector(publishing, monkeypatch, tmp_path):
    env = publishing
    reserve = Mock()
    monkeypatch.setattr(factory_publishing, 'guard_publication', reserve)
    plan = tmp_path / 'news-edl.json'
    plan.write_text(json.dumps([{'kind': 'official_video', 'source_sha256': 'a' * 64} for _ in range(13)]))
    with env.sessions() as db:
        item = db.get(FactoryItem, env.item_id)
        item.media = {**item.media, 'renderer_kind': 'official_news_commentary_excerpt', 'edl_path': str(plan)}
        db.commit()
        for action in ('prepare', 'publish'):
            with pytest.raises(ValueError, match='同一条第三方原片'):
                factory_publishing.begin_publication(db, item.id, action)
        assert db.query(FactoryPublication).count() == 0
    reserve.assert_not_called()
    env.submit.assert_not_called()


def test_originality_rule_does_not_rewrite_or_replay_existing_receipt(publishing):
    env = publishing
    with env.sessions() as db:
        item = db.get(FactoryItem, env.item_id)
        item.media = {**item.media, 'renderer_kind': 'official_news_audio_excerpt'}
        old = FactoryPublication(item_id=item.id, platform='xiaohongshu', action='publish', status='submitted',
                                 result={'message': 'historical receipt retained'})
        db.add(old);db.commit()
        same = factory_publishing.begin_publication(db, item.id, 'publish')
        assert same.id == old.id and same.status == 'submitted'
        assert same.result == {'message': 'historical receipt retained'}
    env.submit.assert_not_called()


@pytest.mark.parametrize("old_media,paper", [(True, False), (False, True)])
def test_unverified_reuse_or_paper_without_original_blocks_new_submission(publishing, old_media, paper):
    env = publishing
    with env.sessions() as db:
        item = db.get(FactoryItem, env.item_id)
        if old_media:
            item.media = {**item.media, "renderer_kind": "tech_montage", "renderer_version": 3}
        if paper:
            item.content = {**item.content, "sources": [{"url": "https://arxiv.org/abs/0000.00000", "kind": "paper"}]}
        db.commit()
        for action in ("prepare", "publish"):
            with pytest.raises(ValueError, match="暂缓提交"):
                factory_publishing.begin_publication(db, env.item_id, action)
    env.submit.assert_not_called()


def test_new_upload_cannot_replace_another_prepared_video(publishing, monkeypatch):
    env = publishing
    monkeypatch.setattr(xiaohongshu_connector, "connection_state", lambda: {
        "authenticated": True, "prepared_item_id": "another-item"})
    with env.sessions() as db:
        with pytest.raises(ValueError, match="不能覆盖"):
            factory_publishing.begin_publication(db, env.item_id, "prepare")
    env.submit.assert_not_called()


def test_another_queued_upload_reserves_the_platform(publishing):
    env = publishing
    with env.sessions() as db:
        other = FactoryItem(run_id=env.run_id, position=1, status="completed")
        db.add(other)
        db.flush()
        db.add(FactoryPublication(item_id=other.id, platform="xiaohongshu", action="prepare", status="queued"))
        db.commit()
        with pytest.raises(ValueError, match="不能覆盖"):
            factory_publishing.begin_publication(db, env.item_id, "prepare")
    env.submit.assert_not_called()


def test_removed_platform_cannot_upload_or_submit_existing_short_video(publishing):
    env = publishing
    with env.sessions() as db:
        db.get(FactoryConfig, 1).platforms = ["xiaohongshu", "douyin", "kuaishou"]
        db.commit()
        for action in ("prepare", "publish"):
            with pytest.raises(ValueError, match="已暂停短视频发布"):
                factory_publishing.begin_publication(db, env.item_id, action, "bilibili")
    env.submit.assert_not_called()


@pytest.mark.parametrize("prepare_status", [None, "queued", "running", "failed"])
def test_publish_requires_a_confirmed_prepared_job(publishing, prepare_status):
    env = publishing
    with env.sessions() as db:
        if prepare_status is not None:
            command_id = str(uuid.uuid4())
            env.results[command_id] = {"status": prepare_status, "message": "not prepared"}
            db.add(FactoryPublication(item_id=env.item_id, action="prepare", status=prepare_status,
                                      command_id=command_id))
            db.commit()
        with pytest.raises(ValueError, match="先上传"):
            factory_publishing.begin_publication(db, env.item_id, "publish")
        assert db.query(FactoryPublication).filter_by(action="publish").count() == 0
    env.submit.assert_not_called()


def test_confirmed_submission_persists_evidence_without_claiming_public_visibility(publishing):
    env = publishing
    evidence = {"type": "success_page", "text": "发布成功",
                "url": "https://creator.xiaohongshu.com/publish/success"}
    with env.sessions() as db:
        _prepared_job(env, db)
        job = factory_publishing.begin_publication(db, env.item_id, "publish")
        env.results[job.command_id] = {"status": "submitted", "message": "平台确认已提交，等待审核",
                                       "item_id": env.item_id, "evidence": evidence}
        job = factory_publishing.refresh_job(db, job)
        item = db.get(FactoryItem, env.item_id)
        detail = factory_service.run_detail(db, db.get(FactoryRun, env.run_id))
        assert job.status == "submitted"
        assert job.result["evidence"] == evidence
        assert item.packages[0]["status"] == "submitted"
        assert item.packages[0]["submission_evidence"] == evidence
        assert item.packages[0]["published"] is False
        assert detail["report"]["production"]["submitted"] == 1
        assert detail["report"]["production"]["published"] == 0
        # A newly rendered preview must never inherit this version's receipt.
        from config import settings
        original_media = dict(item.media)
        item.media = {**original_media, "preview": {
            "video_path": str(settings.STORAGE_DIR / "factory/preview/new-video.mp4"),
            "duration": 48, "style": "tech_montage", "published": True,
        }}
        db.commit()
        versioned = factory_service.run_detail(db, db.get(FactoryRun, env.run_id))
        assert versioned["items"][0]["preview"]["published"] is False
        assert versioned["items"][0]["preview"]["video_url"].endswith("/preview/new-video.mp4")
        assert item.media["video_path"] == original_media["video_path"]
        assert versioned["items"][0]["packages"][0]["status"] == "submitted"
        # Polling and a duplicate submission request must not enqueue or log again.
        events = db.query(FactoryEvent).count()
        assert factory_publishing.begin_publication(db, env.item_id, "publish").id == job.id
        assert db.query(FactoryEvent).count() == events
    assert env.submit.call_count == 2  # One prepare, one publish.


def test_submitted_status_without_any_receipt_is_not_reported_as_success(publishing):
    env = publishing
    with env.sessions() as db:
        _prepared_job(env, db)
        job = factory_publishing.begin_publication(db, env.item_id, "publish")
        env.results[job.command_id] = {"status": "submitted", "message": "clicked", "evidence": {}}
        factory_publishing.refresh_job(db, job)
        item = db.get(FactoryItem, env.item_id)
        assert job.status != "submitted"
        assert item.packages[0]["status"] != "submitted"
        assert item.packages[0]["published"] is False


def test_failure_proven_before_submit_can_prepare_and_retry_without_new_job(publishing):
    env = publishing
    with env.sessions() as db:
        prepared = _prepared_job(env, db)
        job = factory_publishing.begin_publication(db, env.item_id, "publish")
        first_id, first_command = job.id, job.command_id
        env.results[first_command] = {"status": "failed", "submission_attempted": False,
                                      "message": "未找到控件，尚未点击"}
        factory_publishing.refresh_job(db, job)
        reupload = factory_publishing.begin_publication(db, env.item_id, "prepare")
        assert reupload.id == prepared.id
        env.results[reupload.command_id] = {"status": "prepared", "message": "已重新准备"}
        factory_publishing.refresh_job(db, reupload)
        retry = factory_publishing.begin_publication(db, env.item_id, "publish")
        assert retry.id == first_id
        assert retry.command_id != first_command
        assert retry.status == "queued"
        assert db.query(FactoryPublication).count() == 2
        event = db.query(FactoryEvent).filter_by(stage="platform_retry").one()
        assert event.detail["previous_command_id"] == first_command
    assert env.submit.call_count == 4


@pytest.mark.parametrize("result", [
    {"status": "failed"},
    {"status": "failed", "submission_attempted": True},
    {"status": "failed", "submission_attempted": False, "submission_uncertain": True},
])
def test_unknown_or_attempted_submission_is_never_retried(publishing, result):
    env = publishing
    with env.sessions() as db:
        _prepared_job(env, db)
        job = factory_publishing.begin_publication(db, env.item_id, "publish")
        command_id = job.command_id
        env.results[command_id] = result
        factory_publishing.refresh_job(db, job)
        assert factory_publishing.begin_publication(db, env.item_id, "publish").command_id == command_id
        with pytest.raises(ValueError, match="禁止重复发布"):
            factory_publishing.begin_publication(db, env.item_id, "prepare")
    assert env.submit.call_count == 2


def test_connector_rejects_unsafe_paths_bad_titles_and_non_uuid_ids(tmp_path, monkeypatch):
    # Exercise validation only. No process may start, even if a future regression
    # accidentally gets past the first validation layer.
    monkeypatch.setattr(xiaohongshu_connector, "PROJECT_ROOT", tmp_path)
    start = Mock(side_effect=AssertionError("A validation test must not start a browser"))
    monkeypatch.setattr(xiaohongshu_connector, "_ensure_daemon", start)
    storage = tmp_path / "backend" / "storage"
    storage.mkdir(parents=True)
    video = storage / "video.mp4"
    video.write_bytes(b"not a real upload")
    outside = tmp_path / "private.mp4"
    outside.write_bytes(b"private fixture")
    symlink = storage / "escape.mp4"
    symlink.symlink_to(outside)
    valid = {"item_id": "test-item", "video_path": str(video), "title": "标题", "caption": "正文"}
    for payload in ({**valid, "video_path": str(outside)}, {**valid, "video_path": str(symlink)},
                    {**valid, "title": "长" * 21}, {**valid, "item_id": "../../private"}):
        with pytest.raises(ValueError):
            xiaohongshu_connector.submit_command("prepare", payload)
    with pytest.raises(ValueError):
        xiaohongshu_connector.command_result("../../state.json")
    start.assert_not_called()


@pytest.fixture
def creator_publishing(publishing, monkeypatch):
    env = publishing
    env.states = {platform: {"authenticated": True, "session_active": True,
                            "capabilities": {"prepare": True, "publish": True}}
                  for platform in ("douyin", "kuaishou", "bilibili")}
    def enqueue(platform, action, payload=None):
        identifier = str(uuid.uuid4())
        result = {"command_id": identifier, "platform": platform, "action": action,
                  "status": "queued", "message": "Test only"}
        env.results[identifier] = result
        return dict(result)
    env.creator_submit = Mock(side_effect=enqueue)
    monkeypatch.setattr(creator_connector, "submit_command", env.creator_submit)
    monkeypatch.setattr(creator_connector, "command_result", lambda platform, identifier: dict(env.results[identifier]))
    monkeypatch.setattr(creator_connector, "connection_state", lambda platform: dict(env.states[platform]))
    with env.sessions() as db:
        item = db.get(FactoryItem, env.item_id)
        item.packages = item.packages + [
            {"platform": platform, "title": "AI 教程", "caption": "使用指南", "tags": ["AI"],
             "video_path": item.media["video_path"], "cover_path": item.media["cover_path"],
             "status": "package_ready", "published": False} for platform in env.states]
        db.commit()
    return env


def test_hotspot_selection_only_goes_to_its_own_platform(creator_publishing):
    env = creator_publishing
    ks_topic = {'title': '城市科技展公布参观人数', 'query': '科技展', 'hotspot_id': '42'}
    with env.sessions() as db:
        item = db.get(FactoryItem, env.item_id)
        item.brief = {**item.brief, 'kuaishou_hot_topic': ks_topic, 'douyin_hot_topic': {'title': '科技展闭幕'}}
        db.commit()
        factory_publishing.begin_publication(db, item.id, 'prepare', 'kuaishou')
        command = env.creator_submit.call_args.args[2]
        assert command['kuaishou_hot_topic'] == ks_topic
        assert command['hotspot_subjects'][0] == ks_topic['title']
        assert '科技展闭幕' not in command['hotspot_subjects']
        factory_publishing.begin_publication(db, item.id, 'prepare', 'douyin')
        command = env.creator_submit.call_args.args[2]
        assert 'kuaishou_hot_topic' not in command
        assert 'cover_path' not in command
        assert command['hotspot_subjects'][0] == '科技展闭幕'


def test_kuaishou_rejects_stale_frame_after_poster_approval(creator_publishing, monkeypatch, tmp_path):
    from services import factory_cover_art
    env = creator_publishing
    monkeypatch.setattr(factory_cover_art, 'approved_editorial_cover', lambda *_: (tmp_path / 'poster.png', {}))
    with env.sessions() as db:
        item = db.get(FactoryItem, env.item_id)
        item.media = {**item.media, 'editorial_cover': {'reviewed': True}}
        db.commit()
        with pytest.raises(ValueError, match='快手发布包封面与本条定稿不一致'):
            factory_publishing.begin_publication(db, item.id, 'prepare', 'kuaishou')
        env.creator_submit.assert_not_called()


def _creator_prepared(env, db, platform="douyin"):
    job = factory_publishing.begin_publication(db, env.item_id, "prepare", platform=platform)
    env.results[job.command_id] = {"platform": platform, "status": "prepared", "message": "Test prepared",
                                   "item_id": env.item_id, "uploaded": True, "published": False}
    env.states[platform]["prepared_item_id"] = env.item_id
    return factory_publishing.refresh_job(db, job)


def test_creator_platforms_have_separate_idempotent_jobs(creator_publishing):
    env = creator_publishing
    with env.sessions() as db:
        identifiers = []
        for platform in env.states:
            job = factory_publishing.begin_publication(db, env.item_id, "prepare", platform=platform)
            identifiers.append(job.id)
            assert job.platform == platform
            assert factory_publishing.begin_publication(db, env.item_id, "prepare", platform=platform).id == job.id
        assert len(set(identifiers)) == 3
        assert db.query(FactoryPublication).count() == 3
    assert env.creator_submit.call_count == 3
    assert {call.args[0] for call in env.creator_submit.call_args_list} == set(env.states)
    env.submit.assert_not_called()


@pytest.mark.parametrize("authenticated,enabled", [(False, True), (True, False)])
def test_unverified_creator_capability_never_creates_upload_job(creator_publishing, authenticated, enabled):
    env = creator_publishing
    env.states["douyin"] = {"authenticated": authenticated, "capabilities": {"prepare": enabled}}
    with env.sessions() as db:
        with pytest.raises(ValueError, match="扫码|真实联调"):
            factory_publishing.begin_publication(db, env.item_id, "prepare", platform="douyin")
        assert db.query(FactoryPublication).count() == 0
    env.creator_submit.assert_not_called()


def test_one_platform_preparation_cannot_authorize_another_platform(creator_publishing):
    env = creator_publishing
    with env.sessions() as db:
        _creator_prepared(env, db, "bilibili")
        with pytest.raises(ValueError, match="先上传"):
            factory_publishing.begin_publication(db, env.item_id, "publish", platform="douyin")
        assert db.query(FactoryPublication).filter_by(action="publish").count() == 0
    assert env.creator_submit.call_count == 1


def test_foreign_receipt_is_uncertain_and_never_retried(creator_publishing):
    env = creator_publishing
    with env.sessions() as db:
        _creator_prepared(env, db)
        job = factory_publishing.begin_publication(db, env.item_id, "publish", platform="douyin")
        env.results[job.command_id] = {"status": "submitted", "platform": "douyin", "evidence": {
            "type": "success_page", "url": "https://member.bilibili.com/success", "text": "发布成功"}}
        factory_publishing.refresh_job(db, job)
        assert job.status == "failed" and job.result["submission_uncertain"] is True
        assert factory_publishing.begin_publication(db, env.item_id, "publish", platform="douyin").id == job.id
        with pytest.raises(ValueError, match="禁止重复发布"):
            factory_publishing.begin_publication(db, env.item_id, "prepare", platform="douyin")
    assert env.creator_submit.call_count == 2
    env.submit.assert_not_called()


def test_creator_receipt_updates_only_its_platform_and_routes_job_publish(creator_publishing):
    from fastapi import HTTPException
    from routers.creator_platforms import creator_job, creator_publish
    from routers.factory import publish_prepared_job
    env = creator_publishing
    evidence = {"type": "success_page", "url": "https://creator.douyin.com/success", "text": "发布成功"}
    with env.sessions() as db:
        prepared = _creator_prepared(env, db)
        with pytest.raises(HTTPException) as error:
            creator_publish("kuaishou", prepared.id, db)
        assert error.value.status_code == 404
        with pytest.raises(HTTPException):
            creator_job("kuaishou", prepared.id, db)
        # The established common job URL must route by the stored platform.
        response = publish_prepared_job(prepared.id, db)
        assert response["platform"] == "douyin"
        job = db.get(FactoryPublication, response["id"])
        env.results[job.command_id] = {"status": "submitted", "platform": "douyin", "item_id": env.item_id,
                                       "message": "官方确认提交", "evidence": evidence, "published": False}
        factory_publishing.refresh_job(db, job)
        item = db.get(FactoryItem, env.item_id)
        packages = {package["platform"]: package for package in item.packages}
        assert packages["douyin"]["status"] == "submitted"
        assert packages["douyin"]["submission_evidence"] == evidence
        assert all(package["published"] is False for package in packages.values())
        assert packages["xiaohongshu"]["status"] == "package_ready"
        assert packages["kuaishou"]["status"] == "package_ready"
        assert db.query(FactoryEvent).order_by(FactoryEvent.id.desc()).first().message.startswith("抖音：")
        detail = factory_service.run_detail(db, db.get(FactoryRun, env.run_id))["items"][0]
        assert detail["platform_jobs"]["douyin"]["id"] == job.id
        assert detail["platform_jobs"]["douyin"]["result"]["evidence"] == evidence
        assert len(detail["publications"]) == 2
        assert detail["xiaohongshu_job"] is None
    env.submit.assert_not_called()


def test_creator_proven_preclick_failure_can_retry_same_job(creator_publishing):
    env = creator_publishing
    with env.sessions() as db:
        _creator_prepared(env, db)
        first = factory_publishing.begin_publication(db, env.item_id, "publish", platform="douyin")
        old_command = first.command_id
        env.results[old_command] = {"status": "failed", "submission_attempted": False, "message": "未点击"}
        factory_publishing.refresh_job(db, first)
        retried = factory_publishing.begin_publication(db, env.item_id, "publish", platform="douyin")
        assert retried.id == first.id and retried.command_id != old_command
        assert db.query(FactoryPublication).count() == 2
    assert env.creator_submit.call_count == 3


def test_memory_pressure_stops_new_submission_without_changing_prepared_job(publishing, monkeypatch):
    with publishing.sessions() as db:
        prepared = _prepared_job(publishing, db)
        publishing.submit.reset_mock()
        monkeypatch.setattr(factory_resources, 'memory_state', lambda **kwargs: {'blocked': True, 'reason': '内存不足'})
        with pytest.raises(factory_resources.MemoryPressure):
            factory_publishing.begin_publication(db, publishing.item_id, 'publish')
        assert db.get(FactoryPublication, prepared.id).status == 'prepared'
        assert db.query(FactoryPublication).filter_by(item_id=publishing.item_id, action='publish').count() == 0
        publishing.submit.assert_not_called()


def test_second_editor_can_submit_science_with_selected_female_voice(publishing):
    with publishing.sessions() as db:
        item=db.get(FactoryItem,publishing.item_id)
        item.brief={**item.brief,'editor_id':'producer2'}
        db.commit()
        item.media={**item.media,'voice_profile':'default'}
        db.commit()
        job=factory_publishing.begin_publication(db,item.id,'prepare')
        assert job.status=='queued'
        publishing.submit.assert_called_once()


def test_new_voice_requirement_preserves_existing_paper_submission_receipt(publishing):
    with publishing.sessions() as db:
        item=db.get(FactoryItem,publishing.item_id)
        item.brief={**item.brief,'editor_id':'producer2'}
        receipt=FactoryPublication(item_id=item.id,platform='xiaohongshu',action='publish',status='submitted',result={'evidence':{'type':'success_page'}})
        db.add(receipt);db.commit()
        assert factory_publishing.begin_publication(db,item.id,'publish').id==receipt.id
        publishing.submit.assert_not_called()


@pytest.fixture
def distribution_publishing(creator_publishing, monkeypatch):
    """Exercise routing/quota separately from the global manual-account policy."""
    from services import factory_distribution
    env = creator_publishing
    monkeypatch.setattr(factory_publishing, 'guard_publication', factory_distribution.guard_publication)
    monkeypatch.setattr(factory_publishing, 'require_automation', lambda platform: None)
    with env.sessions() as db:
        run = db.get(FactoryRun, env.run_id)
        run.settings_snapshot = {'distribution_policy': factory_distribution.CURRENT_DISTRIBUTION_POLICY}
        item = db.get(FactoryItem, env.item_id)
        item.brief = {**item.brief, 'distribution': {
            'platform': 'douyin', 'day': factory_distribution.local_day(), 'reason': 'test',
            'policy': factory_distribution.CURRENT_DISTRIBUTION_POLICY, 'editor_id': 'producer',
            'douyin_selected': True, 'manual_platforms': ['xiaohongshu','kuaishou']}}
        db.commit()
    return env


def _other_reserved(env, db, index, *, action='publish', status='submitted', result=None):
    item = FactoryItem(run_id=env.run_id, position=index, status='completed',
                       brief={'editor_id': ('producer2','producer3','producer')[(index-1)%3]})
    db.add(item); db.flush()
    entry = FactoryPublication(item_id=item.id, platform='douyin', action=action,
                               status=status, result=result or {})
    db.add(entry); db.commit()
    return entry


def test_new_operations_require_the_assigned_platform(distribution_publishing):
    env = distribution_publishing
    with env.sessions() as db:
        for action in ('prepare', 'publish'):
            with pytest.raises(ValueError, match='没有分配|有效的日常分发计划|已暂停'):
                factory_publishing.begin_publication(db, env.item_id, action, 'kuaishou')
        assert db.query(FactoryPublication).count() == 0
    env.creator_submit.assert_not_called()


def test_manual_xhs_never_inspects_or_submits_but_old_receipts_are_readable(distribution_publishing, monkeypatch):
    from services.factory_platform_policy import AutomationDisabled, require_automation
    env = distribution_publishing
    monkeypatch.setattr(factory_publishing, 'require_automation', require_automation)
    forbidden = Mock(side_effect=AssertionError('No XHS connector operation allowed'))
    monkeypatch.setattr(xiaohongshu_connector, 'connection_state', forbidden)
    monkeypatch.setattr(xiaohongshu_connector, 'command_result', forbidden)
    monkeypatch.setattr(xiaohongshu_connector, 'submit_command', forbidden)
    with env.sessions() as db:
        item = db.get(FactoryItem, env.item_id)
        item.brief = {**item.brief, 'distribution': {**item.brief['distribution'], 'platform': 'xiaohongshu'}}
        db.commit()
        for action in ('prepare', 'publish'):
            with pytest.raises(ValueError, match="没有分配"):
                factory_publishing.begin_publication(db, env.item_id, action, 'xiaohongshu')
        receipt = FactoryPublication(item_id=item.id, platform='xiaohongshu', action='publish',
                                     status='failed', result={'submission_uncertain': True}, command_id='retained-job')
        db.add(receipt); db.commit()
        assert factory_publishing.begin_publication(db, env.item_id, 'publish', 'xiaohongshu').id == receipt.id
        assert receipt.result == {'submission_uncertain': True}
    forbidden.assert_not_called()


@pytest.mark.parametrize('destination', ['douyin', 'kuaishou', 'xiaohongshu'])
def test_automatic_platform_uses_final_export_and_ai_disclosure(distribution_publishing, monkeypatch, tmp_path, destination):
    from services.factory_platform_policy import AutomationDisabled, require_automation
    from services.factory_release_plan import THREE_PLATFORM_PLAN
    env = distribution_publishing
    monkeypatch.setattr(factory_publishing, 'require_automation', require_automation)
    with env.sessions() as db:
        item = db.get(FactoryItem, env.item_id)
        final, cover = tmp_path / 'complete.mp4', tmp_path / 'finished-cover.png'
        final.write_bytes(b'approved export with branded opening')
        cover.write_bytes(b'approved lettered cover')
        item.packages = [{**p, 'video_path': str(final), 'cover_path': str(cover),
                          'caption': '来源央视军事｜智能化枪械亮相航展。'}
                         if p['platform'] == destination else p for p in item.packages]
        db.commit()
        with pytest.raises(AutomationDisabled):
            factory_publishing.begin_publication(db, item.id, 'prepare', 'bilibili')
        run = db.get(FactoryRun, env.run_id)
        run.settings_snapshot = {**run.settings_snapshot, 'release_plan': THREE_PLATFORM_PLAN}
        item.brief = {**item.brief, 'distribution': {**item.brief['distribution'], 'platform': destination,
            'release_plan': THREE_PLATFORM_PLAN, 'douyin_selected': destination == 'douyin',
            f'{destination}_selected': True}}
        db.commit()
        job = factory_publishing.begin_publication(db, item.id, 'prepare', destination)
        assert job.status == 'queued'
        if destination == 'xiaohongshu':
            action, payload = env.submit.call_args.args
            env.submit.assert_called_once()
        else:
            platform, action, payload = env.creator_submit.call_args.args
            assert platform == destination
            env.creator_submit.assert_called_once()
        assert action == 'prepare'
        assert payload['video_path'] == str(final)
        if destination == 'douyin':
            assert 'cover_path' not in payload
        else:
            assert payload['cover_path'] == str(cover)
        assert payload['ai_generated'] is True and '内容由AI生成' in payload['caption']
        if destination in {'douyin', 'kuaishou'}:
            assert '来源央视军事' in payload['caption']
            assert payload['caption'].count('内容由AI生成') == 1
            assert '配音' not in payload['caption']


def test_douyin_missing_final_export_does_not_silently_upload_source_montage(distribution_publishing):
    env = distribution_publishing
    with env.sessions() as db:
        item = db.get(FactoryItem, env.item_id)
        item.packages = [{k: v for k, v in p.items() if k != 'video_path'} for p in item.packages]
        db.commit()
        with pytest.raises(ValueError, match='最终成片'):
            factory_publishing.begin_publication(db, item.id, 'prepare', 'douyin')
    env.creator_submit.assert_not_called()


@pytest.mark.parametrize('action', ['prepare', 'publish'])
def test_three_publish_reservations_block_new_upload_and_publish(distribution_publishing, action):
    env = distribution_publishing
    with env.sessions() as db:
        _other_reserved(env, db, 1)
        _other_reserved(env, db, 2, status='failed', result={'submission_uncertain': True})
        _other_reserved(env, db, 3)
        _other_reserved(env, db, 4)
        if action == 'publish':
            db.add(FactoryPublication(item_id=env.item_id, platform='douyin', action='prepare', status='prepared'))
            db.commit()
        with pytest.raises(ValueError, match='当天已预留或提交'):
            factory_publishing.begin_publication(db, env.item_id, action, 'douyin')
        assert db.query(FactoryPublication).filter_by(item_id=env.item_id, action=action).count() == 0
    env.creator_submit.assert_not_called()


def test_prepare_also_has_bounded_daily_admission(distribution_publishing):
    env = distribution_publishing
    with env.sessions() as db:
        _other_reserved(env, db, 1, action='prepare', status='prepared')
        _other_reserved(env, db, 2, action='prepare', status='prepared')
        _other_reserved(env, db, 3, action='prepare', status='prepared')
        _other_reserved(env, db, 4, action='prepare', status='prepared')
        with pytest.raises(ValueError, match='当天已预留或提交'):
            factory_publishing.begin_publication(db, env.item_id, 'prepare', 'douyin')
    env.creator_submit.assert_not_called()


def test_publish_reservation_survives_command_and_receipt_refresh(distribution_publishing):
    from services import factory_distribution
    env = distribution_publishing
    with env.sessions() as db:
        _creator_prepared(env, db)
        entry = factory_publishing.begin_publication(db, env.item_id, 'publish', 'douyin')
        reservation = dict(entry.result[factory_distribution.RESERVATION_KEY])
        assert reservation['day'] == factory_distribution.local_day()
        env.results[entry.command_id] = {'status': 'failed', 'submission_uncertain': True,
            factory_distribution.RESERVATION_KEY: {'day': '1900-01-01'}}
        factory_publishing.refresh_job(db, entry)
        assert entry.result[factory_distribution.RESERVATION_KEY] == reservation
        assert factory_distribution.publication_usage(db, 'douyin', reservation['day']) == 1
        env.creator_submit.reset_mock()
        assert factory_publishing.begin_publication(db, env.item_id, 'publish', 'douyin').id == entry.id
    env.creator_submit.assert_not_called()


def test_proven_non_submission_releases_capacity_but_unknown_does_not(distribution_publishing):
    env = distribution_publishing
    with env.sessions() as db:
        _other_reserved(env, db, 1)
        _other_reserved(env, db, 2, status='failed', result={'submission_attempted': False})
        entry = factory_publishing.begin_publication(db, env.item_id, 'prepare', 'douyin')
        assert entry.status == 'queued'
    env.creator_submit.assert_called_once()


def test_legacy_multiplatform_item_cannot_create_another_operation(distribution_publishing):
    env = distribution_publishing
    with env.sessions() as db:
        db.get(FactoryRun, env.run_id).settings_snapshot = {}
        item = db.get(FactoryItem, env.item_id)
        item.brief = {k:v for k,v in item.brief.items() if k != 'distribution'}
        first = FactoryPublication(item_id=item.id, platform='douyin', action='publish', status='submitted')
        db.add(first)
        db.add(FactoryPublication(item_id=item.id, platform='xiaohongshu', action='publish', status='submitted'))
        db.commit()
        assert factory_publishing.begin_publication(db, item.id, 'publish', 'douyin').id == first.id
        with pytest.raises(ValueError, match='没有分配|有效的日常分发计划|已暂停'):
            factory_publishing.begin_publication(db, item.id, 'prepare', 'kuaishou')
    env.creator_submit.assert_not_called()


def test_new_route_wrong_day_never_creates_a_job(distribution_publishing):
    env = distribution_publishing
    with env.sessions() as db:
        item = db.get(FactoryItem, env.item_id)
        item.brief = {**item.brief, 'distribution': {**item.brief['distribution'], 'day': '2000-01-01'}}
        db.commit()
        for action in ('prepare', 'publish'):
            with pytest.raises(ValueError, match='发行日期与今天不符'):
                factory_publishing.begin_publication(db, item.id, action, 'douyin')
        assert db.query(FactoryPublication).count() == 0
    env.creator_submit.assert_not_called()


def test_kuaishou_old_selected_original_cannot_create_new_account_operation(distribution_publishing, monkeypatch):
    from services.factory_platform_policy import require_automation, AutomationDisabled
    monkeypatch.setattr(factory_publishing,'require_automation',require_automation)
    env=distribution_publishing
    with env.sessions() as db:
        with pytest.raises(ValueError, match='没有分配'):
            factory_publishing.begin_publication(db,env.item_id,'prepare','kuaishou')
    env.creator_submit.assert_not_called()


def test_repeated_topic_stops_before_any_platform_command(publishing, monkeypatch):
    from services.factory_topic_history import TopicReuse
    def reject(*args):
        raise TopicReuse('同一事件已报道，不得换标题重发')
    monkeypatch.setattr('services.factory_topic_history.require_fresh_topic', reject)
    with publishing.sessions() as db:
        with pytest.raises(TopicReuse, match='同一事件'):
            factory_publishing.begin_publication(db, publishing.item_id, 'prepare')
        assert db.query(FactoryPublication).count() == 0
    publishing.submit.assert_not_called()


def test_prepare_transmits_only_item_verified_location(publishing):
    from services.factory_publication_location import AIRSHOW_SOURCE
    env = publishing
    with env.sessions() as db:
        item = db.get(FactoryItem, env.item_id)
        run = db.get(FactoryRun, env.run_id)
        run.sources = [{'id': 'airshow', 'url': AIRSHOW_SOURCE, 'text': '主展区（珠海国际航展中心）'}]
        item.brief = {**item.brief, 'source_ids': ['airshow'], 'publication_location': {
            'mode': 'place', 'place_key': 'zhuhai_airshow_center', 'relation': 'content_venue',
            'content_source_url': AIRSHOW_SOURCE, 'content_evidence': '主展区（珠海国际航展中心）'}}
        db.commit()
        factory_publishing.begin_publication(db, item.id, 'prepare')
    location = env.submit.call_args.args[1]['publication_location']
    assert location['name'] == '珠海国际航展中心' and location['city'] == '珠海市'
    assert location['attendance_claim'] is False
    assert 'requested_publication_city' not in env.submit.call_args.args[1]


def test_prepare_with_no_work_location_does_not_inherit_city(publishing):
    with publishing.sessions() as db:
        factory_publishing.begin_publication(db, publishing.item_id, 'prepare')
    assert publishing.submit.call_args.args[1]['publication_location'] == {'mode': 'none'}
