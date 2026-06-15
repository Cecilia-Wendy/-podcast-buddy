# 播客思考伙伴 — 项目交接文档

> 给接手本项目的 AI：这份文档覆盖架构、所有 API、数据结构、前端逻辑、已知问题和待办事项。读完即可上手修改。

---

## 一、项目简介

**播客思考伙伴**是一个本地运行的 Web 应用，帮助用户深入理解和消化播客内容。

核心流程：
1. 用户粘贴播客文字稿（或输入小宇宙链接自动抓取）
2. AI 预处理文字稿，提炼核心论点
3. 用户与 AI 对话，逐步探讨播客观点
4. 支持注入网页搜索内容作为额外上下文
5. 对话结束后生成多种格式的听后感（普通版 / 电子杂志 / 手绘思维导图 / 逻辑图）
6. 听后感可在线预览（iframe）或下载 HTML

---

## 二、技术栈

| 层 | 技术 |
|---|---|
| 后端 | Python 3.11+, Flask 3.x, 运行于 `python app.py`（`use_reloader=False`） |
| AI | DeepSeek API（OpenAI SDK 兼容，模型 `deepseek-chat`） |
| 搜索 | DuckDuckGo Search (`duckduckgo-search` 库)，多 region/backend 重试 |
| 流式输出 | Flask `Response(stream_with_context(...))` + SSE，前端 `fetch ReadableStream` |
| 前端 | 纯原生 JS（无框架），marked-like 自实现 `md()` 函数，`static/app.js` |
| 思维导图 | d3.js v7 布局 + rough.js v4.6 手绘渲染（CDN 加载） |
| 杂志排版 | 纯 HTML/CSS，内嵌在生成的 HTML 文件中 |
| 持久化 | 本地 JSON 文件（sessions/、conversations/、reflections/ 三个目录） |

**依赖安装：**
```bash
pip install openai python-dotenv flask duckduckgo-search requests beautifulsoup4
```

**环境变量（`.env` 文件）：**
```
DEEPSEEK_API_KEY=<你的密钥>   # 绝对不能暴露或打印
```

**启动：**
```bash
cd podcast-buddy
python app.py   # 默认 http://127.0.0.1:5001
```

---

## 三、文件结构

```
podcast-buddy/
├── app.py                  # Flask 服务器，全部 API 路由，~1200 行
├── main.py                 # 核心业务逻辑（prompt 构建、AI 调用、听后感生成），~280 行
├── static/
│   └── app.js              # 前端全部 JS，~900 行，纯原生
├── templates/
│   └── index.html          # 单页应用，HTML + CSS（~900 行，含全部样式）
├── sessions/               # 运行时 session JSON（按 session_id 命名）
├── conversations/          # 已保存对话 JSON（按 conv_id 命名）
├── reflections/            # 已生成听后感 HTML（按 refl_id 命名）
├── requirements.txt
├── .env                    # 密钥，不提交 git
└── 启动服务器.command       # macOS 双击启动脚本
```

---

## 四、核心架构模式

### Session 管理

```python
sessions = {}  # 内存字典，key = session_id (uuid hex)

def get_session(session_id):
    # 先查内存，没有再从 sessions/{id}.json 读盘
    
def persist_session(session_id):
    # 写入 sessions/{id}.json
```

Session 对象结构：
```json
{
  "messages": [
    {"role": "system", "content": "..."},
    {"role": "user", "content": "..."},
    {"role": "assistant", "content": "..."}
  ],
  "transcript": "播客文字稿全文",
  "preprocess_result": "AI 预处理摘要",
  "injected_context": [
    {
      "title": "来源标题",
      "url": "https://...",
      "snippet": "摘要前120字",
      "injected_at": "14:23",
      "type": "transcript | web"
    }
  ],
  "reflections": [
    {
      "refl_id": "20260615_163000_ab51d8_magazine",
      "format": "magazine",
      "label": "📰 电子杂志",
      "created_at": "06-15 16:30"
    }
  ],
  "conv_id": "20260615_163000_ab51d8"  // 存在则为已保存对话
}
```

### 对话去重保存

`conv_save()` 检查 `session["conv_id"]` 是否已存在：
- 无 → 新建文件，生成 conv_id，存入 session
- 有 → 覆盖同一文件，保留原标题和创建时间

这样自动保存（每次 AI 回复后）和手动保存不会产生重复记录。

### 流式输出

