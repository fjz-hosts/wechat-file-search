"""正文抽取与中文分词（单字 + 二元组）。

只依赖标准库；PDF 需要 pymupdf、老版 Office 需要 olefile / xlrd，
缺失时自动跳过对应格式。所有抽取都设上限，避免 400MB+ 的课件把内存吃满。

判定顺序：先看魔数，再看扩展名。
    PK\\x03\\x04            → OOXML（zip），.docx/.pptx/.xlsx 以及改名的 .wps/.et/.dps
    D0 CF 11 E0 A1 B1 1A E1 → CFB（OLE 复合文档），.doc/.wps/.xls/.et/.ppt/.dps
    %PDF                   → PDF
状态：ok（原生解析） / partial（解析质量一般） / conv（LibreOffice 转换兜底）
      / skipped（超限） / unsupported（不认识） / error（认得但没抽到）
"""
from __future__ import annotations

import html
import os
import re
import shutil
import struct
import subprocess
import tempfile
import zipfile
from pathlib import Path

MAX_EXTRACT_BYTES = 40 * 1024 * 1024      # 超过 40MB 的文档不抽正文
MAX_ANY_BYTES = 200 * 1024 * 1024          # 超过 200MB 的任意文件只留元数据
MAX_INDEX_CHARS = 120_000                  # 写入 FTS 的最大字符数
MAX_STORE_CHARS = 60_000                   # 存下来做高亮片段的最大字符数
PDF_MAX_PAGES = 40
XLS_MAX_SHEETS = 60
XLS_MAX_ROWS = 20_000
SOFFICE_TIMEOUT = 90

TEXT_EXTS = {".txt", ".md", ".html", ".htm", ".py", ".csv", ".json", ".log", ".rtf"}
ARCHIVE_EXTS = {".zip"}
MAX_ARCHIVE_ENTRIES = 5000
_WS_RE = re.compile(r"[ \t\u3000]+")
_BLANK_RE = re.compile(r"\n{3,}")

OOXML_EXTS = {".docx", ".pptx", ".xlsx"}
CFB_EXTS = {".doc", ".wps", ".xls", ".et", ".ppt", ".dps", ".vsd"}
DOC_EXTS = {".doc", ".docx", ".wps"}
SHEET_EXTS = {".xls", ".xlsx", ".et"}
SLIDE_EXTS = {".ppt", ".pptx", ".dps"}
PPT_TEXT_RECORDS = {0x0FA0: "utf16", 0x0FA8: "bytes"}
# PPT 母版 / 空占位符的提示语：这些不是正文，抽进来只会把正文淹没
_PLACEHOLDER_RES = (
    re.compile(r"^单击此处(?:编辑|添加)"),
    re.compile(r"^click to (?:edit|add)", re.I),
    re.compile(r"^(?:第?[一二三四五六七八九十]级|level\s*\d+)$", re.I),
    re.compile(r"^[*•·▪◆■□○●\-\s]+$"),
)
# Word / PPT 正文里的控制字符：保留换行与制表，其余一律清掉
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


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
    text = _CTRL_RE.sub("", text)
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


def _decode_legacy(raw: bytes) -> str:
    """老文档里的单字节文本：先按 GBK（中文 Word 的常见码页），失败退回 cp1252。"""
    if not raw:
        return ""
    if all(byte < 0x80 for byte in raw):
        return raw.decode("ascii", errors="ignore")
    try:
        return raw.decode("gb18030")
    except Exception:
        return raw.decode("cp1252", errors="ignore")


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


# ------------------------------------------------------- CFB（老版 Office / WPS）
def _head(path: Path, size: int = 8) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read(size)
    except Exception:
        return b""


def _zip_kind(path: Path) -> str:
    """OOXML 容器里到底装的是文档、表格还是演示文稿。"""
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
    except Exception:
        return ""
    if any(name.startswith("word/") for name in names):
        return "doc"
    if any(name.startswith("ppt/") for name in names):
        return "ppt"
    if any(name.startswith("xl/") for name in names):
        return "xls"
    return ""


