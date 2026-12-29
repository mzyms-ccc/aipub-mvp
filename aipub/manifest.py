"""AIPub 清单核心逻辑：校验、编号、版本、引用串。"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

FORMAT = "aipub/1"
PUBLICATION_TYPES = (
    "article", "book", "report", "dataset", "code", "artwork",
    "manual", "notes", "collection", "slide", "map",
    "audio", "video", "image", "letter", "course", "whitepaper",
    "poem", "diary",
)
CSL_TYPES = {
    "article": "article-journal", "book": "book", "report": "report",
    "dataset": "dataset", "code": "software", "artwork": "graphic",
    "manual": "manual", "notes": "manuscript", "collection": "book",
    "slide": "document", "map": "map", "audio": "song",
    "video": "broadcast", "image": "graphic", "letter": "manuscript",
    "course": "document", "whitepaper": "report", "poem": "poem",
    "diary": "manuscript",
}
STATUSES = ("draft", "reviewed", "published", "retracted")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
ID_RE = re.compile(r"^aipub://([^/]+)/([^/]+)$")

REQUIRED_FIELDS = {
    "format": str,
    "id": str,
    "title": str,
    "type": str,
    "version": str,
    "status": str,
    "authors": list,
    "generated": list,
}


class ManifestError(Exception):
    """清单不符合协议。"""


def write_json(path: Path, data) -> None:
    """原子写 JSON（临时文件 + os.replace），避免并发/崩溃损坏清单。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(tmp, path)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", str(name).strip().lower()).strip("-")
    if not SLUG_RE.match(slug):
        raise ManifestError(f"无效的出版物名称 {name!r}：需为小写字母/数字/连字符组合")
    return slug


def make_id(publisher: str, slug: str) -> str:
    publisher = (publisher or "").strip()
    if not publisher or re.search(r"[\s/]", publisher):
        raise ManifestError(f"无效的出版方 {publisher!r}：不能为空，不能含空格或斜杠")
    return f"aipub://{publisher}/{slug}"


def bump_version(version: str, minor: bool = False, major: bool = False) -> str:
    if not SEMVER_RE.match(version):
        raise ManifestError(f"非法版本号: {version}")
    a, b, c = (int(x) for x in version.split("."))
    if major:
        a, b, c = a + 1, 0, 0
    elif minor:
        b, c = b + 1, 0
    else:
        c += 1
    return f"{a}.{b}.{c}"


def citation(manifest: dict) -> str:
    """标准引用串：作者 (年). 标题. AIPub v版本. 编号"""
    generated = manifest.get("generated") or []
    year = generated[0].get("date", "")[:4] if generated else "n.d."
    humans = [a["human"] for a in manifest.get("authors", []) if a.get("human")]
    ais: list[str] = []
    for a in manifest.get("authors", []):
        if a.get("ai") and a["ai"] not in ais:
            ais.append(a["ai"])
    parts = humans + ais
    byline = " & ".join(parts) if parts else "匿名"
    suffix = " [已撤回]" if manifest.get("status") == "retracted" else ""
    return (
        f"{byline} ({year}). {manifest['title']}. "
        f"AIPub v{manifest['version']}. {manifest['id']}{suffix}"
    )


def csl_json(manifest: dict) -> dict:
    """CSL-JSON 机器可读引用，可直接进文献管理器。"""
    generated = manifest.get("generated") or []
    year = generated[0].get("date", "")[:4] if generated else ""
    out = {
        "id": manifest["id"],
        "type": CSL_TYPES.get(manifest.get("type"), "article-journal"),
        "title": manifest["title"],
        "author": [
            {"literal": name}
            for a in manifest.get("authors", [])
            for name in (a.get("human"), a.get("ai"))
            if name
        ],
        "version": manifest["version"],
        "URL": manifest["id"],
    }
    if year.isdigit():
        out["issued"] = {"date-parts": [[int(year)]]}
    if manifest.get("abstract"):
        out["abstract"] = manifest["abstract"]
    if manifest.get("status") == "retracted":
        out["note"] = "已撤回（记录保留）"
    return out


