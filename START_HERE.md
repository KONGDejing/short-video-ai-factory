# 短视频 AI 工厂快速上手

这个项目把科技选题做成可核查、可交付的短视频。工作台负责展示进度，后端按批次调度岗位，发布连接器单独保存平台回执。**接手时先查正在做什么、哪台机器在生产、哪些作品已提交。**

## 新窗口第一句话

> 先读 AGENTS.md、START_HERE.md 和本机存在的 .runtime/HANDOFF.md。只读检查当前分支、未提交改动、生产机归属、批次与平台回执。告诉我已完成的工作、卡点、下一步和对应文件。保持现有排期，不重放旧任务。接下来处理我指定的任务。

在仓库根目录打开终端。普通 Codex 用 `codex`，这台 Mac 安装的独立入口可用 `codex-gemini`，恢复该入口的对话用 `codex-gemini resume`。更换终端助手不会改变工厂的模型配置。只有在允许将项目内容发送到所选服务时才用该入口。不要将私有配置、登录页面内容或凭据作为上下文。

### 一分钟只读检查

下列命令不启动服务、调用模型或投稿。SQLite 查询针对默认库，使用其他数据库的部署需核实实际库。只读摘要不会打印作品文案、登录态或回执原文。

```sh
git status --short --branch
git log -1 --format='%h %s'
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend python3 - <<'PY'
import json, sqlite3
from pathlib import Path
from collections import Counter
from services.factory_host_role import MARKER, in_standby
from agents.registry import AGENTS
print("迁移标记存在", MARKER.exists(), "待机保护", in_standby())
print("岗位", " ".join(a["name"] for a in AGENTS))
print("有本机交接记录", Path(".runtime/HANDOFF.md").is_file())
db = Path("backend/distill.db")
if db.is_file():
    try:
        with sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True) as c:
            print("排期/自动投稿/人工交付", c.execute(
                "select schedule_enabled,publish_enabled,manual_delivery_enabled from factory_config").fetchall())
            for row in c.execute("select id,stage,status,completed_count,target_count from factory_runs order by created_at desc limit 3"):
                print("最近批次", row)
            print("平台任务", c.execute("select platform,status,count(*) from factory_publications group by platform,status").fetchall())
    except sqlite3.Error:
        print("默认库无法读取或结构不匹配，请核对部署")
else:
    print("无默认数据库，请先确认当前机器和部署")
for platform in ("douyin", "kuaishou"):
    p = Path(".runtime/creator-connectors") / platform / "submissions.json"
    if not p.is_file():
        print(platform, "本机无回执文件")
        continue
    try:
        records = json.loads(p.read_text())
        print(platform, "本地提交状态", dict(Counter(v.get("status") for v in records.values())))
    except (OSError, ValueError, AttributeError):
        print(platform, "回执异常，先到官方后台核对")
PY
```

**读数方法** 迁移标记缺失时，代码也可能返回“待机保护 False”。新机仍须待机，先确认旧机已停产、最终快照和回执齐全。排期开关、自动投稿开关、服务实际运行状态分别核实。手工投稿可能只有连接器回执。数据库或本机回执为空时，同时核对生产端和官方作品管理。

## 给 11 个岗位分工

岗位由 [registry.py](backend/agents/registry.py) 定义，工作流由 [factory_service.py](backend/services/factory_service.py) 调用。岗位名可用于描述任务，实际执行要看批次事件中的 `agent_id`、阶段和产物。编辑方向查 [采编策略](backend/data/factory_editorial_policy.json)。历史说明里有多套配额，当前批量任务按用户本轮范围、启用平台和实际配置核对。

| 岗位与 ID | 什么时候交给它 | 要求交回的依据 |
| --- | --- | --- |
| 老周 director | 定数量、平台、主问题和负责人 | 选题清单、每条负责人、缺口与返工对象 |
| 小探 researcher | 科技产品、机器人、AI 研究 | 原始出处、时间线、实验条件和可用镜头 |
| 小探3 researcher3 | 航天装备、人物或公司事件 | 已证实事实、争议、背景画面与时间码 |
| 小文 writer | 事实与画面核实后写稿 | 开场、原句与来源对应表、逐句分镜和结尾回应 |
| 小影 producer | 动作演示、对照剪辑 | 主体动作、解说与选镜理由 |
| 小影2 producer2 | 科技原理、报告或实验解读 | 原文页码、条件限制和对应画面 |
| 小影3 producer3 | 新闻转折、人物和公司事件 | 时间顺序、当期与历史画面标注 |
| 小审 reviewer | 初稿和成片分别复核 | 事实问题、字幕音轨、首帧、编码和退回理由 |
| 小麦 publisher | 准备已定稿作品的各平台交付 | 标题、封面、声明、下载设置、各平台独立回执 |
| 小数 analyst | 拿到真实作品数据后复盘 | 同平台同龄样本、转粉、完播、缺失项 |
| 小修 engineer | 可复现的程序错误 | 最小复现、修复、回归测试和验证结果 |

