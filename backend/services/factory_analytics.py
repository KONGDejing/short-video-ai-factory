"""Read official dashboards in separate tabs; store normalized counts, never cookies."""
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from models.factory import FactoryAnalyticsSnapshot, FactoryPublication, FactoryWorkMetricsSnapshot
from services.factory_platform_policy import analytics_enabled, analytics_state, ANALYTICS_PLATFORMS, ANALYTICS_INTERVAL_DAYS

ROOT = Path(__file__).resolve().parents[2]
REVIEW_INTERVAL = timedelta(days=ANALYTICS_INTERVAL_DAYS)
PORTALS = {
    "xiaohongshu": ("https://creator.xiaohongshu.com/new/home", ".runtime/xiaohongshu-session/DevToolsActivePort"),
    "douyin": ("https://creator.douyin.com/creator-micro/home", ".runtime/creator-connectors/douyin/profile/DevToolsActivePort"),
    "kuaishou": ("https://cp.kuaishou.com/profile", ".runtime/creator-connectors/kuaishou/profile/DevToolsActivePort"),
    "bilibili": ("https://member.bilibili.com/platform/fans/manage", ".runtime/creator-connectors/bilibili/profile/DevToolsActivePort"),
}
PATHS = {
    "xiaohongshu": {"/api/galaxy/v2/creator/datacenter/account/base": "overview", "/api/galaxy/creator/home/personal_info": "profile"},
    "douyin": {"/aweme/janus/creator/data/overview/all/": "overview", "/aweme/v1/creator/user/info/": "profile"},
    "kuaishou": {"/rest/cp/creator/analysis/pc/home/author/overview": "overview", "/rest/cp/creator/pc/home/userInfo": "profile"},
    "bilibili": {"/x/relation/followers": "overview", "/x/web-interface/nav": "profile"},
}
METRICS = {"followers": "当前粉丝", "new_followers": "新增关注", "lost_followers": "取消关注", "net_followers": "净增粉丝",
           "views": "播放 / 观看", "impressions": "曝光", "profile_views": "主页访问", "likes": "点赞", "comments": "评论",
           "shares": "分享", "saves": "收藏", "completion_rate": "完播率", "follow_conversion_rate": "主页关注转化率（平台口径）"}


def number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def _day_ms(value):
    return datetime.fromtimestamp(float(value) / 1000, ZoneInfo("Asia/Shanghai")).date().isoformat()


