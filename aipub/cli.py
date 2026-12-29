"""aipub CLI — 把 AI 产物出版成 AIPub 格式。"""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

from .manifest import (
    ID_RE,
    PUBLICATION_TYPES,
    ManifestError,
    bump_version,
    citation,
    csl_json,
    load_manifest,
    make_id,
    slugify,
    validate,
    write_json,
)
from . import audit, pki
from .serve import register_identity, run_server
from .sign import derive_public_key, keygen, sign_manifest, verify_manifest
from .tls import self_signed_cert

DEFAULT_PUBLISHER = "local"


def _write_manifest(root: Path, manifest: dict,
                    keep_signatures: bool = False) -> None:
    """写回清单；任何非 sign 的内容变更都使旧签名失效，避免残留假签名。"""
    if not keep_signatures and manifest.pop("signatures", None):
        print("提示: 清单内容已变更，旧非对称签名失效，请用 aipub sign 重新签署")
    write_json(root / "aipub.json", manifest)


def _read_lock(root: Path) -> list:
    lock_path = root / "aipub.lock"
    if not lock_path.is_file():
        return []
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def cmd_init(args) -> int:
    name = args.name or input("出版物名称（英文 slug）: ").strip() or "untitled"
    slug = slugify(name)
    root = Path(args.dir).resolve() / slug
    if root.exists():
        print(f"已存在: {root}")
        return 1
    (root / "content").mkdir(parents=True)
    manifest = {
        "format": "aipub/1",
        "id": make_id(args.publisher, slug),
        "title": name,
        "type": args.type,
        "version": "0.1.0",
        "status": "draft",
        "authors": [
            {"role": "author", "human": "", "ai": "", "contribution": None}
        ],
        "generated": [],
        "cited_as": "",
    }
    _write_manifest(root, manifest)
    write_json(root / "aipub.lock", [])
    print(f"已初始化: {root}")
    print("下一步: 编辑 aipub.json（作者 human 必填）→ aipub publish " + str(root))
    return 0


def cmd_publish(args) -> int:
    root = Path(args.path).resolve()
    if not (root / "aipub.json").is_file():
        raise ManifestError(f"不是出版物目录（缺 aipub.json）: {root}")
    manifest = load_manifest(root / "aipub.json")
    problems = validate(manifest, base=root)
    if problems:
        print("校验未通过:")
        for p in problems:
            print(f"  - {p}")
        return 1
    if manifest.get("status") == "retracted":
        print("错误: 已撤回出版物不可再出版（撤回不删除，记录永久保留）")
        return 1
    lock = _read_lock(root)
    if args.model:
        prompt_hash = hashlib.sha256(
            (args.prompt or "").encode("utf-8")
        ).hexdigest()[:16]
        # 同一模型 + 同一 prompt 指纹视为同一生成收据，避免重复 publish 撑大锁
        if not any(
            c.get("model") == args.model and c.get("prompt_sha256") == prompt_hash
            for c in lock
        ):
            lock.append(
                {
                    "model": args.model,
                    "date": datetime.now(timezone.utc)
                    .isoformat(timespec="seconds")
                    .replace("+00:00", "Z"),
                    "prompt_sha256": prompt_hash,
                    "tools": args.tools or [],
                }
            )
            manifest.setdefault("generated", []).append(lock[-1])
            write_json(root / "aipub.lock", lock)
    elif not lock:
        print(
            "错误: 出版物进入 published 必须有生成溯源记录——"
            "请用 --model 记录本次生成的模型"
        )
        return 1
    if manifest.get("status") == "published":
        manifest["version"] = bump_version(
            manifest["version"], minor=args.minor, major=args.major
        )
    manifest["status"] = "published"
    manifest["cited_as"] = citation(manifest)
    _write_manifest(root, manifest)
    cert_path = root / "CERTIFICATE.md"
    cert_path.write_text(_render_certificate(manifest), encoding="utf-8")
    print(f"已出版: {manifest['id']} v{manifest['version']}")
    print()
    print(manifest["cited_as"])
    print()
    print(f"出版证书已生成: {cert_path}（交付著作人）")
    return 0


def cmd_cite(args) -> int:
    root = Path(args.path).resolve()
    manifest = load_manifest(root / "aipub.json")
    problems = validate(manifest, base=root)
    for p in problems:
        print(f"警告: {p}", file=sys.stderr)
    if args.json:
        print(json.dumps(csl_json(manifest), ensure_ascii=False, indent=2))
    else:
        print(manifest.get("cited_as") or citation(manifest))
    return 0


