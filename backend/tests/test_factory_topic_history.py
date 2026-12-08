from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from services import factory_topic_history as h, factory_llm


def test_owner_cancelled_translation_is_blocked_even_without_database_record():
    for title in ['谷歌实时语音翻译升级', 'Gemini 4 Live Translate正式开放']:
        with pytest.raises(h.TopicReuse, match='用户已取消'):
            h.deterministic_check({'title': title}, [])


def test_owner_cancelled_box_unloading_cannot_return_under_a_new_title():
    for title in ['搬箱机器人累计卸下5000万箱', 'Stretch卸货迎来新纪录']:
        with pytest.raises(h.TopicReuse, match='用户已取消'):
            h.deterministic_check({'title': title}, [])
    h.deterministic_check({'title': 'AMD宣布收购Robotec.ai'}, [])


def test_company_can_have_a_different_event_but_exact_title_cannot_repeat():
    history = [{'title': '谷歌让多个AI组队写代码'}]
    h.deterministic_check({'title': '谷歌新建数据中心'}, history)
    with pytest.raises(h.TopicReuse, match='重复选题'):
        h.deterministic_check({'title': '谷歌让多个 AI 组队写代码！'}, history)


def setup_review(monkeypatch, decision):
    current = {'title': '新航天任务完成发射', 'script': '完整新口播'}
    history = [{'item_id': 'old', 'title': '旧的太空事件'}]
    monkeypatch.setattr(h, 'snapshot', lambda *a: dict(current))
    monkeypatch.setattr(h, 'topic_history', lambda *a, **kw: list(history))
    call = Mock(return_value=decision)
    monkeypatch.setattr(factory_llm, 'call_agent', call)
    item = SimpleNamespace(id='new', run_id='run', review={'approved': True})
    return item, call, current, history


def approved():
    return {'approved': True, 'same_event_or_demo': False, 'closest_item_ids': ['old'],
            'event_summary': '新型号飞行器首飞完成', 'reason': '旧作讲另一型飞行器，本次是不同项目的首飞事件且有一手公告。'}


def test_semantic_duplicate_rejected_despite_changed_title(monkeypatch):
    decision = {**approved(), 'approved': False, 'same_event_or_demo': True,
                'reason': '只是换了标题，仍然介绍上次已经讲过的同一段演示。'}
    item, call, _, _ = setup_review(monkeypatch, decision)
    with pytest.raises(h.TopicReuse, match='只是换了标题'):
        h.require_fresh_topic(None, item)
    assert 'topic_novelty' not in item.review


def test_novelty_is_bound_to_actual_script_and_history(monkeypatch):
    item, call, current, history = setup_review(monkeypatch, approved())
    assert h.require_fresh_topic(None, item)['passed']
    h.require_fresh_topic(None, item)
    assert call.call_count == 1
    current['script'] = '后来改过的口播，必须重审'
    h.require_fresh_topic(None, item)
    assert call.call_count == 2
    history.append({'item_id': 'another', 'title': '新提交的另一条作品'})
    h.require_fresh_topic(None, item)
    assert call.call_count == 3


def test_invalid_review_or_invented_history_id_cannot_unlock(monkeypatch):
    item, _, _, _ = setup_review(monkeypatch, {**approved(), 'closest_item_ids': ['invented']})
    with pytest.raises(h.TopicReuse):
        h.require_fresh_topic(None, item)
