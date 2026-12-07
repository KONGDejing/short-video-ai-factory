import shutil
import subprocess

import pytest

from services.factory_continuity import check_chapter_continuity, require_chapter_continuity


pytestmark = pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),
                                reason='requires real ffmpeg decoding')


def render(tmp_path, video, audio):
    path = tmp_path / 'sample.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-threads', '1',
                    '-f', 'lavfi', '-i', video, '-f', 'lavfi', '-i', audio,
                    '-t', '2', '-c:v', 'libx264', '-threads', '1', '-pix_fmt', 'yuv420p',
                    '-c:a', 'aac', str(path)], check=True, capture_output=True)
    return path


def test_continuous_picture_and_sound_pass(tmp_path):
    path = render(tmp_path, 'testsrc2=s=160x284:r=30:d=2', 'sine=frequency=440:duration=2')
    report = check_chapter_continuity(path, [0, 1], 2)
    assert report['passed'] and report['decoded_frames'] == 60
    media = {'renderer_kind': 'official_news_chapter_compilation', 'video_path': str(path),
             'quality': {'chapter_continuity': report, 'title_cards_seconds': 0}}
    require_chapter_continuity(media)
    path.write_bytes(path.read_bytes() + b'changed')
    with pytest.raises(ValueError, match='成片已变化'):
        require_chapter_continuity(media)


def test_only_compilations_require_complete_continuity_evidence():
    require_chapter_continuity({'renderer_kind': 'technology_montage'})
    with pytest.raises(ValueError, match='缺少通过'):
        require_chapter_continuity({'renderer_kind': 'official_news_chapter_compilation'})


def test_brief_black_gap_between_sparse_samples_is_detected(tmp_path):
    path = render(tmp_path,
                  "color=c=white:s=160x284:r=30:d=2,drawbox=c=black:t=fill:enable='between(t,0.9,1.1)'",
                  'sine=frequency=440:duration=2')
    report = check_chapter_continuity(path, [0, 1], 2)
    assert not report['passed']
    assert any(x['start'] <= 1 <= x['end'] for x in report['black_intervals'])


def test_silent_lead_and_chapter_pause_are_rejected(tmp_path):
    path = render(tmp_path, 'testsrc2=s=160x284:r=30:d=2',
                  "sine=frequency=440:duration=2,volume=0:enable='lt(t,0.4)+between(t,0.8,1.3)'")
    report = check_chapter_continuity(path, [0, 1], 2)
    assert not report['passed']
    assert {cut for gap in report['silent_chapter_boundaries'] for cut in gap['boundaries']} == {0, 1}


def test_natural_pause_inside_source_is_reported_separately(tmp_path):
    path = render(tmp_path, 'testsrc2=s=160x284:r=30:d=2',
                  "sine=frequency=440:duration=2,volume=0:enable='between(t,0.5,0.9)'")
    report = check_chapter_continuity(path, [0, 1.5], 2)
    assert report['passed'] and report['silent_intervals']
    assert not report['silent_chapter_boundaries']
