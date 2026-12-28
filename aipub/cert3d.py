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
    """数学网格。"""
    step = max(8, 256 // density)
    for i in range(0, 256, step):
        for j in range(256):
            px[j][i] = (0, 120, 160)
        for x in range(256):
            px[i][x] = (0, 120, 160)


def _stroke_circle(px, cx, cy, r: int, width: int = 2, gap: float = 0.0):
    """抗锯齿感圆弧（参数方程 + 粗细，gap=弧度缺口用于 ∮）。"""
    import math
    if gap <= 0:
        a0, a1 = 0.0, 2 * math.pi
    else:
        a0, a1 = gap / 2, 2 * math.pi - gap / 2
    pts = max(24, int(r * 6))
    for i in range(pts + 1):
        t = a0 + (a1 - a0) * i / pts
        x, y = cx + r * math.cos(t), cy + r * math.sin(t)
        for dx in range(width):
            for dy in range(width):
                    xx, yy = int(x) + dx - width // 2, int(y) + dy - width // 2
                    if 0 <= xx < 256 and 0 <= yy < 256:
                        px[yy][xx] = (255, 220, 100)
    return True


def _stroke_line(px, x0, y0, x1, y1, width: int = 2):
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
                    if 0 <= xx < 256 and 0 <= yy < 256:
                        px[yy][xx] = (255, 220, 100)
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


def _stroke_lemniscate(px, cx, cy, r: int, width: int = 2):
    """双纽线（∞ 连续曲线，参数方程）。"""
    import math
    pts = 120
    prev = None
    for i in range(pts + 1):
        t = math.pi * i / pts
        denom = 1 + math.sin(t) ** 2
        x = cx + r * math.cos(t) / denom
        y = cy + r * math.sin(t) * math.cos(t) / denom
        if prev:
            _stroke_line(px, int(prev[0]), int(prev[1]), int(x), int(y), width)
        prev = (x, y)
    return True


def _draw_symbol(px, sym: str, cx: int, cy: int):
    """矢量笔画数学符号（圆弧/直线/三角——细腻渲染，替代点阵）。"""
    G = {
        # ∫ integral：竖干 + 上下钩
        "integral": lambda: (
            _stroke_line(px, cx + 6, cy - 34, cx + 6, cy + 34)
            and _stroke_circle(px, cx - 4, cy - 34, 10)
            and _stroke_circle(px, cx - 4, cy + 34, 10)
        ),
        # ∑ sigma：上横、斜线、下横
        "sigma": lambda: (
            _stroke_line(px, cx - 18, cy - 24, cx + 18, cy - 24)
            and _stroke_line(px, cx - 22, cy + 24, cx + 22, cy + 24)
            and _stroke_line(px, cx + 14, cy - 18, cx - 18, cy + 18)
        ),
        # ∞ infinity：连续双纽线（lemniscate，不是两个分离圆）
        "infinity": lambda: _stroke_lemniscate(px, cx, cy, 18),
        # ∂ partial：弧 + 尾
        "partial": lambda: (
            _stroke_circle(px, cx, cy - 16, 13, gap=1.2)
            and _stroke_line(px, cx - 12, cy + 6, cx - 22, cy + 26)
        ),
        # ∇ nabla：三角
        "nabla": lambda: (
            _stroke_line(px, cx, cy - 22, cx - 20, cy + 16)
            and _stroke_line(px, cx, cy - 22, cx + 20, cy + 16)
            and _stroke_line(px, cx - 20, cy + 16, cx + 20, cy + 16)
        ),
        # ⊗ tensor：圆 + 交叉
        "tensor": lambda: (
            _stroke_circle(px, cx, cy, 16)
            and _stroke_line(px, cx - 11, cy - 11, cx + 11, cy + 11)
            and _stroke_line(px, cx - 11, cy + 11, cx + 11, cy - 11)
        ),
        # ∮ contour：带缺口的圆
        "contour": lambda: _stroke_circle(px, cx, cy, 18, gap=0.9),
        # π pi：顶横 + 两腿
        "pi": lambda: (
            _stroke_line(px, cx - 16, cy - 16, cx + 16, cy - 16)
            and _stroke_line(px, cx - 12, cy - 16, cx - 12, cy + 22)
            and _stroke_line(px, cx + 12, cy - 16, cx + 12, cy + 22)
        ),
        # ≈ approx：双波浪横线
        "approx": lambda: (
            _stroke_line(px, cx - 18, cy - 8, cx - 6, cy - 12)
            and _stroke_line(px, cx - 6, cy - 12, cx + 6, cy - 4)
            and _stroke_line(px, cx + 6, cy - 4, cx + 18, cy - 8)
            and _stroke_line(px, cx - 18, cy + 8, cx - 6, cy + 4)
            and _stroke_line(px, cx - 6, cy + 4, cx + 6, cy + 12)
            and _stroke_line(px, cx + 6, cy + 12, cx + 18, cy + 8)
        ),
        # ≠ notequal：两条交叉的完整斜线（X 形，在中心相交）
        "notequal": lambda: (
            _stroke_line(px, cx - 18, cy - 16, cx + 18, cy + 16)
            and _stroke_line(px, cx - 18, cy + 16, cx + 18, cy - 16)
        ),
        # ∈ element：圆 + 斜线
        "element": lambda: (
            _stroke_circle(px, cx - 4, cy, 14)
            and _stroke_line(px, cx + 6, cy - 16, cx + 20, cy + 12)
        ),
        # ⊕ oplus：圆 + 十字
        "oplus": lambda: (
            _stroke_circle(px, cx, cy, 15)
            and _stroke_line(px, cx - 9, cy, cx + 9, cy)
            and _stroke_line(px, cx, cy - 9, cx, cy + 9)
        ),
    }
    G[sym]()


def _face_texture(sym: str, kind: str, params: dict) -> bytes:
    """单面纹理：数学符号 + 哈希参数化的数学图形（原版 256 渲染）。"""
    px = [[(6, 6, 16) for _ in range(256)] for _ in range(256)]
    _draw_grid(px, params["grid_density"])
    _draw_fractal(px, 40, 40, 90, params["fractal_depth"], params["seed"])
    _draw_spiral(px, 200, 200, params["spiral_turns"], params["seed"] % 7)
    _draw_symbol(px, sym, 128, 128)
    return _png(256, 256, px)


def _glb(manifest: dict, params: dict) -> bytes:
    """组装 glTF：六面平面拼成证书立方体，JSON 内嵌出版物信息（AI 可读）。"""
    images, textures, materials, meshes = [], [], [], []
    face_metas = []
    for i, (name, sym, desc) in enumerate(FACES):
        png = _face_texture(sym, name, params)
        img_b64 = base64.b64encode(png).decode()
        images.append({"uri": f"data:image/png;base64,{img_b64}", "name": f"tex_{name}"})
        textures.append({"source": i})
        materials.append({"pbrMetallicRoughness": {"baseColorTexture": {"index": i},
                          "metallicFactor": 0.4, "roughnessFactor": 0.5},
                          "emissiveFactor": [0.15, 0.15, 0.2], "name": f"mat_{name}"})
        meshes.append({"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 0},
                                       "material": i, "mode": 4}], "name": f"face_{name}"})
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
    pos, uv, idx = [], [], []
    vi = 0
    for i, (name, sym, desc) in enumerate(FACES):
        c0, c1, c2, c3 = corners[name]
        base = vi
        for (u, v) in [(0, 0), (1, 0), (1, 1), (0, 1)]:
            pos.append([c0[j] + (c1[j] - c0[j]) * u + (c3[j] - c0[j]) * v
                       for j in range(3)])
            uv.append([u, v])
            vi += 1
        idx += [base, base + 1, base + 2, base, base + 2, base + 3]

    gltf = {
        "asset": {"version": "2.0", "generator": "AIPub cert3d"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "certificate"}],
        "meshes": [{
            "primitives": [{
                "attributes": {"POSITION": 0, "TEXCOORD_0": 1},
                "indices": 2, "mode": 4,
            }],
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
    # 简化路径：内嵌 base64 buffer（positions + uvs + indices）
    pos_bytes = b"".join(struct.pack("<3f", *p) for p in pos)
    uv_bytes = b"".join(struct.pack("<2f", *u) for u in uv)
    idx_bytes = b"".join(struct.pack("<H", i) for i in idx)
    buf = pos_bytes + uv_bytes + idx_bytes
    gltf["buffers"] = [{"uri": "data:application/octet-stream;base64,"
                        + base64.b64encode(buf).decode(), "byteLength": len(buf)}]
    gltf["bufferViews"] = [
        {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_bytes)},
        {"buffer": 0, "byteOffset": len(pos_bytes), "byteLength": len(uv_bytes)},
        {"buffer": 0, "byteOffset": len(pos_bytes) + len(uv_bytes),
         "byteLength": len(idx_bytes), "target": 34963},
    ]
    gltf["accessors"] = [
        {"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3"},
        {"bufferView": 1, "componentType": 5126, "count": len(uv), "type": "VEC2"},
        {"bufferView": 2, "componentType": 5123, "count": len(idx), "type": "SCALAR"},
    ]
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


def generate(manifest: dict, out_path: Path) -> Path:
    """出版物的内容哈希驱动六面图案 → glTF 3D 证书（同时产出 .glb 容器版）。"""
    content = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    params = _hash_params(content)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(_glb(manifest, params))
    glb_path = out_path.with_suffix(".glb")
    glb_path.write_bytes(_gltf_to_glb(_glb(manifest, params)))
    return glb_path
