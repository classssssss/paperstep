@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo 请先按 README.md 创建 .venv 并安装依赖。
  pause
  exit /b 1
)
echo 研读起步：http://127.0.0.1:8765
echo 请在浏览器打开以上地址。关闭此窗口即可停止服务。
".venv\Scripts\python.exe" app.py
pause
