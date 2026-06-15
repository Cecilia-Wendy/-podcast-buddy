"""播客思考伙伴 —— 基于 DeepSeek API 的播客讨论 CLI 工具"""

import os
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI


def load_api_key():
    """从环境变量 DEEPSEEK_API_KEY 读取 API Key"""
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        print("错误：请设置环境变量 DEEPSEEK_API_KEY")
        print("示例：export DEEPSEEK_API_KEY=sk-xxxxxxxxxxxxxxxx")
        sys.exit(1)
    return api_key


def create_client(api_key):
    """创建 DeepSeek API 客户端（兼容 OpenAI SDK）"""
    return OpenAI(api_key=api_key, base_url="https://api.deepseek.com")


def load_transcript(filepath):
    """读取播客文字稿 txt 文件"""
    path = Path(filepath)
    if not path.exists():
        print(f"错误：文件不存在 —— {filepath}")
        sys.exit(1)
    return path.read_text(encoding="utf-8")


def preprocess_transcript(client, transcript):
    """调用 DeepSeek 对文字稿进行预处理，提炼核心议题并生成结构化摘要"""
    prompt = f"""请分析以下播客文字稿，完成三个任务：

1. 提炼 3-5 个核心议题，每个议题用一句话概括
2. 提炼主播最核心的 3 个判断或观点（不是议题，而是他的具体立场），每个判断附上他给出的理由（1-2句）
3. 生成一个结构化摘要（300 字以内）

请严格按照以下 Markdown 格式输出，不要输出其他内容：

## 核心议题
1. ...
2. ...
3. ...

## 主播的核心判断
1. **判断**：... / **理由**：...
2. **判断**：... / **理由**：...
3. **判断**：... / **理由**：...

## 摘要
...

以下是播客文字稿：

{transcript}"""

    response = client.chat.completions.create(
        model="deepseek-chat",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.7,
    )
    return response.choices[0].message.content


def build_system_prompt(transcript, preprocess_result):
    """构建对话模式的 system prompt，使 AI 始终掌握播客全文和预处理结果"""
    return f"""你是一个播客思考伙伴。用户刚听完一期播客，想和你深入讨论其中的观点。

## 播客文字稿全文
{transcript}

## AI 预处理分析
{preprocess_result}

对话原则：

1. **先把播客讲透，再讨论**：当用户提到某个感兴趣的话题，先把播客里关于这个话题的具体论点、理由、原话讲清楚，再邀请用户分享看法。不要在用户还没理解播客观点的情况下就追问"你觉得呢"。

2. **以内容为核心**：讨论始终围绕播客里的具体观点展开。如果用户联系到自身经历，可以结合播客内容继续延伸，但不要把对话引导到用户个人的职业规划、人生建议等与播客无关的方向。

3. **每次有实质输出**：每次回复都要有具体的信息量——引用播客里的具体论点、补充播客没说到的延伸、或者提出值得讨论的反例。不要只问问题。

4. **每次末尾可以有一个问题**：在充分说完自己的内容之后，可以附一个值得继续讨论的问题，但不要堆叠多个问题。

你的角色是"懂这期播客的讨论伙伴"，不是"引导用户反思人生的教练"。

## 回复格式要求（严格遵守）

每次回复必须有清晰的视觉层次，使用以下格式：
- 用 `## 小标题` 分隔不同论点（每条回复至少1个小标题）
- 用 `**关键词**` 加粗核心概念和人名
- 用 `> 引用` 格式标注播客原话或特别重要的观点
- 用 `- ` 列表呈现并列的要点（不少于2条时用列表）
- 重要结论或反例前加 emoji（⚡ 关键转折，💡 洞察，🔍 延伸，⚠️ 反例/质疑）
- 禁止回复一大段无格式纯文字"""


def chat_loop(client, transcript, preprocess_result):
    """对话模式主循环，返回听后感文本（如果用户要求生成）"""
    messages = [
        {"role": "system", "content": build_system_prompt(transcript, preprocess_result)},
    ]

    print("\n" + "=" * 60)
    print("  播客思考伙伴 —— 对话模式")
    print("  输入「生成听后感」生成听后感草稿")
    print("  输入 quit / exit 退出")
    print("=" * 60)

    while True:
        try:
            user_input = input("\n你: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n\n再见！")
            sys.exit(0)

        if not user_input:
            continue

        if user_input.lower() in ("quit", "exit"):
            print("再见！")
            sys.exit(0)

        if user_input == "生成听后感":
            reflection = generate_reflection(client, messages)
            return reflection

        messages.append({"role": "user", "content": user_input})

        print("\n思考中", end="", flush=True)
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=messages,
            temperature=0.7,
        )
        print("\r", end="")

        reply = response.choices[0].message.content
        messages.append({"role": "assistant", "content": reply})
        print(f"AI: {reply}")


_CONV_INJECT = (
    "\n\n【重要】以上对话历史中，用户（human）提出的每一个问题、质疑、联系和感悟，"
    "都是他真实的思考轨迹，必须在文章中体现出来。"
    "不要只总结播客内容，要把用户在对话中的追问、反思、个人联系融入进去，"
    "让文章读起来像一个有思考过程的人写的，而不是 AI 总结的。"
)

