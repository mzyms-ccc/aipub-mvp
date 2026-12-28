"""AIPub agent 访问模式：出版物作为可查询知识节点的本地 HTTP 服务。

内容不落盘分发——只通过查询接口流向"已注册 + 已认证"的模型身份。
没有文件，就没有盗版：访问权而非副本。
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import audit, pki
from .manifest import load_manifest, validate, write_json

REGISTRY_FILE = "identities.json"
MODEL_HDR = "X-AIPub-Model"
IDENTITY_HDR = "X-AIPub-Identity"
MAX_CONTENT_CHARS = 8000        # 单次查询返回上限，保证「调用局部而非全文」
MAX_SEARCH_MATCHES = 50
_LOCK = threading.Lock()        # 保护并发调用时的清单读写


class RateLimiter:
    """按 (model, identity) 的令牌桶限流：防止单身份高频刷取内容。

    容量与回填速率可由环境变量 AIPUB_RATE_CAPACITY / AIPUB_RATE_REFILL 调整。
    """
    def __init__(self, capacity: float = 60, refill_per_sec: float = 1.0):
        self.capacity = float(capacity)
        self.refill = float(refill_per_sec)
        self.buckets: dict[tuple[str, str], tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: tuple[str, str], now: float | None = None) -> tuple[bool, float]:
        """返回 (放行, 距下一可用令牌秒数)。"""
        now = time.monotonic() if now is None else now
        with self._lock:
            tokens, last = self.buckets.get(key, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - last) * self.refill)
            if tokens >= 1.0:
                self.buckets[key] = (tokens - 1.0, now)
                return True, 0.0
            self.buckets[key] = (tokens, now)
            return False, max(0.0, (1.0 - tokens) / self.refill)


def _env_limiter() -> RateLimiter:
    try:
        cap = float(os.environ.get("AIPUB_RATE_CAPACITY", "60"))
        refill = float(os.environ.get("AIPUB_RATE_REFILL", "1.0"))
    except ValueError:
        cap, refill = 60.0, 1.0
    return RateLimiter(max(1.0, cap), max(0.01, refill))


def _ascii_safe(s: str) -> bool:
    return bool(s) and all(ord(c) < 128 and not c.isspace() for c in s)


def load_registry(workspace: Path) -> list[dict]:
    p = Path(workspace) / REGISTRY_FILE
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def register_identity(workspace: Path, model: str, owner: str,
                      alias: str | None = None) -> dict:
    """把模型身份登记进注册表；固化 ASCII 别名（HTTP 头只能携带 ASCII）。"""
    with _LOCK:
        reg = load_registry(workspace)
        for e in reg:
            if e.get("model") == model:
                raise ValueError(f"模型 {model!r} 已注册（属主 {e.get('owner')}）")
        if alias:
            if not _ascii_safe(alias):
                raise ValueError(f"ASCII 别名非法: {alias!r}（须为可见 ASCII 且无空白）")
            ascii_alias = alias
        elif _ascii_safe(model):
            ascii_alias = model
        else:
            ascii_alias = "model-" + hashlib.sha256(
                model.encode("utf-8")).hexdigest()[:8]
        if any(e.get("ascii_alias") == ascii_alias for e in reg):
            raise ValueError(f"ASCII 别名 {ascii_alias!r} 已被占用")
        entry = {
            "model": model,
            "owner": owner,
            "ascii_alias": ascii_alias,
            "identities": [],   # 可选身份白名单；非空时 HTTP 头 identity 必须命中
            "registered_at": datetime.now(timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z"),
        }
        reg.append(entry)
        write_json(Path(workspace) / REGISTRY_FILE, reg)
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


def record_call(root: Path, model: str, identity: str,
                workspace: Path | None = None) -> tuple[bool, str, int]:
    """认证模型调用：同一身份只贡献一次实力值。返回 (放行, 消息, 实力值)。"""
    with _LOCK:
        manifest = load_manifest(root / "aipub.json")
        problems = validate(manifest, base=root)
        if problems:
            return False, "清单校验失败: " + "; ".join(problems), 0
        if manifest.get("status") == "retracted":
            return False, "该出版物已撤回，仅保留记录，不提供调用", 0
        if workspace is not None:
            entry = next(
                (e for e in load_registry(workspace)
                 if e.get("model") == model or e.get("ascii_alias") == model),
                None,
            )
            allowed = entry.get("identities") if entry else None
            if allowed and identity not in allowed:
                return False, f"身份 {identity!r} 未登记在模型 {model!r} 的白名单中", 0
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
            write_json(root / "aipub.json", manifest)
        return True, "ok", power


def _resolve_pages(spec: str, text: str) -> list[str]:
    """解析 pages=10-15 / 10 / 10- 形态，按页标记切片。"""
    m = re.fullmatch(r"(\d+)(?:\s*-\s*(\d*))?", spec)
    if not m:
        return []
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else 10 ** 9
    if end < start:
        return []
    pages = _split_pages(text)
    return [pages[n] for n in sorted(pages) if start <= n <= end]


def _int_param(q: dict, key: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int((q.get(key) or [str(default)])[0])))
    except ValueError:
        return default


class AgentHandler(BaseHTTPRequestHandler):
    server_version = "AIPub/0.11"

    def log_message(self, fmt, *args):  # 访问记录走哈希链审计日志
        pass

    def _send(self, code: int, payload: dict,
              headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        if getattr(self.server, "tls_enabled", False):
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)
        log_path = getattr(self.server, "audit_log", None)
        if log_path:
            try:
                audit.append(log_path, {
                    "method": self.command,
                    "path": urlparse(self.path).path,
                    "status": code,
                    "model": self.headers.get(MODEL_HDR, ""),
                    "identity": self.headers.get(IDENTITY_HDR, ""),
                    "client": self.client_address[0] if self.client_address else "",
                    "error": str(payload.get("error", ""))[:200],
                })
            except OSError:
                pass  # 审计落盘失败不阻断服务，但应监控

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
                "query": "/content?pages=N-M&limit=   /search?q=   "
                         "（局部调用，无下载通道，/download 永久 403）",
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
        if not any(
            e.get("model") == model or e.get("ascii_alias") == model
            for e in load_registry(self.server.workspace)
        ):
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

        trust_dir = getattr(self.server, "trust_dir", None)
        if trust_dir is not None:
            problems = pki.verify_publication(
                load_manifest(root / "aipub.json"), Path(trust_dir)
            )
            if problems:
                self._send(403, {"error": "PKI 信任链校验失败: " + "; ".join(problems)})
                return

        limiter: RateLimiter | None = getattr(self.server, "rate_limiter", None)
        if limiter is not None:
            allowed, retry = limiter.allow((model, identity))
            if not allowed:
                self._send(
                    429,
                    {"error": f"请求过于频繁，请 {retry:.1f} 秒后重试",
                     "retry_after": round(retry, 1)},
                    {"Retry-After": str(max(1, math.ceil(retry)))},
                )
                return

        ok, msg, power = record_call(root, model, identity, self.server.workspace)
        if not ok:
            self._send(403, {"error": msg})
            return

        if path == "/content":
            q = parse_qs(parsed.query)
            pages_filter = (q.get("pages") or [""])[0].strip()
            offset = _int_param(q, "offset", 0, 0, 10 ** 9)
            limit = _int_param(q, "limit", MAX_CONTENT_CHARS, 1, MAX_CONTENT_CHARS)
            chunks, budget, truncated = [], limit, False
            for name, text in _read_content(root):
                if budget <= 0:
                    truncated = True
                    break
                if pages_filter:
                    wanted = _resolve_pages(pages_filter, text)
                    body = "\n\n".join(wanted)
                else:
                    body = text
                if offset:
                    body = body[offset:]
                    offset = 0
                if len(body) > budget:
                    body = body[:budget]
                    truncated = True
                chunks.append({"file": name, "text": body})
                budget -= len(body)
            self._send(
                200,
                {
                    "id": load_manifest(root / "aipub.json").get("id"),
                    "chunks": chunks,
                    "power": power,
                    "truncated": truncated,
                    "hint": "局部调用：用 pages=N-M / offset / limit 分段取用"
                            if truncated else "",
                },
            )
        elif path == "/search":
            q = (parse_qs(parsed.query).get("q") or [""])[0].strip().lower()
            matches = []
            for name, text in _read_content(root):
                for i, line in enumerate(text.splitlines(), 1):
                    if q and q in line.lower():
                        matches.append({"file": name, "line": i, "text": line})
                        if len(matches) >= MAX_SEARCH_MATCHES:
                            break
                if len(matches) >= MAX_SEARCH_MATCHES:
                    break
            self._send(200, {"query": q, "matches": matches,
                             "truncated": len(matches) >= MAX_SEARCH_MATCHES,
                             "power": power})
        else:
            self._send(404, {"error": f"未知路径 {path}"})


def _is_loopback(host: str) -> bool:
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def run_server(root: Path, workspace: Path, port: int,
               host: str = "127.0.0.1",
               tls_cert: str | None = None,
               tls_key: str | None = None,
               audit_log: Path | None = None,
               trust_dir: Path | None = None) -> None:
    """启动 agent 服务。非本机监听强制 TLS；每请求写哈希链审计日志。"""
    if (tls_cert is None) != (tls_key is None):
        raise ValueError("TLS 须同时提供 --tls-cert 与 --tls-key")
    if not _is_loopback(host) and (tls_cert is None or tls_key is None):
        raise ValueError("非本机监听（--host 非 loopback）必须启用 TLS，禁止明文暴露出版物")
    server = ThreadingHTTPServer((host, port), AgentHandler)
    server.root = root
    server.workspace = workspace
    server.rate_limiter = _env_limiter()
    server.audit_log = Path(audit_log) if audit_log else (workspace / "audit.jsonl")
    server.trust_dir = Path(trust_dir) if trust_dir else None
    server.tls_enabled = False
    scheme = "http"
    if tls_cert and tls_key:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=tls_cert, keyfile=tls_key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        server.tls_enabled = True
        scheme = "https"
    print(f"AIPub agent 服务: {scheme}://{host}:{port}  ← 出版物 {root.name}")
    print("查询接口: /content?pages=N-M&limit=  /search?q=关键词   （须携带身份头）")
    print(f"限流: 每身份容量 {server.rate_limiter.capacity:.0f}，"
          f"回填 {server.rate_limiter.refill:g}/秒（超限 429 + Retry-After）")
    print(f"审计: {server.audit_log}（SHA-256 哈希链）")
    if server.trust_dir:
        print(f"PKI 信任锚: {server.trust_dir}（证书/吊销实时校验）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止")
    finally:
        server.server_close()
