"""Rolling follower targets and evidence-based employee scorecards."""
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo
from sqlalchemy import or_

from services.factory_release_plan import PLATFORM_LIMITS, video_platform_limits
from models.factory import FactoryAnalyticsSnapshot, FactoryConfig, FactoryGrowthPlan, FactoryItem, FactoryPublication, FactoryRun, FactoryWorkOrder
from services.factory_editorial import validate_follow_prompt
from services.factory_team import editor_id, editor_quotas
from agents.registry import EDITOR_IDS, DAILY_TARGET
from services.factory_editorial_policy import POLICY

WEEKS = [
    {"week": 1, "focus": "用真实故事吸引观众", "actions": ["比较不同开场的播放与评论", "记录能引起讨论的具体细节"], "decision": "只比较同一平台、相近发布时间的作品"},
    {"week": 2, "focus": "改善开场和叙事节奏", "actions": ["前几秒交代关键冲突", "根据评论补充观众想知道的现场细节"], "decision": "优先复测完播与关注同步提高的题材"},
    {"week": 3, "focus": "让观众有理由再来", "actions": ["从已核实的素材中找出后续故事", "用同系列不同内容测试关注意愿"], "decision": "素材不足时保留选题，避免重复画面"},
    {"week": 4, "focus": "复盘四周表现", "actions": ["对照两平台的播放与粉丝变化", "保留有证据支持的剪辑改进"], "decision": "数据不全时标记缺口，下一周继续跟进"},
]
RHYTHM = [
    {"time": "排期开工时", "owner": "老周 / 小探", "task": "按当次任务筛选有出处和真实画面的候选，安排三位剪辑师分工"},
    {"time": "制作过程中", "owner": "小文 / 三位剪辑师 / 小审", "task": "按步骤交接；脚本、素材对齐或时长不合格时有界返工"},
    {"time": "每30秒", "owner": "老周", "task": "巡检生产、内存、失败和不确定回执，更新问题责任人"},
    {"time": "每3天", "owner": "小数", "task": "核对抖音和快手官方统计，注明数据周期。每周一按已有记录更新目标"},
    {"time": "各平台发布时段", "owner": "小麦", "task": "核对标题、封面、署名与下载权限，按审核结果分平台保留回执。"},
    {"time": "每周三 / 周六 20:00（长视频规划）", "owner": "小麦 / 小影", "task": "B站保留每周2条6–10分钟专题规划；长视频制作流程就绪后也只交付人工发布包"},
    {"time": "22:30", "owner": "老周", "task": "生成当日事实日报、未解决问题、优化验收与明日安排"},
]
UPGRADES = {
    "director": "以回执、质量验收和增长差距调整任务；未解决问题明确负责人和下一步，不能只看完成数量。",
    "researcher": "每条选题附原始出处、事件日期、争议归属和可用画面；同一产品一天最多两个不同问题，论文先看方法与局限。",
    "researcher3": "给小影3交付原始报道、事件日期、逐字证据和画面需求；下载后的素材另记来源与可用时间窗，不把线索当作已到手视频。",
    "writer": "每条先写一句观众问题，正文给案例和边界；用实测语速修订约150秒，关注提醒不承诺不存在的下期。",
    "producer": "先画叙事分镜再选片；记录素材时间窗与使用记录，保留完整动作，关键术语出现时同步展示对应画面。",
    "reviewer": "区分脚本事实审核、素材描述对齐和成片技术检查；未进行逐帧语义验收不得写成已通过。",
    "publisher": "逐条交付标题、正文、话题、封面文字、钩子、AI说明、置顶评论及真实问题回复模板；提示用户核对历史提交，未经本人确认不记录已发布。",
    "analyst": "用同平台同周期比较，区分新增和净增、当前粉丝和累计统计；缺失数据不填0，不将账号整体涨粉归因给单条。",
}
UPGRADES["producer2"] = "每天2条科技传播视频，覆盖科技热点、机器人、AI落地和新装备；采用真实动态画面与对应口播，落实来源、时间码和历史画面去重。"
UPGRADES["producer3"] = "为自己负责的视频打磨开场、转折和结尾；热点画面标明事件出处与时间，不能靠无关镜头制造刺激。"
UPGRADES['engineer'] = '以可复现的故障、回归测试、代码提交和部署证据验收；不能通过隐藏失败或降低质量要求消除报警。'


