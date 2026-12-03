from pathlib import Path
from unittest.mock import Mock

import pytest

from services import factory_montage as montage
from services.factory_footage_quality import require_pixel_fit, require_source_resolution


def probe(width, height):
    return {'streams': [{'codec_type': 'video', 'width': width, 'height': height}],
            'format': {'duration': '12'}}


@pytest.mark.parametrize('width,height', [(852, 480), (1280, 720), (720, 1280), (0, 0)])
def test_low_resolution_sources_fail_even_with_a_full_hd_output(width, height):
    with pytest.raises(ValueError, match='原片清晰度不足'):
        require_source_resolution(probe(width, height))


@pytest.mark.parametrize('width,height', [(1920, 1080), (1080, 1920), (3840, 2160)])
def test_landscape_portrait_and_4k_sources_record_actual_pixels(width, height):
    quality = require_source_resolution(probe(width, height))
    assert (quality['width'], quality['height']) == (width, height)
    assert 'not_proof_of_native_capture' in quality['scope']


def test_4k_source_can_be_cropped_but_1080p_crop_cannot_be_enlarged():
    region = {'rect': [0, 0, .5, .5]}
    with pytest.raises(ValueError, match='放大'):
        require_pixel_fit({'width': 1920, 'height': 1080}, region, 1024, 1000)
    require_pixel_fit({'width': 3840, 'height': 2160}, region, 1024, 1000)
    require_pixel_fit({'width': 1920, 'height': 1080}, None, 1024, 1000)


@pytest.mark.parametrize('rect', [[0, 0, 0, 1], [0, 0, float('nan'), 1], [.9, 0, .5, 1]])
def test_invalid_crops_do_not_bypass_pixel_checks(rect):
    with pytest.raises(ValueError, match='裁切'):
        require_pixel_fit({'width': 1920, 'height': 1080}, {'rect': rect}, 1024, 1000)


def test_direct_event_renderer_reprobes_source_instead_of_trusting_claimed_dimensions(monkeypatch):
    monkeypatch.setattr(montage, '_probe', lambda _: probe(852, 480))
    encode = Mock()
    monkeypatch.setattr(montage, '_run', encode)
    asset = {'id': 'official', 'kind': 'official_video', 'path': 'source.mp4',
             'width': 3840, 'height': 2160, 'source_resolution': {'passed': True}}
    with pytest.raises(ValueError, match='852×480'):
        montage._render_shot(asset, {}, Path('output.mp4'))
    encode.assert_not_called()


def test_montage_checks_originals_before_allocating_shots(tmp_path, monkeypatch):
    source = tmp_path / 'source.mp4'
    source.write_bytes(b'original')
    monkeypatch.setattr(montage, '_probe', lambda _: probe(1280, 720))
    asset = {'id': 'official', 'kind': 'official_video', 'path': str(source),
             'source_url': 'https://example.com/original', 'width': 1920, 'height': 1080}
    with pytest.raises(ValueError, match='1280×720'):
        montage.validate_assets([asset])


def test_paper_page_renderer_keeps_its_separate_evidence_validation(monkeypatch):
    render = Mock()
    monkeypatch.setattr(montage, '_render_paper_shot', render)
    monkeypatch.setattr(montage, '_probe', Mock(side_effect=AssertionError('not a video')))
    montage._render_shot({'kind': 'paper_page'}, {}, Path('paper.mp4'))
    render.assert_called_once()
