"""系统数学字体真实字形光栅化（Windows GDI + 超采样，纯 Python 标准库）。

手绘近似曲线永远无法 100% 复现专业数学字体的笔形（尤其 ∮ 这种一笔连写的
闭合路径积分号）。本模块直接用系统数学字体的 Unicode 字形轮廓，
4x 超采样 + 包围盒自动居中 + 盒式降采样，得到平滑抗锯齿覆盖度。

按符号择优选字体：Segoe UI Symbol 的 ∇ 三个角均被平切成六角形，
改用 Arial Unicode MS 的真尖角字形；∮ 等仍用 Segoe UI Symbol 的标准笔形。

非 Windows 或无字体时返回 None，由调用方降级到内置矢量笔画。
"""
from __future__ import annotations

import ctypes
import functools
import sys
from ctypes import wintypes

SYMBOL_CHARS = {
    "integral": "\u222b",   # ∫
    "sigma": "\u2211",      # ∑
    "infinity": "\u221e",   # ∞
    "partial": "\u2202",    # ∂
    "nabla": "\u2207",      # ∇
    "tensor": "\u2297",     # ⊗
    "contour": "\u222e",    # ∮
    "pi": "\u03c0",         # π
    "approx": "\u2248",     # ≈
    "notequal": "\u2260",   # ≠
    "element": "\u2208",    # ∈
    "oplus": "\u2295",      # ⊕
}

FONT_FAMILY = "Segoe UI Symbol"  # GDI 下完整覆盖数学运算符（Cambria Math 在 GDI 下 ∮ 缺字形）
# 逐符号字体优先级：∇ 在 Segoe UI Symbol 中三个角被平切（三角变六角），
# Arial Unicode MS 给出真正的尖角倒三角；其余符号 Segoe UI Symbol 笔形最标准。
FONT_PREFERENCE = {
    "nabla": ("Arial Unicode MS", FONT_FAMILY),
}
_FONT_WEIGHT = 600     # Semibold：笔画更饱满，避免细线降采样后发虚
_SUPER = 1024          # 超采样画布边长
_FONT_PX = 700         # 逻辑字号（像素）
_TARGET_RATIO = 0.44   # 符号高度占纹理边长比例


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def _raster_super(char: str, font_name: str,
                  weight: int = _FONT_WEIGHT) -> tuple[bytes, int] | None:
    """在 _SUPER×_SUPER 32bpp DIB 上以白色绘制字符，返回 BGRA 原始字节。"""
    try:
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
    except (AttributeError, OSError):
        return None

    gdi32.CreateFontW.argtypes = [
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
        ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
        ctypes.c_wchar_p,
    ]
    gdi32.CreateFontW.restype = wintypes.HFONT
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC, ctypes.POINTER(_BITMAPINFO), ctypes.c_uint,
        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, ctypes.c_uint,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.TextOutW.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int,
                               ctypes.c_wchar_p, ctypes.c_int]
    gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetTextColor.argtypes = [wintypes.HDC, ctypes.c_uint]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]

    hdc = user32.GetDC(None)
    if not hdc:
        return None
    memdc = gdi32.CreateCompatibleDC(hdc)
    bmi = _BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = _SUPER
    bmi.bmiHeader.biHeight = _SUPER   # bottom-up（GDI TextOut 对负高度 DIB 不出墨）
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0   # BI_RGB
    bits = ctypes.c_void_p()
    hbmp = gdi32.CreateDIBSection(memdc, ctypes.byref(bmi), 0,
                                  ctypes.byref(bits), None, 0)
    if not hbmp or not bits.value:
        user32.ReleaseDC(None, hdc)
        return None
    old_bmp = gdi32.SelectObject(memdc, hbmp)
    font = gdi32.CreateFontW(
        -_FONT_PX, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, font_name
    )  # ANTIALIASED_QUALITY=4（灰度 AA，避免 ClearType 子像素色边）
    if not font:
        gdi32.SelectObject(memdc, old_bmp)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(memdc)
        user32.ReleaseDC(None, hdc)
        return None
    old_font = gdi32.SelectObject(memdc, font)
    gdi32.SetBkMode(memdc, 1)          # TRANSPARENT
    gdi32.SetTextColor(memdc, 0xFFFFFF)
    gdi32.TextOutW(memdc, 120, 120, char, 1)
    raw = ctypes.string_at(bits.value, _SUPER * _SUPER * 4)
    gdi32.SelectObject(memdc, old_font)
    gdi32.SelectObject(memdc, old_bmp)
    gdi32.DeleteObject(font)
    gdi32.DeleteObject(hbmp)
    gdi32.DeleteDC(memdc)
    user32.ReleaseDC(None, hdc)
    return raw, _SUPER


