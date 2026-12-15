# -*- coding: utf-8 -*-
"""
quality_patch.py —— NoBlur 式"保画质"容器补丁（跳过平台激进压缩）

原理（复刻开源项目 irgifebry/NoBlur，MIT License）：
  把 MP4 容器的 sample table（stts/stsz/stsc/stco 或 co64）放大 10 倍，
  并在文件末尾追加每样本 8~16 字节的"假样本"；同时把 moov 挪到 mdat 之前、
  ftyp 改写为 isom。平台看到"高密度视频"会跳过激进的二次压缩。
  视频/音频数据本身不重编码，100% 原始画质。

流程（与 NoBlur app.js 一致）：
  1. normalize_container(...)  重排容器（moov 前置 + ftyp isom + 修正 chunk 偏移）
  2. inflate_sample_table_video(..., multiplier=10)  放大 sample table
"""

import struct


# ----------------------------------------------------------------------------
# 基础读写
# ----------------------------------------------------------------------------
def _u32(data, off):
    return struct.unpack_from(">I", data, off)[0]


def _u64(data, off):
    return (_u32(data, off) << 32) | _u32(data, off + 4)


def _w32(data, off, v):
    struct.pack_into(">I", data, off, v & 0xFFFFFFFF)


def _w64(data, off, v):
    v &= 0xFFFFFFFFFFFFFFFF
    struct.pack_into(">I", data, off, (v >> 32) & 0xFFFFFFFF)
    struct.pack_into(">I", data, off + 4, v & 0xFFFFFFFF)


def _find(boxes, typ):
    for b in boxes:
        if b["type"] == typ:
            return b
    return None


# ----------------------------------------------------------------------------
# Box 解析（与 NoBlur parseBoxes 完全一致）
# ----------------------------------------------------------------------------
def parse_boxes(data, start, end):
    boxes = []
    offset = start
    while offset + 8 <= end:
        raw_size = _u32(data, offset)
        is64 = False
        if raw_size == 0:
            size = end - offset
        elif raw_size == 1:
            is64 = True
            if offset + 16 > end:
                break
            hi = _u32(data, offset + 8)
            lo = _u32(data, offset + 12)
            size = (hi << 32) + lo
            if size > 9007199254740991:  # Number.MAX_SAFE_INTEGER
                break
        else:
            size = raw_size
        if size < 8 or offset + size > end:
            break
        typ = bytes(data[offset + 4:offset + 8]).decode("latin1")
        boxes.append({"offset": offset, "size": size, "type": typ,
                      "end": offset + size, "is64": is64})
        offset += size
    return boxes


def _hdr_size(box):
    return 16 if box["is64"] else 8


def find_handler_type(data, hdlr_box):
    start = hdlr_box["offset"] + 8
    end = hdlr_box["end"]
    for i in range(start, end - 3):
        if bytes(data[i:i + 4]) == b"vide":
            return "vide"
    return None


def detect_codec_from_stbl(data, stbl_box):
    children = parse_boxes(data, stbl_box["offset"] + _hdr_size(stbl_box), stbl_box["end"])
    stsd = _find(children, "stsd")
    if not stsd:
        return "unknown"
    content_start = stsd["offset"] + _hdr_size(stsd)
    if content_start + 16 > stsd["end"]:
        return "unknown"
    return bytes(data[content_start + 12:content_start + 16]).decode("latin1")


def detect_video_codec_from_moov(data, moov_box):
    moov_children = parse_boxes(data, moov_box["offset"] + _hdr_size(moov_box), moov_box["end"])
    for trak in [b for b in moov_children if b["type"] == "trak"]:
        trak_children = parse_boxes(data, trak["offset"] + _hdr_size(trak), trak["end"])
        mdia = _find(trak_children, "mdia")
        if not mdia:
            continue
        mdia_children = parse_boxes(data, mdia["offset"] + _hdr_size(mdia), mdia["end"])
        minf = _find(mdia_children, "minf")
        if not minf:
            continue
        minf_children = parse_boxes(data, minf["offset"] + _hdr_size(minf), minf["end"])
        stbl = _find(minf_children, "stbl")
        if not stbl:
            continue
        return detect_codec_from_stbl(data, stbl)
    return "unknown"