def _delivery_policy(config=None):
    target = config.daily_target if config else DAILY_TARGET
    limits = video_platform_limits(config.platforms) if config else dict(PLATFORM_LIMITS)
    result = {"distribution_policy": POLICY, "shorts_per_day": target,
        "editor_quotas": editor_quotas(target), "max_short_submissions_per_day": min(target, sum(limits.values())),
        "short_seconds": 150, "delivery_mode": "scheduled",
        "platform_delivery_modes": {**dict.fromkeys(limits, "automated"), "bilibili": "manual"},
        "single_platform_per_original": True, "max_per_platform_per_day": 4, "platform_daily_limit": 4,
        "delivery_format": "one-zip-per-original", "daily_zip_target": target,
        "manual_platforms": ["xiaohongshu", "kuaishou"], "kuaishou_daily_limit": limits.get("kuaishou", 0), "platform_daily_limits": limits,
        "douyin_per_editor": None, "weekly_paper_target": 0, "weekly_paper_weekdays": [], "manual_originals_per_day": target,
        "account_automation_enabled": True, "automated_platforms": list(limits),
        "analytics_mode": "official_dashboard_every_three_days"}
    if config and config.owner_request_only:
        from services.factory_owner_workflow import POLICY as OWNER_POLICY
        result.update(distribution_policy=OWNER_POLICY, shorts_per_day=None, editor_quotas={},
                      max_short_submissions_per_day=None, delivery_mode='owner_preview',
                      single_platform_per_original=False, max_per_platform_per_day=None,
                      platform_daily_limit=None, daily_zip_target=None, manual_originals_per_day=None,
                      manual_platforms=[], platform_daily_limits={}, kuaishou_daily_limit=None,
                      approval_required=True, same_master_platforms=['douyin', 'kuaishou'])
    return result


def initialize(db):
    delivery = _delivery_policy(db.get(FactoryConfig, 1))
    plan = db.get(FactoryGrowthPlan, 1)
    if plan:
        delivery_policy = {**plan.policy, **delivery}
        delivery_policy.pop("platform_zip_quotas", None)
        if delivery_policy != plan.policy:
            plan.policy = delivery_policy
            db.commit()
        # Freeze each platform's first real baseline. A late account connection
        # starts its own complete four-week observation period.
        baselines = dict(plan.baselines)
        for platform, entry in baselines.items():
            if entry.get("followers") is not None:
                continue
            snapshot = db.query(FactoryAnalyticsSnapshot).filter_by(platform=platform, status="connected").order_by(FactoryAnalyticsSnapshot.id.desc()).first()
            followers = snapshot.data.get("metrics", {}).get("followers") if snapshot else None
            if followers is not None and datetime.utcnow() - snapshot.collected_at <= timedelta(hours=2):
                baselines[platform] = {"followers": followers, "snapshot_id": snapshot.id,
                    "observed_at": snapshot.collected_at.replace(tzinfo=timezone.utc).isoformat()}
        if baselines != plan.baselines:
            plan.baselines = baselines
            db.commit()
        return plan
    baselines = {}
    for platform in ("douyin", "xiaohongshu", "kuaishou", "bilibili"):
        snapshot = db.query(FactoryAnalyticsSnapshot).filter_by(platform=platform, status="connected").order_by(FactoryAnalyticsSnapshot.id.desc()).first()
        followers = snapshot.data.get("metrics", {}).get("followers") if snapshot else None
        baselines[platform] = {"followers": followers, "snapshot_id": snapshot.id if snapshot else None,
                               "observed_at": snapshot.collected_at.replace(tzinfo=timezone.utc).isoformat() if snapshot else None}
    plan = FactoryGrowthPlan(id=1, baselines=baselines, policy={"weeks": 4, "weekly_min": .05, "weekly_stretch": .10,
        **delivery,
        "bilibili": {"weekly_count": 2, "seconds_range": [360, 600],
        "weekdays": [2, 5], "publish_time": "20:00", "status": "awaiting_long_video_manual_delivery"}})
    db.add(plan); db.commit()
    return plan


def checkpoints(followers):
    if followers is None or followers <= 0:
        return []
    # These are projected paths, not measured weekly outcomes. Low-count
    # accounts may have no integer result inside the requested percentage band.
    low = high = int(followers)
    result = []
    for week in range(1, 5):
        low, high = math.ceil(low * 1.05), math.floor(high * 1.10)
        result.append({"week": week, "min_followers": low, "stretch_followers": high if high >= low else None})
    return result


