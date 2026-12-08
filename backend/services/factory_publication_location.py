"""Verified content-related places, separate from IP and device geolocation.

A place is opt-in per work. Never infer attendance or silently attach a global
city. Presets contain publicly checked venue evidence, not invented platform
POI identifiers; the official editor must still resolve and verify the POI.
"""
from copy import deepcopy
from urllib.parse import urlsplit

AIRSHOW_SOURCE = 'https://www.zhuhai.gov.cn/xw/xwzx/zhyw/content/post_3964825.html'
VERIFIED_PLACES = {
    'zhuhai_airshow_center': {
        'name': '珠海国际航展中心', 'city': '珠海市', 'country': 'CN',
        'address': '广东省珠海市金湾区，珠海机场旁',
        'address_match_terms': ['珠海', '金湾'],
        'source_url': AIRSHOW_SOURCE,
        'source_quote': '本届航展设主展区（珠海国际航展中心）、莲洲展区（莲洲机场）、高栏展区（环港西路）三大观演区域。',
        'verified_at': '2026-12-08',
    },
}


def _public_url(value):
    if not isinstance(value, str) or len(value) > 2000:
        return False
    parts = urlsplit(value)
    return parts.scheme == 'https' and bool(parts.hostname) and not parts.username and not parts.password


def normalize_publication_location(value):
    if value is None:
        return {'mode': 'none'}
    if not isinstance(value, dict):
        raise ValueError('作品关联地点必须为对象')
    mode = value.get('mode')
    if mode == 'none':
        return {'mode': 'none'}
    key = value.get('place_key')
    if mode != 'place' or key not in VERIFIED_PLACES:
        raise ValueError('作品地点尚未核实，请使用已核验地点或不添加地点')
    if value.get('relation') != 'content_venue':
        raise ValueError('作品地点只能说明内容关联场所，不能冒充本人到场')
    if not _public_url(value.get('content_source_url')):
        raise ValueError('作品地点需要本条内容的公开来源')
    quote = value.get('content_evidence')
    if (not isinstance(quote, str) or not 4 <= len(quote.strip()) <= 1000
            or VERIFIED_PLACES[key]['name'] not in quote):
        raise ValueError('作品地点需要包含场所名称的本条内容来源证据')
    return {
        'mode': 'place', 'place_key': key, 'relation': 'content_venue',
        **deepcopy(VERIFIED_PLACES[key]),
        'content_source_url': value['content_source_url'], 'content_evidence': quote.strip(),
        'attendance_claim': False,
    }


def resolve_publication_location(item, run=None):
    """Require explicit assignment and a quote from this work's actual sources."""
    brief = item.brief or {}
    value = normalize_publication_location(brief.get('publication_location'))
    if value['mode'] == 'none':
        return value
    content = item.content or {}
    cited = set(content.get('source_ids') or brief.get('source_ids') or [])
    candidates = list(content.get('sources') or [])
    if run:
        candidates.extend(run.sources or [])
    sources = [source for source in candidates if isinstance(source, dict)
               and source.get('id') in cited]
    matching = [source for source in sources if isinstance(source, dict)
                and source.get('url') == value['content_source_url']]
    evidence = ''.join(value['content_evidence'].split())
    if not any(evidence in ''.join((str(source.get('title', '')) + str(source.get('text', ''))).split())
               for source in matching):
        raise ValueError('作品地点证据不在本条引用资料中，未自动添加地点')
    return value


def requested_location(payload):
    """Legacy prepared sessions keep their explicit city; new payloads use mode."""
    if 'publication_location' in payload:
        return normalize_publication_location(payload['publication_location'])
    if payload.get('requested_publication_city') == '北京':
        return {'mode': 'legacy_city', 'name': '北京市', 'city': '北京', 'country': 'CN',
                'address_match_terms': ['中国北京市']}
    if payload.get('requested_publication_city'):
        raise ValueError('旧作品地点尚未核验，未点击提交')
    return {'mode': 'none'}
