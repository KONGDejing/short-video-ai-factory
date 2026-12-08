"""Decoded-frame and caption regressions for mixed portrait/landscape edits."""
from copy import deepcopy
import json
import subprocess

import numpy as np
import pytest

from services import factory_montage as montage


def asset(width=1080, height=1920, kind='official_video'):
    return {'id': 'real', 'kind': kind, 'credit': '画面来源：原作者',
            'source_resolution': {'width': width, 'height': height, 'passed': True}}


def shot(start=0, end=2, asset_id='real'):
    return {'scene_index': 0, 'timeline_start': start, 'timeline_end': end,
            'kind': 'official_video', 'asset_id': asset_id, 'heading': '真实画面',
            'display_label': '原始来源', 'focus_region': None, 'layout': 'full_frame'}


def test_only_decoded_portrait_without_roi_uses_new_layout():
    portrait, scene = asset(), shot()
    assert montage._uses_portrait_layout(portrait, scene, 'science_editorial_safe_v3')
    assert not montage._uses_portrait_layout(asset(1920, 1080), scene, 'science_editorial_safe_v3')
    assert not montage._uses_portrait_layout(asset(1080, 1080), scene, 'science_editorial_safe_v3')
    assert not montage._uses_portrait_layout(asset(kind='paper_page'), scene, 'science_editorial_safe_v3')
    assert not montage._uses_portrait_layout(portrait, {**scene, 'focus_region': {'rect': [0, 0, 1, 1]}}, 'science_editorial_safe_v3')
    for style in ('legacy', 'science_editorial_focus_safe_v3', 'cyberpunk_news'):
        assert not montage._uses_portrait_layout(portrait, scene, style)
    assert not montage._uses_portrait_layout({'kind': 'official_video', 'width': 1080, 'height': 1920}, scene, 'science_editorial_safe_v3')
    original = deepcopy(scene)
    updated = montage._apply_portrait_layout([scene], {'real': portrait}, 'science_editorial_safe_v3')[0]
    assert scene == original
    assert updated['complete_source_frame_preserved']
    assert updated['presentation_layout']['video_box'] == [28, 20, 1024, 1580]
    assert updated['presentation_layout']['version'] == montage.PORTRAIT_LAYOUT_VERSION


@pytest.mark.parametrize('width,height,expected', [
    (1080, 1920, (96, 20, 889, 1580)),
    (1920, 1080, (28, 532, 1024, 576)),
])
def test_actual_frame_keeps_all_corners_and_landscape_geometry(tmp_path, width, height, expected):
    source, target = tmp_path/'source.mp4', tmp_path/'shot.mp4'
    video = (f'color=c=0x303080:s={width}x{height}:r=30:d=0.2,'
             'drawbox=x=0:y=0:w=96:h=96:color=red:t=fill,'
             'drawbox=x=iw-96:y=0:w=96:h=96:color=green:t=fill,'
             'drawbox=x=0:y=ih-96:w=96:h=96:color=blue:t=fill,'
             'drawbox=x=iw-96:y=ih-96:w=96:h=96:color=white:t=fill')
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', video,
                    '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '15', '-threads', '1', str(source)], check=True)
    # Incorrect caller metadata must not choose a layout over the real probe.
    fake = {**asset(height, width), 'path': str(source), 'width': height, 'height': width}
    montage._render_shot(fake, {'source_start': 0, 'duration': .2, 'presentation_style': 'science_editorial_safe_v3'}, target)
    pixels = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(target), '-frames:v', '1',
                                      '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-threads', '1', '-'])
    frame = np.frombuffer(pixels, dtype=np.uint8).reshape((1920, 1080, 3))
    y, x = np.where(frame.max(axis=2) > 80)
    left, top, w, h = expected
    assert abs(x.min() - left) <= 2 and abs(y.min() - top) <= 2
    assert abs((x.max() - x.min() + 1) - w) <= 2
    assert abs((y.max() - y.min() + 1) - h) <= 2
    inset = int(min(w/width, h/height) * 45)
    tl, tr = frame[top+inset, left+inset], frame[top+inset, left+w-inset-1]
    bl, br = frame[top+h-inset-1, left+inset], frame[top+h-inset-1, left+w-inset-1]
    assert tl[0] > 180 and tl[1] < 40
    assert tr[1] > 80 and tr[0] < 40
    assert bl[2] > 180 and bl[0] < 40
    assert br.min() > 180


