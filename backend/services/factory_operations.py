"""Persistent director patrol and daily factual reports, separate from rendering."""
from datetime import datetime, timedelta, timezone
import fcntl
import json
import logging
from pathlib import Path
import time
from zoneinfo import ZoneInfo
from sqlalchemy import or_

from database import SessionLocal, init_db
from models.factory import FactoryAnalyticsSnapshot, FactoryConfig, FactoryDailyReport, FactoryEvent, FactoryItem, FactoryPublication, FactoryRelease, FactoryRun, FactoryWorkOrder
from agents.registry import AGENTS, DAILY_TARGET
from services import factory_analytics, factory_work_metrics
from services.factory_resources import memory_state
from services.factory_platform_policy import analytics_enabled
from services.factory_release_plan import scheduled_times

PRIVATE = Path(__file__).resolve().parents[2] / ".runtime/operations"
ASSIGNMENTS = {
    "director": "检查产量、质量、平台回执与阻塞；安排返工并在22:30汇报",
    "researcher": "每日主动追踪通用大模型，覆盖机器人、算力、端侧芯片、应用、论文与产业动态的一手证据，明确题材和素材缺口",
    "researcher3": "专门为小影3核对海外AI人物及公司重大新闻、公开言论和争议；按50人观察池及国内七家范围交接日期、证据与真实画面",
    "writer": "围绕一个问题写约150秒讲解；兑现开场承诺，结尾自然提醒关注",
    "producer": "讲解最新科技成果与AI真实落地、试验场景，以对应动态实拍为主配必要动画与AI示意，科技感强，口播与镜头对齐",
    "producer2": "每天独立制作2条科技传播视频，覆盖科技热点、机器人、AI落地与新装备，以真实动态画面配合口播，记录来源与片段时间码",
    "producer3": "独立完成分配的视频，重点打磨热点故事与剪辑节奏，核对事件画面和口播",
    "reviewer": "核查事实与观点边界、画面证据、完整口播和实际成片时长",
    "publisher": "按当前启用排期提交抖音4条、快手3条，核对AI声明和平台回执",
    "analyst": "轮询已授权的作品数据，按各平台同龄作品播放比较题材，每轮向老周提供选题依据",
    "engineer": "修复真实程序故障；复现、修改、测试、独立复核、推送和服务验证，保留完整处理证据",
}


