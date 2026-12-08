"""Owner-approved editor mandates and first-party watch sources; no model calls."""
from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
import re

POLICY = 'douyin-four-random-v1'
DAILY_EDITORS = ('producer', 'producer2', 'producer3')
WEEKLY_PAPER_DAYS = ()
WEEKLY_PAPER_TARGET = 0
EDITOR_IDS = ('producer', 'producer2', 'producer3')
MANUAL_PLATFORMS = ('xiaohongshu', 'kuaishou')
SPACE_TOPIC_PATTERN = (
    r'宇宙|太空|航天|星舰|月球|登月|深空|火星|系外行星|行星候选|空间站|小行星|黑洞|引力波|轨道对接|在轨|旅行者[一二12１２]'
    r'|\b(?:spacecraft|spaceflight|space station|Starship|Artemis|lunar|Mars|exoplanets?|'
    r'asteroids?|black holes?|gravitational waves?|deep space|space telescope|orbital docking|Voyager [12])\b'
)


@lru_cache(maxsize=1)
def _policy():
    return json.loads((Path(__file__).resolve().parents[1] / 'data/factory_editorial_policy.json').read_text())


def editorial_policy():
    return deepcopy(_policy())


def editor_profile(owner):
    names = {'producer': '小影', 'producer2': '小影2', 'producer3': '小影3'}
    return deepcopy(next(row for row in _policy()['tracks'] if row['editor'] == names[owner]))


def is_space_story(record):
    return bool(re.search(SPACE_TOPIC_PATTERN, record.get('title') or '', re.I))


def people_context():
    data = _policy()
    return {'overseas_priority': False, 'overseas_count': 40, 'domestic_count': 10,
            'people': [{k: p[k] for k in ('name', 'background', 'watch_topics', 'source_url')} for p in data['people']],
            'overseas_companies': data['overseas_core_companies'] + data['overseas_supplementary_companies'],
            'domestic_company_allowlist': data['domestic_company_allowlist'],
            'scope': '名单保留为人物检索线索，不代表海外选题优先。中国国防科技、航空航天与国产装备为主线，相关研发单位、装备和工程新闻不受国内AI公司名单限制；国外新闻须有国内关联，用户明确指定的事件保留。名单不是今日事件或现任职务的证据。'}


def matching_people(source):
    text = source.get('title', '') + '\n' + source.get('text', source.get('excerpt', ''))
    found = []
    for person in _policy()['people']:
        aliases = [person['name'], person.get('chinese_name', '')]
        for alias in aliases:
            if not alias:
                continue
            pattern = (r'(?<![A-Za-z])' + re.escape(alias) + r'(?![A-Za-z])') if alias.isascii() else re.escape(alias)
            if re.search(pattern, text, re.I):
                found.append(person['name']); break
    return found


def uses_paper_layout(content, brief=None):
    """Historical document layouts follow evidence, never an employee's ID."""
    return bool((content or {}).get('paper_document') or (brief or {}).get('paper_document')
                or (content or {}).get('editor_track') == 'paper_explainer'
                or (brief or {}).get('editor_track') == 'paper_explainer')


def validate_track_assets(owner, assets, *, paper_document=None):
    if not paper_document and assets and all(a.get('kind') == 'paper_page' for a in assets):
        raise ValueError('三位剪辑师必须交付动态科技场景或新闻故事，不能把整片降级为论文/公告PPT；请补充对应素材')


def validate_track_picture_coverage(owner, quality):
    if quality.get('dynamic_coverage', 0) < .75:
        raise ValueError('三位剪辑师的主体必须是动态科技场景或新闻画面，原文证据不能取代整片；动态覆盖不足75%')
