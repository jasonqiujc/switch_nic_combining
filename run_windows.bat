@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "RUNTIME_VENV=.venv-runtime"

if not exist "%RUNTIME_VENV%\Scripts\pythonw.exe" (
    echo [INFO] 首次运行，正在创建 Python 环境并安装依赖...
    where py >nul 2>nul
    if errorlevel 1 (
        echo [ERROR] 未找到 Python。请安装 64 位 Python 3.10-3.13，安装时勾选 Add Python to PATH。
        pause
        exit /b 1
    )
    py -3 -m venv "%RUNTIME_VENV%"
    if errorlevel 1 goto :failed
    call "%RUNTIME_VENV%\Scripts\python.exe" -m pip install --upgrade pip
    if errorlevel 1 goto :failed
    call "%RUNTIME_VENV%\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto :failed
)

"%RUNTIME_VENV%\Scripts\python.exe" -c "import PySide6, paramiko, openpyxl" >nul 2>nul
if errorlevel 1 (
    echo [INFO] 正在升级Qt界面运行依赖...
    call "%RUNTIME_VENV%\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto :failed
)

start "NIC_Switch_JointTester_Qt" "%RUNTIME_VENV%\Scripts\pythonw.exe" qt_main.py
exit /b 0

:failed
echo [ERROR] 安装或启动失败，请保留本窗口中的错误信息。
pause
exit /b 1