def _update_box_size(data, box, added_bytes):
    if box["is64"]:
        _w64(data, box["offset"] + 8, box["size"] + added_bytes)
    else:
        _w32(data, box["offset"], box["size"] + added_bytes)


def _update_chunk_offsets(data, box_start, box_end, delta):
    container_types = {"moov", "trak", "mdia", "minf", "stbl"}
    for box in parse_boxes(data, box_start, box_end):
        if box["type"] == "stco":
            hdr = _hdr_size(box)
            count = _u32(data, box["offset"] + hdr + 4)
            for i in range(count):
                pos = box["offset"] + hdr + 8 + i * 4
                _w32(data, pos, (_u32(data, pos) + delta) & 0xFFFFFFFF)
        elif box["type"] == "co64":
            hdr = _hdr_size(box)
            count = _u32(data, box["offset"] + hdr + 4)
            for i in range(count):
                pos = box["offset"] + hdr + 8 + i * 8
                _w64(data, pos, (_u64(data, pos) + delta) & 0xFFFFFFFFFFFFFFFF)
        elif box["type"] in container_types:
            _update_chunk_offsets(data, box["offset"] + _hdr_size(box), box["end"], delta)


# ----------------------------------------------------------------------------
# normalize（moov 前置 + ftyp isom）
# ----------------------------------------------------------------------------
def _build_ftyp(is_hevc):
    if is_hevc:
        b = bytearray(32)
        _w32(b, 0, 32)
        b[4:8] = b"ftyp"
        b[8:12] = b"iso4"
        _w32(b, 12, 0x00000200)
        b[16:20] = b"isom"
        b[20:24] = b"iso2"
        b[24:28] = b"hvc1"
        b[28:32] = b"mp41"
        return bytes(b)
    b = bytearray(28)
    _w32(b, 0, 28)
    b[4:8] = b"ftyp"
    b[8:12] = b"isom"
    _w32(b, 12, 0x00000200)
    b[16:20] = b"isom"
    b[20:24] = b"iso2"
    b[24:28] = b"mp41"
    return bytes(b)


def normalize_container(data):
    file_size = len(data)
    top = parse_boxes(data, 0, file_size)
    ftyp_box = _find(top, "ftyp")
    moov_box = _find(top, "moov")
    mdat_box = _find(top, "mdat")

    if not moov_box:
        return {"bytes": data, "changed": False, "valid": False}
    if not mdat_box:
        return {"bytes": data, "changed": False, "valid": True}

    moov_before_mdat = moov_box["offset"] < mdat_box["offset"]
    needs_ftyp_rewrite = False
    ftyp_bytes = None
    if ftyp_box:
        content = data[ftyp_box["offset"] + _hdr_size(ftyp_box):ftyp_box["end"]]
        if content[0:4].decode("latin1") != "isom":
            needs_ftyp_rewrite = True
            codec = detect_video_codec_from_moov(data, moov_box)
            ftyp_bytes = _build_ftyp(codec in ("hvc1", "hev1"))

    if moov_before_mdat and not needs_ftyp_rewrite:
        return {"bytes": data, "changed": False, "valid": True}

    ftyp_size = len(ftyp_bytes) if (needs_ftyp_rewrite and ftyp_bytes) else (ftyp_box["size"] if ftyp_box else 0)
    moov_size = moov_box["size"]
    mdat_size = mdat_box["size"]
    new = bytearray(ftyp_size + moov_size + mdat_size)
    write_pos = 0

    if needs_ftyp_rewrite and ftyp_bytes:
        new[write_pos:write_pos + len(ftyp_bytes)] = ftyp_bytes
        write_pos += len(ftyp_bytes)
    elif ftyp_box:
        new[write_pos:write_pos + ftyp_box["size"]] = data[ftyp_box["offset"]:ftyp_box["end"]]
        write_pos += ftyp_box["size"]

    new[write_pos:write_pos + moov_size] = data[moov_box["offset"]:moov_box["end"]]
    new_moov_offset = write_pos
    write_pos += moov_size

    new[write_pos:write_pos + mdat_size] = data[mdat_box["offset"]:mdat_box["end"]]
    new_mdat_offset = new_moov_offset + moov_size

    chunk_offset_delta = new_mdat_offset - mdat_box["offset"]
    if chunk_offset_delta != 0:
        _update_chunk_offsets(new, new_moov_offset + 8, new_moov_offset + moov_size, chunk_offset_delta)

    return {"bytes": bytes(new), "changed": True, "valid": True}


