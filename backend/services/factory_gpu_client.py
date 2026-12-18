"""Store a remote Wan shot locally with an auditable, replay-safe delivery."""
import base64
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata

from services import factory_gpu_exchange as wire

MANIFEST = "生成记录.json"
FRAMES = "原始画面.npy"
FIRST = "首帧.png"
PROMPT = "画面提示词.txt"


def label(value):
    name = unicodedata.normalize("NFC", value.strip())
    if (
        not name
        or name.startswith(".")
        or len(name.encode()) > 180
        or any(c in "/\\" or unicodedata.category(c).startswith("C") for c in name)
    ):
        raise wire.TransferError("项目或镜头名称无效，请用简短标题，不要填写路径")
    return name


def directory_name(name, kind, aliases):
    """Keep titles in the receipt and media filename, not in shell-unsafe paths."""
    if not isinstance(aliases, dict):
        raise wire.TransferError("目录别名应为名称到英文目录名的映射")
    candidate = aliases.get(name, name)
    if isinstance(candidate, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,179}", candidate):
        return candidate
    if name in aliases:
        raise wire.TransferError("目录别名必须以字母或数字开头，只可使用英文字母、数字、点、下划线和连字符")
    return kind + "-" + wire.sha(name.encode("utf-8"))[:16]


def reply(conn):
    message = wire.receive(conn)
    if message.get("state") == "error":
        raise wire.TransferError(str(message.get("message", "算力端拒绝任务")))
    return message


def settings_at(folder):
    return json.loads((folder / "client.json").read_text(encoding="utf-8"))


def status(folder):
    cfg = settings_at(folder)
    with wire.open_link(folder, cfg) as conn:
        wire.send(conn, {"op": "status"})
        info = reply(conn)
    if info.get("state") != "ready" or info.get("model") != wire.VERSION:
        raise wire.TransferError("算力端版本不匹配")
    info["local_unconfirmed"] = sorted(
        p.stem for p in (folder / "requests").glob("*.json") if wire.valid_hash(p.stem)
    )
    return info


def encode(frames, target, spec, fps):
    """Video encoding and full frame count verification run on the storage host."""
    import numpy as np

    data = np.load(frames, mmap_mode="r", allow_pickle=False)
    w, h, n = spec["width"], spec["height"], spec["frames"]
    if (
        data.dtype != np.uint8
        or not data.flags.c_contiguous
        or data.shape != (n, h, w, 3)
        or frames.stat().st_size != data.offset + data.nbytes
    ):
        raise wire.TransferError("画面格式或尺寸错误")
    if all(np.array_equal(data[i], data[i - 1]) for i in range(1, n)):
        raise wire.TransferError("整段没有任何运动，请核对首帧和提示词")
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-n",
            "-f",
            "rawvideo",
            "-pixel_format",
            "rgb24",
            "-video_size",
            f"{w}x{h}",
            "-framerate",
            str(fps),
            "-skip_initial_bytes",
            str(data.offset),
            "-i",
            str(frames),
            "-frames:v",
            str(n),
            "-c:v",
            "libx264",
            "-threads",
            "4",
            "-preset",
            "veryfast",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(target),
        ],
        check=True,
        timeout=420,
    )
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,width,height,nb_read_frames",
            "-of",
            "json",
            str(target),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )
    stream = json.loads(probe.stdout)["streams"][0]
    if (
        probe.stderr
        or stream.get("codec_name") != "h264"
        or (stream.get("width"), stream.get("height")) != (w, h)
        or int(stream.get("nb_read_frames", 0)) != n
    ):
        raise wire.TransferError("视频解码、尺寸或帧数核对未通过")


