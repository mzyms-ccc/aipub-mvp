"""AIPub 中心化信任锚（PKI）与证书吊销列表（CRL）。

信任模型：
  根私钥（离线保管）→ 签发出版方公钥证书（trust/certs/*.json）
  根私钥 → 签名吊销列表（trust/revoked.json）
  出版方私钥 → 签名清单（aipub.json 的 signatures）

验证链：清单签名公钥 → 在有效证书中且序列号未被吊销 → 证书由根公钥签发且在有效期内
       → 清单签名由该公钥签署且出版事实未被篡改。

信任包（trust-bundle.json）只含公钥、证书与签名 CRL，私钥永不外传；
可随 registry 分发给其他组织，接收方用根公钥验签后导入。
纯标准库实现，复用 sign.py 的 RSA-2048 / SHA-256。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .manifest import write_json
from .sign import derive_public_key, sign_digest, verify_digest

ROOT_FILE = "root.json"
CRL_FILE = "revoked.json"
CERTS_DIR = "certs"
BUNDLE_FILE = "trust-bundle.json"
SERIAL_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _iso_after(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(
        timespec="seconds").replace("+00:00", "Z")


def _parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def canonical(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def key_fingerprint(pub_pem: str) -> str:
    return hashlib.sha256(pub_pem.strip().encode("utf-8")).hexdigest()


def _sign_obj(obj: dict, priv_pem: str) -> str:
    digest = hashlib.sha256(canonical(obj)).digest()
    return base64.b64encode(sign_digest(digest, priv_pem)).decode("ascii")


def _verify_obj(obj: dict, signature: str, pub_pem: str) -> bool:
    try:
        digest = hashlib.sha256(canonical(obj)).digest()
        return verify_digest(digest, base64.b64decode(signature, validate=True), pub_pem)
    except (ValueError, TypeError, KeyError):
        return False


def _body(obj: dict) -> dict:
    return {k: v for k, v in obj.items() if k != "signature"}


def load_root(trust_dir: Path) -> dict:
    p = Path(trust_dir) / ROOT_FILE
    if not p.is_file():
        raise ValueError(f"信任目录缺少 {ROOT_FILE}（先运行 aipub pki init）")
    return json.loads(p.read_text(encoding="utf-8"))


def load_crl(trust_dir: Path) -> dict:
    p = Path(trust_dir) / CRL_FILE
    if not p.is_file():
        raise ValueError(f"信任目录缺少 {CRL_FILE}")
    return json.loads(p.read_text(encoding="utf-8"))


def load_certs(trust_dir: Path) -> list[dict]:
    d = Path(trust_dir) / CERTS_DIR
    if not d.is_dir():
        return []
    out = []
    for f in sorted(d.glob("*.json")):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            out.append({"serial": f.stem, "_corrupt": True})
    return out


def pki_init(trust_dir: Path, root_priv: str, issuer: str,
             days: int = 3650, force: bool = False) -> dict:
    """建立根信任锚与空吊销列表；根公钥由私钥派生自证。"""
    trust_dir = Path(trust_dir)
    root_path = trust_dir / ROOT_FILE
    if root_path.exists() and not force:
        raise ValueError(f"{root_path} 已存在（--force 覆盖）")
    pub_pem = derive_public_key(root_priv)
    root = {
        "issuer": issuer,
        "public_key": pub_pem.strip(),
        "key_fingerprint": key_fingerprint(pub_pem),
        "created_at": now_iso(),
        "not_after": _iso_after(days),
    }
    root["signature"] = _sign_obj(_body(root), root_priv)
    crl = {
        "entries": [],
        "signed_by": root["key_fingerprint"],
        "updated_at": now_iso(),
    }
    crl["signature"] = _sign_obj(_body(crl), root_priv)
    write_json(root_path, root)
    write_json(trust_dir / CRL_FILE, crl)
    (trust_dir / CERTS_DIR).mkdir(parents=True, exist_ok=True)
    return root


def pki_issue(trust_dir: Path, root_priv: str, subject: str, pub_pem: str,
              days: int = 365, serial: str | None = None) -> dict:
    """用根私钥给出版方公钥签发证书。"""
    root = load_root(trust_dir)
    if not _verify_obj(_body(root), root.get("signature", ""), root["public_key"]):
        raise ValueError("根信任锚自签名无效")
    if root["public_key"].strip() != derive_public_key(root_priv).strip():
        raise ValueError("提供的根私钥与信任锚公钥不匹配")
    crl = load_crl(trust_dir)
    if not _verify_obj(_body(crl), crl.get("signature", ""), root["public_key"]):
        raise ValueError("吊销列表签名无效，拒绝签发")
    serial = serial or "AIPUB-" + secrets.token_hex(4).upper()
    if not SERIAL_RE.match(serial):
        raise ValueError(f"证书序列号非法: {serial!r}")
    cert_path = Path(trust_dir) / CERTS_DIR / f"{serial}.json"
    if cert_path.exists():
        raise ValueError(f"序列号 {serial} 已签发")
    cert = {
        "serial": serial,
        "subject": subject,
        "public_key": pub_pem.strip(),
        "key_fingerprint": key_fingerprint(pub_pem),
        "issuer": root["issuer"],
        "issuer_fingerprint": root["key_fingerprint"],
        "issued_at": now_iso(),
        "not_before": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(
            timespec="seconds").replace("+00:00", "Z"),
        "not_after": _iso_after(days),
    }
    cert["signature"] = _sign_obj(_body(cert), root_priv)
    write_json(cert_path, cert)
    return cert


def pki_revoke(trust_dir: Path, root_priv: str, serial: str, reason: str) -> dict:
    """把序列号写入吊销列表并由根私钥重签 CRL。"""
    root = load_root(trust_dir)
    if root["public_key"].strip() != derive_public_key(root_priv).strip():
        raise ValueError("提供的根私钥与信任锚公钥不匹配")
    crl = load_crl(trust_dir)
    if not _verify_obj(_body(crl), crl.get("signature", ""), root["public_key"]):
        raise ValueError("现有吊销列表签名无效，拒绝修改")
    certs = {c.get("serial"): c for c in load_certs(trust_dir)}
    if serial not in certs:
        raise ValueError(f"证书 {serial} 不存在")
    if any(e.get("serial") == serial for e in crl["entries"]):
        raise ValueError(f"证书 {serial} 已在吊销列表中")
    crl["entries"].append({
        "serial": serial,
        "subject": certs[serial].get("subject", ""),
        "reason": reason or "未说明",
        "revoked_at": now_iso(),
    })
    crl["updated_at"] = now_iso()
    crl["signed_by"] = root["key_fingerprint"]
    crl["signature"] = _sign_obj(_body(crl), root_priv)
    write_json(Path(trust_dir) / CRL_FILE, crl)
    return crl


def pki_check(trust_dir: Path, pub_pem: str, at: datetime | None = None) -> list[str]:
    """校验某公钥是否持有有效、未吊销的出版方证书。返回问题列表。"""
    at = at or datetime.now(timezone.utc)
    try:
        root = load_root(trust_dir)
        crl = load_crl(trust_dir)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        return [f"信任目录损坏: {exc}"]
    problems = []
    if not _verify_obj(_body(root), root.get("signature", ""), root["public_key"]):
        problems.append("根信任锚自签名无效")
    if at > _parse_iso(root.get("not_after", "1970-01-01T00:00:00Z")):
        problems.append("根信任锚已过期")
    if not _verify_obj(_body(crl), crl.get("signature", ""), root["public_key"]):
        problems.append("吊销列表签名无效（可能被篡改）")
    if crl.get("signed_by") != root.get("key_fingerprint"):
        problems.append("吊销列表的签发者与根锚不匹配")
    fp = key_fingerprint(pub_pem)
    matches = [c for c in load_certs(trust_dir) if c.get("key_fingerprint") == fp]
    if not matches:
        problems.append(f"公钥 {fp[:12]}… 无有效 PKI 证书（未由根锚签发）")
        return problems
    revoked = {e.get("serial") for e in crl.get("entries", [])}
    for c in matches:
        errs = []
        if c.get("_corrupt"):
            errs.append("证书文件损坏")
        elif not _verify_obj(_body(c), c.get("signature", ""), root["public_key"]):
            errs.append(f"证书 {c.get('serial')} 签发签名无效")
        elif c.get("issuer_fingerprint") != root.get("key_fingerprint"):
            errs.append(f"证书 {c.get('serial')} 签发者不匹配")
        elif c.get("serial") in revoked:
            errs.append(f"证书 {c.get('serial')} 已被吊销")
        elif not (_parse_iso(c["not_before"]) <= at <= _parse_iso(c["not_after"])):
            errs.append(f"证书 {c.get('serial')} 不在有效期内")
        if not errs:
            return problems  # 至少一条有效证书即通过，但根锚/CRL 级问题不能吞掉
        problems.extend(errs)
    return problems


def verify_publication(manifest: dict, trust_dir: Path) -> list[str]:
    """校验出版物的清单签名是否全部来自有效、未吊销的 PKI 证书。"""
    sigs = manifest.get("signatures") or []
    if not sigs:
        return ["出版物无 RSA 签名，无法满足 PKI 信任链"]
    problems = []
    for i, s in enumerate(sigs):
        if not isinstance(s, dict) or not s.get("public_key"):
            problems.append(f"signatures[{i}] 缺少公钥")
            continue
        for p in pki_check(trust_dir, s["public_key"]):
            problems.append(f"signatures[{i}]（{s.get('signer', '?')}）: {p}")
    return problems


# ── 跨组织信任包分发 ──
def export_bundle(trust_dir: Path, root_priv: str) -> dict:
    """导出可分发的信任包（仅公钥/证书/签名 CRL；用根私钥签名自证完整性）。"""
    root = load_root(trust_dir)
    crl = load_crl(trust_dir)
    if root["public_key"].strip() != derive_public_key(root_priv).strip():
        raise ValueError("根私钥与信任锚公钥不匹配")
    bundle = {
        "format": "aipub-trust-bundle/1",
        "root": root,
        "crl": crl,
        "certs": [c for c in load_certs(trust_dir) if not c.get("_corrupt")],
        "exported_at": now_iso(),
    }
    payload = {k: v for k, v in bundle.items()
               if k not in ("bundle_sha256", "signature")}
    bundle["bundle_sha256"] = hashlib.sha256(canonical(payload)).hexdigest()
    bundle["signature"] = _sign_obj({"bundle_sha256": bundle["bundle_sha256"]}, root_priv)
    return bundle


def import_bundle(bundle: dict, trust_dir: Path, root_pub: str) -> list[str]:
    """校验并导入外部信任包；返回问题列表（空 = 导入成功）。"""
    problems = []
    if not isinstance(bundle, dict) or bundle.get("format") != "aipub-trust-bundle/1":
        return ["信任包格式非法"]
    root = bundle.get("root") or {}
    if root.get("public_key", "").strip() != root_pub.strip():
        return ["信任包根公钥与本地信任锚不一致（拒绝导入）"]
    if key_fingerprint(root_pub) != root.get("key_fingerprint"):
        problems.append("信任包根指纹与根公钥不符")
    if not _verify_obj(_body(root), root.get("signature", ""), root_pub):
        problems.append("信任包根锚自签名无效")
    payload = {k: v for k, v in bundle.items()
               if k not in ("bundle_sha256", "signature")}
    if bundle.get("bundle_sha256") != hashlib.sha256(canonical(payload)).hexdigest():
        problems.append("信任包内容哈希不匹配（传输损坏或被改）")
    if not _verify_obj({"bundle_sha256": bundle.get("bundle_sha256")},
                       bundle.get("signature", ""), root_pub):
        problems.append("信任包根签名无效")
    crl = bundle.get("crl") or {}
    if not _verify_obj(_body(crl), crl.get("signature", ""), root_pub):
        problems.append("信任包吊销列表签名无效")
    certs = bundle.get("certs") or []
    if not isinstance(certs, list):
        return ["信任包 certs 字段非法"]
    for c in certs:
        if c.get("_corrupt") or not _verify_obj(_body(c), c.get("signature", ""), root_pub):
            problems.append(f"证书 {c.get('serial', '?')} 签发签名无效")
    if problems:
        return problems
    # 全部验签通过后才落盘
    trust_dir = Path(trust_dir)
    (trust_dir / CERTS_DIR).mkdir(parents=True, exist_ok=True)
    write_json(trust_dir / ROOT_FILE, root)
    write_json(trust_dir / CRL_FILE, crl)
    for c in certs:
        serial = str(c.get("serial", ""))
        if SERIAL_RE.match(serial):
            write_json(trust_dir / CERTS_DIR / f"{serial}.json", c)
    return []
