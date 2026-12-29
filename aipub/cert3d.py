"""3D 出版证书（glTF）：六面证书，数学符号 + 内容驱动几何图案。

- 通用机制：任何出版物出版后 `aipub cert3d` 直接产出独一无二的 3D 证书
- 六个面各承载出版物一个维度，合成完整证书
- 底层 glTF JSON 内嵌出版物完整信息——AI 直接读模型即可识别内容
- 图案 = 系统数学字体真实字形（Segoe UI Symbol，GDI 超采样）+ 内容哈希参数化的数学图形
- 纯 Python 标准库：手写 PNG 编码器（zlib）+ ctypes 字形光栅化；无字体时降级到内置矢量笔画
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import struct
import zlib
from pathlib import Path

# ── 符号键名（保留兼容）；实际字形由 _draw_symbol 的矢量笔画绘制 ──
SYMBOLS = {
    "integral":  [0b00010000, 0b00010000, 0b00010000, 0b00011110, 0b00010000, 0b00010000, 0b00010000, 0b00010000],
    "sigma":     [0b00000000, 0b00011100, 0b00100010, 0b01000001, 0b10000001, 0b11111110, 0b00000000, 0b00000000],
    "infinity":  [0b00000000, 0b01100110, 0b10011001, 0b10000001, 0b10000001, 0b01100110, 0b00000000, 0b00000000],
    "partial":   [0b00011100, 0b00100010, 0b01000000, 0b01000000, 0b01000010, 0b00100010, 0b00011100, 0b00000000],
    "nabla":     [0b00011100, 0b00100010, 0b01000001, 0b01000001, 0b01100110, 0b00001000, 0b00000000, 0b00000000],
    "tensor":    [0b00000000, 0b01101100, 0b10011001, 0b01100110, 0b10011001, 0b01100110, 0b00000000, 0b00000000],
    "contour":   [0b00111100, 0b01000010, 0b10000001, 0b10000001, 0b10011001, 0b01100110, 0b00111100, 0b00000000],
    "pi":        [0b00000000, 0b00000000, 0b00111100, 0b00100010, 0b00100010, 0b00100010, 0b00100010, 0b00000000],
    "approx":    [0b00000000, 0b00000000, 0b01111110, 0b00000000, 0b00000000, 0b01111110, 0b00000000, 0b00000000],
    "notequal":  [0b00011000, 0b00100100, 0b01000010, 0b10000001, 0b01000010, 0b00100100, 0b00011000, 0b00000000],
    "element":   [0b00011000, 0b00100100, 0b01000010, 0b01111110, 0b01000010, 0b00100100, 0b00011000, 0b00000000],
    "oplus":     [0b00000000, 0b00111100, 0b01000010, 0b01011010, 0b01000010, 0b00111100, 0b00000000, 0b00000000],
}
TYPE_SYMBOL = {
    "article": "integral", "book": "contour", "report": "sigma",
    "dataset": "element", "code": "tensor", "artwork": "infinity",
}

# 六面定义：面名 → (符号, 主题)
FACES = [
    ("front",    "contour",    "正面：编号与指纹——证书的脸"),
    ("back",     "sigma",      "背面：标题与类型"),
    ("left",     "integral",   "左面：署名（真人×AI）"),
    ("right",    "nabla",      "右面：溯源与把关"),
    ("top",      "tensor",     "顶面：引用串与钥匙"),
    ("bottom",   "infinity",   "底面：实力值与认证"),
]


def _png(width: int, height: int, pixels: list[list[tuple[int, int, int]]]) -> bytes:
    """手写 PNG 编码器（RGB 8bit，zlib 标准库）。"""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )
    raw = b"".join(
        b"\x00" + bytes(v for px in row for v in px) for row in pixels
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _hash_params(content: str) -> dict:
    """内容哈希 → 数学图形参数（内容不同，图案不同——独一无二）。"""
    h = hashlib.sha256(content.encode("utf-8")).digest()
    n = struct.unpack(">4I", h[:16])
    return {
        "fractal_depth": 2 + n[0] % 3,      # 分形迭代深度 2-4
        "spiral_turns": 2 + n[1] % 4,      # 螺旋圈数 2-5
        "grid_density": 3 + n[2] % 5,      # 网格密度 3-7
        "seed": n[3],
    }


def _draw_fractal(px, cx, cy, size, depth, seed):
    """递归分形方块（参数由内容哈希决定）。"""
    if depth == 0 or size < 2:
        return
    for i in range(0, size, max(1, size // 4)):
        for j in range(0, size, max(1, size // 4)):
            x, y = cx + i, cy + j
            if 0 <= x < len(px) and 0 <= y < len(px):
                px[y][x] = (0, 200, 255)
    step = max(1, size // 3)
    _draw_fractal(px, cx, cy, size - step * 2, depth - 1, seed + 1)


def _draw_spiral(px, cx, cy, turns, seed):
    """阿基米德螺线（像素步进）。"""
    import math
    pts = int(turns * 40)
    for i in range(pts):
        t = i / pts * turns * 2 * math.pi
        r = 4 + t * 5
        x, y = int(cx + r * math.cos(t + seed)), int(cy + r * math.sin(t + seed))
        if 0 <= x < len(px) and 0 <= y < len(px):
            px[y][x] = (255, 0, 200)


# 面纹理边长与查看器 .face 的 300px 严格 1:1，避免 CSS 放大插值让符号发糊
TEX = 300
GRID_MARGIN = 10
GRID_SPAN = TEX - 2 * GRID_MARGIN  # 280px 内框正方形


def _draw_grid(px, density):
    """数学网格：内框严格 280×280 正方形，内部按 280 的整数约数等距均分。

    旧版 step = max(16, 256 // density) 从 step 起画、又在 8..248 处截断，
    导致边缘格宽度 = step-8 ≠ 内部格宽度 step（大小不一）。这里取 280 的约数
    作格数，从 GRID_MARGIN 起每 step 一条，所有小方格严格等宽等高。
    """
    m, e = GRID_MARGIN, GRID_MARGIN + GRID_SPAN
    divisors = (4, 5, 7, 8, 10)  # 280 的约数 → 格宽 70/56/40/35/28 px
    n = divisors[max(0, min(len(divisors) - 1, int(density) - 3))]
    step = GRID_SPAN // n
    for i in range(m + step, e, step):
        for j in range(m, e):
            px[j][i] = (0, 120, 160)
        for x in range(m, e):
            px[i][x] = (0, 120, 160)
    for k in range(m, e):
        px[m][k] = (0, 170, 220)
        px[e - 1][k] = (0, 170, 220)
        px[k][m] = (0, 170, 220)
        px[k][e - 1] = (0, 170, 220)


class _Ink:
    """亚像素距离场抗锯齿画笔：圆帽笔刷沿曲线密集采样，纯标准库零依赖。

    旧版用 2x2 硬方块 Bresenham 刷点，斜线/圆弧必然呈像素台阶；
    这里每个采样点按到笔画中心线的距离给出 0..1 平滑覆盖度并取 max，
    再与背景 alpha 混合，得到连续流畅的矢量线条。
    """
    def __init__(self, size: int, radius: float = 1.55):
        self.size = size
        self.r = radius
        self.cov: dict[int, float] = {}

    def dab(self, x: float, y: float) -> None:
        r = self.r
        rr = r + 0.55
        x0, x1 = max(0, int(x - rr)), min(self.size - 1, int(x + rr))
        y0, y1 = max(0, int(y - rr)), min(self.size - 1, int(y + rr))
        for yy in range(y0, y1 + 1):
            dy = yy + 0.5 - y
            dy2 = dy * dy
            base = yy * self.size
            for xx in range(x0, x1 + 1):
                dx = xx + 0.5 - x
                d2 = dx * dx + dy2
                if d2 < rr * rr:
                    a = min(1.0, rr - math.sqrt(d2))
                    k = base + xx
                    if a > self.cov.get(k, 0.0):
                        self.cov[k] = a

    def stroke(self, points, radius: float | None = None) -> "_Ink":
        import math as _m
        if radius is not None:
            self.r = radius
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            dist = _m.hypot(x1 - x0, y1 - y0)
            steps = max(1, int(dist / 0.3))
            for i in range(steps + 1):
                t = i / steps
                self.dab(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
        return self

    def composite(self, px, color: tuple[int, int, int] = (255, 220, 100)) -> None:
        cr, cg, cb = color
        for k, a in self.cov.items():
            y, x = divmod(k, self.size)
            bg = px[y][x]
            px[y][x] = (
                int(bg[0] + (cr - bg[0]) * a),
                int(bg[1] + (cg - bg[1]) * a),
                int(bg[2] + (cb - bg[2]) * a),
            )


def _arc(cx: float, cy: float, r: float, a0: float = 0.0,
         a1: float = 2 * math.pi, n: int = 128) -> list[tuple[float, float]]:
    """圆弧点列（参数方程）。"""
    return [(cx + r * math.cos(a0 + (a1 - a0) * i / n),
             cy + r * math.sin(a0 + (a1 - a0) * i / n)) for i in range(n + 1)]


def _bezier(p0, p1, p2, p3, n: int = 32) -> list[tuple[float, float]]:
    """三次贝塞尔曲线点列。"""
    out = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        out.append((
            u**3 * p0[0] + 3 * u*u*t * p1[0] + 3 * u*t*t * p2[0] + t**3 * p3[0],
            u**3 * p0[1] + 3 * u*u*t * p1[1] + 3 * u*t*t * p2[1] + t**3 * p3[1],
        ))
    return out


def _integral_curve(cx: float, cy: float, h: float = 38) -> list[tuple[float, float]]:
    """标准积分号 ∫ 的连续 S 笔画：上端向右钩、中部近竖直、下端向左钩。"""
    return (
        _bezier((cx + 16, cy - h), (cx + 4, cy - h), (cx - 8, cy - h + 4), (cx - 8, cy - h + 15))
        + _bezier((cx - 8, cy - h + 15), (cx - 5, cy - 10), (cx - 5, cy + 10), (cx - 2, cy + h - 15))[1:]
        + _bezier((cx - 2, cy + h - 15), (cx - 2, cy + h - 4), (cx - 6, cy + h), (cx - 16, cy + h))[1:]
    )


def _stroke_line(px, x0, y0, x1, y1, width: int = 2,
                 color: tuple[int, int, int] = (255, 220, 100),
                 bounds: int | None = None):
    """兼容接口：平滑抗锯齿直线（供等轴测棱线等调用）。"""
    ink = _Ink(bounds or len(px), radius=max(0.55, width / 2))
    ink.stroke([(x0, y0), (x1, y1)])
    ink.composite(px, color)
    return True


def _draw_symbol(px, sym: str, cx: int, cy: int):
    """标准数学字形（按 Cambria Math 校准）+ 亚像素抗锯齿矢量笔画。"""
    k = len(px) / 256.0
    ink = _Ink(len(px), radius=1.75 * k)
    # 统一放大比例，让符号在证书面上呈现徽章级视觉权重
    def trace(points, radius=None):
        return ink.stroke(
            [(cx + (x - cx) * 1.28 * k, cy + (y - cy) * 1.28 * k) for x, y in points],
            radius,
        )
    G = {
        # ∫ integral：连续 S 主笔画 + 上右钩 + 下左钩
        "integral": lambda: trace(_integral_curve(cx, cy)),
        # ∑ sigma：顶横 + 棱角化 S 折线 + 底横
        "sigma": lambda: trace([
            (cx + 26, cy - 26), (cx - 26, cy - 26),
            (cx + 3, cy), (cx - 26, cy + 26), (cx + 26, cy + 26),
        ]),
        # ∞ infinity：完整伯努利双纽线（水平双瓣 + 中心交叉）
        "infinity": lambda: trace([
            (cx + 32 * math.cos(t) / (1 + math.sin(t) ** 2),
             cy + 46 * math.sin(t) * math.cos(t) / (1 + math.sin(t) ** 2))
            for t in (2 * math.pi * i / 240 for i in range(241))
        ]),
        # ∂ partial：手写体 6 形（闭合圆 + 顶部伸出弧）
        "partial": lambda: (
            trace(_arc(cx, cy + 8, 15))
            and trace(_bezier((cx + 13, cy + 1), (cx + 21, cy - 10),
                              (cx + 22, cy - 20), (cx + 16, cy - 28)))
        ),
        # ∇ nabla：倒三角（顶边水平，尖朝下）
        "nabla": lambda: trace([
            (cx - 24, cy - 20), (cx + 24, cy - 20),
            (cx, cy + 26), (cx - 24, cy - 20),
        ]),
        # ⊗ tensor：完整圆 + 圆内交叉
        "tensor": lambda: (
            trace(_arc(cx, cy, 19))
            and trace([(cx - 13, cy - 13), (cx + 13, cy + 13)])
            and trace([(cx - 13, cy + 13), (cx + 13, cy - 13)])
        ),
        # ∮ contour：闭合路径积分号 = ∫ 主干贯穿腰部圆环（上右钩、下左钩）
        "contour": lambda: (
            trace(_integral_curve(cx, cy, 40))
            and trace(_arc(cx - 3, cy, 16))
        ),
        # π pi：顶横 + 两腿
        "pi": lambda: (
            trace([(cx - 18, cy - 18), (cx + 18, cy - 18)])
            and trace([(cx - 12, cy - 18), (cx - 12, cy + 22)])
            and trace([(cx + 12, cy - 18), (cx + 12, cy + 22)])
        ),
        # ≈ approx：双正弦波浪
        "approx": lambda: (
            trace([(cx - 24 + 48 * i / 48, cy - 9 + 5 * math.sin(2 * math.pi * i / 24))
                   for i in range(49)])
            and trace([(cx - 24 + 48 * i / 48, cy + 9 + 5 * math.sin(2 * math.pi * i / 24))
                       for i in range(49)])
        ),
        # ≠ notequal：两条平行横线 + 一条斜杠
        "notequal": lambda: (
            trace([(cx - 22, cy - 14), (cx + 22, cy - 14)])
            and trace([(cx - 22, cy + 14), (cx + 22, cy + 14)])
            and trace([(cx + 14, cy - 24), (cx - 14, cy + 24)])
        ),
        # ∈ element：右侧开口的 C 形 + 向右伸出的中横线
        "element": lambda: (
            trace(_arc(cx - 2, cy, 18, 0.55, 2 * math.pi - 0.55))
            and trace([(cx - 6, cy), (cx + 24, cy)])
        ),
        # ⊕ oplus：圆 + 十字
        "oplus": lambda: (
            trace(_arc(cx, cy, 18))
            and trace([(cx - 10, cy), (cx + 10, cy)])
            and trace([(cx, cy - 10), (cx, cy + 10)])
        ),
    }
    G[sym]()
    ink.composite(px)


def _face_pixels(sym: str, params: dict) -> list[list[tuple[int, int, int]]]:
    """单面纹理像素：真实数学字体字形（优先）+ 哈希参数化的数学图形。"""
    px = [[(6, 6, 16) for _ in range(TEX)] for _ in range(TEX)]
    k = TEX / 256.0
    c = TEX // 2
    _draw_grid(px, params["grid_density"])
    _draw_fractal(px, int(40 * k), int(40 * k), int(90 * k),
                  params["fractal_depth"], params["seed"])
    _draw_spiral(px, int(200 * k), int(200 * k), params["spiral_turns"],
                 params["seed"] % 7)
    try:
        from .glyph import composite_glyph
        ok = composite_glyph(px, sym, c, c)
    except (ImportError, OSError):
        ok = False
    if not ok:
        _draw_symbol(px, sym, c, c)  # 非 Windows / 无字体时的降级矢量笔画
    return px


def _face_texture(sym: str, kind: str, params: dict) -> bytes:
    return _png(TEX, TEX, _face_pixels(sym, params))


def _glb(manifest: dict, params: dict) -> bytes:
    """组装 glTF：六面各自绑定独立材质的证书立方体，JSON 内嵌出版物信息（AI 可读）。"""
    images, textures, materials, primitives = [], [], [], []
    face_metas = []
    for i, (name, sym, desc) in enumerate(FACES):
        png = _face_texture(sym, name, params)
        img_b64 = base64.b64encode(png).decode()
        images.append({"uri": f"data:image/png;base64,{img_b64}", "name": f"tex_{name}"})
        textures.append({"source": i})
        materials.append({"pbrMetallicRoughness": {"baseColorTexture": {"index": i},
                          "metallicFactor": 0.4, "roughnessFactor": 0.5},
                          "emissiveFactor": [0.15, 0.15, 0.2], "name": f"mat_{name}"})
        face_metas.append({"face": name, "symbol": sym, "desc": desc})

    # 六个面：单位立方体表面四边形（顶点坐标直接定义，UV 0..1）
    corners = {
        "front":    [(-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)],
        "back":     [(1, -1, -1), (-1, -1, -1), (-1, 1, -1), (1, 1, -1)],
        "right":    [(1, -1, -1), (1, -1, 1), (1, 1, 1), (1, 1, -1)],
        "left":     [(-1, -1, 1), (-1, -1, -1), (-1, 1, -1), (-1, 1, 1)],
        "top":      [(-1, 1, -1), (1, 1, -1), (1, 1, 1), (-1, 1, 1)],
        "bottom":   [(-1, -1, 1), (1, -1, 1), (1, -1, -1), (-1, -1, -1)],
    }
    pos, uv, face_indices = [], [], []
    vi = 0
    for name, sym, desc in FACES:
        c0, c1, c2, c3 = corners[name]
        base = vi
        for (u, v) in [(0, 0), (1, 0), (1, 1), (0, 1)]:
            pos.append([c0[j] + (c1[j] - c0[j]) * u + (c3[j] - c0[j]) * v
                       for j in range(3)])
            uv.append([u, v])
            vi += 1
        face_indices.append([base, base + 1, base + 2, base, base + 2, base + 3])

    # 每个面一条 primitive，绑定自己的 indices 与 material（否则六面会共用第一张纹理）
    for i, indices in enumerate(face_indices):
        primitives.append({
            "attributes": {"POSITION": 0, "TEXCOORD_0": 1},
            "indices": 2 + i, "material": i, "mode": 4,
        })

    gltf = {
        "asset": {"version": "2.0", "generator": "AIPub cert3d"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "certificate"}],
        "meshes": [{
            "primitives": primitives,
            "name": "aipub_certificate",
                "extras": {
                    "certificate": True,
                    "publication": manifest,
                    "author": (manifest.get("authors") or [{}])[0].get("human", ""),
                    "identity": manifest.get("identity") or None,
                    "reviews": manifest.get("reviews") or [],
                    "faces": face_metas,
                    "params": params,
                "readme": "AI 通道：本 JSON extras.publication 即出版物完整记录——"
                          "读它即可识别内容并按 cited_as 引用、按 access 协议调用。",
            },
        }],
        "materials": materials,
        "textures": textures,
        "images": images,
        "buffers": [{"byteLength": 0}],
        "bufferViews": [],
        "accessors": [],
    }
    # 内嵌 base64 buffer（positions + uvs + 六组 indices）
    pos_bytes = b"".join(struct.pack("<3f", *p) for p in pos)
    uv_bytes = b"".join(struct.pack("<2f", *u) for u in uv)
    idx_parts = [b"".join(struct.pack("<H", i) for i in ind) for ind in face_indices]
    buf = pos_bytes + uv_bytes + b"".join(idx_parts)
    gltf["buffers"] = [{"uri": "data:application/octet-stream;base64,"
                        + base64.b64encode(buf).decode(), "byteLength": len(buf)}]
    gltf["bufferViews"] = [
        {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_bytes), "target": 34962},
        {"buffer": 0, "byteOffset": len(pos_bytes), "byteLength": len(uv_bytes),
         "target": 34962},
    ]
    offset = len(pos_bytes) + len(uv_bytes)
    for part in idx_parts:
        gltf["bufferViews"].append(
            {"buffer": 0, "byteOffset": offset, "byteLength": len(part),
             "target": 34963}
        )
        offset += len(part)
    gltf["accessors"] = [
        {"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3",
         "min": [min(p[j] for p in pos) for j in range(3)],
         "max": [max(p[j] for p in pos) for j in range(3)]},
        {"bufferView": 1, "componentType": 5126, "count": len(uv), "type": "VEC2"},
    ]
    for j, ind in enumerate(face_indices):
        gltf["accessors"].append(
            {"bufferView": 2 + j, "componentType": 5123, "count": len(ind),
             "type": "SCALAR", "min": [min(ind)], "max": [max(ind)]}
        )
    return json.dumps(gltf, ensure_ascii=False).encode("utf-8")


def _gltf_to_glb(gltf_bytes: bytes) -> bytes:
    """JSON glTF → 二进制 glb（Windows 3D 查看器可直接打开）。"""
    import struct

    gltf = json.loads(gltf_bytes)
    bin_data = b""
    for buf in gltf.get("buffers", []):
        uri = buf.get("uri", "")
        if uri.startswith("data:"):
            bin_data += base64.b64decode(uri.split(",", 1)[1])
            del buf["uri"]
    gltf["buffers"] = [{"byteLength": len(bin_data)}]
    json_bytes = json.dumps(gltf, ensure_ascii=False).encode("utf-8")
    json_pad = (4 - len(json_bytes) % 4) % 4
    bin_pad = (4 - len(bin_data) % 4) % 4

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack("<I", len(data)) + tag + data + b"\x00" * ((4 - len(data) % 4) % 4 or 0)

    body = chunk(b"JSON", json_bytes + b" " * json_pad) + \
        (chunk(b"BIN", bin_data + b"\x00" * bin_pad) if bin_data else b"")
    total = 12 + len(body)
    return struct.pack("<III", 0x46546C67, 2, total) + body


def render_preview(params: dict) -> bytes:
    """纯标准库等轴测 3D 证书渲染（front/right/top 三面 → 512×512 PNG）。"""
    size = 512
    px = [[(6, 6, 16) for _ in range(size)] for _ in range(size)]
    for k in range(0, size, 32):  # 背景淡网格
        for t in range(size):
            px[k][t] = (10, 22, 38)
            px[t][k] = (10, 22, 38)

    O, R, F, L = (256, 70), (416, 160), (256, 250), (96, 160)
    L2, F2, R2 = (96, 340), (256, 430), (416, 340)
    faces = [
        (_face_pixels("integral", params), L, F, L2),   # 左面 ∫
        (_face_pixels("nabla", params), F, R, F2),      # 右面 ∇
        (_face_pixels("contour", params), O, R, L),     # 顶面 ∮
    ]
    for tex, p0, p1, p3 in faces:
        e1 = (p1[0] - p0[0], p1[1] - p0[1])
        e2 = (p3[0] - p0[0], p3[1] - p0[1])
        det = e1[0] * e2[1] - e1[1] * e2[0]
        quad = (p0, p1, (p1[0] + p3[0] - p0[0], p1[1] + p3[1] - p0[1]), p3)
        x0 = max(0, min(p[0] for p in quad))
        x1 = min(size - 1, max(p[0] for p in quad))
        y0 = max(0, min(p[1] for p in quad))
        y1 = min(size - 1, max(p[1] for p in quad))
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                dx, dy = x - p0[0], y - p0[1]
                u = (dx * e2[1] - dy * e2[0]) / det
                v = (dy * e1[0] - dx * e1[1]) / det
                if 0 <= u < 1 and 0 <= v < 1:
                    px[y][x] = tex[int(v * (len(tex) - 1))][int(u * (len(tex[0]) - 1))]
    # 外轮廓与棱线（青色高光）
    edge = (0, 210, 255)
    for a, b in [(O, R), (O, L), (L, F), (F, R), (R, R2),
                 (F, F2), (L, L2), (L2, F2), (F2, R2)]:
        _stroke_line(px, a[0], a[1], b[0], b[1], 3, (0, 90, 130), size)
        _stroke_line(px, a[0], a[1], b[0], b[1], 1, edge, size)
    return _png(size, size, px)


def generate(manifest: dict, out_path: Path) -> Path:
    """出版物的内容哈希驱动六面图案 → glTF 3D 证书（同时产出 .glb 与 .png）。"""
    content = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    params = _hash_params(content)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    gltf_bytes = _glb(manifest, params)
    out_path.write_bytes(gltf_bytes)
    glb_path = out_path.with_suffix(".glb")
    glb_path.write_bytes(_gltf_to_glb(gltf_bytes))
    out_path.with_name("certificate-3d.png").write_bytes(render_preview(params))
    return glb_path
