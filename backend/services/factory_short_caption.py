"""Brief Douyin descriptions: one hook, at most two topics, explicit AI label."""
import re

DOUYIN_CAPTION_LIMIT = 50
AI_LABEL = '内容由AI生成'


def compact_douyin_caption(variant):
    tags=[]
    for value in variant.get('tags') or []:
        tag=re.sub(r'[\s#＃]+','',str(value))
        if tag and len(tag)<=10 and tag not in tags:
            tags.append(tag)
        if len(tags)==2:
            break
    if not tags:
        tags=['AI科技']
    suffix=' '.join('#'+tag for tag in tags)
    available=DOUYIN_CAPTION_LIMIT-len(AI_LABEL)-len(suffix)-2
    candidates=[]
    for value in [variant.get('caption_short'),variant.get('caption')]:
        if not isinstance(value,str):continue
        for paragraph in value.splitlines():
            paragraph=re.sub(r'[#＃][^\s#＃]+','',paragraph).replace(AI_LABEL,'').strip()
            # A short source credit is part of the public caption, including
            # when it leads a news excerpt. Do not silently replace it with
            # the title and lose attribution.
            if not paragraph or paragraph.startswith(('AI辅助','http')):continue
            match=re.search(r'[。！？!?]',paragraph)
            candidates.append(paragraph[:match.end()] if match else paragraph)
            break
    candidates += [str(variant.get('title') or '').strip(),'这次AI新进展，你怎么看？']
    body=next((c for c in candidates if c and len(c)<=available),None)
    if body is None:
        tags=tags[:1];suffix='#'+tags[0];available=DOUYIN_CAPTION_LIMIT-len(AI_LABEL)-len(suffix)-2
        body=next(c for c in candidates if c and len(c)<=available)
    caption=body+' '+AI_LABEL
    if len((caption+' '+suffix).strip())>DOUYIN_CAPTION_LIMIT:
        raise ValueError('抖音发布文案、话题及AI说明合计超过50字')
    return caption,tags


def caption_text(caption,tags):
    # A single paragraph lets the official player collapse/expand naturally.
    # Manual hard breaks otherwise turn a few words into several tall rows.
    return re.sub(r'\s+', ' ', caption+' '+' '.join('#'+tag for tag in tags)).strip()
