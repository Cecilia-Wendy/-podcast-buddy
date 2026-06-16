"""播客思考伙伴 —— Web 服务器"""

import json
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request, stream_with_context

from main import (
    build_system_prompt,
    create_client,
    generate_reflection,
    load_api_key,
    preprocess_transcript,
    save_reflection,
)

load_dotenv()

app = Flask(__name__)
api_key = load_api_key()
client = create_client(api_key)
sessions = {}

CONVERSATIONS_DIR = Path(__file__).parent / "conversations"
CONVERSATIONS_DIR.mkdir(exist_ok=True)

SESSIONS_DIR = Path(__file__).parent / "sessions"
SESSIONS_DIR.mkdir(exist_ok=True)

REFLECTIONS_DIR = Path(__file__).parent / "reflections"
REFLECTIONS_DIR.mkdir(exist_ok=True)

try:
    from duckduckgo_search import DDGS
    SEARCH_AVAILABLE = True
except ImportError:
    SEARCH_AVAILABLE = False

try:
    import requests as _requests
    from bs4 import BeautifulSoup
    FETCH_AVAILABLE = True
except ImportError:
    FETCH_AVAILABLE = False

try:
    import yt_dlp
    YTDLP_AVAILABLE = True
except ImportError:
    YTDLP_AVAILABLE = False

try:
    from faster_whisper import WhisperModel
    WHISPER_AVAILABLE = True
except ImportError:
    WHISPER_AVAILABLE = False

_whisper_model = None
_whisper_model_lock = threading.Lock()

def _get_whisper_model():
    global _whisper_model
    with _whisper_model_lock:
        if _whisper_model is None:
            size = os.getenv("WHISPER_MODEL_SIZE", "small")
            _whisper_model = WhisperModel(size, device="cpu", compute_type="int8")
        return _whisper_model

# task_id → {status, progress, transcript, title, error}
_transcribe_tasks = {}


