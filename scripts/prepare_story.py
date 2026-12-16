"""Draft a named topic from public reports and local shot notes. Never enqueue or publish."""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def add_shot_notes(sources, path):
    """Read local screening notes without sending file paths or media to the text model."""
    from services.factory_branding import file_sha256
    from services.factory_media import _probe
    from services.factory_verified_materials import _windows

    by_url = {s["url"]: s for s in sources}
    for index, row in enumerate(json.loads(path.read_text(encoding="utf-8"))):
        file = (path.parent / row["file"]).resolve(strict=True)
        if row["source_url"] not in by_url or file.suffix.lower() not in {".mp4", ".mov", ".webm", ".mkv"}:
            raise ValueError("请指定本题来源页和本地视频文件")
        info = _probe(file)
        video = next(v for v in info["streams"] if v.get("codec_type") == "video")
        clips = [{k: w[k] for k in ("start", "end", "description")} for w in row["clips"]]
        _windows({"duration": float(info["format"]["duration"]), "clips": clips})
        source = by_url[row["source_url"]]
        source.setdefault("visual_assets", []).append({
            "id": f"preview-{index}", "title": row.get("title", source["title"]), "sha256": file_sha256(file),
            "width": video["width"], "height": video["height"], "preview_only": True, "clips": clips})


def draft(options, directory):
    # This entry point runs in a fresh interpreter, separate from the live production DB.
    os.environ["DATABASE_URL"] = "sqlite:///" + str(directory / "draft.db")
    os.environ["STORAGE_DIR"] = str(directory / "storage")
    sys.path.insert(0, str(ROOT / "backend"))
    from database import Base, engine, SessionLocal
    from models.factory import FactoryConfig, FactoryRun, FactoryItem, FactoryEvent, FactoryPublication
    from services import factory_research as web
    from services.factory_service import _write_and_review
    if engine.url.database != str(directory / "draft.db"):
        raise RuntimeError("草稿数据库未隔离，停止试写")
    Base.metadata.create_all(engine, tables=[t.__table__ for t in (
        FactoryConfig, FactoryRun, FactoryItem, FactoryEvent, FactoryPublication)])
    documents, primary = {}, []
    for url in dict.fromkeys([*options.url, *options.background]):
        source, _ = web._load_source({"url": web._validated_url(url), "title": "", "kind": "news"})
        if not source:
            raise ValueError("未能取得原文，请检查公开报道链接")
        documents[source["id"]] = source
        if url in options.url and source["id"] not in primary:
            primary.append(source["id"])
    if options.shots:
        add_shot_notes([documents[k] for k in primary], options.shots)
    with SessionLocal() as db:
        run = FactoryRun(target_count=1, trigger="story_draft", sources=list(documents.values()),
                         settings_snapshot={"story_research_version": 1, "max_llm_calls": 12,
                                            "director_hook_required": True, "engagement_required": True,
                                            "max_revisions": 2, "event_headline_required": True,
                                            "target_duration_seconds": options.seconds, "publish_enabled": False})
        db.add(run)
        db.flush()
        item = FactoryItem(run_id=run.id, position=0, brief={"title": options.title, "angle": options.angle,
                           "editor_id": options.editor, "source_ids": primary})
        db.add(item)
        db.commit()
        run_id, item_id = run.id, item.id
    _write_and_review(run_id, item_id)
    with SessionLocal() as db:
        item, run = db.get(FactoryItem, item_id), db.get(FactoryRun, run_id)
        return {"brief": item.brief, "content": item.content, "review": item.review, "calls": run.llm_calls,
                "input": run.input_tokens, "output": run.output_tokens}


def main():
    parser = argparse.ArgumentParser(description="为点名选题做资料调查、开场设计、口播和独立审稿。仅生成私有草稿。")
    parser.add_argument("--title", required=True)
    parser.add_argument("--angle", default="")
    parser.add_argument("--editor", choices=("producer", "producer2", "producer3"), default="producer")
    parser.add_argument("--seconds", type=int, default=150)
    parser.add_argument("--url", action="append", required=True, help="公开原始报道，可多次指定")
    parser.add_argument("--background", action="append", default=[], help="历史文献链接，可多次指定")
    parser.add_argument("--shots", type=Path, help="本地 JSON 数组，每项含 source_url、file、title 和 clips，片段含 start、end、description")
    options = parser.parse_args()
    if options.seconds <= 0:
        parser.error("时长必须大于0")
    os.umask(0o077)
    base = ROOT / ".runtime" / "story-drafts"
    base.mkdir(exist_ok=True, parents=True)
    directory = Path(tempfile.mkdtemp(dir=base))
    result = draft(options, directory)
    path = directory / "story.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(path)


if __name__ == "__main__":
    main()
