#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
keep60.py —— 让 60/120 帧视频上传抖音/快手等平台后仍保持高帧率

原理（复刻开源项目 ut0ku/120fps-method，MIT License）：
  平台的转码器会读取 MP4/MOV 容器里 mvhd(影片头) 和 mdhd(媒体头) 两个 box 的
  timescale(时间基准) 与 duration(时长) 来判断帧率。
  本脚本把这两个 box 的 timescale 和 duration 都【除以 divider】：
        60 帧  -> divider = 2
        120 帧 -> divider = 4
  而 stts(逐帧时长) 保持不变，从而制造"容器声明的时长"与"逐帧时间戳"之间的分歧：
    - 本地播放器(电脑) 按 stts 逐帧播放 -> 时间被拉长 -> 你看到的"慢放"
    - 平台转码器 按 mdhd.duration / timescale 算 -> 时长不变、帧数不变 -> 帧率仍是 60/120
  视频/音频数据一个字节都不动，只改写几十字节的元数据。

用法：
  python keep60.py inspect  <输入.mp4>            # 查看帧率/时间基准/时长，含补丁后的分歧
  python keep60.py patch    <输入.mp4> <输出.mp4>  # 打补丁（自动识别 60/120）
  python keep60.py patch    <输入.mp4> <输出.mp4> --fps 60
  python keep60.py prep     <输入.mp4> <输出.mp4>  # 先重编码成干净的 CFR 60 帧（再 patch）

提示：
  - 补丁后的文件在电脑本地播放会"慢放/音画不同步"是正常现象，不是坏文件。
  - 请从电脑端上传到平台；上传后在电脑网页可能看起来异常，手机 App 里正常。
  - 平台转码策略会更新，效果需实测；本脚本只负责产出"正确构造"的文件。