# ----------------------------------------------------------------------------
# inflate（sample table 放大）
# ----------------------------------------------------------------------------
_DUMMY_SIZES = {"avc1": 8, "avc3": 8, "hvc1": 16, "hev1": 16, "vp09": 4, "av01": 4, "mp4v": 8}
_DEFAULT_DUMMY = 8


def _find_video_stbl(data, moov_box):
    moov_children = parse_boxes(data, moov_box["offset"] + _hdr_size(moov_box), moov_box["end"])
    for trak in [b for b in moov_children if b["type"] == "trak"]:
        trak_children = parse_boxes(data, trak["offset"] + _hdr_size(trak), trak["end"])
        mdia = _find(trak_children, "mdia")
        if not mdia:
            continue
        mdia_children = parse_boxes(data, mdia["offset"] + _hdr_size(mdia), mdia["end"])
        hdlr = _find(mdia_children, "hdlr")
        if not hdlr or find_handler_type(data, hdlr) != "vide":
            continue
        minf = _find(mdia_children, "minf")
        if not minf:
            continue
        minf_children = parse_boxes(data, minf["offset"] + _hdr_size(minf), minf["end"])
        stbl = _find(minf_children, "stbl")
        if not stbl:
            continue
        return {"trak": trak, "mdia": mdia, "minf": minf, "stbl": stbl}
    return None


def _build_stts(real_count, sample_delta, multiplier):
    fake_count = real_count * (multiplier - 1)
    b = bytearray(32)
    _w32(b, 0, 32)
    b[4:8] = b"stts"
    _w32(b, 8, 0)
    _w32(b, 12, 2)
    _w32(b, 16, real_count)
    _w32(b, 20, sample_delta)
    _w32(b, 24, fake_count)
    _w32(b, 28, sample_delta)
    return bytes(b)


def _build_stsz(data, stsz_box, real_count, multiplier, dummy_size):
    total_count = real_count * multiplier
    b = bytearray(20 + total_count * 4)
    _w32(b, 0, 20 + total_count * 4)
    b[4:8] = b"stsz"
    _w32(b, 8, 0)
    _w32(b, 12, 0)
    _w32(b, 16, total_count)
    src_base = stsz_box["offset"] + 20
    for i in range(real_count):
        _w32(b, 20 + i * 4, _u32(data, src_base + i * 4))
    for i in range(real_count, total_count):
        _w32(b, 20 + i * 4, dummy_size)
    return bytes(b)


def _build_stco(data, stco_box, orig_count, real_count, safe_offset, offset_delta, multiplier):
    fake_count = real_count * (multiplier - 1)
    new_count = orig_count + fake_count
    b = bytearray(16 + new_count * 4)
    _w32(b, 0, 16 + new_count * 4)
    b[4:8] = b"stco"
    _w32(b, 8, 0)
    _w32(b, 12, new_count)
    src_base = stco_box["offset"] + 16
    for i in range(orig_count):
        _w32(b, 16 + i * 4, (_u32(data, src_base + i * 4) + offset_delta) & 0xFFFFFFFF)
    for i in range(fake_count):
        _w32(b, 16 + (orig_count + i) * 4, safe_offset & 0xFFFFFFFF)
    return bytes(b)


