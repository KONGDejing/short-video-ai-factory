"""Shared editorial direction and enforceable narration-to-picture contracts."""
import re


EVENT_HEADLINE_LIMIT = 20
EVENT_HEADLINE_INSTRUCTION = (
    f"日常科技短视频标题最多{EVENT_HEADLINE_LIMIT}个字符，采用陈述句。"
    "把具体人物、公司、产品或任务放前面，直接写已证实的动作、变化或结果。"
    "根据事实选用快讯、现场、结果或影响角度，句式自然轮换。开场钩子与正文可以提问。"
    "标题不能用问号、套话、猜测或未经证实的热度；匹配官方热点时写清同一事件。"
)
_TITLE_QUESTION = re.compile(
    r"[？?]|为什么|为何|为啥|怎么|如何|是不是|能否|能不能|会不会|要不要|"
    r"谁来|谁在|谁能|谁说了算|算不算|(?:什么|吗|呢)[。！!…]*$"
)


def validate_event_headline(value):
    title = value.strip() if isinstance(value, str) else ""
    if not title or len(title) > EVENT_HEADLINE_LIMIT or "\n" in title or "\r" in title:
        raise ValueError(f"标题需要一行文字，最多{EVENT_HEADLINE_LIMIT}个字符")
    if _TITLE_QUESTION.search(title):
        raise ValueError("标题请改成明确陈述，写清具体对象和已发生的动作或结果。开场口播可以提问")
    return title


STRATEGY = {
    "objective": "打造有辨识度的 AI 个人IP，持续增长真实关注者",
    "positioning": "AI 科技宣传员",
    "audience_promise": "茶余饭后听个趣事，看完能给朋友讲明白一项中国科技的新进展。",
    "story_voice": (
        "面向刷视频放松的普通人。像跟朋友聊天，从现场一个好玩的细节或反差切入，"
        "跟着真实画面讲清一件观众能转述的科技事实。优先用动作和日常比喻解释术语。"
        "笑点可以来自自嘲、轻松的讽刺或前后照应。给包袱留半拍，让镜头揭晓答案，字幕别提前泄底。"
        "每期换切口，别硬套口头禅。区分事实、当事方说法和个人感想，不能编造引语、成绩或排名。"
        "遇到伤亡、灾难和纪念场面收住玩笑，尊重当事人。用户明确指定的语气优先。"
    ),
    "editorial_priority": "以中国国防科技、航空航天与国产装备进展为选题主线，优先航母与舰艇、飞机与航展装备、无人系统和真实试验。开场展示本次新增的真实动作，讲清具体突破、用途与阶段，区分样机、试验和正式应用。降低与国内观众关系不大的海外资讯比例；国外重大事件需要讲清与中国产业、科技进步或日常生活的具体联系，用户明确指定的选题保留。三位剪辑师均执行，不设置论文专岗。同一事件有新事实才跟进，禁止重复旧片段。播放与点赞优势目前来自用户反馈，结合同平台、同发布时长的完播、互动和关注数据复盘，不虚构数值或断言因果。",
    "series": ["大模型进化观察", "算力与芯片讲明白", "端侧AI与硬件", "科技圈有意思", "科技争议看证据", "科技贸易与产业", "逛懂科技展会", "具身智能观察", "AI真实落地", "无人驾驶与低空", "航天科技进展"],
    "video_structure": "约150秒，三位剪辑师均用真实动态画面做科技传播，围绕本条成果、场景或事件独立叙事，解释进展与影响。每条兑现开场承诺，结尾自然提醒关注，沿用当前选定音色，不制作论文专刊或套用PPT结构。",
    "material_policy": "先对照全部历史作品排除已讲过的事件与演示，再核对资料并写完整约150秒口播，逐句匹配新画面。同一视频内部及不同作品之间均禁止重复源片段，用过的原片整体排除；换标题、改模型名、裁切、放大、转码不能算新内容。素材不足须补充新原片或更换选题，不得循环、冻结或复用旧片凑产量。论文讲解必须展示对应论文的原文和图表，不能用其他研究背景或AI生成画面替代论文证据。仅用户明确要求同一成片跨平台投稿时允许沿用该成片，不计为新原创。",
    "original_reporting_policy": "先形成独立问题、事实梳理与实质分析，再选有明确使用依据的必要引用片段。来源标注、配音和多素材拼接不等于原创；全片使用同一条第三方原片的新闻节选不自动发布。公开可看不等于已获授权，具体素材须核实使用依据。真实画面与原创图解准确对应，不用无关素材凑来源数量，不靠变速、镜像或遮挡水印规避审核。",
    "primary_metrics": ["净增粉丝", "关注转化"],
    "diagnostic_metrics": ["开头留存", "完播率", "收藏与有效评论"],
    "measurement_status": "partial",
    "measurement_note": "以运营看板的实际接入状态、统计周期与采集时间为准；不以产量或提交次数推断涨粉效果。",
    "experiment": "同一内容系列只改变一个因素（如开场方式），取得同口径真实数据后再决定是否扩大使用。",
}


