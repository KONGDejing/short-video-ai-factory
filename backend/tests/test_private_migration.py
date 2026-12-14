"""A restore must preserve receipts/credentials while preventing queue replay."""
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

ROOT=Path(__file__).resolve().parents[2]


def module(name):
    spec=importlib.util.spec_from_file_location(name,ROOT/'scripts'/(name+'.py'))
    obj=importlib.util.module_from_spec(spec);spec.loader.exec_module(obj);return obj


def test_snapshot_includes_committed_wal(tmp_path):
    m=module('private_migration'); src=tmp_path/'live.db';out=tmp_path/'copy.db'
    with sqlite3.connect(src) as db:
        db.execute('PRAGMA journal_mode=WAL');db.execute('CREATE TABLE receipt(id TEXT)')
        db.execute('INSERT INTO receipt VALUES (?)',('official-receipt',));db.commit()
        m.backup_db(src,out)
    with sqlite3.connect(out) as db:assert db.execute('SELECT id FROM receipt').fetchone()==('official-receipt',)


def test_copy_preserves_resolved_models_but_skips_missing_training_link(tmp_path):
    m=module('private_migration');src=tmp_path/'src';src.mkdir();dst=tmp_path/'dst'
    (src/'weights').write_bytes(b'model');(src/'model-link').symlink_to('weights')
    (src/'unused-training-data').symlink_to('/missing/training/data')
    m.copy_tree(src,dst)
    assert (dst/'model-link').read_bytes()==b'model' and not (dst/'model-link').is_symlink()
    assert not (dst/'unused-training-data').exists()


def restored_fixture(root,old):
    (root/'backend').mkdir(parents=True);(root/'.runtime').mkdir()
    with sqlite3.connect(root/'backend/distill.db') as db:
        db.execute('CREATE TABLE factory_config(id INTEGER,schedule_enabled INTEGER,publish_enabled INTEGER,production_on_release_clock INTEGER)')
        db.execute('INSERT INTO factory_config VALUES(1,1,1,1)')
        db.execute('CREATE TABLE blogger_watches(enabled INTEGER)');db.execute('INSERT INTO blogger_watches VALUES(1)')
        db.execute('CREATE TABLE receipts(id TEXT,payload JSON)')
        db.execute('INSERT INTO receipts VALUES(?,?)',('official',json.dumps({'video':old+'/backend/storage/成片.mp4'})))
    (root/'backend/.env').write_text('FACTORY_CODEX_BIN='+old+'/.local/bin/codex\nANTHROPIC_API_KEY=example-placeholder\n')
    for p in ['douyin','kuaishou','bilibili']:
        folder=root/'.runtime/creator-connectors'/p
        (folder/'commands').mkdir(parents=True);(folder/'commands/queued.json').write_text('{"action":"publish"}')
        (folder/'profile').mkdir();(folder/'profile/Cookies').write_bytes(b'private-session-fixture')
    m=module('private_migration');manifest={'source_root':old,'files':m.inventory(root)}
    (root/'migration-manifest.json').write_text(json.dumps(manifest));return m


def test_relocation_preserves_receipts_and_fences_both_machines(tmp_path):
    old='/previous host/factory';m=restored_fixture(tmp_path,old)
    m.relocate(tmp_path)
    with sqlite3.connect(tmp_path/'backend/distill.db') as db:
        assert db.execute('SELECT schedule_enabled,publish_enabled,production_on_release_clock FROM factory_config').fetchone()==(0,0,0)
        receipt=db.execute('SELECT id,payload FROM receipts').fetchone()
        assert receipt[0]=='official' and json.loads(receipt[1])['video']==str(tmp_path)+'/backend/storage/成片.mp4'
    for p in ['douyin','kuaishou','bilibili']:
        folder=tmp_path/'.runtime/creator-connectors'/p
        assert list((folder/'commands').iterdir())==[]
        assert (folder/'commands-before-migration/queued.json').is_file()
        assert (folder/'profile-linux-backup/Cookies').read_bytes()==b'private-session-fixture'
    assert 'example-placeholder' in (tmp_path/'backend/.env').read_text()
    m.relocate(tmp_path)  # Must not re-enable or rewrite queues on a second start.


