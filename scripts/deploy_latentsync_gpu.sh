#!/usr/bin/env bash
# Turnkey deployment script for ByteDance LatentSync 1.6 (512x512 GPU Lip-Sync) on the Wan 2.2 GPU host.
# Usage on the GPU host: bash scripts/deploy_latentsync_gpu.sh /opt/latentsync
set -euo pipefail

TARGET_DIR="${1:-/opt/latentsync}"
mkdir -p "$TARGET_DIR"
cd "$TARGET_DIR"

if [ ! -d LatentSync ]; then
  git clone --depth 1 https://github.com/bytedance/LatentSync.git
fi
cd LatentSync

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
pip install "huggingface_hub[cli]"

huggingface-cli download ByteDance/LatentSync-1.6 \
  whisper/tiny.pt \
  latentsync_unet.pt \
  --local-dir checkpoints

echo "LatentSync 1.6 ready at $TARGET_DIR/LatentSync"
echo "Test command:"
echo "  source $TARGET_DIR/LatentSync/.venv/bin/activate && python -m scripts.inference \\"
echo "    --unet_config_path configs/unet/stage2_512.yaml \\"
echo "    --inference_ckpt_path checkpoints/latentsync_unet.pt \\"
echo "    --inference_steps 20 --guidance_scale 1.5 \\"
echo "    --video_path <clip.mp4> --audio_path <drive.wav> --video_out_path <out.mp4>"