@functools.lru_cache(maxsize=64)
def _coverage_for_font(sym: str, size: int,
                       font_name: str) -> list[list[float]] | None:
    """单一字体下的字形覆盖度；缺字形或不可用时返回 None。"""
    res = _raster_super(SYMBOL_CHARS[sym], font_name)
    if res is None:
        return None
    raw, s = res
    # R 通道即灰度覆盖度（白字透明底）；bottom-up DIB 需逐行翻转为 top-down
    lum = b"".join(raw[(s - 1 - y) * s * 4: (s - y) * s * 4: 4] for y in range(s))
    xs, ys = [], []
    for y in range(s):
        row = y * s
        for x in range(s):
            if lum[row + x] > 2:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    bw, bh = x1 - x0 + 1, y1 - y0 + 1
    # 等比缩放：高度占目标 _TARGET_RATIO，宽度不超过 0.5
    scale = min(size * _TARGET_RATIO / bh, size * 0.5 / bw)
    dw, dh = bw * scale, bh * scale
    ox, oy = (size - dw) / 2, (size - dh) / 2
    out = [[0.0] * size for _ in range(size)]
    # 1024→256 为 4× 缩小：每个目标像素覆盖 4×4 源区域，须 16 点完整盒式平均。
    # 旧版仅采 2×2（漏采 75%），细笔画被平均变淡、边缘发虚。
    taps = (0.125, 0.375, 0.625, 0.875)
    for y in range(size):
        sy0 = y0 + (y - oy) / scale
        sy1 = y0 + (y + 1 - oy) / scale
        for x in range(size):
            sx0 = x0 + (x - ox) / scale
            sx1 = x0 + (x + 1 - ox) / scale
            acc = 0.0
            for ky in taps:
                iy = int(sy0 + (sy1 - sy0) * ky)
                if iy < 0 or iy >= s:
                    continue
                row = iy * s
                for kx in taps:
                    ix = int(sx0 + (sx1 - sx0) * kx)
                    if 0 <= ix < s:
                        acc += lum[row + ix]
            if acc:
                a = acc / (255.0 * 16)
                # 收紧低覆盖度雾化边缘，保留抗锯齿但笔画更利落
                out[y][x] = min(1.0, max(0.0, (a - 0.06) / 0.86))
    return out


def glyph_coverage(sym: str, size: int = 256,
                   font_name: str | None = None) -> list[list[float]] | None:
    """返回 size×size 的 0..1 字形覆盖度；按符号字体偏好依次尝试。"""
    if sys.platform != "win32" or sym not in SYMBOL_CHARS:
        return None
    fonts = (font_name,) if font_name else FONT_PREFERENCE.get(sym, (FONT_FAMILY,))
    for f in fonts:
        cov = _coverage_for_font(sym, size, f)
        if cov is not None:
            return cov
    return None


def composite_glyph(px: list[list[tuple[int, int, int]]], sym: str,
                    cx: int, cy: int,
                    color: tuple[int, int, int] = (255, 220, 100)) -> bool:
    """把真实字形覆盖度合成到纹理像素；成功返回 True，否则 False（触发降级）。"""
    cov = glyph_coverage(sym, len(px))
    if cov is None:
        return False
    cr, cg, cb = color
    size = len(px)
    for y in range(size):
        crow = cov[y]
        prow = px[y]
        for x in range(size):
            a = crow[x]
            if a > 0.004:
                bg = prow[x]
                prow[x] = (
                    int(bg[0] + (cr - bg[0]) * a),
                    int(bg[1] + (cg - bg[1]) * a),
                    int(bg[2] + (cb - bg[2]) * a),
                )
    return True