def test_tampering_blocks_restore_and_original_path_is_rejected(tmp_path):
    m=restored_fixture(tmp_path,'/old')
    (tmp_path/'backend/.env').write_text('changed')
    with pytest.raises(ValueError,match='校验失败'):m.relocate(tmp_path)
    manifest=json.loads((tmp_path/'migration-manifest.json').read_text());manifest['source_root']=str(tmp_path)
    (tmp_path/'migration-manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError,match='原生产目录'):m.relocate(tmp_path)


def test_private_guard_never_displays_secret_and_allows_template():
    g=module('guard_private_commit')
    for name in ['backend/.env','.runtime/creator-connectors/douyin/state.json','backup.db','snapshot.tar.zst.gpg','migration-manifest.json','short-video-ai-factory-Mac-M3-迁移包.zip','short-video-ai-factory-Mac-M3-迁移包.zip.partial','short-video-ai-factory-Mac-M3-配置包.zip','configuration-manifest.json','database-settings.json','history-ledger.json']:
        assert g.findings(name,b'harmless')==['private file']
    assert not g.findings('.env.example',b'OPENAI_API_KEY=your_example_placeholder\n')
    assert not g.findings('.env.example',b'OPENAI_API_KEY=\nOPENAI_BASE_URL=https://api.example.com/v1\n')
    secret='sk-'+('a8B2'*12)
    assert g.findings('code.py',('KEY="'+secret+'"').encode())==['API token']
    assert all(secret not in issue for issue in g.findings('code.py',secret.encode()))


def test_staged_guard_rejects_forced_private_file(tmp_path):
    subprocess.run(['git','init','-q',str(tmp_path)],check=True)
    (tmp_path/'backend').mkdir();(tmp_path/'backend/.env').write_text('private-placeholder')
    subprocess.run(['git','-C',str(tmp_path),'add','backend/.env'],check=True)
    result=subprocess.run([sys.executable,str(ROOT/'scripts/guard_private_commit.py')],cwd=tmp_path,capture_output=True,text=True)
    assert result.returncode==1 and 'backend/.env' in result.stderr
    assert 'private-placeholder' not in result.stderr


def test_pre_push_scans_removed_secret_in_outgoing_history(tmp_path):
    subprocess.run(['git','init','-q',str(tmp_path)],check=True)
    def run(*args):
        return subprocess.check_output(['git','-C',str(tmp_path),'-c','user.name=Test','-c','user.email=test@example.invalid',*args],text=True).strip()
    (tmp_path/'a.py').write_text('safe=1');run('add','.');run('commit','-qm','base');base=run('rev-parse','HEAD')
    secret='sk-'+('9AbC'*12)
    (tmp_path/'a.py').write_text('KEY="'+secret+'"');run('add','.');run('commit','-qm','credential')
    (tmp_path/'a.py').write_text('safe=2');run('add','.');run('commit','-qm','remove');head=run('rev-parse','HEAD')
    result=subprocess.run([sys.executable,str(ROOT/'scripts/guard_private_commit.py'),'--pre-push'],cwd=tmp_path,
        input=f'refs/heads/main {head} refs/heads/main {base}\n',capture_output=True,text=True)
    assert result.returncode==1 and 'API token' in result.stderr and secret not in result.stderr


def test_restore_disables_daily_fallback_but_saves_takeover_value(tmp_path):
    m=restored_fixture(tmp_path,'/old')
    with sqlite3.connect(tmp_path/'backend/distill.db') as db:
        db.execute('ALTER TABLE factory_config ADD COLUMN daily_fallback_enabled INTEGER DEFAULT 1')
    manifest={'source_root':'/old','files':m.inventory(tmp_path)}
    (tmp_path/'migration-manifest.json').write_text(json.dumps(manifest))
    m.relocate(tmp_path)
    with sqlite3.connect(tmp_path/'backend/distill.db') as db:
        assert db.execute('SELECT daily_fallback_enabled FROM factory_config').fetchone()==(0,)
    state=json.loads((tmp_path/'.runtime/migration-restored.json').read_text())
    assert state['original_factory_config']['daily_fallback_enabled']==1
