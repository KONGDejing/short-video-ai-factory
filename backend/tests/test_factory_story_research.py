"""Commissioned research must survive through real source spans and cut windows."""
from copy import deepcopy

import httpx
import pytest

from services import factory_story_research as desk


OLD = "2018年，观测队在山顶把第一架望远镜安装到位。"
NOW = "新设备能同时拍下天体的位置和周围的星光。"
DETAIL = "现场录像中，观测队先打开圆顶，再转动镜头。"
CURRENT = {"id": "new", "title": "天文台拍下星光", "url": "https://news.cctv.com/new",
           "text": NOW + DETAIL, "visual_assets": [{"id": "a", "sha256": "f" * 64,
           "width": 1920, "height": 1080, "topic_tags": ["圆顶"],
           "clips": [{"start": 3, "end": 8, "description": "圆顶打开"}]}]}
HISTORY = {"id": "old", "title": "天文台的第一台望远镜", "url": "https://news.cctv.com/before",
           "text": OLD + "这是观测队留下的记录。" * 9, "background_only": True}
TOPIC = {"title": "天文台的镜头", "source_ids": ["new"]}


def packet():
    return {"facts": [{"role": "history", "source_id": "old", "when": "2018年", "claim": "望远镜安装", "evidence_quote": OLD},
                      {"role": "current", "source_id": "new", "claim": "拍摄星光", "evidence_quote": NOW}],
            "event_date": "待核实", "limitations": "无法比较精度",
            "description": "观测队在山顶安装第一架望远镜。这次圆顶打开，镜头跟着转动，记录下了天体位置和周围星光。",
            "visual_requests": [{"fact_index": 1, "source_id": "new", "needed_picture": "圆顶打开",
                                 "shot_key": "v1", "start": 500, "end": 1000}]}


def checked(raw=None):
    return desk.validate_research(raw or packet(), [CURRENT, HISTORY], TOPIC["source_ids"], desk.video_clips([CURRENT]))


def content():
    return {"script": "当初山顶只有一架望远镜。圆顶一开，星光也留下来了。",
            "source_ids": ["new", "old"], "research_packet": checked(),
            "evidence_use": [{"fact_index": 0, "narration_exact": "当初山顶只有一架望远镜"},
                             {"fact_index": 1, "narration_exact": "圆顶一开，星光也留下来了"}]}


def test_link_search_uses_only_bounded_related_public_sources(monkeypatch):
    html = ('<a href="https://example.org/foreign">天文台</a><a href="/food">香蕉园</a>'
            '<a href="/new#other">天文台</a><a href="/before">天文台</a>'
            + ''.join(f'<a href="/article{i}">天文台 <em>项目</em></a>' for i in range(8)))
    fetched = []

    def fetch(url):
        fetched.append(url)
        if url == CURRENT["url"]:
            return html, url
        return "<title>天文台技术</title><article>" + OLD * 15 + "</article>", url

    monkeypatch.setattr(desk.web, "_fetch_url", fetch)
    stored = [{**HISTORY, "visual_assets": CURRENT["visual_assets"]}, HISTORY,
              {**HISTORY, "id": "index", "url": HISTORY["url"] + "-index", "kind": "reference_index"}]
    extra, report = desk.background_sources(TOPIC, [CURRENT], stored)
    assert len(fetched) == 4 and len(extra) == 4
    assert all(url.startswith("https://news.cctv.com/article") for url in fetched[1:])
    assert all(d["background_only"] and "visual_assets" not in d for d in extra)
    assert "old" in {s["id"] for s in extra} and report["links_checked"] == 3
    assert not desk.video_clips(stored[:1])


def test_offline_search_preserves_archived_text_and_excludes_other_topics(monkeypatch):
    def offline(url):
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(desk.web, "_fetch_url", offline)
    found, _ = desk.background_sources(TOPIC, [CURRENT], [HISTORY, {**HISTORY, "id": "other",
        "title": "行业新闻发布会", "url": HISTORY["url"] + "-other"}])
    assert [s["id"] for s in found] == ["old"]