```python
# app.py
def generate():
    full_reply = ""
    stream = client.chat.completions.create(..., stream=True)
    for chunk in stream:
        content = chunk.choices[0].delta.content or ""
        if content:
            full_reply += content
            yield f"data: {json.dumps({'c': content})}\n\n"
    # finally: 把完整回复追加到 session messages，持久化
    yield 'data: {"done":true}\n\n'
```

```javascript
// app.js - 用 AbortController 支持停止
currentAbortCtrl = new AbortController();
fetch("/api/chat", { signal: currentAbortCtrl.signal, ... })
  .then(r => r.body.getReader())
  // pump() 逐块读取 SSE，实时渲染 md()
```

---

## 五、全部 API 端点

### 文字稿处理
| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/analyze` | 分析文字稿，创建新 session。body: `{transcript}` |
| POST | `/api/import-url` | 从 URL 抓取内容（支持小宇宙链接自动提取 `__NEXT_DATA__`）。body: `{url}` |

### 对话
| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/chat` | SSE 流式对话。body: `{session_id, message, mode}` |
| POST | `/api/undo` | 撤回最后一轮（user+assistant 各删一条）。body: `{session_id, mode: "full"}` |

**mode 可选值：** `"normal"` / `"解释"` / `"追问"` / `"辩论"`（影响 system prompt 附加指令）

### 搜索与注入
| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/search` | AI 生成 4 个搜索词（2中2英）→ DuckDuckGo 多 region 重试。body: `{query, session_id}` |
| POST | `/api/inject` | 把选中的搜索结果注入上下文。body: `{session_id, items: [{title,url,snippet}]}` |
| POST | `/api/remove-context` | 移除一条注入项（type=transcript 不可移除）。body: `{session_id, index}` |
| POST | `/api/context-list` | 获取当前注入列表。body: `{session_id}` |
| POST | `/api/extract-keywords` | 提取关键词 + 推荐搜索话题。body: `{session_id}` |

### 听后感
| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/reflection` | 生成听后感，自动保存 HTML，返回 refl_id。body: `{session_id, format}` |
| POST | `/api/reflection-download` | 下载已保存的 HTML。body: `{refl_id}` |
| GET  | `/reflection/view/<refl_id>` | 直接渲染 HTML 供 iframe 预览（无 Content-Disposition） |
| POST | `/api/reflection/list` | 返回 session 的所有历史听后感元数据。body: `{session_id}` |

**format 可选值：**
- `"normal"` → 第一人称听后感
- `"magazine"` → 杂志专栏风格，精美 HTML 排版
- `"handwritten"` → 手绘思维导图（d3+rough.js，左右分裂树布局）
- `"diagram"` → 逻辑结构分析
- `"notes"` → 速记笔记风格

### 对话历史
| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/conversations/save` | 保存/更新对话（自动去重）。body: `{session_id}` |
| GET  | `/api/conversations/list` | 列出所有历史对话（按时间倒序）|
| POST | `/api/conversations/load` | 加载历史对话为新 session。body: `{conv_id}` |
| POST | `/api/conversations/delete` | 删除对话文件。body: `{conv_id}` |

---

## 六、main.py 关键函数

```python
build_system_prompt(transcript, preprocess_result)
# → 构建 system prompt，包含文字稿全文 + 预处理 + 格式要求（必须用##标题/加粗/引用/列表/emoji）

preprocess_transcript(client, transcript)
# → 调用 DeepSeek，提炼核心论点，返回 Markdown 格式摘要

generate_reflection(client, messages, fmt="normal")
# → 基于完整对话历史生成听后感，fmt 对应 REFLECTION_FORMAT_PROMPTS 中的 key
# → 所有 prompt 都含 _CONV_INJECT，要求 AI 把用户对话中的问题/追问融入文章

