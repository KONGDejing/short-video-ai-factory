# 独立短视频制作工厂（源码模板）

本目录是遵循 `采编资料/视频制作规则说明.md` 的独立短视频制作工厂完整源码模板，可整目录拷贝到 `.runtime/<当日目录>/` 下独立运行，避免跨批次依赖。放在二级目录 `scripts/video_factory/` 与拷贝到 `.runtime/<当日目录>/` 时，`HERE.parents[1]` 均指向仓库根目录。

## 模块说明

- **信源抓取与查重**：`fetch_task.py`（万条信源全量访问与多源实拍素材抓取）、`check_clip_share.py`（单源占比 `<10%` 与连续时长门禁）、`check_news_dates.py`（新闻与素材日期校验）、`compare.py`（历史作品文本/画面查重）
- **四层敏感词门禁**：`sensitive_guard.py` 与 `sensitive_rules.json`（覆盖封面视觉、平台文案、口播与 TTS 回读、烧录字幕与图表）
- **封面与视觉渲染**：`scifi_cover_3d.py`（Blender Cycles 3D PBR 科幻封面底图渲染）、`wan_cover.py` / `covers.py`（封面排版与 70 算力端 Wan 图生视频精修入口）、`design/`（图表与动效板卡生成）、`studio/`（C++ 演播室渲染引擎源码）
- **配音、合成与质检**：`dubs.py` + `云扬.json`（云扬男声配音）、`speech.py`、`timeline.py`、`editor.py`、`encode.py`、`assemble.py`、`visual.py`、`verify.py`、`fullcheck.py`、`playcheck.py`、`linter.py`、`qa.py`
- **发布与回查**：`driver.py`、`release.py`、`review.py`、`deliver.py`、`public.py`、`resolve.py`、`details.py`、`copy.json`
- **剧集配置示例**：`E1/`、`E2/`（`plan.json` 与 `map.txt`）

## 每日批次隔离运行方式

1. 拷贝本目录到当天独立运行目录：
   ```bash
   cp -r scripts/video_factory .runtime/<当日目录>
   ```
2. 在 `.runtime/<当日目录>/fonts/` 放入中文字体文件 `NotoSansCJK-Regular.ttc` 和 `NotoSansCJK-Bold.ttc`（字体大二进制不纳入 Git）。
3. 渲染 3D 科幻封面时，若 `blender` 不在 `PATH` 中，请通过环境变量 `BLENDER_BIN` 指定可执行文件路径。
4. 运行产物、临时媒体、回执和 `used_sources_ledger.json` 均留在 `.runtime/<当日目录>/` 下，不回写到 Git 仓库。
