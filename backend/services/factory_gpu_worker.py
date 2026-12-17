"""One authenticated, fixed-function GPU request per socket activation on Linux."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from services import factory_gpu_exchange as wire

ROOT = Path(__file__).resolve().parents[2]
STAGES = ("prompt", "encode", "denoise", "decode")
MAX_PENDING = 3


def cards():
    result = subprocess.run(
        ["nvidia-smi", "--query-gpu=index,memory.free", "--format=csv,noheader,nounits"],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return {int(i): int(m) for i, m in (s.split(",") for s in result.stdout.splitlines())}


def choose_device():
    from services.factory_resources import memory_state

    state = memory_state(fresh=True)
    if state["blocked"]:
        raise wire.TransferError("GPU 主机处于内存保护状态，稍后重试")
    devices = cards()
    if not devices or max(devices.values()) < 3400:
        raise wire.TransferError("没有足够的空闲显存，稍后重试")
    device = max(devices, key=devices.get)
    return device, min(5200, devices[device] - 950)


def check_engine(engine):
    files = (
        "word.py",
        "envs.py",
        "theater.py",
        "codec.py",
        "models/high.safetensors",
        "models/low.safetensors",
        "models/text_encoder/model.safetensors.index.json",
        "models/tokenizer/tokenizer_config.json",
        "models/vae/config.json",
    )
    if not all((engine / name).is_file() for name in files):
        raise wire.TransferError("缺少已安装的 Wan 引擎或模型文件")


def run_wan(engine, work, progress):
    """Only the configured engine and a closed set of commands can be executed."""
    check_engine(engine)
    device, budget = choose_device()
    (work / "models").symlink_to(engine / "models", target_is_directory=True)
    for name in ("enc", "work", "tmp"):
        (work / name).mkdir()
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LD_LIBRARY_PATH") if k in os.environ}
    env.update(
        GPU=str(device),
        MC_CAP=str(budget),
        TMPDIR=str(work / "tmp"),
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
        PYTHONDONTWRITEBYTECODE="1",
        CUDA_CACHE_DISABLE="1",
        OMP_NUM_THREADS="4",
        OPENBLAS_NUM_THREADS="4",
    )
    for stage in STAGES:
        # Free GPU allocations between stages. No client value is an executable,
        # an environment variable, a local path or a Python argument.
        command = [
            sys.executable,
            "-I",
            "-B",
            str(ROOT / "scripts/wan_stage.py"),
            stage,
            str(engine),
            str(work),
        ]
        progress(stage)
        started = time.monotonic()
        with subprocess.Popen(
            command,
            env=env,
            cwd=work,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as task:
            try:
                while True:
                    try:
                        if task.wait(timeout=15):
                            raise wire.TransferError(f"Wan 在 {stage} 阶段失败")
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic() - started > 3 * 3600:
                            raise wire.TransferError(f"Wan 在 {stage} 阶段超时")
                        progress(stage)
            finally:
                if task.poll() is None:
                    task.kill()
                    task.wait()
    return device


@contextmanager
def exclusive(folder):
    with (folder / "active.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise wire.TransferError("另一条镜头正在使用算力，请稍后重试") from exc
        yield


def pending(folder):
    return sorted(p.name for p in folder.iterdir() if wire.valid_hash(p.name) and p.is_dir())


def release(folder, job, digest):
    # Idempotent ACK after a link failure. Do not delete a different job, or
    # even a different version of the same job, on a stale acknowledgment.
    if not wire.valid_hash(job) or not wire.valid_hash(digest):
        raise wire.TransferError("无效的确认信息")
    result = folder / job
    if not result.exists():
        return
    if result.is_symlink() or file_info(result)["sha256"] != digest:
        raise wire.TransferError("交付指纹不符，暂存文件已保留")
    (result / "frames.npy").unlink()
    (result / "receipt.json").unlink()
    result.rmdir()
    wire.sync_dir(folder)


def file_info(result):
    receipt = json.loads((result / "receipt.json").read_text())
    payload = result / "frames.npy"
    if (
        payload.is_symlink()
        or payload.stat().st_size != receipt["bytes"]
        or wire.file_sha(payload) != receipt["sha256"]
    ):
        raise wire.TransferError("算力端暂存文件校验失败")
    return receipt


def render(conn, spec, job, folder, engine, runner):
    import numpy as np

    if len(pending(folder)) >= MAX_PENDING:
        raise wire.TransferError("待接收镜头已达上限，请先取回之前的结果")
    wire.require_space(folder, 2 * 1024**3)
    wire.send(conn, {"state": "input"})
    data = wire.read_exact(conn, spec["width"] * spec["height"] * 3)
    if wire.sha(data) != spec["image_sha256"]:
        raise wire.TransferError("传入首帧校验失败")
    started = time.monotonic()
    connected = True

    def progress(stage):
        nonlocal connected
        if connected:
            try:
                wire.send(conn, {"state": "working", "stage": stage})
            except OSError:
                # A dropped control connection must not lose the in-flight shot.
                connected = False

    with tempfile.TemporaryDirectory(prefix=".wan-", dir=folder) as scratch:
        work = Path(scratch)
        wire.save_json(work / "shot.json", spec)
        (work / "source.rgb").write_bytes(data)
        device = runner(engine, work, progress)
        output = work / "frames.npy"
        arr = np.load(output, allow_pickle=False, mmap_mode="r")
        if (
            arr.dtype != np.uint8
            or not arr.flags.c_contiguous
            or arr.shape != (spec["frames"], spec["height"], spec["width"], 3)
            or not 0 < output.stat().st_size - arr.nbytes <= 4096
        ):
            raise wire.TransferError("解码结果的画面尺寸或格式异常")
        del arr
        receipt = dict(
            job=job,
            bytes=output.stat().st_size,
            sha256=wire.file_sha(output),
            device=device,
            seconds=round(time.monotonic() - started, 2),
        )
        ready = work / "ready"
        ready.mkdir()
        with output.open("rb") as stream:
            os.fsync(stream.fileno())
        output.rename(ready / "frames.npy")
        wire.save_json(ready / "receipt.json", receipt)
        wire.sync_dir(ready)
        ready.rename(folder / job)
        wire.sync_dir(folder)
    return connected


def serve(conn, folder, engine, runner=run_wan):
    request = wire.receive(conn)
    op = request.get("op")
    if op == "status":
        check_engine(engine)
        wire.send(
            conn,
            dict(
                state="ready",
                model=wire.VERSION,
                free_mib=cards(),
                pending=pending(folder),
                free_gib=shutil.disk_usage(folder).free // 1024**3,
            ),
        )
        return
    if op == "ack":
        with exclusive(folder):
            release(folder, request.get("job"), request.get("sha256"))
            wire.send(conn, {"state": "released"})
        return
    if op != "render":
        raise wire.TransferError("不支持此操作")
    spec = request.get("shot")
    job = wire.validate(spec)
    result = folder / job
    with exclusive(folder):
        if not result.exists() and not render(conn, spec, job, folder, engine, runner):
            return
        receipt = file_info(result)
        if receipt["job"] != job:
            raise wire.TransferError("交付记录不匹配")
        wire.send(conn, dict(receipt, state="frames"))
        with (result / "frames.npy").open("rb") as stream:
            while chunk := stream.read(wire.BLOCK):
                conn.sendall(chunk)
        conn.settimeout(900)
        ack = wire.receive(conn)
        if ack != {"op": "ack", "job": job, "sha256": receipt["sha256"]}:
            raise wire.TransferError("未收到落盘确认，已保留这条镜头")
        release(folder, job, receipt["sha256"])
        wire.send(conn, {"state": "released"})


def main():
    os.umask(0o077)
    home = ROOT / ".runtime/gpu-worker"
    identity = home / "config"
    settings = json.loads((identity / "worker.json").read_text())
    spool = home / "spool"
    spool.mkdir(exist_ok=True)
    with socket.socket(fileno=0) as sock:
        if sock.getpeername()[0] != settings["client"]:
            return
        sock.settimeout(15)
        ctx = wire.context(identity, server=True)
        try:
            with ctx.wrap_socket(sock, server_side=True) as conn:
                conn.settimeout(90)
                try:
                    serve(conn, spool, Path(settings["engine"]))
                except wire.TransferError as exc:
                    wire.send(conn, {"state": "error", "message": str(exc)})
                except Exception:
                    wire.send(conn, {"state": "error", "message": "算力端处理失败，未确认交付"})
        except OSError:
            return


if __name__ == "__main__":
    main()
