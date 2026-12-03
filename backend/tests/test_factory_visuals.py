"""Official-video collection boundaries, without contacting public services."""
import json
import socket
from pathlib import Path

import httpx
import pytest

from services import factory_visuals as visuals


def test_library_reuses_verified_bytes_but_rejects_corruption(monkeypatch, tmp_path):
    import hashlib
    monkeypatch.setattr(visuals, "STORAGE", tmp_path)
    source = tmp_path / "source.mp4"
    source.write_bytes(b"verified video bytes")
    asset = {"id": "asset1", "path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
             "reference_source_url": "https://example.org/one", "source_title": "One", "bytes": source.stat().st_size}
    visuals._archive_asset(asset)
    visuals._archive_asset({**asset, "reference_source_url": "https://example.org/two", "source_title": "Two"})
    copy = tmp_path / "copy.mp4"
    visuals._reuse_archived("asset1", copy)
    assert copy.read_bytes() == source.read_bytes()
    assert visuals.library_summary()["source_pages"] == 2
    cached = tmp_path / "factory/asset-library/asset1.mp4"
    cached.write_bytes(b"corrupt")
    copy.unlink()
    visuals._reuse_archived("asset1", copy)
    assert not copy.exists()


def test_collector_reuses_only_exact_cited_verified_assets_offline(monkeypatch, tmp_path):
    import hashlib
    requested = []
    def offline(request):
        requested.append(str(request.url))
        return httpx.Response(503)
    sources = _collector(monkeypatch, tmp_path, offline)
    for index in range(3):
        source = tmp_path / f"clip{index}.mp4"
        source.write_bytes(f"verified independent clip {index}".encode())
        visuals._archive_asset({"id": f"clip{index}", "path": str(source),
            "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "bytes": source.stat().st_size,
            "reference_source_url": sources[0]["url"], "source_title": sources[0]["title"]})
    result = visuals.collect_visuals(sources, tmp_path / "cached-output", limit=3)
    assert result["status"] == "ready" and not requested
    assert all(a["reuse_basis"] == "exact_cited_source_and_verified_hash" for a in result["assets"])
    unrelated = [{**sources[0], "url": "https://deepmind.google/models/veo/"}]
    assert not visuals.collect_visuals(unrelated, tmp_path / "other-output", limit=3)["assets"]


def test_low_resolution_legacy_cache_cannot_claim_full_hd_from_stale_metadata(monkeypatch, tmp_path):
    import hashlib
    real_probe = visuals._probe
    sources = _collector(monkeypatch, tmp_path, lambda request: httpx.Response(503))
    source = tmp_path / 'low.mp4'
    source.write_bytes(b'480p cached video')
    visuals._archive_asset({'id': 'low', 'path': str(source), 'width': 1920, 'height': 1080,
        'sha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'bytes': source.stat().st_size,
        'reference_source_url': sources[0]['url'], 'source_title': sources[0]['title']})
    monkeypatch.setattr(visuals, '_probe', real_probe)
    monkeypatch.setattr(visuals.subprocess, 'check_output', lambda *a, **k: json.dumps({
        'streams': [{'width': 852, 'height': 480}], 'format': {'duration': '12'}}).encode())
    result = visuals.collect_visuals(sources, tmp_path / 'output', limit=3)
    assert result['status'] == 'insufficient' and not result['assets']
    assert any('852×480' in warning for warning in result['warnings'])


def test_usage_retains_exact_windows_and_repeated_record_is_idempotent(monkeypatch, tmp_path):
    import hashlib
    monkeypatch.setattr(visuals, "STORAGE", tmp_path)
    source = tmp_path / "clip.mp4"; source.write_bytes(b"test clip")
    asset = {"id": "clip", "path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
             "reference_source_url": "https://example.org/one", "source_title": "One"}
    visuals._archive_asset(asset)
    edl = tmp_path / "edit-list.json"
    edl.write_text(json.dumps([{"asset_id": "clip", "source_start": 2, "source_end": 6,
                               "narration_anchor": "具体动作", "match_reason": "与演示动作对应"}]))
    visuals.record_asset_usage("item-1", {"edl_path": str(edl)})
    visuals.record_asset_usage("item-1", {"edl_path": str(edl)})
    visuals._archive_asset(asset)
    metadata = json.loads((tmp_path / "factory/asset-library/clip.json").read_text())
    assert len(metadata["uses"]) == 1
    assert metadata["uses"][0]["windows"][0]["source_start"] == 2