def _try_subtitles(url, tmpdir):
    """尝试用 yt-dlp 下载字幕（YouTube 等有自动字幕的平台），返回 (text, title) 或 (None, None)"""
    try:
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "writeautomaticsub": True,
            "writesubtitles": True,
            "subtitleslangs": ["zh-Hans", "zh", "zh-CN", "en"],
            "subtitlesformat": "vtt",
            "outtmpl": os.path.join(tmpdir, "sub.%(ext)s"),
            "noplaylist": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            title = info.get("title", "未知标题")

        # 找到下载的字幕文件
        sub_files = [f for f in os.listdir(tmpdir) if f.endswith(".vtt")]
        if not sub_files:
            return None, None

        # 解析 VTT 字幕为纯文本
        vtt_path = os.path.join(tmpdir, sub_files[0])
        lines = []
        seen = set()
        with open(vtt_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("WEBVTT") or "-->" in line or line.isdigit():
                    continue
                # 去掉 HTML 标签和时间戳标注
                import re as _re
                line = _re.sub(r"<[^>]+>", "", line)
                line = _re.sub(r"&\w+;", "", line)
                if line and line not in seen:
                    seen.add(line)
                    lines.append(line)
        text = "\n".join(lines)
        return (text, title) if len(text) > 100 else (None, None)
    except Exception:
        return None, None


def _transcribe_worker(task_id, url):
    import tempfile, shutil
    task = _transcribe_tasks[task_id]
    tmpdir = None
    try:
        groq_key = os.getenv("GROQ_API_KEY", "")
        use_groq = bool(groq_key)

        if not use_groq and not WHISPER_AVAILABLE:
            raise ValueError("请在 .env 中设置 GROQ_API_KEY，或安装 faster-whisper")

        task["progress"] = "正在获取内容..."
        task["status"] = "downloading"
        tmpdir = tempfile.mkdtemp()

        # 先尝试下载字幕（YouTube 等平台，免费、秒完成）
        sub_text, sub_title = _try_subtitles(url, tmpdir)
        if sub_text:
            task["transcript"] = sub_text
            task["title"] = sub_title
            task["status"] = "done"
            task["progress"] = f"✅ 已提取字幕：{sub_title}"
            return

        # 没有字幕，走音频转写流程
        task["progress"] = "无字幕，正在下载音频..."
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestaudio/best",
            "outtmpl": os.path.join(tmpdir, "audio.%(ext)s"),
            "noplaylist": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            title = info.get("title", "未知标题")
            ext = info.get("ext", "m4a")
            duration = info.get("duration", 0)

        audio_path = os.path.join(tmpdir, f"audio.{ext}")
        if not os.path.exists(audio_path):
            # 找 tmpdir 里第一个文件
            files = os.listdir(tmpdir)
            if not files:
                raise ValueError("音频下载失败，请检查链接")
            audio_path = os.path.join(tmpdir, files[0])

        size_mb = os.path.getsize(audio_path) / (1024 * 1024)
        task["title"] = title
        mins = int(duration // 60) if duration else "?"
        task["progress"] = f"音频已下载（{size_mb:.0f}MB），开始转写《{title}》..."
        task["status"] = "transcribing"

        if use_groq:
            # 第二步（Groq）：若文件过大，分段转写
            from groq import Groq as _Groq
            groq_client = _Groq(api_key=groq_key)

            CHUNK_MB = 20
            CHUNK_SIZE = CHUNK_MB * 1024 * 1024

            def _transcribe_file(path, label):
                with open(path, "rb") as f:
                    r = groq_client.audio.transcriptions.create(
                        file=(os.path.basename(path), f),
                        model="whisper-large-v3-turbo",
                        language="zh",
                        response_format="text",
                    )
                return r if isinstance(r, str) else r.text

            if size_mb <= 25:
                task["progress"] = f"上传至 Groq 转写中（约 {mins} 分钟音频）..."
                result = _transcribe_file(audio_path, "audio")
            else:
                # 分块：用 ffmpeg 切片（需要 ffmpeg），否则按时间段重新下载
                import shutil as _shutil
                has_ffmpeg = _shutil.which("ffmpeg") is not None
                if not has_ffmpeg:
                    raise ValueError(
                        f"音频 {size_mb:.0f}MB 超过 Groq 25MB 限制，需要 ffmpeg 来分段。"
                        f"请运行：brew install ffmpeg，然后重试。"
                    )
                # ffmpeg 切割成 20MB 以内的片段（按时间）
                seg_secs = int((CHUNK_SIZE / os.path.getsize(audio_path)) * (duration or 3600))
                seg_secs = max(60, seg_secs - 30)  # 留余量
                import subprocess
                seg_pattern = os.path.join(tmpdir, "seg%03d.mp3")
                subprocess.run([
                    "ffmpeg", "-i", audio_path,
                    "-f", "segment", "-segment_time", str(seg_secs),
                    "-ac", "1", "-ar", "16000", "-b:a", "32k",
                    "-reset_timestamps", "1", seg_pattern,
                    "-loglevel", "error"
                ], check=True)
                segs = sorted(f for f in os.listdir(tmpdir) if f.startswith("seg"))
                texts = []
                for i, seg in enumerate(segs):
                    task["progress"] = f"分段转写 {i+1}/{len(segs)}..."
                    texts.append(_transcribe_file(os.path.join(tmpdir, seg), seg))
                result = "\n".join(texts)
            transcript = result if isinstance(result, str) else result.text
        else:
            # 第二步（本地）：faster-whisper 转写
            model = _get_whisper_model()
            segments, _ = model.transcribe(
                audio_path,
                language="zh",
                beam_size=5,
                vad_filter=True,
            )
            parts = []
            for seg in segments:
                parts.append(seg.text.strip())
                task["progress"] = f"转写中... {int(seg.end)}s / {duration or '?'}s"
            transcript = "\n".join(parts)

        task["transcript"] = transcript
        task["status"] = "done"
        task["progress"] = "转写完成！"

    except Exception as e:
        task["status"] = "error"
        task["error"] = str(e)[:400]
    finally:
        if tmpdir and os.path.exists(tmpdir):
            shutil.rmtree(tmpdir, ignore_errors=True)


# ── Session persistence ─────────────────────────────────────────────

def _session_path(session_id):
    return SESSIONS_DIR / f"{session_id}.json"

def persist_session(session_id):
    if session_id in sessions:
        _session_path(session_id).write_text(
            json.dumps(sessions[session_id], ensure_ascii=False), encoding="utf-8"
        )

def get_session(session_id):
    """从内存或磁盘获取 session，找不到返回 None"""
    if session_id in sessions:
        return sessions[session_id]
    path = _session_path(session_id)
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        sessions[session_id] = data
        return data
    return None


# ── Pages ───────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


# ── File & URL import ────────────────────────────────────────────────

@app.route("/api/load-file", methods=["POST"])
def api_load_file():
    data = request.json or {}
    filepath = data.get("filepath", "").strip()
    if not filepath:
        return jsonify({"error": "请提供文件路径"}), 400
    path = Path(filepath).expanduser()
    if not path.exists():
        return jsonify({"error": f"文件不存在: {filepath}"}), 404
    try:
        transcript = path.read_text(encoding="utf-8")
    except Exception as e:
        return jsonify({"error": f"读取失败: {e}"}), 400
    return jsonify({"transcript": transcript})


@app.route("/api/fetch-url", methods=["POST"])
def api_fetch_url():
    """从 URL 抓取播客文字稿/文章正文"""
    if not FETCH_AVAILABLE:
        return jsonify({"error": "请安装: pip install requests beautifulsoup4 --break-system-packages"}), 503

    data = request.json or {}
    url = data.get("url", "").strip()
    if not url:
        return jsonify({"error": "请提供 URL"}), 400

    # 小宇宙单集专用提取
    xyz_match = re.search(r'xiaoyuzhoufm\.com/episode/([a-zA-Z0-9]+)', url)
    if xyz_match:
        return _fetch_xiaoyuzhou_episode(xyz_match.group(1))

    # 通用网页提取
    return _fetch_generic_url(url)


def _fetch_xiaoyuzhou_episode(eid):
    """小宇宙单集：从页面 __NEXT_DATA__ 提取节目标题 + 原文描述（Show Notes）"""
    WEB_HEADERS = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }

    try:
        # 抓取网页并从 __NEXT_DATA__ 提取单集信息（Next.js SSR 内嵌 JSON）
        page_resp = _requests.get(
            f"https://www.xiaoyuzhoufm.com/episode/{eid}",
            headers=WEB_HEADERS, timeout=15
        )
        page_resp.raise_for_status()

        episode_data = {}
        nd_match = re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', page_resp.text, re.S)
        if nd_match:
            try:
                next_data = json.loads(nd_match.group(1))
                episode_data = next_data.get('props', {}).get('pageProps', {}).get('episode', {}) or {}
            except Exception:
                pass

        title = episode_data.get('title', f'小宇宙单集 {eid}')
        description = (episode_data.get('description', '') or '').strip()

        # 获取播客名称
        podcast = episode_data.get('podcast', {}) or {}
        podcast_name = podcast.get('title', '')

        if not description:
            return jsonify({"error": "未能提取到节目描述，请手动粘贴文字稿"}), 400

        # 拼接完整原文：播客名 + 单集标题 + 节目描述
        header = f"播客：{podcast_name}\n单集：{title}\n\n" if podcast_name else f"单集：{title}\n\n"
        transcript = header + description

        return jsonify({"transcript": transcript, "title": title, "char_count": len(transcript)})

    except Exception as e:
        return jsonify({"error": f"小宇宙提取失败: {str(e)[:200]}"}), 500


def _fetch_generic_url(url):
    """通用网页正文提取（BeautifulSoup）"""
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        resp = _requests.get(url, headers=headers, timeout=15)
        resp.encoding = resp.apparent_encoding or "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        for tag in soup(["script", "style", "nav", "header", "footer", "aside", "iframe"]):
            tag.decompose()

        selectors = [
            "article", ".article-content", ".content", ".post-content",
            ".episode-description", ".shownotes", "#content", "main",
        ]
        body = None
        for sel in selectors:
            el = soup.select_one(sel)
            if el and len(el.get_text(strip=True)) > 200:
                body = el
                break
        if not body:
            body = soup.body or soup

        text = body.get_text(separator="\n", strip=True)
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        transcript = "\n".join(lines)

        if len(transcript) < 100:
            return jsonify({"error": "未能提取到足够的文字内容，请检查链接或手动粘贴"}), 400

        title = soup.title.string.strip() if soup.title else url
        return jsonify({"transcript": transcript, "title": title, "char_count": len(transcript)})

    except Exception as e:
        return jsonify({"error": f"抓取失败: {str(e)[:200]}"}), 500


# ── Whisper 转写 ─────────────────────────────────────────────────────

@app.route("/api/transcribe", methods=["POST"])
def api_transcribe():
    """启动后台转写任务，返回 task_id"""
    has_groq = bool(os.getenv("GROQ_API_KEY", ""))
    if not YTDLP_AVAILABLE:
        return jsonify({"error": "请先安装 yt-dlp：pip install yt-dlp"}), 503
    if not has_groq and not WHISPER_AVAILABLE:
        return jsonify({"error": "请在 .env 中设置 GROQ_API_KEY，或安装 faster-whisper"}), 503

    data = request.json or {}
    url = data.get("url", "").strip()
    if not url:
        return jsonify({"error": "请提供 URL"}), 400

    task_id = uuid.uuid4().hex
    _transcribe_tasks[task_id] = {
        "status": "pending",
        "progress": "准备中...",
        "transcript": None,
        "title": None,
        "error": None,
    }
    threading.Thread(target=_transcribe_worker, args=(task_id, url), daemon=True).start()
    return jsonify({"task_id": task_id})


@app.route("/api/transcribe/status/<task_id>")
def api_transcribe_status(task_id):
    """SSE 推送转写进度，完成后推送一次 done"""
    import time
    if not re.match(r'^[a-f0-9]{32}$', task_id):
        return jsonify({"error": "invalid task_id"}), 400

    def generate():
        while True:
            task = _transcribe_tasks.get(task_id)
            if not task:
                yield f"data: {json.dumps({'status':'error','error':'任务不存在'})}\n\n"
                break
            yield f"data: {json.dumps(task, ensure_ascii=False)}\n\n"
            if task["status"] in ("done", "error"):
                break
            time.sleep(1)

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ── Analyze ──────────────────────────────────────────────────────────

@app.route("/api/analyze", methods=["POST"])
def api_analyze():
    data = request.json or {}
    transcript = data.get("transcript", "").strip()
    if not transcript:
        return jsonify({"error": "文字稿不能为空"}), 400

    session_id = uuid.uuid4().hex
    preprocess_result = preprocess_transcript(client, transcript)
    system_prompt = build_system_prompt(transcript, preprocess_result)

    sessions[session_id] = {
        "messages": [{"role": "system", "content": system_prompt}],
        "transcript": transcript,
        "preprocess_result": preprocess_result,
        "injected_context": [{
            "title": f"播客文字稿（{len(transcript)} 字）",
            "url": "",
            "snippet": transcript[:120],
            "injected_at": datetime.now().strftime("%H:%M"),
            "type": "transcript",
        }],
    }
    persist_session(session_id)
    return jsonify({"session_id": session_id, "preprocess_result": preprocess_result})


# ── Chat ─────────────────────────────────────────────────────────────

MODE_PROMPTS = {
    "explain": (
        "【解释模式】请先解释相关术语和背景知识，再结合播客原文说清楚，"
        "答案要具体，必要时直接引用原文。\n\n用户提问："
    ),
    "probe": (
        "【追问模式】请深入展开以下内容，发散相关延伸和更深层的问题，"
        "并在回答末尾主动提出一个值得继续探讨的问题。\n\n用户说："
    ),
    "debate": (
        "【辩论模式】请强制站反对立场，找出以下观点的漏洞、反例或被忽略的前提，"
        "论证要严密，不要妥协。\n\n用户的观点："
    ),
}


@app.route("/api/chat", methods=["POST"])
def api_chat():
    data = request.json or {}
    session_id = data.get("session_id", "")
    message = data.get("message", "").strip()
    mode = data.get("mode", "").strip()

    session = get_session(session_id)
    if not session:
        return jsonify({"error": "会话无效，请重新分析文字稿"}), 400
    if not message:
        return jsonify({"error": "消息不能为空"}), 400

    session["messages"].append({"role": "user", "content": message})

    if mode and mode in MODE_PROMPTS:
        api_messages = session["messages"][:-1] + [
            {"role": "user", "content": MODE_PROMPTS[mode] + message}
        ]
    else:
        api_messages = session["messages"]

    def generate():
        full_reply = ""
        try:
            stream = client.chat.completions.create(
                model="deepseek-chat",
                messages=api_messages,
                temperature=0.7,
                stream=True,
            )
            for chunk in stream:
                content = (chunk.choices[0].delta.content or "") if chunk.choices else ""
                if content:
                    full_reply += content
                    yield f"data: {json.dumps({'c': content}, ensure_ascii=False)}\n\n"
        except GeneratorExit:
            pass  # 用户主动停止
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
        finally:
            if full_reply:
                session["messages"].append({"role": "assistant", "content": full_reply})
                persist_session(session_id)
            yield "data: {\"done\":true}\n\n"

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


@app.route("/api/undo", methods=["POST"])
def api_undo():
    data = request.json or {}
    session_id = data.get("session_id", "")
    mode = data.get("mode", "full")

    session = get_session(session_id)
    if not session:
        return jsonify({"error": "会话无效"}), 400

    messages = session["messages"]
    if mode == "question_only":
        for i in range(len(messages) - 1, -1, -1):
            if messages[i]["role"] == "user":
                messages.pop(i)
                break
    else:
        for role in ("assistant", "user"):
            for i in range(len(messages) - 1, -1, -1):
                if messages[i]["role"] == role:
                    messages.pop(i)
                    break

    persist_session(session_id)
    turns = len([m for m in messages if m["role"] == "user"])
    return jsonify({"ok": True, "remaining_turns": turns})


# ── Search ───────────────────────────────────────────────────────────

@app.route("/api/search", methods=["POST"])
def api_search():
    if not SEARCH_AVAILABLE:
        return jsonify({"error": "请先安装: pip install duckduckgo-search --break-system-packages"}), 503

    data = request.json or {}
    query = data.get("query", "").strip()
    session_id = data.get("session_id", "")
    if not query:
        return jsonify({"error": "请输入搜索词"}), 400

    # ── Step 1: AI 理解意图，生成多个优化搜索词（中英文） ──────────────
    session = get_session(session_id) if session_id else None
    context_hint = ""
    if session:
        pre = (session.get("preprocess_result", "") or "")[:300]
        if pre:
            context_hint = f"\n\n播客背景简介：{pre}"

    ai_queries = [query]
    try:
        prompt = (
            f'用户想搜索："{query}"{context_hint}\n\n'
            '请生成4个最佳搜索词组合，要求：\n'
            '- 2个中文关键词（精准专业名词）\n'
            '- 2个英文关键词\n'
            '每行一个，直接输出搜索词，不加序号或解释：'
        )
        resp = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=120,
        )
        generated = [q.strip() for q in resp.choices[0].message.content.strip().split("\n") if q.strip()][:4]
        if generated:
            ai_queries = generated
    except Exception:
        pass  # 降级：直接用原查询词

    # ── Step 2: 并行搜索所有查询词，跨 region/backend 重试 ────────────
    all_results = []
    seen_urls = set()

    def search_one(q):
        for region in ['cn-zh', 'wt-wt', 'us-en']:
            for backend in ['api', 'html', 'lite']:
                try:
                    with DDGS() as ddgs:
                        raw = list(ddgs.text(q, region=region, safesearch='off',
                                             max_results=5, backend=backend))
                    if raw:
                        return raw
                except Exception:
                    continue
        return []

    for q in ai_queries:
        for r in search_one(q):
            url = r.get("href", "")
            if url and url not in seen_urls:
                seen_urls.add(url)
                all_results.append({
                    "title": r.get("title", ""),
                    "url": url,
                    "snippet": r.get("body", ""),
                })
        if len(all_results) >= 12:
            break

    if not all_results:
        return jsonify({
            "error": "搜索不可用，请检查网络 / 开启 VPN",
            "ai_queries": ai_queries,
        }), 500

    return jsonify({
        "results": all_results[:8],
        "query": query,
        "ai_queries": ai_queries,
    })


