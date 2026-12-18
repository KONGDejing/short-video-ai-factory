"""Publication safety and platform isolation; no browser/network is started."""
import json
from unittest.mock import Mock

import pytest

from services import creator_connector as connector
from services.factory_platform_policy import AutomationDisabled


def test_kuaishou_hashtag_limit_includes_caption_and_deduplicates(monkeypatch):
    monkeypatch.setattr(connector, "_media", lambda value, suffixes: value)
    payload = {"item_id": "item", "title": "演示", "caption": "内容 #人工智能", "video_path": "video.mp4",
               "tags": ["科技", "科技", "演示", "工具", "模型"]}
    assert connector._payload("kuaishou", "prepare", payload)["tags"] == ["科技", "演示", "工具"]
    with pytest.raises(ValueError, match="4个"):
        connector._payload("kuaishou", "prepare", {**payload, "caption": "#a #b #c #d #e"})


def _browser(monkeypatch, tmp_path):
    # Isolate the retained receipt/audit algorithm; default-policy rejection is
    # exercised separately without this test-only boundary override.
    monkeypatch.setattr(connector, "require_automation", lambda _: None)
    monkeypatch.setattr(connector, "RUNTIME", tmp_path)
    browser = object.__new__(connector._Browser)
    browser.platform = "douyin"
    browser.directory = connector._directories("douyin")
    browser.prepared = {"item_id": "item-1", "title": "Demo"}
    browser.submission_attempted = None
    browser.inspect = Mock(return_value={"authenticated": True})
    browser.adapter = Mock()
    browser.adapter.supports_publish = True
    button = browser.adapter.publication_control.return_value
    button.is_visible.return_value = button.is_enabled.return_value = True
    button.get_attribute.return_value = None
    return browser, button


def test_douyin_scan_replaces_qr_during_capture(monkeypatch, tmp_path):
    from playwright.sync_api import TimeoutError as BrowserTimeout
    browser, _ = _browser(monkeypatch, tmp_path)
    del browser.inspect
    browser.adapter.supports_prepare = browser.adapter.supports_publish = True
    qr = connector.login_image_path('douyin')
    qr.write_bytes(b'old')
    browser.adapter.inspect.side_effect = [
        {'status': 'waiting_scan', 'url': 'https://creator.douyin.com/'},
        {'status': 'needs_verification', 'verification': {'kind': 'identity'},
         'url': 'https://creator.douyin.com/'},
    ]
    browser.adapter.capture_login_image.side_effect = BrowserTimeout('QR panel detached')
    state = browser.inspect()
    assert state['state_code'] == 'needs_verification'
    assert state['verification']['kind'] == 'identity'
    assert state['session_active'] and not state['authenticated']
    assert not state['qr_ready'] and not qr.exists()
    browser.adapter.login.assert_not_called()


def test_repeated_qr_timeout_hides_stale_image_and_keeps_session(monkeypatch, tmp_path):
    from playwright.sync_api import TimeoutError as BrowserTimeout
    browser, _ = _browser(monkeypatch, tmp_path)
    del browser.inspect
    browser.adapter.supports_prepare = browser.adapter.supports_publish = True
    browser.adapter.page.url = 'https://creator.douyin.com/'
    browser.adapter.inspect.return_value = {'status': 'waiting_scan'}
    browser.adapter.capture_login_image.side_effect = BrowserTimeout('QR unavailable')
    qr = connector.login_image_path('douyin')
    qr.write_bytes(b'old')
    state = browser.inspect()
    assert browser.adapter.inspect.call_count == 3
    assert state['state_code'] == 'network_error'
    assert state['session_active'] and not state['authenticated']
    assert not qr.exists() and not state['qr_ready']
    browser.adapter.login.assert_not_called()


def test_missing_prepared_item_proves_no_submission_attempt(monkeypatch, tmp_path):
    browser, button = _browser(monkeypatch, tmp_path)
    browser.prepared = None
    with pytest.raises(ValueError, match="先准备同一"):
        browser.publish({"item_id": "item-1"})
    assert connector._failure_fields("publish", browser) == {"submission_attempted": False}
    assert not (browser.directory / "submissions.json").exists()
    button.click.assert_not_called()


