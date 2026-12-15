#!/bin/bash
# setup_mac.sh —— 一键安装 enhance.py 依赖（macOS）
set -e
cd "$(dirname "$0")"

echo "=== enhance.py 环境安装 (macOS) ==="

command -v python3 >/dev/null 2>&1 || {
  echo "[错误] 未找到 python3，请先安装：https://www.python.org/downloads/"
  exit 1
}
echo "[0] Python: $(command -v python3) ($(python3 --version 2>&1))"

# 1. FFmpeg：有系统 ffmpeg 就用，否则装 imageio-ffmpeg 到本地 .venv
if command -v ffmpeg >/dev/null 2>&1; then
  echo "[1/3] 检测到系统 ffmpeg：$(command -v ffmpeg)"
else
  echo "[1/3] 未找到系统 ffmpeg，创建本地 .venv 并安装 imageio-ffmpeg ..."
  python3 -m venv .venv
  .venv/bin/pip install --quiet --upgrade pip
  .venv/bin/pip install --quiet imageio-ffmpeg
fi

# 2. realesrgan-ncnn-vulkan
echo "[2/3] 下载 realesrgan-ncnn-vulkan (macOS, 约 40MB) ..."
mkdir -p tools
curl -L --retry 3 -o tools/realesrgan.zip \
  "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-macos.zip"
( cd tools && unzip -o realesrgan.zip && rm -f realesrgan.zip )
find tools -name "realesrgan-ncnn-vulkan*" -type f -exec chmod +x {} \; 2>/dev/null || true

echo "[3/3] 完成！"
echo
echo "用法（在 enhance.py 所在目录）："
echo "  python3 enhance.py info 视频.mp4"
echo "  python3 enhance.py upscale 视频.mp4 输出.mp4 --scale 4"
echo "  python3 enhance.py quality 视频.mp4 输出.mp4"
echo "  python3 enhance.py inflate 视频.mp4 输出.mp4"
echo "  python3 enhance.py fps 视频.mp4 输出.mp4"
