from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from services import factory_makeup as m, factory_media
from services.factory_branding import file_sha256


def setup(tmp_path, monkeypatch):
    video=tmp_path/'video.mp4';video.write_bytes(b'reviewed video')
    edl=tmp_path/'edl.json';edl.write_text('[]')
    item=SimpleNamespace(id='one', media={'renderer_kind':'official_news_chapter_compilation',
        'video_path':str(video),'edl_path':str(edl)}, review={'approved':True,'delivery_sha256':file_sha256(video)})
    order=SimpleNamespace(kind='owner_compilation',status='authorized',evidence={
        'day':'2026-12-07','item_id':'one','platform':'douyin','owner_request':'将航展剪成至少5分钟合集并上传',
        'video_sha256':file_sha256(video),'edl_sha256':file_sha256(edl)})
    db=Mock();db.get.side_effect=lambda cls,key: order if key=='owner-compilation:one' else None
    monkeypatch.setattr(factory_media,'_probe',lambda path:{'format':{'duration':310}})
    return db,item,order,video,edl


def test_compilation_is_bound_to_item_platform_day_and_reviewed_files(tmp_path,monkeypatch):
    db,item,order,video,edl=setup(tmp_path,monkeypatch)
    assert m.authorized_owner_compilation(db,item,'douyin','2026-12-07')
    assert not m.authorized_owner_compilation(db,item,'kuaishou','2026-12-07')
    assert not m.authorized_owner_compilation(db,item,'douyin','2026-12-08')
    item.id='other';assert not m.authorized_owner_compilation(db,item,'douyin','2026-12-07');item.id='one'
    edl.write_text('["changed cuts"]')
    assert not m.authorized_owner_compilation(db,item,'douyin','2026-12-07')
    edl.write_text('[]');video.write_bytes(b'changed video')
    assert not m.authorized_owner_compilation(db,item,'douyin','2026-12-07')


@pytest.mark.parametrize('condition',['no_request','no_review','expired','short'])
def test_short_or_unreviewed_work_cannot_claim_compilation_exception(tmp_path,monkeypatch,condition):
    db,item,order,_,_=setup(tmp_path,monkeypatch)
    if condition=='no_request':order.evidence['owner_request']=' '
    if condition=='no_review':item.review['approved']=False
    if condition=='expired':order.status='completed'
    if condition=='short':monkeypatch.setattr(factory_media,'_probe',lambda path:{'format':{'duration':299}})
    assert not m.authorized_owner_compilation(db,item,'douyin','2026-12-07')


def test_owner_can_approve_exact_shorter_compilation_but_not_changed_duration(tmp_path, monkeypatch):
    db,item,order,_,_=setup(tmp_path,monkeypatch)
    monkeypatch.setattr(factory_media,'_probe',lambda path:{'format':{'duration':202.066667}})
    assert not m.authorized_owner_compilation(db,item,'douyin','2026-12-07')
    order.evidence['owner_reviewed_duration_seconds']=202.066667
    assert not m.authorized_owner_compilation(db,item,'douyin','2026-12-07')
    item.review['owner_reviewed_duration_seconds']=202.066667
    assert m.authorized_owner_compilation(db,item,'douyin','2026-12-07')
    monkeypatch.setattr(factory_media,'_probe',lambda path:{'format':{'duration':205}})
    assert not m.authorized_owner_compilation(db,item,'douyin','2026-12-07')
