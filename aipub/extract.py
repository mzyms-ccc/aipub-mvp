"""AIPub 多格式文本层提取：纯标准库，原件留本地浏览器，只提交文本层。

支持文本、结构化数据、代码、办公/出版文档（docx / epub / odt / pptx / xlsx）
与基础 PDF 文本流。无法可靠提取时如实告警，不伪装成已全文入库。
"""
from __future__ import annotations

import base64
import csv
import html.parser
import io
import re
import zipfile
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET

TEXT_EXTS = {
    "md", "markdown", "txt", "rst", "tex", "log", "ini", "conf", "cfg", "env",
    "csv", "tsv", "json", "jsonl", "ndjson", "yaml", "yml", "toml", "xml",
    "html", "htm", "svg", "css", "scss", "less",
    "py", "js", "mjs", "cjs", "ts", "tsx", "jsx", "java", "c", "h", "cpp",
    "hpp", "cs", "go", "rs", "rb", "php", "sh", "bat", "ps1", "sql", "r",
    "m", "lua", "swift", "kt", "scala", "dart", "vue", "svelte", "gradle",
    "dockerfile", "makefile", "cmake", "diff", "patch",
}
ZIP_EXTS = {"docx", "epub", "odt", "pptx", "xlsx"}
EXTRACT_FORMATS = TEXT_EXTS | ZIP_EXTS | {"pdf"}
MEDIA_EXTS = {"png", "jpg", "jpeg", "webp", "gif", "bmp", "svg",
              "mp3", "wav", "ogg", "m4a", "mp4", "webm", "mov"}


class ExtractError(ValueError):
    """不支持或无法读取的文件。"""


