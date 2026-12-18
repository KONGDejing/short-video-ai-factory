import json
import socket
from threading import Thread

import numpy as np
import pytest
from PIL import Image

from services import factory_gpu_client as client
from services import factory_gpu_exchange as wire
from services import factory_gpu_worker as worker


def params():
    return dict(
        model=wire.VERSION, prompt="窗外暴雨", image_sha256="f" * 64, width=192, height=128, frames=5, seed=3
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"width": -1},
        {"width": 129},
        {"height": 1920},
        {"seed": -1},
        {"frames": True},
        {"frames": 98},
        {"frames": 15},
        {"width": 1280, "height": 1280},
        {"image_sha256": "../x"},
        {"prompt": ""},
        {"prompt": "风" * 4096},
        {"command": "unexpected"},
        {"model": "other"},
    ],
)
def test_closed_render_contract(bad):
    with pytest.raises(wire.TransferError):
        wire.validate({**params(), **bad})


@pytest.mark.parametrize("name", ["", "   ", "..", "../out", "a/b", "a\\b", ".hidden", "a\nb", "雨" * 100])
def test_reject_non_titles(name):
    with pytest.raises(wire.TransferError):
        client.label(name)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    config, library, spool = (tmp_path / n for n in ("client", "library", "spool"))
    for path in (config, library, spool):
        path.mkdir()
    wire.save_json(config / "client.json", {"library": str(library)})
    image = tmp_path / "rain.png"
    Image.new("RGB", (240, 160), (65, 75, 85)).save(image)
    calls, errors, threads = [], [], []

    def fake_engine(engine, work, notify):
        calls.append(work)
        assert (work / "source.rgb").stat().st_size == 192 * 128 * 3
        notify("prompt")
        data = np.zeros((5, 128, 192, 3), dtype=np.uint8)
        for i in range(5):
            data[i, :, 5 * i : 5 * i + 6] = 190
        np.save(work / "frames.npy", data)
        return 0

    def serve(conn):
        with conn:
            try:
                worker.serve(conn, spool, tmp_path, fake_engine)
            except wire.TransferError as exc:
                try:
                    wire.send(conn, {"state": "error", "message": str(exc)})
                except OSError:
                    pass
            except (BrokenPipeError, ConnectionResetError):
                pass
            except BaseException as exc:
                errors.append(exc)

    def connect(*_):
        left, right = socket.socketpair()
        left.settimeout(10)
        right.settimeout(10)
        t = Thread(target=serve, args=(right,))
        threads.append(t)
        t.start()
        return left

    # No external traffic, model or GPU. Keep this suite independent of host disk size.
    monkeypatch.setattr(wire, "open_link", connect)
    monkeypatch.setattr(wire, "DISK_RESERVE", 0)
    monkeypatch.setattr(wire, "require_space", lambda path, size: None)
    options = dict(
        folder=config,
        image_path=image,
        project="港口",
        title="雨中",
        prompt="海港",
        width=192,
        height=128,
        frames=5,
        seed=3,
        fps=16,
    )
    output = library / client.directory_name("港口", "project", {}) / client.directory_name("雨中", "shot", {})
    yield options, output, spool, calls
    for t in threads:
        t.join(12)
        assert not t.is_alive()
    assert not errors


def dummy_encode(source, target, *_):
    target.write_bytes(b"encoded")


def test_verified_render_replay_and_collision(rig, monkeypatch):
    options, output, spool, calls = rig
    monkeypatch.setattr(client, "encode", dummy_encode)
    saved = client.render_shot(**options)
    assert saved == output / "雨中.mp4"
    assert output.name.startswith("shot-") and output.name.isascii()
    assert output.parent.name.startswith("project-") and output.parent.name.isascii()
    record = json.loads((output / client.MANIFEST).read_text())
    assert (record["project"], record["title"]) == ("港口", "雨中")
    assert saved.read_bytes() == b"encoded"
    assert worker.pending(spool) == []
    assert not calls[0].exists()
    assert client.render_shot(**options) == saved
    with pytest.raises(wire.TransferError, match="参数不同"):
        client.render_shot(**{**options, "seed": 15})
    saved.write_bytes(b"changed")
    with pytest.raises(wire.TransferError, match="校验失败"):
        client.render_shot(**options)
    assert len(calls) == 1