@contextmanager
def locked(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise wire.TransferError("这个项目正在接收镜头，请等待当前镜头完成") from exc
        yield
    finally:
        os.close(fd)


def file_names(name):
    return (FRAMES, FIRST, PROMPT, name + ".mp4")


def verify_existing(destination, job, fps, project, title):
    path = destination / MANIFEST
    if not path.is_file() or path.is_symlink():
        raise wire.TransferError("同名目录已有内容，无法覆盖")
    record = json.loads(path.read_text(encoding="utf-8"))
    if (
        record.get("job") != job or record.get("fps") != fps
        or record.get("project", project) != project or record.get("title", title) != title
    ):
        raise wire.TransferError("同名镜头参数不同，请另选镜头名称")
    for name in file_names(title):
        asset = destination / name
        if not asset.is_file() or asset.is_symlink() or wire.file_sha(asset) != record["files"].get(name):
            raise wire.TransferError("已有的本地文件校验失败，未覆盖或清除远端结果")
    return record


def ack(conn, job, digest):
    wire.send(conn, {"op": "ack", "job": job, "sha256": digest})
    if reply(conn).get("state") != "released":
        raise wire.TransferError("本地已保存，远端尚未确认释放，原参数重试即可")


def receive_frames(conn, path, header, spec, job):
    size = header.get("bytes")
    if (
        header.get("job") != job
        or not wire.valid_hash(header.get("sha256"))
        or type(size) is not int
        or not 0 < size - wire.raw_size(spec) <= 4096
    ):
        raise wire.TransferError("算力端返回了意外的镜头或大小")
    with path.open("xb") as stream:
        left = size
        while left:
            chunk = wire.read_exact(conn, min(wire.BLOCK, left))
            stream.write(chunk)
            left -= len(chunk)
        stream.flush()
        os.fsync(stream.fileno())
    if wire.file_sha(path) != header["sha256"]:
        raise wire.TransferError("回传校验未通过，未向算力端确认")


def deliver(conn, spec, rgb, image, fps, destination, notify, project, title):
    job = wire.validate(spec)
    wire.send(conn, {"op": "render", "shot": spec})
    event = reply(conn)
    if event.get("state") == "input":
        conn.sendall(rgb)
        event = reply(conn)
    while event.get("state") == "working":
        notify(event["stage"])
        event = reply(conn)
    if event.get("state") != "frames":
        raise wire.TransferError("没有收到生成的画面")
    notify("receive")
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".receiving-") as temp:
        bundle = Path(temp) / "shot"
        bundle.mkdir()
        receive_frames(conn, bundle / FRAMES, event, spec, job)
        image.save(bundle / FIRST)
        (bundle / PROMPT).write_text(spec["prompt"] + "\n", encoding="utf-8")
        notify("export")
        encode(bundle / FRAMES, bundle / (title + ".mp4"), spec, fps)
        hashes = {}
        for name in file_names(title):
            with (bundle / name).open("rb") as stream:
                os.fsync(stream.fileno())
            hashes[name] = wire.file_sha(bundle / name)
        if hashes[FRAMES] != event["sha256"]:
            raise wire.TransferError("导出期间原始画面发生变化，未确认交付")
        record = dict(
            project=project,
            title=title,
            job=job,
            shot=spec,
            fps=fps,
            files=hashes,
            seconds=event["seconds"],
            gpu=event["device"],
            ai_generated=True,
        )
        wire.save_json(bundle / MANIFEST, record)
        wire.sync_dir(bundle)
        if destination.exists() or destination.is_symlink():
            raise wire.TransferError("同名镜头已存在，未覆盖")
        bundle.rename(destination)
        wire.sync_dir(destination.parent)
    ack(conn, job, hashes[FRAMES])
    return record