class _TextHTML(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        elif tag in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr", "section"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.skip:
            self.skip -= 1
        elif tag in ("p", "div", "li", "h1", "h2", "h3", "h4", "tr", "section"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def _html_text(raw: bytes) -> str:
    p = _TextHTML()
    p.feed(raw.decode("utf-8", errors="replace"))
    return re.sub(r"\n{3,}", "\n\n", "".join(p.parts)).strip()


def _xml_text(raw: bytes, tags: tuple[str, ...]) -> str:
    root = ET.fromstring(raw)
    out = []
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1] in tags and el.text and el.text.strip():
            out.append(el.text.strip())
    return "\n".join(out)


def _docx_text(z: zipfile.ZipFile) -> str:
    raw = z.read("word/document.xml")
    root = ET.fromstring(raw)
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paras = []
    for p in root.iter(W + "p"):
        line = "".join(t.text or "" for t in p.iter(W + "t")).strip()
        if line:
            paras.append(line)
    return "\n\n".join(paras)


def _epub_text(z: zipfile.ZipFile) -> str:
    names = set(z.namelist())
    container = ET.fromstring(z.read("META-INF/container.xml"))
    opf = ""
    for el in container.iter():
        if el.tag.rsplit("}", 1)[-1] == "rootfile":
            opf = el.attrib.get("full-path", "")
            break
    base = str(Path(opf).parent).replace("\\", "/") if opf else ""
    hrefs: list[str] = []
    if opf in names:
        root = ET.fromstring(z.read(opf))
        for el in root.iter():
            if el.tag.rsplit("}", 1)[-1] == "itemref":
                hrefs.append(el.attrib.get("idref", ""))
        idmap = {}
        for el in root.iter():
            if el.tag.rsplit("}", 1)[-1] == "item":
                idmap[el.attrib.get("id", "")] = el.attrib.get("href", "")
        hrefs = [idmap.get(h, "") for h in hrefs if idmap.get(h)]
    if not hrefs:
        hrefs = [n for n in sorted(names) if n.lower().endswith((".xhtml", ".html", ".htm"))]
    chunks = []
    for h in hrefs:
        path = (base + "/" + h.lstrip("/")) if base and not h.startswith("/") else h.lstrip("/")
        if path in names:
            t = _html_text(z.read(path))
            if t:
                chunks.append(t)
    return "\n\n".join(chunks)


def _odt_text(z: zipfile.ZipFile) -> str:
    return _xml_text(z.read("content.xml"),
                     ("p", "h", "list-item", "table-cell"))


def _pptx_text(z: zipfile.ZipFile) -> str:
    slides = sorted((n for n in z.namelist()
                     if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                    key=lambda n: int(re.search(r"slide(\d+)", n).group(1)))
    chunks = []
    for name in slides:
        root = ET.fromstring(z.read(name))
        A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
        lines = ["".join(t.text or "" for t in p.iter(A + "t")).strip()
                 for p in root.iter(A + "p")]
        lines = [x for x in lines if x]
        if lines:
            chunks.append(f"[Slide {len(chunks) + 1}]\n" + "\n".join(lines))
    return "\n\n".join(chunks)


def _xlsx_text(z: zipfile.ZipFile) -> str:
    shared: list[str] = []
    if "xl/sharedStrings.xml" in z.namelist():
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        for si in root.iter(S + "si"):
            shared.append("".join(t.text or "" for t in si.iter(S + "t")))
    sheets = sorted((n for n in z.namelist()
                     if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                    key=lambda n: int(re.search(r"sheet(\d+)", n).group(1)))
    chunks = []
    S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    for name in sheets:
        root = ET.fromstring(z.read(name))
        rows = []
        for row in root.iter(S + "row"):
            cells = []
            for c in row.iter(S + "c"):
                t = c.attrib.get("t")
                v = c.find(S + "v")
                if t == "s" and v is not None and v.text is not None:
                    cells.append(shared[int(v.text)] if int(v.text) < len(shared) else "")
                elif t == "inlineStr":
                    cells.append("".join(x.text or "" for x in c.iter(S + "t")))
                elif v is not None and v.text is not None:
                    cells.append(v.text)
                else:
                    cells.append("")
            if any(cells):
                rows.append("\t".join(cells))
        if rows:
            chunks.append(f"[{Path(name).stem}]\n" + "\n".join(rows))
    return "\n\n".join(chunks)


def _pdf_text(raw: bytes) -> str:
    """提取 PDF 未压缩/Flate 内容流中的基础文本操作符（Tj / TJ）。"""
    chunks: list[str] = []
    for m in re.finditer(rb"stream\r?\n([\s\S]*?)\r?\nendstream", raw):
        data = m.group(1)
        try:
            data = zlib.decompress(data)
        except zlib.error:
            pass
        if b"BT" not in data:
            continue
        for bt in re.findall(rb"BT([\s\S]*?)ET", data):
            for op in re.finditer(rb"\(((?:\\.|[^\\)])*)\)\s*Tj|\[([\s\S]*?)\]\s*TJ", bt):
                if op.group(1) is not None:
                    chunks.append(_pdf_str(op.group(1)).decode("latin-1"))
                else:
                    for sm in re.finditer(rb"\(((?:\\.|[^\\)])*)\)", op.group(2)):
                        chunks.append(_pdf_str(sm.group(1)).decode("latin-1"))
            chunks.append("\n")
    return re.sub(r"\n{3,}", "\n\n", "".join(chunks)).strip()


def _pdf_str(b: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(b):
        c = b[i]
        if c == 92 and i + 1 < len(b):
            n = b[i + 1]
            esc = {110: 10, 114: 13, 116: 9, 40: 40, 41: 41, 92: 92}
            if n in esc:
                out.append(esc[n]); i += 2; continue
            if 48 <= n <= 55:
                j = i + 1
                while j < len(b) and j < i + 4 and 48 <= b[j] <= 55:
                    j += 1
                out.append(int(b[i + 1:j], 8) & 255); i = j; continue
            out.append(n); i += 2; continue
        out.append(c); i += 1
    return bytes(out)


def _csv_text(raw: bytes, delim: str) -> str:
    text = raw.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    if not rows:
        return ""
    out = ["| " + " | ".join(rows[0]) + " |",
           "| " + " | ".join(["---"] * len(rows[0])) + " |"]
    for row in rows[1:]:
        out.append("| " + " | ".join(row) + " |")
    return "\n".join(out)


def extract(filename: str, raw: bytes) -> dict:
    """从文件字节中提取文本层，返回 {text, format, chars, warning}。"""
    ext = Path(filename or "").suffix.lstrip(".").lower()
    if ext not in EXTRACT_FORMATS:
        raise ExtractError(
            f"不支持提取 .{ext or '(无扩展名)'}；"
            f"支持文本/数据/代码/文档：{', '.join(sorted(EXTRACT_FORMATS))}"
        )
    warning = ""
    try:
        if ext in ("csv", "tsv"):
            text = _csv_text(raw, "," if ext == "csv" else "\t")
        elif ext in ("html", "htm", "xhtml", "svg"):
            text = _html_text(raw)
        elif ext == "xml":
            text = _xml_text(raw, ("p", "h", "title", "item", "entry", "row"))
        elif ext in ZIP_EXTS:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                fn = {
                    "docx": _docx_text, "epub": _epub_text, "odt": _odt_text,
                    "pptx": _pptx_text, "xlsx": _xlsx_text,
                }[ext]
                text = fn(z)
        elif ext == "pdf":
            text = _pdf_text(raw)
            if len(text.strip()) < 20:
                warning = ("未在 PDF 中提取到有效文本层（可能为扫描版或复杂 CID 字体）；"
                           "原件仍留本地，请手工补充描述后再提交")
        else:
            text = raw.decode("utf-8-sig", errors="replace")
    except (zipfile.BadZipFile, ET.ParseError, ValueError, IndexError) as exc:
        raise ExtractError(f"文件解析失败: {exc}") from exc
    text = text.replace("\x00", "").strip()
    if not text and not warning:
        warning = "文件中未提取到可读文本，请手工补充描述"
    return {"text": text, "format": ext, "chars": len(text), "warning": warning}
