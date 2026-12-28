"""AIPub 非对称签名：纯标准库 RSA-2048 + SHA-256（PKCS#1 v1.5）。

解决"认证与身份仅为本地清单/注册表级信任链"的边界：
出版方持有私钥，签名覆盖清单规范化内容；任何 AI 凭公钥即可独立验签，
确认清单未被篡改且确实来自该出版方，无需依赖中心化注册表。

零第三方依赖（Python 内置任意精度整数 + secrets + hashlib）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

SHA256_DIGESTINFO = bytes.fromhex("3031300d060960864801650304020105000420")


# ── DER / PEM 最小实现 ──
def _der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _der_int(n: int) -> bytes:
    b = n.to_bytes((n.bit_length() + 7) // 8 or 1, "big")
    if b[0] & 0x80:
        b = b"\x00" + b
    return bytes([0x02]) + _der_len(len(b)) + b


def _der_seq(*parts: bytes) -> bytes:
    body = b"".join(parts)
    return bytes([0x30]) + _der_len(len(body)) + body


def _pem(tag: str, der: bytes) -> str:
    b64 = base64.b64encode(der).decode()
    lines = [b64[i:i + 64] for i in range(0, len(b64), 64)]
    return f"-----BEGIN {tag}-----\n" + "\n".join(lines) + f"\n-----END {tag}-----\n"


def _unpem(text: str, tag: str) -> bytes:
    head, tail = f"-----BEGIN {tag}-----", f"-----END {tag}-----"
    if head not in text or tail not in text:
        raise ValueError(f"PEM 缺少 {tag} 边界")
    body = text.split(head, 1)[1].split(tail, 1)[0]
    try:
        return base64.b64decode("".join(body.split()), validate=True)
    except Exception as exc:
        raise ValueError("PEM base64 损坏") from exc


def _read_tlv(der: bytes, pos: int) -> tuple[int, int, int]:
    """读取一个 DER TLV，返回 (tag, value_start, value_end)。"""
    tag = der[pos]
    pos += 1
    n = der[pos]
    pos += 1
    if n & 0x80:
        length = int.from_bytes(der[pos:pos + (n & 0x7F)], "big")
        pos += n & 0x7F
    else:
        length = n
    return tag, pos, pos + length


def _read_int(der: bytes, pos: int) -> tuple[int, int]:
    tag, a, b = _read_tlv(der, pos)
    if tag != 0x02:
        raise ValueError("DER 期望 INTEGER")
    return int.from_bytes(der[a:b], "big"), b


def parse_public_key(pem: str) -> tuple[int, int]:
    """支持 PKCS#1（RSA PUBLIC KEY）与 SPKI（PUBLIC KEY，浏览器 WebCrypto 导出）。"""
    if "-----BEGIN PUBLIC KEY-----" in pem:
        der = _unpem(pem, "PUBLIC KEY")
        tag, a, b = _read_tlv(der, 0)
        if tag != 0x30 or b != len(der):
            raise ValueError("SPKI 公钥 DER 格式错误")
        alg_tag, _, alg_end = _read_tlv(der, a)
        if alg_tag != 0x30:
            raise ValueError("SPKI 缺少 AlgorithmIdentifier")
        bit_tag, bit_start, bit_end = _read_tlv(der, alg_end)
        if bit_tag != 0x03 or bit_end - bit_start < 2 or der[bit_start] != 0:
            raise ValueError("SPKI 缺少有效的 subjectPublicKey BIT STRING")
        inner = der[bit_start + 1:bit_end]
        tag, ia, ib = _read_tlv(inner, 0)
        if tag != 0x30 or ib != len(inner):
            raise ValueError("SPKI 内嵌 RSA 公钥 DER 格式错误")
        n, pos = _read_int(inner, ia)
        e, _ = _read_int(inner, pos)
        return n, e
    der = _unpem(pem, "RSA PUBLIC KEY")
    tag, a, b = _read_tlv(der, 0)
    if tag != 0x30 or b != len(der):
        raise ValueError("公钥 DER 格式错误")
    n, pos = _read_int(der, a)
    e, _ = _read_int(der, pos)
    return n, e


def parse_private_key(pem: str) -> tuple[int, int, int, int, int, int, int, int]:
    der = _unpem(pem, "RSA PRIVATE KEY")
    tag, a, b = _read_tlv(der, 0)
    if tag != 0x30 or b != len(der):
        raise ValueError("私钥 DER 格式错误")
    vals = []
    pos = a
    for _ in range(9):
        v, pos = _read_int(der, pos)
        vals.append(v)
    return tuple(vals[1:])  # n, e, d, p, q, dp, dq, qinv


# ── 素数与密钥生成 ──
_SMALL_PRIMES = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47,
                 53, 59, 61, 67, 71, 73, 79, 83, 89, 97, 101, 103, 107, 109, 113)


def _is_probable_prime(n: int, rounds: int = 40) -> bool:
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n == p:
            return True
        if n % p == 0:
            return False
    d, s = n - 1, 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _gen_prime(bits: int) -> int:
    while True:
        cand = secrets.randbits(bits) | (1 << (bits - 1)) | 1
        if _is_probable_prime(cand):
            return cand