@pytest.mark.parametrize("field,value", [
    ("role", "current"), ("when", "2021年"), ("evidence_quote", "这句话虽然够长但并不在实际的原文里"),
    ("source_id", ["old"]), ("source_id", "bad"),
])
def test_rejects_fabricated_history_or_wrong_source(field, value):
    raw = packet()
    raw["facts"][0][field] = value
    with pytest.raises(ValueError):
        checked(raw)


def test_history_gap_must_be_stated_without_inventing_a_date():
    raw = packet()
    raw["facts"][0] = {"role": "current", "source_id": "new", "claim": "圆顶开启", "evidence_quote": DETAIL}
    with pytest.raises(ValueError, match="history_gap"):
        checked(raw)
    raw["history_gap"] = "本期报道仅记录了设备启动，早期资料没有可验证的时间线。"
    assert checked(raw)["history_gap"] == raw["history_gap"]


def test_only_preflight_can_supply_a_shot_and_its_times():
    raw = packet()
    assert checked(raw)["visual_requests"][0]["clip"]["start"] == 3
    for field, value in [("shot_key", "unknown"), ("source_id", "old"), ("fact_index", False)]:
        wrong = deepcopy(raw)
        wrong["visual_requests"][0][field] = value
        with pytest.raises(ValueError):
            checked(wrong)
    raw["visual_requests"][0]["shot_key"] = ""
    assert checked(raw)["visual_requests"][0]["clip"] is None


def test_unscreened_page_caption_is_a_lead_until_an_actual_frame_is_observed():
    clips = desk.video_clips([CURRENT])
    clips[0]["reviewed"] = False
    raw = packet()

    def validate():
        result = desk.validate_research(raw, [CURRENT, HISTORY], ["new"], clips)
        return result["visual_requests"][0]["clip"]

    assert validate()["preview_only"]
    clips[0]["sample_times"] = [3.5, 4.5, 5.5, 6.5]
    raw["visual_requests"][0].update(sample_time=4, observed_picture="两侧圆顶向外滑动",
                                      source_url="https://example.org/")
    with pytest.raises(ValueError, match="sample_time"):
        validate()
    raw["visual_requests"][0]["sample_time"] = 4.5
    clip = validate()
    assert clip["source_url"] == CURRENT["url"] and not clip["preview_only"]
    assert clip["sample_time"] == 4.5 and clip["observed_picture"] == "两侧圆顶向外滑动"
    clips[0]["preview_only"] = True
    assert validate()["preview_only"]


def test_real_preflight_frames_are_timestamped_and_an_unverified_file_is_never_attached(tmp_path):
    import hashlib
    import json
    import subprocess
    from PIL import Image
    from services.factory_shot_samples import sample_shots

    source = "c" * 20
    folder = tmp_path / source
    folder.mkdir()
    url = "https://cdn.openai.com/test/observation.mp4"
    name = hashlib.sha256(url.encode()).hexdigest()[:20]
    movie = folder / (name + ".mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=4",
                    "-threads", "1", "-c:v", "libx264", str(movie)], check=True)
    digest = hashlib.sha256(movie.read_bytes()).hexdigest()
    asset = {"id": name, "sha256": digest, "motion_verified": True, "url": url}
    clip = {"source_id": source, "shot_key": "v3", "sha256": digest, "start": 1.0, "end": 3.0}

    def render(record):
        (folder / "manifest.json").write_text(json.dumps({"assets": [record]}))
        return sample_shots(tmp_path, [clip], tmp_path, lambda: None)

    assert not render({**asset, "motion_verified": False})
    assert not render({**asset, "url": "https://example.org/file.mp4", "path": str(movie)})
    assert not render({**asset, "sha256": "a" * 64})
    images = render(asset)
    assert len(images) == 1
    with Image.open(images[0]) as image:
        assert image.size == (1152, 188)
    assert clip.pop("sample_times") == pytest.approx([1.25, 1.75, 2.25, 2.75], abs=.045)
    movie.write_bytes(b"replaced")
    assert not render(asset) and "sample_times" not in clip


