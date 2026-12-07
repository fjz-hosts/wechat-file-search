"""上下文预算与自动压缩。

思路和 Trae / DeepSeek Harness 一致：
1. 先按模型能力算出「这次能给多少 token」——长上下文模型可以吃满 1M，
   小模型就按它自己的窗口来，不硬塞；
2. 用户可以在设置里手动打开 / 关闭「1M 长上下文」：开了按模型上限，
   关了按 128K（本地模型 32K）走，省钱也更快；
3. 真超出预算时不是粗暴丢消息，而是两级压缩：
   - 先把较早的工具结果换成结构化摘要（保留 ok / 数量 / 文件 id）；
   - 再把更早的对话交给模型写成「交接摘要」，固定小节保留目标、约束、
     已确认事实、已完成操作、待办、关键文件；模型不可用时退回规则摘要。
4. 压缩后保留最近几轮原文，摘要作为一条 system 消息接在系统提示后面，
   所以 AI 仍然「记得」前面发生过什么，只是不再占用原始 token。
"""
from __future__ import annotations

import json
import re
from typing import Callable

BIG_CONTEXT_TOKENS = 1_000_000
SOFT_CONTEXT_TOKENS = 128_000
LOCAL_SOFT_TOKENS = 32_768

# 关键字按顺序匹配，越具体越靠前
MODEL_TABLE: list[tuple[str, int, bool, str]] = [
    ("qwen-long", 10_000_000, True, "Qwen-Long"),
    ("qwen3", 1_000_000, True, "Qwen3"),
    ("deepseek", 1_000_000, True, "DeepSeek"),
    ("gemini", 1_000_000, True, "Gemini"),
    ("gpt-4.1", 1_000_000, True, "GPT-4.1"),
    ("gpt-5", 400_000, False, "GPT-5"),
    ("claude", 200_000, False, "Claude"),
    ("kimi", 262_144, False, "Kimi"),
    ("moonshot", 262_144, False, "Moonshot"),
    ("gpt-4o", 128_000, False, "GPT-4o"),
    ("gpt-4", 128_000, False, "GPT-4"),
    ("qwen", 131_072, False, "Qwen"),
    ("glm", 128_000, False, "GLM"),
    ("llama", 131_072, False, "Llama"),
    ("mistral", 128_000, False, "Mistral"),
    ("yi-", 200_000, False, "Yi"),
]

LOCAL_HINTS = ("127.0.0.1", "localhost", "0.0.0.0", "192.168.", "10.", "::1")

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_FILE_REF = re.compile(r"\[\[file:(\d+)\]\]")

# 压缩触发线：到预算的这个比例就开始压，留出头部队列与工具结果的空间
TRIGGER_RATIO = 0.85
# 压缩后至少保留最近几轮原文（一轮按 user+assistant 两条算）
KEEP_TURNS = 4
# 单条工具结果压缩阈值
TOOL_DIGEST_CHARS = 800

SUMMARY_HEADER = "【早前对话摘要（原始消息已压缩，按此继续，不要向用户复述本摘要）】"
SUMMARY_PROMPT = """你是对话压缩器。把下面的早期对话压缩成一份「交接摘要」，供同一个助手在后续对话里继续使用。

必须原样保留（不许概括掉、不许编造）：
- 用户真正想做的事，以及明确说过的限制、偏好、否定过的做法；
- 已经确认过的数字、时间范围、平台（微信 / QQ）、会话名；
- 出现过的文件 id（写成 [[file:12]]）和文件名；
- 已经执行过的操作与结果（搜索到什么、清理了什么、导出了什么）；
- 还没完成、用户等着答复的事项；
- 用户纠正过助手的地方。

信息不足就写「未提及」。输出 Markdown，只用下面这些小标题，不要额外解释：
## 用户目标
## 硬性要求与偏好
## 已确认的事实
## 已完成的操作
## 待办与未决
## 关键文件

早期对话如下：
---
{transcript}
---
"""


def _is_local(base_url: str) -> bool:
    text = (base_url or "").lower()
    return any(hint in text for hint in LOCAL_HINTS)


