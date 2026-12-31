@echo off
chcp 65001 >nul
rem HRMS 设备预警与安灯管理系统（本地演示版）启动脚本：首次运行自动创建虚拟环境、初始化数据并启动服务（默认 5000 端口）
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [1/3] 创建虚拟环境并安装依赖...
  python -m venv .venv || goto :err
  ".venv\Scripts\python.exe" -m pip install --no-index --find-links wheels -r requirements.txt || ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :err
)
if not exist "instance\hrms.sqlite" (
  echo [2/3] 初始化演示数据...
  ".venv\Scripts\python.exe" seed.py || goto :err
)
echo [3/3] 启动服务：http://127.0.0.1:5000/login
start "" "http://127.0.0.1:5000/login"
".venv\Scripts\python.exe" app.py
goto :eof
:err
echo 启动失败，请确认已安装 Python 3.11+ 并已加入 PATH。
pause