def cmd_verify(args) -> int:
    root = Path(args.path).resolve()
    manifest = load_manifest(root / "aipub.json")
    problems = validate(manifest, base=root)
    if manifest.get("status") == "published":
        if not _read_lock(root):
            problems.append("status=published 但溯源锁为空")
        if manifest.get("cited_as") != citation(manifest):
            problems.append("cited_as 与当前清单不一致（版本已变化）")
    trusted = None
    if getattr(args, "trusted_key", None):
        trusted = Path(args.trusted_key).read_text(encoding="utf-8")
    trust_dir = getattr(args, "trust_dir", None)
    # 有 PKI 信任链时，可信公钥由根签发的证书决定，不再与出版方公钥直接比对
    sig_problems = verify_manifest(manifest, None if trust_dir else trusted)
    pki_problems: list[str] = []
    if trust_dir:
        root = pki.load_root(Path(trust_dir))
        if trusted and root["public_key"].strip() != trusted.strip():
            pki_problems.append("--trusted-key 与 --trust-dir 的根公钥不一致")
        pki_problems.extend(pki.verify_publication(manifest, Path(trust_dir)))
    print(
        f"校验 {manifest.get('id', '?')} v{manifest.get('version', '?')}"
        f" [{manifest.get('status', '?')}]"
    )
    sigs = manifest.get("signatures") or []
    if sigs:
        print(f"非对称签名: {len(sigs)} 条" +
              ("（全部有效）" if not sig_problems else "（存在无效签名）"))
    else:
        print("非对称签名: 无（仅本地清单/注册表级信任链，建议 keygen + sign）")
    if trust_dir:
        print("PKI 信任链: " + ("有效（根签发且未吊销）" if not pki_problems
                            else "存在无效/吊销证书"))
    problems.extend(sig_problems)
    problems.extend(pki_problems)
    if problems:
        print("发现问题:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("全部通过")
    return 0


def cmd_keygen(args) -> int:
    """生成出版方 RSA 密钥对（本地保存，私钥绝不外传）。"""
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    priv_path, pub_path = out / "aipub-private.pem", out / "aipub-public.pem"
    if priv_path.exists() and not args.force:
        print(f"错误: {priv_path} 已存在（--force 覆盖）")
        return 1
    priv_pem, pub_pem = keygen(args.bits)
    priv_path.write_text(priv_pem, encoding="utf-8")
    pub_path.write_text(pub_pem, encoding="utf-8")
    try:
        import os
        os.chmod(priv_path, 0o600)
    except OSError:
        pass
    print(f"已生成 RSA-{args.bits} 密钥对:")
    print(f"  私钥（保密）: {priv_path}")
    print(f"  公钥（公开）: {pub_path}")
    return 0


def cmd_sign(args) -> int:
    """用出版方私钥给出版物清单签名。"""
    root = Path(args.path).resolve()
    manifest = load_manifest(root / "aipub.json")
    problems = validate(manifest, base=root)
    if problems:
        print("清单校验失败，无法签名:", "; ".join(problems))
        return 1
    priv_pem = Path(args.key).read_text(encoding="utf-8")
    entry = sign_manifest(manifest, priv_pem, args.signer)
    sigs = [s for s in (manifest.get("signatures") or [])
            if not (s.get("public_key", "").strip() == entry["public_key"].strip()
                    and s.get("signer") == args.signer)]
    sigs.append(entry)
    manifest["signatures"] = sigs
    _write_manifest(root, manifest, keep_signatures=True)
    print(f"已签名: {manifest['id']} v{manifest['version']}  签署人 {args.signer}")
    print(f"  指纹: {entry['fingerprint']}")
    return 0


def cmd_index(args) -> int:
    base = Path(args.path).resolve()
    rows = []
    for mf in sorted(base.glob("*/aipub.json")):
        try:
            m = load_manifest(mf)
            rows.append(
                (
                    m.get("id", "?"),
                    m.get("version", "?"),
                    m.get("status", "?"),
                    m.get("title", ""),
                )
            )
        except ManifestError:
            continue
    if not rows:
        print("（无出版物）")
        return 0
    width = max(len(r[0]) for r in rows)
    for r in rows:
        print(f"{r[0]:<{width}}  v{r[1]}  [{r[2]}]  {r[3]}")
    return 0


def cmd_certify(args) -> int:
    """出版方给模型身份签发访问认证。"""
    root = Path(args.path).resolve()
    manifest = load_manifest(root / "aipub.json")
    problems = validate(manifest, base=root)
    if problems:
        for p in problems:
            print(f"校验未通过: {p}")
        return 1
    if manifest.get("status") == "retracted":
        print("错误: 已撤回出版物不接受新认证")
        return 1
    certs = manifest.setdefault("certifications", [])
    for c in certs:
        if c.get("model") == args.model and c.get("identity") == args.identity:
            print(f"该模型已获认证: {args.model} / {args.identity}")
            return 0
    m = ID_RE.match(manifest["id"])
    certs.append(
        {
            "model": args.model,
            "identity": args.identity,
            "granted_at": datetime.now(timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z"),
            "granted_by": m.group(1) if m else "unknown",
            "note": args.note or "",
        }
    )
    _write_manifest(root, manifest)
    print(f"已认证: {args.model}（身份 {args.identity}）→ {manifest['id']}")
    return 0


def cmd_call(args) -> int:
    """认证模型调用出版物：每身份首次调用计 1 实力值，重复调用不膨胀。"""
    root = Path(args.path).resolve()
    manifest = load_manifest(root / "aipub.json")
    problems = validate(manifest, base=root)
    if problems:
        for p in problems:
            print(f"校验未通过: {p}")
        return 1
    if manifest.get("status") == "retracted":
        print("错误: 已撤回出版物不提供调用（记录保留）")
        return 1
    certs = manifest.get("certifications") or []
    if not any(
        c.get("model") == args.model and c.get("identity") == args.identity
        for c in certs
    ):
        print(
            f"错误: {args.model}（{args.identity}）未获认证，"
            f"无法调用 {manifest['id']}"
        )
        return 1
    called = manifest.setdefault("called_by", [])
    if args.identity in called:
        print(f"{args.identity} 已贡献过实力值（不重复计值）")
        return 0
    called.append(args.identity)
    manifest["power"] = int(manifest.get("power", 0)) + 1
    _write_manifest(root, manifest)
    print(f"{args.model}（{args.identity}）调用成功，实力值 → {manifest['power']}")
    return 0


def cmd_rank(args) -> int:
    """按实力值降序列出出版物。"""
    base = Path(args.path).resolve()
    rows = []
    for mf in sorted(base.glob("*/aipub.json")):
        try:
            m = load_manifest(mf)
            rows.append(
                (
                    int(m.get("power", 0)),
                    m.get("id", "?"),
                    m.get("version", "?"),
                    m.get("status", "?"),
                    m.get("title", ""),
                )
            )
        except ManifestError:
            continue
    if not rows:
        print("（无出版物）")
        return 0
    rows.sort(key=lambda r: (-r[0], r[1]))
    print(f"{'实力值':>4}  {'编号':<34}  v版本  [状态]  标题")
    for power, pid, ver, status, title in rows:
        print(f"{power:>4}  {pid:<34}  v{ver}  [{status}]  {title}")
    return 0


def cmd_register_identity(args) -> int:
    """把模型身份登记进注册表（身份识别 v0.1 形态）。"""
    try:
        entry = register_identity(
            Path(args.workspace), args.model, args.owner, args.alias
        )
    except ValueError as e:
        print(f"错误: {e}")
        return 1
    print(
        f"已登记模型身份: {entry['model']}（属主 {entry['owner']}，"
        f"ASCII 别名 {entry['ascii_alias']}）@ {args.workspace}"
    )
    return 0


def cmd_serve(args) -> int:
    """启动 agent 访问模式：出版物作为可查询知识节点。"""
    root = Path(args.path).resolve()
    if not (root / "aipub.json").is_file():
        raise ManifestError(f"不是出版物目录（缺 aipub.json）: {root}")
    try:
        run_server(
            root, Path(args.workspace).resolve(), args.port,
            host=args.host, tls_cert=args.tls_cert, tls_key=args.tls_key,
            audit_log=Path(args.audit_log).resolve() if args.audit_log else None,
            trust_dir=Path(args.trust_dir).resolve() if args.trust_dir else None,
        )
    except (ValueError, OSError) as exc:
        print(f"错误: {exc}")
        return 1
    return 0


# ── PKI / 信任分发 / TLS / 审计 ──
def cmd_pki(args) -> int:
    td = Path(args.trust_dir).resolve()
    root_priv = (Path(args.root_key).read_text(encoding="utf-8")
                 if getattr(args, "root_key", None) else "")
    try:
        if args.pki_cmd == "init":
            root = pki.pki_init(td, root_priv, args.issuer, args.days, args.force)
            print(f"已建立根信任锚: {root['issuer']}  指纹 {root['key_fingerprint'][:16]}…")
            print(f"  信任目录: {td}")
        elif args.pki_cmd == "issue":
            pub = Path(args.pubkey).read_text(encoding="utf-8")
            cert = pki.pki_issue(td, root_priv, args.subject, pub, args.days, args.serial)
            print(f"已签发出版方证书: {cert['serial']}  {cert['subject']}"
                  f"  有效期至 {cert['not_after'][:10]}")
        elif args.pki_cmd == "revoke":
            crl = pki.pki_revoke(td, root_priv, args.serial, args.reason or "未说明")
            print(f"已吊销 {args.serial}；CRL 现有 {len(crl['entries'])} 条，已由根私钥重签")
        elif args.pki_cmd == "status":
            root = pki.load_root(td)
            crl = pki.load_crl(td)
            certs = pki.load_certs(td)
            root_ok = pki._verify_obj(pki._body(root), root.get("signature", ""), root["public_key"])
            crl_ok = pki._verify_obj(pki._body(crl), crl.get("signature", ""), root["public_key"])
            print(f"根锚: {root['issuer']}  指纹 {root['key_fingerprint'][:16]}…  "
                  f"自签{'有效' if root_ok else '无效'}")
            print(f"CRL : {len(crl['entries'])} 条吊销  "
                  f"签名{'有效' if crl_ok else '无效'}")
            for c in certs:
                ok = pki._verify_obj(pki._body(c), c.get("signature", ""), root["public_key"])
                revoked = any(e.get("serial") == c.get("serial") for e in crl["entries"])
                print(f"  证书 {c.get('serial')}  {c.get('subject')}  "
                      f"签发{'有效' if ok else '无效'}  "
                      f"{'已吊销' if revoked else '正常'}")
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"错误: {exc}")
        return 1
    return 0


def cmd_trust(args) -> int:
    try:
        if args.trust_cmd == "export":
            bundle = pki.export_bundle(
                Path(args.trust_dir).resolve(),
                Path(args.root_key).read_text(encoding="utf-8"),
            )
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            write_json(out, bundle)
            print(f"已导出信任包: {out}（{len(bundle['certs'])} 张证书，"
                  f"{len(bundle['crl']['entries'])} 条吊销，不含任何私钥）")
        elif args.trust_cmd == "import":
            bundle = json.loads(Path(args.bundle).read_text(encoding="utf-8"))
            root_pub = Path(args.root_pub).read_text(encoding="utf-8")
            problems = pki.import_bundle(bundle, Path(args.trust_dir).resolve(), root_pub)
            if problems:
                print("信任包校验失败:")
                for p in problems:
                    print(f"  - {p}")
                return 1
            print(f"已导入信任包到 {args.trust_dir}（根签名 / CRL / 证书全部验签通过）")
        elif args.trust_cmd == "publish":
            reg = Path(args.registry).resolve()
            reg.mkdir(parents=True, exist_ok=True)
            dst = reg / pki.BUNDLE_FILE
            dst.write_bytes(Path(args.bundle).read_bytes())
            print(f"信任包已随 registry 发布: {dst}")
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"错误: {exc}")
        return 1
    return 0