def weekly_results(db, platform, baseline, now=None):
    now = now or datetime.utcnow()
    if baseline.get("followers") is None or not baseline.get("observed_at"):
        return []
    start = datetime.fromisoformat(baseline["observed_at"]).replace(tzinfo=None)
    points = [{"followers": baseline["followers"], "snapshot_id": baseline.get("snapshot_id"), "observed_at": baseline["observed_at"]}]
    results = []
    for week in range(1, 5):
        end = start + timedelta(weeks=week)
        point = None
        if now >= end:
            snapshots = db.query(FactoryAnalyticsSnapshot).filter(
                FactoryAnalyticsSnapshot.platform == platform, FactoryAnalyticsSnapshot.status == "connected",
                FactoryAnalyticsSnapshot.collected_at >= end - timedelta(minutes=45),
                FactoryAnalyticsSnapshot.collected_at <= end).order_by(FactoryAnalyticsSnapshot.collected_at.desc()).all()
            row = next((s for s in snapshots if s.data.get("metrics", {}).get("followers") is not None), None)
            if row:
                point = {"followers": row.data["metrics"]["followers"], "snapshot_id": row.id,
                         "observed_at": row.collected_at.replace(tzinfo=timezone.utc).isoformat()}
        prior = points[-1]
        growth = (point["followers"] / prior["followers"] - 1) * 100 if point and prior and prior["followers"] > 0 else None
        status = "not_due" if now < end else "missing_data" if growth is None else "above_stretch" if growth > 10 + 1e-8 else "met" if growth >= 5 - 1e-8 else "below_target"
        results.append({"week": week, "due_at": end.replace(tzinfo=timezone.utc).isoformat(), "status": status,
                        "start": prior, "end": point, "net_followers": point["followers"] - prior["followers"] if prior and point else None,
                        "growth_percent": round(growth, 2) if growth is not None else None})
        points.append(point)
    return results


