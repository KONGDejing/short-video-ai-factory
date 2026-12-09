from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import zipfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from database import Base
from models.factory import FactoryConfig, FactoryRun, FactoryItem, FactoryPublication, FactoryRelease
from services.factory_distribution import assign_distribution, guard_publication, CURRENT_DISTRIBUTION_POLICY as POLICY
from services.factory_editorial_policy import (editorial_policy, editor_profile, validate_track_assets,
                                             validate_track_picture_coverage, matching_people)
from services.factory_platform_policy import automation_enabled
from services.factory_team import candidate_editor
from services.factory_schedule import bind_editor_releases, reconcile_editor_picks

DAY = '2026-11-16'
NOW = datetime(2026, 11, 16, 10, tzinfo=timezone.utc)
OWNERS = ('producer', 'producer2', 'producer3')


@pytest.fixture
def db():
    engine = create_engine('sqlite://'); Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session: yield session
    engine.dispose()


def batch(db, key='daily'):
    run = FactoryRun(id=key, active_slot=None, settings_snapshot={'distribution_policy': POLICY, 'timezone': 'Asia/Shanghai'})
    db.add(run);db.flush();run.active_slot=None;db.flush()
    items=[]
    for index, owner in enumerate(('producer',)*4+('producer3',)*2):
        i=FactoryItem(run_id=run.id,position=index,brief={'editor_id':owner},review={'approved':True,'score':90})
        db.add(i);items.append(i)
    db.flush();return run,items


def test_saved_policy_retains_watch_scope_and_replaces_daily_paper_plan():
    p=editorial_policy()
    assert p['production']['daily_total'] is None and p['production']['douyin_daily_total'] is None
    assert p['production']['editor_daily_quotas'] == {}
    assert p['owner_workflow']['preview_approval_required'] is True
    assert p['owner_workflow']['same_master_platforms'] == ['douyin', 'kuaishou']
    assert p['production']['weekly_papers']['total']==0
    assert len(p['people'])==50 and Counter(x['region'] for x in p['people'])=={'海外':40,'国内':10}
    assert {'Geoffrey Hinton','Mark Zuckerberg','Lisa Su'} <= {x['name'] for x in p['people']}
    assert '真实实拍' in editor_profile('producer')['visual']
    assert editor_profile('producer2')['direction']=='科技传播与热点新闻'
    assert all(automation_enabled(p) for p in ('douyin', 'kuaishou', 'xiaohongshu'))


def test_uniform_sample_is_saved_and_polling_does_not_redraw(db,monkeypatch):
    import secrets
    sample=Mock(side_effect=lambda population,k:population[-k:] if k else [])
    monkeypatch.setattr(secrets.SystemRandom,'sample',lambda self,population,k:sample(population,k))
    run,items=batch(db)
    routes=assign_distribution(db,run.id,DAY)
    assert sum(r['douyin_selected'] for r in routes.values())==4
    assert sum(not r['douyin_selected'] for r in routes.values())==2
    assert all(r['manual_platforms']==['xiaohongshu','kuaishou'] and not r['kuaishou_selected'] for r in routes.values())
    db.commit();assert assign_distribution(db,run.id,DAY)==routes
    assert sample.call_count==1
    for i in items:i.review={'approved':True,'score':100-i.position}
    reconcile_editor_picks(db,run)
    assert {i.id for i in items if i.brief['distribution']['douyin_selected']}=={k for k,v in routes.items() if v['douyin_selected']}
    assert run.settings_snapshot['douyin_random_selections'][DAY]['method']=='system_random_sample_without_replacement'


def test_news_first_prefers_recent_reporting_and_keeps_saved_selection(db, monkeypatch):
    import secrets
    sample = Mock(side_effect=lambda population, k: population[-k:])
    monkeypatch.setattr(secrets.SystemRandom, 'sample', lambda self, population, k: sample(population, k))
    run, items = batch(db)
    run.settings_snapshot = {**run.settings_snapshot, 'news_first': True}
    run.sources = [
        {'id': 'launch', 'kind': 'news', 'published_at': '2026-11-13T17:00:00Z'},
        {'id': 'old', 'kind': 'news', 'published_at': '2026-11-13'},
        {'id': 'new-paper', 'kind': 'paper', 'published_at': DAY},
        {'id': 'future', 'kind': 'news', 'published_at': '2026-11-17'},
    ]
    for item, refs in zip(items, [['launch'], ['old'], ['new-paper'], ['future'], [], []]):
        item.brief = {**item.brief, 'freshness': 'news', 'source_ids': refs, 'visual_source_ids': ['launch']}
    routes = assign_distribution(db, run.id, DAY)
    assert routes[items[0].id]['douyin_selected']
    assert not routes[items[1].id]['douyin_selected']
    assert not routes[items[2].id]['douyin_selected']
    assert sum(r['douyin_selected'] for r in routes.values()) == 4
    selection = run.settings_snapshot['douyin_random_selections'][DAY]
    assert selection['method'] == 'recent_news_then_random'
    assert selection['recent_news_candidate_ids'] == [items[0].id]
    assert sample.call_count == 2
    db.commit()
    assert assign_distribution(db, run.id, DAY) == routes
    assert sample.call_count == 2


