#!/bin/bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")/.."
if [ "$(uname -s)" != Darwin ] || [ "$(uname -m)" != arm64 ]; then
  echo '此安装脚本适用于 Apple Silicon Mac，请在 Mac 原生终端运行。'; exit 1
fi
if ! command -v brew >/dev/null; then echo '先从 https://brew.sh 安装 Homebrew，再运行本脚本。'; exit 1; fi
brew install uv ffmpeg redis node
uv python install 3.12 3.10
if [ ! -x .venv/bin/python ]; then uv venv --python 3.12 .venv; fi
uv pip install --python .venv/bin/python -r deploy/requirements-mac-api.lock
.venv/bin/python scripts/private_migration.py restore .
.venv/bin/python -m playwright install chromium
if [ ! -x backend/engines/CosyVoice/.venv/bin/python ]; then uv venv --python 3.10 backend/engines/CosyVoice/.venv; fi
uv pip install --python backend/engines/CosyVoice/.venv/bin/python --build-constraint deploy/mac-build-constraints.txt -r deploy/requirements-mac-voice.lock
mkdir -p "$HOME/Library/Fonts"
cp -n backend/storage/fonts/*.ttc "$HOME/Library/Fonts/" || true
if ! command -v codex >/dev/null; then npm install -g @openai/codex; fi
echo '模型订阅需在本机验证：codex login status；未登录时运行 codex login。'
echo '私有包中保留了原凭据备份，但不会覆盖本机现有的 Codex 登录。'
.venv/bin/python scripts/portable_runtime.py doctor
.venv/bin/python scripts/portable_runtime.py voice-test
.venv/bin/python scripts/portable_runtime.py install
open http://localhost:3000
echo '已以待机模式启动。先核对配置、音色、平台登录和网络，再按迁移说明切换生产。'