def sync_work_orders(db, state, analytics, now):
    """Persist assignments and verify observable deliverables on every patrol."""
    from services.factory_owner_workflow import requested_only
    if requested_only(db):
        initialize(db)
        return  # Owner batches have explicit work orders, not synthetic daily quotas.
    plan = initialize(db)
    local = now.astimezone(ZoneInfo("Asia/Shanghai"))
    start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).replace(tzinfo=None)
    items = db.query(FactoryItem).filter(FactoryItem.status != "deferred", or_(
        (FactoryItem.created_at >= start) & (FactoryItem.created_at < start + timedelta(days=1)),
        FactoryItem.brief["distribution"]["day"].as_string() == local.date().isoformat())).all()
    runs = db.query(FactoryRun).filter(or_(FactoryRun.created_at >= start,
                                         FactoryRun.id.in_({i.run_id for i in items}))).all()
    daily_limit = plan.policy["shorts_per_day"]
    target = min(state["summary"]["target"] or daily_limit, daily_limit)
    quotas = editor_quotas(target)
    current_run_ids = {r.id for r in runs if r.settings_snapshot.get("target_duration_seconds") == 150}
    items = [i for i in items if next((r.settings_snapshot.get('production_kind','daily') for r in runs if r.id == i.run_id), 'daily') == 'daily']
    approved = [i for i in items if i.run_id in current_run_ids and i.review.get("approved") is True and i.content]
    ready = [i for i in items if i.status == "completed" and 135 <= float(i.media.get("duration", 0)) <= 165]
    delivery_jobs = db.query(FactoryPublication).filter(
        FactoryPublication.item_id.in_([i.id for i in ready]),
        FactoryPublication.action == 'publish').all() if ready else []
    delivered = sum(_handoff_complete(i, delivery_jobs) for i in ready)
    connected = sum(p.get("status") == "connected" for p in analytics["platforms"])
    specs = [
        ("researcher", "05:00", "选题与素材清单", f"至少{target}份有正文与出处的资料；优先中国国防科技、航空航天与国产装备的新进展，交付航母舰艇、飞机、无人系统等未用过的真实画面；国外新闻说明国内关联。交接实际原片宽高、日期及动作时间码，动态原片短边至少1080像素；按三位剪辑师的科技传播任务交接", min(sum(bool(s.get("url") and s.get("text")) for r in runs for s in r.sources), sum(len(r.plan.get("candidates", [])) for r in runs)), target),
        ("researcher3", "05:15", "给小影3交接海外人物及公司事件素材", "每条交接保留原文逐字证据、事件日期、画面需求；实际下载另记，不以线索数量冒充素材", sum(bool(i.brief.get("research_packet")) for i in items if i.run_id in current_run_ids and editor_id(i) == "producer3"), quotas["producer3"]),
        ("writer", "05:30", "完成约150秒口播脚本", "每条脚本独立审核通过，开头承诺与自然关注提醒进入正文", len(approved), target),
        ("reviewer", "05:50", "核验事实、分镜与成片技术结果", "脚本审核与素材描述审核通过，成片技术检查有记录；逐帧语义抽检另列待验收", sum(i.review.get("approved") is True and i.content.get("editorial_review", {}).get("approved") is True and bool(i.media.get("quality")) for i in ready), target),
        ("publisher", "22:15", f"交付{target}套成片和发布包", "按当前启用的视频排期提交。所有作品保留成片、封面、标题、正文、话题和AI声明。", delivered, target),
        ("analyst", "22:25", "整理人工提供的经营数据", "只用用户提供的官方统计或留存历史数据，标明数据日期、周期和缺失；不自动读取账号，等待人工数据时不编造增长", connected, 4),
        ("director", "22:30", "解决阻塞并提交当日管理日报", "问题明确责任人，日报包含实际结果、未完成项与明日安排", 0, 1),
    ]
    for index, owner in enumerate(EDITOR_IDS):
        assigned = [i for i in items if i.run_id in current_run_ids and editor_id(i) == owner]
        required = quotas[owner]
        if not required:
            old = db.get(FactoryWorkOrder, f'daily:{local.date()}:{owner}')
            if old:
                old.status = 'completed'
                old.title = '本批次无分配配额，不计成片交付'
                old.evidence = {'resolution':'按当前批次配额调整，未计为成片交付','done':0,'required':0,'checked_at':now.isoformat()}
            continue
        specs.insert(2 + index, (owner, "05:45", f"独立制作{required}条约150秒视频", "按本人配额交付，缺选题不能挪用其他岗位名额；成片实际135–165秒，保留脚本、配音、素材来源、分镜与审核记录",
                               sum(i in ready for i in assigned), required))
    for owner, clock, title, acceptance, count, required in specs:
        key = f"daily:{local.date()}:{owner}"
        order = db.get(FactoryWorkOrder, key)
        if not order:
            hour, minute = map(int, clock.split(":"))
            due = local.replace(hour=hour, minute=minute, second=0, microsecond=0).astimezone(timezone.utc).replace(tzinfo=None)
            order = FactoryWorkOrder(key=key, kind="daily", owner=owner, title=title, acceptance=acceptance, due_at=due)
            db.add(order)
        from models.factory import FactoryDailyReport
        if owner == "director":
            count = int(db.get(FactoryDailyReport, str(local.date())) is not None)
        order.title, order.acceptance = title, acceptance
        order.status = "completed" if required and count >= required else "in_progress" if count else "pending"
        order.evidence = {**(order.evidence or {}), "done": count, "required": required, "checked_at": now.isoformat()}
    planned_hooks = [i for i in items if i.run_id in current_run_ids and (i.status != "completed" or i.brief.get("engagement_plan"))]
    key = f"daily:{local.date()}:director-hooks"
    order = db.get(FactoryWorkOrder, key)
    if not order:
        order = FactoryWorkOrder(key=key, kind="improvement", owner="director", title="逐条确定开场钩子并检查兑现", acceptance="每条两版开场选一版，明确首镜头、正文答案和持续关注价值；小审通过后交剪辑，平台数据不足不得宣布实验成功", due_at=start + timedelta(hours=21, minutes=30))
        db.add(order)
    done = sum(bool(i.brief.get("engagement_plan")) for i in planned_hooks)
    order.status = "completed" if planned_hooks and done == len(planned_hooks) else "in_progress" if done else "pending"
    order.evidence = {"done": done, "required": len(planned_hooks), "checked_at": now.isoformat(), "measurement": "方案完成不等于涨粉达标；按同平台、同系列、同发布后时长比较实际留存与关注，缺少单条数据标记待采集"}
    # Incidents retain their own acceptance and disposition, independently of
    # daily output totals. A completed incident is not a completed video.
    for alert in state.get("alerts", []):
        key = alert.get("key")
        if not key:
            continue
        existing = db.get(FactoryWorkOrder, key)
        if existing:
            if existing.status != "completed":
                existing.title, existing.acceptance = alert["message"][:190], alert["next_action"]
                existing.evidence = {**existing.evidence, "blocker": alert["message"], "checked_at": now.isoformat()}
            continue
        db.add(FactoryWorkOrder(key=key, kind="issue", owner=alert.get("owner_id", "director"),
            title=alert["message"][:190], acceptance=alert["next_action"],
            due_at=now.astimezone(timezone.utc).replace(tzinfo=None) + timedelta(hours=2),
            status="blocked", evidence={"blocker": alert["message"], "item_id": alert.get("item_id"),
                                       'editor_id': alert.get('editor_id'), 'day': alert.get('day'), 'run_id': alert.get('run_id'),
                                       "checked_at": now.isoformat()}))
    for order in db.query(FactoryWorkOrder).filter(FactoryWorkOrder.kind == "issue", FactoryWorkOrder.status != "completed"):
        identifier = order.key.rsplit(":", 1)[-1]
        resolved = False
        if order.key.startswith("issue:production:"):
            item = db.get(FactoryItem, identifier)
            resolved = bool(item and item.status == "completed" and 135 <= float(item.media.get("duration", 0)) <= 165)
        elif order.key.startswith("issue:publication:"):
            job = db.get(FactoryPublication, identifier)
            resolved = bool(job and job.status == "submitted")
        elif order.key.startswith('issue:planning:'):
            run = db.get(FactoryRun, identifier)
            resolved = bool(run and run.status == 'completed' and run.completed_count >= run.target_count)
        elif order.key.startswith('issue:coverage:'):
            resolved = (order.evidence.get('day') == str(local.date())
                and sum(editor_id(item) == order.evidence.get('editor_id') for item in items) >= quotas.get(order.evidence.get('editor_id'), DAILY_TARGET))
        if resolved:
            order.status = "completed"
            order.evidence = {**order.evidence, "blocker": None,
                "resolution": ('已补齐岗位选题，成片仍须单独验收' if order.key.startswith('issue:coverage:')
                    else "原批次已完成，保留失败与恢复记录" if order.key.startswith('issue:planning:')
                    else "已取得约150秒成片" if order.key.startswith("issue:production:") else "已取得官方提交回执，公开状态仍以审核为准"),
                "checked_at": now.isoformat()}
    # Separate long-form work orders cannot enter the short-video release queue.
    beginning = plan.started_at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("Asia/Shanghai"))
    for offset in range(28):
        day = beginning + timedelta(days=offset)
        if day.weekday() not in plan.policy["bilibili"]["weekdays"]:
            continue
        due = day.replace(hour=20, minute=0, second=0, microsecond=0).astimezone(timezone.utc).replace(tzinfo=None)
        key = f"bilibili:{day.date()}"
        if db.get(FactoryWorkOrder, key):
            continue
        db.add(FactoryWorkOrder(key=key, kind="bilibili", owner="publisher", title="B站6–10分钟专题",
            acceptance="小探资料包→小文专题脚本→小影章节制作→小审验收→小麦交付人工发布包；实际360–600秒，发布由本人完成，有人工提供的数据后再复盘",
            due_at=due, status="blocked", evidence={"blocker": "长视频制作与B站投稿流程尚待联调", "seconds_range": [360, 600], "platform": "bilibili"}))
    db.commit()