def _ooxml_kind(path: Path, ext: str) -> str:
    if ext in DOC_EXTS:
        return "doc"
    if ext in SLIDE_EXTS:
        return "ppt"
    if ext in SHEET_EXTS:
        return "xls"
    return _zip_kind(path)


def _cfb_kind(ole, ext: str) -> str:
    if ext in DOC_EXTS:
        return "doc"
    if ext in SHEET_EXTS:
        return "xls"
    if ext in SLIDE_EXTS:
        return "ppt"
    try:
        if ole.exists("WordDocument"):
            return "doc"
        if ole.exists("Workbook") or ole.exists("Book"):
            return "xls"
        if ole.exists("PowerPoint Document"):
            return "ppt"
    except Exception:
        pass
    return ""


def _fib_clx(word: bytes) -> tuple[int, int]:
    """从 FIB 里取 fcClx / lcbClx（Word 97+ 的分片表位置）。"""
    if len(word) < 0x9A or struct.unpack_from("<H", word, 0)[0] != 0xA5EC:
        return 0, 0
    try:
        pos = 32
        csw = struct.unpack_from("<H", word, pos)[0]
        pos += 2 + csw * 2
        cslw = struct.unpack_from("<H", word, pos)[0]
        pos += 2 + cslw * 4
        cb = struct.unpack_from("<H", word, pos)[0]
        pos += 2
        if cb <= 33 or pos + cb * 8 > len(word):
            return 0, 0
        fc, lcb = struct.unpack_from("<II", word, pos + 33 * 8)
        return int(fc), int(lcb)
    except Exception:
        return 0, 0


def _doc_pieces(word: bytes, table: bytes) -> str:
    """按分片表（PlcPcd）还原正文：兼容压缩（单字节）与 UTF-16 两种存法。"""
    fc, lcb = _fib_clx(word)
    if not lcb or fc <= 0 or fc + lcb > len(table):
        return ""
    clx = table[fc : fc + lcb]
    pos = 0
    # Prc 结构（属性）先跳过，只找 Pcdt
    while pos < len(clx) and clx[pos] == 0x01:
        if pos + 3 > len(clx):
            return ""
        cb = struct.unpack_from("<h", clx, pos + 1)[0]
        if cb < 0:
            return ""
        pos += 3 + cb
    if pos + 5 > len(clx) or clx[pos] != 0x02:
        return ""
    plc_len = struct.unpack_from("<I", clx, pos + 1)[0]
    plc = clx[pos + 5 : pos + 5 + plc_len]
    count = (len(plc) - 4) // 12
    if count <= 0:
        return ""
    cps = [struct.unpack_from("<I", plc, i * 4)[0] for i in range(count + 1)]
    chunks: list[str] = []
    total = 0
    for index in range(count):
        offset = (count + 1) * 4 + index * 8
        if offset + 8 > len(plc):
            break
        raw_fc = struct.unpack_from("<I", plc, offset + 2)[0]
        chars = cps[index + 1] - cps[index]
        if chars <= 0:
            continue
        if raw_fc & 0x40000000:  # fCompressed：单字节
            start = (raw_fc & 0x3FFFFFFF) // 2
            text = _decode_legacy(word[start : start + chars])
        else:
            start = raw_fc & 0x3FFFFFFF
            text = word[start : start + chars * 2].decode("utf-16-le", errors="replace")
        chunks.append(text)
        total += len(text)
        if total >= MAX_INDEX_CHARS:
            break
    return "".join(chunks)


def _doc_legacy(word: bytes) -> str:
    """Word 6/95 或分片表损坏时：按 fcMin..fcMac 直接取一段。"""
    try:
        fc_min, fc_mac = struct.unpack_from("<II", word, 0x18)
    except Exception:
        return ""
    if not (0 < fc_min < fc_mac <= len(word)):
        return ""
    data = word[fc_min:fc_mac][: MAX_INDEX_CHARS * 2]
    if data.count(b"\x00") > len(data) // 4:
        return data.decode("utf-16-le", errors="replace")
    return _decode_legacy(data)


