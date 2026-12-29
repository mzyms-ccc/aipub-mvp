"""离线独立 3D 证书网页：把六面纹理与 glTF extras 全部内嵌进单个 HTML。

双击本地文件或复制到任意浏览器即可打开（file:// 可用），
不依赖 127.0.0.1:8788 投稿台、不依赖任何外部 CDN 或网络请求。
"""
from __future__ import annotations

import html
import json
from pathlib import Path

TEMPLATE = r'''<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  html, body { margin: 0; height: 100%; background: #05060d; overflow: hidden;
               font: 15px/1.7 system-ui; color: #cfe; }
  #status { position: fixed; top: 40%; left: 50%; transform: translateX(-50%);
            color: #ff5566; font-size: 18px; text-align: center; z-index: 20;
            background: #1a0d12; border: 1px solid #ff5566; padding: 14px 24px;
            border-radius: 10px; max-width: 80%; white-space: pre-wrap; }
  /* 大透视近似正交：各面及面内等距方格不会因近大远小而显得大小不一 */
  #stage { position: absolute; inset: 0; perspective: 3600px;
           display: flex; align-items: center; justify-content: center; }
  #cube { position: relative; width: 300px; height: 300px;
          transform-style: preserve-3d; cursor: grab; }
  .face { position: absolute; left: 0; top: 0; width: 300px; height: 300px;
          box-sizing: border-box; backface-visibility: hidden;
          background-size: cover; background-position: center;
          box-shadow: 0 0 24px rgba(0,150,255,.25) inset; }
  .face .info { position: absolute; bottom: 14px; left: 14px; right: 14px;
                color: #e8f4ff; font-size: 13px; line-height: 1.5;
                text-shadow: 0 0 6px #000, 0 0 2px #000;
                overflow-wrap: anywhere; }
  .face .info b { color: #ffd966; }
  #nav { position: fixed; right: 18px; bottom: 18px; display: flex; gap: 8px; z-index: 10; }
  #nav button { width: 34px; height: 34px; border-radius: 50%;
                border: 1px solid rgba(120,190,255,.28); background: rgba(10,18,34,.55);
                color: #9fd0ff; font: 22px/1 system-ui; cursor: pointer; opacity: .55;
                transition: opacity .2s, background .2s; }
  #nav button:hover { opacity: 1; background: rgba(20,40,72,.85); }
</style>
</head>
<body>
<div id="status" style="display:none"></div>
<div id="stage"><div id="cube"></div></div>
<div id="nav"><button id="prev" aria-label="上一本证书" title="上一本 (←)">‹</button><button id="next" aria-label="下一本证书" title="下一本 (→)">›</button></div>
<script id="certs-data" type="application/json">__CERTS__</script>
<script>
const CERTS = JSON.parse(document.getElementById('certs-data').textContent);
function esc(v) {
  return String(v ?? '').replace(/[&<>"']/g, c =>
    ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
}
function fail(msg) {
  document.getElementById('status').style.display = 'block';
  document.getElementById('status').textContent = '⚠ ' + msg;
}
const FACE_TRANSFORM = {
  front:  'rotateY(0deg) translateZ(150px)',
  back:   'rotateY(180deg) translateZ(150px)',
  right:  'rotateY(90deg) translateZ(150px)',
  left:   'rotateY(-90deg) translateZ(150px)',
  top:    'rotateX(90deg) translateZ(150px)',
  bottom: 'rotateX(-90deg) translateZ(150px)',
};
function faceInfo(pub, face, params) {
  const authors = (pub.authors || []).map(a =>
    (a.human || '?') + (a.ai ? ' × ' + a.ai : '')).join('、');
  const gen = (pub.generated || [{}])[0] || {};
  const rev = (CERTS[cur].reviews || []).map(r =>
    r.editor + (r.decision === 'approved' ? '✔' : '✘')).join('、');
  const map = {
    front: `<b>编号</b><br>${esc(pub.id)}<br><b>图案种子</b><br>${esc(params?.seed || '')}`,
    back: `<b>${esc(pub.title)}</b><br>类型：${esc(pub.type)} · v${esc(pub.version)}<br>状态：${esc(pub.status)}`,
    left: `<b>著作人</b><br>${esc(authors)}${pub.client_name ? '<br><b>客户端/智能体</b><br>' + esc(pub.client_name) : ''}<br><b>提交人</b><br>${esc(pub.submitter || '')}`,
    right: `<b>溯源模型</b><br>${esc(gen.model || '?')} @ ${esc((gen.date || '?').slice(0, 10))}<br><b>把关</b><br>${esc(rev || '未审校')}`,
    top: `<b>引用串</b><br>${esc(pub.cited_as || '')}`,
    bottom: `<b>实力值</b><br>${esc(pub.power || 0)} 次认证模型调用<br><b>授权</b><br>${esc(pub.license || 'CC-by-4.0')}`,
  };
  return map[face] || '';
}
const cube = document.getElementById('cube');
let rx = -18, ry = 32, dragging = false, lx = 0, ly = 0, cur = 0;
function renderCube() {
  cube.style.transform = `rotateX(${rx}deg) rotateY(${ry}deg)`;
}
function load(i) {
  cur = ((i % CERTS.length) + CERTS.length) % CERTS.length;
  rx = -18; ry = 32; renderCube();
  const entry = CERTS[cur];
  document.title = entry.title || 'AIPub 3D 证书';
  cube.innerHTML = '';
  try {
    entry.faces.forEach((fc, idx) => {
      const div = document.createElement('div');
      div.className = 'face';
      div.style.transform = FACE_TRANSFORM[fc.face];
      const uri = entry.images[idx] || '';
      if (uri.startsWith('data:image/')) div.style.backgroundImage = `url("${uri}")`;
      const info = document.createElement('div');
      info.className = 'info';
      info.innerHTML = faceInfo(entry.publication, fc.face, entry.params);
      div.appendChild(info);
      cube.appendChild(div);
    });
  } catch (e) { fail('渲染失败：' + (e.message || e)); }
}
cube.addEventListener('pointerdown', (e) => { dragging = true; lx = e.clientX; ly = e.clientY; });
addEventListener('pointermove', (e) => {
  if (!dragging) return;
  ry += (e.clientX - lx) * 0.5;
  rx -= (e.clientY - ly) * 0.5;
  lx = e.clientX; ly = e.clientY;
  renderCube();
});
addEventListener('pointerup', () => { dragging = false; });
addEventListener('keydown', (e) => {
  if (e.key === 'ArrowLeft') { e.preventDefault(); load(cur - 1); }
  else if (e.key === 'ArrowRight') { e.preventDefault(); load(cur + 1); }
});
document.getElementById('prev').addEventListener('click', () => load(cur - 1));
document.getElementById('next').addEventListener('click', () => load(cur + 1));
if (!CERTS.length) fail('没有可展示的 3D 证书'); else load(0);
</script>
</body>
</html>
'''