def work_orders(db, now=None):
    now = now or datetime.utcnow()
    # Keep all of yesterday visible, including its 05:00 tasks after noon.
    local = now.replace(tzinfo=timezone.utc).astimezone(ZoneInfo('Asia/Shanghai'))
    cutoff = (local.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)).astimezone(timezone.utc).replace(tzinfo=None)
    rows = db.query(FactoryWorkOrder).filter(FactoryWorkOrder.kind != 'discipline',
        FactoryWorkOrder.evidence['owner_archived_at'].as_string().is_(None), or_(
        FactoryWorkOrder.due_at >= cutoff,
        (FactoryWorkOrder.kind == 'code_repair') & (FactoryWorkOrder.status != 'completed'))).order_by(FactoryWorkOrder.due_at).limit(100).all()
    return [{"key": r.key, "kind": r.kind, "owner": r.owner, "title": r.title, "acceptance": r.acceptance,
             "due_at": r.due_at.replace(tzinfo=timezone.utc).isoformat(), "status": r.status,
             "overdue": r.status not in {"completed", "cancelled", "canceled", "not_applicable", "expired"} and now > r.due_at, "evidence": r.evidence} for r in rows]


def record_director_demerit(db, *, decision_id, reason, evidence=None, now=None):
    """Record an explicit owner decision once; patrols never issue discipline."""
    if not decision_id or len(decision_id) > 65 or not reason.strip():
        raise ValueError('记过须有独立决定编号和明确原因')
    key = 'discipline:director:' + decision_id
    existing = db.get(FactoryWorkOrder, key)
    if existing:
        return existing
    now = now or datetime.utcnow()
    row = FactoryWorkOrder(key=key, kind='discipline', owner='director', title='用户决定：老周记过1次',
        acceptance='此记录仅确认用户记过决定；整改任务须另行验收，不据此虚报整改完成或臆定扣分。',
        status='completed', due_at=now, evidence={**(evidence or {}), 'reason': reason,
            'decision_source': 'explicit_owner_instruction', 'demerit_count': 1,
            'recorded_at': now.replace(tzinfo=timezone.utc).isoformat()})
    db.add(row)
    db.commit()
    return row


