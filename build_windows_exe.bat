@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "BUILD_VENV=.venv-build"
set "APP_NAME=NIC_Switch_JointTester_V3_12_Qt"

where py >nul 2>nul
if errorlevel 1 (
    echo [ERROR] 未找到 Python。请先安装 64 位 Python 3.10-3.13，安装时勾选 Add Python to PATH。
    pause
    exit /b 1
)

if not exist "%BUILD_VENV%\Scripts\python.exe" (
    echo [1/4] 创建打包环境...
    py -3 -m venv "%BUILD_VENV%"
    if errorlevel 1 goto :failed
)

echo [2/4] 安装打包依赖...
call "%BUILD_VENV%\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto :failed
call "%BUILD_VENV%\Scripts\python.exe" -m pip install -r requirements-build.txt
if errorlevel 1 goto :failed

echo [3/4] 生成单文件 EXE...
call "%BUILD_VENV%\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed --name "%APP_NAME%" --add-data "settings.default.json:." --collect-all openpyxl --collect-submodules paramiko qt_main.py
if errorlevel 1 goto :failed

echo [4/4] 打包完成。
echo EXE 路径: %CD%\dist\%APP_NAME%.exe
echo 可直接将 dist\%APP_NAME%.exe 复制到测试电脑双击运行。
pause
exit /b 0

:failed
echo [ERROR] 打包失败，请保留本窗口中的错误信息。
pause
exit /b 1