def test_disabled_official_control_is_not_clicked_or_recorded(monkeypatch, tmp_path):
    browser, button = _browser(monkeypatch, tmp_path)
    button.is_enabled.return_value = False
    with pytest.raises(ValueError, match="未点击"):
        browser.publish({"item_id": "item-1"})
    assert connector._failure_fields("publish", browser) == {"submission_attempted": False}
    assert not (browser.directory / "submissions.json").exists()
    button.click.assert_not_called()


def test_click_timeout_is_uncertain_and_cannot_be_replayed(monkeypatch, tmp_path):
    browser, button = _browser(monkeypatch, tmp_path)
    button.click.side_effect = TimeoutError("Unknown click outcome")
    with pytest.raises(TimeoutError):
        browser.publish({"item_id": "item-1"})
    assert connector._ledger("douyin")["item-1"]["status"] == "attempting"
    assert connector._failure_fields("publish", browser) == {
        "submission_attempted": True, "submission_uncertain": True}
    with pytest.raises(ValueError, match="禁止自动重试"):
        browser.publish({"item_id": "item-1"})
    button.click.assert_called_once()


def test_official_receipt_records_submission_without_claiming_publication(monkeypatch, tmp_path):
    browser, button = _browser(monkeypatch, tmp_path)
    evidence = {"type": "success_page", "url": "https://creator.douyin.com/success", "text": "发布成功"}
    browser.adapter.wait_for_submission.return_value = evidence
    result = browser.publish({"item_id": "item-1"})
    assert result["status"] == "submitted" and result["published"] is False
    assert connector._ledger("douyin")["item-1"]["evidence"] == evidence
    assert browser.publish({"item_id": "item-1"})["status"] == "submitted"
    button.click.assert_called_once()


@pytest.mark.parametrize(('submitted_id', 'status'), [('42', 'submitted'), (None, 'linked')])
def test_kuaishou_topic_evidence_survives_idempotent_receipt_lookup(monkeypatch, tmp_path, submitted_id, status):
    browser, button = _browser(monkeypatch, tmp_path)
    browser.platform = 'kuaishou'
    browser.directory = connector._directories('kuaishou')
    browser.adapter._verified_hotspot = {
        'status': 'linked', 'item_id': 'item-1', 'title': '城市科技展闭幕', 'hotspot_id': '42'}
    browser.adapter._submitted_hotspot_id = submitted_id
    browser.adapter.wait_for_submission.return_value = {
        'type': 'api_acceptance', 'success': True, 'code': 1,
        'url': 'https://cp.kuaishou.com/rest/cp/works/v2/video/pc/submit'}
    result = browser.publish({'item_id': 'item-1'})
    topic = result['publication_settings']['hot_topic']
    assert topic['status'] == status
    assert result['published'] is False
    assert browser.publish({'item_id': 'item-1'})['publication_settings']['hot_topic'] == topic
    button.click.assert_called_once()


def test_owner_confirmed_revision_has_separate_receipt_and_remains_idempotent(monkeypatch, tmp_path):
    browser,button=_browser(monkeypatch,tmp_path)
    old={'type':'success_page','url':'https://creator.douyin.com/old','text':'发布成功'}
    new={'type':'success_page','url':'https://creator.douyin.com/new','text':'发布成功'}
    connector._write(browser.directory/'submissions.json',{'item-1':{'status':'submitted',
        'evidence':old,'replacement_authorization':{'owner_confirmed_withdrawn':True,'submission_revision':1}}})
    browser.prepared['submission_revision']=1
    browser.adapter.wait_for_submission.return_value=new
    payload={'item_id':'item-1','submission_revision':1}
    assert browser.publish(payload)['evidence']==new
    assert browser.publish(payload)['evidence']==new
    assert connector._ledger('douyin')['item-1']['evidence']==old
    assert connector._ledger('douyin')['item-1:r1']['evidence']==new
    button.click.assert_called_once()


def test_revision_cannot_be_used_without_withdrawal_or_with_another_prepared_version(monkeypatch,tmp_path):
    browser,button=_browser(monkeypatch,tmp_path)
    payload={'item_id':'item-1','submission_revision':1}
    with pytest.raises(ValueError,match='本人确认撤下'):
        browser.publish(payload)
    old={'type':'success_page','url':'https://creator.douyin.com/old','text':'发布成功'}
    connector._write(browser.directory/'submissions.json',{'item-1':{'status':'submitted',
        'evidence':old,'replacement_authorization':{'owner_confirmed_withdrawn':True,'submission_revision':1}}})
    with pytest.raises(ValueError,match='重发版本与当前'):
        browser.publish(payload)
    button.click.assert_not_called()