def keygen(bits: int = 2048) -> tuple[str, str]:
    """生成 RSA 密钥对，返回 (私钥 PEM, 公钥 PEM)。"""
    if bits < 1024 or bits % 128:
        raise ValueError("bits 须为 >=1024 且为 128 的倍数")
    e = 65537
    half = bits // 2
    while True:
        p, q = _gen_prime(half), _gen_prime(half)
        if p == q:
            continue
        n = p * q
        if n.bit_length() != bits:
            continue
        phi = (p - 1) * (q - 1)
        if phi % e == 0:
            continue
        d = pow(e, -1, phi)
        break
    dp, dq, qinv = d % (p - 1), d % (q - 1), pow(q, -1, p)
    priv_der = _der_seq(
        _der_int(0), _der_int(n), _der_int(e), _der_int(d),
        _der_int(p), _der_int(q), _der_int(dp), _der_int(dq), _der_int(qinv),
    )
    pub_der = _der_seq(_der_int(n), _der_int(e))
    return _pem("RSA PRIVATE KEY", priv_der), _pem("RSA PUBLIC KEY", pub_der)


# ── 签名与验签 ──
def _emsa_pkcs1v15(digest: bytes, k: int) -> bytes:
    t = SHA256_DIGESTINFO + digest
    if k < len(t) + 11:
        raise ValueError("RSA 密钥过短")
    return b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t


def sign_digest(digest: bytes, priv_pem: str) -> bytes:
    n, e, d, *_ = parse_private_key(priv_pem)
    k = (n.bit_length() + 7) // 8
    em = _emsa_pkcs1v15(digest, k)
    m = int.from_bytes(em, "big")
    return pow(m, d, n).to_bytes(k, "big")


def verify_digest(digest: bytes, signature: bytes, pub_pem: str) -> bool:
    try:
        n, e = parse_public_key(pub_pem)
        k = (n.bit_length() + 7) // 8
        if len(signature) != k:
            return False
        em = _emsa_pkcs1v15(digest, k)
        m = pow(int.from_bytes(signature, "big"), e, n)
        got = m.to_bytes(k, "big")
        # 常量时间比较，避免时序侧信道
        return secrets.compare_digest(got, em)
    except (ValueError, OverflowError):
        return False


# ── 清单签名协议 ──
# 运行态计数字段不纳入签名范围：合法 agent 调用会累加 power/called_by，
# 不应使出版方的签名失效；签名保护的是"出版事实"本身。
RUNSTATE_KEYS = ("signatures", "power", "called_by")


def canonical_bytes(manifest: dict) -> bytes:
    """签名载荷：出版事实字段的规范化 JSON（排除运行态计数与签名自身）。"""
    clean = {k: v for k, v in manifest.items() if k not in RUNSTATE_KEYS}
    return json.dumps(clean, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def fingerprint(manifest: dict) -> str:
    return hashlib.sha256(canonical_bytes(manifest)).hexdigest()


def derive_public_key(priv_pem: str) -> str:
    """从私钥 PEM 派生公钥 PEM。"""
    n, e, *_ = parse_private_key(priv_pem)
    return _pem("RSA PUBLIC KEY", _der_seq(_der_int(n), _der_int(e)))


def sign_manifest(manifest: dict, priv_pem: str, signer: str,
                  pub_pem: str | None = None) -> dict:
    """给清单签名并返回签名条目（调用方负责写入 aipub.json）。"""
    pub = pub_pem or derive_public_key(priv_pem)
    payload = canonical_bytes(manifest)
    digest = hashlib.sha256(payload).digest()
    sig = sign_digest(digest, priv_pem)
    return {
        "signer": signer,
        "public_key": pub.strip(),
        "signature": base64.b64encode(sig).decode(),
        "fingerprint": hashlib.sha256(payload).hexdigest(),
        "signed_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }


def verify_manifest(manifest: dict, trusted_pub: str | None = None) -> list[str]:
    """校验清单内所有签名；返回问题列表（空列表 = 全部有效）。"""
    sigs = manifest.get("signatures") or []
    if not isinstance(sigs, list):
        return ["signatures 须为数组"]
    payload = canonical_bytes(manifest)
    digest = hashlib.sha256(payload).digest()
    fp = hashlib.sha256(payload).hexdigest()
    problems = []
    for i, s in enumerate(sigs):
        if not isinstance(s, dict) or not all(s.get(k) for k in
                                              ("signer", "public_key", "signature")):
            problems.append(f"signatures[{i}] 缺少 signer/public_key/signature")
            continue
        if s.get("fingerprint") and s["fingerprint"] != fp:
            problems.append(f"signatures[{i}] 指纹不匹配：清单内容已被修改")
            continue
        if trusted_pub and s["public_key"].strip() != trusted_pub.strip():
            problems.append(f"signatures[{i}] 公钥不在信任列表")
            continue
        try:
            ok = verify_digest(digest, base64.b64decode(s["signature"], validate=True),
                               s["public_key"])
        except Exception:
            ok = False
        if not ok:
            problems.append(f"signatures[{i}]（{s['signer']}）验签失败")
    return problems
