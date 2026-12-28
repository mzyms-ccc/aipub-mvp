"""AIPub 哈希链审计日志（append-only JSON Lines）。

每次 agent 调用（含被拒绝的 401/403/429）都追加一条记录，
每条带 seq / prev_hash / hash，改一行或删一行都会断链被 verify 检出。
纯标准库实现。
"""
from __future__ import annotations

import json
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .pki import canonical
from .sign import hashlib

GENESIS = "0" * 64
_LOCK = threading.Lock()


def _digest(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(canonical(body)).hexdigest()


def _last_line(path: Path) -> dict | None:
    if not path.is_file():
        return None
    data = path.read_bytes()
    if not data:
        return None
    lines = [ln for ln in data.decode("utf-8", errors="replace").splitlines() if ln.strip()]
    if not lines:
        return None
    try:
        return json.loads(lines[-1])
    except json.JSONDecodeError:
        return None


def append(log_path: Path, event: dict, ts: str | None = None) -> dict:
    """追加一条审计事件并返回完整记录。"""
    log_path = Path(log_path)
    ts = ts or datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    with _LOCK:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        last = _last_line(log_path)
        seq = int(last.get("seq", 0)) + 1 if isinstance(last, dict) else 1
        prev = last.get("hash", GENESIS) if isinstance(last, dict) and last.get("hash") else GENESIS
        entry = {"seq": seq, "ts": ts, "prev_hash": prev}
        entry.update({k: v for k, v in event.items() if k not in ("seq", "ts", "prev_hash", "hash")})
        entry["hash"] = _digest(entry)
        with log_path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
        return entry


def verify(log_path: Path) -> tuple[bool, int, list[str], dict]:
    """校验哈希链完整性，返回 (是否完整, 条数, 问题列表, 统计)。"""
    log_path = Path(log_path)
    problems: list[str] = []
    stats: dict = {"statuses": Counter(), "first_ts": None, "last_ts": None}
    if not log_path.is_file():
        return False, 0, ["审计日志文件不存在"], stats
    lines = [ln for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    prev = GENESIS
    for i, line in enumerate(lines, 1):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            problems.append(f"第 {i} 行 JSON 损坏（可能为半截写入）")
            break
        if entry.get("seq") != i:
            problems.append(f"第 {i} 行 seq 不连续: {entry.get('seq')}")
        if entry.get("prev_hash") != prev:
            problems.append(f"第 {i} 行 prev_hash 断链")
        if entry.get("hash") != _digest(entry):
            problems.append(f"第 {i} 行 hash 不匹配（内容被篡改）")
        prev = entry.get("hash", "")
        stats["statuses"][entry.get("status", "?")] += 1
        stats["first_ts"] = stats["first_ts"] or entry.get("ts")
        stats["last_ts"] = entry.get("ts")
    return not problems, len(lines), problems, stats