def test_owner_pins_two_and_remaining_two_are_random_without_replacement(db):
    run,items=batch(db)
    pin={items[0].id:'douyin',items[4].id:'douyin'}
    routes=assign_distribution(db,run.id,DAY,proposal=pin)
    assert all(routes[key]['douyin_selected'] and routes[key]['owner_pinned'] for key in pin)
    selected={key for key,value in routes.items() if value['douyin_selected']}
    assert len(selected)==4 and set(pin)<=selected
    assert len(run.settings_snapshot['douyin_random_selections'][DAY]['drawn_ids'])==2
    with pytest.raises(ValueError,match='不可静默'):
        assign_distribution(db,run.id,DAY,proposal={next(k for k in routes if k not in selected):'douyin'})


def test_daily_planning_rejects_paper_but_weekly_papers_are_manual(db):
    run,items=batch(db);items[0].brief={'editor_id':'producer2','editor_track':'paper_explainer'}
    with pytest.raises(ValueError,match='论文专岗已停用'):
        assign_distribution(db,run.id,DAY)
    db.rollback()
    run=FactoryRun(id='weekly',active_slot=None,target_count=1,settings_snapshot={'distribution_policy':POLICY,'production_kind':'weekly_papers'})
    db.add(run);db.flush()
    paper=FactoryItem(run_id=run.id,position=0,brief={'editor_id':'producer2'},content={});db.add(paper);db.flush()
    route=assign_distribution(db,run.id,DAY)[paper.id]
    assert route['production_kind']=='weekly_papers' and not route['douyin_selected']
    with pytest.raises(ValueError,match='论文视频'):
        guard_publication(db,paper,'douyin','prepare',now=NOW)


def test_same_editor_can_fill_multiple_slots_but_four_reservations_stop_fifth(db):
    run,items=batch(db)
    routes=assign_distribution(db,run.id,DAY,proposal={item.id:'douyin' if item.position<4 else 'manual' for item in items})
    for item in items[:4]:
        guard_publication(db,item,'douyin','prepare',now=NOW)
        db.add(FactoryPublication(item_id=item.id,platform='douyin',action='publish',status='failed',
            result={'submission_uncertain':True},created_at=NOW.replace(tzinfo=None)))
        db.flush()
    fifth=items[4];fifth.brief={**fifth.brief,'distribution':{**routes[fifth.id],'douyin_selected':True,'platform':'douyin'}}
    with pytest.raises(ValueError,match='4条'):
        guard_publication(db,fifth,'douyin','prepare',now=NOW)
    with pytest.raises(ValueError,match='没有分配'):
        guard_publication(db,items[0],'kuaishou','prepare',now=NOW)


def test_four_slots_bind_distinct_items_and_keep_user_pins_first(db):
    run,items=batch(db);routes=assign_distribution(db,run.id,DAY,proposal={items[0].id:'douyin',items[4].id:'douyin'})
    slots=[FactoryRelease(due_at=NOW.replace(tzinfo=None,hour=9+n)) for n in range(4)]
    db.add_all(slots);db.flush();run.settings_snapshot={**run.settings_snapshot,'release_slot_ids':[s.id for s in slots]}
    bind_editor_releases(db,run,routes)
    assert slots[0].item_id==items[0].id and slots[1].item_id==items[4].id
    assert len({s.item_id for s in slots})==4
    before=[s.item_id for s in slots];bind_editor_releases(db,run)
    assert [s.item_id for s in slots]==before


