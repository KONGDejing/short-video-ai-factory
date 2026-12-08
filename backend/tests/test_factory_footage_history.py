import json
import subprocess
from pathlib import Path
import numpy as np
import pytest
from PIL import Image
from sqlalchemy import create_engine, null
from sqlalchemy.orm import sessionmaker
from database import Base
from models.factory import FactoryConfig,FactoryItem,FactoryRun,FactoryPublication,FactoryWorkOrder,FactoryEvent
from services import factory_footage_history as h


def record(sha='a',url='https://example.org/video?v=one'):
    return {'item_id':'old','title':'旧作品','shots':[{'source_sha256':sha,'source_url':url,'source_start':0,'source_end':3}],
            'assets':[],'legacy_hashes':[]}


def test_renamed_source_and_unused_window_of_retired_master_are_blocked():
    found=h.identity_conflict({'id':'newname','sha256':'a','clips':[{'start':30,'end':40}]},[record()])
    assert found['item_id']=='old'


def test_transcode_same_origin_blocked_but_distinct_video_identifier_is_not():
    assert h.identity_conflict({'sha256':'different','url':'https://example.org/video?v=one&signature=changed'},[record()])
    assert not h.identity_conflict({'sha256':'different','url':'https://example.org/video?v=two'},[record()])


CCTV_H5 = 'https://content-static.cctvnews.cctv.com/snow-book/index.html'
CCTV_CM100 = CCTV_H5 + '?item_id=17481678720692177118'
CCTV_DOCU = CCTV_H5 + '?item_id=8368354395255713913'


def test_distinct_cctv_h5_stories_are_not_the_same_origin_but_same_hash_is_retired():
    old = record(url=CCTV_CM100)
    assert h.identity_conflict({'sha256': 'different', 'source_url': CCTV_DOCU}, [old]) is None
    assert h.identity_conflict({'sha256': 'a', 'source_url': CCTV_DOCU}, [old])['item_id'] == 'old'


@pytest.mark.parametrize('suffix', [
    '&utm_source=share&signature=changed#fragment',
    '&id=unrelated&v=unrelated&bvid=unrelated',
    '&item_id=17481678720692177118',
])
@pytest.mark.parametrize('field', ['url', 'source_url', 'reference_source_url'])
def test_same_cctv_item_id_is_retired_despite_tracking_or_source_field(suffix, field):
    assert h.identity_conflict({'sha256': 'transcoded', field: CCTV_CM100 + suffix}, [record(url=CCTV_CM100)])


@pytest.mark.parametrize('url', [
    'https://example.org/snow-book/index.html',
    'https://content-static.cctvnews.cctv.com.invalid/snow-book/index.html',
    'https://content-static.cctvnews.cctv.com/some-other-page.html',
    'https://content-static.cctvnews.cctv.com/snow-book/index.html/extra',
])
def test_item_id_is_not_a_global_duplicate_bypass(url):
    assert h._identity(url + '?item_id=123') == h._identity(url + '?item_id=456')


@pytest.mark.parametrize('query', ['item_id=', 'item_id=not-a-content-id', 'item_id=0',
                                    'item_id=123&item_id=456'])
def test_invalid_or_conflicting_cctv_identifiers_fail_closed(query):
    with pytest.raises(ValueError, match='item_id'):
        h.identity_conflict({'sha256': 'transcoded', 'source_url': CCTV_H5 + '?' + query},
                            [record(url=CCTV_CM100)])


def test_cctv_numeric_identifier_encoding_does_not_create_an_alias():
    assert h._identity(CCTV_H5 + '?item_id=000123') == h._identity(CCTV_H5 + '?item_id=%31%32%33')


def test_sampled_similarity_detects_reencoding_and_central_crop():
    rng=np.random.default_rng(7)
    # Low-frequency distinctive picture survives typical codec noise.
    original=np.asarray(Image.fromarray(rng.integers(0,256,(9,16),dtype=np.uint8)).resize((96,54)))
    noise=rng.integers(-2,3,original.shape)
    altered=np.clip(original.astype(int)+noise,0,255).astype('uint8')
    cropped=np.asarray(Image.fromarray(original[5:49,10:86]).resize((96,54)))
    index=h.VisualIndex([(a,b,'old','已发布') for a,b in h._fingerprints([original])])
    assert index.match(h._fingerprints([altered]))
    assert index.match(h._fingerprints([cropped]))
    different=np.asarray(Image.fromarray(rng.integers(0,256,(9,16),dtype=np.uint8)).resize((96,54)))
    assert not index.match(h._fingerprints([different]))


def test_black_padding_does_not_match_as_reused_content():
    assert h._fingerprints([np.zeros((54,96),dtype='uint8')])==[]


def test_signature_cache_survives_source_cleanup(tmp_path,monkeypatch):
    monkeypatch.setattr(h,'CACHE',tmp_path/'cache');monkeypatch.setattr(h,'ensure_memory_available',lambda:None)
    p=tmp_path/'source.png';Image.fromarray(np.random.default_rng(3).integers(0,256,(54,96),dtype='uint8')).save(p)
    sha=h.file_sha256(p);windows=[[0.,1.]];first=h.signatures(p,sha,windows);assert first
    p.unlink();assert h.signatures(p,sha,windows)==first
    with pytest.raises(ValueError,match='均缺失'):h.signatures(p,sha,[[2.,3.]])


