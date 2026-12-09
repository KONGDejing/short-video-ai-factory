import pytest
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient

from services.media_static import SeekableStaticFiles


@pytest.fixture
def client(tmp_path):
    public = tmp_path / 'public'
    public.mkdir()
    (public / 'clip.mp4').write_bytes(b'0123456789')
    (public / 'empty.mp4').touch()
    private = tmp_path / 'private.txt'
    private.write_text('private fixture')
    (public / 'escape.txt').symlink_to(private)
    app = Starlette(routes=[Mount('/storage', SeekableStaticFiles(directory=public))])
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize('value,expected,content_range', [
    ('bytes=2-5', b'2345', 'bytes 2-5/10'),
    ('bytes=6-', b'6789', 'bytes 6-9/10'),
    ('bytes=-3', b'789', 'bytes 7-9/10'),
    ('bytes=8-100', b'89', 'bytes 8-9/10'),
    ('bytes=-100', b'0123456789', 'bytes 0-9/10'),
])
def test_browser_byte_ranges(client, value, expected, content_range):
    response = client.get('/storage/clip.mp4', headers={'Range': value})
    assert response.status_code == 206
    assert response.content == expected
    assert response.headers['content-range'] == content_range
    assert int(response.headers['content-length']) == len(expected)
    assert response.headers['content-type'] == 'video/mp4'


@pytest.mark.parametrize('value', ['bytes=10-', 'bytes=-0'])
def test_unsatisfiable_range(client, value):
    response = client.get('/storage/clip.mp4', headers={'Range': value})
    assert response.status_code == 416
    assert response.headers['content-range'] == 'bytes */10'
    assert not response.content


def test_empty_file_range(client):
    response = client.get('/storage/empty.mp4', headers={'Range': 'bytes=0-'})
    assert response.status_code == 416
    assert response.headers['content-range'] == 'bytes */0'


@pytest.mark.parametrize('value', ['bytes=foo', 'bytes=-', 'bytes=8-2', 'bytes=0-1,4-5', 'bytes=' + '9' * 200 + '-'])
def test_unsupported_ranges_fall_back_to_complete_response(client, value):
    response = client.get('/storage/clip.mp4', headers={'Range': value})
    assert response.status_code == 200
    assert response.content == b'0123456789'


def test_regular_head_cache_and_if_range(client):
    response = client.get('/storage/clip.mp4')
    assert response.content == b'0123456789'
    assert response.headers['accept-ranges'] == 'bytes'
    etag = response.headers['etag']
    head = client.head('/storage/clip.mp4', headers={'Range': 'bytes=2-5'})
    assert head.status_code == 200 and not head.content
    assert head.headers['content-length'] == '10'
    assert client.get('/storage/clip.mp4', headers={'If-None-Match': etag, 'Range': 'bytes=2-5'}).status_code == 304
    for validator in (etag, response.headers['last-modified']):
        assert client.get('/storage/clip.mp4', headers={'If-Range': validator, 'Range': 'bytes=2-5'}).content == b'2345'
    for validator in ('"old-version"', 'W/' + etag):
        assert client.get('/storage/clip.mp4', headers={'If-Range': validator, 'Range': 'bytes=2-5'}).status_code == 200


@pytest.mark.parametrize('path', ['/storage/escape.txt', '/storage/%2e%2e/private.txt', '/storage/missing.mp4'])
def test_range_does_not_bypass_file_boundary(client, path):
    assert client.get(path, headers={'Range': 'bytes=0-3'}).status_code == 404