def test_revision_authorization_is_bound_to_the_exact_corrected_file(monkeypatch,tmp_path):
    import hashlib
    browser,_=_browser(monkeypatch,tmp_path)
    film=tmp_path/'corrected.mp4';film.write_bytes(b'approved correction')
    old={'type':'success_page','url':'https://creator.douyin.com/old','text':'发布成功'}
    connector._write(browser.directory/'submissions.json',{'item-1':{'status':'submitted',
        'evidence':old,'replacement_authorization':{'owner_confirmed_withdrawn':True,'submission_revision':1,
            'replacement_sha256':hashlib.sha256(film.read_bytes()).hexdigest()}}})
    payload={'item_id':'item-1','submission_revision':1,'video_path':str(film)}
    assert connector._submission_key('douyin',payload)=='item-1:r1'
    film.write_bytes(b'a different film')
    with pytest.raises(ValueError,match='文件与本人确认重发'):
        connector._submission_key('douyin',payload)


@pytest.mark.parametrize("evidence", [
    {"type": "clicked", "url": "https://creator.douyin.com/upload"},
    {"type": "success_page", "url": "https://example.com/success", "text": "发布成功"},
    {"type": "success_page", "url": "https://creator.douyin.com/upload", "text": "未发布成功"},
    {"type": "api_receipt", "url": "https://creator.douyin.com/api/publish", "item_id": "id"},
])
def test_unverified_evidence_never_becomes_submitted(monkeypatch, tmp_path, evidence):
    browser, _ = _browser(monkeypatch, tmp_path)
    browser.adapter.wait_for_submission.return_value = evidence
    with pytest.raises(ValueError, match="缺少官方成功回执"):
        browser.publish({"item_id": "item-1"})
    assert connector._ledger("douyin")["item-1"]["status"] == "attempting"
    assert connector._failure_fields("publish", browser)["submission_uncertain"] is True


def test_corrupt_ledger_does_not_authorize_safe_retry(monkeypatch, tmp_path):
    browser, button = _browser(monkeypatch, tmp_path)
    (browser.directory / "submissions.json").write_text("{broken")
    with pytest.raises(ValueError, match="账本不可读"):
        browser.publish({"item_id": "item-1"})
    assert connector._failure_fields("publish", browser) == {"submission_uncertain": True}
    button.click.assert_not_called()


def test_platform_directories_are_private_and_never_cross_read_results(monkeypatch, tmp_path):
    monkeypatch.setattr(connector, "RUNTIME", tmp_path)
    first = connector._directories("douyin")
    second = connector._directories("bilibili")
    assert first != second
    assert first.stat().st_mode & 0o777 == 0o700
    assert (first / "profile").stat().st_mode & 0o777 == 0o700
    identifier = "44065963-9bb7-4e3d-bc3b-8434d68c61d8"
    connector._write(first / "results" / f"{identifier}.json", {"status": "prepared"})
    assert connector.command_result("bilibili", identifier)["status"] == "failed"
    with pytest.raises(ValueError):
        connector.command_result("douyin", "../state")
    with pytest.raises(ValueError):
        connector.platform_directory("wechat_channels")


def test_payload_drops_credentials_and_rejects_media_outside_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(connector, "ROOT", tmp_path)
    storage = tmp_path / "backend/storage"
    storage.mkdir(parents=True)
    video = storage / "demo.mp4"
    video.write_bytes(b"fixture")
    payload = {"item_id": "demo", "title": "Demo", "caption": "Text", "video_path": str(video),
               "password": "never-store-this", "cookies": "never-store-this"}
    cleaned = connector._payload("douyin", "prepare", payload)
    assert "password" not in cleaned and "cookies" not in cleaned
    assert cleaned["ai_generated"] is True
    assert cleaned["publication_location"] == {"mode": "none"}
    assert "requested_publication_city" not in cleaned
    from services import factory_transport_health
    private = tmp_path / 'kuaishou.env'
    private.write_text('KUAISHOU_PUBLICATION_CITY=\n')
    monkeypatch.setattr(factory_transport_health, 'PROXY_FILE', private)
    assert 'requested_publication_city' not in connector._payload('kuaishou', 'prepare', payload)
    assert connector._payload('douyin', 'prepare', payload)['publication_location'] == {'mode': 'none'}
    (storage / "escape.mp4").symlink_to(tmp_path / "outside.mp4")
    (tmp_path / "outside.mp4").write_bytes(b"fixture")
    with pytest.raises(ValueError, match="storage"):
        connector._payload("douyin", "prepare", {**payload, "video_path": str(storage / "escape.mp4")})


