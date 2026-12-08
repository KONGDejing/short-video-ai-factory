"""Exercise the observed region/POI DOM without contacting a platform account."""
import pytest
from playwright.sync_api import sync_playwright

from services.creator_adapters.kuaishou import Adapter


PAYLOAD = {'item_id': 'work-a', 'publication_location': {'mode': 'none'}}
# Sanitized DOM shape observed on the official editor on 2026-12-08.
# Region/POI choices and event handlers below are local test fixtures only.
HTML = """<!doctype html><meta charset="utf-8">
<style>.ant-select{display:inline-block;padding:8px;min-width:180px}
.ant-select-clear{display:none}.ant-select:hover .ant-select-clear{display:inline-block}</style>
<div contenteditable="true">作品正文里提到添加地点</div>
<div id="location-row"><label>添加地点</label><div id="fields"></div></div>
<button onclick="window.published=true">发布</button>
<script>
window.state={region:'',detail:'',search:''};window.actions=[];
window.blockClear=false;window.clearDelay=0;window.published=false;
function render(){
 const placeholders={region:'请选择所在地区',detail:'请输入视频详细地址，让同城老铁看见你'};
 document.getElementById('fields').innerHTML=['region','detail'].map(key=>{
  const value=state[key], search=key==='detail'?state.search:'', disabled=key==='detail'&&!state.region;
  return `<div data-field="${key}" class="ant-select ant-select-single ant-select-allow-clear ${key==='region'?'ant-cascader':''}">
   <div class="ant-select-selector"><span class="ant-select-selection-search">
   <input type="search" role="combobox" value="${search}" ${key==='region'?'readonly':''} ${disabled?'disabled':''}
    oninput="state.search=this.value;render()"></span>
   ${value?`<span class="ant-select-selection-item">${value}</span>`:''}
   <span class="ant-select-selection-placeholder" style="${value||search?'display:none':''}">${placeholders[key]}</span></div>
   ${value?`<span class="ant-select-clear" role="button" onclick="clearField('${key}')">×</span>`:''}</div>`;
 }).join('');
}
window.setLocation=(region='',detail='',search='')=>{Object.assign(state,{region,detail,search});render()};
function clearField(key){
 actions.push('clear-'+key);
 if(blockClear)return;
 setTimeout(()=>{state[key]='';if(key==='region'){state.detail='';state.search=''}render()},clearDelay);
}
render();
</script>"""


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(headless=True, args=['--no-sandbox'])
        yield instance
        instance.close()


@pytest.fixture
def client(browser):
    page = browser.new_page()
    # Fulfill every request locally; this never opens a real account/session.
    page.route('**/*', lambda route: route.fulfill(content_type='text/html', body=HTML))
    page.goto('https://cp.kuaishou.com/article/publish/video')
    adapter = object.__new__(Adapter)
    adapter.page = page
    yield adapter
    assert page.evaluate('window.published') is False
    page.close()


def test_observed_empty_region_and_disabled_poi_pass_without_clicking(client):
    evidence = client.set_publication_location(PAYLOAD)
    assert evidence['status'] == 'not_set' and evidence['selected_text'] == ''
    assert evidence['cleared_previous_value'] is False
    assert evidence['verification_method'] == 'official_editor_empty_region_and_poi'
    client.require_publication_location(PAYLOAD)
    assert client.page.evaluate('actions') == []


@pytest.mark.parametrize('detail', ['', '示例公园'])
def test_selected_region_and_poi_are_cleared_and_rechecked(client, detail):
    client.page.evaluate('detail=>setLocation("示例地区",detail)', detail)
    evidence = client.set_publication_location(PAYLOAD)
    assert evidence['cleared_previous_value'] is True
    expected = ['clear-detail', 'clear-region'] if detail else ['clear-region']
    assert client.page.evaluate('actions') == expected
    assert client.page.locator('[data-field=detail] input').is_disabled()
    client.require_publication_location(PAYLOAD)


def test_uncommitted_poi_search_is_cleared_with_region(client):
    client.page.evaluate('setLocation("示例地区","","尚未选中的搜索")')
    assert client.set_publication_location(PAYLOAD)['status'] == 'not_set'
    assert client.page.evaluate('state') == {'region': '', 'detail': '', 'search': ''}
    client.require_publication_location(PAYLOAD)


@pytest.mark.parametrize('count', [0, 2])
def test_missing_or_ambiguous_clear_control_blocks(client, count):
    client.page.evaluate('setLocation("示例地区")')
    client.page.evaluate('''count=>{
      const node=document.querySelector('.ant-select-clear');
      if(!count)node.remove();else node.after(node.cloneNode(true));
    }''', count)
    with pytest.raises(ValueError, match='无法清空'):
        client.set_publication_location(PAYLOAD)
    assert client._verified_location is None
    assert client.page.evaluate('actions') == []


def test_clear_click_without_a_state_change_is_not_success(client):
    client.page.evaluate('setLocation("示例地区");blockClear=true')
    with pytest.raises(ValueError, match='仍有默认值'):
        client.set_publication_location(PAYLOAD)
    assert client._verified_location is None


def test_waits_for_real_clear_state_transition(client):
    client.page.evaluate('setLocation("示例地区");clearDelay=150')
    assert client.set_publication_location(PAYLOAD)['status'] == 'not_set'
    client.require_publication_location(PAYLOAD)


@pytest.mark.parametrize('mutation', [
    'setLocation("后来恢复的地区")',
    'document.querySelector("[data-field=detail] input").disabled=false',
    'document.getElementById("location-row").remove()',
    'document.querySelector(".ant-select-selection-placeholder").textContent="未知占位"',
    '''document.querySelector('[data-field=region] .ant-select-selector').insertAdjacentHTML(
        'beforeend','<span class="ant-select-selection-item" hidden>隐藏残留地区</span>')''',
])
def test_prepublication_recheck_rejects_changed_or_missing_controls(client, mutation):
    client.set_publication_location(PAYLOAD)
    client.page.evaluate(mutation)
    with pytest.raises(ValueError, match='准备后发生变化'):
        client.require_publication_location(PAYLOAD)


def test_location_evidence_is_bound_to_the_prepared_item(client):
    client.set_publication_location(PAYLOAD)
    with pytest.raises(ValueError, match='检查未完成'):
        client.require_publication_location({**PAYLOAD, 'item_id': 'work-b'})


def test_unknown_location_control_never_silently_becomes_empty(client):
    client.page.locator('#fields').evaluate('e=>e.innerHTML="<input placeholder=添加地点>"')
    with pytest.raises(ValueError, match='结构未识别'):
        client.set_publication_location(PAYLOAD)
    assert client._verified_location is None


def test_caption_location_words_are_not_treated_as_editor_controls(client):
    client.page.locator('#location-row').evaluate('e=>e.remove()')
    result = client.set_publication_location(PAYLOAD)
    assert result['status'] == 'unsupported' and result['selected_text'] is None
    client.require_publication_location(PAYLOAD)
