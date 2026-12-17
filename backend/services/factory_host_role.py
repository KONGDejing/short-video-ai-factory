"""Read a local migration marker without starting the application or its database."""
import json
from pathlib import Path

MARKER = Path(__file__).resolve().parents[2] / ".runtime/migration-restored.json"
STANDBY_MESSAGE = "这台机器仍在迁移待机。先停止旧机生产并核对最终回执，再完成正式接管。"


def in_standby(marker=None):
    """An original checkout has no marker. A live backup can never take over."""
    path = MARKER if marker is None else Path(marker)
    if path.is_symlink():
        return True
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError, RecursionError):
        return True
    return not (
        isinstance(data, dict)
        and data.get("mode") == "production"
        and data.get("snapshot_mode") == "stopped_source"
    )
