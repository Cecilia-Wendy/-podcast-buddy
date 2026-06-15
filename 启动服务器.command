#!/bin/bash
cd "$(dirname "$0")"
echo "正在停止旧进程..."
lsof -ti:8080 | xargs kill -9 2>/dev/null
sleep 1
echo "正在启动播客思考伙伴..."
echo "启动后请在浏览器访问：http://localhost:8080"
echo "关闭此窗口即可停止服务器"
echo "---"
python3 app.py
