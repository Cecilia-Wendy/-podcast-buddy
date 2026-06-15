# 播客思考伙伴

基于 DeepSeek API 的播客讨论工具，支持 CLI 和 Web 两种模式。

## 技术栈

- Python 3
- DeepSeek API（兼容 OpenAI SDK），base_url: `https://api.deepseek.com`，模型: `deepseek-chat`
- Flask（Web 模式）
- 前端：原生 HTML/CSS/JS，响应式，单文件

## 项目结构

```
├── main.py           # CLI 工具，核心 AI 调用逻辑
├── app.py            # Flask Web 服务器，包装 main.py 的函数为 API
├── templates/
│   └── index.html    # Web 前端页面
├── requirements.txt  # openai, python-dotenv, flask
├── .env              # DEEPSEEK_API_KEY（不提交）
└── .env.example
```

## 核心函数（main.py）

| 函数 | 作用 |
|------|------|
| `load_api_key()` | 从 `DEEPSEEK_API_KEY` 读取 Key |
| `create_client(api_key)` | 创建指向 DeepSeek 的 OpenAI 兼容客户端 |
| `load_transcript(filepath)` | 读取 txt 文字稿 |
| `preprocess_transcript(client, transcript)` | 提炼 3-5 个核心议题 + 结构化摘要 |
| `build_system_prompt(transcript, preprocess_result)` | 构建 system prompt（含全文 + 预处理） |
| `chat_loop(...)` | CLI 对话循环（app.py 不用这个） |
| `generate_reflection(client, messages)` | 生成第一人称听后感 |
| `save_reflection(text, title)` | 保存为 `听后感-日期-标题.md` |

## Web API 端点（app.py）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/` | 前端页面 |
| POST | `/api/load-file` | `{filepath}` → `{transcript}` |
| POST | `/api/analyze` | `{transcript}` → `{session_id, preprocess_result}` |
| POST | `/api/chat` | `{session_id, message}` → `{reply}` |
| POST | `/api/reflection` | `{session_id}` → `{reflection, filepath}` |

会话存储在内存 dict 中，session_id 为 key，包含 `messages`（OpenAI 格式完整对话历史）、`transcript`、`preprocess_result`。

## 运行方式

**CLI 模式**
```bash
python main.py 文字稿.txt --title "播客名称"
```

**Web 模式**
```bash
python app.py
# 浏览器打开 http://127.0.0.1:8080
# 手机访问 http://<局域网IP>:8080
```

注意：macOS AirPlay 占用 5000 端口，Web 服务器用 8080。