def test_daily_six_and_four_slots_are_independent_and_kuaishou_has_no_schedule(db,monkeypatch):
    from services import factory_schedule as scheduler,factory_service
    from zoneinfo import ZoneInfo
    cfg=FactoryConfig(id=1,daily_target=6,schedule_enabled=True,schedule_time='00:30',publish_jitter_seconds=0)
    db.add(cfg);db.commit();now=datetime(2026,11,16,0,30,tzinfo=ZoneInfo('Asia/Shanghai'))
    def create(session,**kwargs):
        run=FactoryRun(id='six',target_count=kwargs['target_count'],schedule_key=kwargs['schedule_key'],
            active_slot=None,settings_snapshot={'distribution_policy':POLICY,'release_slot_ids':kwargs['release_slot_ids']})
        session.add(run);session.commit();return run
    start=Mock(side_effect=create);monkeypatch.setattr(factory_service,'start_run',start)
    scheduler.plan_slots(db,cfg,now);scheduler.plan_slots(db,cfg,now)
    assert db.query(FactoryRelease).count()==8
    assert all(slot.platforms==['douyin'] for slot in db.query(FactoryRelease))
    scheduler.plan_production(db,cfg,now);scheduler.plan_production(db,cfg,now)
    start.assert_called_once();assert start.call_args.kwargs['target_count']==6
    assert len(start.call_args.kwargs['release_slot_ids'])==4


def test_earlier_batch_keeps_one_release_without_using_new_production_quota(db, monkeypatch):
    from services import factory_schedule as scheduler, factory_service
    from zoneinfo import ZoneInfo
    cfg = FactoryConfig(id=1, daily_target=6, schedule_enabled=True, schedule_time='00:30',
                        publish_times=['05:00', '05:30', '06:00', '06:30'], publish_jitter_seconds=0)
    db.add(cfg)
    zone = ZoneInfo('Asia/Shanghai')
    now = datetime(2026, 11, 16, 0, 30, tzinfo=zone)
    previous = FactoryRun(id='earlier', active_slot=None, status='completed',
                          created_at=datetime(2026, 11, 15, 0),
                          settings_snapshot={'distribution_policy': POLICY})
    db.add(previous)
    db.flush()
    previous.active_slot = None
    carried = FactoryItem(run_id=previous.id, position=0, status='completed', brief={
        'editor_id': 'producer', 'distribution': {'policy': POLICY, 'day': DAY, 'carried_from': '2026-11-15',
        'production_kind': 'daily', 'platform': 'douyin', 'douyin_selected': True}})
    db.add(carried)
    db.commit()
    scheduler.plan_slots(db, cfg, now)
    release = db.query(FactoryRelease).order_by(FactoryRelease.due_at).first()
    release.run_id, release.item_id, release.position = previous.id, carried.id, 0
    db.commit()

    def create(session, **kwargs):
        run, _ = batch(session, key='new')
        run.target_count = kwargs['target_count']
        run.schedule_key = kwargs['schedule_key']
        run.settings_snapshot = {**run.settings_snapshot, 'release_slot_ids': kwargs['release_slot_ids']}
        session.commit()
        return run

    monkeypatch.setattr(factory_service, 'start_run', create)
    scheduler.plan_production(db, cfg, now)
    run = db.get(FactoryRun, 'new')
    assert run.target_count == 6
    assert len(run.settings_snapshot['release_slot_ids']) == 3
    assert release.id not in run.settings_snapshot['release_slot_ids']
    routes = assign_distribution(db, run.id, DAY)
    assert len(routes) == 6 and sum(route['douyin_selected'] for route in routes.values()) == 3
    bind_editor_releases(db, run, routes)
    assert (release.run_id, release.item_id) == (previous.id, carried.id)


def test_ppt_requires_explicit_historical_document_not_an_editor_id():
    assets=[{'kind':'paper_page'}]*3
    validate_track_assets('producer2',assets,paper_document={'id':'historical-paper'})
    for owner in ['producer','producer2','producer3']:
        with pytest.raises(ValueError,match='PPT'):validate_track_assets(owner,assets)
        with pytest.raises(ValueError,match='动态'):validate_track_picture_coverage(owner,{'dynamic_coverage':.2})
        validate_track_picture_coverage(owner,{'dynamic_coverage':.8})


def test_old_rules_cannot_create_new_uploads(db):
    run,items=batch(db);assign_distribution(db,run.id,DAY)
    run.settings_snapshot={'distribution_policy':'douyin-three-tracks-v2'}
    with pytest.raises(ValueError,match='有效的日常分发计划'):
        guard_publication(db,items[0],'douyin','prepare',now=NOW)


