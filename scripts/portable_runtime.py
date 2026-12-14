#!/usr/bin/env python3
"""Local Mac supervisor. A restored copy starts as a read-only production standby."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import plistlib
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / '.runtime'
LABEL = 'com.short-video-ai-factory.local'


def environment():
    from dotenv import dotenv_values
    result = dict(os.environ)
    # launchd does not inherit Terminal's PATH or virtualenv.
    result['PATH'] = ':'.join([str(ROOT / '.venv/bin'), '/opt/homebrew/bin', '/usr/local/bin',
                              str(Path.home() / '.local/bin'), result.get('PATH', '/usr/bin:/bin')])
    for name in ['service-network.env', 'creator-browser.env']:
        path = RUNTIME / name
        if path.exists():
            result.update({k:v for k,v in dotenv_values(path, interpolate=False).items() if v is not None})
    result.update(PYTHONUNBUFFERED='1', OMP_NUM_THREADS='4', MKL_NUM_THREADS='4',
                  FACTORY_COSYVOICE_CUDA_DEVICES='', REDIS_URL='redis://127.0.0.1:16379/0')
    return result


def doctor():
    """No platform login, publishing or model requests in this check."""
    sys.path.insert(0, str(ROOT / 'backend'))
    from services.factory_resources import memory_state
    from services.factory_media import FONT_REGULAR, FONT_BOLD
    from services.factory_voice import selected_owner_voice
    from database import SessionLocal
    checks = {}
    for binary in ['ffmpeg', 'ffprobe', 'redis-server', 'codex']:
        checks[binary] = bool(shutil.which(binary, path=environment()['PATH']))
    checks['fonts'] = FONT_REGULAR.is_file() and FONT_BOLD.is_file()
    checks['frontend'] = (ROOT / 'frontend/dist/index.html').is_file()
    checks['cosyvoice_model'] = (ROOT / 'backend/storage/models/CosyVoice2-0.5B/cosyvoice2.yaml').is_file()
    checks['whisper_model'] = (ROOT / 'backend/storage/models/faster-whisper-medium/model.bin').is_file()
    checks['cosyvoice_python'] = (ROOT / 'backend/engines/CosyVoice/.venv/bin/python').is_file()
    with SessionLocal() as db:
        try:
            voice = selected_owner_voice(db)
            checks['owner_voice'] = bool(voice and Path(voice['_reference_path']).is_file())
        except (OSError, ValueError):
            checks['owner_voice'] = False
    checks['memory'] = not memory_state(fresh=True)['blocked']
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    if not all(checks.values()):
        raise SystemExit('自检尚有缺项；未开启自动生产或发布。')


def voice_test():
    """Exercise the installed Mac engine with the selected reference, locally."""
    sys.path.insert(0, str(ROOT / 'backend'))
    from database import SessionLocal
    from services.factory_voice import selected_owner_voice, synthesize_factory_audio
    with SessionLocal() as db:
        voice=selected_owner_voice(db)
    if not voice: raise SystemExit('没有已校准的本人音色，不能完成迁移配音验收。')
    result=synthesize_factory_audio('migration-voice-test',
        {'script':'这是内容工厂的迁移配音测试。我们保留原来的音色，核对声音是否清晰、自然。'},
        RUNTIME/'migration-smoke',owner_voice=voice)
    if result.get('tts_engine')!='cosyvoice2-owner-reference':
        raise SystemExit('迁移测试没有使用指定音色。')
    print('配音测试完成：'+result['audio_path'])


def serve(port, production):
    marker = RUNTIME / 'migration-restored.json'
    if not marker.exists():
        raise SystemExit('请先对迁移副本执行 restore，不能误启动原生产工程。')
    if production and json.loads(marker.read_text()).get('mode') != 'production':
        raise SystemExit('请先执行 takeover --source-stopped，确认旧机器已停止自动任务。')
    RUNTIME.mkdir(mode=0o700, exist_ok=True)
    env = environment(); python = str(ROOT / '.venv/bin/python')
    commands = [('api-mac', [python, '-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', str(port)])]
    if production:
        # Dedicated empty broker: never restore another host's queued commands.
        redis = shutil.which('redis-server', path=env['PATH'])
        if not redis: raise SystemExit('缺少 redis-server，请先运行安装脚本。')
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1',16379)) == 0:
                raise SystemExit('16379 已被占用，请核对，不能使用未知 Redis 队列。')
        commands.insert(0, ('redis-mac', [redis, '--bind', '127.0.0.1', '--port', '16379', '--save', '', '--appendonly', 'no']))
        commands += [('worker-mac', [python, '-m', 'celery', '-A', 'tasks.celery_app', 'worker', '-l', 'info',
                                      '-c', '1', '--pool', 'solo', '-Q', 'short_video_ai_factory'])]
        commands += [(name+'-mac',[python,'-m','services.'+module]) for name,module in
                     [('scheduler','factory_scheduler'),('operations','factory_operations'),('references','reference_watch')]]
    children = []; stopped = False
    def stop(*_):
        nonlocal stopped
        stopped = True
    signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGINT, stop)
    with (RUNTIME / 'portable-supervisor.lock').open('a') as lock:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise SystemExit('此目录已有运行中的 Mac 服务。')
        try:
            for name, command in commands:
                with (RUNTIME / (name+'.log')).open('ab') as log:
                    children.append(subprocess.Popen(command,cwd=ROOT/'backend',env=env,
                        stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True))
            print(f'管理台：http://localhost:{port}；模式：'+('生产' if production else '待机，未自动发片'), flush=True)
            while not stopped:
                failed = [p for p in children if p.poll() is not None]
                if failed: raise RuntimeError('子服务退出，请查看 .runtime/*-mac.log')
                time.sleep(1)
        finally:
            for child in children:
                if child.poll() is None: os.killpg(child.pid,signal.SIGTERM)
            for child in children:
                try: child.wait(timeout=15)
                except subprocess.TimeoutExpired: os.killpg(child.pid,signal.SIGKILL); child.wait()


def takeover(source_stopped):
    if not source_stopped: raise SystemExit('先停旧机器，再带 --source-stopped 执行，避免重复发布。')
    doctor()
    marker=RUNTIME/'migration-restored.json'; state=json.loads(marker.read_text()); config=state['original_factory_config']
    if state.get('snapshot_mode') != 'stopped_source':
        raise SystemExit('这是运行中的备份。旧机器停工后请再生成最终迁移包，避免漏掉快照后的发布回执；不能直接接管。')
    with sqlite3.connect(ROOT/'backend/distill.db') as db:
        db.execute('UPDATE factory_config SET schedule_enabled=?,publish_enabled=?,production_on_release_clock=?',
                   tuple(config.get(k,0) for k in ['schedule_enabled','publish_enabled','production_on_release_clock']))
        columns = {r[1] for r in db.execute('PRAGMA table_info(factory_config)')}
        if 'daily_fallback_enabled' in columns:
            db.execute('UPDATE factory_config SET daily_fallback_enabled=?', (config.get('daily_fallback_enabled', 0),))
    state['mode']='production'; marker.write_text(json.dumps(state,ensure_ascii=False,indent=2)); marker.chmod(0o600)
    print('已恢复原生产开关。运行 install --production 后开始常驻；历史命令不会重放。')


def install(port,production):
    if sys.platform != 'darwin': raise SystemExit('launchd 安装仅支持 macOS')
    if not (RUNTIME/'migration-restored.json').exists(): raise SystemExit('先执行迁移恢复')
    if production and json.loads((RUNTIME/'migration-restored.json').read_text()).get('mode')!='production':
        raise SystemExit('先执行 takeover --source-stopped')
    folder=Path.home()/'Library/LaunchAgents'; folder.mkdir(parents=True,exist_ok=True)
    path=folder/(LABEL+'.plist'); args=[str(ROOT/'.venv/bin/python'),str(Path(__file__).resolve()),'serve','--port',str(port)]
    if production: args.append('--production')
    data={'Label':LABEL,'ProgramArguments':args,'WorkingDirectory':str(ROOT/'backend'),
          'EnvironmentVariables':{'PATH':environment()['PATH']},'RunAtLoad':True,'KeepAlive':True,'ThrottleInterval':15,
          'StandardOutPath':str(RUNTIME/'supervisor-mac.log'),'StandardErrorPath':str(RUNTIME/'supervisor-mac.log')}
    path.write_bytes(plistlib.dumps(data));path.chmod(0o600)
    domain='gui/'+str(os.getuid())
    subprocess.run(['launchctl','bootout',domain+'/'+LABEL],capture_output=True)
    subprocess.run(['launchctl','bootstrap',domain,str(path)],check=True)
    print(f'已安装登录后常驻服务：http://localhost:{port}。电脑睡眠期间不能制作或发布。')


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['doctor','voice-test','serve','install','stop','takeover'])
    p.add_argument('--port',type=int,default=3000);p.add_argument('--production',action='store_true');p.add_argument('--source-stopped',action='store_true');a=p.parse_args()
    if a.action=='doctor':doctor()
    elif a.action=='voice-test':voice_test()
    elif a.action=='serve':serve(a.port,a.production)
    elif a.action=='install':install(a.port,a.production)
    elif a.action=='takeover':takeover(a.source_stopped)
    else:
        if sys.platform!='darwin':raise SystemExit('stop 仅管理 Mac launchd 服务')
        subprocess.run(['launchctl','bootout','gui/'+str(os.getuid())+'/'+LABEL],check=True)
        sys.path.insert(0,str(ROOT/'backend'))
        from services.creator_connector import _alive,platform_directory
        for platform in ['douyin','kuaishou','bilibili']:
            if _alive(platform):os.kill(int((platform_directory(platform)/'daemon.pid').read_text()),signal.SIGTERM)


if __name__=='__main__':main()
