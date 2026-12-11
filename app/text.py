"""正文抽取与中文分词（单字 + 二元组）。

只依赖标准库；PDF 需要 pymupdf，缺失时自动跳过 PDF 正文。
所有抽取都设上限，避免 400MB+ 的课件把内存吃满。
"""
from __future__ import annotations

import html
import re
import zipfile
from pathlib import Path

MAX_EXTRACT_BYTES = 40 * 1024 * 1024      # 超过 40MB 的文档不抽正文
MAX_ANY_BYTES = 200 * 1024 * 1024          # 超过 200MB 的任意文件只留元数据
MAX_INDEX_CHARS = 120_000                  # 写入 FTS 的最大字符数
MAX_STORE_CHARS = 60_000                   # 存下来做高亮片段的最大字符数
PDF_MAX_PAGES = 40

TEXT_EXTS = {".txt", ".md", ".html", ".htm", ".py", ".csv", ".json", ".log", ".rtf"}
ARCHIVE_EXTS = {".zip"}
MAX_ARCHIVE_ENTRIES = 5000
_WS_RE = re.compile(r"[ \t\u3000]+")
_BLANK_RE = re.compile(r"\n{3,}")


def _zip_name(info: zipfile.ZipInfo) -> str:
    """zip 里的中文名：有 UTF-8 标记直接信；否则按 cp437 还原再试 utf-8 / gb18030。"""
    name = info.filename
    if info.flag_bits & 0x800:
        return name
    try:
        raw = name.encode("cp437")
    except Exception:
        return name
    for encoding in ("utf-8", "gb18030"):
        try:
            decoded = raw.decode(encoding)
            if decoded:
                return decoded
        except Exception:
            continue
    return name


def archive_entries(path: str | Path, limit: int = MAX_ARCHIVE_ENTRIES) -> list[dict]:
    """列出 zip 内的文件名（不读内容），用于「压缩包内也能搜」。"""
    path = Path(path)
    if path.suffix.lower() not in ARCHIVE_EXTS:
        return []
    out: list[dict] = []
    try:
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = _zip_name(info).replace("\\", "/")[:300]
                if not name:
                    continue
                out.append({"entry": name, "size": int(info.file_size or 0)})
                if len(out) >= limit:
                    break
    except Exception:
        return []
    return out


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _WS_RE.sub(" ", text)
    text = _BLANK_RE.sub("\n\n", text)
    return text.strip()


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8", "gb18030", "utf-16"):
        try:
            return raw.decode(encoding)
        except Exception:
            continue
    return raw.decode("utf-8", errors="ignore")


def _read_zip_text(path: Path, member_pattern: str) -> str:
    chunks: list[str] = []
    total = 0
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if re.match(member_pattern, n)]
        names.sort()
        for name in names:
            try:
                with zf.open(name) as fh:
                    raw = fh.read(8 * 1024 * 1024)
            except Exception:
                continue
            text = _xml_text(_decode(raw))
            if text:
                chunks.append(text)
                total += len(text)
            if total >= MAX_INDEX_CHARS:
                break
    return "\n".join(chunks)


def _xml_text(xml: str) -> str:
    if not xml:
        return ""
    # 保留段落/换行语义，再去标签
    xml = re.sub(r"</w:p>|</a:p>|</text:p>|<w:br\s*/>", "\n", xml)
    xml = re.sub(r"<w:tab\s*/>|</w:tc>", " ", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    return html.unescape(xml)


def _docx(path: Path) -> str:
    return _read_zip_text(path, r"word/(document|header\d*|footer\d*)\.xml$")


def _pptx(path: Path) -> str:
    return _read_zip_text(path, r"ppt/slides/slide\d+\.xml$")


def _xlsx(path: Path) -> str:
    shared: list[str] = []
    with zipfile.ZipFile(path) as zf:
        try:
            raw = zf.read("xl/sharedStrings.xml")
            shared = re.findall(r"<t[^>]*>(.*?)</t>", _decode(raw), flags=re.S)
        except Exception:
            shared = []
        chunks: list[str] = []
        for name in sorted(n for n in zf.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)):
            try:
                raw = zf.read(name)
            except Exception:
                continue
            xml = _decode(raw)
            for cell in re.findall(r"<c[^>]*?(?:t=\"s\")?[^>]*>.*?</c>", xml, flags=re.S)[:6000]:
                value = re.search(r"<v>(.*?)</v>", cell)
                if not value:
                    continue
                raw_value = value.group(1)
                try:
                    if 't="s"' in cell:
                        chunks.append(shared[int(raw_value)])
                    else:
                        chunks.append(raw_value)
                except Exception:
                    continue
        return " ".join(chunks)