def test_alternate_codecs_of_the_same_shot_are_not_counted_as_different_footage():
    parser = visuals._MediaParser('https://sumo048.github.io/CS-pi_site/')
    parser.feed('<video><source src="media/example.mp4"><source src="media/example.webm"></video>'
                '<video src="media/another.mp4"></video>')
    assert len(parser.videos) == 2


def test_linked_bedrock_demo_keeps_official_page_and_bounded_media_host():
    news = visuals._MediaParser('https://blogs.nvidia.com/blog/robot-applications/')
    news.feed('<a href="https://bedrockrobotics.com/">Original demonstration</a>'
              '<a href="https://bedrockrobotics.com.evil.example/">Not official</a>')
    assert news.links == ['https://bedrockrobotics.com/']
    page = visuals._MediaParser(news.links[0])
    page.feed('<video><source src="https://stream.mux.com/official-id/720p.mp4"></video>'
              '<video src="https://stream.mux.com.evil.example/fake.mp4"></video>')
    assert [video['url'] for video in page.videos] == ['https://stream.mux.com/official-id/720p.mp4']
    with pytest.raises(ValueError):
        visuals._url('https://stream.mux.com/arbitrary-page')


def test_author_reviewed_material_keeps_its_own_credit():
    data = visuals._metadata({'url': 'https://sumo048.github.io/CS-pi_site/media/hardware/cspi_success_0.mp4',
                              'source_title': 'CS-Pi'}, {'duration': 3.667})
    assert 'CS-Pi' in data['credit'] and 'Google' not in data['credit']
    assert 'pick_place' in data['topic_tags']


def test_reviewed_window_excludes_static_intro_and_preserves_default_start():
    diagram = {'url': 'https://sumo048.github.io/CS-pi_site/media/story/safe_vs_plausible.mp4',
               'source_title': 'CS-Pi'}
    clip = visuals._metadata(diagram, {'duration': 19.167})['clips'][0]
    assert (clip['start'], clip['end']) == (2, 4)
    shorter = visuals._metadata(diagram, {'duration': 3})['clips'][0]
    assert (shorter['start'], shorter['end']) == (2, 3)
    unchanged = visuals._metadata({
        'url': 'https://sumo048.github.io/CS-pi_site/media/hardware/cspi_success_0.mp4',
        'source_title': 'CS-Pi'}, {'duration': 3.667})['clips'][0]
    assert (unchanged['start'], unchanged['end']) == (0, 3.667)


def test_project_data_is_read_as_json_and_keeps_task_variety():
    script = 'https://ai4ce.github.io/VICTR/data/rollouts.js'
    data = {task: {method: [{'video': f'assets/rollouts/{task}/{method}/1.mp4', 'speed': 2}]
                   for method in ('victr', 'pi05')} for task in ('clean-the-plate', 'another-task')}
    document = 'window.VICTR_ROLLOUTS = ' + json.dumps(data) + '; throw new Error("must not execute");'
    results = visuals._project_videos(document, script, 'https://ai4ce.github.io/VICTR/')
    assert len(results) == 4
    assert all(v['data_source'] == script for v in results)
    assert 'another-task' in results[2]['url']
    assert visuals._project_videos(document, 'https://example.com/data.js', 'https://example.com/') == []


def test_project_data_rejects_untrusted_media_urls():
    document = 'window.SPLAT_GALLERY = ' + json.dumps({'object': [
        {'preview': 'https://127.0.0.1/private.mp4'}, {'preview': 'images/visualization/object/2/preview.mp4'}]})
    results = visuals._project_videos(document, 'https://zju3dv.github.io/SplatAnything/assets/js/gallery.js',
                                      'https://zju3dv.github.io/SplatAnything/')
    assert len(results) == 1 and results[0]['url'].startswith('https://zju3dv.github.io/SplatAnything/')