@pytest.fixture
def db(tmp_path,monkeypatch):
    monkeypatch.setattr(h.settings, 'STORAGE_DIR', tmp_path)
    monkeypatch.setattr(h,'CACHE',tmp_path/'cache');monkeypatch.setattr(h,'ensure_memory_available',lambda:None)
    monkeypatch.setattr(h,'_library_paths',lambda:{})
    engine=create_engine('sqlite://');Base.metadata.create_all(engine,tables=[x.__table__ for x in
        [FactoryConfig,FactoryRun,FactoryItem,FactoryPublication,FactoryWorkOrder,FactoryEvent]])
    with sessionmaker(bind=engine)() as db:
        db.add(FactoryConfig(id=1));db.commit();yield db
    engine.dispose()


def add(db,tmp_path,name,status='submitted',renderer='single_event_report'):
    source=tmp_path/'source.png'
    if not source.exists():Image.fromarray(np.random.default_rng(2).integers(0,256,(54,96),dtype='uint8')).save(source)
    sha=h.file_sha256(source);edl=tmp_path/(name+'-edl.json')
    edl.write_text(json.dumps([{'asset_id':'clip','kind':'official_video','source_sha256':sha,'source_start':0,'source_end':3}]))
    manifest=tmp_path/(name+'-sources.json');manifest.write_text(json.dumps({'assets':[{'id':'clip','path':str(source),'sha256':sha}]}))
    run=FactoryRun(id=name+'-run',active_slot=null(),status='completed');db.add(run);db.flush()
    item=FactoryItem(id=name,run_id=run.id,position=0,status='completed',content={'title':name},
        media={'renderer_kind':renderer,'video_path':str(source),'edl_path':str(edl),'visual_manifest_path':str(manifest),
               'visual_sources':[{'id':'clip','sha256':sha}],'fingerprint':name})
    db.add(item);db.flush()
    if status:db.add(FactoryPublication(item_id=item.id,platform='douyin',action='publish',status=status,
        result={'submission_uncertain':status=='failed'}))
    db.commit();return item


@pytest.mark.parametrize('status',['submitted','running','queued','failed'])
def test_all_pending_and_uncertain_history_blocks_new_work_after_export_cleanup(db,tmp_path,status):
    old=add(db,tmp_path,'old',status);old.media={k:v for k,v in old.media.items() if k!='video_path'};db.commit()
    new=add(db,tmp_path,'new',None)
    with pytest.raises(h.FootageReuse,match='禁止复用历史画面'):h.require_fresh_publication(db,new,'douyin')


def test_new_renderer_cannot_skip_edl_guard(db,tmp_path):
    new=add(db,tmp_path,'new',None,renderer='some_custom_renderer')
    new.media={k:v for k,v in new.media.items() if k!='edl_path'}
    with pytest.raises(h.FootageReuse,match='缺少历史画面'):h.require_fresh_publication(db,new,'douyin')


def test_same_item_preparation_is_not_its_own_reuse_conflict(db,tmp_path):
    item=add(db,tmp_path,'current','prepared')
    assert h.require_fresh_publication(db,item,'douyin')['passed']


def test_archived_raw_cctv_urls_remain_usable_after_db_and_media_cleanup(db, tmp_path):
    from services.factory_history_archive import archive_history
    old = add(db, tmp_path, 'old')
    sha = old.media['visual_sources'][0]['sha256']
    old.media = {**old.media, 'visual_sources': [{'id': 'clip', 'sha256': sha, 'source_url': CCTV_CM100}]}
    db.commit()
    archive_history(db)
    db.query(FactoryPublication).delete()
    db.query(FactoryItem).delete()
    db.query(FactoryRun).delete()
    db.commit()
    for name in ('source.png', 'old-edl.json', 'old-sources.json'):
        (tmp_path / name).unlink()
    rows = h.history_records(db)
    assert h.identity_conflict({'sha256': 'transcoded', 'source_url': CCTV_CM100 + '&tracking=new'}, rows)
    assert h.identity_conflict({'sha256': 'different', 'source_url': CCTV_DOCU}, rows) is None
    assert h.identity_conflict({'sha256': sha, 'source_url': CCTV_DOCU}, rows)
    index, gaps = h.visual_history(rows)
    assert index.entries and gaps == []  # Existing visual cache keys still work.


def test_only_verified_crosspost_authorization_exempts_history(db,tmp_path,monkeypatch):
    from services import factory_makeup
    add(db,tmp_path,'old');new=add(db,tmp_path,'new',None)
    new.brief={'origin_item_id':'old'};db.commit()
    with pytest.raises(h.FootageReuse):h.require_fresh_publication(db,new,'kuaishou')
    monkeypatch.setattr(factory_makeup,'authorized_owner_crosspost',lambda *a:True)
    assert h.require_fresh_publication(db,new,'kuaishou')['exception']=='explicit_owner_same_work_crosspost'