def _build_co64(data, co64_box, orig_count, real_count, safe_offset, offset_delta, multiplier):
    fake_count = real_count * (multiplier - 1)
    new_count = orig_count + fake_count
    b = bytearray(16 + new_count * 8)
    _w32(b, 0, 16 + new_count * 8)
    b[4:8] = b"co64"
    _w32(b, 8, 0)
    _w32(b, 12, new_count)
    src_base = co64_box["offset"] + 16
    for i in range(orig_count):
        _w64(b, 16 + i * 8, (_u64(data, src_base + i * 8) + offset_delta) & 0xFFFFFFFFFFFFFFFF)
    for i in range(fake_count):
        _w64(b, 16 + (orig_count + i) * 8, safe_offset & 0xFFFFFFFFFFFFFFFF)
    return bytes(b)


def _build_stsc(data, stsc_box, orig_stco_count):
    orig_entry_count = _u32(data, stsc_box["offset"] + 12)
    new_entry_count = orig_entry_count + 1
    b = bytearray(16 + new_entry_count * 12)
    _w32(b, 0, 16 + new_entry_count * 12)
    b[4:8] = b"stsc"
    _w32(b, 8, 0)
    _w32(b, 12, new_entry_count)
    src_base = stsc_box["offset"] + 16
    for i in range(orig_entry_count):
        _w32(b, 16 + i * 12, _u32(data, src_base + i * 12))
        _w32(b, 16 + i * 12 + 4, _u32(data, src_base + i * 12 + 4))
        _w32(b, 16 + i * 12 + 8, _u32(data, src_base + i * 12 + 8))
    _w32(b, 16 + orig_entry_count * 12, orig_stco_count + 1)
    _w32(b, 16 + orig_entry_count * 12 + 4, 1)
    _w32(b, 16 + orig_entry_count * 12 + 8, 1)
    return bytes(b)