def _doc_stream(path: Path) -> tuple[str, str]:
    import olefile  # type: ignore

    with olefile.OleFileIO(str(path)) as ole:
        if not ole.exists("WordDocument"):
            return "", ""
        word = ole.openstream("WordDocument").read(MAX_EXTRACT_BYTES)
        if len(word) < 0x20:
            return "", ""
        try:
            flags = struct.unpack_from("<H", word, 0x0A)[0]
        except Exception:
            flags = 0
        table_name = "1Table" if flags & 0x0200 else "0Table"
        table = b""
        if ole.exists(table_name):
            try:
                table = ole.openstream(table_name).read(MAX_EXTRACT_BYTES)
            except Exception:
                table = b""
        text = _doc_pieces(word, table)
        if len(text.strip()) >= 8:
            return text, "ok"
        fallback = _doc_legacy(word)
        if fallback.strip():
            return fallback, "partial"
    return "", ""


def _xls_text(path: Path) -> str:
    try:
        import xlrd  # type: ignore
    except Exception:
        return ""
    chunks: list[str] = []
    total = 0
    try:
        book = xlrd.open_workbook(str(path), on_demand=True)
    except Exception:
        return ""
    try:
        for sheet in book.sheets()[:XLS_MAX_SHEETS]:
            try:
                rows = sheet.nrows
            except Exception:
                continue
            for row_index in range(min(rows, XLS_MAX_ROWS)):
                try:
                    values = sheet.row_values(row_index)
                except Exception:
                    continue
                cells = []
                for value in values:
                    if value is None or value == "":
                        continue
                    if isinstance(value, float) and value.is_integer():
                        cells.append(str(int(value)))
                    else:
                        cells.append(str(value))
                if not cells:
                    continue
                line = " ".join(cells)
                chunks.append(line)
                total += len(line)
                if total >= MAX_INDEX_CHARS:
                    break
            if total >= MAX_INDEX_CHARS:
                break
    finally:
        try:
            book.release_resources()
        except Exception:
            pass
    return "\n".join(chunks)


def _is_placeholder(line: str) -> bool:
    return any(pattern.match(line) for pattern in _PLACEHOLDER_RES)


def _strip_placeholders(text: str) -> str:
    """逐行丢掉母版提示语、层级名与纯项目符号，只留真正的正文。"""
    kept = []
    for line in text.split("\n"):
        line = line.strip()
        if not line or _is_placeholder(line):
            continue
        kept.append(line)
    return "\n".join(kept)


def _ppt_records(data: bytes) -> str:
    """PowerPoint 二进制：递归走记录树，取 TextCharsAtom / TextBytesAtom。"""
    chunks: list[str] = []
    total = 0

    def walk(start: int, end: int, depth: int) -> None:
        nonlocal total
        pos = start
        while pos + 8 <= end:
            try:
                ver_inst, rec_type, rec_len = struct.unpack_from("<HHI", data, pos)
            except Exception:
                return
            pos += 8
            if rec_len > end - pos:
                return
            if ver_inst & 0x000F == 0x000F:  # 容器记录，继续下钻
                if depth < 24:
                    walk(pos, pos + rec_len, depth + 1)
            else:
                kind = PPT_TEXT_RECORDS.get(rec_type)
                if kind and rec_len:
                    raw = data[pos : pos + rec_len]
                    if kind == "utf16":
                        text = raw.decode("utf-16-le", errors="replace")
                    else:
                        text = _decode_legacy(raw)
                    text = _CTRL_RE.sub("", text).replace("\r", "\n").strip()
                    text = _strip_placeholders(text)
                    if text:
                        chunks.append(text)
                        total += len(text)
            pos += rec_len
            if total >= MAX_INDEX_CHARS:
                return

    try:
        walk(0, len(data), 0)
    except Exception:
        pass
    return "\n".join(chunks)[: MAX_INDEX_CHARS * 2]