@pytest.mark.parametrize("url", [
    "http://allenai.github.io/ToyBlocks/media/a.mp4",
    "https://allenai.github.io.evil.example/ToyBlocks/media/a.mp4",
    "https://allenai.github.io/ToyBlocks/%252e%252e/private.mp4",
    "https://user:password@allenai.github.io/ToyBlocks/media/a.mp4",
    "https://127.0.0.1/ToyBlocks/media/a.mp4",
])
def test_media_urls_reject_nonofficial_and_ambiguous_paths(url):
    with pytest.raises(ValueError):
        visuals._url(url, media=True)


def test_public_host_rejects_private_dns(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
    ])
    with pytest.raises(ValueError, match="非公网"):
        visuals._public_host("https://allenai.github.io/ToyBlocks/")


def _collector(monkeypatch, tmp_path, handler):
    monkeypatch.setattr(visuals, "STORAGE", tmp_path)
    monkeypatch.setattr(visuals, "_public_host", lambda url: None)
    client_type = httpx.Client
    monkeypatch.setattr(visuals.httpx, "Client", lambda **kwargs: client_type(
        transport=httpx.MockTransport(handler), **kwargs))
    monkeypatch.setattr(visuals, "_probe", lambda *args, **kwargs: {
        "duration": 12, "width": 1920, "height": 1080, "fps": 30,
        "motion_verified": True, "motion_score": 5,
    })
    return [{"id": "source-1", "title": "Official ToyBlocks", "url": "https://huggingface.co/blog/allenai/toyblocks"}]


def test_collect_follows_explicit_project_and_preserves_complete_chain(monkeypatch, tmp_path):
    def handler(request):
        if request.url.host == "huggingface.co":
            return httpx.Response(200, text='<a href="http://allenai.github.io/ToyBlocks/">Project</a>')
        if request.url.path == "/ToyBlocks/":
            return httpx.Response(200, text=''.join(
                f'<video data-src="media/clip{i}.mp4"></video>' for i in range(3)))
        return httpx.Response(200, content=request.url.path.encode())
    sources = _collector(monkeypatch, tmp_path, handler)
    result = visuals.collect_visuals(sources, tmp_path / "output")
    assert result["status"] == "ready"
    assert len(result["assets"]) == 3
    for asset in result["assets"]:
        assert Path(asset["path"]).is_file()
        assert asset["source_chain"] == [sources[0]["url"], "https://allenai.github.io/ToyBlocks/", asset["url"]]
        assert asset["source_id"] == "source-1"
        assert asset["published"] is False
        assert asset["rights_note"]


def test_phonon_collects_linked_official_demos_without_following_setup_links(monkeypatch, tmp_path):
    visited = []
    launch = "https://gradium.ai/blog/release-phonon-open-weight"
    def handler(request):
        visited.append(str(request.url))
        if request.url.host == "huggingface.co":
            return httpx.Response(200, text=f'<a href="{launch}">Launch</a>')
        if request.url.path.startswith("/blog/"):
            return httpx.Response(200, text=''.join(
                f'<a href="/assets/release-phonon-open-weight/demos/{name}.mp4">Demo</a>'
                for name in ("on-watch", "repcoach", "lamp-hat", "chrome-extension"))
                + '<a href="/assets/release-phonon-open-weight/setup.prompt">Setup</a>'
                + '<a href="https://gradium.ai/blog/unrelated">Other</a>')
        return httpx.Response(200, content=request.url.path.encode())
    _collector(monkeypatch, tmp_path, handler)
    source = {"id": "phonon", "title": "Phonon TTS", "url": "https://huggingface.co/blog/phonon-tts"}
    result = visuals.collect_visuals([source], tmp_path / "output")
    assert result["status"] == "ready"
    assert len(result["assets"]) == 3
    for asset in result["assets"]:
        assert asset["source_chain"] == [source["url"], launch, asset["url"]]
        assert "Gradium / Phonon" in asset["credit"]
        assert asset["license_url"] is None
        assert "未核实" in asset["rights_note"]
        assert asset["topic_tags"]
        assert not asset["url"].endswith("/chrome-extension.mp4")
    assert not any("chrome-extension" in url for url in visited)
    assert not any("setup.prompt" in url or "/unrelated" in url for url in visited)


