# 🎬 Video Upload Enhancer

抖音 / 快手 / TikTok 视频上传优化工具：**保帧率 · 保画质 · AI 超分**，Windows / macOS 全平台。

只改 MP4 容器的元数据（不重编码），或调用 Real-ESRGAN 做 AI 清晰化。全程本地处理，视频不上传任何第三方服务器。

---

## ✨ 功能

| 功能 | 方式 | 是否重编码 | 速度 |
|---|---|---|---|
| **保帧率**（60/120 帧上传后保持） | 改 `mvhd`/`mdhd` timescale | ❌ 无损 | 秒级 |
| **保画质**（跳过平台激进压缩） | sample table 放大 10 倍 | ❌ 无损 | 秒级 |
| **AI 超分 / 清晰化** | Real-ESRGAN 逐帧放大 | ✅ 重编码 | 分钟级（GPU 加速） |
| **高质量重编码** | H.264 High + faststart | ✅ 重编码 | 分钟级 |

---

## 🚀 快速开始

### 方式一：网页版（零安装，浏览器本地运行）

双击 [`index.html`](index.html) 用浏览器打开（需与 `quality_patch.js` 放同一目录）→ 拖入视频 → 顶部切换「保帧率 / 保画质」→ 一键生成下载。

> 网页版只做两种**无损元数据补丁**；AI 超分和重编码请用下面的原生版。

### 方式二：原生版（命令行，跨平台）

**Windows（NVIDIA GPU，如 RTX 5060）：**

```bat
:: 一键安装依赖（FFmpeg + Real-ESRGAN + 模型）
setup_windows.bat

python enhance.py info 视频.mp4                          :: 查看信息
python enhance.py upscale 视频.mp4 清晰版.mp4 --scale 4  :: AI 超分（GPU 加速）
python enhance.py inflate 视频.mp4 上传版.mp4            :: 保画质（无损）
python enhance.py fps 视频.mp4 高帧版.mp4                 :: 保帧率（无损）
python enhance.py quality 视频.mp4 标准版.mp4             :: 高质量重编码
```

**macOS：**

```bash
bash setup_mac.sh
python3 enhance.py upscale 视频.mp4 清晰版.mp4 --scale 4
```

---

## 🧠 原理

### 保帧率（复刻 [ut0ku/120fps-method](https://github.com/ut0ku/120fps-method)）

平台会二次转码并压低帧率。本工具把 MP4 容器里 `mvhd` / `mdhd` 两个 box 的 **timescale 和 duration 同时除以 2**（60 帧）**或 4**（120 帧），逐帧时间戳 `stts` 不动：

- 本地播放器按逐帧时间戳读 → **慢放**（这就是"电脑上慢放"）
- 平台转码器按容器时长读 → 时长不变、帧数不变 → **仍是原帧率**（手机上正常高帧）

### 保画质（复刻 [NoBlur](https://github.com/irgifebry/NoBlur)）

把视频轨的 sample table（`stts`/`stsz`/`stsc`/`stco`）**放大 10 倍**，末尾追加 8~16 字节/样本的"假样本"，并把 `moov` 挪到 `mdat` 前、`ftyp` 改写为 `isom`：

- 平台识别为"高密度视频" → **跳过激进二次压缩** → 100% 原始画质

### AI 超分（[Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) ncnn-vulkan）

FFmpeg 无损提取帧 → Real-ESRGAN 逐帧放大 → FFmpeg 高质量合成。NVIDIA GPU 走 Vulkan 加速。

---

## 📊 效果展示

### 保帧率（60 帧实测）

| | 电脑本地播放（逐帧时间戳） | 平台转码（容器时长） |
|---|---|---|
| 补丁前 | 60.00 fps | 60.00 fps |
| 补丁后 | 30.00 fps ⬅️ 慢放 | 60.00 fps ✅ 正常高帧 |

> 补丁后的文件在电脑本地双击播放会"慢放 + 音画不同步"，这**正是补丁生效的标志**，不是文件坏了。
> 上传后在手机 App 里看才是正常速度的高帧画面。

### 保画质（73MB 真实视频实测）

```
视频轨样本数：2180  →  21800（放大 10 倍）
音频轨：            不动
容器：              moov 前置、ftyp → isom
```

> 两个补丁（Python 版与网页 JS 版）均已与原作者开源实现做**字节级比对，完全一致**。

---

## ⚠️ 注意事项

1. **补丁后的文件（fps / inflate）只在电脑端上传**，本地播放异常属正常现象。
2. 效果依赖平台当前转码器实现，**可能随平台更新而变化**，需实际上传验证。
3. 这些是社区技巧（改自己的视频元数据），请自行评估账号风险。
4. AI 超分会重编码、耗时较长，显卡越强越快；动漫片源可用 `--model realesrgan-x4plus-anime`。

---

## 📄 致谢 & 许可

- [ut0ku/120fps-method](https://github.com/ut0ku/120fps-method)（MIT）—— 保帧率补丁思路
- [irgifebry/NoBlur](https://github.com/irgifebry/NoBlur)（MIT）—— 保画质补丁思路
- [xinntao/Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN)（BSD-3-Clause）—— AI 超分模型

本项目代码以 MIT 许可证发布，详见 [LICENSE](LICENSE)。