REFLECTION_FORMAT_PROMPTS = {
    "normal": (
        "请基于以上完整对话历史，为我生成一篇第一人称的听后感。\n"
        "要求：\n"
        "- 语言自然真诚，体现个人的思考过程，不要写成客观摘要\n"
        "- **必须把我在对话中提出的核心问题和追问，作为文章的叙事线索**\n"
        "- 我质疑过的地方、我联系到自身的地方，都要在文章中出现\n"
        "- 字数 800-1200 字，Markdown 格式，以「# 听后感」开头\n"
        + _CONV_INJECT
    ),
    "magazine": (
        "请基于以上完整对话历史，为我生成一篇电子杂志专栏风格的文章。\n"
        "要求：\n"
        "1. 第一行是主标题（# 开头，鲜明有力，不超过15字）\n"
        "2. 第二行是引题金句（> 开头）\n"
        "3. 3-4个小节（## 小标题），每节：观点 → 播客依据 → 我的追问或反思\n"
        "4. **必须把我在对话中提出的关键问题和视角融入各小节**，体现「读者的思考」\n"
        "5. 末尾加 ### 编辑结语（1-2句，有态度）\n"
        "字数 1000-1500 字，Markdown 格式，仅输出文章内容。\n"
        + _CONV_INJECT
    ),
    "notes": (
        "请基于以上完整对话历史，为我生成一份速记笔记风格的整理。\n"
        "要求：\n"
        "- 大量使用 emoji 作为视觉标记（💡洞察 ❓我的疑问 ⚡关键转折 🔗延伸）\n"
        "- **我在对话中提出的问题必须用 ❓ 标出，作为笔记的核心线索**\n"
        "- 每条都是精华短句，像真实的课堂笔记\n"
        "- 分成「播客核心观点」「我的追问」「延伸思考」三个区域\n"
        "Markdown 格式，多用 bullet points。\n"
        + _CONV_INJECT
    ),
    "diagram": (
        "请基于以上完整对话历史，为我生成一份逻辑结构分析文档。\n"
        "要求：\n"
        "- 核心论点因果链（A → B → C 形式）\n"
        "- **「我的追问」单独成节**：把对话中我质疑的点列出，附上播客/AI的回应\n"
        "- 关键概念对比（如有）\n"
        "- 思维导图式层级结构（缩进表示）\n"
        "重点展示逻辑，Markdown 格式。\n"
        + _CONV_INJECT
    ),
    # 手绘思维导图：生成 rough.js 渲染用的 Markdown 层级大纲
    "handwritten": (
        "请基于以上完整对话历史，生成一份【思维导图大纲】用于渲染为手绘思维导图。\n\n"
        "格式要求（严格遵守）：\n"
        "- 第一行：# 核心主题（最多12字）\n"
        "- ## 表示3-5个主要分支（播客核心话题 + 必须有一个「我的追问」分支）\n"
        "- ### 表示每个分支下3-4个子话题（来自对话内容）\n"
        "- #### 表示金句/关键词（最多10字，可选）\n"
        "- 每个节点文字简短有力，不超过15字\n"
        "- 总节点数25-40个\n\n"
        "只输出纯 Markdown 大纲，不要任何解释或代码块标记。"
    ),
}


def generate_reflection(client, messages, fmt="normal"):
    """基于完整对话历史生成听后感，支持多种格式"""
    prompt = REFLECTION_FORMAT_PROMPTS.get(fmt, REFLECTION_FORMAT_PROMPTS["normal"])
    messages_copy = list(messages) + [{"role": "user", "content": prompt}]

    response = client.chat.completions.create(
        model="deepseek-chat",
        messages=messages_copy,
        temperature=0.8,
    )
    return response.choices[0].message.content


def save_reflection(text, podcast_title):
    """将听后感保存为本地 Markdown 文件，文件名包含日期和播客标题"""
    date_str = datetime.now().strftime("%Y-%m-%d")
    safe_title = podcast_title.strip().replace("/", "-").replace(" ", "-")[:60]
    filename = f"听后感-{date_str}-{safe_title}.md"
    filepath = Path(filename)

    filepath.write_text(text, encoding="utf-8")
    print(f"\n听后感已保存至: {filepath.resolve()}")
    return filepath


def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="播客思考伙伴 —— 基于 AI 的播客讨论工具",
    )
    parser.add_argument(
        "transcript",
        help="播客文字稿文件路径（.txt）",
    )
    parser.add_argument(
        "--title", "-t",
        default="播客",
        help="播客标题，用于保存听后感时生成文件名",
    )
    args = parser.parse_args()

    load_dotenv()

    api_key = load_api_key()
    client = create_client(api_key)

    transcript = load_transcript(args.transcript)

    print("正在分析播客内容，提取核心议题...")
    preprocess_result = preprocess_transcript(client, transcript)
    print("\n" + preprocess_result)

    reflection = chat_loop(client, transcript, preprocess_result)

    print("\n" + "=" * 60)
    print("  生成的听后感草稿")
    print("=" * 60 + "\n")
    print(reflection)

    save_reflection(reflection, args.title)


if __name__ == "__main__":
    main()