def normalize(platform, responses, body=""):
    """Only observed account overview fields; missing values stay null."""
    raw = responses.get("overview", {})
    profile = responses.get("profile", {})
    metrics = dict.fromkeys(METRICS)
    period, daily = {}, []
    if platform == "xiaohongshu":
        if raw.get("success") is not True or not raw.get("data", {}).get("seven"):
            raise ValueError("未取得小红书官方近7日统计")
        data = raw["data"]["seven"]
        mapping = {"views": "view_count", "impressions": "impl_count", "profile_views": "home_view_count", "likes": "like_count",
                   "comments": "comment_count", "shares": "share_count", "saves": "collect_count", "new_followers": "rise_fans_count",
                   "lost_followers": "loss_fans_count", "net_followers": "net_rise_fans_count", "completion_rate": "video_full_view_rate",
                   "follow_conversion_rate": "home_conversion_rise_fans_rate"}
        metrics.update({k: number(data.get(v)) for k, v in mapping.items()})
        if profile.get("success") is True:
            metrics["followers"] = number(profile.get("data", {}).get("fans_count"))
        if data.get("begin_time") and data.get("end_time"):
            period = {"start": _day_ms(data["begin_time"]), "end": _day_ms(data["end_time"])}
        for row in data.get("view_list", []):
            if row.get("date"):
                daily.append({"date": _day_ms(row["date"]), "views": number(row.get("count"))})
    elif platform == "kuaishou":
        if type(raw.get("result")) is not int or raw["result"] != 1 or "basicData" not in raw.get("data", {}):
            raise ValueError("未取得快手官方近7日统计")
        rows = {r.get("tab"): r for r in raw["data"]["basicData"]}
        mapping = {"PLAY": "views", "LIKE": "likes", "PURE_INCREASE_FAN": "net_followers", "COMMENT": "comments", "SHARE": "shares", "COMPLETE_RATIO": "completion_rate"}
        for tab, key in mapping.items():
            metrics[key] = number(rows.get(tab, {}).get("sumCount"))
        if metrics["completion_rate"] is not None:
            metrics["completion_rate"] *= 100
        if type(profile.get("result")) is int and profile["result"] == 1:
            metrics["followers"] = number(profile.get("data", {}).get("coreUserInfo", {}).get("fansNum"))
        for row in rows.get("PLAY", {}).get("trendData", []):
            day = str(row.get("date", ""))
            if re.fullmatch(r"\d{8}", day):
                daily.append({"date": f"{day[:4]}-{day[4:6]}-{day[6:]}", "views": number(row.get("count"))})
        if daily:
            period = {"start": min(r["date"] for r in daily), "end": max(r["date"] for r in daily)}
    elif platform == "douyin":
        if type(raw.get("status_code")) is not int or raw["status_code"] != 0 or not raw.get("data"):
            raise ValueError("未取得抖音官方近7日统计")
        data = raw["data"]
        for key, field in {"views": "play", "likes": "digg", "comments": "comment", "shares": "share", "profile_views": "profile",
                           "new_followers": "new_fans", "lost_followers": "cancel_fans"}.items():
            entry = data.get(field, {})
            if type(entry.get("status_code")) is int and entry["status_code"] == 0:
                metrics[key] = number(entry.get("current_count"))
        if all(metrics[k] is not None for k in ("new_followers", "lost_followers")):
            metrics["net_followers"] = metrics["new_followers"] - metrics["lost_followers"]
        if type(profile.get("status_code")) is int and profile["status_code"] == 0:
            metrics["followers"] = number(profile.get("user_profile", {}).get("follower_count"))
        # The overview's `fans.current_count` sums daily follower stock; it is
        # neither new followers nor the current follower count. Never use it.
        match = re.search(r"统计周期[：:]\s*(\d{4}\.\d{2}\.\d{2})\s*[-至]\s*(\d{4}\.\d{2}\.\d{2})", body)
        if match:
            period = {"start": match[1].replace(".", "-"), "end": match[2].replace(".", "-")}
    elif platform == "bilibili":
        if (type(raw.get("code")) is not int or raw["code"] != 0
                or type(profile.get("code")) is not int or profile["code"] != 0
                or (profile.get("data") or {}).get("isLogin") is not True
                or number((raw.get("data") or {}).get("total")) is None):
            raise ValueError("未取得B站已登录账号的官方粉丝数")
        metrics["followers"] = number(raw["data"]["total"])
        period = {"label": "采集时点粉丝数；创作者近7日统计尚无数据"}
    else:
        raise ValueError("平台数据尚未接入")
    return {"metrics": metrics, "period": {"label": "官方后台近7日（非今日实时）", **period}, "daily": daily,
            "sources": [PORTALS[platform][0]], "attribution_note": "账号整体数据，包含历史作品；不能归因于今天的新视频。未取得的转化指标显示未接入，不用净增粉丝/播放量冒充关注转化率。"}