def test_retired_phonon_demo_cannot_return_from_verified_archive(monkeypatch, tmp_path):
    import hashlib
    requested = []
    def offline(request):
        requested.append(str(request.url))
        return httpx.Response(503)
    _collector(monkeypatch, tmp_path, offline)
    launch = "https://gradium.ai/blog/release-phonon-open-weight"
    for name in ("chrome-extension", "lamp-hat", "on-watch", "repcoach"):
        path = tmp_path / f"{name}.mp4"
        path.write_bytes(f"previously verified {name}".encode())
        visuals._archive_asset({"id": name, "url": f"https://gradium.ai/assets/release-phonon-open-weight/demos/{name}.mp4",
            "path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "bytes": path.stat().st_size, "duration": 120, "motion_verified": True,
            "reference_source_url": launch, "source_url": launch, "source_title": "Phonon"})
    result = visuals.collect_visuals([{"id": "phonon", "url": launch, "title": "Phonon"}],
                                     tmp_path / "output", limit=3)
    assert result["status"] == "ready"
    assert {asset["id"] for asset in result["assets"]} == {"lamp-hat", "on-watch", "repcoach"}
    assert not (tmp_path / "output/chrome-extension.mp4").exists()
    assert not requested


def test_duplicate_video_bytes_cannot_satisfy_three_asset_requirement(monkeypatch, tmp_path):
    def handler(request):
        if not request.url.path.endswith(".mp4"):
            return httpx.Response(200, text=''.join(
                f'<video src="https://allenai.github.io/ToyBlocks/media/clip{i}.mp4"></video>' for i in range(3)))
        return httpx.Response(200, content=b"the same video")
    result = visuals.collect_visuals(_collector(monkeypatch, tmp_path, handler), tmp_path / "output")
    assert result["status"] == "insufficient"
    assert len(result["assets"]) == 1
    assert "未使用截图" in result["warnings"][-1]


def test_media_redirect_cannot_leave_allowlist_or_access_localhost(monkeypatch, tmp_path):
    requested = []
    def handler(request):
        requested.append(str(request.url))
        if request.url.path.endswith(".mp4"):
            return httpx.Response(302, headers={"location": "https://127.0.0.1/private"})
        return httpx.Response(200, text='<video src="https://allenai.github.io/ToyBlocks/media/clip.mp4"></video>')
    result = visuals.collect_visuals(_collector(monkeypatch, tmp_path, handler), tmp_path / "output")
    assert result["status"] == "insufficient"
    assert not result["assets"]
    assert not any("127.0.0.1" in url for url in requested)
    assert not list((tmp_path / "output").glob("*.part"))


def test_probe_rejects_still_image_encoded_as_video(monkeypatch, tmp_path):
    info = {"streams": [{"width": 1920, "height": 1080, "r_frame_rate": "30/1"}],
            "format": {"duration": "12"}}
    calls = iter([json.dumps(info).encode(), bytes([30]) * 4096])
    monkeypatch.setattr(visuals.subprocess, "check_output", lambda *args, **kwargs: next(calls))
    with pytest.raises(ValueError, match="静帧替代"):
        visuals._probe(tmp_path / "fake.mp4")


def test_oversized_video_is_rejected_before_decode_and_partial_removed(monkeypatch, tmp_path):
    def handler(request):
        if request.url.path.endswith(".mp4"):
            return httpx.Response(200, content=b"12345")
        return httpx.Response(200, text='<video src="https://allenai.github.io/ToyBlocks/media/clip.mp4"></video>')
    sources = _collector(monkeypatch, tmp_path, handler)
    monkeypatch.setattr(visuals, "MAX_FILE_BYTES", 4)
    decoded = []
    monkeypatch.setattr(visuals, "_probe", lambda *args: decoded.append(args))
    result = visuals.collect_visuals(sources, tmp_path / "output")
    assert result["status"] == "insufficient"
    assert not decoded
    assert not list((tmp_path / "output").glob("*.mp4"))
    assert not list((tmp_path / "output").glob("*.part"))