_build_reflection_html(text, fmt, title_text, now_str)
# → 把 Markdown 文本转为完整 HTML（handwritten/magazine/其他各有独立模板）
```

---

## 七、前端架构（app.js）

### 全局状态变量
```javascript
var sessionId = null;          // 当前 session
var currentMode = "";          // 对话模式（解释/追问/辩论）
var currentFmt = "normal";     // 听后感格式
var injectedContextList = [];  // 已注入上下文副本（用于渲染）
var selectedResults = new Set(); // 搜索结果选中状态
var currentAbortCtrl = null;   // 流式输出的 AbortController
var currentReflId = null;      // 最近生成的听后感 refl_id
```

### md() 函数
自实现 Markdown 渲染器，支持：h1/h2/h3、`**bold**`、`*italic*`、`` `code` ``、`> blockquote`、`- / * / 1.` 列表、`---` 分割线。不依赖任何库。

### 关键函数
- `sendMessage()` — 流式发送，AbortController 控制停止
- `addMsg(role, text)` — 添加消息气泡，user 消息带 ✏️ 改写按钮
- `rewriteFrom(msgDiv)` — 撤回并重新编辑某条消息
- `extractKeywords()` — 提取关键词 + 推荐话题（分析后/加载历史后自动调用）
- `renderInjectedList()` — 渲染已注入面板（type 区分 📻/🌐，web 类型有 ✕ 移除按钮）
- `renderReflectionList(list)` — 渲染听后感历史列表，每项有「👁 预览」「⬇ 下载」
- `previewReflection(refl_id)` — 打开全屏 modal，iframe 指向 `/reflection/view/<id>`
- `loadConversation(conv_id)` — 加载历史对话，同时调用 extractKeywords + loadReflectionList
- `newDiscussion()` — 新建讨论（不刷新页面，重置状态）
- `finishGeneration()` — 流结束后恢复按钮状态，自动静默保存对话

---

## 八、小宇宙 URL 抓取

```python
# app.py _fetch_xiaoyuzhou_episode(eid)
# 小宇宙是 Next.js SSR，页面 HTML 中有 <script id="__NEXT_DATA__"> 含完整数据
# 提取 props.pageProps.episode.description 作为节目文字稿
# 注意：这是节目描述，不是 AI 字幕。AI 字幕需要另外的官方 API
```

---

## 九、已知问题 & 待改进

1. **DuckDuckGo 在中国大陆不稳定** — 已加多 region 重试（cn-zh → wt-wt → us-en）和多 backend 重试（api → html → lite），但仍可能失败，需要 VPN

2. **思维导图中文字体** — Caveat 字体（手写英文风格）需要联网从 Google Fonts 加载；离线时回退到 PingFang SC，外观不同

3. **小宇宙只能提取节目描述** — 描述通常较短，不是完整字幕。完整字幕需要付费账号调用官方 `api.xiaoyuzhoufm.com/v1/episode-transcript/get`

4. **听后感同格式覆盖** — 同一对话内，同一格式（如 magazine）只保留最后一次生成。如需保留所有历史版本，需改 `session["reflections"]` 的去重逻辑

5. **conversations/ 无法显示 reflections** — 加载历史对话时 reflections 列表来自 session，若 session 过期（重启 Flask 后），需从 conv JSON 的 `reflections` 字段恢复。当前已在 conv_data 中保存 reflections，但 conv_load 时未重新注入 session（可补充这一步）

6. **无用户认证** — 纯本地工具，无多用户隔离，所有数据均明文存储

---

## 十、Prompt 设计原则

### System Prompt（对话用）
- 包含播客全文 + AI 预处理摘要
- 要求每次回复必须有 `## 小标题`、`**加粗**`、`> 引用`、`- 列表`、emoji 标记
- 禁止一大段无格式纯文字
- 角色定位：懂这期播客的讨论伙伴，不是人生教练

### 听后感 Prompt（_CONV_INJECT 附加）
所有格式的 prompt 末尾都附加：
> 用户在对话中的追问、质疑、个人联系是文章核心，必须体现，不能只总结播客内容

### 思维导图 Prompt（handwritten）
要求输出纯 Markdown 层级大纲（`# ## ### ####`），25-40 个节点，每节点不超过 15 字，必须包含「我的追问」分支。

---

## 十一、安全约束

- **DeepSeek API 密钥**在 `.env` 文件，通过 `python-dotenv` 加载，**绝对不能在任何地方打印、返回给前端、提交到 git**
- `conv_id` / `refl_id` 在使用前均做 `re.match(r'^[\w-]+$', ...)` 校验，防路径穿越
- 所有文件读写限制在项目目录内的 `sessions/` `conversations/` `reflections/` 子目录

---

## 十二、快速改动指南

| 想改什么 | 改哪里 |
|---|---|
| AI 回复风格/格式要求 | `main.py` → `build_system_prompt()` 末尾的「回复格式要求」部分 |
| 听后感内容要求 | `main.py` → `REFLECTION_FORMAT_PROMPTS` 对应 key |
| 听后感 HTML 样式 | `app.py` → `_build_reflection_html()` 对应 `if fmt ==` 分支 |
| 思维导图布局/样式 | `app.py` → `_build_reflection_html()` → `fmt == "handwritten"` 中的 JS |
| 前端 UI 布局 | `templates/index.html` |
| 前端交互逻辑 | `static/app.js` |
| 新增 API 端点 | `app.py` 末尾添加 `@app.route(...)` |
| Markdown 渲染 | `static/app.js` → `function md(text)` |
