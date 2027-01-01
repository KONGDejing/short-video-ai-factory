"""Opt-in archive for new finished deliveries, independent of platform publication."""
import json
import os
from pathlib import Path
import shutil
import socket
import tempfile

from services import factory_gpu_exchange as wire
from services.factory_filenames import safe_filename

CONFIG = Path(__file__).resolve().parents[2] / ".runtime/output-store"
HOST = "factory-store.internal"
RECEIPT = "归档记录.json"
ROLES = {
    "video_path": ("", {".mp4"}),
    "audio_path": ("口播", {".mp3", ".wav", ".m4a"}),
    "subtitle_path": ("口播字幕", {".ass", ".srt", ".vtt"}),
    "cover_path": ("封面", {".png", ".jpg", ".jpeg", ".webp"}),
}
for platform, prefix in (("douyin", "抖音"), ("kuaishou", "快手")):
    ROLES.update(
        {
            platform + "_video_path": (prefix + "发布版", {".mp4"}),
            platform + "_cover_path": (prefix + "封面", ROLES["cover_path"][1]),
            platform + "_copy_path": (prefix + "文案", {".txt"}),
        }
    )


def filename(title, role, ext):
    label, allowed = ROLES[role]
    if ext not in allowed:
        raise wire.TransferError("不支持的成片格式")
    return safe_filename((label + "－" if label else "") + title, ext)


def describe(title, root, media, packages, *, approved_cover=None):
    """Never copy a directory, unlisted metadata, login state or a delivery ZIP."""
    paths = {
        r: media[r] for r in ROLES if r in media and media[r] and not r.startswith(("douyin_", "kuaishou_"))
    }
    for package in packages:
        platform = package.get("platform")
        if platform in ("douyin", "kuaishou"):
            for key in ("video_path", "cover_path", "copy_path"):
                if package.get(key):
                    paths[platform + "_" + key] = package[key]
    return describe_files(title, paths, [root], approved_cover)


def describe_files(title, paths, roots, approved_cover=None):
    files, assets = {}, {}
    for role, name in sorted(paths.items()):
        path = Path(name)
        approved = role == "kuaishou_cover_path" and approved_cover and path == approved_cover[0]
        if (
            not path.is_absolute()
            or path.resolve() != path
            or not (approved or any(path.is_relative_to(root) for root in roots))
            or not path.is_file()
        ):
            raise wire.TransferError("成片文件不在本条作品的交付目录中")
        ext = path.suffix.lower()
        filename(title, role, ext)
        digest = wire.file_sha(path)
        if approved and digest != approved_cover[1]["sha256"]:
            raise wire.TransferError("独立封面已变更")
        assets[role] = {"ext": ext, "bytes": path.stat().st_size, "sha256": digest}
        files[digest] = path
    return {"title": safe_filename(title, ".mp4")[:-4], "assets": assets}, files


def validate(manifest):
    if not isinstance(manifest, dict) or set(manifest) != {"title", "assets"}:
        raise wire.TransferError("无效归档清单")
    title, assets = manifest["title"], manifest["assets"]
    if (
        not isinstance(title, str)
        or safe_filename(title, ".mp4")[:-4] != title
        or not isinstance(assets, dict)
        or not assets.keys() <= ROLES.keys()
        or "video_path" not in assets
    ):
        raise wire.TransferError("成片标题或类型无效")
    sizes = {}
    for role, part in assets.items():
        if (
            not isinstance(part, dict)
            or set(part) != {"ext", "bytes", "sha256"}
            or not isinstance(part["ext"], str)
            or part["ext"] not in ROLES[role][1]
            or not wire.valid_hash(part["sha256"])
            or type(part["bytes"]) is not int
            or not 0 < part["bytes"] <= 3 * 1024**3
        ):
            raise wire.TransferError("归档文件参数无效")
        if sizes.setdefault(part["sha256"], part["bytes"]) != part["bytes"]:
            raise wire.TransferError("归档文件长度冲突")
    if sum(sizes.values()) > 6 * 1024**3:
        raise wire.TransferError("交付内容超过单条归档上限")
    digest = wire.sha(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode())
    return digest, sizes


def persist(library, manifest, write_asset):
    """Atomically retain one physical copy of identical platform variants."""
    identity, sizes = validate(manifest)
    title = manifest["title"]
    if not library.is_absolute() or not library.is_dir():
        raise wire.TransferError("归档库未挂载")
    # Keep the original language in filenames and receipts. Older archive
    # directories must still verify without creating a second copy.
    final = library / ("cut-" + identity[:16])
    legacy = library / (title + " · " + identity[:12])
    if not final.exists() and not final.is_symlink() and (legacy.exists() or legacy.is_symlink()):
        final = legacy
    if final.is_symlink():
        raise wire.TransferError("归档目录不能为符号链接")
    if final.exists():
        if json.loads((final / RECEIPT).read_text(encoding="utf-8")) != manifest:
            raise wire.TransferError("归档冲突，未覆盖已有交付")
        for role, part in manifest["assets"].items():
            asset = final / filename(title, role, part["ext"])
            if asset.is_symlink() or wire.file_sha(asset) != part["sha256"]:
                raise wire.TransferError("已有归档校验失败，本地保留")
        return identity
    wire.require_space(library, sum(sizes.values()))
    with tempfile.TemporaryDirectory(prefix=".archive-", dir=library) as scratch:
        ready = Path(scratch) / "delivery"
        ready.mkdir(mode=0o700)
        written = {}
        for role, part in sorted(manifest["assets"].items()):
            digest = part["sha256"]
            target = ready / filename(title, role, part["ext"])
            if digest in written:
                os.link(written[digest], target)
                continue
            with target.open("xb") as stream:
                write_asset(digest, part["bytes"], stream)
                stream.flush()
                os.fsync(stream.fileno())
            if target.stat().st_size != part["bytes"] or wire.file_sha(target) != digest:
                raise wire.TransferError("归档文件校验未通过，本地保留")
            written[digest] = target
        wire.save_json(ready / RECEIPT, manifest)
        wire.sync_dir(ready)
        ready.rename(final)
        wire.sync_dir(library)
    return identity


