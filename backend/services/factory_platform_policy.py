"""The owner authorizes short-video publishing on three creator accounts.

Credentials and generic switches cannot enable another platform. The runtime
publish switch separately pauses scheduled uploads without changing this scope.
"""
import json
from pathlib import Path
from services.factory_host_role import STANDBY_MESSAGE, in_standby

TRANSPORT_STATE = Path(__file__).resolve().parents[2] / '.runtime/creator-transport-status.json'


class AutomationDisabled(ValueError):
    """The requested platform supports manual operation only."""


from services.factory_release_plan import PLATFORM_LIMITS

AUTOMATED_PLATFORMS = frozenset(PLATFORM_LIMITS)
# Owner-approved analytics scope and cadence, independent of publication quotas.
ANALYTICS_PLATFORMS = ('douyin', 'kuaishou')
ANALYTICS_INTERVAL_DAYS = 3


def automation_enabled(platform):
    return str(platform).strip().lower() in AUTOMATED_PLATFORMS


def publication_transport_state(platform):
    if platform == 'kuaishou':
        from services.factory_transport_health import transport_state
        return transport_state()
    try:
        value = json.loads(TRANSPORT_STATE.read_text()).get(platform, {})
        return {key: value[key] for key in ('ready', 'reason', 'checked_at') if key in value}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def effective_automation_enabled(platform):
    return not in_standby() and automation_enabled(platform) and publication_transport_state(platform).get('ready') is not False


def analytics_enabled(platform):
    return str(platform).strip().lower() in ANALYTICS_PLATFORMS


def analytics_state(platform):
    enabled = analytics_enabled(platform)
    return {"platform": str(platform).strip().lower(), "mode": "periodic_review" if enabled else "manual",
            "enabled": enabled, "interval_days": ANALYTICS_INTERVAL_DAYS,
            "reason": ("每3天打开官方后台核对一次，其他时间不采集；失败也不高频重试。" if enabled else
                       "账号数据自动采集保持关闭；由本人提供官方数据，历史统计及采集时间保留。")}


def automation_state(platform, *, limits=PLATFORM_LIMITS):
    platform = str(platform).strip().lower()
    enabled = automation_enabled(platform)
    return {
        "platform": platform,
        "mode": "automated" if enabled else "manual",
        "enabled": enabled,
        "reason": ('用户确认后同片提交抖音与快手，声明AI制作并分别保留官方回执。'
                   if enabled else '账号自动化已停用，由本人使用平台官方客户端发布。'),
    }


def require_automation(platform):
    if in_standby():
        raise AutomationDisabled(STANDBY_MESSAGE)
    state = automation_state(platform)
    if not state["enabled"]:
        raise AutomationDisabled(state["reason"])