def _ppt_text(path: Path) -> str:
    import olefile  # type: ignore

    with olefile.OleFileIO(str(path)) as ole:
        for stream in ("PowerPoint Document",):
            if ole.exists(stream):
                try:
                    data = ole.openstream(stream).read(MAX_EXTRACT_BYTES)
                except Exception:
                    return ""
                return _ppt_records(data)
    return ""


_SOFFICE: str | None = None
_SOFFICE_TRIED = False


def _soffice() -> str:
    """本机 LibreOffice：装了就当兜底转换器，没装就跳过（与 pypinyin 一致）。"""
    global _SOFFICE, _SOFFICE_TRIED
    if _SOFFICE_TRIED:
        return _SOFFICE or ""
    _SOFFICE_TRIED = True
    found = shutil.which("soffice") or shutil.which("soffice.exe")
    if not found:
        for candidate in (
            r"C:\Program Files\LibreOffice\program\soffice.exe",
            r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        ):
            if os.path.isfile(candidate):
                found = candidate
                break
    _SOFFICE = found
    return _SOFFICE or ""


def _soffice_text(path: Path) -> str:
    exe = _soffice()
    if not exe:
        return ""
    try:
        with tempfile.TemporaryDirectory(prefix="wxs-conv-") as tmp:
            flags = 0x08000000 if os.name == "nt" else 0
            subprocess.run(
                [exe, "--headless", "--norestore", "--convert-to", "txt:Text", "--outdir", tmp, str(path)],
                timeout=SOFFICE_TIMEOUT,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
            target = Path(tmp) / f"{path.stem}.txt"
            if not target.is_file():
                return ""
            return _decode(target.read_bytes()[: MAX_EXTRACT_BYTES])
    except Exception:
        return ""


def _cfb_extract(path: Path, ext: str) -> tuple[str, str]:
    """CFB 容器：按流分派到 doc / xls / ppt，失败再试 LibreOffice。"""
    try:
        import olefile  # type: ignore

        with olefile.OleFileIO(str(path)) as ole:
            kind = _cfb_kind(ole, ext)
    except Exception:
        return "", ""

    text = ""
    quality = "ok"
    try:
        if kind == "doc":
            text, quality = _doc_stream(path)
            quality = quality or "ok"
        elif kind == "xls":
            text = _xls_text(path)
        elif kind == "ppt":
            text = _ppt_text(path)
            quality = "partial"  # 记录流解析：能读，但排版/顺序不如原生
    except Exception:
        text = ""

    if text.strip():
        return text, quality
    converted = _soffice_text(path)
    if converted.strip():
        return converted, "conv"
    return "", ""


def extract(path: str | Path, size: int | None = None) -> tuple[str, str]:
    """返回 (正文, 状态)。状态：ok / partial / conv / skipped / unsupported / error。"""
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

    head = _head(path, 8)
    is_zip = head.startswith(b"PK\x03\x04")
    is_cfb = head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    is_pdf = head.startswith(b"%PDF")

    if not (is_zip or is_cfb or is_pdf or ext in OOXML_EXTS | CFB_EXTS | {".pdf"}):
        return "", "unsupported"
    if size > MAX_EXTRACT_BYTES:
        return "", "skipped"

    text = ""
    state = "ok"
    try:
        if is_pdf or ext == ".pdf":
            text = _pdf(path)
        elif is_zip:
            kind = _ooxml_kind(path, ext)
            if kind == "doc":
                text = _docx(path)
            elif kind == "ppt":
                text = _pptx(path)
            elif kind == "xls":
                text = _xlsx(path)
            else:
                return "", "unsupported"
        elif is_cfb:
            text, state = _cfb_extract(path, ext)
        else:
            # 扩展名像 Office，实际不是 zip 也不是 CFB：可能被改坏了
            return "", "unsupported"
    except Exception:
        return "", "error"

    text = _clean(text)
    if not text:
        return "", "error"
    return text, state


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
