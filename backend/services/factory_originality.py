"""Conservative editorial hold for edits built entirely from one borrowed video.

This is an internal production rule, not a platform similarity threshold or
copyright clearance. Passing it never proves originality: original reporting,
analysis, attribution and permitted use still need editorial review.
"""
import json
from pathlib import Path

from services.factory_footage_history import _identity


def require_independent_news_edit(media):
    path = media.get('edl_path')
    if not path:
        if str(media.get('renderer_kind', '')).startswith('official_news_'):
            raise ValueError('暂缓提交：新闻节选缺少分镜来源记录，无法审核原创贡献')
        # Other media/history gates validate non-news and legacy renderers.
        return
    try:
        plan = json.loads(Path(path).read_text())
        if isinstance(plan, dict):
            plan = plan.get('shots')
        if not isinstance(plan, list) or not plan or any(not isinstance(s, dict) for s in plan):
            raise ValueError('invalid shots')
    except (OSError, TypeError, ValueError) as exc:
        raise ValueError('暂缓提交：分镜来源记录缺失或无效，无法审核原创贡献') from exc

    # This narrow guard catches a whole borrowed video with new voice/overlays.
    # Original paper pages, diagrams and other mixed visuals retain their own
    # existing evidence/quality gates; their presence is not an originality pass.
    if any(shot.get('kind') != 'official_video' for shot in plan):
        return
    groups = []
    for shot in plan:
        identities = set()
        digest = shot.get('source_sha256')
        if isinstance(digest, str) and digest:
            identities.add(('hash', digest))
        origin = _identity(shot.get('source_url'))
        if origin:
            identities.add(('url', origin))
        if not identities:
            raise ValueError('暂缓提交：原片缺少可核对的来源身份，不能用素材编号代替')
        # Different filenames/asset IDs/transcodes from one origin are still
        # one source. Merge both URL and hash links, including transitive links.
        separate = []
        for group in groups:
            if group & identities:
                identities |= group
            else:
                separate.append(group)
        groups = separate + [identities]
    if len(groups) == 1:
        raise ValueError('暂缓提交：全片画面来自同一条第三方原片，换配音、封面或字幕不足以通过本项目原创审核；请重做有独立叙事和实质分析的作品')
