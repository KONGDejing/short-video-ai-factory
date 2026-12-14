#!/usr/bin/env python3
"""Configuration-only private snapshots; no media, database or browser profile."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
FILES = ['backend/.env', '.runtime/operations/work-metrics.json',
         '.runtime/factory-branding.json', 'backend/data/factory_editorial_policy.json',
         'backend/storage/factory/history-ledger.json']
TABLES = {
    'factory_config': None,
    'user_profile': None,
    'bloggers': ['id', 'name', 'platform', 'profile_url'],
    'blogger_watches': ['blogger_id', 'enabled', 'interval_seconds', 'daily_import_limit', 'profile_url'],
    'factory_growth_plans': ['id', 'policy'],
}


def settings_rows(path):
    result = {}
    with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        for table, columns in TABLES.items():
            if not db.execute('SELECT 1 FROM sqlite_master WHERE type="table" AND name=?', (table,)).fetchone():
                continue
            select = ','.join(columns) if columns else '*'
            result[table] = [dict(r) for r in db.execute(f'SELECT {select} FROM {table}')]
    return result


def build_snapshot(root, destination, *, include_codex_auth=False):
    root, destination = root.resolve(), destination.resolve()
    if destination.exists():
        raise ValueError('快照目录已存在，不覆盖')
    # Plaintext snapshots may only be staged under the private runtime area.
    if not destination.is_relative_to(root / '.runtime'):
        raise ValueError('配置快照必须保存在私有 .runtime 内')
    destination.mkdir(parents=True, mode=0o700)
    files = [root / rel for rel in FILES]
    files += list((root / '.runtime').glob('*.env'))
    files += list((root / 'backend/storage/factory/footage-history').glob('*.json'))
    for source in files:
        if not source.is_file() or source.is_symlink():
            continue
        target = destination / source.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        target.chmod(0o600)
    if include_codex_auth:
        source = Path(os.environ.get('CODEX_HOME', str(Path.home() / '.codex'))) / 'auth.json'
        if source.is_file():
            target = destination / '.runtime/migration-credentials/codex-auth.json'
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            target.chmod(0o600)
    (destination / 'database-settings.json').write_text(json.dumps(
        settings_rows(root / 'backend/distill.db'), ensure_ascii=False, indent=2))
    manifest = {'version': 1, 'source_root': str(root), 'kind': 'configuration_only', 'files': []}
    for path in sorted(destination.rglob('*')):
        if path.is_file():
            manifest['files'].append({'path': str(path.relative_to(destination)),
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'bytes': path.stat().st_size})
    (destination / 'configuration-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def apply_settings(db, rows):
    """Only selected setting tables; copied production queues are impossible."""
    for table in ('factory_items', 'factory_publications'):
        if db.execute('SELECT 1 FROM sqlite_master WHERE name=?', (table,)).fetchone():
            if db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]:
                raise ValueError('目标已有生产记录，拒绝覆盖')
    for table in TABLES:
        columns = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
        for saved in rows.get(table, []):
            row = {k: v for k, v in saved.items() if k in columns}
            if table == 'factory_config':
                row.update(schedule_enabled=0, publish_enabled=0, production_on_release_clock=0)
                if 'daily_fallback_enabled' in columns:
                    row['daily_fallback_enabled'] = 0
            elif table == 'blogger_watches':
                row['enabled'] = 0
                row.update(status='waiting', summary='{}')
            elif table == 'bloggers':
                row['status'] = 'pending'
            elif table == 'factory_growth_plans':
                row.update(started_at=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(), baselines='{}')
            elif table == 'user_profile':
                row.update(voice_clone_enabled='false', voice_clone_sample_path=None, photo_path=None)
            if row:
                keys = list(row)
                db.execute(f'INSERT OR REPLACE INTO {table} ({",".join(keys)}) VALUES ({",".join("?" for _ in keys)})',
                           [row[k] for k in keys])


def restore(source, root):
    source, root = source.resolve(), root.resolve()
    manifest = json.loads((source / 'configuration-manifest.json').read_text())
    if manifest.get('kind') != 'configuration_only' or manifest.get('version') != 1:
        raise ValueError('不是配置专用包')
    if root == Path(manifest['source_root']) or (root / 'backend/.env').exists() or (root / 'backend/distill.db').exists():
        raise ValueError('只允许导入全新 Git 克隆目录，不能覆盖当前生产环境')
    for row in manifest['files']:
        path = source / row['path']
        target = root / row['path']
        if not path.resolve().is_relative_to(source) or not target.resolve().is_relative_to(root):
            raise ValueError('配置路径越界')
        if hashlib.sha256(path.read_bytes()).hexdigest() != row['sha256']:
            raise ValueError('配置包完整性校验失败')
    old = manifest['source_root']
    saved = json.loads((source / 'database-settings.json').read_text().replace(old, str(root)))
    for row in manifest['files']:
        if row['path'] == 'database-settings.json':
            continue
        target = root / row['path']
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((source / row['path']).read_text().replace(old, str(root)))
        target.chmod(0o600)
    env = root / 'backend/.env'
    lines = [s for s in env.read_text().splitlines() if not s.startswith(
        ('FACTORY_CODEX_BIN=', 'DATABASE_URL=', 'VOICE_CLONE_COMMAND=', 'WHISPER_MODEL=', 'REDIS_URL='))]
    lines += ['FACTORY_CODEX_BIN=codex', 'REDIS_URL=redis://127.0.0.1:16379/0', 'WHISPER_MODEL=medium',
        'VOICE_CLONE_COMMAND=' + json.dumps(str(root / 'backend/engines/CosyVoice/.venv/bin/python') + ' ' +
            str(root / 'backend/services/clone_tts.py') + ' --ref {sample_path} --text {text_file} --out {output_path}')]
    env.write_text('\n'.join(lines) + '\n')
    sys.path.insert(0, str(root / 'backend'))
    # The schema comes from the checked-out code, never from the private package.
    from database import init_db
    init_db()
    with sqlite3.connect(root / 'backend/distill.db') as db:
        apply_settings(db, saved)
    marker = root / '.runtime/configuration-restored.json'
    marker.write_text(json.dumps({'mode': 'standby', 'source_root': old, 'original_settings': saved}, ensure_ascii=False))
    print('配置导入完成；自动制作、发布和对标追踪处于待机。平台需重新扫码，音色和模型需另行安装。')


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['snapshot', 'restore'])
    parser.add_argument('directory', type=Path)
    parser.add_argument('--include-codex-auth', action='store_true')
    args = parser.parse_args()
    if args.action == 'snapshot':
        manifest = build_snapshot(ROOT, args.directory, include_codex_auth=args.include_codex_auth)
        print(json.dumps({'files': len(manifest['files']), 'bytes': sum(r['bytes'] for r in manifest['files'])}))
    else:
        restore(args.directory, ROOT)


if __name__ == '__main__':
    main()
