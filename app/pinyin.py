"""拼音 / 首字母索引。

把中文文件名和短正文转成拼音 token，写进独立的 `py_fts` 表，检索时
输入 `hetong`、`zhangsan`、`xsfa` 也能命中。

- 依赖可选：装了 pypinyin 才生效，没装时 `available()` 返回 False，
  调用方直接跳过，其它功能不受影响。
- 只处理汉字，英文 / 数字不重复进拼音表（FTS 里已经有了）。
- token 形态（都以空格分隔，FTS5 ascii 分词）：
    逐字全拼      zhang san de he tong
    逐字首字母    z s d h t
    双字连拼      zhangsan sande dehe hetong
    双字首字母    zs sd dh ht
    整段连拼      zhangsandehetong
    整段首字母    zsdht
  双字连拼是为了支持「词中间」的查询：搜 hetong 能命中「张三的合同」。
"""
from __future__ import annotations

import re
from functools import lru_cache

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_CJK_CHAR = re.compile(r"^[\u4e00-\u9fff]$")

# 正文拼音只做前 1200 字：文件名是检索主力，正文拼音收益低、开销大
BODY_LIMIT = 1200

try:  # pragma: no cover - 依赖是否安装由运行环境决定
    from pypinyin import Style, lazy_pinyin, pinyin as _pinyin

    _AVAILABLE = True
except Exception:  # pragma: no cover
    _AVAILABLE = False


def available() -> bool:
    return _AVAILABLE


@lru_cache(maxsize=8192)
def _char_readings(char: str) -> tuple[str, ...]:
    """一个汉字的所有读音（多音字全部保留，检索时任一读音都能命中）。"""
    try:
        groups = _pinyin(char, style=Style.NORMAL, heteronym=True, errors="ignore")
    except Exception:
        return ()
    out: list[str] = []
    for group in groups or []:
        for item in group or []:
            item = re.sub(r"[^a-z]", "", str(item).lower())
            if item and item not in out:
                out.append(item)
    return tuple(out)


def _initials(syllables: list[str]) -> str:
    return "".join(s[0] for s in syllables if s)


def _segment_tokens(run: str) -> list[str]:
    """一个连续中文段 → 拼音 token 列表。"""
    # 上下文读音（词组正确，如「重庆」→ chongqing）；失败时退回逐字首选
    try:
        syllables = [re.sub(r"[^a-z]", "", s.lower()) for s in lazy_pinyin(run)]
    except Exception:
        syllables = []
    if len(syllables) != len(run) or not all(syllables):
        syllables = [( _char_readings(ch) or ("",))[0] for ch in run]

    tokens: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        if value and value not in seen:
            seen.add(value)
            tokens.append(value)

    # 逐字：所有读音（单字母首字母不进表，只会制造噪音）
    for char in run:
        for reading in _char_readings(char):
            add(reading)

    # 双字连拼 / 首字母（支持词中间命中）
    for index in range(len(run) - 1):
        left, right = syllables[index], syllables[index + 1]
        if left and right:
            add(left + right)
            add(left[0] + right[0])

    # 整段连拼 / 首字母
    if len(run) > 2:
        packed = "".join(syllables)
        if packed:
            add(packed)
            add(_initials(syllables))
    return tokens


def tokens(text: str) -> str:
    """中文 → 拼音 token 串；没有 pypinyin 时返回空串。"""
    if not _AVAILABLE or not text:
        return ""
    text = str(text)[:BODY_LIMIT]
    out: list[str] = []
    seen: set[str] = set()
    for run in _CJK_RUN.findall(text):
        for token in _segment_tokens(run):
            if token not in seen:
                seen.add(token)
                out.append(token)
    return " ".join(out)


def expr(query: str) -> str:
    """把拼音检索词变成 FTS5 表达式：每个 ASCII 词做前缀匹配。

    `zhang san` → `"zhang"* AND "san"*`；纯符号/空串返回空。
    """
    words = re.findall(r"[A-Za-z]{2,}", query or "")
    if not words:
        return ""
    return " AND ".join(f'"{word.lower()}"*' for word in dict.fromkeys(words))


_SYLLABLES: set[str] | None = None


def _syllables() -> set[str]:
    """所有合法拼音音节（无声调），用来把连写拼音切回音节。"""
    global _SYLLABLES
    if _SYLLABLES is not None:
        return _SYLLABLES
    out: set[str] = set()
    try:
        import unicodedata

        from pypinyin.pinyin_dict import pinyin_dict

        for value in pinyin_dict.values():
            for item in re.split(r"[,，]", str(value)):
                plain = unicodedata.normalize("NFD", item)
                plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
                plain = re.sub(r"[^a-z]", "", plain.lower())
                if plain:
                    out.add(plain)
    except Exception:
        out = set()
    _SYLLABLES = out
    return out


def _split(word: str) -> list[str]:
    """最长匹配把连写拼音切成音节；切不干净返回空。"""
    table = _syllables()
    if not table or len(word) < 2:
        return []
    parts: list[str] = []
    index = 0
    while index < len(word):
        for size in range(min(6, len(word) - index), 0, -1):
            piece = word[index : index + size]
            if piece in table:
                parts.append(piece)
                index += size
                break
        else:
            return []
    return parts


def fallback_expr(query: str) -> str:
    """整词没命中时用：`yusuanbiao` → `"yu" AND "suan" AND "biao"`。

    只用精确音节（不加 *），避免把「语文预算表」之类扩散得太开；
    每个词都要能完整切分才启用。
    """
    words = re.findall(r"[A-Za-z]{6,}", query or "")
    clauses: list[str] = []
    for word in dict.fromkeys(words):
        parts = _split(word.lower())
        if len(parts) < 2:
            return ""
        clauses.append("(" + " AND ".join(f'"{part}"' for part in parts) + ")")
    return " AND ".join(clauses)

