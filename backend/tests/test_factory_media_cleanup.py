from types import SimpleNamespace
from datetime import datetime

import pytest
from sqlalchemy import create_engine, null
from sqlalchemy.orm import Session

from config import settings
from database import Base
from models.factory import FactoryEvent, FactoryItem, FactoryPublication, FactoryRelease, FactoryRun, FactoryWorkOrder
from services import factory_publishing
from services.factory_media_cleanup import cleanup_published_media


DOUYIN_RECEIPT = {'type': 'success_page', 'url': 'https://creator.douyin.com/creator-micro/content/manage',
                  'text': '发布成功'}
KUAISHOU_RECEIPT = {'type': 'api_acceptance', 'url': 'https://cp.kuaishou.com/rest/cp/works/v2/video/pc/submit',
                   'success': True, 'code': 1}


@pytest.fixture
def factory_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'STORAGE_DIR', tmp_path)
    engine = create_engine('sqlite://')
    tables = [FactoryRun, FactoryItem, FactoryPublication, FactoryRelease, FactoryEvent, FactoryWorkOrder]
    Base.metadata.create_all(engine, tables=[model.__table__ for model in tables])
    with Session(engine) as db:
        yield db, tmp_path / 'factory'
    engine.dispose()


def _work(db, root, platform='douyin', duration=150, distribution=None):
    run = FactoryRun(status='completed', active_slot=null())
    db.add(run)
    db.flush()
    item = FactoryItem(run_id=run.id, position=0, status='completed',
                       brief={'distribution': {'platform': platform, **(distribution or {})}})
    db.add(item)
    db.flush()
    folder = root / run.id / item.id
    folder.mkdir(parents=True)
    video, audio, package, thumbnail = [folder / name for name in ('视频.mp4', '语音.wav', '交付.zip', '封面.jpg')]
    for path in (video, audio, package, thumbnail):
        path.write_bytes(b'test data')
    item.media = {'duration': duration, 'video_path': str(video), 'audio_path': str(audio),
                  'cover_path': str(thumbnail)}
    item.packages = [{'platform': platform, 'path': str(package), 'title': '标题', 'caption': '正文'}]
    db.commit()
    return SimpleNamespace(item=item, video=video, audio=audio, package=package, thumbnail=thumbnail)


def _receipt(db, item, platform, evidence, **result):
    job = FactoryPublication(item_id=item.id, platform=platform, action='publish', status='submitted',
                             result={'evidence': evidence, **result})
    db.add(job)
    db.commit()
    return job


def test_pending_archive_keeps_every_file_until_verified(factory_db, monkeypatch):
    from services import factory_output_store
    db, root = factory_db
    work = _work(db, root)
    work.item.media = {**work.item.media, 'output_store': {'state': 'pending'}}
    _receipt(db, work.item, 'douyin', DOUYIN_RECEIPT)
    attempts = []

    def store(*args):
        attempts.append(True)
        return {'state': 'pending' if len(attempts) == 1 else 'verified'}

    monkeypatch.setattr(factory_output_store, 'archive', store)
    assert cleanup_published_media(db, include_history=True, dry_run=True)['files'] == 0
    assert not attempts
    assert cleanup_published_media(db, include_history=True)['deferred'] == 1
    assert all(p.is_file() for p in (work.video, work.audio, work.package))
    assert cleanup_published_media(db, include_history=True)['files'] == 3
    assert work.item.media['output_store']['state'] == 'verified'
    assert db.query(FactoryPublication).count() == 1


def test_historical_sweep_requires_opt_in_and_preserves_receipt_and_metadata(factory_db):
    db, root = factory_db
    work = _work(db, root)
    job = _receipt(db, work.item, 'douyin', DOUYIN_RECEIPT)
    assert cleanup_published_media(db)['files'] == 0
    assert cleanup_published_media(db, include_history=True, dry_run=True)['files'] == 3
    assert work.video.is_file() and work.package.is_file()
    assert 'local_cleanup' not in work.item.media
    actual = cleanup_published_media(db, include_history=True)
    assert actual == {'works': 1, 'files': 3, 'bytes': 27, 'deferred': 0}
    assert not any(path.exists() for path in (work.video, work.audio, work.package))
    assert work.thumbnail.is_file()
    assert work.item.packages == [{'platform': 'douyin', 'title': '标题', 'caption': '正文'}]
    assert work.item.media['local_cleanup']['receipts'] == {work.item.id: {'douyin': job.id}}
    assert job.result['evidence'] == DOUYIN_RECEIPT
    assert cleanup_published_media(db, include_history=True)['files'] == 0
    assert db.query(FactoryEvent).filter_by(stage='local_media_cleanup').count() == 1