"""

import argparse
import os
import struct
import subprocess
import sys


# ----------------------------------------------------------------------------
# FFmpeg 定位：优先用 imageio-ffmpeg 自带二进制（无需系统安装），否则用 PATH 里的
# ----------------------------------------------------------------------------
def get_ffmpeg():
    import glob
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if os.path.exists(exe):
            return exe
    except Exception:
        pass
    # 兜底：在常见位置找 imageio-ffmpeg 打包的静态二进制
    candidates = glob.glob(os.path.join(
        sys.prefix, "lib", "python*", "site-packages",
        "imageio_ffmpeg", "binaries", "ffmpeg-*"))
    script_dir = os.path.dirname(os.path.abspath(__file__))
    candidates += glob.glob(os.path.join(
        script_dir, ".venv", "lib", "python*", "site-packages",
        "imageio_ffmpeg", "binaries", "ffmpeg-*"))
    for c in candidates:
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    from shutil import which
    exe = which("ffmpeg")
    if exe:
        return exe
    return None


# ----------------------------------------------------------------------------
# 极简 ISO BMFF (MP4/MOV) box 解析
# ----------------------------------------------------------------------------
def _box_header(data, pos, end):
    """返回 (box_start, type, size, header_len) 或 None。"""
    if pos + 8 > end:
        return None
    (size,) = struct.unpack_from(">I", data, pos)
    typ = bytes(data[pos + 4:pos + 8])
    hdr = 8
    if size == 1:  # 64 位扩展长度
        if pos + 16 > end:
            return None
        (size,) = struct.unpack_from(">Q", data, pos + 8)
        hdr = 16
    elif size == 0:  # 延伸到文件末尾
        size = end - pos
    if size < hdr:
        return None
    if pos + size > end:  # 越界保护
        size = end - pos
    return (pos, typ, size, hdr)


# 已知的容器类 box：只有这些才可能包含子 box（叶子 box 的负载是数据，不能递归）
_CONTAINER_TYPES = {
    b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf",
    b"mvex", b"moof", b"traf", b"mfra", b"udta", b"meta", b"ilst",
    b"wave", b"gmhd", b"sinf", b"schi", b"iprp", b"ipco",
}


def _walk(data, start, end, wanted, descend_all=True):
    """递归遍历 box；返回匹配 wanted 的 [(box_start, type, size, header_len)]。"""
    found = []
    pos = start
    while pos + 8 <= end:
        h = _box_header(data, pos, end)
        if h is None:
            break
        box_start, typ, size, hdr = h
        if typ in wanted:
            found.append((box_start, typ, size, hdr))
        # 只有容器类 box 才递归，避免把叶子 box 的负载当 box 头误解析
        if descend_all and typ in _CONTAINER_TYPES:
            found += _walk(data, box_start + hdr, box_start + size, wanted, descend_all)
        pos = box_start + size
    return found


def _u32(data, off):
    return struct.unpack_from(">I", data, off)[0]


def _fullbox_timescale_duration(data, payload_start):
    """payload_start 指向 version 字节。返回 (version, timescale_off, dur_off, dur_is64)。"""
    version = data[payload_start]
    if version == 0:
        return version, payload_start + 12, payload_start + 16, False
    else:  # version 1: creation/modification 各 8 字节
        return version, payload_start + 20, payload_start + 24, True


# ----------------------------------------------------------------------------
# 帧率检测：读视频轨的 mdhd.timescale 与 stts 首个样本时长
# ----------------------------------------------------------------------------
def _read_stts(data, stbl_start, stbl_end):
    """返回 (样本总数, 首个样本时长) 或 None。"""
    for bs, typ, size, hdr in _walk(data, stbl_start, stbl_end, {b"stts"}):
        p = bs + hdr
        if p + 8 > bs + size:
            continue
        entry_count = _u32(data, p + 4)
        total = 0
        first_delta = None
        off = p + 8
        for _ in range(entry_count):
            if off + 8 > bs + size:
                break
            cnt = _u32(data, off)
            delta = _u32(data, off + 4)
            if first_delta is None:
                first_delta = delta
            total += cnt
            off += 8
        return total, first_delta
    return None


def detect_video_fps(data):
    """返回视频轨帧率(float)；无法识别返回 None。"""
    top = _walk(data, 0, len(data), {b"moov"}, descend_all=False)
    if not top:
        return None
    moov_start, _, moov_size, moov_hdr = top[0]
    moov_end = moov_start + moov_size

    for mv_start, typ, size, hdr in _walk(data, moov_start + moov_hdr, moov_end, {b"trak"}):
        trak_end = mv_start + size
        # 找 handler 类型（vide 视频 / soun 音频）
        hdlr_type = None
        mdhd_ts = None
        stbl_range = None
        for bs, t2, s2, h2 in _walk(data, mv_start + hdr, trak_end,
                                    {b"mdia", b"hdlr", b"mdhd", b"stbl"}):
            if t2 == b"hdlr" and hdlr_type is None:
                p = bs + h2
                if p + 12 <= bs + s2:
                    hdlr_type = data[p + 8:p + 12]
            elif t2 == b"mdhd" and mdhd_ts is None:
                p = bs + h2
                ver, ts_off, _, _ = _fullbox_timescale_duration(data, p)
                if ts_off + 4 <= bs + s2:
                    mdhd_ts = _u32(data, ts_off)
            elif t2 == b"stbl" and stbl_range is None:
                stbl_range = (bs, s2, h2)
        if hdlr_type == b"vide" and mdhd_ts and stbl_range:
            bs, s2, h2 = stbl_range
            got = _read_stts(data, bs + h2, bs + s2)
            if got:
                total, delta = got
                if total and delta:
                    return mdhd_ts / delta
    return None


def inspect_boxes(data, label):
    """打印 mvhd / 各轨 mdhd 与视频 stts 的信息。"""
    print(f"--- {label} ---")
    moovs = _walk(data, 0, len(data), {b"moov"}, descend_all=False)
    if not moovs:
        print("  (未找到 moov)")
        return
    moov_start, _, moov_size, moov_hdr = moovs[0]
    moov_end = moov_start + moov_size

    for bs, typ, size, hdr in _walk(data, moov_start + moov_hdr, moov_end, {b"mvhd", b"trak"}):
        if typ == b"mvhd":
            p = bs + hdr
            ver, ts_off, dur_off, is64 = _fullbox_timescale_duration(data, p)
            ts = _u32(data, ts_off)
            dur = struct.unpack_from(">Q", data, dur_off)[0] if is64 else _u32(data, dur_off)
            print(f"  mvhd: timescale={ts} duration={dur}  (影片时长 {dur/ts:.3f}s)")
        else:  # trak
            trak_end = bs + size
            kind = "?"
            mdhd_info = None
            stbl_range = None
            for b2, t2, s2, h2 in _walk(data, bs + hdr, trak_end, {b"mdia", b"hdlr", b"mdhd", b"stbl"}):
                if t2 == b"hdlr" and kind == "?":
                    pp = b2 + h2
                    if pp + 12 <= b2 + s2:
                        kind = data[pp + 8:pp + 12].decode("latin1")
                elif t2 == b"mdhd":
                    pp = b2 + h2
                    ver, ts_off, dur_off, is64 = _fullbox_timescale_duration(data, pp)
                    mdhd_info = (_u32(data, ts_off),
                                 struct.unpack_from(">Q", data, dur_off)[0] if is64 else _u32(data, dur_off))
                elif t2 == b"stbl":
                    stbl_range = (b2, s2, h2)
            line = f"  trak({kind}): "
            if mdhd_info:
                ts, dur = mdhd_info
                line += f"mdhd timescale={ts} duration={dur} ({dur/ts:.3f}s)"
            print(line)
            if kind == "vide" and mdhd_info and stbl_range:
                ts, dur = mdhd_info
                b2, s2, h2 = stbl_range
                got = _read_stts(data, b2 + h2, b2 + s2)
                if got:
                    total, delta = got
                    fps_stts = ts / delta if delta else 0
                    fps_dur = total / (dur / ts) if dur else 0
                    print(f"        stts: 样本数={total} 每帧={delta} ticks  "
                          f"=> 按逐帧时间戳 fps={fps_stts:.3f} | 按容器时长 fps={fps_dur:.3f}")


# ----------------------------------------------------------------------------
# 补丁核心
# ----------------------------------------------------------------------------
def patch_file(data, divider):
    """把 mvhd 与 mdhd 的 timescale/duration 都除以 divider。返回统计。"""
    buf = bytearray(data)
    counts = {"mvhd": 0, "mdhd": 0}
    for bs, typ, size, hdr in _walk(buf, 0, len(buf), {b"mvhd", b"mdhd"}):
        p = bs + hdr  # version 字节
        ver, ts_off, dur_off, is64 = _fullbox_timescale_duration(buf, p)
        end = bs + size
        if ts_off + 4 > end or dur_off + (8 if is64 else 4) > end:
            continue
        ts = _u32(buf, ts_off)
        struct.pack_into(">I", buf, ts_off, max(1, ts // divider))
        if is64:
            dur = struct.unpack_from(">Q", buf, dur_off)[0]
            struct.pack_into(">Q", buf, dur_off, max(1, dur // divider))
        else:
            dur = _u32(buf, dur_off)
            struct.pack_into(">I", buf, dur_off, max(1, dur // divider))
        counts[typ.decode("latin1")] += 1
    return bytes(buf), counts


# ----------------------------------------------------------------------------
# 命令实现
# ----------------------------------------------------------------------------
def cmd_inspect(args):
    data = open(args.input, "rb").read()
    fps = detect_video_fps(data)
    print(f"逐帧时间戳帧率(本地播放器视角): {fps:.3f} fps" if fps else "逐帧时间戳帧率: 无法识别")
    inspect_boxes(data, "原始文件")


def cmd_patch(args):
    data = open(args.input, "rb").read()
    fps = args.fps or detect_video_fps(data)
    if fps is None:
        print("错误：无法识别帧率，请用 --fps 指定。", file=sys.stderr)
        sys.exit(1)
    fps = round(fps)
    if fps not in (60, 120):
        print(f"错误：仅支持 60 / 120 帧输入，当前 {fps}。", file=sys.stderr)
        sys.exit(1)
    divider = 2 if fps == 60 else 4
    print(f"输入帧率 {fps} -> divider={divider}")

    inspect_boxes(data, "补丁前")
    out, counts = patch_file(data, divider)
    with open(args.output, "wb") as f:
        f.write(out)
    print(f"补丁完成: mvhd x{counts['mvhd']}, mdhd x{counts['mdhd']}")
    inspect_boxes(out, "补丁后")
    print(f"\n已写出: {args.output}")
    print("提示：本地播放若慢放/音画不同步属正常；请从电脑端上传，手机 App 查看效果。")


def cmd_prep(args):
    ff = get_ffmpeg()
    if not ff:
        print("错误：未找到 ffmpeg。可先安装 imageio-ffmpeg 或系统 ffmpeg。", file=sys.stderr)
        sys.exit(1)
    cmd = [
        ff, "-hide_banner", "-y",
        "-i", args.input,
        "-c:v", "libx264", "-preset", "slow", "-crf", "18",
        "-r", "60", "-g", "120", "-keyint_min", "120", "-sc_threshold", "0",
        "-pix_fmt", "yuv420p", "-profile:v", "high",
        "-c:a", "aac", "-b:a", "192k",
        args.output,
    ]
    print("重编码为干净 CFR 60 帧（H.264 High）...")
    print("$", " ".join(cmd))
    subprocess.run(cmd, check=True)
    data = open(args.output, "rb").read()
    fps = detect_video_fps(data)
    print(f"完成。输出帧率: {fps:.3f} fps" if fps else "完成。")


def main():
    ap = argparse.ArgumentParser(description="让 60/120 帧视频上传平台后保持高帧率")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("inspect", help="查看文件的帧率与时间基准")
    p.add_argument("input")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("patch", help="打补丁（保持高帧率）")
    p.add_argument("input")
    p.add_argument("output")
    p.add_argument("--fps", type=int, choices=[60, 120], default=None)
    p.set_defaults(func=cmd_patch)

    p = sub.add_parser("prep", help="重编码为干净的 CFR 60 帧")
    p.add_argument("input")
    p.add_argument("output")
    p.set_defaults(func=cmd_prep)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