def test_single_original_archive_contains_one_chinese_video_and_both_manual_copies(tmp_path):
    from services.factory_handoff import build_handoff
    from services.factory_original_archive import save_original_archive
    source=tmp_path/'master.mp4';source.write_bytes(b'already verified media bytes')
    cover=tmp_path/'cover.png';cover.write_bytes(b'already rendered cover')
    route={'policy':POLICY,'day':DAY,'editor_id':'producer','douyin_selected':True,
           'platform':'douyin','manual_platforms':['xiaohongshu','kuaishou']}
    content={'title':'机械手的新进展','script':'已经审核的完整口播','sources':[{'url':'https://openai.com/news/'}]}
    packages=[]
    for platform in ['xiaohongshu','kuaishou']:
        handoff=build_handoff(content,{'platform':platform,'title':platform+'标题','caption':'只使用已审核的事实','tags':['AI']},route)
        packages.append({'platform':platform,'video_path':str(source),'cover_path':str(cover),'manual_handoff':handoff})
    saved=save_original_archive(content,packages,{},tmp_path,route)
    with zipfile.ZipFile(saved['archive_path']) as archive:
        assert archive.testzip() is None
        assert [n for n in archive.namelist() if n.endswith('.mp4')]==['机械手的新进展.mp4']
        for prefix in ['小红书','快手']:
            assert archive.read(prefix+'/发布标题.txt').decode().strip().endswith('标题')
            assert '已审核' in archive.read(prefix+'/正文描述.txt').decode()
    assert saved['manual_master_path']==str(source)


def test_completed_new_policy_day_cannot_accidentally_start_another_six(db, monkeypatch):
    from services import factory_service
    r,items=batch(db);r.status='completed';r.active_slot=None
    from services.factory_distribution import local_day
    r.settings_snapshot={**r.settings_snapshot,'production_day':local_day()};r.target_count=6
    db.add(FactoryConfig(id=1));db.commit()
    monkeypatch.setattr(factory_service,'queue_available',lambda:True)
    with pytest.raises(ValueError,match='当天7条'):
        factory_service.start_run(db,target_count=6)


def test_shared_science_day_assigns_second_editor_to_both_platforms_and_keeps_receipts(db):
    from services.factory_release_plan import THREE_PLATFORM_PLAN
    from services.factory_team import assign_editors, editor_quotas
    run = FactoryRun(id='shared-science', active_slot=None, target_count=7, settings_snapshot={
        'editorial_policy_version': 6, 'production_kind': 'daily', 'distribution_policy': POLICY,
        'release_plan': THREE_PLATFORM_PLAN, 'platforms': ['douyin', 'kuaishou'],
        'editor_quotas': editor_quotas(), 'timezone': 'Asia/Shanghai'})
    db.add(run); db.flush()
    owners = ['producer', 'producer2', 'producer3', 'producer', 'producer2', 'producer3', 'producer']
    items = [FactoryItem(run_id=run.id, position=n, brief={'title':f'真实科技现场 {n}',
        'category':'科技成果', 'editor_track':'technology_scenes', 'editor_id':owner}) for n,owner in enumerate(owners)]
    db.add_all(items); db.flush()
    assert assign_editors(db, run.id) == {'producer':3,'producer2':2,'producer3':2}
    proposal = {i.id:'douyin' for i in items[:4]}
    routes = assign_distribution(db, run.id, DAY, proposal=proposal)
    assert Counter(route['platform'] for route in routes.values()) == {'douyin':4, 'kuaishou':3}
    assert routes[items[1].id]['platform'] == 'douyin'
    assert routes[items[4].id]['platform'] == 'kuaishou'
    for i in items:
        guard_publication(db, i, routes[i.id]['platform'], 'prepare', now=NOW)
    receipt = FactoryPublication(item_id=items[1].id,platform='douyin',action='publish',
                                status='submitted',created_at=NOW.replace(tzinfo=None),result={'evidence':{'item_id':'original-receipt'}})
    db.add(receipt); db.commit()
    assert assign_distribution(db, run.id, DAY) == routes
    assert receipt.status == 'submitted' and receipt.result['evidence']['item_id']=='original-receipt'


def test_effective_prompts_do_not_reintroduce_retired_paper_specialist():
    from agents.registry import COMMON, INSTRUCTIONS, AGENT_MAP, DAILY_EDITOR_QUOTAS, WEEKLY_PAPER_QUOTA
    from services.factory_editorial import STRATEGY
    from services.factory_editorial_policy import uses_paper_layout
    assert WEEKLY_PAPER_QUOTA == 0
    assert "一篇AI论文讲明白" not in COMMON
    assert "小影2对照真实论文" not in STRATEGY["video_structure"]
    for role in ('director','researcher','writer',*OWNERS,'publisher'):
        text = INSTRUCTIONS[role]
        for old in ('沉稳男声','每周2条论文','小影2不参与日常','小影2零条','论文归小影2','真实论文归小影2'):
            assert old not in text, (role, old)
    for owner in OWNERS:
        assert not uses_paper_layout({'editor_id':owner})
        assert AGENT_MAP[owner]['daily_quota'] is None
        assert '科技传播' in AGENT_MAP[owner]['role']
        assert '动态演示为主体' in INSTRUCTIONS[owner]
    assert uses_paper_layout({'editor_id':'producer', 'paper_document': {'id':'archived'}})