@app.route("/api/extract-keywords", methods=["POST"])
def api_extract_keywords():
    data = request.json or {}
    session_id = data.get("session_id", "")
    session = get_session(session_id)
    if not session:
        return jsonify({"error": "会话无效"}), 400

    preprocess = session.get("preprocess_result", "")
    if not preprocess:
        return jsonify({"keywords": [], "suggestions": []})

    prompt = f"""根据以下播客分析内容，生成两类输出：

1. 关键词（6个，专有名词/人名/公司/概念，每行一个）
===KEYWORDS===
...

2. 推荐搜索话题（5个，用户可能想深入了解的具体问题/话题，每行一个，写成完整搜索短语）
===TOPICS===
...

播客分析：
{preprocess[:1000]}"""
    response = client.chat.completions.create(
        model="deepseek-chat",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3,
    )
    text = response.choices[0].message.content.strip()
    keywords, topics = [], []
    current = None
    for line in text.split("\n"):
        line = line.strip()
        if "===KEYWORDS===" in line:
            current = "kw"
        elif "===TOPICS===" in line:
            current = "tp"
        elif line and not line.startswith("==="):
            line = line.lstrip("0123456789.-） ")
            if current == "kw" and len(keywords) < 6:
                keywords.append(line)
            elif current == "tp" and len(topics) < 5:
                topics.append(line)
    return jsonify({"keywords": keywords, "suggestions": topics})


