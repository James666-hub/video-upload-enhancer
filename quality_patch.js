// keep60-quality —— NoBlur 式"保画质"补丁（浏览器端，字节级复刻）
(function () {
  "use strict";
  function u32(a, o) { return ((a[o]<<24)|(a[o+1]<<16)|(a[o+2]<<8)|a[o+3]) >>> 0; }
  function u64(a, o) { return (BigInt(u32(a,o)) << 32n) | BigInt(u32(a,o+4)); }
  function w32(a, o, v) { v = Number(v) & 0xFFFFFFFF; a[o]=(v>>>24)&255; a[o+1]=(v>>>16)&255; a[o+2]=(v>>>8)&255; a[o+3]=v&255; }
  function w64(a, o, v) { v = BigInt(v); w32(a, o, Number((v>>32n)&0xFFFFFFFFn)); w32(a, o+4, Number(v&0xFFFFFFFFn)); }
  function find(boxes, t) { for (let i=0;i<boxes.length;i++) if (boxes[i].type===t) return boxes[i]; return null; }

  function parseBoxes(bytes, start, end) {
    const out = [];
    let off = start;
    while (off + 8 <= end) {
      const raw = u32(bytes, off);
      let size, is64 = false;
      if (raw === 0) size = end - off;
      else if (raw === 1) {
        is64 = true;
        if (off + 16 > end) break;
        const sz = (BigInt(u32(bytes,off+8)) << 32n) | BigInt(u32(bytes,off+12));
        if (sz > 9007199254740991n) break;
        size = Number(sz);
      } else size = raw;
      if (size < 8 || off + size > end) break;
      const type = String.fromCharCode(bytes[off+4], bytes[off+5], bytes[off+6], bytes[off+7]);
      out.push({offset: off, size: size, type: type, end: off + size, is64: is64});
      off += size;
    }
    return out;
  }
  function hdr(b) { return b.is64 ? 16 : 8; }

  function handlerType(bytes, hdlrBox) {
    const s = hdlrBox.offset + 8, e = hdlrBox.end;
    for (let i = s; i + 4 <= e; i++) {
      if (bytes[i]===0x76 && bytes[i+1]===0x69 && bytes[i+2]===0x64 && bytes[i+3]===0x65) return "vide";
    }
    return null;
  }
  function codecFromStbl(bytes, stbl) {
    const children = parseBoxes(bytes, stbl.offset + hdr(stbl), stbl.end);
    const stsd = find(children, "stsd");
    if (!stsd) return "unknown";
    const cs = stsd.offset + hdr(stsd);
    if (cs + 16 > stsd.end) return "unknown";
    return String.fromCharCode(bytes[cs+12], bytes[cs+13], bytes[cs+14], bytes[cs+15]);
  }
  function codecFromMoov(bytes, moov) {
    const mc = parseBoxes(bytes, moov.offset + hdr(moov), moov.end);
    for (let i=0;i<mc.length;i++) if (mc[i].type==="trak") {
      const trak = mc[i];
      const tc = parseBoxes(bytes, trak.offset + hdr(trak), trak.end);
      const mdia = find(tc, "mdia"); if (!mdia) continue;
      const mdc = parseBoxes(bytes, mdia.offset + hdr(mdia), mdia.end);
      const minf = find(mdc, "minf"); if (!minf) continue;
      const mf = parseBoxes(bytes, minf.offset + hdr(minf), minf.end);
      const stbl = find(mf, "stbl"); if (!stbl) continue;
      return codecFromStbl(bytes, stbl);
    }
    return "unknown";
  }
  function updateBoxSize(bytes, box, added) {
    if (box.is64) w64(bytes, box.offset + 8, box.size + added);
    else w32(bytes, box.offset, box.size + added);
  }
  function updateChunkOffsets(bytes, bs, be, delta) {
    const containers = new Set(["moov","trak","mdia","minf","stbl"]);
    for (const box of parseBoxes(bytes, bs, be)) {
      if (box.type === "stco") {
        const h = hdr(box);
        const count = u32(bytes, box.offset + h + 4);
        for (let i=0;i<count;i++) { const p = box.offset + h + 8 + i*4; w32(bytes, p, (u32(bytes,p) + delta) & 0xFFFFFFFF); }
      } else if (box.type === "co64") {
        const h = hdr(box);
        const count = u32(bytes, box.offset + h + 4);
        for (let i=0;i<count;i++) { const p = box.offset + h + 8 + i*8; w64(bytes, p, (u64(bytes,p) + BigInt(delta)) & 0xFFFFFFFFFFFFFFFFn); }
      } else if (containers.has(box.type)) {
        updateChunkOffsets(bytes, box.offset + hdr(box), box.end, delta);
      }
    }
  }

  const DUMMY = {avc1:8, avc3:8, hvc1:16, hev1:16, vp09:4, av01:4, mp4v:8};

  function buildFtyp(isHevc) {
    const b = new Uint8Array(isHevc ? 32 : 28);
    const v = new DataView(b.buffer);
    v.setUint32(0, b.length, false);
    b.set([0x66,0x74,0x79,0x70], 4);
    if (isHevc) { b.set([0x69,0x73,0x6f,0x34], 8); v.setUint32(12, 0x200, false); b.set([0x69,0x73,0x6f,0x6d],16); b.set([0x69,0x73,0x6f,0x32],20); b.set([0x68,0x76,0x63,0x31],24); b.set([0x6d,0x70,0x34,0x31],28); }
    else { b.set([0x69,0x73,0x6f,0x6d], 8); v.setUint32(12, 0x200, false); b.set([0x69,0x73,0x6f,0x6d],16); b.set([0x69,0x73,0x6f,0x32],20); b.set([0x6d,0x70,0x34,0x31],24); }
    return b;
  }

  function normalize(bytes) {
    const fileSize = bytes.length;
    const top = parseBoxes(bytes, 0, fileSize);
    const ftyp = find(top, "ftyp"), moov = find(top, "moov"), mdat = find(top, "mdat");
    if (!moov) return {bytes: bytes, changed: false, valid: false};
    if (!mdat) return {bytes: bytes, changed: false, valid: true};
    const moovBeforeMdat = moov.offset < mdat.offset;
    let needsFtyp = false, ftypBytes = null;
    if (ftyp) {
      const content = bytes.subarray(ftyp.offset + hdr(ftyp), ftyp.end);
      if (String.fromCharCode(content[0],content[1],content[2],content[3]) !== "isom") {
        needsFtyp = true;
        const codec = codecFromMoov(bytes, moov);
        ftypBytes = buildFtyp(codec === "hvc1" || codec === "hev1");
      }
    }
    if (moovBeforeMdat && !needsFtyp) return {bytes: bytes, changed: false, valid: true};
    const ftypSize = (needsFtyp && ftypBytes) ? ftypBytes.length : (ftyp ? ftyp.size : 0);
    const moovSize = moov.size, mdatSize = mdat.size;
    const out = new Uint8Array(ftypSize + moovSize + mdatSize);
    let w = 0;
    if (needsFtyp && ftypBytes) { out.set(ftypBytes, w); w += ftypBytes.length; }
    else if (ftyp) { out.set(bytes.subarray(ftyp.offset, ftyp.end), w); w += ftyp.size; }
    out.set(bytes.subarray(moov.offset, moov.end), w);
    const newMoovOffset = w; w += moovSize;
    out.set(bytes.subarray(mdat.offset, mdat.end), w);
    const newMdatOffset = newMoovOffset + moovSize;
    const delta = newMdatOffset - mdat.offset;
    if (delta !== 0) updateChunkOffsets(out, newMoovOffset + 8, newMoovOffset + moovSize, delta);
    return {bytes: out, changed: true, valid: true};
  }

  function findVideoStbl(bytes, moov) {
    const mc = parseBoxes(bytes, moov.offset + hdr(moov), moov.end);
    for (let i=0;i<mc.length;i++) if (mc[i].type==="trak") {
      const trak = mc[i];
      const tc = parseBoxes(bytes, trak.offset + hdr(trak), trak.end);
      const mdia = find(tc, "mdia"); if (!mdia) continue;
      const mdc = parseBoxes(bytes, mdia.offset + hdr(mdia), mdia.end);
      const hdlr = find(mdc, "hdlr"); if (!hdlr || handlerType(bytes, hdlr) !== "vide") continue;
      const minf = find(mdc, "minf"); if (!minf) continue;
      const mf = parseBoxes(bytes, minf.offset + hdr(minf), minf.end);
      const stbl = find(mf, "stbl"); if (!stbl) continue;
      return {trak: trak, mdia: mdia, minf: minf, stbl: stbl};
    }
    return null;
  }

  function buildStts(realCount, delta, mult) {
    const fake = realCount * (mult - 1);
    const b = new Uint8Array(32), v = new DataView(b.buffer);
    v.setUint32(0, 32, false); b.set([0x73,0x74,0x74,0x73], 4);
    v.setUint32(8, 0, false); v.setUint32(12, 2, false);
    v.setUint32(16, realCount, false); v.setUint32(20, delta, false);
    v.setUint32(24, fake, false); v.setUint32(28, delta, false);
    return b;
  }
  function buildStsz(bytes, stszBox, realCount, mult, dummy) {
    const total = realCount * mult;
    const b = new Uint8Array(20 + total*4), v = new DataView(b.buffer);
    v.setUint32(0, b.length, false); b.set([0x73,0x74,0x73,0x7a], 4);
    v.setUint32(8, 0, false); v.setUint32(12, 0, false); v.setUint32(16, total, false);
    const src = stszBox.offset + 20;
    for (let i=0;i<realCount;i++) v.setUint32(20 + i*4, u32(bytes, src + i*4), false);
    for (let i=realCount;i<total;i++) v.setUint32(20 + i*4, dummy, false);
    return b;
  }
  function buildStco(bytes, stcoBox, origCount, realCount, safeOffset, offsetDelta, mult) {
    const fake = realCount * (mult - 1), newCount = origCount + fake;
    const b = new Uint8Array(16 + newCount*4), v = new DataView(b.buffer);
    v.setUint32(0, b.length, false); b.set([0x73,0x74,0x63,0x6f], 4);
    v.setUint32(8, 0, false); v.setUint32(12, newCount, false);
    const src = stcoBox.offset + 16;
    for (let i=0;i<origCount;i++) v.setUint32(16 + i*4, (u32(bytes, src + i*4) + offsetDelta) & 0xFFFFFFFF, false);
    for (let i=0;i<fake;i++) v.setUint32(16 + (origCount+i)*4, safeOffset & 0xFFFFFFFF, false);
    return b;
  }
  function buildCo64(bytes, co64Box, origCount, realCount, safeOffset, offsetDelta, mult) {
    const fake = realCount * (mult - 1), newCount = origCount + fake;
    const b = new Uint8Array(16 + newCount*8), v = new DataView(b.buffer);
    v.setUint32(0, b.length, false); b.set([0x63,0x6f,0x36,0x34], 4);
    v.setUint32(8, 0, false); v.setUint32(12, newCount, false);
    const src = co64Box.offset + 16;
    const so = BigInt(safeOffset), od = BigInt(offsetDelta);
    for (let i=0;i<origCount;i++) v.setBigUint64(16 + i*8, u64(bytes, src + i*8) + od, false);
    for (let i=0;i<fake;i++) v.setBigUint64(16 + (origCount+i)*8, so, false);
    return b;
  }
  function buildStsc(bytes, stscBox, origStcoCount) {
    const origEntry = u32(bytes, stscBox.offset + 12), newEntry = origEntry + 1;
    const b = new Uint8Array(16 + newEntry*12), v = new DataView(b.buffer);
    v.setUint32(0, b.length, false); b.set([0x73,0x74,0x73,0x63], 4);
    v.setUint32(8, 0, false); v.setUint32(12, newEntry, false);
    const src = stscBox.offset + 16;
    for (let i=0;i<origEntry;i++) {
      v.setUint32(16 + i*12, u32(bytes, src + i*12), false);
      v.setUint32(16 + i*12 + 4, u32(bytes, src + i*12 + 4), false);
      v.setUint32(16 + i*12 + 8, u32(bytes, src + i*12 + 8), false);
    }
    v.setUint32(16 + origEntry*12, origStcoCount + 1, false);
    v.setUint32(16 + origEntry*12 + 4, 1, false);
    v.setUint32(16 + origEntry*12 + 8, 1, false);
    return b;
  }

  function inflate(bytes, mult) {
    mult = mult || 10;
    const fileSize = bytes.length;
    const top = parseBoxes(bytes, 0, fileSize);
    const moov = find(top, "moov"); if (!moov) throw new Error("Moov box not found");
    if (mult < 2) throw new Error("Multiplier < 2");
    const located = findVideoStbl(bytes, moov); if (!located) throw new Error("Video track not found");
    const stbl = located.stbl;
    const sc = parseBoxes(bytes, stbl.offset + hdr(stbl), stbl.end);
    const sttsBox = find(sc, "stts"), stszBox = find(sc, "stsz"), stcoBox = find(sc, "stco"), co64Box = find(sc, "co64"), stscBox = find(sc, "stsc");
    if (!(sttsBox && stszBox && stscBox)) throw new Error("Required sample table box missing");
    if (!stcoBox && !co64Box) throw new Error("Chunk offset box missing");

    const sttsEntry = u32(bytes, sttsBox.offset + 12);
    let realCount = 0, totalDur = 0;
    for (let i=0;i<sttsEntry;i++) { const c = u32(bytes, sttsBox.offset + 16 + i*8); const d = u32(bytes, sttsBox.offset + 16 + i*8 + 4); realCount += c; totalDur += c*d; }
    if (realCount === 0) throw new Error("No video samples found");
    const sampleDelta = Math.round(totalDur / realCount);
    const codec = codecFromStbl(bytes, stbl);
    const dummy = DUMMY[codec] || 8;
    const origChunkCount = stcoBox ? u32(bytes, stcoBox.offset + 12) : u32(bytes, co64Box.offset + 12);

    const newStts = buildStts(realCount, sampleDelta, mult);
    const newStsz = buildStsz(bytes, stszBox, realCount, mult, dummy);
    const newStsc = buildStsc(bytes, stscBox, origChunkCount);
    const sttsDelta = newStts.length - sttsBox.size;
    const stszDelta = newStsz.length - stszBox.size;
    const stscDelta = newStsc.length - stscBox.size;
    const fake = realCount * (mult - 1);
    const chunkBox = stcoBox || co64Box;
    const chunkEntry = stcoBox ? 4 : 8;
    const chunkDelta = fake * chunkEntry;
    const moovDelta = sttsDelta + stszDelta + stscDelta + chunkDelta;
    const safeOffset = fileSize + moovDelta;
    const newChunk = stcoBox ? buildStco(bytes, stcoBox, origChunkCount, realCount, safeOffset, moovDelta, mult)
                             : buildCo64(bytes, co64Box, origChunkCount, realCount, safeOffset, moovDelta, mult);

    const reps = [{b: sttsBox, n: newStts}, {b: stszBox, n: newStsz}, {b: stscBox, n: newStsc}, {b: chunkBox, n: newChunk}]
      .sort((x, y) => x.b.offset - y.b.offset);
    const padding = fake * dummy;
    const out = new Uint8Array(fileSize + moovDelta + padding);
    let rp = 0, wp = 0;
    for (const r of reps) {
      out.set(bytes.subarray(rp, r.b.offset), wp); wp += r.b.offset - rp;
      out.set(r.n, wp); wp += r.n.length;
      rp = r.b.end;
    }
    out.set(bytes.subarray(rp, fileSize), wp);

    updateBoxSize(out, stbl, moovDelta);
    updateBoxSize(out, located.minf, moovDelta);
    updateBoxSize(out, located.mdia, moovDelta);
    updateBoxSize(out, located.trak, moovDelta);
    updateBoxSize(out, moov, moovDelta);

    const mdat = find(top, "mdat");
    const moovBeforeMdat = mdat && moov.offset < mdat.offset;
    if (moovBeforeMdat) {
      const updatedMoovSize = u32(out, moov.offset);
      const moovEnd = moov.offset + updatedMoovSize;
      const mc = parseBoxes(out, moov.offset + hdr(moov), moovEnd);
      for (let i=0;i<mc.length;i++) if (mc[i].type==="trak") {
        const trak = mc[i];
        const tc = parseBoxes(out, trak.offset + hdr(trak), trak.end);
        const mdia2 = find(tc, "mdia"); if (!mdia2) continue;
        const mdc = parseBoxes(out, mdia2.offset + hdr(mdia2), mdia2.end);
        const minf2 = find(mdc, "minf"); if (!minf2) continue;
        const mf = parseBoxes(out, minf2.offset + hdr(minf2), minf2.end);
        const stbl2 = find(mf, "stbl"); if (!stbl2 || stbl2.offset === stbl.offset) continue;
        const sc2 = parseBoxes(out, stbl2.offset + hdr(stbl2), stbl2.end);
        const stco2 = find(sc2, "stco");
        if (stco2) { const c = u32(out, stco2.offset + 12); for (let k=0;k<c;k++) { const p = stco2.offset + 16 + k*4; w32(out, p, (u32(out,p) + moovDelta) & 0xFFFFFFFF); } }
        const co642 = find(sc2, "co64");
        if (co642) { const c = u32(out, co642.offset + 12); for (let k=0;k<c;k++) { const p = co642.offset + 16 + k*8; w64(out, p, (u64(out,p) + BigInt(moovDelta)) & 0xFFFFFFFFFFFFFFFFn); } }
      }
    }
    return out;
  }

  function qualityPatch(bytes, mult) {
    const n = normalize(bytes);
    return { bytes: inflate(n.bytes, mult), normalizedChanged: n.changed, valid: n.valid };
  }

  globalThis.Keep60Quality = { qualityPatch: qualityPatch, inflate: inflate, normalize: normalize };
})();
