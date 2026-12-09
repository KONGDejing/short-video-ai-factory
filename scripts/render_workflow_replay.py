#!/usr/bin/env python3
"""Film a local, data-backed workflow replay. No account or publishing actions.

The bundle contains manifest.json and explicitly prepared, non-sensitive screen
assets. The HTML uses those real records in a cinematic interface replay; it
does not pretend to execute model calls or submit to a platform while filming.
Audio, browser profiles and intermediate captures remain outside the bundle.
"""
import argparse
import contextlib
import functools
import http.server
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time

import cv2
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from services.factory_resources import ensure_memory_available


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def run(args):
    ensure_memory_available()
    bundle = args.bundle.resolve()
    manifest = json.loads((bundle / 'manifest.json').read_text())
    duration = float(manifest['duration'])
    if not 5 <= duration <= 600:
        raise ValueError('Replay duration must be 5–600 seconds')
    if not .25 <= args.capture_rate <= 1:
        raise ValueError('Capture rate must be 0.25–1')
    if not args.audio.is_file():
        raise ValueError('Narration file is missing')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(__file__).parent / 'assets/workflow_replay.html', bundle / 'index.html')
    server = socketserver.TCPServer(('127.0.0.1', 0), functools.partial(QuietHandler, directory=str(bundle)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{server.server_address[1]}/index.html'
    with tempfile.TemporaryDirectory(prefix='workflow-record-', dir=args.workdir) as temp:
        work = Path(temp)
        xvfb = capture = browser = None
        try:
            display = next(f':{n}' for n in range(1810, 1900) if not Path(f'/tmp/.X{n}-lock').exists())
            xvfb = subprocess.Popen(['Xvfb', display, '-screen', '0', '1960x1280x24', '-nolisten', 'tcp'],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(.5)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch_persistent_context(str(work / 'browser'),
                    executable_path=args.chrome, headless=False, no_viewport=True, locale='zh-CN',
                    env={**os.environ, 'DISPLAY': display},
                    args=['--no-sandbox', '--disable-dev-shm-usage', '--hide-scrollbars',
                          '--disable-translate', '--disable-features=Translate,TranslateUI', '--lang=zh-CN',
                          '--window-position=0,0', '--window-size=1921,1133',
                          '--autoplay-policy=no-user-gesture-required', '--force-device-scale-factor=1'])
                page = browser.pages[0]
                page.goto(url, wait_until='networkidle')
                page.wait_for_function('window.replayReady === true')
                # Xvfb has no window manager. Size the actual browser client
                # area, rather than assuming command-line outer dimensions.
                cdp = browser.new_cdp_session(page)
                window_id = cdp.send('Browser.getWindowForTarget')['windowId']
                for _ in range(3):
                    size = page.evaluate('({w:innerWidth,h:innerHeight,ow:outerWidth,oh:outerHeight})')
                    if size['w'] == 1920 and size['h'] == 1080:
                        break
                    cdp.send('Browser.setWindowBounds', {'windowId': window_id, 'bounds': {
                        'left': 0, 'top': 0, 'width': size['ow'] + 1920-size['w'],
                        'height': size['oh'] + 1080-size['h'], 'windowState': 'normal'}})
                    page.wait_for_timeout(150)
                viewport = page.evaluate('({width:innerWidth,height:innerHeight})')
                print('Viewport', viewport, flush=True)
                if viewport != {'width': 1920, 'height': 1080}:
                    raise RuntimeError('Recording viewport must cover the full 1080P desktop')
                page.keyboard.press('Escape')
                if args.samples:
                    for at in [0.3, 2.5, 6, 14, 25, 39, 51, 65, 78, 88, 100, 113, 125, 140]:
                        page.evaluate('(t) => window.seekReplay(t)', min(at, duration-.1))
                        page.screenshot(path=str(args.workdir / f'replay-{at:05.1f}.png'))
                    print('Replay samples saved', flush=True)
                    return
                if args.frame_exact:
                    # Save deterministic frames so a memory-pressure pause can
                    # resume without recording the same segment from scratch.
                    fingerprint = hashlib.sha256(b'workflow-frames-v1')
                    for path in [bundle / 'manifest.json', bundle / 'index.html',
                                 *[bundle / name for name in sorted(set(manifest['images'].values()))]]:
                        fingerprint.update(path.read_bytes())
                    frame_dir = args.workdir / 'exact-frame-cache' / fingerprint.hexdigest()[:20]
                    frame_dir.mkdir(parents=True, exist_ok=True)
                    for frame in range(math.ceil(duration * 30)):
                        target = frame_dir / f'{frame:06d}.jpg'
                        if not target.is_file():
                            page.evaluate('(t) => window.seekReplay(t)',
                                          min((frame + .25) / 30, duration - .001))
                            temporary = target.with_suffix('.tmp')
                            temporary.write_bytes(page.screenshot(type='jpeg', quality=95))
                            temporary.replace(target)
                        if frame % 90 == 0:
                            ensure_memory_available()
                            print(f'Rendering timeline {frame / 30:.0f}/{duration:.0f}s', flush=True)
                    ensure_memory_available()
                    candidate = work / 'exact-frames.mp4'
                    with (args.workdir / 'final-encode.log').open('w') as log:
                        subprocess.run(['ffmpeg', '-hide_banner', '-v', 'warning',
                            '-framerate', '30', '-i', str(frame_dir / '%06d.jpg'),
                            '-i', str(args.audio), '-map', '0:v:0', '-map', '1:a:0',
                            '-t', str(duration), '-r', '30', '-c:v', 'libx264', '-preset', 'fast',
                            '-crf', '18', '-threads', '4', '-pix_fmt', 'yuv420p',
                            '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', '-y', str(candidate)],
                            check=True, timeout=300, stderr=log)
                    candidate.replace(args.output)
                    shutil.rmtree(frame_dir)
                    print(json.dumps({'output': str(args.output), 'duration': duration,
                                      'frame_exact': True, 'published': False}), flush=True)
                    return
                page.evaluate('window.seekReplay(0)')
                raw = work / 'screen-capture.mp4'
                with (args.workdir / 'screen-record.log').open('w') as log:
                    capture = subprocess.Popen(['ffmpeg', '-hide_banner', '-loglevel', 'warning',
                        '-f', 'x11grab', '-framerate', '30', '-draw_mouse', '0',
                        '-video_size', '1960x1280', '-i', display,
                        '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-threads', '4',
                        '-pix_fmt', 'yuv420p', '-y', str(raw)], stdin=subprocess.PIPE, stderr=log)
                    time.sleep(.7)
                    page.evaluate('(rate) => window.startReplay(rate)', args.capture_rate)
                    started = time.monotonic()
                    next_report = 0
                    while time.monotonic() - started < duration / args.capture_rate + .3:
                        elapsed = time.monotonic() - started
                        if capture.poll() is not None:
                            raise RuntimeError('Screen recorder stopped unexpectedly')
                        if elapsed >= next_report:
                            ensure_memory_available()
                            print(f'Recording timeline {elapsed*args.capture_rate:.0f}/{duration:.0f}s', flush=True)
                            next_report += 20
                        time.sleep(.2)
                    capture.communicate(b'q\n', timeout=30)
                    if capture.returncode:
                        raise RuntimeError('Screen recording failed')
                    capture = None
                # Locate the recording start by a marker outside the interface;
                # remove the marker from the exported picture.
                cap = cv2.VideoCapture(str(raw)); start_frame = None
                origin_x = origin_y = None
                for frame in range(150):
                    ok, pixels = cap.read()
                    if not ok:
                        break
                    corner = pixels[:220, :130]
                    mask = ((corner[:, :, 1] > 190) & (corner[:, :, 0] < 70)
                            & (corner[:, :, 2] < 70)).astype('uint8')
                    count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
                    markers = [row for row in stats[1:] if row[4] >= 30 and 5 <= row[2] <= 10 and 5 <= row[3] <= 10]
                    if markers:
                        start_frame = frame
                        origin_x, origin_y = map(int, markers[0][:2])
                        break
                cap.release()
                if start_frame is None:
                    raise RuntimeError('No synchronized start marker found')
                if origin_x + 1920 > 1960 or origin_y + 1080 > 1280:
                    raise RuntimeError('Browser client area extends outside the recorded desktop')
                with (args.workdir / 'final-encode.log').open('w') as log:
                    subprocess.run(['ffmpeg', '-hide_banner', '-v', 'warning',
                        '-i', str(raw), '-i', str(args.audio), '-filter_complex',
                        f'[0:v]trim=start_frame={start_frame},setpts=(PTS-STARTPTS)*{args.capture_rate},crop=1920:1080:{origin_x}:{origin_y},drawbox=x=0:y=0:w=9:h=9:color=0x070a12:t=fill[v]',
                        '-map', '[v]', '-map', '1:a', '-t', str(duration), '-r', '30',
                        '-c:v', 'libx264', '-preset', 'fast', '-crf', '18', '-threads', '4',
                        '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k',
                        '-movflags', '+faststart', '-y', str(args.output)], check=True, stderr=log)
                print(json.dumps({'output': str(args.output), 'start_frame': start_frame,
                                  'client_origin': [origin_x, origin_y],
                                  'duration': duration, 'published': False}), flush=True)
        finally:
            if capture and capture.poll() is None:
                capture.terminate()
                capture.wait(timeout=15)
            if browser:
                with contextlib.suppress(Exception):
                    browser.close()
            if xvfb:
                xvfb.terminate()
                xvfb.wait(timeout=10)
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--audio', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workdir', type=Path, required=True)
    parser.add_argument('--chrome', default='/usr/bin/google-chrome')
    parser.add_argument('--capture-rate', type=float, default=.5,
                        help='Capture slower than playback for smoother CPU-rendered camera moves')
    parser.add_argument('--samples', action='store_true')
    parser.add_argument('--frame-exact', action='store_true',
                        help='Render every frame at its timeline timestamp instead of recording wall time')
    options = parser.parse_args()
    options.workdir.mkdir(parents=True, exist_ok=True)
    run(options)
