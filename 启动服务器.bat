@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo 正在启动播客思考伙伴...

python --version >nul 2>&1
if errorlevel 1 (
    echo 未检测到 Python，请先安装 Python 3.10+
    echo 下载地址：https://www.python.org/downloads/
    pause
    exit /b
)

if not exist ".env" (
    echo 首次使用，正在创建配置文件...
    copy .env.example .env
    echo 请用记事本打开 .env 文件，填入你的 DEEPSEEK_API_KEY
    notepad .env
    pause
)

echo 正在安装依赖...
pip install -r requirements.txt -q

echo 启动中，浏览器将自动打开...
start http://localhost:8080
python app.py
pause
