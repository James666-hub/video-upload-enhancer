#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
enhance.py —— 抖音/快手 视频上传优化工具（保帧率 + 保画质 + AI 超分）
跨平台：Windows / macOS / Linux；AI 超分支持 NVIDIA GPU（RTX 5060 等，走 Vulkan）。

子命令：
  info     查看视频信息（帧率/时长/编码/分辨率）
  fps      保帧率补丁（60/120 帧上传后保持）—— 无损，只改元数据
  inflate  保画质补丁（NoBlur 式，跳过平台激进压缩）—— 无损，只改容器
  quality  重编码为平台友好的高质量 H.264（标准格式 / 恒定帧率）
  upscale  AI 超分·清晰化（Real-ESRGAN，逐帧放大，可用 GPU）

依赖：
  Python 3.8+；FFmpeg（quality/upscale 需要）；realesrgan-ncnn-vulkan（upscale 需要）
  先运行 setup_mac.sh 或 setup_windows.bat 一键装好依赖。

典型用法：
  python3 enhance.py info 视频.mp4
  python3 enhance.py upscale 视频.mp4 清晰版.mp4 --scale 4        # AI 超分
  python3 enhance.py quality 视频.mp4 标准版.mp4                   # 重编码标准化
  python3 enhance.py inflate 视频.mp4 上传版.mp4                   # 跳过压缩（无损）
  python3 enhance.py fps 视频.mp4 高帧版.mp4                        # 保 60/120 帧