def capture(platform):
    if not analytics_enabled(platform):
        policy = analytics_state(platform)
        return {"status": "manual", "platform": policy["platform"], "message": policy["reason"],
                "automation_enabled": False, "automation": policy, "historical_data_retained": True}
    from playwright.sync_api import sync_playwright, TimeoutError as BrowserTimeout
    from services.factory_resources import ensure_memory_available
    from services.factory_dashboard_metrics import WORK_PAGES, WORK_PATHS, normalize_works
    ensure_memory_available()
    if platform not in PORTALS:
        return {"status": "not_connected", "message": "B站数据尚未接入；短视频发行已暂停，未以0代替缺失数据。"}
    url, portfile = PORTALS[platform]
    port = (ROOT / portfile).read_text().splitlines()[0]
    if not port.isdigit():
        raise ValueError("浏览器连接不可用")
    responses = {}
    work_payload = {}
    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp("http://127.0.0.1:" + port, timeout=10000)
        page = browser.contexts[0].new_page()
        def observe(response):
            address = urlsplit(response.url)
            label = PATHS[platform].get(address.path)
            expected_host = "api.bilibili.com" if platform == "bilibili" else urlsplit(url).hostname
            if label and address.hostname == expected_host and response.status == 200:
                try:
                    value = response.json()
                    if isinstance(value, dict):
                        responses[label] = value
                except Exception:
                    pass
            if (address.path == WORK_PATHS.get(platform) and address.hostname == expected_host
                    and response.status == 200):
                try:
                    value = response.json()
                    if isinstance(value, dict):
                        work_payload.update(value)
                except Exception:
                    pass
        try:
            page.on("response", observe)
            timed_out = False
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=50000)
            except BrowserTimeout:
                # The dashboard can return its statistics before navigation
                # finishes. Keep the same visit and do not issue a second request.
                timed_out = True
            for _ in range(50):
                page.wait_for_timeout(500)
                if len(responses) == len(PATHS[platform]):
                    break
            try:
                body = page.locator("body").inner_text(timeout=5000)
            except BrowserTimeout:
                body = ""
                timed_out = True
            try:
                value = {"status": "connected", **normalize(platform, responses, body)}
            except ValueError:
                reason = "官方账号页加载超时" if timed_out else "官方账号统计未完整返回"
                value = {"status": "unavailable", "message": reason + "，保留上次数据"}
            # One bounded visit per review; never crawl pages or retry logins.
            try:
                page.goto(WORK_PAGES[platform], wait_until="domcontentloaded", timeout=45000)
                for _ in range(30):
                    if work_payload:
                        break
                    page.wait_for_timeout(500)
                value['work_review'] = {'status': 'connected', 'works': normalize_works(platform, work_payload)}
            except Exception:
                value['work_review'] = {'status': 'unavailable', 'message': '官方作品统计未返回，保留上次数据'}
            return value
        finally:
            try:
                page.close()
            except Exception:
                # An already disconnected tab must not erase a successful review.
                pass


def save_snapshot(db, platform, data):
    if not analytics_enabled(platform) or data.get("status") == "manual":
        # A disabled capture is a policy state, not a new data observation.
        return db.query(FactoryAnalyticsSnapshot).filter_by(platform=platform).order_by(FactoryAnalyticsSnapshot.id.desc()).first()
    snapshot = FactoryAnalyticsSnapshot(platform=platform, status=data["status"], data=data)
    db.add(snapshot)
    db.commit()
    return snapshot


def save_review(db, platform, data, *, attempt=None, collected_at=None):
    """Save normalized official observations, never raw account responses."""
    if not analytics_enabled(platform):
        raise ValueError('该平台未启用定期核对')
    from services.factory_work_metrics import match_works
    observed = collected_at or datetime.now(timezone.utc)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    account = {k: v for k, v in data.items() if k != 'work_review'}
    account['source'] = 'official_dashboard_review'
    row = attempt or FactoryAnalyticsSnapshot(platform=platform)
    row.status, row.data, row.collected_at = account['status'], account, observed.replace(tzinfo=None)
    db.add(row)
    work = data.get('work_review') or {'status': 'unavailable', 'message': '本轮未取得作品统计'}
    work_data = {'source': 'official_dashboard_review', 'message': work.get('message', '')}
    if work['status'] == 'connected':
        work_data.update(works=match_works(db, platform, work['works'], observed), platform_returned=len(work['works']))
    db.add(FactoryWorkMetricsSnapshot(platform=platform, status=work['status'], data=work_data,
                                     collected_at=observed.replace(tzinfo=None)))
    db.commit()
    return row