**减少重复工作** 小探和小探3可分查不同来源，共用一份来源与镜头表。老周给每条作品指定一名主剪，三名剪辑师分领不同作品。小文先锁定口播与证据，再配音剪辑。小审退回时标清原句或时间码，只重做有问题的步骤。不要在多个终端同时启动同一批次、抢占同一浏览器或重复加载语音模型。

## 常用任务

- **点题试稿** 先看下方的 `--help`。提供 `--title`、`--url`、`--background` 和 `--shots`。镜头 JSON 数组中每项含 `source_url`、`file` 和 `clips`，片段含 `start`、`end`、`description`。正式试稿会联网并调用模型，使用独立草稿库，输出在 `.runtime/story-drafts/`，不会投稿。
- **续做一条** 记录批次 ID、作品 ID、负责岗位和最后成功阶段。在 `factory_events` 里按批次查最近事件，结合 `factory_items` 的 review、media 和 packages 确认缺口。优先复用已核实的素材与成片。Wan 断线用 `scripts/factory_gpu.py status` 查原任务，再按原编号恢复。手工归档检查 `scripts/factory_archive.py` 的 verified 回执。
- **发布一条** 核对用户授权、平台和定稿文件。按 [AGENTS.md](AGENTS.md) 核验原片取用和成片占比两个 50% 上限，检查历史画面和口播。对照平台作品管理和本地回执，确认标题、封面、AI 声明及保存权限。每个平台只提交一次。遇到 attempting、未知结果或超时先查官方后台。submitted 表示受理，公开状态另核。上传队列、提交记录与作品可见性分别记录。
- **交接下一窗口** 将机器角色、核对时间、批次与作品 ID、已完成步骤、平台回执位置、未验证项、下一步写入本机 `.runtime/HANDOFF.md`。此文件不随 Git 同步。换机器要重新核对生产端，不复制浏览器会话或上传队列。

## 快速调试

从仓库根目录执行。这个 Mac 的 API 虚拟环境优先，其他机器使用已安装项目依赖的 .venv。只运行对应问题的测试。

```sh
PY="$PWD/.venv/bin/python"
if [ -x "$PWD/.runtime/mac-api-venv/bin/python" ]; then
  PY="$PWD/.runtime/mac-api-venv/bin/python"
fi
"$PY" scripts/prepare_story.py --help
PYTHONPATH="$PWD/.runtime/test-deps:$PWD/backend" "$PY" -m pytest -q \
  backend/tests/test_beijing_proxy.py backend/tests/test_douyin_adapter.py \
  backend/tests/test_creator_connector.py backend/tests/test_kuaishou_bilibili_adapters.py
```

| 问题 | 从哪里开始查 |
| --- | --- |
| 选题或审核卡住 | `backend/services/factory_service.py` 中的 _make_plan、_write_and_review，随后查 factory_story_research.py、factory_llm.py |
| 画面、口播或封面不符 | 同目录的 factory_montage.py、factory_voice.py、factory_delivery_video.py，检查原片时间码、音轨和首帧 |
| 投稿页登录失效或加载慢 | [Mac 网络分流](docs/mac-network-routing.md)、creator_connector.py、creator_adapters/、factory_publishing.py。先区分登录、传输和提交三个阶段 |
| 排期和数量不一致 | factory_schedule.py、factory_release_plan.py、factory_platform_policy.py 及当前批次 settings_snapshot |
| 工作台数据异常 | [工作台](frontend/src/pages/FactoryDashboard.jsx) → [接口](backend/routers/factory.py) → [数据表](backend/models/factory.py) |

已有开发服务时先检查 `http://127.0.0.1:8002/api/health`。确需本机开发调试时，确认数据库和存储指向开发环境。后端启动会初始化数据库。在已设置 PY 的终端执行 `(cd backend && "$PY" -m uvicorn main:app --host 127.0.0.1 --port 8002)`，另一个终端从根目录运行 `npm --prefix frontend run dev -- --host 127.0.0.1`，默认端口 3000。调试界面无需启动排期或发布进程。factoryctl.py 用于 Linux 的 systemd 服务。

交付改动前检查 `git diff` 和暂存内容，按 AGENTS.md 安装钩子并在提交、推送前分别运行 `python3 scripts/guard_private_commit.py`。只提交可公开的代码、测试和文档。不要输出密钥、Cookie、完整环境、私网配置或回执原文。