def stamp(value):
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def overview(db, now=None):
    now = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("Asia/Shanghai"))
    config = db.get(FactoryConfig, 1)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).replace(tzinfo=None)
    today_events = db.query(FactoryEvent).filter(FactoryEvent.created_at >= start).order_by(FactoryEvent.id.desc()).limit(150).all()
    assignments = []
    for agent in AGENTS:
        last = db.query(FactoryEvent).filter(FactoryEvent.created_at >= start, FactoryEvent.agent_id == agent["id"],
            FactoryEvent.stage.notin_(["model_call", "model_retry"])).order_by(FactoryEvent.id.desc()).first()
        assignments.append({"agent_id": agent["id"], "name": agent["name"], "role": agent["role"],
                            "assignment": ASSIGNMENTS[agent["id"]], "last_progress": last.message if last else "今日尚无执行记录",
                            "last_status": last.status if last else "pending", "updated_at": stamp(last.created_at) if last else None})
    active = db.query(FactoryRun).filter(FactoryRun.active_slot.isnot(None)).first()
    alerts = []
    if active and active.status == "paused_memory":
        alerts.append({"owner": "老周", "message": "生产因内存保护暂停，保存进度等待恢复", "next_action": "检查当前内存后恢复原批次"})
    elif active and (datetime.utcnow() - active.heartbeat_at).total_seconds() > 600:
        alerts.append({"owner": "老周", "message": "生产心跳超过10分钟未更新", "next_action": "由生产调度器检查原任务并恢复，保留已有交付"})
    uncertain = db.query(FactoryPublication).filter_by(action="publish", status="failed").all()
    for job in uncertain:
        if job.result.get("submission_uncertain"):
            alerts.append({"key": "issue:publication:" + job.id, "owner_id": "publisher", "owner": "小麦", "platform": job.platform, "item_id": job.item_id,
                           "message": job.result.get("message", "提交结果待核对"), "next_action": ("在抖音官方窗口完成要求的本人验证，并核对该作品是否已接收；保留不确定记录，不重复提交" if job.platform == "douyin" else "请本人在官方作品列表人工核对，已上传或审核中不要重复提交；工厂不自动访问该账号")})
    items = db.query(FactoryItem).filter(FactoryItem.status != "deferred", or_(
        (FactoryItem.created_at >= start) & (FactoryItem.created_at < start + timedelta(days=1)),
        FactoryItem.brief["distribution"]["day"].as_string() == now.date().isoformat())).all()
    # An unassigned editor has no failed item to trigger the old incident path.
    # Surface that production gap explicitly after the morning planning window.
    from services.factory_editorial_policy import POLICY, EDITOR_IDS
    from services.factory_team import editor_id, editor_quotas
    day_runs = db.query(FactoryRun).filter(or_(
        (FactoryRun.created_at >= start) & (FactoryRun.created_at < start + timedelta(days=1)),
        FactoryRun.id.in_({i.run_id for i in items}))).all()
    from services.factory_management_followup import planning_failure_alerts, day_delivery
    alerts.extend(planning_failure_alerts(db, day_runs))
    owner_mode = bool(config and config.owner_request_only)
    daily_ids = {r.id for r in day_runs if r.settings_snapshot.get('production_kind','daily')
                 == ('owner_requested' if owner_mode else 'daily') and r.status != 'cancelled'}
    items = [i for i in items if i.run_id in daily_ids]
    current_runs = {r.id for r in day_runs if r.settings_snapshot.get('distribution_policy') == POLICY
                    and r.settings_snapshot.get('production_kind','daily') == 'daily'
                    and r.target_count in {6, DAILY_TARGET} and r.status in {'partial', 'failed', 'completed'}}
    if now.hour >= 6 and current_runs:
        batch_target = max(r.target_count for r in day_runs if r.id in current_runs)
        for owner, required in editor_quotas(batch_target).items():
            if not required:
                continue
            assigned = sum(i.run_id in current_runs and editor_id(i) == owner for i in items)
            if assigned < required:
                name = next(a['name'] for a in AGENTS if a['id'] == owner)
                alerts.append({'key': f'issue:coverage:{now.date()}:{owner}', 'owner_id': 'director',
                    'owner': f'老周 / {name}', 'editor_id': owner, 'day': str(now.date()),
                    'message': f'{name}尚缺{required-assigned}条选题任务，不能以其他岗位产量代替',
                    'next_action': '老周安排对应研究员补齐原始来源与可用画面，再分派独立选题；不足须主动汇报，不能拿旧样片算今日原创'})
    for item in items:
        incident = db.get(FactoryWorkOrder, "issue:production:" + item.id)
        recovering = bool(incident and incident.status != "completed" and item.status not in {"completed", "failed"})
        if item.status == "failed" or recovering:
            from services.factory_team import editor_id
            owner = editor_id(item)
            name = next(a["name"] for a in AGENTS if a["id"] == owner)
            alerts.append({"key": "issue:production:" + item.id, "owner_id": owner, "owner": f"老周 / 小探 / {name}", "item_id": item.id,
                           "message": f"{'正在重制' if recovering else '制作未完成'}：{item.brief.get('title', '待定选题')}；{item.error or '等待实际成片验收'}",
                           "next_action": ("先恢复已配置的模型服务或接入可用模型，再继续原批次；平台审核不阻塞制作" if "额度不足" in (item.error or "") or "授权未通过" in (item.error or "") else "制作任务已恢复，成片通过实际时长与质量验收后才关闭问题" if recovering else "先补齐来源与画面；无合适素材则更换有依据的选题，保留失败记录，不用旧短片补量")})
    # Closing an incident does not change its original failed production/job or
    # turn an abandoned version into a published video. Keep the disposition visible.
    resolved_issues, pending = [], []
    for alert in alerts:
        order = db.get(FactoryWorkOrder, alert["key"]) if alert.get("key") else None
        if order and order.status == "completed" and order.evidence.get("resolution") and order.evidence.get("checked_at"):
            resolved_issues.append({**alert, "resolution": order.evidence})
        else:
            pending.append(alert)
    alerts = pending
    from services.factory_schedule import nominal_time
    slots = db.query(FactoryRelease).filter(nominal_time() >= start, nominal_time() < start + timedelta(days=1), FactoryRelease.status != "cancelled").all()
    metrics = factory_analytics.overview(db)
    connected = [p["platform"] for p in metrics["platforms"] if p["status"] == "connected"]
    long_ready = sum(i.status == "completed" and 135 <= float(i.media.get("duration", 0)) <= 165 for i in items)
    follow_ready = sum(i.status == "completed" and bool(i.content.get("follow_prompt")) for i in items)
    improvements = [
        {"name": "自然关注提醒进入口播", "owner": "小文 / 小审", "status": "已有成片验证" if follow_ready else "待成片验证", "evidence": f"今日{follow_ready}条已完成作品含关注提醒"},
        {"name": "约2分30秒内容与实际时长", "owner": "小影 / 小审", "status": "已有成片验证" if long_ready else "待样片验收", "evidence": f"今日{long_ready}条成片达到135–165秒"},
        {"name": "四个平台运营数据", "owner": "小数", "status": "已接入" if len(connected) == 4 else "部分接入", "evidence": f"{len(connected)}/4个平台取得当前官方数据"},
        {"name": "评论读取与回复", "owner": "小麦", "status": "人工核对", "evidence": "本次自动化范围为短视频上传与提交，评论由本人查看与回复"},
    ]
    completed = sum(i.status == "completed" for i in items)
    result = {"day": now.date().isoformat(), "assignments": assignments, "alerts": alerts, "resolved_issues": resolved_issues,
              "improvements": improvements, "report_time": "22:30", "timezone": "Asia/Shanghai",
              "summary": {"completed": completed, "target": (sum(r.target_count for r in day_runs if r.id in daily_ids)
                          if owner_mode else config.daily_target if config else DAILY_TARGET),
                          "publish_target": 0 if owner_mode else len(scheduled_times(config)) if config else 4,
                          "owner_request_only": owner_mode,
                          "scheduled_slots": len(slots), "ready_150_seconds": long_ready,
                          "fully_submitted_slots": sum(s.status == "submitted" for s in slots),
                          "failed_items": sum(i.status == "failed" for i in items)},
              "monitoring": {"interval_seconds": 30, "last_patrol_at": None},
              "activity": [{"name": next((a["name"] for a in AGENTS if a["id"] == e.agent_id), e.agent_id),
                            "stage": e.stage, "status": e.status, "message": e.message, "at": stamp(e.created_at)}
                           for e in today_events if e.stage not in {"model_call", "model_retry"}][:16]}
    try:
        result["monitoring"].update(json.loads((PRIVATE / "heartbeat.json").read_text()))
    except (OSError, ValueError):
        pass
    reports = db.query(FactoryDailyReport).order_by(FactoryDailyReport.day.desc()).limit(7).all()
    result["reports"] = [{"day": r.day, "created_at": stamp(r.created_at), **r.data} for r in reports]
    from services.factory_management import overview as management_overview
    from services.factory_breaking_news import overview as breaking_overview
    result["management"] = management_overview(db, metrics)
    result['breaking_news'] = breaking_overview(db)
    result['actual_delivery'] = day_delivery(db, str(now.date()))
    return result


