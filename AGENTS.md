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

# 跨机生成和存储

- 配置了 `.runtime/gpu-client/client.json` 的主机负责发起 Wan 镜头生成、剪辑与归档。使用 `scripts/factory_gpu.py`，按项目和中文镜头名保存。原始画面、首帧、提示词和成片放入配置的素材库。
- 算力端按需接单。遇到断线先运行 `scripts/factory_gpu.py status`，再用 `resume` 和原任务编号恢复。收到本地校验回执后才释放这条镜头的算力端暂存。生成、归档和平台投稿分别核对。
- 已配置成片库时，工厂打包流程自动归档。手工定稿用 `scripts/factory_archive.py save` 明确指定视频和配套文件，核对 `verified` 回执。归档失败时保留源文件，不重复投稿。

# 科技视频采编

- 指定科技选题后，小探或小探3先查原始报道和历史节点，核对视频出处、实际动作、时间码与画质。区分当期事实、背景、观点和待补画面。
- 小文从真实反差或日常体验开场，用细节推动转折，让画面和口播一起兑现开头。借鉴优秀创作者的叙事方法，写原创台词，保留依据与口播原句的对应关系。
- 工厂新批次自动交接采编资料。聊天点题单独试稿时，可用项目 Python 运行 scripts/prepare_story.py，传入标题、原文链接、历史来源和已看片段。草稿保存在 .runtime/story-drafts/，不会触发投稿。自定义剪辑也要沿用这份资料和分镜依据。
