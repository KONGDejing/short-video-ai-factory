"""Exercise the official board and editor shapes with no live network or account."""
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest
from playwright.sync_api import sync_playwright

from services import creator_connector
from services.creator_adapters.kuaishou import Adapter, HOT_BOARD, VIDEO_FORM, _form_hotspot


TITLE = '城市科技展公布今年参展人数'
SELECTION = {'title': TITLE, 'query': '科技展', 'hotspot_id': '42'}
FORM = VIDEO_FORM + '?' + urlencode({'hotspotContent': TITLE, 'hotspotId': '42'})
PAYLOAD = {'item_id': 'item-a', 'title': '城市科技展现场', 'video_path': 'fixture.mp4',
           'kuaishou_hot_topic': SELECTION}


@pytest.mark.parametrize('url', [
    FORM.replace('https:', 'http:'), FORM.replace('.com/', '.com.invalid/'),
    FORM.replace('/video', '/other'), FORM + '&hotspotId=42', FORM + '&hotspotContent=',
    VIDEO_FORM + '?hotspotId=42', VIDEO_FORM + '?hotspotContent=test',
    VIDEO_FORM + '?hotspotId=abc&hotspotContent=test',
])
def test_form_must_prove_a_unique_official_title_and_id(url):
    assert _form_hotspot(url) is None


def test_topic_fields_are_bounded_and_platform_specific(monkeypatch):
    monkeypatch.setattr(creator_connector, '_media', lambda value, _suffixes: value)
    payload = {**PAYLOAD, 'kuaishou_hot_topic': dict(SELECTION, url='https://example.invalid/')}
    assert creator_connector._payload('kuaishou', 'prepare', payload)['kuaishou_hot_topic'] == SELECTION
    assert 'kuaishou_hot_topic' not in creator_connector._payload('douyin', 'prepare', payload)
    assert creator_connector._payload('kuaishou', 'publish', payload) == {'item_id': 'item-a'}
    for bad in (None, [], {}, {'title': ''}, {'title': 'a\nb'}, dict(SELECTION, hotspot_id='0'),
                dict(SELECTION, query='无关事件'), dict(SELECTION, query=TITLE)):
        with pytest.raises(ValueError, match='快手热点'):
            creator_connector._payload('kuaishou', 'prepare', dict(payload, kuaishou_hot_topic=bad))


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(headless=True, args=['--no-sandbox'])
        yield instance
        instance.close()


@pytest.fixture
def client(browser):
    context = browser.new_context()
    row = f'<tr><td>1</td><td></td><td>{TITLE}</td><td><button onclick="location.href=\'{FORM}\'">投稿</button></td></tr>'
    board = f"""
        <input placeholder="搜索热点" maxlength="10"><button onclick="search()">搜索</button>
        <div class="el-table__body-wrapper"><table>{row}</table></div>
        <div class="el-table__fixed-right"><table class="el-table__body">{row}</table></div>
        <script>
        function search() {{
          document.querySelectorAll('td:nth-child(3)').forEach(el => el.textContent = '{TITLE}')
        }}
        </script>"""
    editor = f"""
        <div contenteditable="true">#{TITLE}</div>
        <div><label>关联热点</label><div class="ant-select-selector">
          <input role="combobox" aria-controls="topic-list"><span class="ant-select-selection-item" hidden></span>
        </div></div>
        <div class="ant-select-dropdown" id="topic-list">
          <div role="option" hidden>42</div>
          <div class="ant-select-item-option" onclick="choose()"><span>{TITLE}</span></div>
        </div>
        <script>
        function choose() {{
          document.querySelector('[role=option]').setAttribute('aria-selected', 'true')
          const value = document.querySelector('.ant-select-selection-item')
          value.textContent = '{TITLE}'
          value.hidden = false
        }}
        </script>"""

    def serve(route):
        url = route.request.url
        if url == HOT_BOARD or url.startswith(VIDEO_FORM + '?'):
            route.fulfill(status=200, content_type='text/html; charset=utf-8',
                          body=board if url == HOT_BOARD else editor)
        else:
            route.abort()

    context.route('**/*', serve)
    yield Adapter(context)
    context.close()


