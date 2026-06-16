# 🎙️ 播客思考伙伴 Podcast Thinking Partner

> 把播客变成你真正的思考素材。粘贴文字稿或直接导入链接，和 AI 深度讨论，生成属于你的听后感。

本地运行的 Web 应用，基于 DeepSeek API。数据全部存在你自己的机器上。

---

## 界面预览

> 导入播客链接 → AI 深度对话 → 生成多格式听后感

---

## 功能亮点

- **📥 多种导入方式** — 粘贴文字稿 / 小宇宙·B站·YouTube 链接一键转写
- **🎙️ 音频完整转写** — yt-dlp 提取音频 + Groq 云端 Whisper 转写，YouTube 自动提取字幕（免费、秒完成）
- **🤖 AI 预处理** — 自动提炼播客核心论点，生成结构化摘要
- **💬 深度对话** — 4 种对话模式（解释 / 追问 / 辩论 / 普通），流式输出，可随时打断
- **🔍 网页搜索注入** — 搜索相关内容，一键注入对话上下文
- **✍️ 多格式听后感** — 普通版 / 📰 电子杂志 / 🗺️ 手绘思维导图 / 🧠 逻辑图
- **👁️ 在线预览** — 听后感直接在浏览器预览，无需下载
- **📚 历史管理** — 自动保存对话，随时继续，自动去重

---

## 快速开始

### 1. 克隆项目

```bash
git clone https://github.com/Cecilia-Wendy/-podcast-buddy.git
cd -podcast-buddy
```

### 2. 安装依赖

```bash
pip install -r requirements.txt
pip install yt-dlp groq   # 转写功能（可选）
```

### 3. 配置

```bash
cp .env.example .env
```

打开 `.env` 填入：

```
DEEPSEEK_API_KEY=sk-your-key    # 必填，从 platform.deepseek.com 获取
GROQ_API_KEY=gsk_your-key       # 可选，从 console.groq.com 获取（免费）
```

### 4. 启动

```bash
python app.py
```

打开浏览器访问 **http://localhost:8080**

**macOS 用户**：双击 `启动服务器.command`

**Windows 用户**：双击 `启动服务器.bat`

---

## 转写功能说明

| 平台 | 方式 | 速度 | 费用 |
|------|------|------|------|
| YouTube | 自动字幕提取 | 秒级 | 免费 |
| 小宇宙 / B站 | Groq 云端 Whisper | 1-3 分钟 | 免费（2小时/天） |
| 任意音频链接 | Groq 云端 Whisper | 1-3 分钟 | 免费 |

> Groq 免费额度每天 7200 秒音频，够用。超出可在 console.groq.com 购买额度（极低价）。

---

## 文件结构

```
podcast-buddy/
├── app.py              # Flask 服务器，全部 API 路由
├── main.py             # AI 调用、Prompt 构建、听后感生成
├── static/
│   └── app.js          # 前端逻辑（原生 JS，无框架依赖）
├── templates/
│   └── index.html      # 单页应用（含全部 CSS）
├── .env.example        # 环境变量模板
├── requirements.txt
├── 启动服务器.command   # macOS 一键启动
└── 启动服务器.bat       # Windows 一键启动
```

---

## 技术栈

| 项目 | 说明 |
|------|------|
| 后端 | Python + Flask，SSE 流式输出 |
| AI 对话 | DeepSeek `deepseek-chat` |
| 音频转写 | yt-dlp + Groq Whisper（云端） |
| 思维导图 | d3.js + rough.js（手绘风格） |
| 持久化 | 本地 JSON，无数据库 |

---

## 🗺️ 后续更新方向

- [ ] **语音输入** — 对话框支持语音提问，解放双手
- [ ] **B站弹幕注入** — 把弹幕作为「听众视角」注入讨论上下文
- [ ] **多集连续讨论** — 跨集追踪同一播客的观点演变
- [ ] **Anki 导出** — 把对话中的金句/知识点一键导出为 Anki 卡片
- [ ] **更多平台支持** — 喜马拉雅、Apple Podcasts 等
- [ ] **音频文件直接上传** — 支持本地 mp3/m4a 文件
- [ ] **云端部署版本** — Docker 一键部署，多设备同步

---

## 常见问题

**Q: 搜索功能没结果？**
A: DuckDuckGo 在大陆不稳定，建议开代理使用。

**Q: 小宇宙转写时报文件过大？**
A: 安装 ffmpeg（`brew install ffmpeg`）后自动分段处理，或选择较短的节目。

**Q: 能换其他 AI 模型吗？**
A: 可以。`main.py` 中 `create_client()` 改 `base_url` 即可接入 OpenAI、Qwen、Kimi 等。

---

## 贡献

欢迎 Issue 和 PR，特别欢迎：
- 更多平台的字幕/转写支持
- UI 优化和新的听后感格式
- Windows 和 Linux 的兼容性修复

---

## License

MIT
