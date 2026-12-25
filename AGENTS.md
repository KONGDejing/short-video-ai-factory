接手本工程时先读 [START_HERE.md](START_HERE.md)。如存在本机交接记录 `.runtime/HANDOFF.md`，结合当前代码、运行状态与平台回执核对进度。

# Repository security and delivery

- The owner requires code changes to be pushed to GitHub after validation.
- Never commit or push passwords, API tokens, cookies, account sessions, private
  network/proxy configuration, populated environment files, databases, voice
  recordings, or migration/backup archives. Encryption does not make an archive
  suitable for Git. Public example configuration may contain placeholders only.
- Keep private migration bundles outside every web-served storage directory.
  The owner requested one download ZIP directly in this checkout's root; that
  private ZIP must stay Git-ignored and blocked by the commit guard. Keep its
  password in the ignored `.runtime/` directory, never inside the download ZIP.
  Never print passwords or token contents.
- Before committing and pushing, run `python3 scripts/guard_private_commit.py`.
  Install the local hooks with `git config core.hooksPath .githooks`. Do not
  bypass a rejection; remove the private material and inspect the outgoing diff.
- A new machine must start in standby until the old production machine is
  stopped. Preserve submission receipts and do not replay copied upload queues.

# 成品查看（强制）

- 用户点击本地成品时，目标必须是 VS Code 编辑区里的对应文件。禁止自动打开或切换到终端，禁止用终端命令、脚本、文件夹或说明文档代替成品入口。未经用户要求，不主动弹窗或打开文件。
- 每个供用户查看的本地文件都要给出清晰的名称和完整、可复制的绝对路径，路径单独占一行。优先使用工作区资源管理器中可见的稳定位置。禁止只给相对路径、隐藏真实地址的“点击查看”链接或生成工具的临时路径。
- 远程工作区使用当前 VS Code 窗口可识别的远端绝对路径。提供直接链接时使用已核实的 VS Code Remote 地址，不能把远端路径当成本机文件。已发布的平台作品另附完整的官方作品网址。禁止为预览擅自开启网络服务。
- 交付前逐个核实目标存在、可读、格式正确且对应本次定稿。预览副本须与原件一致。无法验证用户客户端的点击行为时如实说明。图片能在对话内展示时同时内联展示。

# 跨机生成和存储

- 配置了 `.runtime/gpu-client/client.json` 的主机负责发起 Wan 镜头生成、剪辑与归档。使用 `scripts/factory_gpu.py`，按项目和中文镜头名保存。原始画面、首帧、提示词和成片放入配置的素材库。
- 算力端按需接单。遇到断线先运行 `scripts/factory_gpu.py status`，再用 `resume` 和原任务编号恢复。收到本地校验回执后才释放这条镜头的算力端暂存。生成、归档和平台投稿分别核对。
- 已配置成片库时，工厂打包流程自动归档。手工定稿用 `scripts/factory_archive.py save` 明确指定视频和配套文件，核对 `verified` 回执。归档失败时保留源文件，不重复投稿。

# 科技视频采编

- 热点默认只用北京时间投稿当天及前六个自然日内的内容。消息、原始报道、事实依据和画面均须符合时限，逐项核对事件发生日、原文正文发布日期和画面实际拍摄或制作日期。旧事新发、素材库画面、往年资料和日期无法确认的素材一律不用，转载日期不能代替原始日期。
- 选题时检索国内外多个独立来源，追溯原始依据并交叉验证。相同来源的转载只算一条，区分事实、观点和假设，不为凑数把传闻当成事实。实际播出前按届时的北京时间重新核对七天窗口，过期即弃用，替换后再复核。
- 指定科技选题后，小探或小探3先查原始报道和历史节点，核对视频出处、实际动作、时间码与画质。区分当期事实、背景、观点和待补画面。
- 科技热点短片默认每条都穿插与解说对应的真实拍摄片段，保留原片台标，画面下方逐段注明来源和实际拍摄日期。AI 补画面和自拟情景单独标为示意，避免观众把它们当成现场实录。
- 小文从真实反差或日常体验开场，用细节推动转折，让画面和口播一起兑现开头。借鉴优秀创作者的叙事方法，写原创台词，保留依据与口播原句的对应关系。
- 工厂新批次自动交接采编资料。聊天点题单独试稿时，可用项目 Python 运行 scripts/prepare_story.py，传入标题、原文链接、历史来源和已看片段。草稿保存在 .runtime/story-drafts/，不会触发投稿。自定义剪辑也要沿用这份资料和分镜依据。

# 链接素材与投稿前查重

- 用户提供的视频链接只选取必要片段，可与其他素材组合，配原创口播、字幕和独立封面，注明来源和 AI 剪辑。不要整条照搬或连续大段沿用。
- 同一原片的多个链接、切段、变速、裁切和重复出现要合并核算。每个来源取用的原片区间并集不得超过该原片时长的 50%，在成片中累计出现也不得超过成片时长的 50%。叠加解说、封面或字幕不改变素材归属。按剪辑表记录原片与成片时间码，投稿前用 `python3 scripts/check_clip_share.py` 核验。
- 发布前对照本批和本地历史作品，检查重复画面、连续重复片段及口播文案。发现高度相似或超限先重新选材和改写，再复核。50% 是内部用量上限，不代表平台一定认定原创或已经取得使用许可。
- 同一原片在成片中相邻或重叠的镜头合并计时，默认连续超过 10 秒自动停稿，自主重剪后复核。此项为可调的内部预警（`--max-continuous-seconds`），不代表平台判定标准。
- 重发前单独与已下架旧版比对，逐段核验新增画面和解说提供了哪些新信息。只拆镜头、换标题或封面不能代替实质改编。
- 大标题默认叠在全幅实拍画面的中上方，不做上下分屏。投稿前按两平台作品列表和播放页的裁切比例检查标题、主体与遮挡。
- 发布后分别核验发布状态和流量提示。已发布不等于流量正常。
