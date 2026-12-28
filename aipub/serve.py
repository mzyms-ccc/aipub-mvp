"""AIPub agent 访问模式：出版物作为可查询知识节点的本地 HTTP 服务。

内容不落盘分发——只通过查询接口流向"已注册 + 已认证"的模型身份。
没有文件，就没有盗版：访问权而非副本。
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .manifest import load_manifest, validate

REGISTRY_FILE = "identities.json"
MODEL_HDR = "X-AIPub-Model"
IDENTITY_HDR = "X-AIPub-Identity"


def _write_json(path: Path, data) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def load_registry(workspace: Path) -> list[dict]:
    p = Path(workspace) / REGISTRY_FILE
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def register_identity(workspace: Path, model: str, owner: str) -> dict:
    """把模型身份登记进注册表（身份识别的 v0.1 形态）。"""
    reg = load_registry(workspace)
    for e in reg:
        if e.get("model") == model:
            raise ValueError(f"模型 {model!r} 已注册（属主 {e.get('owner')}）")
    entry = {
        "model": model,
        "owner": owner,
        "registered_at": datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z"),
    }
    reg.append(entry)
    _write_json(Path(workspace) / REGISTRY_FILE, reg)
    return entry


def _split_pages(text: str) -> dict[int, str]:
    """按 <!-- Page N --> 标记切分文本层。"""
    pages: dict[int, str] = {}
    current = 0
    for line in text.splitlines():
        m = re.match(r"<!--\s*Page\s+(\d+)\s*-->", line.strip())
        if m:
            current = int(m.group(1))
            pages.setdefault(current, [])
        if current:
            pages.setdefault(current, []).append(line)
    return {n: "\n".join(lines) for n, lines in pages.items()}


def _read_content(root: Path) -> list[tuple[str, str]]:
    """返回 [(文件名, 全文)]，仅文本文件——二进制永不进入 AI 世界。"""
    out = []
    for f in sorted((root / "content").glob("*")):
        if f.is_file() and f.suffix.lower() in TEXT_EXTS:
            try:
                out.append((f.name, f.read_text(encoding="utf-8")))
            except (UnicodeDecodeError, OSError):
                continue
    return out


TEXT_EXTS = {".md", ".txt", ".json", ".csv", ".html"}


def record_call(root: Path, model: str, identity: str) -> tuple[bool, str, int]:
    """认证模型调用：同一身份只贡献一次实力值。返回 (放行, 消息, 实力值)。"""
    manifest = load_manifest(root / "aipub.json")
    problems = validate(manifest, base=root)
    if problems:
        return False, "清单校验失败: " + "; ".join(problems), 0
    certs = manifest.get("certifications") or []
    if not any(
        c.get("model") == model and c.get("identity") == identity for c in certs
    ):
        return False, f"{model}（{identity}）未获认证", 0
    called = manifest.setdefault("called_by", [])
    power = int(manifest.get("power", 0))
    if identity not in called:
        called.append(identity)
        power += 1
        manifest["power"] = power
        _write_json(root / "aipub.json", manifest)
    return True, "ok", power


def _resolve_pages(spec: str, text: str) -> list[str]:
    """解析 pages=10-15 / 10 / 10- 形态，按页标记切片。"""
    m = re.fullmatch(r"(\d+)(?:-(\d+))?", spec)
    if not m:
        return []
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else start
    pages = _split_pages(text)
    picked = []
    for n in sorted(pages):
        if start <= n <= end:
            picked.append(pages[n])
    return picked


class AgentHandler(BaseHTTPRequestHandler):
    server_version = "AIPub/0.3"

    def log_message(self, fmt, *args):  # 静默访问日志
        pass

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        root: Path = self.server.root

        if path == "/":
            m = load_manifest(root / "aipub.json")
            self._send(
                200,
                {
                    "id": m.get("id"),
                    "title": m.get("title"),
                    "version": m.get("version"),
                    "status": m.get("status"),
                    "power": m.get("power", 0),
                "access": "agent",
                "query": "/content?pages=  /search?q=   （无下载通道，/download 永久 403）",
                },
            )
            return

        model = self.headers.get(MODEL_HDR)
        identity = self.headers.get(IDENTITY_HDR)
        if not model or not identity:
            self._send(
                401,
                {"error": "缺少身份识别：请携带 X-AIPub-Model 与 X-AIPub-Identity 头"},
            )
            return
        if not any(e.get("model") == model for e in load_registry(self.server.workspace)):
            self._send(401, {"error": f"模型 {model!r} 未在注册表登记"})
            return

        if path == "/download":
            # AI 世界原则：出版物是资料库，只提供查询接口，不提供下载通道。
            self._send(
                403,
                {
                    "error": "AI 世界不提供下载通道：出版物只能被查询（/content、/search），"
                    "不能被推送到现实世界。要引用请用 cited_as 引用串。"
                },
            )
            return

        ok, msg, power = record_call(root, model, identity)
        if not ok:
            self._send(403, {"error": msg})
            return

        if path == "/content":
            q = parse_qs(parsed.query)
            pages_filter = (q.get("pages") or [""])[0].strip()
            chunks = []
            for name, text in _read_content(root):
                if pages_filter:
                    wanted = _resolve_pages(pages_filter, text)
                    chunks.append(
                        {"file": name, "pages": wanted,
                         "text": "\n\n".join(wanted)}
                    )
                else:
                    chunks.append({"file": name, "text": text})
            self._send(
                200,
                {
                    "id": load_manifest(root / "aipub.json").get("id"),
                    "chunks": chunks,
                    "power": power,
                },
            )
        elif path == "/search":
            q = (parse_qs(parsed.query).get("q") or [""])[0].strip().lower()
            matches = []
            for name, text in _read_content(root):
                for i, line in enumerate(text.splitlines(), 1):
                    if q and q in line.lower():
                        matches.append({"file": name, "line": i, "text": line})
            self._send(200, {"query": q, "matches": matches[:50], "power": power})
        else:
            self._send(404, {"error": f"未知路径 {path}"})


def run_server(root: Path, workspace: Path, port: int) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), AgentHandler)
    server.root = root
    server.workspace = workspace
    print(f"AIPub agent 服务: http://127.0.0.1:{port}  ← 出版物 {root.name}")
    print("查询接口: /content  /search?q=关键词   （须携带身份头）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止")


_ = threading  # ThreadingHTTPServer 已内置并发，保留引用供未来扩展