@app.route("/api/inject-context", methods=["POST"])
def api_inject_context():
    data = request.json or {}
    session_id = data.get("session_id", "")
    items = data.get("items", [])

    session = get_session(session_id)
    if not session:
        return jsonify({"error": "会话无效，请先分析播客"}), 400
    if not items:
        return jsonify({"error": "没有可注入的内容"}), 400

    context_text = "\n\n".join(
        f"[{i+1}] {item['title']}\n{item['snippet']}\n来源: {item['url']}"
        for i, item in enumerate(items)
    )
    session["messages"].append({
        "role": "user",
        "content": f"[以下是补充的网络背景资料，请在后续讨论中参考]\n\n{context_text}",
    })
    session["messages"].append({
        "role": "assistant",
        "content": f"已收到 {len(items)} 条背景资料，我会在后续讨论中参考这些来源。",
    })
    # 记录注入的上下文列表
    if "injected_context" not in session:
        session["injected_context"] = []
    existing_urls = {c.get("url", "") for c in session["injected_context"] if c.get("url")}
    added = 0
    for item in items:
        url = item.get("url", "")
        if url and url in existing_urls:
            continue  # 防重复
        existing_urls.add(url)
        session["injected_context"].append({
            "title": item.get("title", ""),
            "url": url,
            "snippet": item.get("snippet", "")[:80],
            "injected_at": datetime.now().strftime("%H:%M"),
            "type": "web",
        })
        added += 1
    items_count = added  # 实际注入数
    persist_session(session_id)
    return jsonify({"ok": True, "injected": items_count, "total_context": len(session["injected_context"])})


@app.route("/api/remove-context", methods=["POST"])
def api_remove_context():
    data = request.json or {}
    session_id = data.get("session_id", "")
    index = data.get("index", -1)
    session = get_session(session_id)
    if not session:
        return jsonify({"error": "会话无效"}), 400
    ctx = session.get("injected_context", [])
    if 0 <= index < len(ctx):
        if ctx[index].get("type") == "transcript":
            return jsonify({"error": "文字稿不能移除"}), 400
        ctx.pop(index)
        persist_session(session_id)
    return jsonify({"ok": True, "total": len(ctx)})


@app.route("/api/context-list", methods=["POST"])
def api_context_list():
    """获取当前 session 的所有已注入上下文"""
    data = request.json or {}
    session_id = data.get("session_id", "")
    session = get_session(session_id)
    if not session:
        return jsonify({"error": "会话无效"}), 400
    return jsonify({"items": session.get("injected_context", [])})


# ── Reflection ───────────────────────────────────────────────────────