def model_profile(model: str, base_url: str = "") -> dict:
    """按模型名 / 地址判断窗口大小。未知模型按 128K 保守处理。"""
    name = (model or "").strip().lower()
    profile = {"label": "通用模型", "max_tokens": SOFT_CONTEXT_TOKENS, "supports_1m": False, "known": False}
    for key, limit, big, label in MODEL_TABLE:
        if key in name:
            profile = {"label": label, "max_tokens": limit, "supports_1m": big, "known": True}
            break
    if _is_local(base_url):
        # 本机服务的显存 / 上下文由用户自己配，别按云端的 1M 去塞
        profile = {
            "label": f"{profile['label']}（本地）",
            "max_tokens": min(profile["max_tokens"], LOCAL_SOFT_TOKENS * 4),
            "supports_1m": False,
            "known": True,
        }
    return profile


def resolve_budget(model: str, base_url: str = "", prefer_big: bool = False) -> dict:
    """算出本次对话的 token 预算。

    prefer_big=True（用户打开「1M 长上下文」）：
      - 模型支持 → 按 1M（或模型更大的上限）；
      - 模型不支持 → 按模型自己的上限，并标 capped=True，界面要提示。
    prefer_big=False：按 128K / 本地 32K 的软上限，不超过模型上限。
    """
    profile = model_profile(model, base_url)
    max_tokens = int(profile["max_tokens"])
    capped = False
    if prefer_big:
        if profile["supports_1m"]:
            tokens = min(BIG_CONTEXT_TOKENS, max_tokens) if max_tokens else BIG_CONTEXT_TOKENS
        else:
            tokens = max_tokens
            capped = True
    else:
        tokens = min(max_tokens, LOCAL_SOFT_TOKENS if _is_local(base_url) else SOFT_CONTEXT_TOKENS)
    return {
        "model": model,
        "label": profile["label"],
        "tokens": int(tokens),
        "max_tokens": max_tokens,
        "supports_1m": bool(profile["supports_1m"]),
        "known": bool(profile["known"]),
        "prefer_big": bool(prefer_big),
        "capped": capped,
    }


# ---------------------------------------------------------------- token 估算


def estimate_tokens(text: str) -> int:
    """粗估 token：中日韩字符按 1 字 1 token，其余按 3 字符 1 token（偏保守）。"""
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    rest = max(0, len(text) - cjk)
    return int(cjk + rest / 3) + 1


def estimate_messages(messages: list[dict]) -> int:
    total = 0
    for message in messages:
        total += 6  # 角色、分隔符等固定开销
        content = message.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        elif isinstance(content, list):
            total += estimate_tokens(json.dumps(content, ensure_ascii=False))
        for call in message.get("tool_calls") or []:
            total += estimate_tokens(str((call.get("function") or {}).get("arguments") or ""))
            total += estimate_tokens(str((call.get("function") or {}).get("name") or ""))
    return total


# ---------------------------------------------------------------- 一级压缩


def _tool_name_map(messages: list[dict]) -> dict[str, str]:
    names = {}
    for message in messages:
        for call in message.get("tool_calls") or []:
            call_id = str(call.get("id") or "")
            name = str((call.get("function") or {}).get("name") or "")
            if call_id and name:
                names[call_id] = name
    return names


def _tool_digest(content: str, name: str = "") -> str:
    """把工具返回的 JSON 压成「做了什么 / 结果如何 / 命中哪些文件」。"""
    text = content or ""
    try:
        data = json.loads(text)
    except Exception:
        ids = re.findall(r'"id"\s*:\s*(\d+)', text)[:10]
        brief = "、".join(f"[[file:{file_id}]]" for file_id in ids) if ids else text[:TOOL_DIGEST_CHARS]
        return f"工具 {name or '结果'}：{brief}…（原文已压缩）"
    if not isinstance(data, dict):
        return f"工具 {name or '结果'}：{text[:TOOL_DIGEST_CHARS]}…（原文已压缩）"
    parts = [f"工具 {name or '结果'}：{'成功' if data.get('ok', True) is not False else '失败'}"]
    if data.get("message"):
        parts.append(f"说明={str(data['message'])[:200]}")
    if data.get("total") is not None:
        parts.append(f"命中={data.get('total')}")
    items = data.get("items") or data.get("files") or []
    if isinstance(items, list) and items:
        brief = []
        for item in items[:8]:
            if not isinstance(item, dict):
                continue
            file_id = item.get("id")
            name_text = item.get("display_name") or item.get("name") or ""
            if file_id:
                brief.append(f"[[file:{file_id}]] {name_text}".strip())
            elif name_text:
                brief.append(str(name_text))
        if brief:
            parts.append("文件=" + "；".join(brief))
        if len(items) > 8:
            parts.append(f"（另有 {len(items) - 8} 条未列出）")
    for key in ("summary_text", "target", "copied", "deleted", "freed", "restored"):
        if data.get(key) not in (None, "", [], {}):
            parts.append(f"{key}={str(data[key])[:160]}")
    return "；".join(parts) + "（原文已压缩）"


