#!/usr/bin/env python3
"""Private, encrypted project migration. Never places secrets in web storage/Git."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SKIP = {'.git', '.venv', '__pycache__', '.cache', 'node_modules', 'Cache',
        'Code Cache', 'GPUCache', 'ShaderCache', 'GrShaderCache', 'DawnCache',
        'SingletonLock', 'SingletonSocket', 'SingletonCookie', 'DevToolsActivePort'}


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def copy_tree(source, target):
    """Copy data, dereferencing model links but never special files or locks."""
    if not source.exists():
        return
    def ignore(folder, names):
        return [name for name in names if name in SKIP or 'xiaohongshu' in name.lower()
                or name.endswith(('.log', '.pid', '.lock', '.tmp', '.pyc', '-wal', '-shm'))
                or ((Path(folder)/name).is_symlink() and not (Path(folder)/name).exists())]
    def copy_file(src, dst):
        src, dst = Path(src), Path(dst)
        # Safe for resuming our own unfinished snapshot; small mutable files
        # are always copied again. A fresh manifest hashes every result.
        if dst.is_file() and src.stat().st_size > 1024*1024:
            a,b=src.stat(),dst.stat()
            if (a.st_size,a.st_mtime_ns)==(b.st_size,b.st_mtime_ns): return str(dst)
        return shutil.copy2(src,dst)
    shutil.copytree(source, target, dirs_exist_ok=True, ignore=ignore, copy_function=copy_file)


def backup_db(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True) as src:
        with sqlite3.connect(target) as dst:
            src.backup(dst)
            if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('数据库备份校验未通过')
    target.chmod(0o600)


def inventory(root):
    rows = []
    for p in sorted(root.rglob('*')):
        if p.is_symlink():
            raise ValueError('迁移快照不允许未展开的软链接：' + str(p.relative_to(root)))
        if p.is_file() and p.name != 'migration-manifest.json':
            rows.append({'path': str(p.relative_to(root)), 'size': p.stat().st_size, 'sha256': digest(p)})
    return rows


def verify(root):
    manifest = json.loads((root / 'migration-manifest.json').read_text())
    for row in manifest['files']:
        path = root / row['path']
        if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
            raise ValueError('迁移文件缺失或越界：' + row['path'])
        if path.stat().st_size != row['size'] or digest(path) != row['sha256']:
            raise ValueError('迁移文件校验失败：' + row['path'])
    print(f"完整性检查通过：{len(manifest['files'])} 个文件", flush=True)
    return manifest


def archive(snapshot, output, key):
    """Streaming Zstandard + authenticated GnuPG symmetric encryption."""
    temporary = output.with_suffix(output.suffix + '.partial')
    with tempfile.TemporaryDirectory(prefix='gpg-', dir=output.parent) as home:
        os.chmod(home, 0o700)
        tar = subprocess.Popen(['tar', '-C', str(snapshot.parent), '-cf', '-', snapshot.name], stdout=subprocess.PIPE)
        zstd = subprocess.Popen(['zstd', '-q', '-T2', '-3'], stdin=tar.stdout, stdout=subprocess.PIPE)
        tar.stdout.close()
        gpg = subprocess.Popen(['gpg', '--homedir', home, '--batch', '--yes', '--pinentry-mode', 'loopback',
            '--passphrase-file', str(key), '--symmetric', '--cipher-algo', 'AES256', '--compress-algo', 'none',
            '--output', str(temporary)], stdin=zstd.stdout, stdout=subprocess.DEVNULL)
        zstd.stdout.close()
        results = [gpg.wait(), zstd.wait(), tar.wait()]
        if any(results):
            temporary.unlink(missing_ok=True)
            raise RuntimeError('打包或加密失败，未产生可交付文件')
    temporary.chmod(0o600)
    temporary.replace(output)
    output.with_name(output.name + '.sha256').write_text(digest(output) + '  ' + output.name + '\n')


def export(destination, *, include_codex_auth=False, resume=False):
    destination = destination.resolve()
    if destination.is_relative_to(ROOT):
        raise ValueError('备份必须放在工程之外，不能进入 Git 或 /storage 下载目录')
    if resume and (not (destination/'short-video-ai-factory').is_dir()
                   or any(destination.glob('*.gpg'))):
        raise ValueError('只能恢复尚未生成加密包的本次快照')
    destination.mkdir(parents=True, mode=0o700, exist_ok=resume)
    destination.chmod(0o700)
    production_units = ['short-video-ai-factory-' + role + '.service' for role in
                        ['worker','scheduler','operations','references','creator-douyin','creator-kuaishou']]
    production_units.append('short-video-ai-factory-kuaishou-transport.timer')
    running_at_snapshot = [s for s in production_units if subprocess.run(
        ['systemctl','--user','is-active','--quiet',s]).returncode == 0]
    stage = destination / 'short-video-ai-factory'
    stage.mkdir(mode=0o700, exist_ok=resume)
    names = subprocess.check_output(['git', '-C', str(ROOT), 'ls-files', '-z', '--cached', '--others', '--exclude-standard']).split(b'\0')
    for name in names:
        if not name:
            continue
        rel = Path(os.fsdecode(name)); source = ROOT / rel
        if source.is_file():
            target = stage / rel; target.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(source, target)
    print('复制代码、前端成品、模型和业务素材……', flush=True)
    for rel in ['frontend/dist', 'backend/storage', 'backend/engines/CosyVoice',
                '.runtime/voice-reference', '.runtime/voice-originals']:
        copy_tree(ROOT / rel, stage / rel)
    # Preserve this day's in-progress custom edits; historical test dumps are not runtime dependencies.
    today_prefix = datetime.now().strftime('%b%d').lower()
    for p in (ROOT / '.runtime/qa').glob(today_prefix + '-*'):
        if p.is_dir():
            copy_tree(p, stage / '.runtime/qa' / p.name)
    for rel in ['backend/.env', '.runtime/operations/work-metrics.json']:
        p = ROOT / rel
        if p.is_file():
            dest = stage / rel; dest.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(p, dest); dest.chmod(0o600)
    for p in (ROOT / '.runtime').glob('*.env'):
        shutil.copy2(p, stage / '.runtime' / p.name)
    # The SQLite backup API includes committed WAL transactions without stopping production.
    backup_db(ROOT / 'backend/distill.db', stage / 'backend/distill.db')
    # Briefly stop only idle platform browsers for consistent Chromium profiles.
    services = ['short-video-ai-factory-creator-' + p + '.service' for p in ['douyin', 'kuaishou', 'bilibili']]
    active = [s for s in services if subprocess.run(['systemctl', '--user', 'is-active', '--quiet', s]).returncode == 0]
    for platform in ['douyin', 'kuaishou', 'bilibili']:
        for path in (ROOT / '.runtime/creator-connectors' / platform / 'results').glob('*.json'):
            if json.loads(path.read_text()).get('status') in {'queued', 'running'}:
                raise RuntimeError('有平台命令执行中；保留快照，稍后再导出登录状态')
    try:
        if active:
            subprocess.run(['systemctl', '--user', 'stop', *active], check=True, timeout=65)
        for platform in ['douyin', 'kuaishou', 'bilibili']:
            base = Path('.runtime/creator-connectors') / platform
            for folder in ['profile', 'results', 'commands']:
                copy_tree(ROOT / base / folder, stage / base / folder)
            p = ROOT / base / 'submissions.json'
            if p.exists():
                shutil.copy2(p, stage / base / p.name)
    finally:
        if active:
            subprocess.run(['systemctl', '--user', 'start', *active], check=True, timeout=65)
    # Fonts and cached speech recognition weights are machine-external dependencies.
    fonts = stage / 'backend/storage/fonts'; fonts.mkdir(exist_ok=True)
    for weight in ['Regular', 'Bold']:
        p = Path('/usr/share/fonts/opentype/noto') / f'NotoSansCJK-{weight}.ttc'
        if p.exists():
            shutil.copy2(p, fonts / p.name)
    license_file = Path('/usr/share/doc/fonts-noto-cjk/copyright')
    if license_file.exists():
        shutil.copy2(license_file, fonts / 'Noto-CJK-COPYRIGHT.txt')
    cache = Path.home() / '.cache/huggingface/hub/models--Systran--faster-whisper-medium/snapshots'
    snapshots = sorted(cache.glob('*'), key=lambda p: p.stat().st_mtime) if cache.exists() else []
    if snapshots:
        copy_tree(snapshots[-1], stage / 'backend/storage/models/faster-whisper-medium')
    compat = ROOT / 'backend/engines/CosyVoice/.venv/lib/python3.10/site-packages/huggingface_hub_compat.py'
    if compat.exists():
        shutil.copy2(compat, stage / 'backend/engines/CosyVoice/huggingface_hub_compat.py')
    if include_codex_auth:
        auth = Path(os.environ.get('CODEX_HOME', str(Path.home() / '.codex'))) / 'auth.json'
        if auth.is_file():
            folder = stage / '.runtime/migration-credentials'; folder.mkdir(mode=0o700)
            shutil.copy2(auth, folder / 'codex-auth.json'); (folder / 'codex-auth.json').chmod(0o600)
    print('计算文件校验清单……', flush=True)
    files = inventory(stage)
    manifest = {'version': 1, 'created_at': datetime.now(timezone.utc).isoformat(), 'source_root': str(ROOT),
        'source_platform': 'linux-x86_64', 'target_platform': 'macOS-arm64',
        'commit': subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip(),
        'snapshot_mode': 'online_backup' if running_at_snapshot else 'stopped_source',
        'source_active_units': running_at_snapshot,
        'files': files, 'contains_private_credentials': True, 'first_start_mode': 'standby',
        'not_included': ['Git history', 'Linux virtualenvs and CUDA binaries', 'Redis pending queue',
                         'old QA dumps/backups', 'cancelled SadTalker experimental environment', 'Codex chat history']}
    (stage / 'migration-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    key = destination / '迁移包解密密钥.txt'; key.write_text(secrets.token_urlsafe(36) + '\n'); key.chmod(0o600)
    output = destination / 'short-video-ai-factory-mac-m3.tar.zst.gpg'
    print('加密迁移包……', flush=True); archive(stage, output, key)
    shutil.copy2(ROOT / 'scripts/unpack_migration.command', destination / '解密解压.command')
    (destination / '解密解压.command').chmod(0o700)
    print(json.dumps({'archive': str(output), 'bytes': output.stat().st_size,
                      'files': len(files), 'key_file': str(key)}, ensure_ascii=False), flush=True)


def relocate(root):
    """Update paths on an extracted copy; never touch the source installation."""
    root = root.resolve(); manifest = json.loads((root / 'migration-manifest.json').read_text())
    old = manifest['source_root']; new = str(root)
    if old == new:
        raise ValueError('不能在原生产目录执行迁移恢复')
    marker = root / '.runtime/migration-restored.json'
    if marker.exists():
        if json.loads(marker.read_text())['root'] != new:
            raise ValueError('已经恢复过的目录请勿再次移动；请从原包恢复到最终位置')
        print('此目录已恢复，保留当前配置'); return
    verify(root)
    dbpath = root / 'backend/distill.db'
    with sqlite3.connect(dbpath) as db:
        saved = dict(zip([r[1] for r in db.execute('PRAGMA table_info(factory_config)')], db.execute('SELECT * FROM factory_config LIMIT 1').fetchone()))
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            cols = [r[1] for r in db.execute('PRAGMA table_info("' + table.replace('"', '""') + '")') if r[2].upper() in {'TEXT', 'JSON'} or 'CHAR' in r[2].upper()]
            for col in cols:
                qtable = '"' + table.replace('"', '""') + '"'; qcol = '"' + col.replace('"', '""') + '"'
                db.execute(f'UPDATE {qtable} SET {qcol}=replace({qcol},?,?) WHERE instr({qcol},?)>0', (old,new,old))
        db.execute('UPDATE factory_config SET schedule_enabled=0,publish_enabled=0,production_on_release_clock=0')
        if 'daily_fallback_enabled' in saved:
            db.execute('UPDATE factory_config SET daily_fallback_enabled=0')
        db.execute('UPDATE blogger_watches SET enabled=0')
    # JSON evidence files also carry paths; modify values, not media binary data.
    for area in [root / 'backend/storage', root / '.runtime']:
        for p in area.rglob('*'):
            if p.is_file() and p.suffix in {'.json', '.env', '.jsonl', '.txt', '.ass', '.srt'} and p.stat().st_size < 32*1024*1024 and 'profile' not in p.relative_to(area).parts:
                try:
                    text = p.read_text()
                    if old in text:
                        p.write_text(text.replace(old, new))
                except UnicodeDecodeError:
                    continue
    envfile = root / 'backend/.env'; text = envfile.read_text().replace(old, new)
    # CLI/Python paths are host-specific; keep API credentials and network settings intact.
    lines = [line for line in text.splitlines() if not line.startswith(('FACTORY_CODEX_BIN=', 'VOICE_CLONE_COMMAND=', 'WHISPER_MODEL=', 'REDIS_URL='))]
    lines.extend(['FACTORY_CODEX_BIN=codex', 'REDIS_URL=redis://127.0.0.1:16379/0',
                  'WHISPER_MODEL=' + json.dumps(str(root / 'backend/storage/models/faster-whisper-medium')),
                  'VOICE_CLONE_COMMAND=' + json.dumps(str(root / 'backend/engines/CosyVoice/.venv/bin/python') + ' ' + str(root / 'backend/services/clone_tts.py') + ' --ref {sample_path} --text {text_file} --out {output_path}')])
    envfile.write_text('\n'.join(lines) + '\n'); envfile.chmod(0o600)
    for platform in ['douyin', 'kuaishou', 'bilibili']:
        folder = root / '.runtime/creator-connectors' / platform
        commands = folder / 'commands'
        if commands.exists():
            commands.rename(folder / 'commands-before-migration')
        commands.mkdir(parents=True, mode=0o700, exist_ok=True)
        # Linux Chromium keyring data cannot be assumed portable to macOS.
        if (folder / 'profile').exists():
            (folder / 'profile').rename(folder / 'profile-linux-backup')
        (folder / 'profile').mkdir(mode=0o700)
        for name in ['daemon.pid', 'state.json', 'login-request.json', 'verification-token.json']:
            (folder / name).unlink(missing_ok=True)
    marker.write_text(json.dumps({'root': new, 'source_root': old, 'mode': 'standby',
        'snapshot_mode': manifest.get('snapshot_mode', 'online_backup'),
        'original_factory_config': saved, 'restored_at': datetime.now(timezone.utc).isoformat()}, ensure_ascii=False, indent=2)); marker.chmod(0o600)
    print('恢复完成；自动制作和发布已在此副本关闭，历史回执保留，旧命令未重放。')


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__); sub = parser.add_subparsers(dest='action', required=True)
    p = sub.add_parser('export'); p.add_argument('destination', type=Path); p.add_argument('--include-codex-auth', action='store_true'); p.add_argument('--resume', action='store_true')
    for name in ['verify', 'restore']:
        p = sub.add_parser(name); p.add_argument('directory', type=Path, nargs='?', default=ROOT)
    args = parser.parse_args()
    if args.action == 'export': export(args.destination, include_codex_auth=args.include_codex_auth, resume=args.resume)
    elif args.action == 'verify': verify(args.directory)
    else: relocate(args.directory)


if __name__ == '__main__':
    main()