def test_stopped_daemon_never_looks_authenticated(monkeypatch, tmp_path):
    monkeypatch.setattr(connector, "RUNTIME", tmp_path)
    directory = connector._directories("douyin")
    connector._write(directory / "state.json", {"authenticated": True, "session_active": True, "qr_ready": True})
    monkeypatch.setattr(connector, "_alive", lambda platform: False)
    state = connector.connection_state("douyin")
    assert not state["authenticated"] and not state["session_active"] and not state["qr_ready"]


def test_restore_quarantines_old_pending_commands_but_preserves_receipts_and_new_queue(monkeypatch, tmp_path):
    monkeypatch.setattr(connector, "RUNTIME", tmp_path)
    directory = connector._directories('douyin')
    original = {}
    for name, status, policy in [('old', 'queued', None), ('receipt', 'submitted', None),
                                  ('uncertain', 'failed', None), ('new', 'queued', connector.AUTOMATION_POLICY_VERSION)]:
        command = {'action': 'publish', 'automation_policy_version': policy}
        result = {'status': status, 'evidence': {'fixture': name}}
        connector._write(directory / 'commands' / (name + '.json'), command)
        connector._write(directory / 'results' / (name + '.json'), result)
        original[name] = (directory / 'results' / (name + '.json')).read_bytes()
    connector._retire_legacy_commands('douyin')
    retired = connector._read(directory / 'results' / 'old.json')
    assert retired['status'] == 'failed' and retired['submission_uncertain'] is True
    for name in ['receipt', 'uncertain', 'new']:
        assert (directory / 'results' / (name + '.json')).read_bytes() == original[name]


def test_manual_connection_never_exposes_even_fresh_cached_qr(monkeypatch, tmp_path):
    monkeypatch.setattr(connector, "RUNTIME", tmp_path)
    alive = Mock(side_effect=AssertionError("Manual status cannot inspect a process"))
    monkeypatch.setattr(connector, "_alive", alive)
    directory = connector._directories("bilibili")
    picture = directory / "login.png"
    picture.write_bytes(b"retained-image-fixture")
    connector._write(directory / "state.json", {"authenticated": True, "session_active": True, "qr_ready": True,
                     "state_code": "waiting_scan", "updated_at": connector._now()})
    before = {path: path.read_bytes() for path in directory.rglob("*") if path.is_file()}
    state = connector.connection_state("bilibili")
    assert state["status"] == "manual" and state["cache_only"]
    assert not state["qr_ready"] and state["qr_version"] is None
    assert state["login_command"] is None and not state["authenticated"]
    assert state["cached_authenticated"] and not any(state["capabilities"].values())
    assert all(path.read_bytes() == data for path, data in before.items())
    alive.assert_not_called()


def test_refresh_requests_never_queue_or_mutate_cached_login(monkeypatch, tmp_path):
    monkeypatch.setattr(connector, "RUNTIME", tmp_path / "untouched")
    for _ in range(2):
        with pytest.raises(AutomationDisabled):
            connector.submit_command("bilibili", "login")
    assert not connector.RUNTIME.exists()


@pytest.mark.parametrize("action", ["login", "inspect", "prepare", "publish"])
def test_retained_browser_object_cannot_operate_or_delete_cached_files(monkeypatch, tmp_path, action):
    monkeypatch.setattr(connector, "RUNTIME", tmp_path)
    browser = object.__new__(connector._Browser)
    browser.platform, browser.directory = "bilibili", connector._directories("bilibili")
    browser.adapter = Mock()
    picture = browser.directory / "login.png"
    picture.write_bytes(b"retained-image")
    args = ({"item_id": "fixture-item"},) if action in {"prepare", "publish"} else ()
    with pytest.raises(AutomationDisabled):
        getattr(browser, action)(*args)
    assert not browser.adapter.mock_calls
    assert picture.read_bytes() == b"retained-image"