def inflate_sample_table_video(data, multiplier=5):
    file_size = len(data)
    top = parse_boxes(data, 0, file_size)
    moov_box = _find(top, "moov")
    if not moov_box:
        raise ValueError("Moov box not found")
    if multiplier < 2:
        raise ValueError("Multiplier < 2")

    located = _find_video_stbl(data, moov_box)
    if not located:
        raise ValueError("Video track not found")
    stbl_box = located["stbl"]
    stbl_children = parse_boxes(data, stbl_box["offset"] + _hdr_size(stbl_box), stbl_box["end"])
    stts_box = _find(stbl_children, "stts")
    stsz_box = _find(stbl_children, "stsz")
    stco_box = _find(stbl_children, "stco")
    co64_box = _find(stbl_children, "co64")
    stsc_box = _find(stbl_children, "stsc")
    if not (stts_box and stsz_box and stsc_box):
        raise ValueError("Required sample table box missing")
    if not (stco_box or co64_box):
        raise ValueError("Chunk offset box (stco/co64) missing")

    stts_entry_count = _u32(data, stts_box["offset"] + 12)
    real_count = 0
    total_duration = 0
    stts_base = stts_box["offset"] + 16
    for i in range(stts_entry_count):
        cnt = _u32(data, stts_base + i * 8)
        delta = _u32(data, stts_base + i * 8 + 4)
        real_count += cnt
        total_duration += cnt * delta
    if real_count == 0:
        raise ValueError("No video samples found")
    sample_delta = round(total_duration / real_count)

    codec = detect_codec_from_stbl(data, stbl_box)
    dummy_size = _DUMMY_SIZES.get(codec, _DEFAULT_DUMMY)

    orig_chunk_count = _u32(data, stco_box["offset"] + 12) if stco_box else _u32(data, co64_box["offset"] + 12)

    new_stts = _build_stts(real_count, sample_delta, multiplier)
    new_stsz = _build_stsz(data, stsz_box, real_count, multiplier, dummy_size)
    new_stsc = _build_stsc(data, stsc_box, orig_chunk_count)

    stts_delta = len(new_stts) - stts_box["size"]
    stsz_delta = len(new_stsz) - stsz_box["size"]
    stsc_delta = len(new_stsc) - stsc_box["size"]
    fake_count = real_count * (multiplier - 1)
    chunk_box = stco_box or co64_box
    chunk_entry_size = 4 if stco_box else 8
    chunk_delta = fake_count * chunk_entry_size
    moov_delta = stts_delta + stsz_delta + stsc_delta + chunk_delta

    safe_offset = file_size + moov_delta
    if stco_box:
        new_chunk_box = _build_stco(data, stco_box, orig_chunk_count, real_count, safe_offset, moov_delta, multiplier)
    else:
        new_chunk_box = _build_co64(data, co64_box, orig_chunk_count, real_count, safe_offset, moov_delta, multiplier)

    replacements = sorted([
        (stts_box, new_stts), (stsz_box, new_stsz), (stsc_box, new_stsc), (chunk_box, new_chunk_box)
    ], key=lambda x: x[0]["offset"])

    padding_size = fake_count * dummy_size
    new = bytearray(file_size + moov_delta + padding_size)
    read_pos = 0
    write_pos = 0
    for box, box_bytes in replacements:
        seg = data[read_pos:box["offset"]]
        new[write_pos:write_pos + len(seg)] = seg
        write_pos += len(seg)
        new[write_pos:write_pos + len(box_bytes)] = box_bytes
        write_pos += len(box_bytes)
        read_pos = box["end"]
    tail = data[read_pos:file_size]
    new[write_pos:write_pos + len(tail)] = tail

    _update_box_size(new, stbl_box, moov_delta)
    _update_box_size(new, located["minf"], moov_delta)
    _update_box_size(new, located["mdia"], moov_delta)
    _update_box_size(new, located["trak"], moov_delta)
    _update_box_size(new, moov_box, moov_delta)

    mdat_box = _find(top, "mdat")
    moov_before_mdat = bool(mdat_box and moov_box["offset"] < mdat_box["offset"])
    if moov_before_mdat:
        updated_moov_size = _u32(new, moov_box["offset"])
        moov_end = moov_box["offset"] + updated_moov_size
        moov_children = parse_boxes(new, moov_box["offset"] + _hdr_size(moov_box), moov_end)
        for trak in [b for b in moov_children if b["type"] == "trak"]:
            trak_children = parse_boxes(new, trak["offset"] + _hdr_size(trak), trak["end"])
            mdia2 = _find(trak_children, "mdia")
            if not mdia2:
                continue
            mdia_children = parse_boxes(new, mdia2["offset"] + _hdr_size(mdia2), mdia2["end"])
            minf2 = _find(mdia_children, "minf")
            if not minf2:
                continue
            minf_children = parse_boxes(new, minf2["offset"] + _hdr_size(minf2), minf2["end"])
            stbl2 = _find(minf_children, "stbl")
            if not stbl2 or stbl2["offset"] == stbl_box["offset"]:
                continue
            stbl_children2 = parse_boxes(new, stbl2["offset"] + _hdr_size(stbl2), stbl2["end"])
            stco2 = _find(stbl_children2, "stco")
            if stco2:
                count = _u32(new, stco2["offset"] + 12)
                for i in range(count):
                    pos = stco2["offset"] + 16 + i * 4
                    _w32(new, pos, (_u32(new, pos) + moov_delta) & 0xFFFFFFFF)
            co642 = _find(stbl_children2, "co64")
            if co642:
                count = _u32(new, co642["offset"] + 12)
                for i in range(count):
                    pos = co642["offset"] + 16 + i * 8
                    _w64(new, pos, (_u64(new, pos) + moov_delta) & 0xFFFFFFFFFFFFFFFF)

    return bytes(new)


def quality_patch(data, multiplier=10):
    """normalize + inflate，返回 (bytes, normalized_changed, valid)。"""
    n = normalize_container(data)
    return inflate_sample_table_video(n["bytes"], multiplier), n["changed"], n["valid"]