def test_scheduled_cleanup_waits_for_both_verified_platforms(factory_db, monkeypatch):
    db, root = factory_db
    work = _work(db, root, 'kuaishou', distribution={'required_platforms': ['kuaishou', 'douyin']})
    result = {'status': 'submitted', 'evidence': KUAISHOU_RECEIPT}
    monkeypatch.setattr(factory_publishing, '_command_result', lambda *_: result)
    job = FactoryPublication(item_id=work.item.id, platform='kuaishou', action='publish', command_id='first')
    db.add(job)
    db.flush()
    factory_publishing.refresh_job(db, job)
    assert job.status == 'submitted'
    assert cleanup_published_media(db)['files'] == 0
    assert work.video.is_file()
    result['evidence'] = DOUYIN_RECEIPT
    job = FactoryPublication(item_id=work.item.id, platform='douyin', action='publish', command_id='second')
    db.add(job)
    db.flush()
    factory_publishing.refresh_job(db, job)
    assert cleanup_published_media(db)['files'] == 3
    assert not work.video.exists()


@pytest.mark.parametrize('source_platform,destination_platform', [('kuaishou', 'douyin'), ('douyin', 'kuaishou')])
def test_new_crosspost_receipt_unblocks_the_historical_original(factory_db, monkeypatch,
                                                             source_platform, destination_platform):
    db, root = factory_db
    evidence = {'douyin': DOUYIN_RECEIPT, 'kuaishou': KUAISHOU_RECEIPT}
    origin = _work(db, root, source_platform)
    _receipt(db, origin.item, source_platform, evidence[source_platform])
    order = FactoryWorkOrder(key=f'owner-crosspost:{destination_platform}:{origin.item.id}', kind='owner_crosspost',
                             owner='publisher', title='同稿双发', acceptance='两边均收到回执', due_at=datetime.now())
    db.add(order)
    db.commit()
    assert cleanup_published_media(db, include_history=True)['files'] == 0
    destination = _work(db, root, destination_platform)
    destination.item.brief = {**destination.item.brief, 'origin_item_id': origin.item.id}
    order.evidence = {'destination_item_id': destination.item.id}
    job = FactoryPublication(item_id=destination.item.id, platform=destination_platform, action='publish', command_id='next')
    db.add(job)
    db.flush()
    monkeypatch.setattr(factory_publishing, '_command_result',
                        lambda *_: {'status': 'submitted', 'evidence': evidence[destination_platform]})
    factory_publishing.refresh_job(db, job)
    assert cleanup_published_media(db)['files'] == 6
    assert not origin.video.exists() and not destination.video.exists()


def test_cleanup_preserves_drafts_long_videos_uncertain_receipts_and_shared_sources(factory_db):
    db, root = factory_db
    work = _work(db, root)
    draft = _work(db, root)
    longform = _work(db, root, duration=486.76)
    uncertain = _work(db, root)
    draft.item.media = {**draft.item.media, 'source_path': str(work.video)}
    symlink = work.video.with_name('shared.mp4')
    symlink.symlink_to(draft.video)
    _receipt(db, work.item, 'douyin', DOUYIN_RECEIPT)
    _receipt(db, longform.item, 'douyin', DOUYIN_RECEIPT)
    _receipt(db, uncertain.item, 'douyin', DOUYIN_RECEIPT, submission_uncertain=True)
    stats = cleanup_published_media(db, include_history=True)
    assert stats == {'works': 1, 'files': 2, 'bytes': 18, 'deferred': 1}
    assert all(path.is_file() for path in (work.video, draft.video, longform.video, uncertain.video, symlink))
    assert not work.item.media['local_cleanup']['completed']
