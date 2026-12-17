"""Wire format for one image-to-video shot. No shell commands, paths or pickled objects."""
import hashlib
import json
import os
import re
import shutil
import socket
import ssl
import struct
from pathlib import Path

VERSION = "wan-i2v-a14b-4step-v1"
SERVER_NAME = "factory-gpu.internal"
BLOCK = 1024 * 1024
MAX_HEADER = 16 * 1024
MAX_FRAMES = 97
MAX_PIXELS = 1280 * 720
DISK_RESERVE = 16 * 1024**3
DIGEST = re.compile(r"[0-9a-f]{64}")


class TransferError(RuntimeError):
    """Expected refusal or failure of an individual render."""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require_space(folder, additional):
    if shutil.disk_usage(folder).free < DISK_RESERVE + additional:
        raise TransferError("磁盘余量不足，停止接单并保留已有文件")


def save_json(path, data):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_exact(conn, length):
    data = bytearray()
    while len(data) < length:
        chunk = conn.recv(min(BLOCK, length - len(data)))
        if not chunk:
            raise TransferError("传输中断，尚未确认交付")
        data.extend(chunk)
    return bytes(data)


def send(conn, obj):
    data = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()
    if len(data) > MAX_HEADER:
        raise TransferError("请求头过长")
    conn.sendall(struct.pack("!I", len(data)) + data)


def receive(conn):
    (size,) = struct.unpack("!I", read_exact(conn, 4))
    if not 0 < size <= MAX_HEADER:
        raise TransferError("请求头尺寸无效")
    try:
        msg = json.loads(read_exact(conn, size).decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise TransferError("无效的传输格式") from exc
    if not isinstance(msg, dict):
        raise TransferError("无效的请求")
    return msg


def validate(spec):
    if not isinstance(spec, dict) or set(spec) != {
        "model",
        "image_sha256",
        "prompt",
        "width",
        "height",
        "frames",
        "seed",
    }:
        raise TransferError("镜头参数不完整")
    if spec["model"] != VERSION or not valid_hash(spec["image_sha256"]):
        raise TransferError("模型版本或首帧指纹不匹配")
    prompt = spec["prompt"]
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > 4096 or "\x00" in prompt:
        raise TransferError("需要有效的镜头提示词")
    if any(type(spec[k]) is not int for k in ("width", "height", "frames", "seed")):
        raise TransferError("尺寸、帧数、种子必须为整数")
    w, h, n = spec["width"], spec["height"], spec["frames"]
    if min(w, h) < 128 or max(w, h) > 1280 or w % 16 or h % 16 or w * h > MAX_PIXELS:
        raise TransferError("画面边长须为 128 到 1280 的 16 倍数，总像素不超过 1280×720")
    if n < 5 or n > MAX_FRAMES or n % 4 != 1 or not 0 <= spec["seed"] < 2**63:
        raise TransferError("帧数应为 5 至 97 之间的 4n+1，种子应为非负整数")
    return sha(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode())


def valid_hash(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def raw_size(spec):
    return spec["width"] * spec["height"] * 3 * spec["frames"]


def context(directory, *, server):
    """Use only this pair's certificates, never a host trust store or a proxy."""
    directory = Path(directory)
    key = directory / "local.key"
    if key.stat().st_mode & 0o077:
        raise TransferError("本机算力服务私钥须只允许本人读取")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_cert_chain(directory / "local.pem", key)
    ctx.load_verify_locations(cafile=str(directory / "peer.pem"))
    return ctx


def open_link(directory, settings, *, server_name=SERVER_NAME):
    ctx = context(directory, server=False)
    with socket.create_connection((settings["host"], settings["port"]), timeout=12) as sock:
        secure = ctx.wrap_socket(sock, server_hostname=server_name)
    secure.settimeout(120)
    return secure