"""

import argparse
import glob
import os
import shutil
import subprocess
import sys
import tempfile

from keep60 import patch_file as fps_patch
from keep60 import detect_video_fps
from quality_patch import quality_patch


# ----------------------------------------------------------------------------
# 工具定位
# ----------------------------------------------------------------------------
def get_ffmpeg():
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if os.path.exists(exe):
            return exe
    except Exception:
        pass
    script_dir = os.path.dirname(os.path.abspath(__file__))
    # 兼容 Unix (lib/python*/site-packages) 与 Windows (Lib/site-packages) 布局
    roots = [sys.prefix, os.path.join(script_dir, ".venv")]
    tails = [
        os.path.join("lib", "python*", "site-packages", "imageio_ffmpeg", "binaries", "ffmpeg-*"),
        os.path.join("Lib", "site-packages", "imageio_ffmpeg", "binaries", "ffmpeg-*"),
        os.path.join("site-packages", "imageio_ffmpeg", "binaries", "ffmpeg-*"),
    ]
    for root in roots:
        for tail in tails:
            for c in glob.glob(os.path.join(root, tail)):
                if os.path.isfile(c) and (c.endswith(".exe") or os.access(c, os.X_OK)):
                    return c
    exe = shutil.which("ffmpeg")
    return exe


def find_realesrgan():
    tools_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools")
    candidates = []
    if os.path.isdir(tools_dir):
        for root, _dirs, files in os.walk(tools_dir):
            for f in files:
                if f.lower().startswith("realesrgan-ncnn-vulkan"):
                    candidates.append(os.path.join(root, f))
    for name in ("realesrgan-ncnn-vulkan", "realesrgan-ncnn-vulkan.exe"):
        exe = shutil.which(name)
        if exe:
            candidates.append(exe)
    for c in candidates:
        if os.path.isfile(c) and (c.endswith(".exe") or os.access(c, os.X_OK)):
            return c
    return candidates[0] if candidates else None


def _run(cmd, cwd=None):
    print("$", " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True)


def _die(msg):
    print("[错误]", msg, file=sys.stderr)
    sys.exit(1)


# ----------------------------------------------------------------------------
# 各子命令
# ----------------------------------------------------------------------------
def cmd_info(args):
    data = open(args.input, "rb").read()
    fps = detect_video_fps(data)
    print(f"文件: {args.input}")
    print(f"大小: {os.path.getsize(args.input) / 1048576:.1f} MB")
    if fps:
        print(f"帧率: {fps:.3f} fps")
    else:
        print("帧率: 无法识别（可能不是 MP4/MOV）")
    ff = get_ffmpeg()
    if ff:
        r = subprocess.run([ff, "-hide_banner", "-i", args.input],
                           capture_output=True, text=True)
        for line in (r.stderr or "").splitlines():
            if "Duration" in line or "Stream #" in line or "Video:" in line or "Audio:" in line:
                print("  " + line.strip())


def cmd_fps(args):
    data = open(args.input, "rb").read()
    fps = args.fps or detect_video_fps(data)
    if fps is None:
        _die("无法识别帧率，请用 --fps 指定")
    fps = round(fps)
    if fps not in (60, 120):
        _die(f"仅支持 60 / 120 帧输入，当前约 {fps} 帧（本工具不做补帧）")
    divider = 2 if fps == 60 else 4
    out, _ = fps_patch(data, divider)
    open(args.output, "wb").write(out)
    print(f"完成：{fps} 帧保帧率补丁 -> {args.output}")
    print("提示：本地播放会慢放/音画不同步属正常，请从电脑端上传、手机 App 查看。")


def cmd_inflate(args):
    data = open(args.input, "rb").read()
    out, changed, valid = quality_patch(data, args.multiplier)
    if not valid:
        _die("容器无效：未找到 moov")
    open(args.output, "wb").write(out)
    print(f"完成：保画质补丁（sample table 放大 {args.multiplier}x）-> {args.output}")
    print("提示：该文件仅供上传，本地播放可能异常/音画不同步，属正常现象。")


def cmd_quality(args):
    ff = get_ffmpeg()
    if not ff:
        _die("未找到 FFmpeg。请先运行 setup 脚本，或安装 imageio-ffmpeg / 系统 ffmpeg。")
    cmd = [ff, "-hide_banner", "-y", "-i", args.input,
           "-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf),
           "-pix_fmt", "yuv420p", "-profile:v", "high",
           "-movflags", "+faststart",
           "-c:a", "aac", "-b:a", "192k"]
    if args.fps:
        cmd += ["-r", str(args.fps)]
    cmd += [args.output]
    _run(cmd)
    print(f"完成：高质量重编码（CRF {args.crf}, preset {args.preset}, faststart）-> {args.output}")


def cmd_upscale(args):
    ff = get_ffmpeg()
    rs = find_realesrgan()
    if not ff:
        _die("未找到 FFmpeg。请先运行 setup 脚本。")
    if not rs:
        _die("未找到 realesrgan-ncnn-vulkan。请先运行 setup_mac.sh / setup_windows.bat。")

    fps = args.fps or detect_video_fps(open(args.input, "rb").read()) or 30.0
    tmp = tempfile.mkdtemp(prefix="enhance_upscale_")
    try:
        frames_in = os.path.join(tmp, "in")
        frames_out = os.path.join(tmp, "out")
        os.makedirs(frames_in)
        os.makedirs(frames_out)

        print(f"[1/3] 提取帧（{fps:.3f} fps, 无损 PNG）...")
        _run([ff, "-hide_banner", "-v", "error", "-i", args.input,
              "-vsync", "0", os.path.join(frames_in, "f_%08d.png")])

        print("[2/3] Real-ESRGAN 超分中（GPU 加速）...")
        rs_cmd = [rs, "-i", frames_in, "-o", frames_out,
                  "-s", str(args.scale), "-n", args.model]
        if args.gpu is not None:
            rs_cmd += ["-g", str(args.gpu)]
        if args.tile:
            rs_cmd += ["-t", str(args.tile)]
        if args.tta:
            rs_cmd += ["-x"]
        _run(rs_cmd, cwd=os.path.dirname(rs))

        print("[3/3] 合成视频（H.264 High 高质量）...")
        out_pattern = os.path.join(frames_out, "f_%08d.png")
        if not glob.glob(os.path.join(frames_out, "f_*.png")):
            # realesrgan 输出命名与输入一致；若不一致则用第一个可用图片的序号重建
            _die("超分输出目录里没找到图片，可能模型名/参数有误。")
        _run([ff, "-hide_banner", "-v", "error",
              "-framerate", str(fps), "-i", out_pattern,
              "-i", args.input,
              "-map", "0:v", "-map", "1:a?",
              "-c:v", "libx264", "-preset", "slow", "-crf", "16",
              "-pix_fmt", "yuv420p", "-profile:v", "high",
              "-c:a", "copy", "-shortest",
              args.output])
        print(f"完成：AI 超分 {args.scale}x -> {args.output}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="抖音/快手视频上传优化（保帧率 + 保画质 + AI 超分）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("info", help="查看视频信息")
    p.add_argument("input")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("fps", help="保帧率补丁（60/120 帧上传后保持）")
    p.add_argument("input")
    p.add_argument("output")
    p.add_argument("--fps", type=int, choices=[60, 120], default=None)
    p.set_defaults(func=cmd_fps)

    p = sub.add_parser("inflate", help="保画质补丁（NoBlur 式，跳过平台压缩）")
    p.add_argument("input")
    p.add_argument("output")
    p.add_argument("--multiplier", type=int, default=10)
    p.set_defaults(func=cmd_inflate)

    p = sub.add_parser("quality", help="重编码为平台友好高质量 H.264")
    p.add_argument("input")
    p.add_argument("output")
    p.add_argument("--crf", type=int, default=16, help="越低越清晰，默认 16")
    p.add_argument("--preset", default="slow", choices=["ultrafast", "veryfast", "fast", "medium", "slow", "slower"])
    p.add_argument("--fps", type=float, default=None, help="强制输出帧率（可选）")
    p.set_defaults(func=cmd_quality)

    p = sub.add_parser("upscale", help="AI 超分/清晰化（Real-ESRGAN）")
    p.add_argument("input")
    p.add_argument("output")
    p.add_argument("--scale", type=int, default=4, choices=[2, 3, 4], help="放大倍数，默认 4")
    p.add_argument("--model", default="realesrgan-x4plus",
                   choices=["realesrgan-x4plus", "realesrgan-x4plus-anime",
                            "realesr-animevideov3", "realesrgan-x4mini"],
                   help="模型：x4plus 真实/照片，x4plus-anime 动漫")
    p.add_argument("--gpu", type=int, default=None, help="GPU 编号（默认自动）")
    p.add_argument("--tile", type=int, default=0, help="分块大小，默认自动（显存不足时调小，如 256）")
    p.add_argument("--tta", action="store_true", help="TTA 增强画质（更慢）")
    p.add_argument("--fps", type=float, default=None, help="输出帧率（默认保持输入帧率）")
    p.set_defaults(func=cmd_upscale)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
