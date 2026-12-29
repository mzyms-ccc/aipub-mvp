"""AIPub Web 投稿台：客户在浏览器自持密钥，出版社自动审校/签发/出证。

两阶段签名保证「客户自持密钥」真实成立：
  1) POST /api/submit  客户提交内容 + 公钥，服务端完成 publish + AI 审校，返回最终待签清单
  2) POST /api/sign    浏览器用本地私钥对最终清单签名后回传，服务端验签 → PKI 签发 → 3D 证书 → registry

复用 aipub 既有协议内核（manifest / cli / sign / pki / audit），不另起一套规则。
零第三方依赖。
"""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import re
import secrets
import shutil
import ssl
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import audit, extract, identity, pki, sign
from .cli import new_review_id
from .serve import RateLimiter
from .manifest import PUBLICATION_TYPES, SLUG_RE, load_manifest, validate, write_json

PORTAL_HTML = Path(__file__).parent / "web" / "portal.html"
MAX_BODY = 2_500_000          # 请求体上限（正文 2MB）
MAX_EXTRACT = 8_000_000       # 文件文本层提取请求上限（原件留本地）
MAX_CONTENT = 2_000_000       # 正文上限
MAX_JSON = 16384              # 普通 JSON 请求上限
CATALOG_TOP = 100             # 本社出版物只展示实力值前 100
SLUG_SAFE = re.compile(r"^[a-z0-9][a-z0-9-]{0,48}$")
# 客户端/智能体名不得冒充底层大模型名（例如「星辰超级智能体」≠ hy4 / deepseek v4.1）
CLIENT_NAME_RE = re.compile(
    r"(智能体|助手|客户端|工作台|工作区|\bagent\b|\bbot\b|\bclient\b|\bworkbuddy\b|\bcopilot\b)",
    re.I,
)
MODEL_SPLIT_RE = re.compile(r"[,，、+]+")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def normalize_model_name(raw) -> str:
    """校验并规范化底层大模型名；可并列多个，拒绝客户端/智能体名。"""
    model = str(raw or "").strip()[:120]
    if not model:
        raise PortalError(
            "请填写实际生成内容的大模型名（如 hy4、deepseek v4.1），不要填客户端/智能体名"
        )
    parts = [p.strip() for p in MODEL_SPLIT_RE.split(model) if p.strip()]
    if not parts:
        raise PortalError("大模型名不能为空")
    for part in parts:
        if CLIENT_NAME_RE.search(part):
            raise PortalError(
                f"「{part}」是客户端/智能体名称，不是底层大模型名；"
                "请填实际模型（如 hy4、deepseek v4.1），客户端名另填「客户端/智能体名」可选字段"
            )
        if len(part) > 80:
            raise PortalError("单个大模型名不能超过 80 字符")
    return "、".join(parts)


class PortalError(ValueError):
    """投稿业务错误，映射为 400。"""


