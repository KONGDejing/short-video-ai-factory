"""Normalize only the authenticated creator's observed work-list responses."""
from services.factory_work_metrics_sources import _work

WORK_PAGES = {
    'douyin': 'https://creator.douyin.com/creator-micro/content/manage',
    'kuaishou': 'https://cp.kuaishou.com/article/manage/video',
}
WORK_PATHS = {
    'douyin': '/web/api/creator/item/list',
    'kuaishou': '/rest/cp/works/v2/video/pc/photo/list',
}


def count(value):
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    return value if type(value) is int and value >= 0 else None


def percentage(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return round(result * 100, 4) if 0 <= result <= 1 else None
    except (ValueError, TypeError):
        return None


def normalize_works(platform, payload):
    key, success = ('status_code', 0) if platform == 'douyin' else ('result', 1)
    if type(payload.get(key)) is not int or payload[key] != success:
        raise ValueError('未取得官方作品列表')
    rows = payload.get('items') if platform == 'douyin' else payload.get('data', {}).get('list')
    if not isinstance(rows, list):
        raise ValueError('官方作品列表字段缺失')
    works = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if platform == 'douyin':
            stats = row.get('metrics') or {}
            work = _work(row.get('id'), row.get('description'), count(row.get('create_time')),
                         **{name: count(stats.get(field)) for name, field in {
                             'views': 'view_count', 'likes': 'like_count', 'comments': 'comment_count',
                             'shares': 'share_count', 'saves': 'favorite_count',
                             'new_followers': 'subscribe_count'}.items()})
            if work:
                work['completion_rate'] = percentage(stats.get('completion_rate'))
        else:
            timestamp = count(row.get('uploadTime'))
            work = _work(row.get('workId'), row.get('title'), timestamp // 1000 if timestamp else None,
                         views=count(row.get('playCount')), likes=count(row.get('likeCount')),
                         comments=count(row.get('commentCount')), new_followers=None)
        if work:
            works.append(work)
    if rows and not works:
        raise ValueError('官方作品列表无法解析，保留上次数据')
    return works
