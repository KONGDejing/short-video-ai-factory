#!/bin/bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
if ! command -v gpg >/dev/null || ! command -v zstd >/dev/null; then
  if ! command -v brew >/dev/null; then
    echo '请先安装 Homebrew（https://brew.sh），再双击此脚本。'; exit 1
  fi
  brew install gnupg zstd
fi
archive='short-video-ai-factory-mac-m3.tar.zst.gpg'
key='迁移包解密密钥.txt'
shasum -a 256 -c "$archive.sha256"
if [ -e short-video-ai-factory ]; then echo '目标目录已存在，请在空目录解压，避免覆盖。'; exit 1; fi
temp_dir=$(mktemp -d ./migration-unpack.XXXXXX)
trap 'rm -rf -- "$temp_dir"' EXIT
# Finish authenticated decryption before parsing/extracting the archive.
if [ -f "$key" ]; then
  gpg --batch --pinentry-mode loopback --passphrase-file "$key" --decrypt --output "$temp_dir/data.tar.zst" "$archive"
else
  read -r -s -p '输入迁移包解密密码：' migration_password
  echo
  printf '%s\n' "$migration_password" | gpg --batch --pinentry-mode loopback --passphrase-fd 0 --decrypt --output "$temp_dir/data.tar.zst" "$archive"
  unset migration_password
fi
zstd -d -q "$temp_dir/data.tar.zst" -o "$temp_dir/data.tar"
tar -xf "$temp_dir/data.tar" -C "$temp_dir"
mv -- "$temp_dir/short-video-ai-factory" ./short-video-ai-factory
echo '解压完成。请双击 short-video-ai-factory/scripts/setup_mac.command。'