@app.route("/api/reflection", methods=["POST"])
def api_reflection():
    data = request.json or {}
    session_id = data.get("session_id", "")
    fmt = data.get("format", "normal")

    session = get_session(session_id)
    if not session:
        return jsonify({"error": "会话无效，请重新分析文字稿"}), 400

    reflection_text = generate_reflection(client, session["messages"], fmt)
    filepath = save_reflection(reflection_text, "播客")

    # 生成 HTML 并保存，用于在线预览
    title_text = (session.get("preprocess_result", "")[:50] or "播客").split("\n")[0].strip()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    import html as html_module
    html_content = _build_reflection_html(reflection_text, fmt, title_text, now_str)
    refl_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{session_id[:6]}_{fmt}"
    (REFLECTIONS_DIR / f"{refl_id}.html").write_text(html_content, encoding="utf-8")

    fmt_labels = {"normal":"普通版","magazine":"电子杂志","handwritten":"手绘思维导图","diagram":"逻辑图","notes":"速记笔记"}
    refl_meta = {
        "refl_id": refl_id,
        "format": fmt,
        "label": fmt_labels.get(fmt, fmt),
        "created_at": datetime.now().strftime("%m-%d %H:%M"),
    }
    if "reflections" not in session:
        session["reflections"] = []
    # 同一格式只保留最新一份
    session["reflections"] = [r for r in session["reflections"] if r.get("format") != fmt]
    session["reflections"].insert(0, refl_meta)
    persist_session(session_id)

    return jsonify({
        "reflection": reflection_text,
        "filepath": str(filepath),
        "format": fmt,
        "refl_id": refl_id,
        "reflections": session["reflections"],
    })


def _build_reflection_html(text, fmt, title_text, now_str):
    """把听后感 Markdown 文本转换为对应格式的完整 HTML，可供下载或在线预览"""
    import html as html_module

    # ── 手绘笔记 → 居中辐射思维导图，两侧对称展开 ───────────────────────
    if fmt == "handwritten":
        md_json = json.dumps(text)
        html_content = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>思维导图｜{title_text[:30]}</title>