def load_manifest(path: Path) -> dict:
    path = Path(path)
    if not path.is_file():
        raise ManifestError(f"找不到清单文件: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ManifestError(f"清单不是合法 JSON: {e}")


def validate(manifest: dict, base: Path | None = None) -> list[str]:
    """返回问题清单；空列表 = 通过。base 提供时校验 id 与目录名一致。"""
    problems: list[str] = []
    for field, typ in REQUIRED_FIELDS.items():
        if field not in manifest:
            problems.append(f"缺少必填字段: {field}")
        elif not isinstance(manifest[field], typ):
            problems.append(f"字段 {field} 类型错误: 应为 {typ.__name__}")
    if manifest.get("format") != FORMAT:
        problems.append(f"format 必须为 {FORMAT}，当前为 {manifest.get('format')!r}")
    if not isinstance(manifest.get("title"), str) or not manifest["title"].strip():
        problems.append("title 须为非空字符串")
    if manifest.get("type") not in PUBLICATION_TYPES:
        problems.append(
            f"type 非法: {manifest.get('type')!r}（可选: {list(PUBLICATION_TYPES)}）"
        )
    if manifest.get("status") not in STATUSES:
        problems.append(
            f"status 非法: {manifest.get('status')!r}（可选: {list(STATUSES)}）"
        )
    if not SEMVER_RE.match(str(manifest.get("version", ""))):
        problems.append(
            f"version 须为 semver（如 0.1.0），当前为 {manifest.get('version')!r}"
        )
    for field in ("authors", "generated", "certifications", "reviews", "called_by"):
        if field in manifest and not isinstance(manifest[field], list):
            problems.append(f"字段 {field} 须为数组")
    if isinstance(manifest.get("authors"), list):
        if not manifest["authors"]:
            problems.append("authors 不能为空（AI 世界昵称/责任标识必填）")
        for i, a in enumerate(manifest["authors"]):
            if not isinstance(a, dict):
                problems.append(f"authors[{i}] 应为对象")
            elif not a.get("human"):
                problems.append(f"authors[{i}] 缺少 human（AI 世界昵称/责任标识必填）")
            else:
                contrib = a.get("contribution")
                if contrib is not None and (
                    not isinstance(contrib, (int, float)) or not 0 <= contrib <= 1
                ):
                    problems.append(f"authors[{i}].contribution 须在 0..1 之间")
    for field in ("certifications", "reviews"):
        for i, item in enumerate(manifest.get(field) or []):
            if not isinstance(item, dict):
                problems.append(f"{field}[{i}] 应为对象")
    for i, c in enumerate(manifest.get("certifications") or []):
        if isinstance(c, dict) and (not c.get("model") or not c.get("identity")):
            problems.append(f"certifications[{i}] 须含 model 与 identity")
    for i, r in enumerate(manifest.get("reviews") or []):
        if isinstance(r, dict):
            if not r.get("editor"):
                problems.append(f"reviews[{i}] 须含 editor（审校编号或审校人）")
            if r.get("decision") not in ("approved", "rejected"):
                problems.append(f"reviews[{i}] decision 须为 approved/rejected")
    power = manifest.get("power", 0)
    if isinstance(power, bool) or not isinstance(power, int) or power < 0:
        problems.append("power 须为非负整数")
    m = ID_RE.match(str(manifest.get("id", "")))
    if not m:
        problems.append(
            f"id 格式非法: {manifest.get('id')!r}（应为 aipub://出版方/名称）"
        )
    else:
        publisher, slug = m.group(1), m.group(2)
        if not publisher or re.search(r"[\s/]", publisher):
            problems.append(f"id 出版方非法: {publisher!r}")
        if not SLUG_RE.match(slug):
            problems.append(f"id 名称非法: {slug!r}（须为小写字母/数字/连字符）")
        if base is not None and slug != base.name:
            problems.append(
                f"id 与目录名不一致: id={slug!r} 目录={base.name!r}"
            )
    sigs = manifest.get("signatures")
    if sigs is not None:
        if not isinstance(sigs, list):
            problems.append("signatures 须为数组")
        else:
            for i, s in enumerate(sigs):
                if not isinstance(s, dict) or not all(
                    isinstance(s.get(k), str) and s.get(k)
                    for k in ("signer", "public_key", "signature")
                ):
                    problems.append(
                        f"signatures[{i}] 须含非空字符串 signer/public_key/signature"
                    )
    return problems