def render_shot(
    folder,
    *,
    image_path,
    prompt,
    project,
    title,
    width,
    height,
    frames,
    seed,
    fps=16,
    notify=lambda stage: None,
):
    from PIL import Image, ImageOps

    title, project = label(title), label(project)
    if type(fps) is not int or not 8 <= fps <= 60:
        raise wire.TransferError("帧率应在 8 到 60 之间")
    spec = dict(
        model=wire.VERSION,
        width=width,
        height=height,
        frames=frames,
        seed=seed,
        prompt=prompt.strip(),
        image_sha256="0" * 64,
    )
    wire.validate(spec)
    with Image.open(image_path) as source:
        image = ImageOps.fit(
            ImageOps.exif_transpose(source).convert("RGB"), (width, height), method=Image.Resampling.LANCZOS
        )
    rgb = image.tobytes()
    spec["image_sha256"] = wire.sha(rgb)
    return _request(folder, spec, project, title, fps, image, rgb, notify)


def resume_shot(folder, job, notify=lambda stage: None):
    """The source image or prompt file may have changed since submission."""
    from PIL import Image

    if not wire.valid_hash(job):
        raise wire.TransferError("请使用本机未确认任务的完整编号")
    request = json.loads((folder / "requests" / (job + ".json")).read_text(encoding="utf-8"))
    spec, fps = request["shot"], request["fps"]
    if wire.validate(spec) != job or type(fps) is not int or not 8 <= fps <= 60:
        raise wire.TransferError("原始任务参数已损坏")
    rgb = base64.b64decode(request["rgb"], validate=True)
    size = spec["width"], spec["height"]
    if len(rgb) != size[0] * size[1] * 3 or wire.sha(rgb) != spec["image_sha256"]:
        raise wire.TransferError("原始首帧校验失败")
    image = Image.frombytes("RGB", size, rgb)
    return _request(folder, spec, label(request["project"]), label(request["title"]), fps, image, rgb, notify)


def _request(folder, spec, project, title, fps, image, rgb, notify):
    job = wire.validate(spec)
    cfg = settings_at(folder)
    root = Path(cfg["library"])
    if not root.is_absolute() or not root.is_dir():
        raise wire.TransferError("素材库不可用，未向算力端提交")
    parent = root / directory_name(project, "project", cfg.get("project_dirs", {}))
    destination = parent / directory_name(title, "shot", cfg.get("shot_dirs", {}))
    # Older deployments stored both components verbatim. Never regenerate a
    # previously delivered shot simply because the path convention changed.
    legacy = root / project / title
    if parent.is_symlink() or legacy.parent.is_symlink():
        raise wire.TransferError("项目目录不能是符号链接")
    if not destination.exists() and not destination.is_symlink():
        if legacy.exists() or legacy.is_symlink():
            parent, destination = legacy.parent, legacy
    parent.mkdir(mode=0o700, exist_ok=True)
    wire.sync_dir(root)
    journal = folder / "requests"
    journal.mkdir(mode=0o700, exist_ok=True)
    ticket = journal / (job + ".json")
    plan = dict(shot=spec, project=project, title=title, fps=fps, rgb=base64.b64encode(rgb).decode("ascii"))
    with locked(parent):
        if destination.is_symlink():
            raise wire.TransferError("交付目录不能是符号链接")
        if ticket.is_symlink() or (ticket.exists() and json.loads(ticket.read_text()) != plan):
            raise wire.TransferError("此镜头有未确认的原始请求，请先按原参数恢复")
        if destination.exists():
            record = verify_existing(destination, job, fps, project, title)
            if ticket.exists():
                # A lost ACK can be repeated without starting a new render.
                with wire.open_link(folder, cfg) as conn:
                    ack(conn, job, record["files"][FRAMES])
            notify("reused")
        else:
            wire.require_space(parent, 3 * wire.raw_size(spec) + 64 * wire.BLOCK)
            with wire.open_link(folder, cfg) as conn:
                if not ticket.exists():
                    with tempfile.TemporaryDirectory(dir=journal) as stage:
                        saved = Path(stage) / "request.json"
                        wire.save_json(saved, plan)
                        os.link(saved, ticket)
                        wire.sync_dir(journal)
                deliver(conn, spec, rgb, image, fps, destination, notify, project, title)
        if ticket.exists():
            ticket.unlink()
            wire.sync_dir(journal)
    return destination / (title + ".mp4")