def test_caption_moves_at_the_exact_picture_cut_without_rewording(tmp_path):
    text = '原始字幕和台标都要完整保留。'
    cue = {'start': 0, 'end': 6, 'text': montage._compact(text)}
    plan = [shot(0, 2, 'wide'), shot(2, 4, 'portrait'), shot(4, 6, 'wide')]
    sources = {'wide': asset(1920, 1080), 'portrait': asset()}
    path = tmp_path/'captions.ass'
    result = montage._montage_subtitles([cue], plan, sources,
        {'script': text, 'scenes': [{'narration_exact': text}], 'presentation_style': 'science_editorial_safe_v3'}, path)
    content = path.read_text()
    events = [line.split(',', 9) for line in content.splitlines() if line.startswith('Dialogue: 1,')]
    assert [(e[1], e[2], e[3]) for e in events] == [
        ('0:00:00.00', '0:00:02.00', 'Narration'),
        ('0:00:02.00', '0:00:04.00', 'NarrationPortrait'),
        ('0:00:04.00', '0:00:06.00', 'Narration')]
    displayed = montage.read_subtitle_cues(path)
    assert all(montage._compact(c['text']) == montage._compact(text) for c in displayed)
    assert r'\pos(480,1080)' in events[1][-1]
    assert r'\pos(480,1080)' not in events[0][-1]
    assert r'\pos(54,1640)' in content and r'\pos(54,1678)' in content
    assert result['subtitle_quality']['subtitle_rendered_event_count'] == 3
    assert result['subtitle_quality']['caption_safe_area']['bottom'] == 1380


def test_decoded_portrait_caption_and_credits_leave_logo_and_app_zones_clear(tmp_path):
    text = '完整保留原画面和台标，让字幕避开底部文案。'
    scene = shot(); path = tmp_path/'captions.ass'
    montage._montage_subtitles([{'start': 0, 'end': 2, 'text': montage._compact(text)}],
        [scene], {'real': asset()}, {'script': text, 'scenes': [{'narration_exact': text}],
                                    'presentation_style': 'science_editorial_safe_v3'}, path)
    pixels = subprocess.check_output(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=black:s=1080x1920:d=2',
        '-vf', f'ass={path}', '-ss', '0.5', '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-threads', '1', '-'])
    frame = np.frombuffer(pixels, dtype=np.uint8).reshape((1920, 1080, 3))
    # No generated header/credit may cover the native top-of-frame logo.
    assert frame[:700].max() == 0
    y, x = np.where(frame[:1600].min(axis=2) > 180)
    assert len(y) > 1000 and y.max() < 1100
    assert x.min() >= 70 and x.max() < 900
    assert frame[1600:1780].max() > 180  # Credits are outside the entire picture.
    assert frame[1100:1600].max() == 0  # Room for original burned-in captions.


def test_layout_version_invalidates_cached_media_and_records_edl_layout(tmp_path, monkeypatch):
    prepared = [{**asset(), 'id': key, 'sha256': key, 'path': str(tmp_path/f'{key}.mp4')}
                for key in ('a', 'b', 'c')]
    plan = [{**shot(i*4, (i+1)*4, a['id']), 'shot_index': i, 'duration': 4,
             'source_start': 0, 'source_end': 4, 'source_sha256': a['sha256']}
            for i, a in enumerate(prepared)]
    monkeypatch.setattr(montage, '_wait_for_render_memory', lambda: None)
    monkeypatch.setattr(montage, '_duration', lambda path: 12)
    monkeypatch.setattr(montage, 'validate_assets', lambda rows: prepared)
    monkeypatch.setattr(montage, 'read_subtitle_cues', lambda path: [])
    monkeypatch.setattr(montage, 'validate_editor_cut_plan', lambda *args: deepcopy(plan))
    monkeypatch.setattr(montage, '_sha256', lambda path: 'unchanged-input')
    monkeypatch.setattr(montage, 'validate_publication_media', lambda media: None)
    monkeypatch.setattr(montage, 'inspect_media', lambda path: {})
    original_hash, fingerprint_inputs = montage.hashlib.sha256, []
    def capture(data):
        fingerprint_inputs.append(json.loads(data))
        return original_hash(data)
    monkeypatch.setattr(montage.hashlib, 'sha256', capture)
    destination = tmp_path/'revision'; destination.mkdir()
    manifest = destination/'media.json'; manifest.write_text('{"fingerprint":"old-layout"}')
    content = {'presentation_style': 'science_editorial_safe_v3'}
    def render():
        return montage.render_tech_montage('revision', content, tmp_path/'audio', tmp_path/'voice.ass', [], tmp_path, shot_plan=plan)
    with pytest.raises(ValueError, match='另一版混剪'):
        render()
    data = fingerprint_inputs[-1]
    assert data['portrait_layout_version'] == montage.PORTRAIT_LAYOUT_VERSION
    assert all(s['layout'] == 'portrait_full_frame_safe' for s in data['exact_cut_plan'])
    fingerprint = original_hash(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    preview = tmp_path/'existing-preview.webm'; preview.write_bytes(b'')
    manifest.write_text(json.dumps({'fingerprint': fingerprint, 'quality': {}, 'video_path': 'cached.mp4',
                                   'webm_path': str(preview), 'cache_marker': True}))
    assert render()['cache_marker'] is True
    monkeypatch.setattr(montage, 'PORTRAIT_LAYOUT_VERSION', montage.PORTRAIT_LAYOUT_VERSION + 1)
    with pytest.raises(ValueError, match='另一版混剪'):
        render()