def test_board_route_and_hashtag_alone_do_not_count_as_linked(client):
    client._verified_hotspot = client._open_topic_form(PAYLOAD)
    assert client._verified_hotspot['status'] == 'route_verified'
    assert _form_hotspot(client.page.url) == {'hotspot_id': '42', 'title': TITLE}
    with pytest.raises(ValueError, match='未选中'):
        client._require_topic(PAYLOAD)
    client._select_editor_topic(PAYLOAD)
    assert client._verified_hotspot['status'] == 'linked'
    assert client.page.get_by_role('combobox').input_value() == '科技展'
    client._require_topic(PAYLOAD)
    with pytest.raises(ValueError, match='热点已变化'):
        client._require_topic(dict(PAYLOAD, item_id='item-b'))
    client.page.locator('[role=option]').evaluate("el => el.textContent = '77'")
    with pytest.raises(ValueError, match='热点编号已改变'):
        client._require_topic(PAYLOAD)
    client.page.locator('.ant-select-selection-item').evaluate("el => el.textContent = '另一个活动'")
    with pytest.raises(ValueError, match='未选中'):
        client._require_topic(PAYLOAD)


def test_mismatched_editor_id_blocks_submit_even_with_identical_visible_title(client):
    client._verified_hotspot = client._open_topic_form(PAYLOAD)
    client.page.locator('[role=option]').evaluate("e => e.textContent = '88'")
    with pytest.raises(ValueError, match='编号不匹配'):
        client._select_editor_topic(PAYLOAD)
    assert not client.page.locator('.ant-select-selection-item').is_visible()


def test_stale_pinned_topic_does_not_silently_use_general_form(client):
    with pytest.raises(ValueError, match='未上传或提交'):
        client._open_topic_form(dict(PAYLOAD, kuaishou_hot_topic=dict(SELECTION, hotspot_id='77')))


def test_optional_board_uses_only_event_level_matches(client):
    base = {'item_id': 'item-a', 'title': '周末看展'}
    assert client._open_topic_form(base)['status'] == 'not_requested'
    assert client._open_topic_form(dict(base, hotspot_subjects=['科技展']))['status'] == 'no_match'
    assert client.page.url == HOT_BOARD
    assert client._open_topic_form(dict(base, hotspot_subjects=[TITLE]))['hotspot_id'] == '42'


def test_optional_search_beyond_first_page_requires_independent_event_match(client):
    def initial_results(route):
        route.fulfill(status=200, content_type='text/html; charset=utf-8', body=f"""
            <input placeholder="搜索热点"><button onclick="search()">搜索</button>
            <div class="el-table__body-wrapper">
              <table><tr><td>1</td><td></td><td>运动会开幕</td></tr></table>
            </div>
            <div class="el-table__fixed-right"><table class="el-table__body">
              <tr><td>1</td><td></td><td>{TITLE}</td>
              <td><button onclick="location.href=\'{FORM}\'">投稿</button></td></tr>
            </table></div>
            <script>function search() {{
                if (document.querySelector('input').value === '科技展')
                    document.querySelector('td:nth-child(3)').textContent = '{TITLE}';
            }}</script>""")

    client.page.route(HOT_BOARD, initial_results)
    base = {'item_id': 'item-a', 'title': '周末看展', 'tags': ['科技展']}
    assert client._open_topic_form(dict(base, hotspot_subjects=['智能产品体验']))['status'] == 'no_match'
    assert client._open_topic_form(dict(base, hotspot_subjects=[TITLE]))['hotspot_id'] == '42'


@pytest.mark.parametrize(('sent', 'expected'), [
    ({'hotspotId': 42}, '42'), ({'hotspotId': '33'}, None), ({'caption': '#' + TITLE}, None),
])
def test_receipt_only_attests_the_matching_submission_id(sent, expected):
    client = object.__new__(Adapter)
    client.page = Mock()
    client._verified_hotspot = dict(SELECTION)
    client._submitted_hotspot_id = None
    client.start_submission_watch()
    response = SimpleNamespace(url='https://cp.kuaishou.com/rest/cp/works/v2/video/pc/submit',
                               status=200, request=SimpleNamespace(method='POST', post_data_json=sent),
                               json=lambda: {'result': 1, 'data': {}})
    client._observe_submission(response)
    assert client._submission_receipt['type'] == 'api_acceptance'
    assert client._submitted_hotspot_id == expected
