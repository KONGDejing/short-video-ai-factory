from datetime import datetime, timedelta, timezone

import pytest

from services import creator_connector
from services.factory_douyin_topics import BOARD_URL, board_snapshot, match_topic


def test_only_the_same_event_matches_the_douyin_board():
    unrelated = {'title': '马斯克宣布新一轮融资', 'rank': 2}
    release = {'title': 'OpenAI发布GPT-6.3', 'rank': 14}
    assert match_topic([unrelated, release], ['OpenAI 发布 GPT 6.3，新版能力怎样？']) == release
    assert match_topic([unrelated, release], ['OpenAI 推迟下一代机器人项目', '马斯克谈自动驾驶']) is None


def test_board_snapshot_ignores_stale_and_nonofficial_data(tmp_path, monkeypatch):
    monkeypatch.setattr(creator_connector, 'RUNTIME', tmp_path)
    path = creator_connector._directories('douyin') / 'hot-topics.json'
    now = datetime.now(timezone.utc)
    topics = [{'title': '星舰完成首次太空加注', 'rank': 4}]
    snapshot = {'url': BOARD_URL, 'checked_at': now.isoformat(), 'topics': topics}
    creator_connector._write(path, snapshot)
    assert board_snapshot(now) == topics
    assert board_snapshot(now + timedelta(hours=2)) == []
    creator_connector._write(path, {**snapshot, 'url': 'https://example.com/'})
    assert board_snapshot(now) == []


def test_hot_topic_refresh_command_is_douyin_only():
    assert creator_connector._payload('douyin', 'hot_topics', None) == {}
    with pytest.raises(ValueError, match='抖音官方热榜'):
        creator_connector._payload('kuaishou', 'hot_topics', None)
