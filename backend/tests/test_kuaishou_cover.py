"""An uploaded cover is not necessarily the cover selected in the editor."""
import hashlib
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from services.creator_adapters.kuaishou import Adapter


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


@pytest.mark.parametrize('new_src,loaded,accepted', [
    ('old-cover', True, True), ('new-cover', False, True), ('new-cover', True, False),
])
def test_upload_receipt_without_applied_loaded_preview_stops_publication(tmp_path, new_src, loaded, accepted):
    client = object.__new__(Adapter)
    client.page = Mock()
    client.visible = Mock(return_value=None)
    old = Mock()
    old.get_attribute.return_value = 'old-cover'
    new = Mock()
    new.get_attribute.return_value = new_src
    new.evaluate.return_value = loaded
    client._cover_preview = Mock(side_effect=[old, new])
    path = tmp_path / 'cover.png'
    path.write_bytes(b'cover fixture')
    client.page.locator.return_value.set_input_files.side_effect = (
        lambda _: client._observe_cover_upload(response()) if accepted else None)
    with patch('services.creator_adapters.kuaishou.time.monotonic', side_effect=[0, 1, 41]):
        with pytest.raises(ValueError, match='应用成功'):
            client.set_cover({'item_id': 'a', 'cover_path': str(path)})
    assert client._verified_cover is None
    client.page.remove_listener.assert_called_once_with('response', client._observe_cover_upload)


def test_applied_cover_is_bound_to_file_item_and_current_loaded_preview(tmp_path):
    client = object.__new__(Adapter)
    path = tmp_path / 'cover.png'
    path.write_bytes(b'approved cover')
    payload = {'item_id': 'a', 'cover_path': str(path)}
    preview = Mock()
    preview.get_attribute.return_value = 'loaded-preview'
    preview.evaluate.return_value = True
    client._cover_preview = Mock(return_value=preview)
    client._verified_cover = {
        'status': 'applied', 'item_id': 'a',
        'file_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        'preview_sha256': hashlib.sha256(b'loaded-preview').hexdigest(),
    }
    client.require_cover(payload)
    with pytest.raises(ValueError, match='本条作品'):
        client.require_cover({**payload, 'item_id': 'other'})
    preview.get_attribute.return_value = 'old-first-frame'
    with pytest.raises(ValueError, match='预览已变化'):
        client.require_cover(payload)
    preview.get_attribute.return_value = 'loaded-preview'
    path.write_bytes(b'changed cover')
    with pytest.raises(ValueError, match='本条作品'):
        client.require_cover(payload)