def test_directory_aliases_and_old_receipt_reuse(rig, monkeypatch):
    options, output, _, calls = rig
    root = output.parent.parent
    config = options["folder"] / "client.json"
    config.write_text(json.dumps({
        "library": str(root), "project_dirs": {"港口": "harbor"}, "shot_dirs": {"雨中": "rain-01"},
    }))
    monkeypatch.setattr(client, "encode", dummy_encode)
    video = client.render_shot(**options)
    assert video == root / "harbor/rain-01/雨中.mp4"
    assert client.render_shot(**options) == video
    legacy = root / "港口/雨中"
    legacy.parent.mkdir()
    video.parent.rename(legacy)
    receipt = legacy / client.MANIFEST
    data = json.loads(receipt.read_text())
    del data["title"], data["project"]
    receipt.write_text(json.dumps(data))
    assert client.render_shot(**options) == legacy / "雨中.mp4"
    assert len(calls) == 1


@pytest.mark.parametrize("alias", ["../escape", "/tmp", ".hidden", "a b", "中文", 4])
def test_bad_directory_alias_rejected(alias):
    with pytest.raises(wire.TransferError):
        client.directory_name("港口", "project", {"港口": alias})


def test_bad_export_retains_only_result_then_retry_without_rerender(rig, monkeypatch):
    options, output, spool, calls = rig

    def fail(*_):
        raise wire.TransferError("failed export")

    monkeypatch.setattr(client, "encode", fail)
    with pytest.raises(wire.TransferError, match="failed export"):
        client.render_shot(**options)
    assert not output.exists()
    (job,) = worker.pending(spool)
    assert sorted(p.name for p in (spool / job).iterdir()) == ["frames.npy", "receipt.json"]
    with pytest.raises(wire.TransferError):
        worker.release(spool, job, "a" * 64)
    assert (spool / job / "frames.npy").is_file()
    monkeypatch.setattr(client, "encode", dummy_encode)
    options["image_path"].unlink()
    assert client.resume_shot(options["folder"], job).is_file()
    assert not list((options["folder"] / "requests").iterdir())
    assert len(calls) == 1
    assert not worker.pending(spool)


def test_missing_ack_after_local_save_never_regenerates(rig, monkeypatch):
    options, output, spool, calls = rig
    monkeypatch.setattr(client, "encode", dummy_encode)
    with monkeypatch.context() as patch:

        def offline(*_):
            raise ConnectionError()

        patch.setattr(client, "ack", offline)
        with pytest.raises(ConnectionError):
            client.render_shot(**options)
    assert output.is_dir() and len(worker.pending(spool)) == 1
    assert client.render_shot(**options).is_file()
    assert len(calls) == 1
    assert not worker.pending(spool)


def test_client_rejects_bad_checksum(tmp_path):
    left, right = socket.socketpair()
    with left, right:
        spec = params()
        data = bytes(wire.raw_size(spec) + 80)
        job = wire.validate(spec)
        sender = Thread(target=right.sendall, args=(data,))
        sender.start()
        with pytest.raises(wire.TransferError, match="校验未通过"):
            client.receive_frames(
                left, tmp_path / "file", dict(job=job, bytes=len(data), sha256="0" * 64), spec, job
            )
        sender.join(3)


def test_space_reserve_prevents_job(tmp_path, monkeypatch):
    monkeypatch.setattr(wire, "DISK_RESERVE", 2**64)
    with pytest.raises(wire.TransferError, match="磁盘余量不足"):
        wire.require_space(tmp_path, 0)


def test_reject_arbitrary_release_paths(tmp_path):
    with pytest.raises(wire.TransferError):
        worker.release(tmp_path, "../foo", "0" * 64)


@pytest.mark.parametrize("legacy", [True, False])
def test_symlinked_destination_is_not_followed(rig, legacy):
    options, output, spool, calls = rig
    parent = output.parent.parent / "港口" if legacy else output.parent
    parent.symlink_to(spool, target_is_directory=True)
    with pytest.raises(wire.TransferError, match="符号链接"):
        client.render_shot(**options)
    assert not calls