def patrol(db, now=None):
    now = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    state = overview(db, now)
    from services.factory_management import sync_work_orders
    sync_work_orders(db, state, factory_analytics.overview(db), now)
    from services.factory_management_followup import reconcile_daily_followup
    state['delivery_days'] = reconcile_daily_followup(db, now)
    from services.factory_management import overview as management_overview
    state['management'] = management_overview(db, factory_analytics.overview(db))
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = {"last_patrol_at": now.isoformat(), "open_alerts": len(state["alerts"]), "status": "running"}
    temp = PRIVATE / "heartbeat.tmp"
    temp.write_text(json.dumps(data, ensure_ascii=False)); temp.chmod(0o600)
    temp.replace(PRIVATE / "heartbeat.json")
    if now.strftime("%H:%M") >= "22:30" and not db.get(FactoryDailyReport, now.date().isoformat()):
        db.add(FactoryDailyReport(day=now.date().isoformat(), data={
            "basis": "系统按实际任务、官方回执和平台数据生成的事实日报",
            "summary": state["summary"], "assignments": state["assignments"], "alerts": state["alerts"],
            "improvements": state["improvements"], "analytics": factory_analytics.overview(db),
            'work_metrics': factory_work_metrics.overview(db),
            "management": state.get("management"),
            "tomorrow": ["小探补充有出处的热点与可用素材，避免同一事实换标题重复生产", "小文与小影按150秒标准制作，小审核验实际成片", "小麦处理未确认回执，小数对照同周期平台数据再提出优化"]}))
        db.commit()
    return state


def serve():
    init_db()
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (PRIVATE / "patrol.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            try:
                with SessionLocal() as db:
                    patrol(db)
                    if not memory_state()['blocked']:
                        factory_work_metrics.collect_due(db)
                    for platform in ("douyin", "xiaohongshu", "kuaishou", "bilibili"):
                        if not analytics_enabled(platform):
                            continue
                        last = db.query(FactoryAnalyticsSnapshot).filter_by(platform=platform).order_by(FactoryAnalyticsSnapshot.id.desc()).first()
                        if last and datetime.utcnow() - last.collected_at < timedelta(minutes=30):
                            continue
                        if memory_state()["blocked"]:
                            break
                        try:
                            data = factory_analytics.capture(platform)
                        except Exception as exc:
                            data = {"status": "unavailable", "message": f"官方数据采集未完成（{type(exc).__name__}），保留上次数据并标记过期"}
                        factory_analytics.save_snapshot(db, platform, data)
                        patrol(db)
            except Exception as exc:
                logging.exception("Director patrol failed; retained last state")
                try:
                    from services.factory_code_repair import report_exception
                    report_exception(exc, '老周管理巡检')
                except Exception:
                    logging.error('Could not persist code repair; retained application error log')
            time.sleep(30)


if __name__ == "__main__":
    serve()
