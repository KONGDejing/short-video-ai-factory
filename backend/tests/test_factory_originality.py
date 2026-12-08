import json

import pytest

from services.factory_originality import require_independent_news_edit


def media(tmp_path, shots, renderer='official_news_commentary_excerpt'):
    path = tmp_path / 'edit-decision-list.json'
    path.write_text(json.dumps(shots))
    return {'edl_path': str(path), 'renderer_kind': renderer}


def shot(digest, url=None, **extra):
    return {'kind': 'official_video', 'source_sha256': digest, 'source_url': url, **extra}


@pytest.mark.parametrize('renderer', ['official_news_commentary_excerpt', 'tech_montage', 'another_renderer'])
def test_many_cuts_from_one_borrowed_video_still_block(tmp_path, renderer):
    shots = [shot('a' * 64, 'https://www.douyin.com/video/123', asset_id=f'part{i}') for i in range(13)]
    with pytest.raises(ValueError, match='同一条第三方原片'):
        require_independent_news_edit(media(tmp_path, shots, renderer))


def test_transcodes_and_origin_tracking_parameters_are_one_source(tmp_path):
    shots = [shot('a' * 64, 'https://example.com/video/123?token=one'),
             shot('b' * 64, 'https://example.com/video/123?token=two#player'),
             shot('b' * 64, 'https://example.com/mirror/123')]
    with pytest.raises(ValueError, match='同一条第三方原片'):
        require_independent_news_edit(media(tmp_path, shots))


def test_distinct_content_ids_are_not_merged_or_certified_original(tmp_path):
    value = media(tmp_path, [shot('a' * 64, 'https://www.youtube.com/watch?v=first'),
                            shot('b' * 64, 'https://www.youtube.com/watch?v=second')])
    assert require_independent_news_edit(value) is None
    assert 'originality_approved' not in value


def test_paper_pages_keep_their_existing_original_evidence_checks(tmp_path):
    require_independent_news_edit(media(tmp_path, [{'kind': 'paper_page', 'paper_page': n} for n in [1, 2, 3]]))


def test_news_excerpt_cannot_drop_its_edl():
    with pytest.raises(ValueError, match='缺少分镜来源'):
        require_independent_news_edit({'renderer_kind': 'official_news_audio_excerpt'})


def test_asset_names_do_not_replace_source_provenance(tmp_path):
    with pytest.raises(ValueError, match='可核对的来源身份'):
        require_independent_news_edit(media(tmp_path, [{'kind': 'official_video', 'asset_id': 'renamed-file'}]))