def accountability(db):
    query = db.query(FactoryWorkOrder).filter_by(kind='discipline', owner='director')
    rows = query.order_by(FactoryWorkOrder.created_at.desc()).limit(50).all()
    return {'demerit_count': query.count(), 'records': [
        {'key': row.key, 'reason': row.evidence.get('reason'), 'recorded_at': row.evidence.get('recorded_at'),
         'evidence': row.evidence, 'note': row.acceptance} for row in rows]}


def _score(name, weight, value, basis, denominator=None):
    return {"name": name, "weight": weight, "earned": round(weight * max(0, min(1, value)), 1) if value is not None else None,
            "basis": basis, "sample_count": denominator}


def _handoff_complete(item, jobs=()):
    """Accept official receipts for automated routes, local packages for manual ones."""
    from services.factory_schedule import _manual_package_ready
    from services.factory_media_cleanup import _receipt
    # Cleaning accepted media must not erase delivery credit; a receipt must
    # never turn an unfinished, unreviewed or technically failed work into one.
    if (item.status != 'completed' or (item.review or {}).get('approved') is not True
            or ((item.media or {}).get('quality') or {}).get('passed') is not True
            or (item.media or {}).get('publication_hold')):
        return False
    route = item.brief.get("distribution") or {}
    platform = route.get('platform')
    mode = route.get('delivery_mode')
    if mode is None:
        mode = 'automated' if platform in PLATFORM_LIMITS else 'manual'
    if mode == 'automated':
        return bool(platform in PLATFORM_LIMITS and any(
            job.item_id == item.id and job.platform == platform and _receipt(job, item)
            for job in jobs))
    if mode != 'manual':
        return False
    packages = item.packages or []
    if route.get('policy') in {POLICY, 'douyin-three-tracks-v2'}:
        from pathlib import Path
        return bool(item.media.get('archive_path') and Path(item.media['archive_path']).is_file()
            and all(_manual_package_ready(next((p for p in packages if p['platform'] == platform), None), platform, route)
                    for platform in ('xiaohongshu', 'kuaishou')))
    return (len(packages) == 1 and route.get('platform') is not None
            and _manual_package_ready(packages[0], route['platform'], route))