def validate_follow_prompt(content):
    script = content.get("script", "")
    hook = content.get("hook")
    prompt = content.get("follow_prompt")
    value = content.get("follow_value")
    if not isinstance(hook, str) or not hook.strip() or not script.startswith(hook):
        raise ValueError("开场hook必须是完整口播的原样开头")
    if not isinstance(prompt, str) or not 8 <= len(prompt) <= 55 or "关注" not in prompt:
        raise ValueError("需要8–55字自然关注提醒follow_prompt，说明持续关注的价值")
    if not script.rstrip().endswith(prompt) or script.count(prompt) != 1:
        raise ValueError("关注提醒须原样融入完整口播结尾，且只出现一次")
    if not isinstance(value, str) or not 6 <= len(value) <= 60:
        raise ValueError("follow_value需要说明这个账号将持续提供的具体价值")
    return {"hook": hook, "follow_prompt": prompt, "follow_value": value}


def validate_engagement_plan(plan, sources):
    if not isinstance(plan, dict):
        raise ValueError("老周尚未交付本条开场与关注方案")
    hooks = plan.get("hooks")
    if not isinstance(hooks, list) or len(hooks) != 2 or any(not isinstance(h, str) or not 8 <= len(h.strip()) <= 40 for h in hooks) or hooks[0] == hooks[1]:
        raise ValueError("需要两个不同且具体的8–40字开场备选")
    if type(plan.get("selected")) is not int or plan["selected"] not in (0, 1):
        raise ValueError("老周必须明确选择一个开场")
    for key in ("viewer_value", "payoff", "opening_visual", "follow_value", "experiment"):
        if not isinstance(plan.get(key), str) or not 6 <= len(plan[key].strip()) <= 300:
            raise ValueError("开场方案缺少具体的" + key)
    known = {s["id"] for s in sources}
    ids = plan.get("source_ids")
    if not isinstance(ids, list) or not ids or any(not isinstance(s, str) or s not in known for s in ids):
        raise ValueError("开场方案必须引用已取得的真实来源")
    return plan


def validate_engagement_delivery(content, plan):
    validate_follow_prompt(content)
    if content["hook"] != plan["hooks"][plan["selected"]]:
        raise ValueError("口播未采用老周确定的开场，需要交回修改")
    answer = content.get("payoff_excerpt")
    if not isinstance(answer, str) or len(answer.strip()) < 12 or answer not in content["script"][len(content["hook"]):-len(content["follow_prompt"])]:
        raise ValueError("必须标出正文如何兑现开场承诺，由小审核对，不能只写关注提醒")


def validate_editorial_scenes(script, scenes, assets):
    """Require ordered, complete narration and explicit, justified asset choices.

    This checks coverage, not visual semantics. A separate editorial review of
    the source descriptions is required before rendering.
    """
    if not isinstance(scenes, list) or not 2 <= len(scenes) <= 18:
        raise ValueError("需要2–18段完整口播分镜")
    known = {a["id"] for a in assets}
    cursor, selected = 0, set()
    substantive = lambda value: re.search(r"[\w\u4e00-\u9fff]", value)
    for scene in scenes:
        if not isinstance(scene, dict):
            raise ValueError("分镜格式无效")
        anchor = scene.get("narration_exact")
        if not isinstance(anchor, str) or not anchor.strip():
            raise ValueError("每段分镜需要原样口播")
        start = script.find(anchor, cursor)
        if start < 0 or substantive(script[cursor:start]):
            raise ValueError("分镜必须按顺序覆盖完整口播，不得遗漏、重写或重复句子")
        cursor = start + len(anchor)
        ids = scene.get("asset_ids")
        if not isinstance(ids, list) or not ids or any(not isinstance(a, str) or a not in known for a in ids):
            raise ValueError("分镜必须明确引用已提供的素材")
        if not isinstance(scene.get("match_reason"), str) or not scene["match_reason"].strip():
            raise ValueError("每段分镜需要解释画面与这段口播的关系")
        selected.update(ids)
    if substantive(script[cursor:]):
        raise ValueError("分镜未覆盖结尾口播")
    if len(selected) < 3:
        raise ValueError("至少选择3段不同的动态演示")
    return scenes