<link href="https://fonts.googleapis.com/css2?family=Caveat:wght@400;600;700&display=swap" rel="stylesheet">
<style>
  *{{margin:0;padding:0;box-sizing:border-box}}
  body{{
    background:#fdf6e3;
    background-image:repeating-linear-gradient(transparent 0,transparent 27px,#ddd3be 27px,#ddd3be 28px);
    overflow:hidden;width:100vw;height:100vh;
    font-family:'Caveat','PingFang SC',cursive;
  }}
  #svg{{position:absolute;top:0;left:0;width:100%;height:100%;cursor:grab}}
  #svg:active{{cursor:grabbing}}
  .bar{{
    position:fixed;top:14px;right:16px;display:flex;gap:8px;z-index:9;
  }}
  .bar button{{
    background:#5d4037;color:#fff8ee;border:2px solid #3e2723;
    border-radius:6px;padding:7px 16px;font-size:16px;
    font-family:'Caveat',cursive;cursor:pointer;
    box-shadow:3px 3px 0 #3e2723;transition:box-shadow .1s,transform .1s;
  }}
  .bar button:active{{transform:translate(2px,2px);box-shadow:1px 1px 0 #3e2723}}
  .foot{{position:fixed;bottom:10px;left:16px;font-size:14px;color:#a0856a;pointer-events:none}}
</style>
</head>
<body>
<div class="bar">
  <button onclick="fitView()">📌 居中</button>
  <button onclick="window.print()">🖨️ 打印</button>
</div>
<svg id="svg"></svg>
<div class="foot">播客思考伙伴 · {now_str}</div>

<script src="https://cdn.jsdelivr.net/npm/d3@7/dist/d3.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/roughjs@4.6.0/bundled/rough.js"></script>
<script>
(function(){{
var raw = {md_json};

// ── 解析 Markdown ──────────────────────────────────────
function parse(md){{
  var root=null, stack=[];
  md.split('\\n').forEach(function(line){{
    var m=line.match(/^(#+)\\s+(.+)/);
    if(!m)return;
    var d=m[1].length, name=m[2].trim();
    var node={{name:name,children:[],depth:d}};
    if(d===1){{ root=node; stack=[{{n:node,d:1}}]; }}
    else{{
      while(stack.length>1 && stack[stack.length-1].d>=d) stack.pop();
      if(stack.length) stack[stack.length-1].n.children.push(node);
      stack.push({{n:node,d:d}});
    }}
  }});
  return root;
}}

var data=parse(raw);
if(!data){{ document.body.innerHTML='<p style="padding:40px;font-size:20px">解析失败</p>'; return; }}

var W=window.innerWidth, H=window.innerHeight;
var svgEl=document.getElementById('svg');
svgEl.setAttribute('width',W); svgEl.setAttribute('height',H);
var rc=rough.svg(svgEl);

// 颜色方案（彩色笔）
var COLS=['#c62828','#1565c0','#2e7d32','#6a1b9a','#e65100','#00695c','#4527a0'];
function col(node){{
  var n=node; while(n.depth>1&&n.parent) n=n.parent;
  if(n.depth===0) return '#3e2723';
  return COLS[(n.parent?n.parent.children.indexOf(n):0)%COLS.length];
}}

// ── 布局：左右分裂树（XMind 经典样式）─────────────────────
// 把根的子节点分成左半和右半，左侧用 horizontal tree 反向
var root=d3.hierarchy(data);
var kids=root.children||[];
// 分左右
var right_kids=[], left_kids=[];
kids.forEach(function(k,i){{ if(i%2===0) right_kids.push(k); else left_kids.push(k); }});

// 分别对左右各做一棵树
var NODE_H=44, NODE_W=220;
function layoutSide(nodes, direction){{
  // 简单手工布局：按节点数均匀排
  var results=[];
  function walk(node, x, yStart, ySpan, depth){{
    var cy=yStart+ySpan/2;
    node._x=direction==='right'?x:(-x);
    node._y=cy;
    node._col=col(node);
    node._depth=node.depth;
    results.push(node);
    if(!node.children||!node.children.length) return;
    var perChild=ySpan/node.children.length;
    node.children.forEach(function(child,i){{
      walk(child, x+NODE_W, yStart+i*perChild, perChild, depth+1);
    }});
  }}
  var totalH=nodes.reduce(function(a,n){{ return a+countLeaves(n)*NODE_H; }},0);
  var y0=-totalH/2;
  nodes.forEach(function(n){{
    var h=countLeaves(n)*NODE_H;
    walk(n, NODE_W*1.1, y0, h, 1);
    y0+=h;
  }});
  return results;
}}

function countLeaves(n){{
  if(!n.children||!n.children.length) return 1;
  return n.children.reduce(function(a,c){{return a+countLeaves(c);}},0);
}}

// 根节点
root._x=0; root._y=0; root._depth=0; root._col='#3e2723';

var allNodes=[root];
layoutSide(right_kids,'right').forEach(function(n){{allNodes.push(n);}});
layoutSide(left_kids,'left').forEach(function(n){{allNodes.push(n);}});

// ── 画布 group ─────────────────────────────────────────
var g=document.createElementNS('http://www.w3.org/2000/svg','g');
svgEl.appendChild(g);

// ── 连接线 ────────────────────────────────────────────
function drawLinks(nodes){{
  nodes.forEach(function(node){{
    if(!node.parent) return;
    var px=node.parent._x, py=node.parent._y;
    var tx=node._x, ty=node._y;
    var color=node._col;
    var depth=node._depth;
    // S曲线
    var cx1=px+(tx-px)*0.55, cy1=py, cx2=px+(tx-px)*0.45, cy2=ty;
    var path='M '+px+' '+py+' C '+cx1+' '+cy1+', '+cx2+' '+cy2+', '+tx+' '+ty;
    g.appendChild(rc.path(path,{{
      stroke:color, strokeWidth:depth===1?2.8:1.6,
      roughness:depth===1?2.2:1.4, bowing:depth===1?3:1.5,
    }}));
  }});
}}

drawLinks(allNodes);

// ── 节点 ──────────────────────────────────────────────
function makeT(x,y,anchor,sz,weight,fill,text,rot){{
  var t=document.createElementNS('http://www.w3.org/2000/svg','text');
  t.setAttribute('x',x); t.setAttribute('y',y);
  t.setAttribute('text-anchor',anchor);
  t.style.fontFamily="Caveat,'PingFang SC',cursive";
  t.style.fontSize=sz+'px'; t.style.fontWeight=weight; t.style.fill=fill;
  if(rot) t.setAttribute('transform','rotate('+rot+' '+x+' '+y+')');
  t.textContent=text; return t;
}}

allNodes.forEach(function(node){{
  var x=node._x, y=node._y, color=node._col, name=node.data.name, depth=node._depth;
  if(depth===0){{
    var ew=Math.max(name.length*20+30,130);
    g.appendChild(rc.ellipse(x,y,ew,54,{{fill:'#fff9e6',fillStyle:'solid',stroke:'#3e2723',strokeWidth:3,roughness:2.5}}));
    g.appendChild(makeT(x,y+8,'middle',21,'700','#1a0f08',name.length>12?name.slice(0,12)+'…':name));
  }} else if(depth===1){{
    var bw=Math.max(name.length*16+24,100);
    g.appendChild(rc.rectangle(x-bw/2,y-19,bw,38,{{fill:color+'22',fillStyle:'solid',stroke:color,strokeWidth:2.2,roughness:3,bowing:1}}));
    g.appendChild(makeT(x,y+7,'middle',17,'600',color,name));
  }} else{{
    var isR=x>=0, nx=x+(isR?10:-10), anchor=isR?'start':'end';
    var rot=((node._x*17.3+depth*5.1)%5)-2.5;
    g.appendChild(makeT(nx,y+5,anchor,depth===2?15:13,depth===2?'600':'400',depth===2?color:'#7b5e4a',name,rot));
    if(depth===2){{
      g.appendChild(rc.circle(x+(isR?4:-4),y,8,{{fill:color,fillStyle:'solid',stroke:color,strokeWidth:1,roughness:1.2}}));
    }}
  }}
}});

// ── 缩放平移 ──────────────────────────────────────────
var zoom=d3.zoom().scaleExtent([0.2,6]).on('zoom',function(ev){{
  g.setAttribute('transform','translate('+ev.transform.x+','+ev.transform.y+') scale('+ev.transform.k+')');
}});
d3.select(svgEl).call(zoom);

function fitView(){{
  var bb=g.getBBox();
  if(!bb.width) return;
  var sc=Math.min((W-80)/bb.width,(H-80)/bb.height,1.5);
  var tx=W/2-(bb.x+bb.width/2)*sc;
  var ty=H/2-(bb.y+bb.height/2)*sc;
  d3.select(svgEl).call(zoom.transform,d3.zoomIdentity.translate(tx,ty).scale(sc));
}}
setTimeout(fitView,200);
window.fitView=fitView;
}})();
</script>
</body>
</html>"""

    # ── 电子杂志 → 精美多栏排版 HTML ──────────────────────────────────
    elif fmt == "magazine":
        def md_to_magazine_html(t):
            lines = t.split('\n')
            out = []
            in_blockquote = False
            for line in lines:
                stripped = line.strip()
                if not stripped:
                    if in_blockquote:
                        out.append('</blockquote>')
                        in_blockquote = False
                    out.append('')
                    continue
                if stripped.startswith('# '):
                    out.append(f'<h1 class="mag-title">{html_module.escape(stripped[2:])}</h1>')
                elif stripped.startswith('## '):
                    out.append(f'<h2 class="mag-section">{html_module.escape(stripped[3:])}</h2>')
                elif stripped.startswith('### '):
                    out.append(f'<h3 class="mag-sub">{html_module.escape(stripped[4:])}</h3>')
                elif stripped.startswith('> '):
                    if not in_blockquote:
                        out.append('<blockquote class="mag-quote">')
                        in_blockquote = True
                    out.append(f'<p>{html_module.escape(stripped[2:])}</p>')
                elif stripped.startswith('- ') or stripped.startswith('* '):
                    if in_blockquote:
                        out.append('</blockquote>')
                        in_blockquote = False
                    content = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>',
                                     html_module.escape(stripped[2:]))
                    out.append(f'<li>{content}</li>')
                else:
                    if in_blockquote:
                        out.append('</blockquote>')
                        in_blockquote = False
                    content = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>',
                                     html_module.escape(stripped))
                    out.append(f'<p>{content}</p>')
            if in_blockquote:
                out.append('</blockquote>')
            # wrap consecutive <li> in <ul>
            result = '\n'.join(out)
            result = re.sub(r'(<li>.*?</li>\n?)+', lambda m: '<ul>' + m.group(0) + '</ul>', result, flags=re.S)
            return result

        body_html = md_to_magazine_html(text)
        html_content = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>电子杂志｜{title_text[:30]}</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@400;700&display=swap');
  @page {{ margin: 1.5cm 2cm; }}
  * {{ box-sizing: border-box; }}
  body {{
    background: #f5f0e8;
    font-family: "Noto Serif SC", "PingFang SC", "Hiragino Mincho ProN", "Microsoft YaHei", serif;
    color: #1a1a1a;
    margin: 0; padding: 0;
  }}

  /* Header banner */
  .mag-header {{
    background: #1a1a1a; color: #f5f0e8;
    padding: 32px 48px 24px;
    display: flex; align-items: flex-end; justify-content: space-between;
    border-bottom: 4px solid #c9a84c;
  }}
  .mag-brand {{
    font-size: 11px; letter-spacing: 4px; text-transform: uppercase;
    color: #c9a84c; margin-bottom: 8px;
  }}
  .mag-issue {{ font-size: 12px; color: #888; }}
  .mag-date-block {{ text-align: right; }}
  .mag-date {{ font-size: 13px; color: #c9a84c; }}

  /* Content */
  .mag-content {{
    max-width: 860px; margin: 0 auto; padding: 48px 48px 80px;
  }}

  /* Title */
  .mag-title {{
    font-size: 2.4rem; font-weight: 700; line-height: 1.2;
    margin: 0 0 16px; color: #1a1a1a;
    border-left: 6px solid #c9a84c; padding-left: 16px;
  }}

  /* Quote / lead */
  .mag-quote {{
    border-left: 3px solid #c9a84c;
    background: #ede8dc; padding: 16px 20px;
    margin: 24px 0; font-style: italic;
    font-size: 1.05rem; color: #444;
    border-radius: 0 4px 4px 0;
  }}
  .mag-quote p {{ margin: 4px 0; }}

  /* Divider */
  .mag-divider {{
    border: none; border-top: 2px solid #1a1a1a;
    margin: 32px 0 24px;
  }}

  /* Section headings */
  .mag-section {{
    font-size: 1.3rem; font-weight: 700;
    margin: 36px 0 12px; color: #1a1a1a;
    display: flex; align-items: center; gap: 10px;
  }}
  .mag-section::before {{
    content: '';
    display: inline-block;
    width: 24px; height: 3px;
    background: #c9a84c;
    flex-shrink: 0;
  }}
  .mag-sub {{
    font-size: 1rem; color: #555; margin: 20px 0 8px;
    font-style: italic;
  }}

  /* Body text */
  p {{ margin: 0 0 14px; line-height: 1.9; font-size: 15px; text-indent: 2em; }}
  .mag-quote p {{ text-indent: 0; }}
  ul {{ margin: 8px 0 16px 1.5em; }}
  ul li {{ margin-bottom: 6px; line-height: 1.7; font-size: 15px; }}
  strong {{ color: #1a1a1a; font-weight: 700; }}

  /* Footer */
  .mag-footer {{
    background: #1a1a1a; color: #888;
    padding: 16px 48px; font-size: 12px;
    display: flex; justify-content: space-between;
    margin-top: 60px;
  }}

  /* Toolbar */
  .toolbar {{
    position: fixed; top: 16px; right: 16px;
    display: flex; gap: 8px; z-index: 999;
  }}
  .toolbar button {{
    background: #1a1a1a; color: #c9a84c;
    border: 1px solid #c9a84c; border-radius: 6px;
    padding: 8px 16px; font-size: 13px; cursor: pointer;
    transition: background .2s;
  }}
  .toolbar button:hover {{ background: #333; }}
  @media print {{ .toolbar {{ display: none; }} }}
</style>
</head>
<body>
<div class="toolbar">
  <button onclick="window.print()">🖨️ 打印/PDF</button>
</div>

<div class="mag-header">
  <div>
    <div class="mag-brand">播客思考伙伴 · Podcast Thinking Partner</div>
    <div style="font-size:1.1rem;font-weight:700;color:#f5f0e8;">深度专栏</div>
  </div>
  <div class="mag-date-block">
    <div class="mag-issue">Vol. 1</div>
    <div class="mag-date">{now_str}</div>
  </div>
</div>

<div class="mag-content">
  <hr class="mag-divider">
  {body_html}
</div>

<div class="mag-footer">
  <span>播客思考伙伴 &copy; {datetime.now().year}</span>
  <span>{title_text[:40]}</span>
</div>
</body>
</html>"""

    # ── 普通/其他格式 → 简洁排版 HTML ──────────────────────────────────
    else:
        def md_to_html(t):
            t = html_module.escape(t)
            t = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', t)
            t = re.sub(r'^# (.+)$', r'<h1>\1</h1>', t, flags=re.M)
            t = re.sub(r'^## (.+)$', r'<h2>\1</h2>', t, flags=re.M)
            t = re.sub(r'^### (.+)$', r'<h3>\1</h3>', t, flags=re.M)
            t = re.sub(r'\n{2,}', '</p><p>', t)
            return '<p>' + t.replace('\n', '<br>') + '</p>'

        fmt_labels = {"normal": "听后感", "notes": "速记笔记", "diagram": "逻辑图"}
        label = fmt_labels.get(fmt, "听后感")
        html_content = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>{label}｜{title_text[:30]}</title>
<style>
  @page {{ margin: 2cm; }}
  body {{ font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
          max-width: 800px; margin: 40px auto; color: #111; line-height: 1.8; font-size: 15px;
          padding: 0 20px; }}
  h1 {{ font-size: 1.6rem; color: #5046e5; border-bottom: 2px solid #5046e5; padding-bottom: 8px; }}
  h2 {{ font-size: 1.2rem; color: #374151; margin-top: 24px; }}
  h3 {{ font-size: 1rem; color: #6b7280; }}
  p {{ margin: 10px 0; }}
  .meta {{ color: #9ca3af; font-size: .85rem; margin-bottom: 24px; }}
  .print-btn {{ position: fixed; top: 16px; right: 16px; background: #5046e5; color: #fff;
                border: none; border-radius: 8px; padding: 10px 20px; font-size: .9rem;
                cursor: pointer; box-shadow: 0 2px 8px rgba(80,70,229,.4); }}
  @media print {{ .print-btn {{ display: none; }} }}
</style>
</head>
<body>
<button class="print-btn" onclick="window.print()">🖨️ 保存为 PDF</button>
<h1>{label}</h1>
<div class="meta">生成时间：{now_str} &nbsp;·&nbsp; 播客思考伙伴</div>
{md_to_html(text)}
</body>
</html>"""

    return html_content


@app.route("/api/reflection-download", methods=["POST"])
def api_reflection_download():
    """直接下载当前已保存的听后感 HTML（通过 refl_id）"""
    from flask import make_response
    data = request.json or {}
    refl_id = data.get("refl_id", "")
    # 如果有 refl_id，直接下载已保存的 HTML
    if refl_id and re.match(r'^[\w-]+$', refl_id):
        filepath = REFLECTIONS_DIR / f"{refl_id}.html"
        if filepath.exists():
            resp = make_response(filepath.read_text(encoding="utf-8"))
            resp.headers["Content-Type"] = "text/html; charset=utf-8"
            resp.headers["Content-Disposition"] = f'attachment; filename="reflection_{datetime.now().strftime("%Y%m%d_%H%M")}.html"'
            return resp
    return jsonify({"error": "未找到该听后感，请重新生成"}), 404


@app.route("/reflection/view/<refl_id>")
def reflection_view_page(refl_id):
    """直接渲染听后感 HTML，供 iframe 在线预览（无下载 header）"""
    if not re.match(r'^[\w-]+$', refl_id):
        return "Invalid ID", 400
    filepath = REFLECTIONS_DIR / f"{refl_id}.html"
    if not filepath.exists():
        return "Not found", 404
    return filepath.read_text(encoding="utf-8"), 200, {"Content-Type": "text/html; charset=utf-8"}


@app.route("/api/reflection/list", methods=["POST"])
def api_reflection_list():
    """返回当前 session 的所有已保存听后感列表"""
    data = request.json or {}
    session_id = data.get("session_id", "")
    session = get_session(session_id)
    if not session:
        return jsonify({"reflections": []})
    return jsonify({"reflections": session.get("reflections", [])})


# ── Memory / Conversations ────────────────────────────────────────────

@app.route("/api/conversations/save", methods=["POST"])
def conv_save():
    data = request.json or {}
    session_id = data.get("session_id", "")
    session = get_session(session_id)
    if not session:
        return jsonify({"error": "会话无效"}), 400

    preprocess = session.get("preprocess_result", "")

    # ── 复用已有 conv_id，避免每次保存生成新记录 ────────────────────────
    conv_id = session.get("conv_id")
    is_new = conv_id is None
    if is_new:
        now = datetime.now()
        conv_id = f"{now.strftime('%Y%m%d_%H%M%S')}_{session_id[:6]}"
        session["conv_id"] = conv_id
        persist_session(session_id)

    # 仅新建时才调用 AI 生成标题（更新时沿用旧标题）
    existing_file = CONVERSATIONS_DIR / f"{conv_id}.json"
    if is_new or not existing_file.exists():
        title, category = "播客对话", "未分类"
        if preprocess:
            prompt = (
                '根据播客内容，JSON格式返回（只返回JSON）：'
                '{"title":"简短标题(10字内)","category":"分类(AI技术/投资创业/产品设计/商业分析/科技趋势/人文社科/其他之一)"}\n\n'
                + preprocess[:500]
            )
            try:
                resp = client.chat.completions.create(
                    model="deepseek-chat",
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.3,
                )
                m = re.search(r'\{.*?\}', resp.choices[0].message.content, re.DOTALL)
                if m:
                    meta = json.loads(m.group())
                    title = meta.get("title", title)[:20]
                    category = meta.get("category", category)[:10]
            except Exception:
                pass
        created_at = datetime.now().isoformat()
    else:
        # 更新：沿用原来的标题和创建时间
        try:
            old = json.loads(existing_file.read_text(encoding="utf-8"))
            title = old.get("title", "播客对话")
            category = old.get("category", "未分类")
            created_at = old.get("created_at", datetime.now().isoformat())
        except Exception:
            title, category, created_at = "播客对话", "未分类", datetime.now().isoformat()

    conv_data = {
        "conv_id": conv_id,
        "title": title,
        "category": category,
        "created_at": created_at,
        "updated_at": datetime.now().isoformat(),
        "preprocess_result": preprocess,
        "transcript_preview": session.get("transcript", "")[:300],
        "messages": session["messages"],
        "injected_context": session.get("injected_context", []),
        "reflections": session.get("reflections", []),
        "message_count": len([m for m in session["messages"] if m["role"] in ("user", "assistant")]),
    }
    existing_file.write_text(json.dumps(conv_data, ensure_ascii=False, indent=2), encoding="utf-8")
    return jsonify({"ok": True, "conv_id": conv_id, "title": title, "category": category, "is_new": is_new})


@app.route("/api/conversations/delete", methods=["POST"])
def conv_delete():
    data = request.json or {}
    conv_id = data.get("conv_id", "")
    if not conv_id or "/" in conv_id or ".." in conv_id:
        return jsonify({"error": "非法 ID"}), 400
    filepath = CONVERSATIONS_DIR / f"{conv_id}.json"
    if filepath.exists():
        filepath.unlink()
    return jsonify({"ok": True})


@app.route("/api/conversations/list", methods=["GET"])
def conv_list():
    convs = []
    for f in sorted(CONVERSATIONS_DIR.glob("*.json"), reverse=True):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            convs.append({
                "conv_id": d.get("conv_id", f.stem),
                "title": d.get("title", f.stem),
                "category": d.get("category", "未分类"),
                "created_at": d.get("created_at", "")[:16].replace("T", " "),
                "message_count": d.get("message_count", 0),
            })
        except Exception:
            pass
    return jsonify({"conversations": convs})


@app.route("/api/conversations/load", methods=["POST"])
def conv_load():
    data = request.json or {}
    conv_id = data.get("conv_id", "")
    filepath = CONVERSATIONS_DIR / f"{conv_id}.json"
    if not filepath.exists():
        return jsonify({"error": "对话不存在"}), 404

    d = json.loads(filepath.read_text(encoding="utf-8"))
    session_id = uuid.uuid4().hex
    sessions[session_id] = {
        "messages": d["messages"],
        "transcript": d.get("transcript_preview", ""),
        "preprocess_result": d.get("preprocess_result", ""),
        "injected_context": d.get("injected_context", []),
    }
    persist_session(session_id)
    return jsonify({
        "session_id": session_id,
        "title": d.get("title", ""),
        "category": d.get("category", ""),
        "preprocess_result": d.get("preprocess_result", ""),
        "injected_context": d.get("injected_context", []),
        "messages": [m for m in d["messages"] if m["role"] in ("user", "assistant")],
    })


if __name__ == "__main__":
    # use_reloader=False: 防止文件变更触发服务器自动重启，导致内存 session 丢失
    app.run(debug=True, host="0.0.0.0", port=8080, use_reloader=False)