def library_status(library):
    if not library.is_absolute() or not library.is_dir():
        raise wire.TransferError("归档库未挂载")
    free = shutil.disk_usage(library).free
    return dict(
        state="ready" if free > wire.DISK_RESERVE and os.access(library, os.W_OK) else "blocked",
        free_gib=free // 1024**3,
    )


def receive_delivery(conn, library):
    request = wire.receive(conn)
    if request == {"op": "status"}:
        wire.send(conn, library_status(library))
        return

    def put(digest, size, stream):
        wire.send(conn, {"need": digest})
        while size:
            block = wire.read_exact(conn, min(wire.BLOCK, size))
            stream.write(block)
            size -= len(block)

    result = persist(library, request, put)
    wire.send(conn, {"stored": result})


def send_delivery(conn, manifest, files):
    wanted, sizes = validate(manifest)
    wire.send(conn, manifest)
    while True:
        response = wire.receive(conn)
        if response == {"stored": wanted}:
            return wanted
        digest = response.get("need")
        if not wire.valid_hash(digest) or digest not in sizes:
            raise wire.TransferError("未收到匹配的成片存储回执")
        remaining = sizes.pop(digest)
        with files[digest].open("rb") as stream:
            while remaining:
                chunk = stream.read(min(wire.BLOCK, remaining))
                if not chunk:
                    raise wire.TransferError("源文件长度变化，归档中止")
                conn.sendall(chunk)
                remaining -= len(chunk)


def status():
    settings = json.loads((CONFIG / "sender.json").read_text(encoding="utf-8"))
    if "library" in settings:
        return library_status(Path(settings["library"]))
    with wire.open_link(CONFIG, settings, server_name=HOST) as link:
        wire.send(link, {"op": "status"})
        return wire.receive(link)


def store_delivery(settings, manifest, files):
    if "library" in settings:

        def copy(digest, size, stream):
            with files[digest].open("rb") as src:
                while size:
                    chunk = src.read(min(wire.BLOCK, size))
                    if not chunk:
                        raise wire.TransferError("交付文件内容发生变化")
                    stream.write(chunk)
                    size -= len(chunk)

        digest = persist(Path(settings["library"]), manifest, copy)
    else:
        with wire.open_link(CONFIG, settings, server_name=HOST) as link:
            link.settimeout(300)
            digest = send_delivery(link, manifest, files)
    return dict(state="verified", sha256=digest, files=len(manifest["assets"]))


def _export_roots(configured):
    roots = []
    for raw in configured:
        root = Path(raw)
        roots.append(root)
        if root.is_absolute() and root.name == "projects" and root.parent.name == ".runtime" and root.parent.is_dir():
            for works in sorted(root.parent.glob("*/works")):
                if (
                    works.parent != root
                    and not works.parent.name.startswith(".")
                    and works.is_dir()
                    and works.resolve() == works
                ):
                    roots.append(works)
    return roots


def save_cut(video, *, title=None, cover=None, audio=None, subtitles=None):
    """A user-selected master from a configured export area, never a directory walk."""
    settings = json.loads((CONFIG / "sender.json").read_text(encoding="utf-8"))
    roots = _export_roots(settings.get("export_dirs", []))
    paths = {"video_path": video, "cover_path": cover, "audio_path": audio, "subtitle_path": subtitles}
    files = {role: Path(path).absolute() for role, path in paths.items() if path}
    for path in files.values():
        if not any(
            root.is_absolute()
            and path.is_relative_to(root)
            and not any(part.startswith(".") for part in path.relative_to(root).parts)
            for root in roots
        ):
            raise wire.TransferError("只允许归档指定成片目录中的媒体文件")
    return store_delivery(settings, *describe_files(title or Path(video).stem, files, roots))


def archive(root, run_id, item_id, title, media, packages):
    """No connection unless this installation opted in for this production root."""
    config = CONFIG / "sender.json"
    if not config.is_file():
        return None
    try:
        settings = json.loads(config.read_text(encoding="utf-8"))
        root = Path(root).resolve()
        if root != Path(settings["factory_root"]):
            return None
        directory = root / run_id / item_id
        if directory.resolve() != directory or directory.parent.parent != root or not directory.is_dir():
            raise wire.TransferError("作品归档目录错误")
        cover = None
        if media.get("editorial_cover") and any(p.get("platform") == "kuaishou" for p in packages):
            from services.factory_cover_art import approved_editorial_cover

            cover = approved_editorial_cover(media, item_id)
        return store_delivery(settings, *describe(title, directory, media, packages, approved_cover=cover))
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as error:
        # Do not include local paths, account data or connection parameters.
        return dict(state="pending", reason=type(error).__name__)


def main():
    """An isolated, receive-only archive socket. No production services are started."""
    os.umask(0o077)
    settings = json.loads((CONFIG / "receiver.json").read_text())
    with socket.socket(fileno=0) as sock:
        if sock.getpeername()[0] != settings["client"]:
            return
        sock.settimeout(15)
        ctx = wire.context(CONFIG, server=True)
        try:
            with ctx.wrap_socket(sock, server_side=True) as conn:
                conn.settimeout(300)
                receive_delivery(conn, Path(settings["library"]))
        except (OSError, ValueError, wire.TransferError):
            return


if __name__ == "__main__":
    main()