class Portal:
    """投稿台业务状态（线程安全）。"""

    def __init__(self, workspace: Path, trust_dir: Path, root_priv: Path,
                 publisher: str = "AIPub", industry: str = "AIPub",
                 publisher_review_token: str | None = None,
                 publisher_review_auto: bool = False):
        self.workspace = Path(workspace).resolve()
        self.trust_dir = Path(trust_dir).resolve()
        self.root_priv = Path(root_priv).resolve()
        self.publisher = publisher
        self.industry = industry
        self.publisher_review_token = publisher_review_token
        # 出版社 AI 自动二次复审：形式与元数据核验 + 独立编号，非内容同行评议
        self.publisher_review_auto = bool(publisher_review_auto)
        self.examples = self.workspace / "examples"
        self.registry = self.workspace / "registry"
        self.submissions = self.workspace / "submissions"
        self.audit_log = self.workspace / "audit.jsonl"
        for d in (self.examples, self.registry, self.submissions):
            d.mkdir(parents=True, exist_ok=True)
        self.jobs: dict[str, dict] = {}
        self.identity_file = self.submissions / "identity-cards.jsonl"
        self.used_cards: set[str] = set()
        if self.identity_file.is_file():
            for line in self.identity_file.read_text(encoding="utf-8").splitlines():
                try:
                    self.used_cards.add(json.loads(line)["card_fingerprint"])
                except (ValueError, KeyError):
                    continue
        self._lock = threading.Lock()
        self._seq = 0

    def _log(self, event: str, status: int, detail: str = ""):
        with self._lock:
            self._seq += 1
            audit.append(self.audit_log, {
                "seq": self._seq,
                "ts": now_iso(),
                "event": event,
                "status": status,
                "detail": detail[:300],
            })

    def config(self) -> dict:
        root = pki.load_root(self.trust_dir)
        crl = pki.load_crl(self.trust_dir)
        certs = pki.load_certs(self.trust_dir)
        catalog = []
        reg_file = self.registry / "registry.json"
        if reg_file.is_file():
            try:
                catalog = json.loads(reg_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                catalog = []
        return {
            "publisher": self.publisher,
            "root_fingerprint": root.get("key_fingerprint", ""),
            "root_issuer": root.get("issuer", ""),
            "valid_certs": len(certs) - len(crl.get("entries", [])),
            "revoked": len(crl.get("entries", [])),
            "publisher_display": self.industry,
            "types": list(PUBLICATION_TYPES),
            "identity_ttl_days": identity.TTL_DAYS,
            "extract_formats": sorted(extract.EXTRACT_FORMATS),
            "catalog_top": CATALOG_TOP,
            "total_catalog": len([e for e in catalog if isinstance(e, dict)]),
            "publisher_review_auto": bool(self.publisher_review_token or self.publisher_review_auto),
            "catalog": [
                {"id": e.get("id"), "title": e.get("title"),
                 "cited_as": e.get("cited_as"), "version": e.get("version"),
                 "power": int(e.get("power") or 0)}
                for e in sorted(
                    (e for e in catalog if isinstance(e, dict)),
                    key=lambda e: (int(e.get("power") or 0),
                                   str(e.get("synced_at") or "")),
                    reverse=True,
                )[:CATALOG_TOP]
            ],
        }

    def _nickname_for_key(self, key_fp: str, card_fp: str = "") -> str:
        """查该公钥指纹此前绑定过的昵称（身份卡与已签发的出版方证书）。"""
        if self.identity_file.is_file():
            for line in self.identity_file.read_text(encoding="utf-8").splitlines():
                try:
                    rec = json.loads(line)
                    if rec.get("card_fingerprint") == card_fp:
                        continue
                    fp = rec.get("key_fingerprint") or ""
                    if fp and (fp == key_fp or key_fp.startswith(fp) or fp.startswith(key_fp)):
                        return str(rec.get("nickname") or "")
                except (ValueError, AttributeError):
                    continue
        for c in pki.load_certs(self.trust_dir):
            fp = str(c.get("key_fingerprint") or "")
            if fp and (fp == key_fp or key_fp.startswith(fp) or fp.startswith(key_fp)):
                return str(c.get("subject") or "")
        return ""

    def _ai_review_note(self, manifest: dict, content_text: str) -> str:
        """出版方复审意见：在著作人 AI 初级审校与认证基础上核对形式与元数据。"""
        chars = len(content_text.strip())
        paras = len([p for p in content_text.split("\n\n") if p.strip()])
        gaps = []
        if chars < 200:
            gaps.append(f"正文仅 {chars} 字，篇幅偏短")
        if not manifest.get("abstract"):
            gaps.append("未填写简介")
        if not manifest.get("keywords"):
            gaps.append("未填写关键词")
        tail = ("；缺口：" + "、".join(gaps)) if gaps else "；元数据与引用串一致"
        ident = manifest.get("identity") or {}
        pre = manifest.get("author_precheck") or {}
        return (f"出版社形式复审（非内容同行评议；内容初级审校与认证由著作人 AI "
                f"{pre.get('model', '?')} 完成）：正文 {chars} 字 / {paras} 段，"
                f"AI 世界昵称 {manifest['authors'][0]['human']} 已与密钥 "
                f"{ident.get('key_fingerprint', '?')} 自签绑定，生成溯源已入锁"
                f"{tail}。形式与元数据通过。")

    def submit(self, data: dict) -> dict:
        """阶段一：接收投稿，完成 publish 与 AI 审校，返回待签清单。"""
        for k in ("slug", "title", "content_text", "public_key_pem", "identity_card"):
            if not data.get(k):
                raise PortalError(f"缺少必填字段: {k}")
        slug = str(data["slug"]).strip()
        if not SLUG_SAFE.match(slug):
            raise PortalError("slug 须为小写字母/数字/连字符，且以字母或数字开头")
        title = str(data["title"]).strip()[:160]
        title_en = str(data.get("title_en") or "").strip()[:160]
        pub_type = data.get("type") or "book"
        if pub_type not in PUBLICATION_TYPES:
            raise PortalError(f"类型须为 {', '.join(PUBLICATION_TYPES)}")
        content_text = str(data["content_text"])
        if not content_text.strip():
            raise PortalError("正文不能为空")
        if len(content_text.encode("utf-8")) > MAX_CONTENT:
            raise PortalError("正文超出 2MB 上限")
        pub_pem = str(data["public_key_pem"]).strip()
        try:
            n, _ = sign.parse_public_key(pub_pem)
        except (ValueError, IndexError) as exc:
            raise PortalError(f"公钥格式无效: {exc}") from exc
        if n.bit_length() < 2048:
            raise PortalError("RSA 公钥须至少 2048 位")

        # 昵称 ↔ 密钥绑定：客户端自签身份卡，服务端只验签不代签
        card = data["identity_card"]
        card_problems = identity.verify(card, expected_pub=pub_pem)
        if card_problems:
            raise PortalError("身份卡校验失败: " + "; ".join(card_problems))
        card_fp = identity.fingerprint(card)
        signer = card["nickname"].strip()
        # 一把密钥只对应一个 AI 世界昵称：同浏览器换人须重置密钥，防止署名串号
        bound_nick = self._nickname_for_key(card["key_fingerprint"], card_fp)
        if bound_nick and bound_nick != signer:
            raise PortalError(
                f"该密钥已绑定昵称「{bound_nick}」，不能再用「{signer}」署名；"
                "请先点「重置密钥」生成属于自己的独立私钥"
            )
        if data.get("signer") and str(data["signer"]).strip() != signer:
            raise PortalError("签署人须与身份卡昵称一致（AI 世界不写真名）")
        if data.get("human") and str(data["human"]).strip() != signer:
            raise PortalError("署名须与身份卡昵称一致（AI 世界不写真名）")
        with self._lock:
            if card_fp in self.used_cards:
                raise PortalError("身份卡已使用，请重新绑定昵称与密钥")
        # 申报底层大模型名（如 hy4、deepseek v4.1），不填客户端/智能体名；不预设「小w」
        model = normalize_model_name(data.get("generated_model"))
        if model == signer:
            raise PortalError("大模型名不能与 AI 世界昵称相同")
        model_source = str(data.get("generated_model_source") or "author_ai_self_report").strip()
        if model_source not in ("author_ai_self_report", "author_manual"):
            raise PortalError("大模型来源须为协助 AI 自报或著作人手填")
        client_name = str(data.get("client_name") or "").strip()[:80]
        # 著作人 AI 初级审校与认证：由著作人侧 AI 出具，出版社核验留痕
        pre = data.get("precheck")
        if not isinstance(pre, dict):
            raise PortalError("缺少著作人 AI 初级审校与认证（precheck）")
        pre_model = normalize_model_name(pre.get("model") or model)
        if pre_model != model:
            raise PortalError("初级审校申报的大模型名须与著作人申报一致")
        pre_note = str(pre.get("note") or "").strip()[:2000]
        if not pre_note:
            raise PortalError("著作人 AI 初级审校意见不能为空")
        pre_gaps = str(pre.get("gaps") or "").strip()[:1000]
        if pre.get("certified") is not True:
            raise PortalError("著作人 AI 须确认完成内容认证")
        clean_authors = [{"human": signer, "ai": model, "contribution": 1.0}]
        keywords = data.get("keywords") or []
        if isinstance(keywords, str):
            keywords = [k.strip() for k in re.split(r"[,，\s]+", keywords) if k.strip()]
        if not isinstance(keywords, list):
            raise PortalError("keywords 须为数组")
        keywords = [str(k).strip()[:40] for k in keywords if str(k).strip()][:12]
        prompt = str(data.get("prompt") or "").strip()[:1000]
        source_format = str(data.get("source_format") or "markdown").strip()[:40]

        final_dir = self.examples / slug
        if final_dir.exists():
            raise PortalError(f"编号 aipub://{self.publisher}/{slug} 已存在，请换一个 slug")

        job_id = secrets.token_hex(8)
        root = self.submissions / job_id / slug
        (root / "content").mkdir(parents=True, exist_ok=True)
        m = {
            "format": "aipub/1",
            "id": f"aipub://{self.publisher}/{slug}",
            "title": title,
            "title_en": title_en,
            "type": pub_type,
            "version": "0.1.0",
            "status": "draft",
            "authors": clean_authors,
            "client_name": client_name,
            "model_source": model_source,
            "identity": {
                "format": identity.FORMAT,
                "nickname": signer,
                "key_fingerprint": card["key_fingerprint"],
                "card_fingerprint": card_fp,
                "bound_at": card["created_at"],
                "expires_at": card["expires_at"],
            },
            "source_format": source_format,
            "generated": [],
            "cited_as": "",
            "abstract": str(data.get("abstract") or "").strip()[:2000],
            "keywords": keywords,
            "license": str(data.get("license") or "CC-by-4.0").strip()[:60],
            "author_precheck": {
                "stage": "primary", "model": model, "model_source": model_source,
                "identity": signer, "note": pre_note, "gaps": pre_gaps,
                "certified": True, "date": now_iso(),
            },
            "reviews": [],
        }
        write_json(root / "aipub.json", m)
        (root / "content" / "manuscript.md").write_text(content_text, encoding="utf-8")

        from . import cli
        rc = cli.cmd_publish(type("A", (), {
            "path": str(root), "model": model, "prompt": prompt,
            "tools": ["web-portal"], "minor": False, "major": False,
        })())
        if rc != 0:
            raise PortalError("出版校验未通过，请检查清单字段")
        m = load_manifest(root / "aipub.json")
        used_ids = {r.get("editor") for r in m["reviews"]}
        primary_rid = new_review_id(used_ids); used_ids.add(primary_rid)
        m["reviews"].append({
            "editor": primary_rid, "kind": "author_ai", "stage": "primary",
            "reviewer": model, "date": now_iso(), "note": pre_note,
            "gaps": pre_gaps, "certified": True, "decision": "approved",
        })
        write_json(root / "aipub.json", m)
        problems = validate(m, base=root)
        if problems:
            raise PortalError("初级审校后校验失败: " + "; ".join(problems))

        # 出版社二次复审是独立闸门：未通过前不得签名出证
        job = {
            "id": job_id, "slug": slug, "root": str(root),
            "public_key": pub_pem, "signer": signer,
            "content_text": content_text,
            "manifest": m, "review_id": "", "primary_review_id": primary_rid,
            "status": "awaiting_publisher_review", "created_at": now_iso(),
        }
        with self._lock:
            self.jobs[job_id] = job
            self.used_cards.add(card_fp)
            self._save_job(job)
            with self.identity_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"card_fingerprint": card_fp,
                                    "key_fingerprint": card["key_fingerprint"],
                                    "nickname": signer, "ts": now_iso()},
                                   ensure_ascii=False) + "\n")
        self._log("/api/submit", 200, job_id)
        resp = {"job_id": job_id, "status": job["status"],
                "manifest": m, "review_id": "",
                "primary_review_id": primary_rid,
                "canonical": sign.canonical_bytes(m).decode("utf-8"),
                "fingerprint": sign.fingerprint(m)}
        # 出版社 AI 自动二次复审：与著作人 AI 初审独立的编号与闸门，
        # 形式与元数据核验通过后直接放行到签名阶段，全程无需人工介入。
        if self.publisher_review_auto:
            reviewed = self.publisher_review(job_id)
            fm = load_manifest(Path(job["root"]) / "aipub.json")
            resp.update({
                "status": reviewed["status"],
                "review_id": reviewed["review_id"],
                "manifest": fm,
                "canonical": sign.canonical_bytes(fm).decode("utf-8"),
                "fingerprint": sign.fingerprint(fm),
                "publisher_review_note": reviewed.get("note", ""),
            })
        return resp

    def _marker_path(self, job_id: str) -> Path:
        return self.submissions / job_id / "publisher-review.json"

    def _state_path(self, job_id: str) -> Path:
        return self.submissions / job_id / "job.json"

    def _save_job(self, job: dict) -> None:
        """持久化投稿任务关键状态（含投稿公钥），支持服务重启后跨进程衔接。"""
        state = {
            "id": job["id"], "slug": job["slug"], "root": job["root"],
            "public_key": job.get("public_key", ""), "signer": job.get("signer", ""),
            "primary_review_id": job.get("primary_review_id", ""),
            "review_id": job.get("review_id", ""),
            "status": job.get("status", ""), "created_at": job.get("created_at", ""),
        }
        if job.get("result"):
            state["result"] = job["result"]
        p = self._state_path(job["id"])
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(p)

    def _get_job(self, job_id: str) -> dict:
        """从内存或磁盘恢复投稿任务；重启后仍保留投稿公钥与身份。"""
        job_id = str(job_id or "")
        if not job_id or "/" in job_id or "\\" in job_id or ".." in job_id:
            raise PortalError("投稿任务编号无效")
        with self._lock:
            job = self.jobs.get(job_id)
        if job:
            return job
        state_path = self._state_path(job_id)
        if state_path.is_file():
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
            except (ValueError, OSError) as exc:
                raise PortalError("投稿任务状态文件损坏") from exc
            root = Path(state["root"])
            m_path = root / "aipub.json"
            if not m_path.is_file():
                raise PortalError("投稿任务不存在或已过期")
            m = load_manifest(m_path)
            ms = root / "content" / "manuscript.md"
            job = {
                "id": job_id, "slug": state["slug"], "root": str(root),
                "public_key": str(state.get("public_key") or ""),
                "signer": str(state.get("signer") or m["authors"][0]["human"]),
                "content_text": ms.read_text(encoding="utf-8") if ms.is_file() else "",
                "manifest": m, "review_id": str(state.get("review_id") or ""),
                "primary_review_id": str(state.get("primary_review_id") or ""),
                "status": str(state.get("status") or "awaiting_publisher_review"),
                "created_at": str(state.get("created_at") or now_iso()),
            }
            if state.get("result"):
                job["result"] = state["result"]
        else:
            # 兼容旧任务：仅有 submissions/<job_id>/<slug>/aipub.json 与复审标记
            jdir = self.submissions / job_id
            manifests = sorted(jdir.glob("*/aipub.json")) if jdir.is_dir() else []
            if not manifests:
                raise PortalError("投稿任务不存在或已过期")
            root = manifests[0].parent
            m = load_manifest(root / "aipub.json")
            ms = root / "content" / "manuscript.md"
            pub = ""
            if m.get("signatures"):
                pub = str(m["signatures"][0].get("public_key") or "")
            if not pub:
                for c in pki.load_certs(self.trust_dir):
                    if c.get("subject") == m["authors"][0]["human"]:
                        pub = str(c.get("public_key") or "")
                        break
            job = {
                "id": job_id, "slug": root.name, "root": str(root),
                "public_key": pub, "signer": m["authors"][0]["human"],
                "content_text": ms.read_text(encoding="utf-8") if ms.is_file() else "",
                "manifest": m, "review_id": "",
                "primary_review_id": (m.get("reviews") or [{}])[0].get("editor", ""),
                "status": "awaiting_publisher_review", "created_at": now_iso(),
            }
        with self._lock:
            self.jobs[job_id] = job
            self._save_job(job)
        return job

    def _sync_job(self, job: dict) -> None:
        """以磁盘清单与复审标记为准，使 CLI 复审与在线服务跨进程衔接。"""
        if job["status"] == "published":
            return
        m_path = Path(job["root"]) / "aipub.json"
        if not m_path.is_file():
            return
        disk_m = load_manifest(m_path)
        disk_fp = sign.fingerprint(disk_m)
        marker = self._marker_path(job["id"])
        info = None
        if marker.is_file():
            try:
                info = json.loads(marker.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                info = None
        # 标记缺失时，以磁盘清单中的出版社复审记录兜底
        pub_reviews = [r for r in disk_m.get("reviews", [])
                       if r.get("stage") == "publisher_review"]
        if info is None and pub_reviews:
            last = pub_reviews[-1]
            info = {
                "review_id": last.get("editor", ""),
                "decision": last.get("decision", "approved"),
                "reviewer": last.get("reviewer", "AIPub AI"),
                "note": last.get("note", ""), "gaps": last.get("gaps", ""),
                "manifest_fingerprint": disk_fp,
            }
        if info is None:
            return
        if info.get("manifest_fingerprint") != disk_fp:
            raise PortalError("出版社复审与当前清单指纹不一致，请重新复审")
        rid = str(info.get("review_id") or "")
        if not any(r.get("editor") == rid and r.get("stage") == "publisher_review"
                   for r in disk_m.get("reviews", [])):
            raise PortalError("出版社复审编号与当前清单不一致，请重新复审")
        with self._lock:
            job["manifest"] = disk_m
            job["review_id"] = rid
            if info.get("decision") == "rejected":
                job["status"] = "publisher_rejected"
                job["publisher_reject_note"] = str(info.get("note") or "")
            else:
                job["status"] = "awaiting_signature"
            self._save_job(job)

    def publisher_review(self, job_id: str, note: str = "", gaps: str = "",
                         decision: str = "approved",
                         reviewer: str = "AIPub AI") -> dict:
        """出版社二次复审（独立闸门）：通过后方可由著作人私钥签名出证。"""
        job = self._get_job(job_id)
        self._sync_job(job)
        if job["status"] != "awaiting_publisher_review":
            raise PortalError(f"任务当前状态为 {job['status']}，不进行出版社复审")
        if decision not in ("approved", "rejected"):
            raise PortalError("复审结论须为 approved 或 rejected")
        m = load_manifest(Path(job["root"]) / "aipub.json")
        used_ids = {r.get("editor") for r in m.get("reviews", [])}
        rid = new_review_id(used_ids)
        review_note = str(note or "").strip()[:2000] or (
            self._ai_review_note(m, job.get("content_text", ""))
            if decision == "approved" else "出版社复审驳回"
        )
        m.setdefault("reviews", []).append({
            "editor": rid, "kind": "ai", "stage": "publisher_review",
            "reviewer": reviewer, "date": now_iso(),
            "note": review_note, "gaps": str(gaps or "").strip()[:1000],
            "decision": decision,
        })
        write_json(Path(job["root"]) / "aipub.json", m)
        marker = self._marker_path(job["id"])
        marker.parent.mkdir(parents=True, exist_ok=True)
        tmp = marker.with_name(marker.name + ".tmp")
        tmp.write_text(json.dumps({
            "review_id": rid, "decision": decision, "reviewer": reviewer,
            "note": review_note, "gaps": str(gaps or "").strip()[:1000],
            "manifest_fingerprint": sign.fingerprint(m), "ts": now_iso(),
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(marker)
        with self._lock:
            job["manifest"] = m
            job["review_id"] = rid
            job["status"] = "awaiting_signature" if decision == "approved" else "publisher_rejected"
            self._save_job(job)
        self._log("publisher-review", 200, job["id"])
        return {"job_id": job["id"], "review_id": rid, "decision": decision,
                "status": job["status"], "note": review_note,
                "fingerprint": sign.fingerprint(m)}

    def sign(self, data: dict) -> dict:
        """阶段三：验客户自持签名 → 签出版方证书 → 3D 证书 → registry。"""
        job = self._get_job(data.get("job_id"))
        self._sync_job(job)
        if job["status"] == "awaiting_publisher_review":
            raise PortalError("出版社二次复审尚未完成，暂不能签名出证")
        if job["status"] != "awaiting_signature":
            raise PortalError("该任务已完成或被驳回，无需重复签名")
        pub_pem = str(data.get("public_key") or "").strip()
        if not job.get("public_key"):
            raise PortalError("投稿公钥缺失，请重新投稿后再签名")
        if pub_pem != job["public_key"].strip():
            raise PortalError("签名公钥与投稿时不一致")
        try:
            sig = base64.b64decode(str(data["signature"]), validate=True)
        except Exception as exc:
            raise PortalError("签名 base64 无效") from exc
        manifest = job["manifest"]
        fp = sign.fingerprint(manifest)
        if data.get("fingerprint") and data["fingerprint"] != fp:
            raise PortalError("清单指纹不匹配")
        digest = hashlib.sha256(sign.canonical_bytes(manifest)).digest()
        if not sign.verify_digest(digest, sig, pub_pem):
            raise PortalError("签名验签失败：私钥与公钥不匹配或清单被篡改")

        signer = job["signer"]
        if data.get("signer") and str(data["signer"]).strip() != signer:
            raise PortalError("签署人须为身份卡绑定的昵称")
        # 仅当该公钥尚无有效出版方证书时由根私钥签发
        certs = pki.load_certs(self.trust_dir)
        if not any(c.get("public_key", "").strip() == pub_pem for c in certs):
            base_serial = "AIPUB-CERT-" + hashlib.sha256(
                pub_pem.encode("utf-8")).hexdigest()[:8].upper()
            serial = base_serial
            used = {c.get("serial") for c in certs}
            i = 1
            while serial in used:
                serial = f"{base_serial}-{i}"
                i += 1
            root_priv = self.root_priv.read_text(encoding="utf-8")
            pki.pki_issue(self.trust_dir, root_priv, signer, pub_pem, 365, serial)

        manifest = dict(manifest)
        manifest["signatures"] = [{
            "signer": signer, "public_key": pub_pem,
            "signature": base64.b64encode(sig).decode(),
            "fingerprint": fp, "signed_at": now_iso(),
        }]
        src = Path(job["root"])
        final = self.examples / job["slug"]
        if final.exists():
            raise PortalError("同名出版物已存在，无法完成归档")
        write_json(src / "aipub.json", manifest)
        pki_problems = pki.verify_publication(manifest, self.trust_dir)
        sig_problems = sign.verify_manifest(manifest)
        if pki_problems or sig_problems:
            raise PortalError("PKI 校验失败: " + "; ".join(pki_problems + sig_problems))

        shutil.move(str(src), str(final))
        from . import cert_html, cli
        cli.cmd_cert3d(type("A", (), {"path": str(final)})())
        cert_html.write_standalone(
            [final / "certificate-3d.gltf"], final / "CERTIFICATE-3D.html",
            "AIPub 3D 证书 · " + manifest["title"],
        )
        cli.cmd_sync(type("A", (), {
            "path": str(final), "registry": str(self.registry), "force": True,
        })())
        result = {
            "status": "published",
            "id": manifest["id"],
            "title": manifest["title"],
            "version": manifest["version"],
            "cited_as": manifest["cited_as"],
            "review_id": job["review_id"],
            "primary_review_id": job.get("primary_review_id", ""),
            "fingerprint": fp,
            "certificate": f"api/certificate/{job['slug']}",
            "viewer": "cert-viewer.html?cert=" + urllib.parse.quote(manifest["title"]),
            "cert_html": "api/certificate-html/" + job["slug"],
        }
        with self._lock:
            job["status"] = "published"
            job["result"] = result
            self._save_job(job)
        self._log("/api/sign", 200, result["id"])
        return result

    def status(self, job_id: str) -> dict:
        job = self._get_job(job_id)
        self._sync_job(job)
        m = job["manifest"]
        return {"job_id": job_id, "status": job["status"],
                "review_id": job.get("review_id", ""),
                "primary_review_id": job.get("primary_review_id", ""),
                "note": job.get("publisher_reject_note", ""),
                "canonical": sign.canonical_bytes(m).decode("utf-8"),
                "fingerprint": sign.fingerprint(m),
                "result": job.get("result")}

    def certificate(self, slug: str) -> dict:
        if not SLUG_SAFE.match(slug):
            raise PortalError("出版物编号无效")
        p = self.examples / slug / "certificate-3d.gltf"
        if not p.is_file():
            raise PortalError("3D 证书尚未生成")
        return json.loads(p.read_text(encoding="utf-8"))


class PortalHandler(BaseHTTPRequestHandler):
    server_version = "AIPubPortal/1"
    protocol_version = "HTTP/1.1"

    def _limit(self) -> bool:
        limiter = self.server.limiter
        allowed, retry = limiter.allow(("portal", self.client_address[0]))
        if not allowed:
            self._json(429, {"error": "提交过于频繁，请稍后再试"},
                       extra={"Retry-After": str(max(1, int(retry)))})
            return False
        return True

    def _headers(self, status: int, ctype: str, length: int,
                 extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if getattr(self.server, "use_tls", False):
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _json(self, status: int, obj: dict, extra: dict | None = None) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(body), extra)
        self.wfile.write(body)

    def _read_body(self, max_len: int) -> dict:
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise PortalError("Content-Length 无效")
        if n <= 0 or n > max_len:
            raise PortalError("请求体为空或超出上限")
        raw = self.rfile.read(n)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PortalError("JSON 解析失败") from exc
        if not isinstance(obj, dict):
            raise PortalError("请求体须为 JSON 对象")
        return obj

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/download" or path.startswith("/download/"):
            return self._json(403, {"error": "AI 世界出版物不可下载（协议永久限制）"})
        if not self._limit():
            return
        portal = self.server.portal
        try:
            if path in ("/", "/index.html"):
                body = PORTAL_HTML.read_bytes()
                self._headers(200, "text/html; charset=utf-8", len(body))
                self.wfile.write(body)
                portal._log("/", 200)
            elif path == "/api/config":
                self._json(200, portal.config())
            elif path.startswith("/api/status/"):
                self._json(200, portal.status(path.split("/")[-1]))
            elif path.startswith("/api/certificate/"):
                self._json(200, portal.certificate(path.split("/")[-1]))
            elif path.startswith("/api/certificate-html/"):
                slug = path.split("/")[-1]
                if not SLUG_SAFE.match(slug):
                    return self._json(400, {"error": "出版物编号无效"})
                p = portal.examples / slug / "CERTIFICATE-3D.html"
                if not p.is_file():
                    return self._json(404, {"error": "独立 3D 证书网页尚未生成"})
                body = p.read_bytes()
                self._headers(200, "text/html; charset=utf-8", len(body), extra={
                    "Content-Disposition": f'attachment; filename="AIPub-3D-CERT-{slug}.html"',
                })
                self.wfile.write(body)
                portal._log(path, 200)
            elif path == "/cert-viewer.html":
                p = portal.workspace / "cert-viewer.html"
                if not p.is_file():
                    return self._json(404, {"error": "证书查看器不存在"})
                body = p.read_bytes()
                self._headers(200, "text/html; charset=utf-8", len(body))
                self.wfile.write(body)
                portal._log(path, 200)
            elif path.startswith("/examples/") and path.endswith(
                    ("certificate-3d.gltf", "certificate-3d.glb", "certificate-3d.png")):
                rel = path.lstrip("/")
                target = (portal.workspace / rel).resolve()
                if not str(target).startswith(str(portal.examples.resolve()) + "\\") and \
                   not str(target).startswith(str(portal.examples.resolve()) + "/"):
                    return self._json(403, {"error": "禁止访问"})
                if not target.is_file():
                    return self._json(404, {"error": "文件不存在"})
                body = target.read_bytes()
                ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                self._headers(200, ctype, len(body))
                self.wfile.write(body)
                portal._log(path, 200)
            else:
                self._json(404, {"error": "未找到"})
        except PortalError as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:
            self._json(500, {"error": f"服务异常: {exc}"})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/download":
            return self._json(403, {"error": "AI 世界出版物不可下载"})
        if not self._limit():
            return
        portal = self.server.portal
        try:
            if path == "/api/extract":
                data = self._read_body(MAX_EXTRACT)
                try:
                    raw = base64.b64decode(str(data.get("content_b64") or ""), validate=True)
                except Exception as exc:
                    raise PortalError("文件 base64 无效") from exc
                if not raw:
                    raise PortalError("文件内容为空")
                res = extract.extract(str(data.get("filename") or ""), raw)
                if len(res["text"].encode("utf-8")) > MAX_CONTENT:
                    res["text"] = res["text"].encode("utf-8")[:MAX_CONTENT].decode("utf-8", "ignore")
                    res["warning"] = (res["warning"] + "；文本层超出 2MB 已截断").strip("；")
                portal._log("/api/extract", 200, res["format"])
                self._json(200, res)
            elif path == "/api/submit":
                data = self._read_body(MAX_BODY)
                self._json(200, portal.submit(data))
            elif path == "/api/publisher-review":
                data = self._read_body(MAX_JSON)
                if not portal.publisher_review_token or \
                        str(data.get("token") or "") != portal.publisher_review_token:
                    portal._log("/api/publisher-review", 403, "token required")
                    return self._json(403, {"error":
                        "出版社二次复审须由出版社本地执行："
                        "python -m aipub portal-review <job_id> --note '...'（或配置 --publisher-review-token）"})
                self._json(200, portal.publisher_review(
                    str(data.get("job_id") or ""),
                    note=str(data.get("note") or ""),
                    gaps=str(data.get("gaps") or ""),
                    decision=str(data.get("decision") or "approved"),
                ))
            elif path == "/api/sign":
                data = self._read_body(MAX_JSON)
                self._json(200, portal.sign(data))
            else:
                self._json(404, {"error": "未找到"})
        except PortalError as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:
            self._json(500, {"error": f"服务异常: {exc}"})

    def log_message(self, fmt, *args):
        pass


def run_portal(workspace: Path, trust_dir: Path, root_priv: Path,
               port: int = 8788, host: str = "127.0.0.1",
               publisher: str = "AIPub",
               tls_cert: str | None = None, tls_key: str | None = None,
               publisher_review_token: str | None = None,
               publisher_review_auto: bool = False) -> ThreadingHTTPServer:
    """启动 Web 投稿台；非本机监听必须启用 TLS。"""
    loopback = host in ("127.0.0.1", "localhost", "::1")
    if not loopback and not (tls_cert and tls_key):
        raise ValueError("非本机监听必须启用 TLS（--tls-cert / --tls-key）")
    portal = Portal(workspace, trust_dir, root_priv, publisher,
                    publisher_review_token=publisher_review_token,
                    publisher_review_auto=publisher_review_auto)
    srv = ThreadingHTTPServer((host, port), PortalHandler)
    srv.portal = portal
    srv.limiter = RateLimiter(30, 0.5)
    srv.use_tls = bool(tls_cert and tls_key)
    if srv.use_tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(tls_cert, tls_key)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    scheme = "https" if srv.use_tls else "http"
    print(f"AIPub Web 投稿台: {scheme}://{host}:{port}/")
    review_mode = "出版社 AI 自动复审" if portal.publisher_review_auto else (
        "令牌自动复审" if portal.publisher_review_token else "本地 CLI 复审闸门")
    print(f"复审模式: {review_mode}")
    print(f"信任锚: {trust_dir}  发现层: {portal.registry}")
    print(f"审计: {portal.audit_log}（SHA-256 哈希链）")
    return srv
