import socket
from threading import Thread

import pytest

from services import factory_gpu_exchange as wire
from services import factory_output_store as store


@pytest.fixture
def setup(tmp_path, monkeypatch):
    source, library, config = [tmp_path / name for name in ("factory", "vault", "private")]
    work = source / "run" / "item"
    work.mkdir(parents=True)
    library.mkdir()
    config.mkdir()
    monkeypatch.setattr(store, "CONFIG", config)
    monkeypatch.setattr(wire, "DISK_RESERVE", 0)
    (work / "video.mp4").write_bytes(b"sample video")
    (work / "title.png").write_bytes(b"frame")
    (work / "voice.mp3").write_bytes(b"narration")
    (work / "captions.srt").write_bytes(b"subtitles")
    media = dict(
        video_path=str(work / "video.mp4"),
        cover_path=str(work / "title.png"),
        audio_path=str(work / "voice.mp3"),
        subtitle_path=str(work / "captions.srt"),
        ui_state="not intended for export",
    )
    packages = [
        dict(
            platform=p,
            video_path=media["video_path"],
            cover_path=media["cover_path"],
            path=str(work / "platform.zip"),
        )
        for p in ("douyin", "kuaishou")
    ]
    args = (source, "run", "item", "雨中试飞", media, packages)
    return args, config, library


def test_store_is_opt_in_and_only_accepts_the_configured_factory(setup):
    args, config, library = setup
    assert store.archive(*args) is None
    wire.save_json(config / "sender.json", dict(factory_root=str(library), library=str(library)))
    assert store.archive(*args) is None
    assert not list(library.iterdir())


def test_save_cut_allows_daily_runtime_works_sibling_of_projects(tmp_path, setup):
    _, config, library = setup
    runtime = tmp_path / ".runtime"
    (runtime / "projects").mkdir(parents=True)
    ep = runtime / "ai5_1231/works/ai1231-2/cinema"
    ep.mkdir(parents=True)
    video = ep / "master.mp4"
    video.write_bytes(b"ep2 video")
    raw_dir = runtime / "ai5_1231/media"
    raw_dir.mkdir(parents=True)
    raw = raw_dir / "raw.mp4"
    raw.write_bytes(b"raw")
    wire.save_json(config / "sender.json", dict(library=str(library), export_dirs=[str(runtime / "projects")]))
    assert store.save_cut(video, title="第二期测试")["state"] == "verified"
    with pytest.raises(wire.TransferError):
        store.save_cut(raw)


def test_local_store_preserves_revisions_and_shares_duplicate_bytes(setup):
    args, config, library = setup
    wire.save_json(config / "sender.json", dict(factory_root=str(args[0]), library=str(library)))
    first = store.archive(*args)
    assert first["state"] == "verified"
    assert store.archive(*args) == first
    (folder,) = library.iterdir()
    assert folder.name == "cut-" + first["sha256"][:16]
    master = folder / "雨中试飞.mp4"
    assert master.samefile(folder / "快手发布版－雨中试飞.mp4")
    assert master.samefile(folder / "抖音发布版－雨中试飞.mp4")
    assert len(list(folder.iterdir())) == 9
    names = (folder / store.RECEIPT).read_text()
    assert "ui_state" not in names and "platform.zip" not in names
    assert str(args[0]) not in names and not list(folder.glob("*.zip"))
    (args[0] / "run/item/video.mp4").write_bytes(b"new cut")
    second = store.archive(*args)
    assert first["sha256"] != second["sha256"]
    assert master.read_bytes() == b"sample video"
    assert len(list(library.iterdir())) == 2


def test_preexisting_archive_uses_original_receipt(setup):
    args, config, library = setup
    wire.save_json(config / "sender.json", dict(factory_root=str(args[0]), library=str(library)))
    saved = store.archive(*args)
    old = library / (args[3] + " · " + saved["sha256"][:12])
    next(library.iterdir()).rename(old)
    assert store.archive(*args) == saved
    assert list(library.iterdir()) == [old]


def test_remote_copy_retried_with_matching_receipt(setup, monkeypatch):
    args, config, library = setup
    wire.save_json(config / "sender.json", dict(factory_root=str(args[0])))
    peers = []

    def connect(*args, **kwargs):
        a, b = socket.socketpair()

        def archive():
            with b:
                store.receive_delivery(b, library)

        t = Thread(target=archive)
        peers.append(t)
        t.start()
        return a

    monkeypatch.setattr(wire, "open_link", connect)
    first = store.archive(*args)
    assert first["state"] == "verified"
    assert store.archive(*args) == first
    for peer in peers:
        peer.join(2)
        assert not peer.is_alive()
    assert len(list(library.iterdir())) == 1