def _pdf(path: Path) -> str:
    try:
        import pymupdf  # type: ignore
    except Exception:
        try:
            import fitz as pymupdf  # type: ignore
        except Exception:
            return ""
    chunks: list[str] = []
    total = 0
    try:
        with pymupdf.open(path) as doc:
            for page in doc[:PDF_MAX_PAGES]:
                text = page.get_text("text") or ""
                chunks.append(text)
                total += len(text)
                if total >= MAX_INDEX_CHARS:
                    break
    except Exception:
        return ""
    return "\n".join(chunks)


def extract(path: str | Path, size: int | None = None) -> tuple[str, str]:
    """返回 (正文, 状态)。状态：ok / skipped / unsupported / error。"""
    path = Path(path)
    ext = path.suffix.lower()
    try:
        if size is None:
            size = path.stat().st_size
    except Exception:
        return "", "error"

    if size > MAX_ANY_BYTES:
        return "", "skipped"
    if ext in TEXT_EXTS:
        try:
            raw = path.read_bytes()[: 2 * 1024 * 1024]
        except Exception:
            return "", "error"
        text = _decode(raw)
        if ext in {".html", ".htm"}:
            text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
            text = re.sub(r"(?s)<[^>]+>", " ", text)
            text = html.unescape(text)
        return _clean(text)[: MAX_INDEX_CHARS * 2], "ok"

    if ext not in {".docx", ".pptx", ".xlsx", ".pdf"}:
        return "", "unsupported"
    if size > MAX_EXTRACT_BYTES:
        return "", "skipped"
    try:
        if ext == ".docx":
            text = _docx(path)
        elif ext == ".pptx":
            text = _pptx(path)
        elif ext == ".xlsx":
            text = _xlsx(path)
        else:
            text = _pdf(path)
    except Exception:
        return "", "error"
    text = _clean(text)
    if not text:
        return "", "ok" if ext == ".pdf" else "error"
    return text, "ok"


# ---------------------------------------------------------------- 分词
_CJK = r"\u4e00-\u9fff"
_TOKEN_RE = re.compile(rf"[{_CJK}]+|[A-Za-z0-9_]+")


def tokens(text: str) -> list[str]:
    """中文切单字 + 二元组，英文/数字整词。"""
    result: list[str] = []
    for run in _TOKEN_RE.findall(text or ""):
        if re.match(rf"^[{_CJK}]+$", run):
            result.extend(run)
            if len(run) > 1:
                result.extend(run[i : i + 2] for i in range(len(run) - 1))
        else:
            result.append(run.lower())
    return result


def tokens_text(text: str) -> str:
    return " ".join(tokens(text))


def query_expr(query: str) -> str:
    """把用户查询变成 FTS5 表达式：中文按二元组 MUST，英文按前缀。"""
    clauses: list[str] = []
    for run in _TOKEN_RE.findall((query or "").strip()):
        if re.match(rf"^[{_CJK}]+$", run):
            if len(run) == 1:
                clauses.append(f'"{run}"')
            else:
                grams = [run[i : i + 2] for i in range(len(run) - 1)]
                clauses.append(" AND ".join(f'"{g}"' for g in grams))
        else:
            clauses.append(f'"{run.lower()}"*')
    return " AND ".join(clauses)


def loose_expr(query: str) -> str:
    """兜底查询：单字之间 OR，宁可多召回。"""
    parts = [f'"{t}"' for t in tokens(query)]
    return " OR ".join(dict.fromkeys(parts))