def shrink_tool_results(messages: list[dict], keep_last: int = 2) -> int:
    """把较早的大块工具结果换成摘要，最近 keep_last 个保持原文。"""
    indexes = [index for index, message in enumerate(messages) if message.get("role") == "tool"]
    targets = indexes if keep_last <= 0 else indexes[:-keep_last]
    if not targets:
        return 0
    names = _tool_name_map(messages)
    changed = 0
    for index in targets:
        message = messages[index]
        content = str(message.get("content") or "")
        if len(content) <= TOOL_DIGEST_CHARS:
            continue
        name = names.get(str(message.get("tool_call_id") or ""), "")
        message["content"] = _tool_digest(content, name)
        changed += 1
    return changed


# ---------------------------------------------------------------- 二级压缩


def _transcript(messages: list[dict], per_message: int = 3000, limit_chars: int = 60_000) -> str:
    lines = []
    used = 0
    for message in messages:
        role = str(message.get("role") or "")
        if role == "system":
            continue
        label = {"user": "用户", "assistant": "助手", "tool": "工具结果"}.get(role, role)
        content = str(message.get("content") or "")
        calls = message.get("tool_calls") or []
        if calls:
            names = "、".join(str((c.get("function") or {}).get("name") or "") for c in calls)
            content = (content + f"（调用工具：{names}）").strip()
        content = content[:per_message]
        line = f"{label}：{content}"
        if used + len(line) > limit_chars:
            lines.append("……（更早的内容因长度省略）")
            break
        lines.append(line)
        used += len(line)
    return "\n\n".join(lines)


def rule_summary(messages: list[dict]) -> str:
    """模型不可用时的兜底摘要：按固定小节抽取，不丢文件 id。"""
    users = []
    assistant_notes = []
    for message in messages:
        content = str(message.get("content") or "").strip()
        if not content:
            continue
        if message.get("role") == "user":
            users.append(content)
        elif message.get("role") == "assistant":
            assistant_notes.append(content)
    joined = "\n".join(users + assistant_notes)
    ids = sorted({int(x) for x in _FILE_REF.findall(joined)})

    def clip(text: str, size: int = 240) -> str:
        text = re.sub(r"\s+", " ", text).strip()
        return text if len(text) <= size else text[:size] + "…"

    picked = users[:3] + ([users[-1]] if len(users) > 3 else [])
    goals = "\n".join(f"- {clip(item)}" for item in picked if item) or "- 未提及"
    done = "\n".join(f"- {clip(item, 160)}" for item in assistant_notes[-3:]) or "- 未提及"
    files = "、".join(f"[[file:{file_id}]]" for file_id in ids) or "未提及"
    return (
        "（模型摘要不可用，以下为规则摘要）\n"
        f"## 用户目标\n{goals}\n\n"
        "## 硬性要求与偏好\n- 见上方用户原话；未提及\n\n"
        "## 已确认的事实\n- 未提及\n\n"
        f"## 已完成的操作\n{done}\n\n"
        "## 待办与未决\n- 未提及\n\n"
        f"## 关键文件\n{files}"
    )


def _tail_start(messages: list[dict], keep_turns: int) -> int:
    """从后往前数 keep_turns 个 user 轮次，返回保留下来的起点。"""
    seen = 0
    for index in range(len(messages) - 1, 0, -1):
        if messages[index].get("role") == "user":
            seen += 1
            if seen >= keep_turns:
                return index
    return 1 if len(messages) > 1 else len(messages)