def collect_due(db, now=None):
    """Reserve each attempt durably so restarts and failures cannot cause polling."""
    import json
    from services.factory_resources import memory_state
    marker = ROOT / '.runtime/migration-restored.json'
    if marker.exists():
        try:
            if json.loads(marker.read_text()).get('mode') != 'production':
                return
        except (ValueError, OSError):
            return
    now = now or datetime.now(timezone.utc)
    instant = now.astimezone(timezone.utc).replace(tzinfo=None)
    for platform in ANALYTICS_PLATFORMS:
        if not analytics_enabled(platform):
            continue
        latest = db.query(FactoryAnalyticsSnapshot).filter_by(platform=platform).order_by(
            FactoryAnalyticsSnapshot.collected_at.desc(), FactoryAnalyticsSnapshot.id.desc()).first()
        if latest and latest.collected_at + REVIEW_INTERVAL > instant:
            continue
        if memory_state()['blocked'] or db.query(FactoryPublication).filter(
                FactoryPublication.platform == platform,
                FactoryPublication.status.in_(['queued', 'running', 'preparing', 'publishing'])).first():
            continue
        attempt = FactoryAnalyticsSnapshot(platform=platform, status='checking', collected_at=instant,
            data={'message': '本轮官方后台核对已开始；即使中断也不高频重试'})
        db.add(attempt)
        db.commit()
        try:
            data = capture(platform)
        except Exception as error:
            # Never persist raw browser errors, which may contain private URLs.
            reason = '本轮后台连接或读取失败'
            if type(error).__name__ == 'TimeoutError':
                reason = '官方后台连接超时'
            elif isinstance(error, (OSError, IndexError)):
                reason = '官方后台浏览器连接不可用'
            data = {'status': 'unavailable', 'message': reason + '，保留上次数据，3 天后再核对'}
        save_review(db, platform, data, attempt=attempt, collected_at=now)


def overview(db):
    platforms = []
    for platform in ANALYTICS_PLATFORMS:
        latest = db.query(FactoryAnalyticsSnapshot).filter_by(platform=platform).order_by(FactoryAnalyticsSnapshot.id.desc()).first()
        good = db.query(FactoryAnalyticsSnapshot).filter_by(platform=platform, status="connected").order_by(FactoryAnalyticsSnapshot.id.desc()).first()
        data = dict(good.data) if good else {"metrics": dict.fromkeys(METRICS), "period": {}}
        if not analytics_enabled(platform):
            policy = analytics_state(platform)
            platforms.append({**data, "platform": platform, "status": "manual", "automation": policy,
                "automation_enabled": False, "historical_only": bool(good),
                "message": policy["reason"] + " 自动采集已停止；以下仅保留历史数据及原采集时间。",
                "collected_at": good.collected_at.replace(tzinfo=timezone.utc).isoformat() if good else None})
            continue
        stale = bool(good and (datetime.utcnow() - good.collected_at > REVIEW_INTERVAL or latest.status != "connected"))
        platforms.append({**data, "platform": platform, "status": "stale" if stale else latest.status if latest else "not_connected",
                          "message": latest.data.get("message", "") if latest else "等待首次官方数据采集",
                          "last_attempt_at": latest.collected_at.replace(tzinfo=timezone.utc).isoformat() if latest else None,
                          "next_check_at": (latest.collected_at.replace(tzinfo=timezone.utc) + REVIEW_INTERVAL).isoformat() if latest else None,
                          "collected_at": good.collected_at.replace(tzinfo=timezone.utc).isoformat() if good else None})
    from services.factory_work_metrics import overview as work_metrics_overview
    return {"platforms": platforms, "metric_labels": METRICS, "refresh_days": ANALYTICS_INTERVAL_DAYS,
            'work_metrics': work_metrics_overview(db)}
