"""AIPub 协议回归测试（Python 标准库 unittest，零第三方依赖）。"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import ssl
import struct
import sys
import tempfile
import threading
import unittest
import urllib.error
import zipfile
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aipub import audit, cert3d, cli, extract, identity, manifest, pki, serve, sign, tls, web  # noqa: E402


def sample_manifest(pid="aipub://demo/test-work") -> dict:
    return {
        "format": "aipub/1",
        "id": pid,
        "title": "测试出版物",
        "type": "book",
        "version": "0.1.0",
        "status": "draft",
        "authors": [{"human": "马帅", "ai": "小w", "contribution": 0.7}],
        "generated": [],
        "cited_as": "",
    }


def args(*_pos, **kw):
    class A:
        pass
    a = A()
    a.__dict__.update(kw)
    return a


def make_pub(parent: Path, m: dict | None = None) -> Path:
    m = m or sample_manifest()
    root = parent / m["id"].split("/")[-1]
    (root / "content").mkdir(parents=True)
    manifest.write_json(root / "aipub.json", m)
    manifest.write_json(root / "aipub.lock", [])
    return root


class TestManifest(unittest.TestCase):
    def test_validate_rejects_bad_types(self):
        m = sample_manifest()
        m["certifications"] = "bad"
        m["reviews"] = [{"decision": "approved"}]
        m["authors"] = [{"human": "马帅", "contribution": 1.5}]
        problems = manifest.validate(m)
        self.assertTrue(any("certifications" in p for p in problems))
        self.assertTrue(any("contribution" in p for p in problems))

    def test_validate_rejects_empty_authors_and_bad_id(self):
        m = sample_manifest("aipub://demo/BAD_SLUG")
        m["authors"] = []
        problems = manifest.validate(m)
        self.assertTrue(any("authors" in p for p in problems))
        self.assertTrue(any("id 名称非法" in p for p in problems))

    def test_citation_retracted_and_csl_type(self):
        m = sample_manifest()
        m["generated"] = [{"model": "小w", "date": "2026-12-28T10:00:00Z"}]
        m["status"] = "retracted"
        self.assertIn("[已撤回]", manifest.citation(m))
        csl = manifest.csl_json(m)
        self.assertEqual(csl["type"], "book")
        self.assertEqual(csl["issued"], {"date-parts": [[2026]]})
        self.assertIn("撤回", csl["note"])


class TestCert3D(unittest.TestCase):
    def test_gltf_six_faces_use_distinct_materials(self):
        g = json.loads(cert3d._glb(sample_manifest(), {"grid_density": 5,
                       "fractal_depth": 2, "spiral_turns": 3, "seed": 1}))
        prims = g["meshes"][0]["primitives"]
        self.assertEqual(len(prims), 6)
        self.assertEqual([p["material"] for p in prims], [0, 1, 2, 3, 4, 5])
        self.assertEqual([p["indices"] for p in prims], [2, 3, 4, 5, 6, 7])
        self.assertEqual(g["accessors"][0]["min"], [-1, -1, -1])
        self.assertEqual(g["accessors"][0]["max"], [1, 1, 1])
        self.assertEqual(len(g["images"]), 6)
        self.assertEqual(len(g["meshes"][0]["extras"]["faces"]), 6)

    def test_glb_header_and_preview_png(self):
        params = cert3d._hash_params(json.dumps(sample_manifest()))
        glb = cert3d._gltf_to_glb(cert3d._glb(sample_manifest(), params))
        magic, version, total = struct.unpack("<III", glb[:12])
        self.assertEqual(magic, 0x46546C67)
        self.assertEqual(version, 2)
        self.assertEqual(total, len(glb))
        png = cert3d.render_preview(params)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", png[16:24])
        self.assertEqual((w, h), (512, 512))


class TestCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.pub = make_pub(self.root)
        self.registry = self.root / "registry"

    def tearDown(self):
        self.tmp.cleanup()

    def _args(self, cmd, **kw):
        class A:
            pass
        a = A()
        a.__dict__.update(kw)
        return a

    def test_publish_idempotent_lock_and_retract_guard(self):
        self.assertEqual(cli.cmd_publish(self._args("publish", path=self.pub,
            model="小w", prompt="hello", tools=[], minor=False, major=False)), 0)
        m = manifest.load_manifest(self.pub / "aipub.json")
        self.assertEqual(m["status"], "published")
        self.assertEqual(m["version"], "0.1.0")
        self.assertEqual(len(m["generated"]), 1)
        self.assertTrue((self.pub / "CERTIFICATE.md").is_file())
        # 同模型 + 同 prompt 不重复追加溯源收据
        cli.cmd_publish(self._args("publish", path=self.pub, model="小w",
            prompt="hello", tools=[], minor=False, major=False))
        self.assertEqual(len(manifest.load_manifest(self.pub / "aipub.json")["generated"]), 1)
        # 撤回后不可再出版
        m["status"] = "retracted"
        manifest.write_json(self.pub / "aipub.json", m)
        self.assertEqual(cli.cmd_publish(self._args("publish", path=self.pub,
            model="小w", prompt="new", tools=[], minor=False, major=False)), 1)

    def test_sync_only_published_and_lookup_retracted(self):
        self.assertEqual(cli.cmd_sync(self._args("sync", path=self.pub,
            registry=self.registry, force=False)), 1)
        self.assertTrue(cli.cmd_publish(self._args("publish", path=self.pub,
            model="小w", prompt="p", tools=[], minor=False, major=False)) == 0)
        self.assertEqual(cli.cmd_sync(self._args("sync", path=self.pub,
            registry=self.registry, force=False)), 0)
        self.assertEqual(cli.cmd_lookup(self._args("lookup",
            id="aipub://demo/test-work", registry=self.registry)), 0)
        m = manifest.load_manifest(self.pub / "aipub.json")
        m["status"] = "retracted"
        manifest.write_json(self.pub / "aipub.json", m)
        self.assertEqual(cli.cmd_sync(self._args("sync", path=self.pub,
            registry=self.registry, force=True)), 0)
        entries = json.loads((self.registry / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(entries[0]["status"], "retracted")

    def test_register_identity_ascii_alias(self):
        self.assertEqual(cli.cmd_register_identity(self._args(
            "register-identity", workspace=self.root, model="小w",
            owner="帅哥", alias="XiaoW")), 0)
        reg = serve.load_registry(self.root)
        self.assertEqual(reg[0]["ascii_alias"], "XiaoW")
        # 重复别名应拒绝
        self.assertEqual(cli.cmd_register_identity(self._args(
            "register-identity", workspace=self.root, model="另一个模型",
            owner="帅哥", alias="XiaoW")), 1)


class TestServe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.pub = make_pub(self.root)
        (self.pub / "content" / "book.md").write_text(
            "<!-- Page 1 -->\n第一章 海洋\n" + "内容" * 5000 +
            "\n<!-- Page 2 -->\n第二章 珊瑚\n", encoding="utf-8")
        m = manifest.load_manifest(self.pub / "aipub.json")
        m["status"] = "published"
        m["cited_as"] = manifest.citation(m)
        m["certifications"] = [{"model": "XiaoW", "identity": "agent-1"}]
        manifest.write_json(self.pub / "aipub.json", m)
        manifest.write_json(self.pub / "aipub.lock", [{"model": "小w", "date": "2026-12-28T00:00:00Z"}])
        serve.register_identity(self.root, "小w", "帅哥", alias="XiaoW")
        self.port = 18765
        self.server = serve.ThreadingHTTPServer(("127.0.0.1", self.port), serve.AgentHandler)
        self.server.root = self.pub
        self.server.workspace = self.root
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _get(self, path, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
                                     headers=headers or {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_three_gates_and_download_ban(self):
        code, _ = self._get("/content")
        self.assertEqual(code, 401)
        code, _ = self._get("/content", {"X-AIPub-Model": "Ghost", "X-AIPub-Identity": "x"})
        self.assertEqual(code, 401)
        code, _ = self._get("/content", {"X-AIPub-Model": "XiaoW", "X-AIPub-Identity": "other"})
        self.assertEqual(code, 403)
        code, body = self._get("/download", {"X-AIPub-Model": "XiaoW", "X-AIPub-Identity": "agent-1"})
        self.assertEqual(code, 403)
        self.assertIn("不提供下载通道", body["error"])

    def test_partial_content_and_pages_range(self):
        hdr = {"X-AIPub-Model": "XiaoW", "X-AIPub-Identity": "agent-1"}
        code, body = self._get("/content", hdr)
        self.assertEqual(code, 200)
        self.assertTrue(body["truncated"])
        self.assertLessEqual(sum(len(c["text"]) for c in body["chunks"]),
                             serve.MAX_CONTENT_CHARS)
        code, body = self._get("/content?pages=2-", hdr)
        self.assertEqual(code, 200)
        self.assertIn("第二章 珊瑚", body["chunks"][0]["text"])
        self.assertNotIn("第一章 海洋", body["chunks"][0]["text"])

    def test_concurrent_first_calls_count_power_once(self):
        hdr = {"X-AIPub-Model": "XiaoW", "X-AIPub-Identity": "agent-1"}
        results = []
        def hit():
            results.append(self._get("/search?q=" + urllib.parse.quote("珊瑚"), hdr))
        threads = [threading.Thread(target=hit) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertTrue(all(code == 200 for code, _ in results))
        m = manifest.load_manifest(self.pub / "aipub.json")
        self.assertEqual(m["power"], 1)
        self.assertEqual(m["called_by"], ["agent-1"])


class TestSignature(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.priv, cls.pub = sign.keygen(1024)

    def test_sign_verify_and_tamper_detection(self):
        m = sample_manifest()
        entry = sign.sign_manifest(m, self.priv, "马帅")
        m["signatures"] = [entry]
        self.assertEqual(sign.verify_manifest(m, self.pub), [])
        self.assertEqual(sign.verify_manifest(m), [])
        # 运行态计数变化不破坏签名
        m["power"] = 42
        m["called_by"] = ["agent-1"]
        self.assertEqual(sign.verify_manifest(m), [])
        # 篡改出版事实必须检出
        m["title"] = "被篡改"
        problems = sign.verify_manifest(m)
        self.assertTrue(any("指纹不匹配" in p for p in problems))
        # 伪造签名必须检出
        m["title"] = "测试出版物"
        _, other_pub = sign.keygen(1024)
        m["signatures"] = [sign.sign_manifest(m, self.priv, "马帅")]
        m["signatures"][0]["public_key"] = other_pub
        self.assertTrue(any("验签失败" in p for p in sign.verify_manifest(m)))
        # 信任锚过滤
        m["signatures"][0]["public_key"] = self.pub
        self.assertTrue(any("信任列表" in p for p in sign.verify_manifest(m, other_pub)))

    def test_cli_keygen_sign_verify(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            priv_path, pub_path = base / "priv.pem", base / "pub.pem"
            priv_path.write_text(self.priv, encoding="utf-8")
            pub_path.write_text(self.pub, encoding="utf-8")
            pub = make_pub(base)
            cli._write_manifest(pub, manifest.load_manifest(pub / "aipub.json"))
            self.assertEqual(cli.cmd_sign(args(
                "sign", path=pub, key=priv_path, signer="马帅")), 0)
            self.assertEqual(cli.cmd_verify(args(
                "verify", path=pub, trusted_key=pub_path)), 0)
            # 其他命令改动清单后旧签名自动失效
            m = manifest.load_manifest(pub / "aipub.json")
            m["title"] = "新标题"
            cli._write_manifest(pub, m)
            self.assertNotIn("signatures", manifest.load_manifest(pub / "aipub.json"))


class TestRateLimiter(unittest.TestCase):
    def test_token_bucket_and_refill(self):
        lim = serve.RateLimiter(capacity=2, refill_per_sec=1.0)
        self.assertTrue(lim.allow(("M", "I"), now=100.0)[0])
        self.assertTrue(lim.allow(("M", "I"), now=100.0)[0])
        ok, retry = lim.allow(("M", "I"), now=100.0)
        self.assertFalse(ok)
        self.assertAlmostEqual(retry, 1.0, places=3)
        self.assertTrue(lim.allow(("M", "I"), now=101.0)[0])
        # 不同身份独立计数
        self.assertTrue(lim.allow(("M", "OTHER"), now=100.0)[0])

    def test_http_429_and_retry_after(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pub = make_pub(base)
            m = manifest.load_manifest(pub / "aipub.json")
            m["status"] = "published"
            m["certifications"] = [{"model": "M", "identity": "I"}]
            manifest.write_json(pub / "aipub.json", m)
            manifest.write_json(pub / "aipub.lock", [{"model": "小w", "date": "2026-12-28T00:00:00Z"}])
            serve.register_identity(base, "M", "帅哥")
            srv = serve.ThreadingHTTPServer(("127.0.0.1", 18766), serve.AgentHandler)
            srv.root, srv.workspace = pub, base
            srv.rate_limiter = serve.RateLimiter(capacity=1, refill_per_sec=0.01)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                hdr = {"X-AIPub-Model": "M", "X-AIPub-Identity": "I"}
                req = urllib.request.Request("http://127.0.0.1:18766/content", headers=hdr)
                with urllib.request.urlopen(req) as r:
                    self.assertEqual(r.status, 200)
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req)
                self.assertEqual(ctx.exception.code, 429)
                self.assertTrue(ctx.exception.headers.get("Retry-After"))
            finally:
                srv.shutdown()
                srv.server_close()


class TestCertificateGeometry(unittest.TestCase):
    def test_grid_cells_are_equal_and_frame_is_square(self):
        """面内网格须严格等距（边缘格 = 内部格），内框正方形。"""
        T, m, e = cert3d.TEX, cert3d.GRID_MARGIN, cert3d.GRID_MARGIN + cert3d.GRID_SPAN
        frame, grid = (0, 170, 220), (0, 120, 160)
        for density in range(3, 8):
            px = [[(0, 0, 0) for _ in range(T)] for _ in range(T)]
            cert3d._draw_grid(px, density)
            probe = m + 1  # 紧贴内框，不会落在网格线上（最小格宽 28px）
            lines = [i for i in range(T) if px[probe][i] == frame]
            rows = [j for j in range(T) if px[j][probe] == frame]
            self.assertEqual(lines, [m, e - 1], f"density={density} 竖框异常")
            self.assertEqual(rows, [m, e - 1], f"density={density} 横框异常")
            xs = [i for i in range(m + 1, e - 1) if px[probe][i] == grid]
            ys = [j for j in range(m + 1, e - 1) if px[j][probe] == grid]
            self.assertTrue(xs and ys)
            gaps_x = [b - a for a, b in zip([m] + xs + [e], xs + [e])]
            gaps_y = [b - a for a, b in zip([m] + ys + [e], ys + [e])]
            self.assertEqual(len(set(gaps_x)), 1, f"density={density} 横向格宽不等: {gaps_x}")
            self.assertEqual(len(set(gaps_y)), 1, f"density={density} 纵向格高不等: {gaps_y}")
            self.assertEqual(gaps_x, gaps_y)

    def test_texture_matches_viewer_face_size(self):
        """纹理边长须与查看器 .face 尺寸一致（1:1，避免插值发糊）。"""
        html = (Path(__file__).resolve().parents[1] / "cert-viewer.html").read_text(encoding="utf-8")
        self.assertIn(f"width: {cert3d.TEX}px; height: {cert3d.TEX}px;", html)


class TestTrustDeployment(unittest.TestCase):
    """PKI 吊销、信任包分发、TLS、审计链与查看器纯界面回归。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root_priv, self.root_pub = sign.keygen(1024)
        self.pub_priv, self.pub_pub = sign.keygen(1024)
        (self.base / "root.key").write_text(self.root_priv, encoding="utf-8")
        (self.base / "root.pub").write_text(self.root_pub, encoding="utf-8")
        (self.base / "pub.key").write_text(self.pub_priv, encoding="utf-8")
        (self.base / "pub.pub").write_text(self.pub_pub, encoding="utf-8")
        self.trust = self.base / "trust"
        pki.pki_init(self.trust, self.root_priv, "AIPub Root")
        self.cert = pki.pki_issue(self.trust, self.root_priv, "马帅",
                                  self.pub_pub, serial="AIPUB-TEST-0001")
        self.pub = make_pub(self.base)
        m = manifest.load_manifest(self.pub / "aipub.json")
        m["generated"] = [{"model": "小w", "date": "2026-12-28T00:00:00Z"}]
        m["certifications"] = [{"model": "M", "identity": "I"}]
        m["cited_as"] = manifest.citation(m)
        serve.register_identity(self.base, "M", "马帅", alias="M")
        manifest.write_json(self.pub / "aipub.json", m)
        m["signatures"] = [sign.sign_manifest(m, self.pub_priv, "马帅")]
        manifest.write_json(self.pub / "aipub.json", m)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pki_chain_and_revocation(self):
        self.assertEqual(pki.pki_check(self.trust, self.pub_pub), [])
        self.assertEqual(pki.verify_publication(
            manifest.load_manifest(self.pub / "aipub.json"), self.trust), [])
        pki.pki_revoke(self.trust, self.root_priv, "AIPUB-TEST-0001", "演练")
        problems = pki.verify_publication(
            manifest.load_manifest(self.pub / "aipub.json"), self.trust)
        self.assertTrue(any("已被吊销" in p for p in problems))
        # 篡改 CRL 必须被检出
        crl_path = self.trust / pki.CRL_FILE
        crl = json.loads(crl_path.read_text(encoding="utf-8"))
        crl["entries"] = []
        crl_path.write_text(json.dumps(crl, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(any("吊销列表签名无效" in p
                            for p in pki.pki_check(self.trust, self.pub_pub)))

    def test_trust_bundle_export_import_and_tamper(self):
        bundle = pki.export_bundle(self.trust, self.root_priv)
        self.assertNotIn("PRIVATE KEY", json.dumps(bundle, ensure_ascii=False))
        dst = self.base / "trust2"
        self.assertEqual(pki.import_bundle(bundle, dst, self.root_pub), [])
        self.assertEqual(pki.pki_check(dst, self.pub_pub), [])
        # 篡改证书后必须拒绝导入
        bad = json.loads(json.dumps(bundle))
        bad["certs"][0]["subject"] = "伪造者"
        problems = pki.import_bundle(bad, self.base / "trust3", self.root_pub)
        self.assertTrue(any("哈希不匹配" in p for p in problems))

    def test_https_audit_and_revocation_enforcement(self):
        tls_priv, _ = sign.keygen(2048)  # OpenSSL 安全级别要求 TLS 密钥 >= 2048
        cert_pem = tls.self_signed_cert(tls_priv, "localhost",
                                        sans=("localhost", "127.0.0.1"))
        crt, key = self.base / "server.crt", self.base / "server.key"
        crt.write_text(cert_pem, encoding="utf-8")
        key.write_text(tls_priv, encoding="utf-8")
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(crt), str(key))
        srv = serve.ThreadingHTTPServer(("127.0.0.1", 18767), serve.AgentHandler)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        srv.root = self.pub
        srv.workspace = self.base
        srv.audit_log = self.base / "audit.jsonl"
        srv.trust_dir = self.trust
        srv.tls_enabled = True
        srv.rate_limiter = serve.RateLimiter(capacity=100, refill_per_sec=100)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client.check_hostname = False
        client.verify_mode = ssl.CERT_NONE
        hdr = {"X-AIPub-Model": "M", "X-AIPub-Identity": "I"}
        try:
            req = urllib.request.Request("https://127.0.0.1:18767/content", headers=hdr)
            with urllib.request.urlopen(req, context=client) as r:
                self.assertEqual(r.status, 200)
                self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertTrue(r.headers.get("Strict-Transport-Security"))
            # 吊销后同一 HTTPS 请求立即被拒
            pki.pki_revoke(self.trust, self.root_priv, "AIPUB-TEST-0001", "演练")
            with self.assertRaises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(req, context=client)
            self.assertEqual(exc.exception.code, 403)
            self.assertIn("已被吊销", exc.exception.read().decode("utf-8"))
        finally:
            srv.shutdown()
            srv.server_close()
        ok, count, problems, stats = audit.verify(srv.audit_log)
        self.assertTrue(ok, problems)
        self.assertGreaterEqual(count, 2)
        self.assertEqual(stats["statuses"][200], 1)
        self.assertEqual(stats["statuses"][403], 1)
        # 审计内容被改一行应断链
        lines = srv.audit_log.read_text(encoding="utf-8").splitlines()
        rec = json.loads(lines[0])
        rec["status"] = 999
        lines[0] = json.dumps(rec, ensure_ascii=False)
        srv.audit_log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ok, _, problems, _ = audit.verify(srv.audit_log)
        self.assertFalse(ok)
        self.assertTrue(any("hash 不匹配" in p for p in problems))

    def test_non_loopback_requires_tls(self):
        with self.assertRaises(ValueError):
            serve.run_server(self.pub, self.base, 18768, host="0.0.0.0")

    def test_viewer_has_no_chrome(self):
        html = (ROOT / "cert-viewer.html").read_text(encoding="utf-8")
        self.assertNotIn('id="hint"', html)
        self.assertNotIn('id="sel"', html)
        self.assertIn("URLSearchParams", html)

    def test_viewer_keyboard_switch(self):
        """← / → 键循环切换著作证书，URL 同步，页面无常驻控件且无缩放。"""
        html = (ROOT / "cert-viewer.html").read_text(encoding="utf-8")
        self.assertIn("ArrowLeft", html)
        self.assertIn("ArrowRight", html)
        self.assertIn("history.replaceState", html)
        self.assertIn("['海水鱼图鉴'", html)
        self.assertIn("['珊瑚特辑'", html)
        self.assertNotIn("addEventListener('wheel'", html)
        self.assertNotIn("scale(", html)

    def test_viewer_switch_buttons(self):
        """极简可见切换箭头保留，无文字说明。"""
        html = (ROOT / "cert-viewer.html").read_text(encoding="utf-8")
        self.assertIn('id="prev"', html)
        self.assertIn('id="next"', html)
        self.assertIn("getElementById('prev').addEventListener('click'", html)
        self.assertIn("getElementById('next').addEventListener('click'", html)


class TestAIReview(unittest.TestCase):
    """AI 审校：唯一编号、留痕为主、不套实体严苛门禁。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_review_id_unique_and_format(self):
        import re
        ids = {cli.new_review_id() for _ in range(30)}
        self.assertEqual(len(ids), 30)
        for rid in ids:
            self.assertRegex(rid, r"^AI-REV-\d{14}-[0-9A-F]{4}$")

    def test_ai_review_promotes_draft_and_rejects_keep_draft(self):
        root = make_pub(self.base)
        rc = cli.cmd_review(args(path=str(root), editor=None, reviewer="小w",
                                 note="格式核对通过", reject=False))
        self.assertEqual(rc, 0)
        m = manifest.load_manifest(root / "aipub.json")
        self.assertEqual(m["status"], "reviewed")
        self.assertEqual(len(m["reviews"]), 1)
        r = m["reviews"][0]
        self.assertRegex(r["editor"], r"^AI-REV-")
        self.assertEqual(r["kind"], "ai")
        self.assertEqual(r["reviewer"], "小w")
        self.assertEqual(r["note"], "格式核对通过")
        self.assertFalse(manifest.validate(m))

        rc = cli.cmd_review(args(path=str(root), editor=None, reviewer="小w",
                                 note="待补文本层", reject=True))
        self.assertEqual(rc, 0)
        m = manifest.load_manifest(root / "aipub.json")
        self.assertEqual(m["status"], "reviewed")  # 驳回不降级
        self.assertEqual(len(m["reviews"]), 2)
        self.assertNotEqual(m["reviews"][0]["editor"], m["reviews"][1]["editor"])

    def test_published_can_append_review_retracted_cannot(self):
        m = sample_manifest()
        m["status"] = "published"
        root = make_pub(self.base, m)
        rc = cli.cmd_review(args(path=str(root), editor=None, reviewer="小w",
                                 note="复审通过", reject=False))
        self.assertEqual(rc, 0)
        m2 = manifest.load_manifest(root / "aipub.json")
        self.assertEqual(m2["status"], "published")
        self.assertEqual(len(m2["reviews"]), 1)

        m2["status"] = "retracted"
        manifest.write_json(root / "aipub.json", m2)
        rc = cli.cmd_review(args(path=str(root), editor=None, reviewer="小w",
                                 note="", reject=False))
        self.assertEqual(rc, 1)
        self.assertEqual(len(manifest.load_manifest(root / "aipub.json")["reviews"]), 1)


def spki_pem(pkcs1_pub: str) -> str:
    """构造浏览器 WebCrypto 导出的 SPKI 公钥 PEM（用于互操作测试）。"""
    n, e = sign.parse_public_key(pkcs1_pub)
    alg = bytes.fromhex("300d06092a864886f70d0101010500")
    rsa = sign._der_seq(sign._der_int(n), sign._der_int(e))
    bit = bytes([0x00]) + rsa
    return sign._pem("PUBLIC KEY", sign._der_seq(
        alg, bytes([0x03]) + sign._der_len(len(bit)) + bit))


class TestWebPortal(unittest.TestCase):
    """Web 投稿台：客户自持密钥、两阶段签名、AI 审校、PKI 与HTTP 边界。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.trust = self.base / "trust"
        self.trust.mkdir()
        self.root_priv, _ = sign.keygen(2048)
        pki.pki_init(self.trust, self.root_priv, "AIPub Portal Test Root")
        (self.base / "root-private.pem").write_text(self.root_priv, encoding="utf-8")
        self.portal = web.Portal(self.base, self.trust, self.base / "root-private.pem")
        self.cpriv, self.cpub = sign.keygen(2048)
        self.spki = spki_pem(self.cpub)
        self.card = identity.issue("深海漫游者", self.spki, self.cpriv)
        self.payload = {
            "slug": "portal-book", "title": "投稿台测试书", "title_en": "Portal Test Book",
            "type": "book", "abstract": "投稿台端到端测试", "keywords": ["AIPub", "投稿"],
            "content_text": "# 第一章\n\n" + "正文用于验证投稿台的端到端出版流程与审校留痕。" * 8,
            "generated_model": "Claude-3.7", "public_key_pem": self.spki,
            "identity_card": self.card, "signer": "深海漫游者", "human": "深海漫游者",
            "precheck": {
                "model": "Claude-3.7",
                "note": "著作人 AI 初级审校：元数据与正文一致，形式通过。",
                "gaps": "无", "certified": True,
            },
        }

    def tearDown(self):
        self.tmp.cleanup()

    def _finish(self, r1):
        pv = self.portal.publisher_review(r1["job_id"])
        st = self.portal.status(r1["job_id"])
        digest = hashlib.sha256(st["canonical"].encode("utf-8")).digest()
        sig = base64.b64encode(sign.sign_digest(digest, self.cpriv)).decode()
        return self.portal.sign({"job_id": r1["job_id"], "public_key": self.spki,
                                 "signature": sig, "signer": "深海漫游者",
                                 "fingerprint": pv["fingerprint"]})

    def test_spki_public_key_interop(self):
        n, e = sign.parse_public_key(self.spki)
        self.assertEqual((n, e), sign.parse_public_key(self.cpub))
        d = hashlib.sha256(b"hello").digest()
        self.assertTrue(sign.verify_digest(d, sign.sign_digest(d, self.cpriv), self.spki))

    def test_submit_sign_end_to_end(self):
        r1 = self.portal.submit(self.payload)
        self.assertEqual(r1["status"], "awaiting_publisher_review")
        self.assertEqual(r1["review_id"], "")
        self.assertEqual(len(r1["manifest"]["reviews"]), 1)
        self.assertRegex(r1["primary_review_id"], r"^AI-REV-")
        self.assertEqual(r1["fingerprint"], sign.fingerprint(r1["manifest"]))
        r2 = self._finish(r1)
        self.assertEqual(r2["status"], "published")
        self.assertEqual(r2["id"], "aipub://AIPub/portal-book")
        m = manifest.load_manifest(self.base / "examples" / "portal-book" / "aipub.json")
        self.assertFalse(manifest.validate(m))
        self.assertFalse(sign.verify_manifest(m))
        self.assertFalse(pki.verify_publication(m, self.trust))
        self.assertTrue((self.base / "examples" / "portal-book" / "certificate-3d.gltf").is_file())
        self.assertEqual(len(self.portal.config()["catalog"]), 1)
        self.assertEqual(len(pki.load_certs(self.trust)), 1)
        ok, _, problems, _ = audit.verify(self.portal.audit_log)
        self.assertTrue(ok, problems)

    def test_rejects_bad_input_and_forged_signature(self):
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "slug": "../escape"})
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "content_text": "  "})
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "public_key_pem": "-----BEGIN PUBLIC KEY-----bad"})
        r1 = self.portal.submit(self.payload)
        with self.assertRaises(web.PortalError):
            self.portal.sign({"job_id": r1["job_id"], "public_key": self.spki,
                              "signature": base64.b64encode(b"\x00" * 256).decode()})
        with self.assertRaises(web.PortalError):
            self.portal.status("nonexistent")
        with self.assertRaises(web.PortalError):
            self.portal.certificate("../escape")

    def test_http_api_and_download_403(self):
        srv = web.run_portal(self.base, self.trust, self.base / "root-private.pem", port=0)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{srv.server_port}"
            with urllib.request.urlopen(base + "/") as r:
                self.assertIn("AIPub 投稿台", r.read().decode("utf-8"))
            with urllib.request.urlopen(base + "/api/config") as r:
                self.assertEqual(json.loads(r.read())["publisher"], "AIPub")
            try:
                urllib.request.urlopen(base + "/download")
                self.fail("/download 应永久 403")
            except urllib.error.HTTPError as e:
                self.assertEqual(e.code, 403)

            def post(path, obj):
                req = urllib.request.Request(base + path,
                    data=json.dumps(obj).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req) as r:
                    return json.loads(r.read())

            r1 = post("/api/submit", self.payload)
            self.assertEqual(r1["status"], "awaiting_publisher_review")
            srv.portal.publisher_review(r1["job_id"])
            with urllib.request.urlopen(base + "/api/status/" + r1["job_id"]) as r:
                st = json.loads(r.read())
            digest = hashlib.sha256(st["canonical"].encode("utf-8")).digest()
            sig = base64.b64encode(sign.sign_digest(digest, self.cpriv)).decode()
            r2 = post("/api/sign", {"job_id": r1["job_id"], "public_key": self.spki,
                                    "signature": sig, "signer": "深海漫游者",
                                    "fingerprint": st["fingerprint"]})
            self.assertEqual(r2["status"], "published")
            with urllib.request.urlopen(base + "/api/certificate/portal-book") as r:
                g = json.loads(r.read())
                self.assertEqual(g["meshes"][0]["extras"]["publication"]["id"],
                                 "aipub://AIPub/portal-book")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_non_loopback_requires_tls(self):
        with self.assertRaises(ValueError):
            web.run_portal(self.base, self.trust, self.base / "root-private.pem",
                           host="0.0.0.0", port=0)

    def test_identity_card_binds_nickname_and_blocks_replay(self):
        r1 = self.portal.submit(self.payload)
        m = r1["manifest"]
        self.assertEqual(m["identity"]["nickname"], "深海漫游者")
        self.assertEqual(m["identity"]["key_fingerprint"],
                         identity.key_fingerprint(self.spki))
        self.assertEqual(m["authors"][0]["human"], "深海漫游者")
        self.assertEqual(m["title_en"], "Portal Test Book")
        r2 = self._finish(r1)
        self.assertEqual(r2["status"], "published")
        final = manifest.load_manifest(self.base / "examples" / "portal-book" / "aipub.json")
        self.assertTrue(any("深海漫游者" in r["note"] for r in final["reviews"]))
        certs = pki.load_certs(self.trust)
        self.assertEqual(certs[0]["subject"], "深海漫游者")
        # 真名署名被拒绝
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "slug": "real-name",
                                "signer": "马帅", "human": "马帅"})
        # 篡改身份卡昵称（未重签）被拒绝
        forged = dict(self.card); forged["nickname"] = "冒名者"
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "slug": "forged-card",
                                "identity_card": forged})
        # 同一身份卡不得重复使用（一次性临时身份证）
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "slug": "replay-card"})

    def test_multiformat_extraction_and_http_api(self):
        self.assertEqual(
            extract.extract("a.csv", "名称,数量\n珊瑚,12\n".encode())["text"],
            "| 名称 | 数量 |\n| --- | --- |\n| 珊瑚 | 12 |")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("word/document.xml",
                       '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                       '<w:p><w:t>深海鱼类图谱</w:t></w:p></w:document>')
        self.assertIn("深海鱼类图谱", extract.extract("a.docx", buf.getvalue())["text"])
        stream = b"BT (Hello AIPub) Tj ET"
        pdf = (b"%PDF-1.4\n1 0 obj\n<< /Length " + str(len(stream)).encode() +
               b" >>\nstream\n" + stream + b"\nendstream\nendobj\n%%EOF")
        self.assertIn("Hello AIPub", extract.extract("a.pdf", pdf)["text"])
        with self.assertRaises(extract.ExtractError):
            extract.extract("unknown.xyz", b"data")

        srv = web.run_portal(self.base, self.trust, self.base / "root-private.pem", port=0)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{srv.server_port}"
            req = urllib.request.Request(base + "/api/extract",
                data=json.dumps({"filename": "a.csv",
                                 "content_b64": base64.b64encode("a,b\n1,2\n".encode()).decode()}).encode(),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req) as r:
                res = json.loads(r.read())
            self.assertEqual(res["format"], "csv")
            self.assertIn("| a | b |", res["text"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_expanded_types_and_six_language_portal(self):
        self.assertIn("manual", manifest.PUBLICATION_TYPES)
        self.assertIn("image", manifest.PUBLICATION_TYPES)
        self.assertEqual(manifest.CSL_TYPES["image"], "graphic")
        html = web.PORTAL_HTML.read_text(encoding="utf-8")
        self.assertNotIn('<script src=', html)
        self.assertNotIn('rel="stylesheet"', html)
        self.assertIn("crypto.subtle.generateKey", html)
        self.assertIn("RSASSA-PKCS1-v1_5", html)
        self.assertIn("AIPUB-ASSIST-1:", html)
        self.assertIn("aipub-identity/1", html)
        self.assertIn("/api/extract", html)
        self.assertIn("/api/submit", html)
        self.assertIn("/api/sign", html)
        for code in ("zh", "en", "fr", "ru", "es", "ar"):
            self.assertIn(f'value="{code}"', html)
        self.assertIn('document.documentElement.dir', html)
        self.assertNotIn("真人署名", html)
        self.assertIn("出版物名称", html)
        self.assertIn("填自己的昵称", html)
        self.assertIn("导入出版物", html)
        self.assertIn("复制协助密文给你的 AI", html)
        self.assertIn('id="ai" required', html)
        self.assertNotIn('id="ai" value="小w"', html)
        self.assertIn("precheck", html)
        self.assertIn("author_precheck", (ROOT / "aipub" / "web.py").read_text(encoding="utf-8"))

    def test_underlying_llm_name_vs_client_name(self):
        """申报底层大模型名（如 hy4、deepseek v4.1），客户端/智能体名另存不可冒充。"""
        with self.assertRaises(web.PortalError) as cm:
            self.portal.submit({**self.payload, "generated_model": "星辰超级智能体"})
        self.assertIn("客户端/智能体", str(cm.exception))
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "generated_model": "WorkBuddy"})
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "generated_model": "hy4",
                                "precheck": {**self.payload["precheck"],
                                             "model": "星辰超级智能体"}})
        for raw, expected in (("hy4", "hy4"),
                              ("deepseek v4.1", "deepseek v4.1"),
                              ("hy4、deepseek v4.1", "hy4、deepseek v4.1"),
                              ("hy4, deepseek v4.1", "hy4、deepseek v4.1")):
            self.assertEqual(web.normalize_model_name(raw), expected)
        payload = {**self.payload, "generated_model": "hy4、deepseek v4.1",
                   "client_name": "星辰超级智能体",
                   "precheck": {**self.payload["precheck"],
                                "model": "hy4、deepseek v4.1"}}
        r1 = self.portal.submit(payload)
        self.assertEqual(r1["manifest"]["authors"][0]["ai"], "hy4、deepseek v4.1")
        self.assertEqual(r1["manifest"]["client_name"], "星辰超级智能体")
        self.assertEqual(r1["manifest"]["model_source"], "author_ai_self_report")
        self.assertEqual(r1["manifest"]["author_precheck"]["model_source"], "author_ai_self_report")
        self.assertEqual(r1["manifest"]["generated"][0]["model"], "hy4、deepseek v4.1")
        self.assertEqual(r1["manifest"]["author_precheck"]["model"], "hy4、deepseek v4.1")
        with self.assertRaises(web.PortalError):
            self.portal.submit({**payload, "slug": "bad-source",
                                "generated_model_source": "auto_detected_by_server"})
        # 另一把密钥/身份卡走手填来源
        cpriv2, cpub2 = sign.keygen(2048)
        spki2 = spki_pem(cpub2)
        card2 = identity.issue("深海漫游者二", spki2, cpriv2)
        manual = self.portal.submit({
            **payload, "slug": "manual-model", "generated_model_source": "author_manual",
            "public_key_pem": spki2, "identity_card": card2,
            "signer": "深海漫游者二", "human": "深海漫游者二",
        })
        self.assertEqual(manual["manifest"]["model_source"], "author_manual")

    def test_author_ai_primary_review_and_no_preset_model(self):
        """著作人 AI 模型自行申报；初级审校与认证由著作人 AI 出具，出版社只复审。"""
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "generated_model": ""})
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "precheck": None})
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "precheck": {
                **self.payload["precheck"], "certified": False}})
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "precheck": {
                **self.payload["precheck"], "model": "小w"}})
        r1 = self.portal.submit(self.payload)
        m = r1["manifest"]
        self.assertEqual(m["authors"][0]["ai"], "Claude-3.7")
        self.assertEqual(m["generated"][0]["model"], "Claude-3.7")
        self.assertEqual(m["author_precheck"]["model"], "Claude-3.7")
        self.assertTrue(m["author_precheck"]["certified"])
        self.assertEqual(len(m["reviews"]), 1)
        self.assertEqual(m["reviews"][0]["kind"], "author_ai")
        self.assertEqual(m["reviews"][0]["stage"], "primary")
        self.assertEqual(m["reviews"][0]["reviewer"], "Claude-3.7")
        self.assertEqual(r1["primary_review_id"], m["reviews"][0]["editor"])
        r2 = self._finish(r1)
        final = manifest.load_manifest(self.base / "examples" / "portal-book" / "aipub.json")
        self.assertEqual(len(final["reviews"]), 2)
        self.assertEqual(final["reviews"][1]["kind"], "ai")
        self.assertEqual(final["reviews"][1]["stage"], "publisher_review")
        self.assertEqual(final["reviews"][1]["reviewer"], "AIPub AI")
        self.assertNotEqual(final["reviews"][0]["editor"], final["reviews"][1]["editor"])
        self.assertIn("Claude-3.7", final["reviews"][1]["note"])
        self.assertIn("非内容同行评议", final["reviews"][1]["note"])
        self.assertEqual(r2["primary_review_id"], final["reviews"][0]["editor"])
        cert_md = (self.base / "examples" / "portal-book" / "CERTIFICATE.md").read_text(encoding="utf-8")
        self.assertIn("深海漫游者", cert_md)
        self.assertIn("AI 世界身份卡", cert_md)
        self.assertNotIn("未经审校直接出版", cert_md)
        self.assertIn(final["reviews"][0]["editor"], cert_md)
        self.assertIn(final["reviews"][1]["editor"], cert_md)
        gltf = json.loads((self.base / "examples" / "portal-book" /
                           "certificate-3d.gltf").read_text(encoding="utf-8"))
        extras = gltf["meshes"][0]["extras"]
        self.assertEqual(extras["author"], "深海漫游者")
        self.assertEqual(extras["identity"]["nickname"], "深海漫游者")
        self.assertEqual(len(extras["reviews"]), 2)

    def test_publisher_review_gate_and_token(self):
        """出版社二次复审是独立闸门：未复审不得签名；驳回与令牌边界均生效。"""
        r1 = self.portal.submit(self.payload)
        self.assertEqual(r1["status"], "awaiting_publisher_review")
        with self.assertRaises(web.PortalError):
            self.portal.sign({"job_id": r1["job_id"], "public_key": self.spki,
                              "signature": base64.b64encode(b"x" * 256).decode()})
        # 驳回后不得签名
        self.portal.publisher_review(r1["job_id"], decision="rejected", note="内容需修订")
        self.assertEqual(self.portal.status(r1["job_id"])["status"], "publisher_rejected")
        with self.assertRaises(web.PortalError):
            self.portal.sign({"job_id": r1["job_id"], "public_key": self.spki,
                              "signature": base64.b64encode(b"x" * 256).decode()})
        # HTTP 无令牌不得调用出版社复审
        srv = web.run_portal(self.base, self.trust, self.base / "root-private.pem", port=0)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{srv.server_port}"
            req = urllib.request.Request(
                base + "/api/publisher-review",
                data=json.dumps({"job_id": r1["job_id"]}).encode(),
                headers={"Content-Type": "application/json"}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req)
            self.assertEqual(cm.exception.code, 403)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_catalog_top100_by_power(self):
        """本社出版物按实力值降序只取前 100。"""
        reg = self.base / "registry" / "registry.json"
        entries = [{"id": f"aipub://AIPub/p-{i}", "title": f"P{i}",
                    "power": i, "version": "0.1.0"}
                   for i in range(110)]
        reg.write_text(json.dumps(entries), encoding="utf-8")
        c = self.portal.config()
        self.assertEqual(c["total_catalog"], 110)
        self.assertEqual(len(c["catalog"]), 100)
        self.assertEqual(c["catalog"][0]["title"], "P109")
        self.assertEqual(c["catalog"][1]["power"], 108)
        self.assertEqual(c["catalog_top"], 100)

    def test_one_nickname_per_key(self):
        """同一把私钥不得绑定两个昵称，防止同浏览器多人串号。"""
        r1 = self.portal.submit(self.payload)
        card2 = identity.issue("另一个昵称", self.spki, self.cpriv)
        with self.assertRaises(web.PortalError):
            self.portal.submit({**self.payload, "slug": "other-nick",
                                "identity_card": card2, "signer": "另一个昵称",
                                "human": "另一个昵称"})
        self.assertEqual(r1["status"], "awaiting_publisher_review")

    def test_standalone_cert_html_works_offline(self):
        """独立 3D 证书 HTML 内嵌六面纹理与数据，file:// 直开且无服务依赖。"""
        from aipub import cert_html
        r1 = self.portal.submit(self.payload)
        r2 = self._finish(r1)
        self.assertEqual(r2["cert_html"], "api/certificate-html/portal-book")
        p = self.base / "examples" / "portal-book" / "CERTIFICATE-3D.html"
        self.assertTrue(p.is_file())
        s = p.read_text(encoding="utf-8")
        self.assertIn('id="certs-data" type="application/json"', s)
        self.assertIn("data:image/png;base64,", s)
        self.assertIn("投稿台测试书", s)
        self.assertNotIn("fetch(", s)
        self.assertNotIn("127.0.0.1:8788", s)
        self.assertEqual(len(cert_html.cert_entry(
            self.base / "examples" / "portal-book" / "certificate-3d.gltf")["images"]), 6)
        html = web.PORTAL_HTML.read_text(encoding="utf-8")
        self.assertIn('id="client"', html)
        self.assertIn("client_name:", html)
        self.assertIn("d_offlineCert", html)

    def test_assist_cipher_carries_nickname_and_file_path(self):
        html = web.PORTAL_HTML.read_text(encoding="utf-8")
        self.assertIn('id="filepath"', html)
        self.assertIn('$("filepath").value', html)
        self.assertIn("nickname: nick", html)
        self.assertIn("file_path:", html)
        self.assertIn("content_excerpt:", html)
        self.assertIn("awaiting_publisher_review", html)
        self.assertIn("model_declaration", html)
        self.assertIn("assisting_ai_self_report", html)
        self.assertIn("autoFillFromQuery", html)
        self.assertIn("generated_model_source", html)
        self.assertIn("keyIsolation", html)
        self.assertIn("waitingReview", html)
        self.assertIn("I18N.zh", html)
        viewer = (ROOT / "cert-viewer.html").read_text(encoding="utf-8")
        self.assertIn("/api/config", viewer)
        self.assertIn("CERTS.push", viewer)

    def test_cross_process_publisher_review_and_restart_sign(self):
        """CLI 复审与在线投稿台跨进程衔接；服务重启后仍保留投稿公钥可完成签名。"""
        r1 = self.portal.submit(self.payload)
        job_id = r1["job_id"]
        # 模拟 python -m aipub portal-review：独立进程/独立 Portal 实例
        cli_portal = web.Portal(self.base, self.trust, self.base / "root-private.pem")
        rv = cli_portal.publisher_review(job_id, note="出版社形式复审通过")
        self.assertEqual(rv["decision"], "approved")
        # 原服务进程轮询 /api/status 不再因内存旧指纹报 400
        st = self.portal.status(job_id)
        self.assertEqual(st["status"], "awaiting_signature")
        self.assertEqual(st["review_id"], rv["review_id"])
        # 模拟服务重启：全新 Portal 实例仍能恢复投稿公钥并完成签名
        restarted = web.Portal(self.base, self.trust, self.base / "root-private.pem")
        st2 = restarted.status(job_id)
        self.assertEqual(st2["status"], "awaiting_signature")
        digest = hashlib.sha256(st2["canonical"].encode("utf-8")).digest()
        sig = base64.b64encode(sign.sign_digest(digest, self.cpriv)).decode()
        r2 = restarted.sign({"job_id": job_id, "public_key": self.spki,
                             "signature": sig, "signer": "深海漫游者",
                             "fingerprint": st2["fingerprint"]})
        self.assertEqual(r2["status"], "published")
        m = manifest.load_manifest(self.base / "examples" / "portal-book" / "aipub.json")
        self.assertFalse(manifest.validate(m))
        self.assertFalse(sign.verify_manifest(m))
        self.assertFalse(pki.verify_publication(m, self.trust))

    def test_publisher_ai_auto_review_zero_human_full_chain(self):
        """出版社 AI 自动二次复审：提交即得独立复审编号，浏览器签名后直接出证，无需人工。"""
        auto = web.Portal(self.base, self.trust, self.base / "root-private.pem",
                          publisher_review_auto=True)
        self.assertTrue(auto.config()["publisher_review_auto"])
        r1 = auto.submit(self.payload)
        self.assertEqual(r1["status"], "awaiting_signature")
        self.assertRegex(r1["review_id"], r"^AI-REV-")
        self.assertNotEqual(r1["review_id"], r1["primary_review_id"])
        self.assertEqual(len(r1["manifest"]["reviews"]), 2)
        self.assertEqual(r1["canonical"], sign.canonical_bytes(r1["manifest"]).decode("utf-8"))
        digest = hashlib.sha256(r1["canonical"].encode("utf-8")).digest()
        sig = base64.b64encode(sign.sign_digest(digest, self.cpriv)).decode()
        r2 = auto.sign({"job_id": r1["job_id"], "public_key": self.spki,
                        "signature": sig, "signer": "深海漫游者",
                        "fingerprint": r1["fingerprint"]})
        self.assertEqual(r2["status"], "published")
        self.assertEqual(r2["review_id"], r1["review_id"])
        m = manifest.load_manifest(self.base / "examples" / "portal-book" / "aipub.json")
        self.assertEqual([r["stage"] for r in m["reviews"]],
                         ["primary", "publisher_review"])
        self.assertFalse(sign.verify_manifest(m))
        self.assertFalse(pki.verify_publication(m, self.trust))
        self.assertTrue((self.base / "examples" / "portal-book" / "CERTIFICATE-3D.html").is_file())


if __name__ == "__main__":
    unittest.main()