def test_output_directory_symlink_cannot_escape_storage(monkeypatch, tmp_path):
    storage = tmp_path / "storage"
    storage.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (storage / "escape").symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(visuals, "STORAGE", storage)
    with pytest.raises(ValueError, match="storage"):
        visuals.collect_visuals([], storage / "escape")


def test_verified_toyblocks_focus_regions_survive_metadata_generation():
    def metadata(name):
        return visuals._metadata({"url": f"https://allenai.github.io/ToyBlocks/media/{name}.mp4",
                                  "source_title": "ToyBlocks"}, {"duration": 60})
    hero = metadata("hero")["focus_regions"]
    assert [region["rect"] for region in hero] == [
        [0.375, 1 / 6, 0.25, 1 / 3], [0.5, 0.5, 0.25, 1 / 3],
    ]
    assert all("2×2" in region["label"] for region in hero)
    for name, count in {"s2r_real": 3, "dg_play": 2, "dg_exec": 2,
                        "dg_render": 3, "dg_reason": 1}.items():
        assert len(metadata(name)["focus_regions"]) == count
    # A renderer may edit its own shot copy without changing later jobs' crops.
    hero[0]["rect"][0] = 0
    assert metadata("hero")["focus_regions"][0]["rect"][0] == 0.375


def test_google_custom_video_attributes_keep_real_caption_and_official_bucket():
    parser = visuals._MediaParser('https://blog.google/products-and-platforms/products/search/new-model/')
    url = 'https://storage.googleapis.com/gweb-uniblog-publish-prod/original_videos/search-demo.mp4'
    parser.feed(f'<uni-video or-mp4-video-url="{url}" alt-text="Real query and results"></uni-video>')
    parser.feed('<uni-video or-mp4-video-url="https://example.org/fake.mp4"></uni-video>')
    assert parser.videos == [{'url': url, 'description': 'Real query and results'}]


def test_reviewed_cache_keeps_real_source_windows_instead_of_default_twelve_seconds():
    source={'url':'https://storage.googleapis.com/gweb-uniblog-publish-prod/original_videos/demo.mp4',
            'source_title':'Official demonstration'}
    metadata={'duration':55,'sha256':'a'*64,'reviewed_windows_sha256':'a'*64,
              'reviewed_clips':[{'start':10,'end':45,'description':'Reviewed actual scene'}],
              'description':'Reviewed original footage','credit':'Official source','kind':'official_video'}
    assert visuals._metadata(source,metadata)['clips'][0]['end']==45
    changed={**metadata,'sha256':'b'*64}
    assert visuals._metadata(source,changed)['clips'][0]['end']==12


def test_full_montage_can_reuse_more_than_six_reviewed_clips_without_network(monkeypatch,tmp_path):
    import hashlib
    requested=[]
    def offline(request):
        requested.append(str(request.url));return httpx.Response(503)
    sources=_collector(monkeypatch,tmp_path,offline)
    for index in range(9):
        p=tmp_path/f'source-{index}.mp4';p.write_bytes(f'reviewed independent clip {index}'.encode())
        digest=hashlib.sha256(p.read_bytes()).hexdigest()
        visuals._archive_asset({'id':f'clip{index}','path':str(p),'url':f'https://storage.googleapis.com/gdm-deepmind-com-prod-public/media/reviewed/{index}.mp4',
            'sha256':digest,'bytes':p.stat().st_size,'reference_source_url':sources[0]['url'],'source_title':'Reviewed source',
            'duration':20,'reviewed_windows_sha256':digest,'reviewed_clips':[{'start':0,'end':20}]})
    result=visuals.collect_visuals(sources,tmp_path/'full-montage',limit=9)
    assert len(result['assets'])==9 and not requested