def test_login_routes_never_expose_upload_payload_or_expired_image(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers.creator_platforms import router
    app = FastAPI()
    app.include_router(router, prefix='/api/factory')
    monkeypatch.setattr(connector, 'connection_state', lambda _: {'qr_ready': False, 'state_code': 'qr_expired'})
    with TestClient(app) as client:
        response = client.get('/api/factory/platforms/bilibili/login-state')
        assert response.status_code == 200 and 'no-store' in response.headers['cache-control']
        assert client.get('/api/factory/platforms/bilibili/login-image').status_code == 409
        result = {'action': 'login', 'command_id': 'test', 'status': 'running', 'payload': {'private': 'must-not-be-returned'}}
        monkeypatch.setattr(connector, 'command_result', lambda *args: result)
        response = client.get('/api/factory/platforms/bilibili/login-commands/test')
        assert response.status_code == 200 and 'payload' not in response.json()
        result['action'] = 'publish'
        assert client.get('/api/factory/platforms/bilibili/login-commands/test').status_code == 404


def test_location_evidence_is_persisted_with_receipt_and_idempotent_replay(monkeypatch, tmp_path):
    browser, button = _browser(monkeypatch, tmp_path)
    location = {'status': 'not_set', 'selected_text': '', 'item_id': 'item-1',
                'verification_method': 'official_editor_location', 'requested_location': {'mode': 'none'}}
    browser.adapter._verified_location = location
    browser.adapter.wait_for_submission.return_value = {
        'type': 'success_page', 'url': 'https://creator.douyin.com/success', 'text': '发布成功'}
    first = browser.publish({'item_id': 'item-1'})
    assert first['publication_settings']['location_evidence'] == location
    assert connector._ledger('douyin')['item-1']['publication_settings']['location_evidence'] == location
    assert browser.publish({'item_id': 'item-1'})['publication_settings']['location_evidence'] == location
    button.click.assert_called_once()


def test_connector_preserves_explicit_verified_place_without_global_city_override(monkeypatch):
    from services.factory_publication_location import AIRSHOW_SOURCE
    monkeypatch.setattr(connector, '_media', lambda value, suffixes: value)
    payload = {'item_id': 'airshow', 'title': '珠海航展', 'video_path': 'fixture.mp4',
               'requested_publication_city': '北京', 'publication_location': {
                   'mode': 'place', 'place_key': 'zhuhai_airshow_center', 'relation': 'content_venue',
                   'content_source_url': AIRSHOW_SOURCE, 'content_evidence': '主展区（珠海国际航展中心）'}}
    for platform in ('douyin', 'kuaishou'):
        clean = connector._payload(platform, 'prepare', payload)
        assert clean['publication_location']['name'] == '珠海国际航展中心'
        assert 'requested_publication_city' not in clean


def test_inspection_retries_navigation_without_restarting_browser(monkeypatch, tmp_path):
    from playwright.sync_api import Error
    browser, _ = _browser(monkeypatch, tmp_path)
    del browser.inspect  # Exercise the real inspector.
    browser.adapter = Mock()
    browser.adapter.page.url = 'https://creator.douyin.com/'
    browser.adapter.supports_prepare = browser.adapter.supports_publish = True
    browser.adapter.inspect.side_effect = [Error('Execution context was destroyed'),
        {'authenticated': True, 'status': 'authenticated', 'display_name': 'owner'}]
    assert browser.inspect()['authenticated'] is True
    assert browser.adapter.inspect.call_count == 2
    browser.adapter.inspect.side_effect = Error('Target page has been closed')
    with pytest.raises(Error, match='closed'):
        browser.inspect()


def test_shared_upload_discards_stale_douyin_poster_only(monkeypatch):
    monkeypatch.setattr(connector, "_media", lambda value, suffixes: value)
    old = {"item_id": "one", "title": "演示", "video_path": "shared.mp4", "cover_path": "poster.png"}
    assert "cover_path" not in connector._payload("douyin", "prepare", old)
    assert connector._payload("kuaishou", "prepare", old)["cover_path"] == "poster.png"
