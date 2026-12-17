#!/usr/bin/env python3
"""Submit a single Wan shot from the storage host. Never schedule or post it."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from services import factory_gpu_client as client
from services.factory_gpu_exchange import TransferError


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="将一条图生视频镜头发送至专用算力端，结果保存在素材库")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status", help="检查算力连接和待取回的镜头")
    resume = commands.add_parser("resume", help="从存储端记录的首帧和参数恢复未确认的镜头")
    resume.add_argument("job", help="status 中 local_unconfirmed 下的任务编号")
    shot = commands.add_parser("render", help="生成镜头或重取同一条镜头")
    shot.add_argument("--project", required=True, help="素材库内的项目名")
    shot.add_argument("--title", required=True, help="镜头标题，同时用作视频文件名")
    shot.add_argument("--image", type=Path, required=True)
    text = shot.add_mutually_exclusive_group(required=True)
    text.add_argument("--prompt")
    text.add_argument("--prompt-file", type=Path)
    shot.add_argument("--size", default="1280x720")
    shot.add_argument("--frames", type=int, default=81)
    shot.add_argument("--fps", type=int, default=16)
    shot.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    config = ROOT / ".runtime/gpu-client"
    if not (config / "client.json").is_file():
        parser.error("此机器尚未配置为素材存储端，请在已配置的工厂主机上运行")
    previous = None

    def progress(stage):
        nonlocal previous
        if stage != previous:
            print(
                {
                    "prompt": "编码提示词",
                    "encode": "编码首帧",
                    "denoise": "生成画面",
                    "decode": "解码画面",
                    "receive": "接收并校验原始画面",
                    "export": "在素材库导出并检查视频",
                    "reused": "已核对现有文件，未重复生成",
                }.get(stage, "处理中"),
                file=sys.stderr,
                flush=True,
            )
            previous = stage

    try:
        if args.action == "status":
            print(json.dumps(client.status(config), ensure_ascii=False, indent=2))
            return 0
        if args.action == "resume":
            print(client.resume_shot(config, args.job, notify=progress))
            return 0
        width, height = map(int, args.size.lower().split("x"))
        prompt = args.prompt_file.read_text(encoding="utf-8") if args.prompt_file else args.prompt
        video = client.render_shot(
            config,
            image_path=args.image,
            prompt=prompt,
            project=args.project,
            title=args.title,
            width=width,
            height=height,
            frames=args.frames,
            seed=args.seed,
            fps=args.fps,
            notify=progress,
        )
        print(video)
        return 0
    except (OSError, ValueError, TransferError, subprocess.SubprocessError) as exc:
        print(f"本次请求未完成，{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