def scorecards(db, analytics):
    cutoff = datetime.utcnow() - timedelta(days=7)
    items = db.query(FactoryItem).filter(FactoryItem.created_at >= cutoff).all()
    written = [i for i in items if i.content and i.review.get("score") is not None]
    complete = [i for i in items if i.status == "completed"]
    # Receipt age is not delivery age: carried works retain their original evidence.
    jobs = db.query(FactoryPublication).filter(
        FactoryPublication.item_id.in_([i.id for i in complete]),
        FactoryPublication.action == "publish").all() if complete else []
    runs = {r.id: r for r in db.query(FactoryRun).filter(FactoryRun.created_at >= cutoff)}
    sources = {s["url"]: s for r in runs.values() for s in r.sources if s.get("url")}
    following = [i for i in items if i.content and runs.get(i.run_id) and runs[i.run_id].settings_snapshot.get("engagement_required")]
    follow_pass = 0
    for item in following:
        try:
            validate_follow_prompt(item.content); follow_pass += 1
        except (ValueError, TypeError, AttributeError):
            pass
    timed = [i for i in complete if runs.get(i.run_id) and runs[i.run_id].settings_snapshot.get("target_duration_seconds")]
    connected = [p for p in analytics["platforms"] if p["status"] == "connected"]
    ratio = lambda numerator, denominator: numerator / denominator if denominator else None
    pending = lambda name, weight: _score(name, weight, None, "缺少可核验数据，暂不评分")
    # Process liveness belongs in monitoring, not the director's performance
    # score. Require observable, due deliverables from the team instead.
    due_orders = db.query(FactoryWorkOrder).filter(FactoryWorkOrder.kind == 'daily',
        FactoryWorkOrder.owner != 'director', FactoryWorkOrder.due_at >= cutoff,
        FactoryWorkOrder.due_at <= datetime.utcnow()).all()
    accepted_orders = sum(row.status == 'completed' and bool(row.evidence.get('checked_at'))
        and type(row.evidence.get('done')) is int and type(row.evidence.get('required')) is int
        and row.evidence['required'] > 0 and row.evidence['done'] >= row.evidence['required'] for row in due_orders)
    data = {
        "director": [_score("团队任务交付验收", 20, ratio(accepted_orders, len(due_orders)),
                           "近7天已到期每日任务中，有实际数量与验收时间的完成比例；巡检在线不计工作成果", len(due_orders)),
                     pending("问题按期闭环", 30), pending("四平台周增长", 30), pending("日报准时交付", 20)],
        "researcher": [_score("来源可追溯", 30, ratio(sum(bool(s.get("fetched_at") and s.get("text")) for s in sources.values()), len(sources)), "来源地址、采集时间与实际正文齐全", len(sources)),
                       pending("热点相关性与原创角度", 25), pending("事实抽检", 30), pending("新增可用素材", 15)],
        "researcher3": [pending("原始事实抽检", 35), pending("素材对应与事件日期", 35), pending("交接及时性", 15), pending("新增可用镜头", 15)],
        "writer": [_score("独立脚本审核", 35, ratio(sum(float(i.review["score"]) for i in written), 100 * len(written)), "小审模型评分，不等于观众满意度", len(written)),
                   _score("开场与关注提醒合同", 20, ratio(follow_pass, len(following)), "程序检查原样进入完整口播", len(following)), pending("观众留存与关注", 45)],
        "producer": [_score("实际时长验收", 25, ratio(sum(abs(float(i.media.get("duration", 0)) - runs[i.run_id].settings_snapshot["target_duration_seconds"]) <= 15 for i in timed), len(timed)), "按成片时长核验，不按脚本宣称", len(timed)),
                     _score("素材描述对齐审核", 25, ratio(sum(i.content.get("editorial_review", {}).get("approved") is True for i in complete), len(complete)), "只代表口播与已核对素材描述的审核", len(complete)),
                     pending("成片逐帧语义与听感抽检", 30), pending("平台观看体验", 20)],
        "reviewer": [pending("事实抽检准确率", 40), pending("漏检与误拒复核", 30), pending("返工后质量改善", 30)],
        "publisher": [_score("完整交付验收率", 40, ratio(sum(_handoff_complete(i, jobs) for i in complete), len(complete)), "自动平台核对本作品本目标平台有效官方提交回执；人工模式核对完整文案和实际素材包，提交不等于公开发布", len(complete)),
                      pending("按时交付", 25), pending("互动模板质量", 20), pending("问题闭环", 15)],
        "analyst": [_score("平台数据覆盖", 40, len(connected) / 4, "四个平台中实际取得当前数据的平台数", 4),
                    _score("统计周期完整", 20, ratio(sum(bool(p.get("period", {}).get("start") and p.get("period", {}).get("end")) for p in connected), len(connected)), "核对每个平台周期", len(connected)),
                    pending("归因与实验结论质量", 25), pending("日报数据校验", 15)],
    }
    for owner in EDITOR_IDS:
        own_complete = [i for i in complete if editor_id(i) == owner]
        own_timed = [i for i in timed if editor_id(i) == owner]
        data[owner] = [_score("实际时长验收", 25, ratio(sum(abs(float(i.media.get("duration", 0)) - runs[i.run_id].settings_snapshot["target_duration_seconds"]) <= 15 for i in own_timed), len(own_timed)), "仅核验本人完成作品的实际时长", len(own_timed)),
                       _score("素材描述对齐审核", 25, ratio(sum(i.content.get("editorial_review", {}).get("approved") is True for i in own_complete), len(own_complete)), "仅核验本人的分镜审核结果，不等于成片逐帧验收", len(own_complete)),
                       pending("成片逐帧语义与听感抽检", 30), pending("平台观看体验", 20)]
    repairs = db.query(FactoryWorkOrder).filter(FactoryWorkOrder.kind == 'code_repair', FactoryWorkOrder.created_at >= cutoff).all()
    data['engineer'] = [
        _score('回归测试验收', 40, ratio(sum(r.evidence.get('tests_passed') is True for r in repairs), len(repairs)), '旧代码复现失败，修复后相关测试通过', len(repairs)),
        _score('代码复核与交付', 30, ratio(sum(r.evidence.get('pushed') is True and r.evidence.get('review', {}).get('approved') is True for r in repairs), len(repairs)), '独立复核及隐私检查通过后推送', len(repairs)),
        _score('服务部署验收', 30, ratio(sum(r.status == 'completed' and r.evidence.get('deployed') is True for r in repairs), len(repairs)), '不打断在途任务，刷新服务后核对运行状态', len(repairs)),
    ]
    return [{"agent_id": agent, "checks": checks, "earned": round(sum(c["earned"] or 0 for c in checks), 1),
             "measured_weight": sum(c["weight"] for c in checks if c["earned"] is not None),
             "total_score": round(sum(c["earned"] for c in checks), 1) if all(c["earned"] is not None for c in checks) else None,
             "improvement": UPGRADES[agent]} for agent, checks in data.items()]


