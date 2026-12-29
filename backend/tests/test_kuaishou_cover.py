"""An uploaded cover is not necessarily the cover selected in the editor."""
import hashlib
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from services.creator_adapters.kuaishou import Adapter, BrowserTimeout


URL = 'https://cp.kuaishou.com/rest/cp/works/v2/video/pc/upload/cover/upload'


def response(url=URL, result=1, key='private-fixture-key', method='POST'):
    return SimpleNamespace(url=url, status=200, request=SimpleNamespace(method=method),
                           json=lambda: {'result': result, 'data': {'coverKey': key}})


@pytest.mark.parametrize('reply', [
    response(url=URL.replace('.com/', '.com.invalid/')),
    response(result=True), response(result=8), response(key=''), response(method='GET'),
])
def test_unverified_cover_response_cannot_unlock_editor(reply):
    client = object.__new__(Adapter)
    client._cover_upload_received = False
    client._observe_cover_upload(reply)
    assert client._cover_upload_received is False


def test_applied_cover_is_bound_to_file_item_and_current_loaded_preview(tmp_path):
    client = object.__new__(Adapter)
    path = tmp_path / 'cover.png'
    path.write_bytes(b'approved cover')
    payload = {'item_id': 'a', 'cover_path': str(path)}
    preview = Mock()
    preview.get_attribute.return_value = 'loaded-preview'
    preview.evaluate.return_value = True
    client._cover_preview = Mock(return_value=preview)
    client._cover_pixels_digest = Mock(return_value='1080x1920:' + 'a' * 64)
    client._verified_cover = {
        'status': 'applied', 'item_id': 'a',
        'file_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        'preview_sha256': hashlib.sha256(b'loaded-preview').hexdigest(),
        'pixels_sha256': '1080x1920:' + 'a' * 64,
    }
    client.require_cover(payload)
    with pytest.raises(ValueError, match='本条作品'):
        client.require_cover({**payload, 'item_id': 'other'})
    # A new blob URL for identical pixels is normal and must remain valid.
    preview.get_attribute.return_value = 'blob:new-temporary-address'
    client.require_cover(payload)
    client._cover_pixels_digest.return_value = '1080x1920:' + 'b' * 64
    with pytest.raises(ValueError, match='预览已变化'):
        client.require_cover(payload)
    client._cover_pixels_digest.return_value = '1080x1920:' + 'a' * 64
    path.write_bytes(b'changed cover')
    with pytest.raises(ValueError, match='本条作品'):
        client.require_cover(payload)


def test_retry_lost_open_click_before_selecting_cover():
    client = object.__new__(Adapter)
    client.page = Mock()
    tab = client.page.get_by_text.return_value
    tab.is_visible.return_value = False
    tab.wait_for.side_effect = [BrowserTimeout('editor re-render'), None]
    client.page.locator.return_value.count.return_value = 0
    assert client._open_cover_editor() is tab
    assert client.page.locator.return_value.first.click.call_count == 2
    tab.click.assert_not_called()


def test_unknown_modal_blocks_cover_selection_without_clicking_through():
    client = object.__new__(Adapter)
    client.page = Mock()
    tab = client.page.get_by_text.return_value
    tab.is_visible.return_value = False
    tab.wait_for.side_effect = BrowserTimeout('no upload tab')
    client.page.locator.return_value.count.return_value = 1
    with pytest.raises(BrowserTimeout):
        client._open_cover_editor()
    assert tab.wait_for.call_count == 3
    client.page.locator.return_value.first.click.assert_not_called()
    tab.click.assert_not_called()


@pytest.mark.parametrize('value', [None, True, '', 'blob:temporary'])
def test_unreadable_pixels_never_become_cover_evidence(value):
    preview = Mock()
    preview.evaluate.return_value = value
    with pytest.raises(ValueError, match='图像尚未加载'):
        Adapter._cover_pixels_digest(preview)


