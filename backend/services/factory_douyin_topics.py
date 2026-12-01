"""First-party Douyin hot topics for editorial matching and publication."""
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
import unicodedata


BOARD_URL = 'https://creator.douyin.com/creator-micro/creative-guidance'
REFRESH_INTERVAL = timedelta(minutes=45)


def _age(timestamp, now):
    try:
        observed = datetime.fromisoformat(timestamp)
        return now - observed
    except (TypeError, ValueError):
        return None


def board_snapshot(now=None):
    from services import creator_connector

    now = now or datetime.now(timezone.utc)
    path = creator_connector.platform_directory('douyin') / 'hot-topics.json'
    snapshot = creator_connector._read(path)
    age = _age(snapshot.get('checked_at'), now)
    if snapshot.get('url') == BOARD_URL and age is not None and timedelta(0) <= age <= 2 * REFRESH_INTERVAL:
        return snapshot.get('topics', [])
    return []


def request_board_refresh(now=None):
    """Request a bounded read of the official board alongside the live schedule."""
    from services import creator_connector

    now = now or datetime.now(timezone.utc)
    path = creator_connector.platform_directory('douyin') / 'hot-topics-request.json'
    age = _age(creator_connector._read(path).get('requested_at'), now)
    if age is not None and timedelta(0) <= age < REFRESH_INTERVAL:
        return
    if not creator_connector.connection_state('douyin').get('authenticated'):
        return
    creator_connector._write(path, {'requested_at': now.isoformat()})
    try:
        creator_connector.submit_command('douyin', 'hot_topics')
    except (OSError, ValueError, RuntimeError):
        # Trend research is optional for regular scheduled production.
        return


def _canonical(value):
    normalized = unicodedata.normalize('NFKC', str(value or '')).casefold()
    return ''.join(character for character in normalized if character.isalnum())


def match_topic(topics, subjects):
    """Require event-level overlap with an approved title or factual source title."""
    known = [_canonical(subject) for subject in subjects if subject]
    for topic in topics:
        word = _canonical(topic.get('title'))
        if len(word) < 5:
            continue
        for subject in known:
            if word in subject or (len(subject) >= 8 and subject in word):
                return topic
            shared = SequenceMatcher(a=word, b=subject, autojunk=False).find_longest_match().size
            if shared >= 7 and shared >= 0.8 * len(word):
                return topic
    return None
