"""Location evidence must belong to this work and match the live editor."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from playwright.sync_api import TimeoutError as BrowserTimeout

from services.factory_publication_location import (
    AIRSHOW_SOURCE, normalize_publication_location, resolve_publication_location,
)
from services.creator_adapters.douyin import Adapter as Douyin
from services.creator_adapters.kuaishou import Adapter as Kuaishou


def place():
    return {'mode': 'place', 'place_key': 'zhuhai_airshow_center', 'relation': 'content_venue',
            'content_source_url': AIRSHOW_SOURCE, 'content_evidence': '主展区（珠海国际航展中心）'}


def test_no_implicit_city_or_title_based_geotag_and_no_mutation():
    item = SimpleNamespace(brief={'title': '珠海航展合集'}, content={})
    assert resolve_publication_location(item) == {'mode': 'none'}
    assert 'publication_location' not in item.brief
    item.brief['publication_location'] = place()
    with pytest.raises(ValueError, match='不在本条引用资料'):
        resolve_publication_location(item)
    run = SimpleNamespace(sources=[{'id': 'airshow', 'url': AIRSHOW_SOURCE, 'text': '主展区（珠海国际航展中心）'}])
    with pytest.raises(ValueError, match='不在本条引用资料'):
        resolve_publication_location(item, run)
    item.brief['source_ids'] = ['airshow']
    resolved = resolve_publication_location(item, run)
    assert resolved['name'] == '珠海国际航展中心' and resolved['attendance_claim'] is False
    assert resolved['source_url'] == AIRSHOW_SOURCE and resolved['city'] == '珠海市'
    assert item.brief['publication_location'] == place()


@pytest.mark.parametrize('change', [
    {'place_key': 'unverified_place'}, {'relation': 'i_am_here'},
    {'content_source_url': 'http://private.invalid'}, {'content_evidence': ''},
])
def test_unverified_place_and_attendance_claim_are_rejected(change):
    with pytest.raises(ValueError):
        normalize_publication_location({**place(), **change})


def douyin_editor(selected='输入地理位置'):
    client = object.__new__(Douyin)
    client.page = Mock()
    control, selection, clear = Mock(), Mock(), Mock()
    selection.inner_text.return_value = selected
    clear.count.return_value = 1
    clear.is_visible.return_value = True
    clear.click.side_effect = lambda **kw: setattr(selection.inner_text, 'return_value', '输入地理位置')
    control.locator.side_effect = lambda css: {'.semi-select-selection-text': selection, '.semi-select-clear': clear}.get(css, Mock())
    control.get_attribute.return_value = 'semi-select-open'
    client._location_control = Mock(return_value=control)
    option = client.page.get_by_role.return_value.filter.return_value
    option.count.return_value = 1
    option.is_visible.return_value = True
    option.inner_text.return_value = '珠海国际航展中心\n广东省珠海市金湾区金海中路777号'
    option.click.side_effect = lambda: setattr(selection.inner_text, 'return_value', '珠海国际航展中心')
    return client, selection, clear, option


def test_douyin_clears_residual_default_and_rechecks_before_submit():
    client, selection, clear, _ = douyin_editor('北京市')
    payload = {'item_id': 'new-work', 'publication_location': {'mode': 'none'}}
    result = client.set_publication_location(payload)
    clear.click.assert_called_once()
    assert result['status'] == 'not_set' and result['selected_text'] == ''
    client.require_publication_location(payload)
    selection.inner_text.return_value = '北京市'
    with pytest.raises(ValueError, match='准备后发生变化'):
        client.require_publication_location(payload)


def test_unclearable_default_blocks_instead_of_silently_using_it():
    client, _, clear, _ = douyin_editor('北京市')
    clear.count.return_value = 0
    with pytest.raises(ValueError, match='无法清空'):
        client.set_publication_location({'publication_location': {'mode': 'none'}})
    assert client._verified_location is None


def test_douyin_requires_unique_name_address_and_item_specific_evidence():
    client, selection, _, option = douyin_editor()
    payload = {'item_id': 'airshow', 'publication_location': place()}
    option.inner_text.return_value = '珠海国际航展中心\n广东省中山市'
    with pytest.raises(ValueError, match='地址不符'):
        client.set_publication_location(payload)
    option.click.assert_not_called()
    option.inner_text.return_value = '珠海国际航展中心\n广东省珠海市金湾区'
    evidence = client.set_publication_location(payload)
    assert evidence['status'] == 'selected'
    assert evidence['requested_location']['source_url'] == AIRSHOW_SOURCE
    client.require_publication_location(payload)
    with pytest.raises(ValueError, match='尚未在官方表单核验'):
        client.require_publication_location({**payload, 'item_id': 'different-work'})
    selection.inner_text.return_value = '珠海国际会展中心'
    with pytest.raises(ValueError, match='准备后发生变化'):
        client.require_publication_location(payload)


def test_ambiguous_poi_search_cannot_select_first_result():
    client, _, _, option = douyin_editor()
    option.count.return_value = 2
    with pytest.raises(ValueError, match='不唯一'):
        client.set_publication_location({'item_id': 'airshow', 'publication_location': place()})
    option.click.assert_not_called()


def test_unavailable_venue_reports_location_failure_without_wrong_poi_click():
    client, _, _, option = douyin_editor()
    option.count.return_value = 0
    option.wait_for.side_effect = BrowserTimeout('no matching official venue')
    with pytest.raises(ValueError, match='当前可选城市限制'):
        client.set_publication_location({'item_id': 'airshow', 'publication_location': place()})
    option.click.assert_not_called()
    assert client._verified_location is None


def test_kuaishou_named_place_is_unsupported_before_any_upload():
    client = object.__new__(Kuaishou)
    client.page = Mock()
    with pytest.raises(ValueError, match='unsupported'):
        client.prepare({'item_id': 'airshow', 'publication_location': place()})
    assert not client.page.mock_calls


def test_kuaishou_no_control_does_not_claim_success_or_changed_ip():
    client = object.__new__(Kuaishou)
    client.page = Mock()
    client._location_control_visible = Mock(return_value=False)
    payload = {'item_id': 'a', 'publication_location': {'mode': 'none'}}
    result = client.set_publication_location(payload)
    assert result['status'] == 'unsupported' and result['selected_text'] is None
    client.require_publication_location(payload)
    client._location_control_visible.return_value = True
    with pytest.raises(ValueError, match='准备后发生变化'):
        client.require_publication_location(payload)
    with pytest.raises(ValueError, match='默认位置已清空'):
        client.set_publication_location(payload)


def test_uncited_content_source_cannot_prove_a_work_location():
    source = {'id': 'venue-source', 'url': AIRSHOW_SOURCE, 'text': '主展区（珠海国际航展中心）'}
    item = SimpleNamespace(
        brief={'publication_location': place(), 'source_ids': ['different-source']},
        content={'sources': [source]})
    with pytest.raises(ValueError, match='不在本条引用资料'):
        resolve_publication_location(item)
    item.content['source_ids'] = ['venue-source']
    assert resolve_publication_location(item)['name'] == '珠海国际航展中心'
