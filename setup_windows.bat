@echo off
setlocal
cd /d "%~dp0"
echo === enhance.py 环境安装 (Windows) ===

where python >nul 2>nul
if errorlevel 1 (
  echo [错误] 未找到 Python。请先安装 Python 3.8+：
  echo   https://www.python.org/downloads/
  echo   或运行: winget install Python.Python.3.12
  pause
  exit /b 1
)
for /f "delims=" %%i in ('python --version 2^>^&1') do echo [0] %%i

rem 1. FFmpeg
where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo [1/3] 未找到系统 ffmpeg，创建本地 .venv 并安装 imageio-ffmpeg ...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install --quiet --upgrade pip
  .venv\Scripts\python.exe -m pip install --quiet imageio-ffmpeg
) else (
  echo [1/3] 检测到系统 ffmpeg
)

rem 2. realesrgan-ncnn-vulkan
echo [2/3] 下载 realesrgan-ncnn-vulkan (Windows, 约 40MB) ...
if not exist tools mkdir tools
powershell -NoProfile -Command "$u='https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip'; $z='tools\realesrgan.zip'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri $u -OutFile $z; Expand-Archive -Path $z -DestinationPath tools -Force; Remove-Item $z"

echo [3/3] 完成！
echo.
echo 用法（在 enhance.py 所在目录，把 视频.mp4 换成你的文件）：
echo   python enhance.py info 视频.mp4
echo   python enhance.py upscale 视频.mp4 输出.mp4 --scale 4
echo   python enhance.py quality 视频.mp4 输出.mp4
echo   python enhance.py inflate 视频.mp4 输出.mp4
echo   python enhance.py fps 视频.mp4 输出.mp4
echo.
echo 提示：RTX 5060 会自动走 GPU 加速（Vulkan），无需额外配置。
pause