def rolling_growth(db, platform, now):
    """Monday resets the goal using recorded samples only, without a new login."""
    tz = ZoneInfo("Asia/Shanghai")
    local = now.astimezone(tz)
    monday = (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)

    def utc_naive(value):
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    samples = db.query(FactoryAnalyticsSnapshot).filter(
        FactoryAnalyticsSnapshot.platform == platform, FactoryAnalyticsSnapshot.status == "connected",
        FactoryAnalyticsSnapshot.collected_at >= utc_naive(monday - timedelta(weeks=4)),
        FactoryAnalyticsSnapshot.collected_at <= utc_naive(local),
    ).order_by(FactoryAnalyticsSnapshot.collected_at, FactoryAnalyticsSnapshot.id).all()
    points = []
    for row in samples:
        value = (row.data.get("metrics") or {}).get("followers")
        if type(value) in (int, float) and math.isfinite(value) and value >= 0 and int(value) == value:
            points.append((row.collected_at.replace(tzinfo=timezone.utc).astimezone(tz), int(value)))

    weeks = []
    for delta in range(3, -1, -1):
        start = monday - timedelta(weeks=delta)
        end = start + timedelta(weeks=1)
        # A nearby preceding sample is fixed for the whole week. If the account
        # missed a review, use its first real reading in the week and disclose it.
        previous = [p for p in points if start - timedelta(days=3) <= p[0] <= start]
        during = [p for p in points if start <= p[0] < end]
        base = previous[-1] if previous else during[0] if during else None
        last = during[-1] if during else base if delta == 0 else None
        initial = base[1] if base else None
        current = last[1] if last else None
        minimum = (initial * 105 + 99) // 100 if initial else None
        stretch = (initial * 110 + 99) // 100 if initial else None
        diff = current - initial if current is not None and initial is not None else None
        weeks.append({"start": start.date().isoformat(), "end": (end - timedelta(days=1)).date().isoformat(),
                      "baseline": initial, "baseline_observed_at": base[0].isoformat() if base else None,
                      "current": current, "observed_at": last[0].isoformat() if last else None,
                      "minimum": minimum, "stretch": stretch, "change": diff,
                      "remaining": max(0, minimum - current) if minimum and current is not None else None,
                      "growth_percent": round(100 * diff / initial, 2) if initial and diff is not None and base != last else None})
    return {**weeks[-1], "platform": platform, "history": weeks[:-1]}


def overview(db, analytics):
    from services.factory_platform_policy import ANALYTICS_PLATFORMS
    plan = db.get(FactoryGrowthPlan, 1)
    if not plan:
        return None
    now = datetime.now(timezone.utc)
    targets = []
    for entry in analytics["platforms"]:
        if entry["platform"] not in ANALYTICS_PLATFORMS:
            continue
        target = rolling_growth(db, entry["platform"], now)
        target.update(status=entry.get("status"), next_check_at=entry.get("next_check_at"),
                      original_baseline=plan.baselines.get(entry["platform"], {}))
        targets.append(target)
    start = now.astimezone(ZoneInfo("Asia/Shanghai"))
    start = (start - timedelta(days=start.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    origin = plan.started_at.replace(tzinfo=timezone.utc).astimezone(start.tzinfo).date()
    first_monday = origin - timedelta(days=origin.weekday())
    current_focus = WEEKS[((start.date() - first_monday).days // 7) % len(WEEKS)]
    return {"start_at": start.isoformat(), "end_at": (start + timedelta(weeks=1)).isoformat(),
            "current_focus": current_focus,
            "objective": "抖音、快手每周增长 5%，冲刺 10%",
            "formula": "按北京时间每周一更新，目标人数向上取整。每 3 天核对一次数据。",
            "policy": plan.policy, "targets": targets, "weeks": WEEKS, "rhythm": RHYTHM,
            "scorecards": scorecards(db, analytics), "work_orders": work_orders(db),
            'accountability': accountability(db),
            "measurement_note": "周初取周一零点前 3 天内最近一次记录，缺失时采用本周首次实测。变化按标注的两次核对计算，只有一个记录时不计算增长率。平台近 7 天净增另列。",
            "score_note": "评分满分100。只列已核验分项，缺少数据的分项保留待评，不补0、不据此生成虚假总分；模型评分与平台实测分开。"}
