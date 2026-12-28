"""纯标准库自签 X.509 v3 证书生成（用于 AIPub agent 服务 TLS 部署）。

不依赖 openssl / cryptography：直接按 DER 编码 TBSCertificate，
用 sign.py 的 RSA-2048 + SHA-256 自签，生成可供 Python ssl 加载的 PEM。
仅用于自签测试 / 私有部署；生产公开部署应替换为正规 CA 签发的证书。
"""
from __future__ import annotations

import hashlib
import ipaddress
from datetime import datetime, timedelta, timezone

from .sign import (
    _der_int,
    _der_len,
    _der_seq,
    _pem,
    derive_public_key,
    parse_public_key,
    sign_digest,
)

OID_SHA256_RSA = "1.2.840.113549.1.1.11"
OID_RSA = "1.2.840.113549.1.1.1"
OID_CN = "2.5.4.3"
OID_BASIC_CONSTRAINTS = "2.5.29.19"
OID_SAN = "2.5.29.17"
OID_KEY_USAGE = "2.5.29.15"


def _der_oid(oid: str) -> bytes:
    parts = [int(x) for x in oid.split(".")]
    first = parts[0] * 40 + parts[1]
    body = bytearray()

    def _base128(n: int) -> bytes:
        out = [n & 0x7F]
        n >>= 7
        while n:
            out.append((n & 0x7F) | 0x80)
            n >>= 7
        return bytes(reversed(out))

    body += _base128(first)
    for p in parts[2:]:
        body += _base128(p)
    return bytes([0x06]) + _der_len(len(body)) + bytes(body)


def _der_tag(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + _der_len(len(body)) + body


def _der_null() -> bytes:
    return b"\x05\x00"


def _der_octets(data: bytes) -> bytes:
    return _der_tag(0x04, data)


def _der_bitstring(data: bytes) -> bytes:
    return _der_tag(0x03, b"\x00" + data)


def _der_utf8(s: str) -> bytes:
    return _der_tag(0x0C, s.encode("utf-8"))


def _der_ia5(s: str) -> bytes:
    return _der_tag(0x16, s.encode("ascii"))


def _der_time(dt: datetime) -> bytes:
    return _der_tag(0x17, dt.strftime("%y%m%d%H%M%SZ").encode("ascii"))


def _alg_rsa_sha256() -> bytes:
    return _der_seq(_der_oid(OID_SHA256_RSA), _der_null())


def _name(cn: str) -> bytes:
    return _der_seq(_der_tag(0x31, _der_seq(_der_oid(OID_CN), _der_utf8(cn))))


def _spki(pub_pem: str) -> bytes:
    n, e = parse_public_key(pub_pem)
    return _der_seq(_der_seq(_der_oid(OID_RSA), _der_null()),
                    _der_bitstring(_der_seq(_der_int(n), _der_int(e))))


def _san_ext(sans: tuple[str, ...]) -> bytes:
    names = []
    for item in sans:
        try:
            ip = ipaddress.ip_address(item)
            packed = ip.packed
            names.append(_der_tag(0x87, packed))  # [7] iPAddress
        except ValueError:
            names.append(_der_tag(0x82, item.encode("ascii")))  # [2] dNSName
    return _der_seq(
        _der_oid(OID_SAN),
        _der_octets(_der_seq(*names)),
    )


def self_signed_cert(priv_pem: str, cn: str = "localhost", days: int = 365,
                     sans: tuple[str, ...] = ("localhost", "127.0.0.1"),
                     serial: int | None = None) -> str:
    """生成自签 X.509 v3 证书 PEM（含 SAN、BasicConstraints=CA:FALSE、KeyUsage）。"""
    import secrets
    pub_pem = derive_public_key(priv_pem)
    now = datetime.now(timezone.utc)
    serial = serial or secrets.randbits(63) or 1
    validity = _der_seq(_der_time(now - timedelta(minutes=5)),
                        _der_time(now + timedelta(days=days)))
    extensions = _der_seq(
        _der_seq(_der_oid(OID_BASIC_CONSTRAINTS), b"\x01\x01\xff",
                 _der_octets(_der_seq())),
        _der_seq(_der_oid(OID_KEY_USAGE), b"\x01\x01\xff",
                 _der_octets(_der_bitstring(b"\x80\x00"))),  # digitalSignature
        _san_ext(sans),
    )
    tbs = _der_seq(
        _der_tag(0xA0, _der_int(2)),  # version v3
        _der_int(serial),
        _alg_rsa_sha256(),
        _name(cn),
        validity,
        _name(cn),
        _spki(pub_pem),
        _der_tag(0xA3, extensions),
    )
    sig = sign_digest(hashlib.sha256(tbs).digest(), priv_pem)
    cert = _der_seq(tbs, _alg_rsa_sha256(), _der_bitstring(sig))
    return _pem("CERTIFICATE", cert)
