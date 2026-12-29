"""AIPub AI 世界临时身份证：昵称 ↔ 公钥指纹的密码学绑定。

AI 世界没有真名，只有「你下载/持有的那把密钥」。身份卡由客户端用自己的
私钥自签，把昵称与公钥指纹绑在一起；服务端只验签，不代签、不写真名。

卡片格式 aipub-identity/1：
  format, nickname, public_key, key_fingerprint, nonce, created_at,
  expires_at, signature

零第三方依赖，与 aipub.sign 共用 RSA-2048 + SHA-256。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from datetime import datetime, timedelta, timezone

from . import sign

FORMAT = "aipub-identity/1"
TTL_DAYS = 30
NICKNAME_RE = re.compile(r"^[^\s/\\<>\x00-\x1f]{2,48}$")
PUB_FP_LEN = 16


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(text: str) -> datetime:
    return datetime.fromisoformat(str(text).replace("Z", "+00:00"))


def key_fingerprint(pub_pem: str) -> str:
    """公钥指纹 = 规范化的公钥 PEM 的 SHA-256 前 16 位（前端同口径）。"""
    return hashlib.sha256(str(pub_pem).strip().encode("utf-8")).hexdigest()[:PUB_FP_LEN]


def canonical(card: dict) -> bytes:
    body = {k: v for k, v in card.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def fingerprint(card: dict) -> str:
    return hashlib.sha256(canonical(card)).hexdigest()[:32]


def issue(nickname: str, pub_pem: str, priv_pem: str,
          days: int = TTL_DAYS) -> dict:
    """客户端用私钥自签身份卡（私钥永不出本机）。"""
    nick = str(nickname or "").strip()
    if not NICKNAME_RE.match(nick):
        raise ValueError("昵称须为 2–48 个非空白字符，不含空格与 / \\ < >")
    pub = str(pub_pem).strip()
    try:
        n, _ = sign.parse_public_key(pub)
    except (ValueError, IndexError) as exc:
        raise ValueError(f"公钥格式无效: {exc}") from exc
    if n.bit_length() < 2048:
        raise ValueError("RSA 公钥须至少 2048 位")
    created = datetime.now(timezone.utc)
    card = {
        "format": FORMAT,
        "nickname": nick,
        "public_key": pub,
        "key_fingerprint": key_fingerprint(pub),
        "nonce": secrets.token_hex(12),
        "created_at": created.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "expires_at": (created + timedelta(days=days))
        .isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
    digest = hashlib.sha256(canonical(card)).digest()
    card["signature"] = base64.b64encode(sign.sign_digest(digest, priv_pem)).decode()
    return card


def verify(card: dict, expected_pub: str | None = None,
           at: datetime | None = None) -> list[str]:
    """校验身份卡自签名、指纹、有效期与公钥一致性。返回问题数组。"""
    problems: list[str] = []
    if not isinstance(card, dict):
        return ["身份卡格式无效"]
    if card.get("format") != FORMAT:
        problems.append(f"身份卡格式须为 {FORMAT}")
    nick = card.get("nickname")
    if not isinstance(nick, str) or not NICKNAME_RE.match(nick.strip()):
        problems.append("昵称非法（2–48 个非空白字符，不含空格与 / \\ < >）")
    pub = card.get("public_key")
    if not isinstance(pub, str) or not pub.strip():
        problems.append("身份卡缺少公钥")
        return problems
    if card.get("key_fingerprint") != key_fingerprint(pub):
        problems.append("身份卡公钥指纹不匹配")
    if expected_pub is not None and pub.strip() != str(expected_pub).strip():
        problems.append("身份卡公钥与投稿公钥不一致")
    try:
        created = _parse_iso(card.get("created_at", ""))
        expires = _parse_iso(card.get("expires_at", ""))
    except (ValueError, TypeError):
        problems.append("身份卡时间字段无效")
        return problems
    now = at or datetime.now(timezone.utc)
    if created.tzinfo is None or expires.tzinfo is None:
        problems.append("身份卡时间字段须含时区")
    elif expires <= created or expires - created > timedelta(days=TTL_DAYS + 1):
        problems.append("身份卡有效期非法")
    elif now < created - timedelta(minutes=5):
        problems.append("身份卡签发时间在未来")
    elif now > expires:
        problems.append("身份卡已过期，请重新绑定昵称与密钥")
    sig = card.get("signature")
    if not isinstance(sig, str) or not sig:
        problems.append("身份卡缺少自签名")
        return problems
    try:
        raw = base64.b64decode(sig, validate=True)
        digest = hashlib.sha256(canonical(card)).digest()
        if not sign.verify_digest(digest, raw, pub):
            problems.append("身份卡自签名验签失败：昵称与密钥不匹配")
    except Exception:
        problems.append("身份卡签名编码无效")
    return problems
