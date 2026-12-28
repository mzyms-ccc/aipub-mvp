"""3D 出版证书（glTF）：六面证书，数学符号 + 内容驱动几何图案。

- 通用机制：任何出版物出版后 `aipub cert3d` 直接产出独一无二的 3D 证书
- 六个面各承载出版物一个维度，合成完整证书
- 底层 glTF JSON 内嵌出版物完整信息——AI 直接读模型即可识别内容
- 图案 = 数学符号（点阵字体）+ 内容哈希参数化的数学图形（分形/螺旋/网格）
- 纯 Python 标准库：手写 PNG 编码器（zlib）+ 8x8 点阵数学字体
"""
from __future__ import annotations

import base64
import hashlib
import json
import struct
import zlib
from pathlib import Path

# ── 8x8 点阵数学字体（每符号 8 字节，bit7..bit0 = 行0..行7）──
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
            if 0 <= x < 256 and 0 <= y < 256:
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
        if 0 <= x < 256 and 0 <= y < 256:
            px[y][x] = (255, 0, 200)


def _draw_grid(px, density):
    """数学网格（内收，不贴边；内嵌单一细框，避免与立方体棱边叠成双线）。"""
    step = max(16, 256 // density)
    for i in range(step, 256 - step, step):
        for j in range(8, 248):
            px[j][i] = (0, 120, 160)
        for x in range(8, 248):
            px[i][x] = (0, 120, 160)
    for k in range(8, 248):
        px[8][k] = (0, 170, 220)
        px[247][k] = (0, 170, 220)
        px[k][8] = (0, 170, 220)
        px[k][247] = (0, 170, 220)


def _stroke_circle(px, cx, cy, r: int, width: int = 2, gap: float = 0.0):
    """圆弧（参数方程 + 粗细，gap=弧度缺口，用于 ∈ 等开口符号）。"""
    import math
    if gap <= 0:
        a0, a1 = 0.0, 2 * math.pi
    else:
        a0, a1 = gap / 2, 2 * math.pi - gap / 2
    pts = max(48, int(r * 10))
    for i in range(pts + 1):
        t = a0 + (a1 - a0) * i / pts
        x, y = cx + r * math.cos(t), cy + r * math.sin(t)
        for dx in range(width):
            for dy in range(width):
                xx, yy = int(round(x)) + dx - width // 2, int(round(y)) + dy - width // 2
                if 0 <= xx < 256 and 0 <= yy < 256:
                    px[yy][xx] = (255, 220, 100)
    return True


def _stroke_line(px, x0, y0, x1, y1, width: int = 2,
                 color: tuple[int, int, int] = (255, 220, 100),
                 bounds: int = 256):
    """Bresenham 粗直线。"""
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    x, y = x0, y0
    while True:
        for ox in range(width):
            for oy in range(width):
                xx, yy = x + ox - width // 2, y + oy - width // 2
                if 0 <= xx < bounds and 0 <= yy < bounds:
                    px[yy][xx] = color
        if x == x1 and y == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x += sx
        if e2 < dx:
            err += dx
            y += sy
    return True


def _stroke_polyline(px, points, width: int = 2,
                     color: tuple[int, int, int] = (255, 220, 100),
                     bounds: int = 256):
    """按点列绘制连续折线（分段 Bresenham）。"""
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        _stroke_line(px, int(round(x0)), int(round(y0)),
                     int(round(x1)), int(round(y1)), width, color, bounds)
    return True


def _stroke_lemniscate(px, cx, cy, r: int, width: int = 2):
    """完整伯努利双纽线（∞：水平双瓣 + 中心交叉，参数 t=0..2π）。"""
    import math
    pts = 200
    prev = None
    for i in range(pts + 1):
        t = 2 * math.pi * i / pts
        denom = 1 + math.sin(t) ** 2
        x = cx + r * math.cos(t) / denom
        y = cy + 1.45 * r * math.sin(t) * math.cos(t) / denom
        if prev:
            _stroke_line(px, int(round(prev[0])), int(round(prev[1])),
                         int(round(x)), int(round(y)), width)
        prev = (x, y)
    return True


def _stroke_wave(px, cx, cy, amp: float = 5.0, width: int = 2):
    """正弦波（≈ 的单条波浪）。"""
    import math
    pts = []
    for i in range(49):
        x = cx - 24 + 48 * i / 48
        y = cy + amp * math.sin(2 * math.pi * (x - cx) / 24)
        pts.append((x, y))
    return _stroke_polyline(px, pts, width)


def _integral_spine(px, cx, cy, h: float = 34, amp: float = 14, width: int = 2):
    """积分号 ∫ 的拉长 S 形主笔画（上左凸、下右凸，两端接钩）。"""
    import math
    pts = []
    for i in range(65):
        t = -1 + 2 * i / 64
        pts.append((cx + amp * math.sin(math.pi * t), cy + h * t))
    return _stroke_polyline(px, pts, width)


def _draw_symbol(px, sym: str, cx: int, cy: int):
    """矢量笔画数学符号（严格按数学字形绘制，替代早期点阵与近似笔画）。"""
    G = {
        # ∫ integral：拉长 S 形主笔画 + 上右钩 + 下左钩
        "integral": lambda: (
            _integral_spine(px, cx, cy)
            and _stroke_line(px, cx, cy - 34, cx + 12, cy - 34)
            and _stroke_line(px, cx, cy + 34, cx - 12, cy + 34)
        ),
        # ∑ sigma：顶横 + 中间朝右尖折（棱角化 S）+ 底横
        "sigma": lambda: _stroke_polyline(px, [
            (cx + 26, cy - 26), (cx - 26, cy - 26),
            (cx + 3, cy), (cx - 26, cy + 26), (cx + 26, cy + 26),
        ]),
        # ∞ infinity：完整双纽线（不是单条波浪，也不是两个分离圆）
        "infinity": lambda: _stroke_lemniscate(px, cx, cy, 32),
        # ∂ partial：手写体 6 形（闭合圆 + 顶部伸出弧）
        "partial": lambda: (
            _stroke_circle(px, cx, cy + 8, 15)
            and _stroke_polyline(px, [
                (cx + 14, cy), (cx + 17, cy - 12), (cx + 21, cy - 26),
            ])
        ),
        # ∇ nabla：倒三角（顶边水平，尖朝下）
        "nabla": lambda: _stroke_polyline(px, [
            (cx - 24, cy - 20), (cx + 24, cy - 20),
            (cx, cy + 26), (cx - 24, cy - 20),
        ]),
        # ⊗ tensor：完整圆 + 圆内交叉
        "tensor": lambda: (
            _stroke_circle(px, cx, cy, 19)
            and _stroke_line(px, cx - 14, cy - 14, cx + 14, cy + 14)
            and _stroke_line(px, cx - 14, cy + 14, cx + 14, cy - 14)
        ),
        # ∮ contour：闭合路径积分号 = ∫ 的上下钩 + 腰部完整圆
        "contour": lambda: (
            _stroke_circle(px, cx, cy, 16)
            and _stroke_polyline(px, [
                (cx + 14, cy - 34), (cx + 3, cy - 34),
                (cx - 8, cy - 30), (cx - 12, cy - 24), (cx - 12, cy - 16),
            ])
            and _stroke_polyline(px, [
                (cx + 12, cy + 16), (cx + 12, cy + 24),
                (cx + 8, cy + 30), (cx - 3, cy + 34), (cx - 14, cy + 34),
            ])
        ),
        # π pi：顶横 + 两腿
        "pi": lambda: (
            _stroke_line(px, cx - 18, cy - 18, cx + 18, cy - 18)
            and _stroke_line(px, cx - 12, cy - 18, cx - 12, cy + 22)
            and _stroke_line(px, cx + 12, cy - 18, cx + 12, cy + 22)
        ),
        # ≈ approx：双正弦波浪
        "approx": lambda: (
            _stroke_wave(px, cx, cy - 9)
            and _stroke_wave(px, cx, cy + 9)
        ),
        # ≠ notequal：两条平行横线 + 一条斜杠
        "notequal": lambda: (
            _stroke_line(px, cx - 22, cy - 14, cx + 22, cy - 14)
            and _stroke_line(px, cx - 22, cy + 14, cx + 22, cy + 14)
            and _stroke_line(px, cx + 14, cy - 24, cx - 14, cy + 24)
        ),
        # ∈ element：右侧开口的 C 形 + 向右伸出的中横线
        "element": lambda: (
            _stroke_circle(px, cx - 2, cy, 18, gap=1.1)
            and _stroke_line(px, cx - 6, cy, cx + 24, cy)
        ),
        # ⊕ oplus：圆 + 十字
        "oplus": lambda: (
            _stroke_circle(px, cx, cy, 18)
            and _stroke_line(px, cx - 10, cy, cx + 10, cy)
            and _stroke_line(px, cx, cy - 10, cx, cy + 10)
        ),
    }
    G[sym]()


def _face_pixels(sym: str, params: dict) -> list[list[tuple[int, int, int]]]:
    """单面纹理像素：数学符号 + 哈希参数化的数学图形。"""
    px = [[(6, 6, 16) for _ in range(256)] for _ in range(256)]
    _draw_grid(px, params["grid_density"])
    _draw_fractal(px, 40, 40, 90, params["fractal_depth"], params["seed"])
    _draw_spiral(px, 200, 200, params["spiral_turns"], params["seed"] % 7)
    _draw_symbol(px, sym, 128, 128)
    return px


def _face_texture(sym: str, kind: str, params: dict) -> bytes:
    return _png(256, 256, _face_pixels(sym, params))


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
                    px[y][x] = tex[int(v * 255)][int(u * 255)]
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
