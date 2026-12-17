#!/usr/bin/env python3
"""Check the paired archive or store one named cut. Never remove or publish it."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from services import factory_output_store as store
from services.factory_gpu_exchange import TransferError


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="核对素材库，或归档一条手工剪辑的成片")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status", help="检查可用空间和连接，不写入文件")
    save = commands.add_parser("save", help="按中文标题存入已配置的成片库")
    save.add_argument("--video", type=Path, required=True)
    save.add_argument("--title", help="不指定时使用视频文件名")
    for attachment in ("cover", "audio", "subtitles"):
        save.add_argument("--" + attachment, type=Path)
    args = vars(parser.parse_args())
    if not (store.CONFIG / "sender.json").is_file():
        parser.error("本机尚未配置成片库")
    try:
        result = store.status() if args.pop("action") == "status" else store.save_cut(**args)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("state") in {"ready", "verified"} else 1
    except TransferError as exc:
        print(f"归档未确认，原件已保留。{exc}", file=sys.stderr)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        print(f"归档未确认，原件已保留。请检查文件、连接和本机配置（{type(exc).__name__}）", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