def _sanitize_tool_pairs(messages: list[dict]) -> list[dict]:
    """压缩可能丢掉某条工具结果，留下孤立的 tool_calls / tool 消息会让接口报错，这里清掉。"""
    declared: set[str] = set()
    result_ids = {str(m.get("tool_call_id") or "") for m in messages if m.get("role") == "tool"}
    out: list[dict] = []
    for message in messages:
        role = message.get("role")
        if role == "tool":
            if str(message.get("tool_call_id") or "") not in declared:
                continue
        if role == "assistant" and message.get("tool_calls"):
            keep = [call for call in message["tool_calls"] if str(call.get("id") or "") in result_ids]
            if not keep:
                if not str(message.get("content") or "").strip():
                    continue
                message = {key: value for key, value in message.items() if key != "tool_calls"}
            else:
                message = {**message, "tool_calls": keep}
        declared |= {str(call.get("id") or "") for call in (message.get("tool_calls") or [])}
        out.append(message)
    return out


def compact(
    messages: list[dict],
    budget_tokens: int,
    summarize: Callable[[str], str] | None = None,
    keep_turns: int = KEEP_TURNS,
) -> dict | None:
    """超预算就压缩。返回 None 表示不用压；否则返回新的消息列表与摘要。"""
    if not messages or budget_tokens <= 0:
        return None
    before = estimate_messages(messages)
    trigger = int(budget_tokens * TRIGGER_RATIO)
    if before <= trigger:
        return None

    working = [dict(message) for message in messages]
    digest_changed = shrink_tool_results(working)
    if estimate_messages(working) <= trigger and digest_changed:
        return {
            "messages": working,
            "summary": "",
            "dropped": 0,
            "keep": 0,
            "tool_digests": digest_changed,
            "before": before,
            "after": estimate_messages(working),
        }

    start = _tail_start(working, keep_turns)
    head = [message for message in working[1:start] if message.get("role") in ("user", "assistant", "tool", "system")]
    tail = working[start:]
    if len(head) < 2:
        return None

    # 已经压过一次：把旧摘要一起带进新的摘要输入，做「摘要的摘要」
    old_summary = ""
    if head and head[0].get("role") == "system" and SUMMARY_HEADER in str(head[0].get("content") or ""):
        old_summary = str(head[0].get("content") or "")
        head = head[1:]

    transcript = _transcript(head, limit_chars=max(8000, min(60_000, budget_tokens * 2)))
    if old_summary:
        transcript = f"{old_summary}\n\n【之后的新对话】\n{transcript}"
    summary = ""
    if summarize and transcript.strip():
        try:
            summary = (summarize(SUMMARY_PROMPT.format(transcript=transcript)) or "").strip()
        except Exception:
            summary = ""
    if not summary:
        summary = rule_summary(head)

    packed = [working[0], {"role": "system", "content": f"{SUMMARY_HEADER}\n{summary}"}] + tail
    after = estimate_messages(packed)
    # 尾段本身也可能很占地方：把它里面的旧工具结果再压一轮，超长正文按预算截短，
    # 保证压缩后真的落到预算以内（截断只影响较早的尾巴，当前问题永远完整保留）。
    rounds = 0
    while after > budget_tokens and rounds < 3:
        rounds += 1
        shrink_tool_results(packed, keep_last=1)
        for message in tail:
            content = str(message.get("content") or "")
            limit = 4000 if message.get("role") == "assistant" else 2000
            if len(content) > limit:
                message["content"] = content[:limit] + "…（较早内容已压缩）"
        after = estimate_messages(packed)
    # 预算特别小时，尾段仍可能放不下：从最早处继续丢，用一行速记补进摘要，保证不丢线索
    extra: list[str] = []
    while after > budget_tokens and len(packed) > 3:
        first = packed.pop(2)
        role = first.get("role")
        if role in ("user", "assistant"):
            snippet = re.sub(r"\s+", " ", str(first.get("content") or "")).strip()
            if snippet:
                extra.append(f"- {'用户' if role == 'user' else '助手'}：{snippet[:200]}")
        note = f"{SUMMARY_HEADER}\n{summary}"
        if extra:
            note += "\n\n【压缩时未能保留原文的最近内容】\n" + "\n".join(extra[-8:])
        packed[1]["content"] = note
        after = estimate_messages(packed)
    packed = _sanitize_tool_pairs(packed)
    after = estimate_messages(packed)
    keep_ua = sum(1 for message in packed[2:] if message.get("role") in ("user", "assistant"))
    return {
        "messages": packed,
        "summary": summary,
        "dropped": len(head),
        "keep": len(packed) - 2,
        "keep_ua": keep_ua,
        "tool_digests": digest_changed,
        "before": before,
        "after": after,
    }
