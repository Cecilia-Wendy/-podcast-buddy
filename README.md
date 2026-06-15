# 🎙️ 播客思考伙伴 Podcast Thinking Partner

> 把播客变成你真正的思考素材。粘贴文字稿，和 AI 深度讨论，最后生成属于你的听后感。

本地运行的 Web 应用，基于 DeepSeek API。数据全部存在你自己的机器上，不上传任何内容。

---

## 功能亮点

- **📥 多种导入方式** — 直接粘贴文字稿，或输入小宇宙（xiaoyuzhoufm.com）链接自动抓取
- **🤖 AI 预处理** — 自动提炼播客核心论点，生成结构化摘要，提供预选搜索话题
- **💬 深度对话** — 4 种对话模式（解释 / 追问 / 辩论 / 普通），流式输出，可随时打断
- **🔍 网页搜索注入** — 搜索相关内容，一键注入对话上下文，AI 自动整合
- **✍️ 多格式听后感** — 普通版 / 📰 电子杂志 / 🗺️ 手绘思维导图 / 🧠 逻辑图，在线预览无需下载
- **📚 历史管理** — 自动保存对话，支持随时继续，自动去重不产生冗余记录

---

## 界面预览

```
┌─────────────────────────────────────────────────────────────┐
│  左侧：播客内容 + 关键词 + 推荐搜索 + 网页搜索 + 已注入    │
│  中间：对话区（流式输出，支持 Markdown 渲染）               │
│  右侧：听后感生成 + 历史听后感列表（点击在线预览）          │
└─────────────────────────────────────────────────────────────┘
```

---

## 快速开始

### 1. 克隆项目

```bash
git clone https://github.com/your-username/podcast-buddy.git
cd podcast-buddy
```

### 2. 安装依赖

```bash
pip install -r requirements.txt
```

依赖项：`flask` `openai` `python-dotenv` `duckduckgo-search` `requests` `beautifulsoup4`

### 3. 配置 API Key

```bash
cp .env.example .env
```

打开 `.env`，填入你的 DeepSeek API Key：

```
DEEPSEEK_API_KEY=sk-your-key-here
```

> 在 [DeepSeek 开放平台](https://platform.deepseek.com) 注册获取，费用极低（约 ¥1 = 100万 tokens）。

### 4. 启动

```bash
python app.py
```

打开浏览器访问 **http://localhost:8080**

**macOS 用户**：双击 `启动服务器.command` 即可（需要先在终端执行一次 `chmod +x 启动服务器.command`）

---

## 使用流程

```
① 导入文字稿
   └─ 粘贴文本  或  输入小宇宙链接（自动抓取节目描述）

② 点击「分析文字稿」
   └─ AI 提炼核心论点，生成推荐搜索话题

③ 开始对话
   └─ 自由提问 / 选择模式（解释 / 追问 / 辩论）
   └─ 可搜索网页内容，选中后注入对话

④ 生成听后感
   └─ 选择格式，点击生成
   └─ 点「👁 在线预览」直接查看，或「⬇ 下载」存为 HTML

⑤ 历史记录
   └─ 对话自动保存，可从「历史」恢复继续讨论
```

---

## 文件结构

```
podcast-buddy/
├── app.py              # Flask 服务器，全部 API 路由
├── main.py             # 核心业务逻辑（AI 调用、Prompt 构建、听后感生成）
├── static/
│   └── app.js          # 前端逻辑（原生 JS，无框架依赖）
├── templates/
│   └── index.html      # 单页应用（含全部 CSS）
├── .env.example        # 环境变量模板
├── requirements.txt
└── 启动服务器.command   # macOS 一键启动
```

运行后自动创建：
- `sessions/` — 临时对话状态（可随时清空）
- `conversations/` — 已保存对话记录
- `reflections/` — 已生成的听后感 HTML

---

## 技术细节

| 项目 | 说明 |
|------|------|
| 后端 | Python + Flask，Server-Sent Events 流式输出 |
| AI | DeepSeek `deepseek-chat` 模型（OpenAI SDK 兼容） |
| 搜索 | DuckDuckGo（无需 API Key，自动多 region 重试） |
| 思维导图 | d3.js + rough.js（手绘风格，左右分裂树布局） |
| 持久化 | 本地 JSON 文件，无数据库依赖 |
| 隐私 | 数据仅存本地，只有 AI 请求会发往 DeepSeek API |

---

## 常见问题

**Q: 搜索功能没结果？**  
A: DuckDuckGo 在中国大陆访问不稳定，建议开启代理/VPN 后使用。

**Q: 小宇宙链接抓取失败？**  
A: 目前只能抓取节目描述（通常较短），不是完整字幕。完整字幕建议手动粘贴。

**Q: 能换其他 AI 模型吗？**  
A: 可以。`main.py` 中的 `create_client()` 返回 OpenAI SDK 客户端，把 `base_url` 和模型名改成其他兼容接口即可（如 OpenAI、Qwen、Kimi 等）。

**Q: 数据安全吗？**  
A: 对话内容会发送给 DeepSeek API 用于生成回复。其他数据（文字稿、笔记）仅存在本地。

---

## 贡献

欢迎提 Issue 和 PR。几个值得改进的方向：

- [ ] 支持更多播客平台的链接导入（喜马拉雅、Apple Podcasts 等）
- [ ] 接入小宇宙官方字幕 API（需要付费账号）
- [ ] 支持音频文件上传 + Whisper 转写
- [ ] 听后感导出为 PDF（当前需借助浏览器打印）
- [ ] 多用户/云端部署支持

---

## License

MIT