@pytest.mark.parametrize('matches,accepted', [(False, True), (True, False), (True, True)])
def test_visible_upload_tab_confirm_and_expected_image_are_required(tmp_path, matches, accepted):
    client = object.__new__(Adapter)
    client.page = Mock()
    client.visible = Mock(return_value=None)
    preview = Mock()
    preview.get_attribute.return_value = 'blob:changed-but-possibly-wrong-frame'
    client._cover_preview = Mock(return_value=preview)
    client._matches_cover = Mock(return_value=matches)
    client._cover_pixels_digest = Mock(return_value='960x1280:' + 'a' * 64)
    path = tmp_path / 'cover.png'
    path.write_bytes(b'cover fixture')
    chooser = Mock()
    client.page.expect_file_chooser.return_value = Mock(
        __enter__=Mock(return_value=chooser), __exit__=Mock(return_value=False))
    chooser.value.set_files.side_effect = lambda _: client._observe_cover_upload(response()) if accepted else None
    with patch('services.creator_adapters.kuaishou.time.monotonic', side_effect=[0, 1, 41]):
        if matches and accepted:
            assert client.set_cover({'item_id': 'a', 'cover_path': str(path)})['status'] == 'applied'
        else:
            with pytest.raises(ValueError, match='定稿标题海报'):
                client.set_cover({'item_id': 'a', 'cover_path': str(path)})
            assert client._verified_cover is None
    client.page.get_by_text.assert_any_call('上传封面', exact=True)
    client.page.get_by_text.assert_any_call('原始比例', exact=True)
    client.page.get_by_role.assert_any_call('button', name='确认', exact=True)
    client.page.get_by_text.return_value.wait_for.assert_called_once_with(state='hidden', timeout=180000)
    chooser.value.set_files.assert_called_once_with(str(path))
    client.page.remove_listener.assert_called_once_with('response', client._observe_cover_upload)


def test_expected_image_comparison_rejects_unreadable_canvas(tmp_path):
    from PIL import Image
    path = tmp_path / 'cover.png'
    Image.new('RGB', (90, 120), 'red').save(path)
    preview = Mock()
    preview.evaluate.side_effect = RuntimeError('canvas blocked')
    assert Adapter._matches_cover(preview, path) is False


@pytest.mark.parametrize('temporary', ['temporary', '1080x1920:' + 'b' * 64])
def test_matching_first_frame_cannot_replace_the_final_cover_preview(tmp_path, temporary):
    client = object.__new__(Adapter)
    client.page = Mock()
    client.visible = Mock(return_value=None)
    original, final = Mock(), Mock()
    original.get_attribute.return_value = 'temporary'
    final.get_attribute.return_value = 'settled'
    client._cover_preview = Mock(side_effect=[original, final, final, final])
    client._matches_cover = Mock(return_value=True)
    client._cover_pixels_digest = lambda p: temporary if p is original else 'approved'
    path = tmp_path / 'cover.png'
    path.write_bytes(b'cover fixture')
    chooser = Mock()
    client.page.expect_file_chooser.return_value = Mock(
        __enter__=Mock(return_value=chooser), __exit__=Mock(return_value=False))
    chooser.value.set_files.side_effect = lambda _: client._observe_cover_upload(response())
    result = client.set_cover({'item_id': 'a', 'cover_path': str(path)})
    assert result['pixels_sha256'] == 'approved'
    if temporary.startswith('1080x1920:'):
        client.page.wait_for_timeout.assert_any_call(9000)
    assert result['preview_sha256'] == hashlib.sha256(b'settled').hexdigest()
    chooser.value.set_files.assert_called_once_with(str(path))


def test_cover_comparison_resamples_both_intrinsic_images_consistently(tmp_path):
    import base64
    import io
    from PIL import Image, ImageDraw

    def observed(image):
        stream = io.BytesIO()
        image.save(stream, format='PNG')
        return base64.b64encode(stream.getvalue()).decode()

    path = tmp_path / 'high-detail.png'
    original = Image.new('RGB', (1086, 1448), 'navy')
    draw = ImageDraw.Draw(original)
    for x in range(0, original.width, 9):
        draw.line((x, 0, x, original.height), fill='white', width=3)
    draw.rectangle((100, 160, 990, 420), fill='yellow')
    original.save(path)
    preview = Mock()
    rendered = original.resize((960, 1280), Image.Resampling.LANCZOS)
    preview.evaluate.return_value = observed(rendered)
    assert Adapter._matches_cover(preview, path)
    preview.evaluate.return_value = observed(rendered.crop((0, 0, 720, 1280)))
    assert not Adapter._matches_cover(preview, path)
    ImageDraw.Draw(rendered).rectangle((85, 140, 880, 380), fill='navy')
    preview.evaluate.return_value = observed(rendered)
    assert not Adapter._matches_cover(preview, path)
    preview.evaluate.return_value = 'invalid data'
    assert not Adapter._matches_cover(preview, path)