def cmd_tls_cert(args) -> int:
    """生成自签 TLS 证书（纯标准库 DER + RSA）。"""
    import os
    out = Path(args.out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    key_path, crt_path = out / "server.key", out / "server.crt"
    if (key_path.exists() or crt_path.exists()) and not args.force:
        print("错误: server.key / server.crt 已存在（--force 覆盖）")
        return 1
    priv_pem, _ = keygen(args.bits)
    cert_pem = self_signed_cert(priv_pem, cn=args.cn, days=args.days,
                                sans=tuple(args.san))
    key_path.write_text(priv_pem, encoding="utf-8")
    crt_path.write_text(cert_pem, encoding="utf-8")
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    print(f"已生成自签 TLS 证书: {crt_path}")
    print(f"  私钥（保密）: {key_path}")
    print(f"  SAN: {', '.join(args.san)}  有效期 {args.days} 天")
    print("  自签证书仅供私有部署/测试；公网部署请换 CA 签发的证书")
    return 0


def cmd_audit(args) -> int:
    log = Path(args.log).resolve() if args.log else (Path(args.path).resolve() / "audit.jsonl")
    ok, count, problems, stats = audit.verify(log)
    print(f"审计日志: {log}")
    print(f"  事件数: {count}  哈希链: {'完整' if ok else '损坏'}")
    if count:
        print(f"  时间范围: {stats['first_ts']} → {stats['last_ts']}")
        print("  状态分布: " + ", ".join(f"{k}={v}" for k, v in sorted(stats["statuses"].items())))
    if problems:
        print("发现问题:")
        for p in problems[:20]:
            print(f"  - {p}")
        return 1
    return 0


def cmd_portal(args) -> int:
    """启动 Web 投稿台（客户浏览器自持密钥，两阶段签名）。"""
    from .web import run_portal
    srv = run_portal(
        workspace=Path(args.workspace).resolve(),
        trust_dir=Path(args.trust_dir).resolve(),
        root_priv=Path(args.root_key).resolve(),
        port=args.port, host=args.host, publisher=args.publisher,
        tls_cert=args.tls_cert, tls_key=args.tls_key,
        publisher_review_token=getattr(args, "publisher_review_token", None),
        publisher_review_auto=getattr(args, "publisher_review_auto", False),
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n投稿台已停止")
    finally:
        srv.server_close()
    return 0


def cmd_portal_review(args) -> int:
    """出版社二次复审（本地执行）：通过后才允许著作人签名出证。"""
    from .web import Portal
    portal = Portal(
        Path(args.workspace).resolve(), Path(args.trust_dir).resolve(),
        Path(args.root_key).resolve(),
    )
    r = portal.publisher_review(
        args.job_id, note=args.note or "", gaps=args.gaps or "",
        decision="rejected" if args.reject else "approved",
    )
    print(f"出版社复审: {r['review_id']}  {r['decision']}  任务 {r['job_id']}")
    print(f"  意见: {r['note']}")
    print(f"  新清单指纹: {r['fingerprint']}")
    return 0


def new_review_id(existing: set[str] | None = None) -> str:
    """AI 审校编号：每次唯一，格式 AI-REV-YYYYMMDDHHMMSS-XXXX。"""
    existing = existing or set()
    while True:
        rid = (
            "AI-REV-"
            + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            + "-"
            + secrets.token_hex(2).upper()
        )
        if rid not in existing:
            return rid


def cmd_review(args) -> int:
    """AI 审校：每次分配唯一编号、留痕为主；approved 可将 draft→reviewed。"""
    root = Path(args.path).resolve()
    if not (root / "aipub.json").is_file():
        raise ManifestError(f"不是出版物目录（缺 aipub.json）: {root}")
    manifest = load_manifest(root / "aipub.json")
    problems = validate(manifest, base=root)
    if problems:
        for p in problems:
            print(f"校验未通过: {p}")
        return 1
    if manifest.get("status") == "retracted":
        print("已撤回出版物不可再审校")
        return 1
    decision = "rejected" if args.reject else "approved"
    reviews = manifest.setdefault("reviews", [])
    used = {r.get("editor") for r in reviews if isinstance(r, dict)}
    editor = args.editor or new_review_id(used)
    reviews.append(
        {
            "editor": editor,
            "kind": "ai",
            "reviewer": args.reviewer or "小w",
            "date": datetime.now(timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z"),
            "note": args.note or "",
            "decision": decision,
        }
    )
    if decision == "approved" and manifest["status"] == "draft":
        manifest["status"] = "reviewed"
        outcome = "通过审校 → reviewed"
    elif decision == "approved":
        outcome = f"通过审校（保持 {manifest['status']}）"
    else:
        outcome = "驳回留痕（保持原状态）"
    _write_manifest(root, manifest)
    print(f"审校编号: {editor}  {outcome}")
    return 0


def cmd_review_list(args) -> int:
    """审校历史。"""
    root = Path(args.path).resolve()
    manifest = load_manifest(root / "aipub.json")
    reviews = manifest.get("reviews") or []
    print(f"{manifest.get('id', '?')} [{manifest.get('status', '?')}]")
    if not reviews:
        print("（无审校记录）")
        return 0
    for r in reviews:
        mark = "✅" if r.get("decision") == "approved" else "❌"
        print(f"{mark} {r.get('editor')} ({r.get('date', '?')[:10]})"
              f" {r.get('decision')}  {r.get('note', '')}")
    return 0


def _render_certificate(manifest: dict) -> str:
    """赛博朋克出版证书：知识产权凭证 + 访问钥匙（可发现、可知内容）。"""
    import hashlib

    cert_id = manifest["id"]
    fingerprint = hashlib.sha256(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    gen = (manifest.get("generated") or [{}])[0]
    pub_date = (gen.get("date") or "?")[:10]
    license_ = manifest.get("license", "CC-by-4.0")
    abstract = manifest.get("abstract") or "（无摘要，见 registry 文本层）"
    power = manifest.get("power", 0)

    lines = [
        "![3D 证书视觉](certificate-3d.png)",
        "",
        "██╗  ██╗ ██████╗ ██╗███╗   ██╗ ██████╗ ███╗   ██╗███████╗",
        "██║  ██║██╔═══██╗██║████╗  ██║██╔════██╗████╗  ██║██╔════╝",
        "███████║██║   ██║██║██╔██╗ ██║██║    ██║██╔██╗ ██║███████╗",
        "██╔══██║██║   ██║██║██║╚██╗██║██║ ███╗██║██║╚██╗██║╚════██║",
        "██║  ██║╚██████╔╝██║██║ ╚████║╚██████╔╝██║ ╚████║███████║",
        "╚═╝  ╚═╝ ╚═════╝ ╚═╝╚═╝  ╚═══╝ ╚═════╝ ╚═╝  ╚═══╝╚══════╝",
        "",
        "// PUBLICATION CERTIFICATE · AI WORLD EDITION",
        f"// fingerprint: {fingerprint}  ·  issued: {pub_date}",
        "",
        "┌──────────────────────────────────────────────────────────┐",
        "│  编号 / PERMANENT ID                                     │",
        f"│    {cert_id}",
        "├──────────────────────────────────────────────────────────┤",
        f"│  标题 / TITLE    {manifest['title']}",
        f"│  类型 / TYPE     {manifest['type']}    版本 v{manifest['version']}",
        f"│  状态 / STATUS   {manifest['status']}",
        "└──────────────────────────────────────────────────────────┘",
        "",
        "▓▓▓ 知识产权 / INTELLECTUAL PROPERTY ▓▓▓",
        f"  授权协议：{license_}；著作人身份以 AI 世界昵称与密钥绑定为准。",
        "  人机协作署名（著作人 / 责任主体 + AI 合著者）：",
    ]
    for a in manifest.get("authors", []):
        human = a.get("human") or "?"
        ai = a.get("ai")
        if ai:
            contrib = a.get("contribution")
            pct = f"  贡献占比 {int(contrib*100)}%" if contrib else ""
            lines.append(f"    ● {human}（著作人 / 责任主体）× {ai}（AI 合著者）{pct}")
        else:
            lines.append(f"    ● {human}（著作人 / 责任主体）")
    ident = manifest.get("identity") or {}
    if ident:
        lines.append(
            f"  AI 世界身份卡：{ident.get('nickname', '?')} ↔ 密钥 {ident.get('key_fingerprint', '?')}"
            f"（卡指纹 {str(ident.get('card_fingerprint', '?'))[:16]}…）"
        )
    lines += [
        f"  生成溯源：{gen.get('model', '?')} @ {pub_date}"
        f"（prompt 指纹 {gen.get('prompt_sha256', '?')[:16]}…）",
        "  溯源记录入锁，不可篡改；撤回不删除，全记录留存。",
        "",
        "▓▓▓ 把关记录 / GATEKEEPING ▓▓▓",
    ]
    reviews = manifest.get("reviews") or []
    if reviews:
        for r in reviews:
            mark = "✔" if r.get("decision") == "approved" else "✘"
            lines.append(
                f"  {mark} {r.get('editor')} 审校{r.get('decision')}"
                f"（{r.get('date', '?')[:10]}）{r.get('note', '')}"
            )
    else:
        lines.append("  （未经审校直接出版）")
    lines += [
        "",
        "▓▓▓ 访问钥匙 / ACCESS KEY ▓▓▓",
        f"  发现句柄：  {cert_id}",
        "  查找方式：  aipub lookup <编号> --registry <registry 仓库>",
        "  内容速览：",
    ]
    for ln in abstract.splitlines() or [abstract]:
        lines.append(f"    │ {ln}")
    lines += [
        "  调用方式（AI 端，须携带认证身份）：",
        "    GET /content?pages=N-M     按页段局部取用",
        "    GET /search?q=关键词        检索",
        "    GET /download             永久 403（AI 世界不提供下载）",
        "",
        f"  实力值 / POWER：{power} 次认证模型调用",
        "",
        "┌──────────────────────────────────────────────────────────┐",
        "│  本证书即钥匙：持有它，任何人/AI 均可经上述句柄找到本出版物，  │",
        "│  知其内容、按协议引用（cited_as）。原件由出版方本地持有。      │",
        "└──────────────────────────────────────────────────────────┘",
        "",
        f"> 引用串：{manifest.get('cited_as') or citation(manifest)}",
        "",
        "  3D 证书：`aipub cert3d` 生成六面 3D 证书（certificate-3d.gltf），",
        "  数学符号 + 内容驱动图案，持有 3D 查看器可全方位查看。",
        "",
        "─── AIPub // AI ERA PUBLISHING // 证书由协议自动生成 ───",
    ]
    return "\n".join(lines) + "\n"


def cmd_certificate(args) -> int:
    """出版证书：交付给著作人的出版凭证（publish 时自动生成）。"""
    root = Path(args.path).resolve()
    manifest = load_manifest(root / "aipub.json")
    problems = validate(manifest, base=root)
    for p in problems:
        print(f"警告: {p}", file=sys.stderr)
    cert_md = root / "CERTIFICATE.md"
    cert_md.write_text(_render_certificate(manifest), encoding="utf-8")
    print(cert_md.read_text(encoding="utf-8"))
    return 0


def cmd_sync(args) -> int:
    """把出版物注册到中心化 registry（发现层）。"""
    root = Path(args.path).resolve()
    manifest = load_manifest(root / "aipub.json")
    problems = validate(manifest, base=root)
    if problems:
        for p in problems:
            print(f"校验未通过: {p}")
        return 1
    reg = Path(args.registry).resolve()
    reg.mkdir(parents=True, exist_ok=True)
    reg_file = reg / "registry.json"
    entries = []
    if reg_file.is_file():
        try:
            loaded = json.loads(reg_file.read_text(encoding="utf-8"))
            entries = loaded if isinstance(loaded, list) else []
        except json.JSONDecodeError:
            entries = []
    if manifest.get("status") == "retracted":
        if not args.force:
            print("出版物已撤回；用 --force 可在 registry 中标记撤回状态（不删除）")
            return 1
        for e in entries:
            if e.get("id") == manifest["id"]:
                e["status"] = "retracted"
                write_json(reg_file, entries)
                print(f"已在 registry 标记撤回: {manifest['id']}")
                return 0
        print("registry 中无此编号，撤回状态无需注册")
        return 0
    if manifest.get("status") != "published":
        print(f"错误: 仅 published 出版物可注册到发现层，当前为 {manifest['status']}")
        return 1
    existing = [e for e in entries if e.get("id") != manifest["id"]]
    if any(e.get("id") == manifest["id"] for e in entries) and not args.force:
        print(f"已在 registry: {manifest['id']}（如内容变化请用 --force）")
        return 0
    entries = existing
    text_files = sorted(
        f.relative_to(root).as_posix()
        for f in (root / "content").glob("*")
        if f.is_file() and f.suffix.lower() in {".md", ".txt", ".json", ".csv"}
    )
    entries.append(
        {
            "id": manifest["id"],
            "title": manifest["title"],
            "type": manifest["type"],
            "version": manifest["version"],
            "status": manifest["status"],
            "power": manifest.get("power", 0),
            "cited_as": manifest.get("cited_as") or citation(manifest),
            "text_files": text_files,
            "synced_at": datetime.now(timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z"),
        }
    )
    write_json(reg_file, entries)
    print(f"已注册到 registry: {manifest['id']}")
    print(f"  文本层: {len(text_files)} 个文件（任何 AI 克隆 registry 即可读）")
    return 0


def cmd_lookup(args) -> int:
    """AI 端：按编号查 registry（发现层）。"""
    reg_file = Path(args.registry) / "registry.json"
    if not reg_file.is_file():
        print("registry 为空")
        return 1
    try:
        entries = json.loads(reg_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        entries = []
    hit = [e for e in entries if e.get("id") == args.id]
    if not hit:
        print(f"registry 中无此编号: {args.id}")
        return 1
    for e in hit:
        flag = "  ⚠ 已撤回（记录保留）" if e.get("status") == "retracted" else ""
        print(f"{e['id']}  v{e['version']}  [{e['status']}]  "
              f"实力值 {e.get('power', 0)}{flag}")
        print(f"  标题: {e['title']}")
        print(f"  引用: {e.get('cited_as', '')}")
        print(f"  文本层: {', '.join(e.get('text_files', [])) or '（无）'}")
    return 0


def cmd_cert3d(args) -> int:
    """3D 出版证书：六面 glTF，数学符号 + 内容驱动图案，AI 可读底层。"""
    from .cert3d import generate
    root = Path(args.path).resolve()
    manifest = load_manifest(root / "aipub.json")
    problems = validate(manifest, base=root)
    if problems:
        for p in problems:
            print(f"校验未通过: {p}")
        return 1
    out = root / "certificate-3d.gltf"
    generate(manifest, out)
    # 复审与签名后重渲染文本证书，确保著作人昵称与两级审校记录同步入证
    (root / "CERTIFICATE.md").write_text(_render_certificate(manifest), encoding="utf-8")
    print(f"3D 证书已生成: {out}")
    print("  六面：正面(编号指纹) / 背面(标题) / 左面(署名) / 右面(溯源把关)")
    print("  顶面(引用钥匙) / 底面(实力值) —— 图案由内容哈希驱动，每本独一无二")
    print("  AI 通道：glTF JSON 内嵌出版物完整记录，读 extras.publication 即识别内容")
    return 0


def cmd_cert_html(args) -> int:
    """导出离线可打开的独立 3D 证书 HTML（file:// 双击即看，不依赖投稿台）。"""
    from .cert_html import write_standalone
    targets = []
    for raw in getattr(args, "path", None) or []:
        p = Path(raw).resolve()
        if p.is_dir():
            gltf = p / "certificate-3d.gltf"
        elif p.is_file():
            gltf = p
        else:
            gltf = Path(".").resolve() / "examples" / raw / "certificate-3d.gltf"
        if not gltf.is_file():
            print(f"未找到 3D 证书：{gltf}")
            return 1
        targets.append(gltf)
    if not targets:
        print("请指定出版物目录或 slug")
        return 1
    out = Path(args.out).resolve() if getattr(args, "out", None) else \
        targets[0].with_name("CERTIFICATE-3D.html")
    write_standalone(targets, out, "AIPub 3D 证书（离线）")
    print(f"离线 3D 证书网页已生成：{out}")
    print("  可直接双击或用 file:// 在浏览器打开；← → / 右下角箭头切换证书，无网络依赖")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="aipub",
        description="AIPub — AI 时代出版协议 CLI（把 AI 产物出版成带编号的记录）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="初始化一个新出版物")
    p_init.add_argument("name", nargs="?", help="出版物名称（英文 slug）")
    p_init.add_argument("--publisher", default=DEFAULT_PUBLISHER,
                        help="出版方命名空间（默认 local）")
    p_init.add_argument("--dir", default=".", help="输出父目录")
    p_init.add_argument("--type", default="article",
                        choices=list(PUBLICATION_TYPES))
    p_init.set_defaults(func=cmd_init)

    p_pub = sub.add_parser("publish", help="出版当前版本（校验+编号+引用）")
    p_pub.add_argument("path", nargs="?", default=".",
                       help="出版物目录（默认当前目录）")
    p_pub.add_argument("--model", help="生成该版本的模型名（写入溯源锁）")
    p_pub.add_argument("--prompt", help="生成提示词（只存哈希，不存原文）")
    p_pub.add_argument("--tools", nargs="*", help="生成过程使用的工具")
    p_pub.add_argument("--minor", action="store_true", help="次版本号 +1")
    p_pub.add_argument("--major", action="store_true", help="主版本号 +1")
    p_pub.set_defaults(func=cmd_publish)

    p_cite = sub.add_parser("cite", help="输出引用串")
    p_cite.add_argument("path", nargs="?", default=".")
    p_cite.add_argument("--json", action="store_true", help="输出 CSL-JSON")
    p_cite.set_defaults(func=cmd_cite)

    p_ver = sub.add_parser("verify", help="校验出版物完整性（含签名与 PKI 信任链）")
    p_ver.add_argument("path", nargs="?", default=".")
    p_ver.add_argument("--trusted-key", help="只接受该公钥 PEM 的签名（信任锚）")
    p_ver.add_argument("--trust-dir", help="PKI 信任目录（校验签发链、有效期与吊销）")
    p_ver.set_defaults(func=cmd_verify)

    p_key = sub.add_parser("keygen", help="生成出版方 RSA 密钥对")
    p_key.add_argument("--out", default=".", help="密钥输出目录（默认当前目录）")
    p_key.add_argument("--bits", type=int, default=2048, help="RSA 位数（默认 2048）")
    p_key.add_argument("--force", action="store_true", help="覆盖已有密钥")
    p_key.set_defaults(func=cmd_keygen)

    p_sign = sub.add_parser("sign", help="用私钥给清单签名（防篡改与归属证明）")
    p_sign.add_argument("path", nargs="?", default=".")
    p_sign.add_argument("--key", required=True, help="私钥 PEM 路径")
    p_sign.add_argument("--signer", required=True, help="签署人（真人/出版方）")
    p_sign.set_defaults(func=cmd_sign)

    p_idx = sub.add_parser("index", help="列出目录下所有出版物")
    p_idx.add_argument("path", nargs="?", default=".")
    p_idx.set_defaults(func=cmd_index)

    p_rank = sub.add_parser("rank", help="按实力值排名列出出版物")
    p_rank.add_argument("path", nargs="?", default=".")
    p_rank.set_defaults(func=cmd_rank)

    p_cert = sub.add_parser(
        "certify", help="给模型身份签发访问认证（出版方动作）"
    )
    p_cert.add_argument("path", nargs="?", default=".")
    p_cert.add_argument("--model", required=True, help="被认证的模型名")
    p_cert.add_argument("--identity", required=True, help="模型身份标识")
    p_cert.add_argument("--note", help="备注")
    p_cert.set_defaults(func=cmd_certify)

    p_call = sub.add_parser(
        "call",
        help="模型调用出版物（须先认证；每身份首次调用计 1 实力值）",
    )
    p_call.add_argument("path", nargs="?", default=".")
    p_call.add_argument("--model", required=True)
    p_call.add_argument("--identity", required=True)
    p_call.set_defaults(func=cmd_call)

    p_reg = sub.add_parser(
        "register-identity", help="登记模型身份到注册表（身份识别）"
    )
    p_reg.add_argument("--model", required=True, help="模型名")
    p_reg.add_argument("--owner", required=True, help="属主（真人）")
    p_reg.add_argument("--workspace", default=".",
                       help="注册表所在目录（默认当前目录）")
    p_reg.add_argument("--alias", help="调用头使用的 ASCII 别名（非 ASCII 模型名自动生成）")
    p_reg.set_defaults(func=cmd_register_identity)

    p_cert = sub.add_parser(
        "certificate", help="出版证书（交付著作人的出版凭证）"
    )
    p_cert.add_argument("path", nargs="?", default=".")
    p_cert.set_defaults(func=cmd_certificate)

    p_c3d = sub.add_parser(
        "cert3d", help="生成 3D 出版证书（六面 glTF，内容驱动图案）"
    )
    p_c3d.add_argument("path", nargs="?", default=".")
    p_c3d.set_defaults(func=cmd_cert3d)

    p_html = sub.add_parser(
        "cert-html", help="导出独立 3D 证书 HTML（file:// 离线可打开，可多本合并）"
    )
    p_html.add_argument("path", nargs="+", help="出版物目录、glTF 文件或 slug")
    p_html.add_argument("--out", help="输出 HTML 路径（默认 <目录>/CERTIFICATE-3D.html）")
    p_html.set_defaults(func=cmd_cert_html)

    p_sync = sub.add_parser(
        "sync", help="把出版物注册到中心化 registry（发现层）"
    )
    p_sync.add_argument("path", nargs="?", default=".")
    p_sync.add_argument("--registry", default="registry",
                        help="registry 目录（默认 ./registry）")
    p_sync.add_argument("--force", action="store_true",
                        help="已存在时更新")
    p_sync.set_defaults(func=cmd_sync)

    p_look = sub.add_parser("lookup", help="按编号查 registry（AI 端发现）")
    p_look.add_argument("id", help="出版物编号 aipub://出版方/名称")
    p_look.add_argument("--registry", default="registry")
    p_look.set_defaults(func=cmd_lookup)

    p_rev = sub.add_parser(
        "review", help="AI 审校（自动分配唯一编号，留痕为主）"
    )
    p_rev.add_argument("path", nargs="?", default=".")
    p_rev.add_argument("--editor", help="审校编号（不传则自动分配 AI-REV-...）")
    p_rev.add_argument("--reviewer", default="小w", help="执行审校的 AI 标识")
    p_rev.add_argument("--note", help="审校意见")
    p_rev.add_argument("--reject", action="store_true", help="驳回留痕（不改已出版状态）")
    p_rev.set_defaults(func=cmd_review)

    p_rl = sub.add_parser("review-list", help="审校历史")
    p_rl.add_argument("path", nargs="?", default=".")
    p_rl.set_defaults(func=cmd_review_list)

    p_serve = sub.add_parser(
        "serve", help="启动 agent 访问模式（出版物作为可查询知识节点）"
    )
    p_serve.add_argument("path", nargs="?", default=".")
    p_serve.add_argument("--workspace", default=".",
                        help="身份注册表所在目录")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--host", default="127.0.0.1",
                        help="监听地址（非本机地址必须启用 TLS）")
    p_serve.add_argument("--tls-cert", help="TLS 证书 PEM 路径")
    p_serve.add_argument("--tls-key", help="TLS 私钥 PEM 路径")
    p_serve.add_argument("--audit-log", help="审计日志路径（默认 workspace/audit.jsonl）")
    p_serve.add_argument("--trust-dir", help="PKI 信任目录（实时校验证书与吊销）")
    p_serve.set_defaults(func=cmd_serve)

    p_pki = sub.add_parser("pki", help="根信任锚 / 出版方证书签发与吊销")
    pki_sub = p_pki.add_subparsers(dest="pki_cmd", required=True)
    p_pki_init = pki_sub.add_parser("init", help="建立根信任锚与空吊销列表")
    p_pki_init.add_argument("--trust-dir", required=True)
    p_pki_init.add_argument("--root-key", required=True, help="根私钥 PEM")
    p_pki_init.add_argument("--issuer", required=True, help="根签发者名称")
    p_pki_init.add_argument("--days", type=int, default=3650)
    p_pki_init.add_argument("--force", action="store_true")
    p_pki_init.set_defaults(func=cmd_pki)
    p_pki_issue = pki_sub.add_parser("issue", help="用根私钥签发出版方公钥证书")
    p_pki_issue.add_argument("--trust-dir", required=True)
    p_pki_issue.add_argument("--root-key", required=True)
    p_pki_issue.add_argument("--subject", required=True, help="出版方/真人名称")
    p_pki_issue.add_argument("--pubkey", required=True, help="出版方公钥 PEM")
    p_pki_issue.add_argument("--days", type=int, default=365)
    p_pki_issue.add_argument("--serial", help="指定证书序列号")
    p_pki_issue.set_defaults(func=cmd_pki)
    p_pki_rev = pki_sub.add_parser("revoke", help="吊销出版方证书并重签 CRL")
    p_pki_rev.add_argument("--trust-dir", required=True)
    p_pki_rev.add_argument("--root-key", required=True)
    p_pki_rev.add_argument("--serial", required=True)
    p_pki_rev.add_argument("--reason", required=True)
    p_pki_rev.set_defaults(func=cmd_pki)
    p_pki_st = pki_sub.add_parser("status", help="查看根锚、证书与吊销状态")
    p_pki_st.add_argument("--trust-dir", required=True)
    p_pki_st.set_defaults(func=cmd_pki)

    p_trust = sub.add_parser("trust", help="跨组织信任包分发（仅公钥与 CRL）")
    trust_sub = p_trust.add_subparsers(dest="trust_cmd", required=True)
    p_t_exp = trust_sub.add_parser("export", help="导出带根签名的信任包")
    p_t_exp.add_argument("--trust-dir", required=True)
    p_t_exp.add_argument("--root-key", required=True)
    p_t_exp.add_argument("--out", required=True)
    p_t_exp.set_defaults(func=cmd_trust)
    p_t_imp = trust_sub.add_parser("import", help="验签并导入外部信任包")
    p_t_imp.add_argument("--bundle", required=True)
    p_t_imp.add_argument("--trust-dir", required=True)
    p_t_imp.add_argument("--root-pub", required=True, help="本地固定的根公钥 PEM")
    p_t_imp.set_defaults(func=cmd_trust)
    p_t_pub = trust_sub.add_parser("publish", help="把信任包发布到 registry 目录")
    p_t_pub.add_argument("--bundle", required=True)
    p_t_pub.add_argument("--registry", default="registry")
    p_t_pub.set_defaults(func=cmd_trust)

    p_tls = sub.add_parser("tls-cert", help="生成纯标准库自签 X.509 v3 TLS 证书")
    p_tls.add_argument("--out-dir", required=True)
    p_tls.add_argument("--cn", default="localhost")
    p_tls.add_argument("--days", type=int, default=365)
    p_tls.add_argument("--bits", type=int, default=2048)
    p_tls.add_argument("--san", nargs="*", default=["localhost", "127.0.0.1"])
    p_tls.add_argument("--force", action="store_true")
    p_tls.set_defaults(func=cmd_tls_cert)

    p_aud = sub.add_parser("audit", help="校验 agent 服务审计日志哈希链")
    p_aud.add_argument("path", nargs="?", default=".")
    p_aud.add_argument("--log", help="审计日志路径（默认 <path>/audit.jsonl）")
    p_aud.set_defaults(func=cmd_audit)

    p_port = sub.add_parser("portal", help="启动 Web 投稿台（客户自持密钥 + AI 审校）")
    p_port.add_argument("--host", default="127.0.0.1")
    p_port.add_argument("--port", type=int, default=8788)
    p_port.add_argument("--workspace", default=".", help="出版物/registry 所在目录")
    p_port.add_argument("--trust-dir", default="trust", help="PKI 信任目录")
    p_port.add_argument("--root-key", default=str(Path.home() / ".aipub" / "root-private.pem"),
                        help="根私钥 PEM（仅用于签发出版方证书，不进仓库）")
    p_port.add_argument("--publisher", default="AIPub", help="出版社命名空间")
    p_port.add_argument("--tls-cert", help="TLS 证书 PEM（非本机监听必填）")
    p_port.add_argument("--tls-key", help="TLS 私钥 PEM（非本机监听必填）")
    p_port.add_argument("--publisher-review-token",
                        help="可选：允许持此令牌的协助 AI 自动完成出版社形式复审；默认仅本地 CLI 复审")
    p_port.add_argument("--publisher-review-auto", action="store_true",
                        help="由出版社 AI 在 /api/submit 时自动完成二次形式复审（独立 AI-REV 编号，全程无需人工值守）")
    p_port.set_defaults(func=cmd_portal)

    p_prev = sub.add_parser("portal-review", help="出版社二次复审（本地闸门，通过后著作人才能签名出证）")
    p_prev.add_argument("job_id", help="投稿任务编号")
    p_prev.add_argument("--note", help="复审意见（默认生成形式复审意见）")
    p_prev.add_argument("--gaps", help="复审发现的缺口")
    p_prev.add_argument("--reject", action="store_true", help="驳回该投稿")
    p_prev.add_argument("--workspace", default=".")
    p_prev.add_argument("--trust-dir", default="trust")
    p_prev.add_argument("--root-key", default=str(Path.home() / ".aipub" / "root-private.pem"))
    p_prev.set_defaults(func=cmd_portal_review)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ManifestError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