def cert_entry(gltf_path: Path) -> dict:
    """从 glTF 提取内嵌出版物与六面 PNG 纹理（data URI）。"""
    g = json.loads(Path(gltf_path).read_text(encoding="utf-8"))
    extras = g["meshes"][0]["extras"]
    faces = extras.get("faces") or []
    imgs = g.get("images") or []
    uris = []
    for i in range(len(faces)):
        uri = str((imgs[i].get("uri") if i < len(imgs) and isinstance(imgs[i], dict) else "") or "")
        uris.append(uri if uri.startswith("data:image/") else "")
    pub = extras.get("publication") or {}
    return {
        "title": pub.get("title") or Path(gltf_path).stem,
        "publication": pub,
        "faces": faces,
        "params": extras.get("params") or {},
        "images": uris,
        "reviews": extras.get("reviews") or [],
        "identity": extras.get("identity") or {},
        "author": extras.get("author") or "",
    }


def build_html(gltf_paths: list[Path], title: str = "AIPub 3D 证书（离线）") -> str:
    """生成可 file:// 直接打开的单文件 3D 证书 HTML。"""
    entries = [cert_entry(p) for p in gltf_paths]
    data = json.dumps(entries, ensure_ascii=False, separators=(",", ":"))
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return (TEMPLATE.replace("__TITLE__", html.escape(title))
                     .replace("__CERTS__", data))


def write_standalone(gltf_paths: list[Path], out_path: Path,
                     title: str = "AIPub 3D 证书（离线）") -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(build_html(gltf_paths, title), encoding="utf-8")
    return out_path