@pytest.mark.parametrize("problem", ["bad_index", "missing", "uncited", "invention", "same"])
def test_writer_must_use_verified_history_and_new_fact_in_different_script_lines(problem):
    story = content()
    uses = story["evidence_use"]
    if problem == "missing":
        uses.pop()
    if problem == "uncited":
        story["source_ids"] = ["new"]
    if problem == "bad_index":
        uses[1]["fact_index"] = -1
    if problem == "invention":
        uses[1]["narration_exact"] = "正文里没有这句"
    if problem == "same":
        uses[1]["narration_exact"] = uses[0]["narration_exact"]
    with pytest.raises(ValueError):
        desk.validate_evidence_use(story, story["research_packet"])


def test_cut_must_match_actual_file_scene_and_time_range():
    story = content()
    assert desk.validate_evidence_use(story, story["research_packet"]) == story["evidence_use"]
    asset = {"id": "renamed", "sha256": "f" * 64}
    assert not desk.matching_shots(story, [{"id": "a", "sha256": "d" * 64}])
    shots = desk.matching_shots(story, [asset])
    scene = {"narration_exact": story["script"], "asset_ids": ["renamed"]}
    cut = {"scene_index": 0, "asset_id": "renamed", "source_start": 4, "source_end": 7}
    assert desk.trace_edit(shots, [scene], [cut])[0]["scene_index"] == 0
    for bad in ({"scene_index": 1}, {"asset_id": "wrong"}, {"source_start": 8, "source_end": 12}):
        with pytest.raises(ValueError):
            desk.trace_edit(shots, [scene], [{**cut, **bad}])
    with pytest.raises(ValueError):
        desk.trace_edit(shots, [{**scene, "narration_exact": "错误场景"}], [cut])
    source = deepcopy(CURRENT)
    source["visual_assets"][0]["width"] = 480
    assert desk.video_clips([source])[0]["preview_only"]
    story["research_packet"]["visual_requests"][0]["clip"]["preview_only"] = True
    assert not desk.matching_shots(story, [asset])


def test_source_text_stays_with_writer_and_reviewer_without_duplicate_technical_records():
    from services.factory_llm import compact_payload
    story = content()
    sources = [CURRENT, HISTORY]
    payload = {"brief": {"research_packet": story["research_packet"]}, "sources": sources, "previous_script": story}
    hook = compact_payload({**payload, "task_mode": "hook_plan"})
    assert "text" not in hook["sources"][0]
    assert hook["brief"]["research_packet"]["facts"][0]["evidence_quote"] == OLD
    writer = compact_payload(payload)
    assert "research_packet" not in writer["previous_script"] and writer["previous_script"]["script"] == story["script"]
    review = compact_payload({"task_mode": "script_review", "script": {**story, "sources": sources}, "sources": sources})
    assert "sources" not in review["script"]
    for result in (writer, review):
        assert result["sources"][0]["text"] == CURRENT["text"] and result["sources"][1]["text"] == HISTORY["text"]
        assert "visual_assets" not in result["sources"][0]
    assert "visual_assets" in CURRENT and compact_payload({"sources": sources})["sources"] == sources


def test_timestamped_match_checks_the_spoken_sentence_not_just_its_scene():
    story = content()
    timing = {"cues": [{"text": "当初山顶只有一架望远镜", "start": 0, "end": 4},
                       {"text": "圆顶一开", "start": 5, "end": 6.2},
                       {"text": "星光也留下来了", "start": 6.2, "end": 8}]}
    shots = desk.matching_shots(story, [{"id": "camera", "sha256": "f" * 64}], timing)
    assert shots[0]["speech_start"] == 5 and shots[0]["speech_end"] == 8
    scene = {"narration_exact": story["script"], "asset_ids": ["camera"]}
    cut = {"scene_index": 0, "asset_id": "camera", "source_start": 2, "source_end": 5, "timeline_start": 0}
    with pytest.raises(ValueError, match="口播原句"):
        desk.trace_edit(shots, [scene], [cut])
    matched = desk.trace_edit(shots, [scene], [{**cut, "timeline_start": 5}])
    assert (matched[0]["timeline_start"], matched[0]["timeline_end"]) == (6, 8)