def test_transfer_error_never_produces_a_receipt_or_partial_directory(setup, monkeypatch):
    args, config, library = setup
    wire.save_json(config / "sender.json", dict(factory_root=str(args[0])))

    def offline(*_, **kwargs):
        raise OSError("internal address")

    monkeypatch.setattr(wire, "open_link", offline)
    assert store.archive(*args) == dict(state="pending", reason="OSError")
    manifest, _ = store.describe(args[3], args[0] / "run/item", args[4], args[5])
    with pytest.raises(wire.TransferError, match="校验"):
        store.persist(library, manifest, lambda digest, size, f: f.write(b"!"))
    assert not list(library.iterdir())


def test_source_symlinks_wrong_extensions_and_cross_item_files_not_accepted(setup):
    args, config, library = setup
    wire.save_json(config / "sender.json", dict(factory_root=str(args[0]), library=str(library)))
    work = args[0] / "run/item"
    other = args[0] / "other.mp4"
    other.write_bytes(b"unrelated")
    alias = work / "alias.mp4"
    alias.symlink_to(other)
    for target in (other, alias, work / "voice.mp3"):
        args[4]["video_path"] = str(target)
        assert store.archive(*args)["state"] == "pending"
    assert not list(library.iterdir())


def test_unexpected_remote_roles_and_path_values_rejected(setup):
    args, _, _ = setup
    manifest, _ = store.describe(args[3], args[0] / "run/item", args[4], args[5])
    for title in ("../outside", "x/y", "root\\secret"):
        with pytest.raises((wire.TransferError, ValueError)):
            store.validate({**manifest, "title": title})
    manifest["assets"]["../outside"] = manifest["assets"]["video_path"]
    with pytest.raises(wire.TransferError):
        store.validate(manifest)


def test_save_explicit_cut_only_from_export_dirs(setup):
    args, config, library = setup
    work = args[0] / "run/item"
    wire.save_json(config / "sender.json", dict(library=str(library), export_dirs=[str(work)]))
    assert store.status()["state"] == "ready"
    saved = store.save_cut(
        work / "video.mp4",
        title="风雨归港",
        cover=work / "title.png",
        audio=work / "voice.mp3",
        subtitles=work / "captions.srt",
    )
    assert saved["state"] == "verified" and saved["files"] == 4
    (delivery,) = library.iterdir()
    assert (delivery / "风雨归港.mp4").read_bytes() == b"sample video"
    assert not (delivery / "platform.zip").exists()
    assert (work / "video.mp4").is_file()


def test_manual_command_rejects_unlisted_paths_and_hidden_files(setup):
    args, config, library = setup
    work = args[0] / "run/item"
    wire.save_json(config / "sender.json", dict(library=str(library), export_dirs=[str(work)]))
    other = args[0] / "unrelated.mp4"
    other.write_bytes(b"unrelated")
    link = work / "link.mp4"
    link.symlink_to(other)
    hidden = work / ".draft.mp4"
    hidden.write_bytes(b"not for release")
    for path in (link, hidden, other, work / "voice.mp3", work / "../../unrelated.mp4"):
        with pytest.raises(wire.TransferError):
            store.save_cut(path)
    assert not list(library.iterdir())


def test_only_approved_poster_can_live_outside_item(setup, monkeypatch):
    from services import factory_cover_art

    args, config, library = setup
    wire.save_json(config / "sender.json", dict(factory_root=str(args[0]), library=str(library)))
    poster = args[0] / "poster.png"
    poster.write_bytes(b"approved")
    args[5][1]["cover_path"] = str(poster)
    assert store.archive(*args)["state"] == "pending"
    args[4]["editorial_cover"] = {"item_id": "item"}
    proof = {"sha256": wire.file_sha(poster)}
    monkeypatch.setattr(factory_cover_art, "approved_editorial_cover", lambda media, item_id: (poster, proof))
    assert store.archive(*args)["state"] == "verified"
    poster.write_bytes(b"changed")
    assert store.archive(*args)["state"] == "pending"
    (folder,) = library.iterdir()
    assert (folder / "快手封面－雨中试飞.png").read_bytes() == b"approved"


def test_remote_status_is_read_only_and_checks_reserve(setup, monkeypatch):
    _, config, library = setup
    wire.save_json(config / "sender.json", {})
    left, right = socket.socketpair()
    monkeypatch.setattr(wire, "open_link", lambda *a, **kw: left)
    monkeypatch.setattr(wire, "DISK_RESERVE", 2**64)
    with right:
        peer = Thread(target=store.receive_delivery, args=(right, library))
        peer.start()
        info = store.status()
        assert info["state"] == "blocked" and info["free_gib"] >= 0
        peer.join(2)
        assert not peer.is_alive()
    assert not list(library.iterdir())
