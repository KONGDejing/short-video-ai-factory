# Mac M3 私有配置迁移

当前交付为工程根目录的 `short-video-ai-factory-Mac-M3-配置包.zip`，只含配置、授权参数、
运营设置和轻量去重台账，不含媒体、模型、浏览器档案、完整数据库或旧发布队列。
旧的完整迁移压缩包已经删除。代码从 Git 获取，密码仅在本机
`.runtime/migration-delivery/configuration-only/配置包解密密钥.txt`，不包含在 ZIP 中。

解开 ZIP，运行 `解密配置.command`，按提示输入密码。新 Mac 克隆工程并安装
`deploy/requirements-mac-api.lock` 中的 Python 依赖后，在新工程根目录执行：

```bash
.venv/bin/python scripts/configuration_backup.py restore /实际解压位置/configuration-only
```

导入只接受尚未配置的全新克隆目录，默认关闭自动制作、发布与对标追踪。
重新安装运行依赖和模型、上传音色、扫码登录平台并验证新机网络后，再切换生产。
配置专用包不适用下方完整归档的 `setup_mac.command` 一键恢复流程。
先停止旧机生产服务，再开启新机任务，避免两台同时制作和发布。

配置导出采用文件和表字段白名单；不导出发布任务、完整数据库或音视频。
`scripts/configuration_backup.py snapshot .runtime/私有快照目录 --include-codex-auth`
生成的明文快照必须随后加密，不能上传 Git。去重台账保留来源身份和抽样画面指纹，
清理媒体后仍参与去重；历史缺失画面的记录不冒充已完整验证。

## 完整归档工具参考（本次不使用）

迁移包包含代码快照、前端成品、SQLite 业务数据和发布回执、素材与未发布成片、音色录音和校准参考、本地模型、平台浏览器档案、私人网络配置。私有包只给账号所有者本人使用，不进入 Git，也不放入网站 `/storage` 下载目录。密码不写在本文中。

Git 只保存迁移脚本、测试和不含真实凭据的依赖清单。`.githooks` 会检查提交与推送；新 Git 克隆需执行 `git config core.hooksPath .githooks`。检测规则不能替代人工检查，禁止用 `--no-verify` 绕过敏感文件告警。

## 从服务器取走

单文件交付时，只下载工程根目录的 `short-video-ai-factory-Mac-M3-迁移包.zip`。
外层是标准 ZIP，内层数据仍由 AES-256 加密。密码不在 ZIP 内，留在服务器
`.runtime/migration-delivery/mac-m3-20261204/迁移包解密密钥.txt` 供本人查看，无需再下载密码文件。
Mac 解开 ZIP 后运行其中的 `解密解压.command`，在提示时输入密码（输入过程不显示）。

以下为单文件 ZIP 内部的数据文件以及原始导出目录的说明：

导出目录中有四个交付文件：

- `short-video-ai-factory-mac-m3.tar.zst.gpg`：AES-256 加密包。
- 同名 `.sha256`：传输完整性校验。
- `解密解压.command`：Mac 解密和解压脚本。
- `迁移包解密密钥.txt`：私有解密密钥，请与包分开保管和传输，不贴聊天、不发 Git。

通过 VS Code 远程资源管理器的“下载”、SFTP 或 `scp` 取走文件。服务器上的未压缩快照仅用于校验，无须重复下载。没有公开 HTTP 下载链接。解压和首次安装需要足够空闲磁盘，建议至少预留包体积的四倍；安装依赖还需要联网。

## 在 Mac 上恢复

1. 使用 macOS 原生 ARM64 终端，建议 macOS 14 或以上。先安装 [Homebrew](https://brew.sh)。不要在 Rosetta 的 x86 终端安装。
2. 把三个普通交付文件和密钥文件放到一个只有自己可读的空目录。双击 `解密解压.command`；若 Finder 不允许双击，终端执行 `bash 解密解压.command`。
3. 将解压出的工程放在最终位置，再运行 `bash short-video-ai-factory/scripts/setup_mac.command`。安装时会重建 Mac 的 Python 3.12 API 环境和 Python 3.10 配音环境，安装 FFmpeg、Redis、浏览器及 Codex CLI。模型权重随包携带，不需要重复下载。脚本会实际合成一段本人音色试听；失败会停下并保留诊断，不会假报全部安装成功。
4. 在 Mac 上执行 `codex login status`，未登录时执行 `codex login`。包内 `.runtime/migration-credentials/codex-auth.json` 是私有灾备，不会自动覆盖你的 Mac 登录，也不承诺跨设备令牌有效。
5. 浏览器打开 `http://localhost:3000`，检查历史记录、音色和未发布作品。平台的原 Linux 档案保留在 `profile-linux-backup`；Mac 使用新档案，请在后台重新扫码。会话是否有效由平台决定。
6. 检查私人代理地址在 Mac 所在网络能否访问。本机 `127.0.0.1` 和服务器内网地址不会自动变成 Mac 可用的出口；程序不会擅自换线路或伪造 IP 属地。

首次只启动本机管理台，自动制作、自动发布和对标巡检关闭。管理台只监听 `127.0.0.1`，不会把凭据接口暴露到局域网或公网。`launchd` 负责登录后常驻；电脑关机或睡眠期间无法工作。

## 正式接替服务器

当前在线备份可以用来验证迁移和查看数据，不能直接接管发布，因为服务器可能在快照后获得新回执。

先在原服务器停止自动任务与连接器：

```bash
python3 scripts/factoryctl.py stop
systemctl --user stop short-video-ai-factory-kuaishou-transport.timer short-video-ai-factory-kuaishou-transport.service
```

然后用当前脚本导出一份最终包到新的工程外目录：

```bash
python3 scripts/private_migration.py export /你自己的私有备份目录/最终迁移 --include-codex-auth
```

在 Mac 的新空目录恢复最终包、完成安装与登录核验，再执行：

```bash
.venv/bin/python scripts/portable_runtime.py takeover --source-stopped
.venv/bin/python scripts/portable_runtime.py install --production
```

最终包必须标记为 `stopped_source`，在线包会拒绝接管。旧 Redis 队列不复制；浏览器旧命令移到 `commands-before-migration` 留档，历史提交回执保留。对标账号自动跟踪默认仍关闭，可在验证完访问方式后逐个恢复。

查看状态和停机：

```bash
.venv/bin/python scripts/portable_runtime.py doctor
.venv/bin/python scripts/portable_runtime.py stop
```

日志位于私有 `.runtime/*-mac.log`。不要把完整日志直接发到公共 issue，先脱敏。

## 验证范围

Linux 的虚拟环境、CUDA 库和 systemd 单元不直接用于 Mac。配音采用原 CosyVoice2 模型的 CPU 推理路径；Whisper 使用 CPU int8；视频使用 FFmpeg 软件编码。未声称已经适配或验证 MPS 加速。

Apple Silicon 依赖会针对 ARM64 单独解析，并在打包端运行恢复、路径、回执、队列隔离和兼容分支测试。当前没有连接用户的 Mac，Mac 真机完整配音、浏览器登录及投稿仍须在新机验收，不能把 Linux 测试当作 Mac 已跑通。

兼容性资料：[Playwright 安装要求](https://playwright.dev/python/docs/intro)、[PyTorch macOS 安装](https://docs.pytorch.org/get-started/locally/)、[CosyVoice 源码与依赖](https://github.com/FunAudioLLM/CosyVoice)。
