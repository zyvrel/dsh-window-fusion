# -*- coding: utf-8 -*-
"""用原生分层窗口画一个白色小突起（真正带抗锯齿的圆角胶囊）。

做法：
    窗口加 WS_EX_LAYERED，自己准备一块 32 位 DIB（自上而下），
    用 GDI 画出白色胶囊和文字，再按几何算出每个像素的覆盖率写进 alpha 通道，
    RGB 按 alpha 预乘，最后 UpdateLayeredWindow 一次性贴上去。

    这样窗口形状完全由像素决定，不存在"透明色键不生效"的问题。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt

import win32 as w

try:  # DSH's bundled Python ships Pillow; fall back to the GDI painter if missing.
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except Exception:  # pragma: no cover - exercised only in a bare Python
    Image = None

gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
user32 = w.user32

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", wt.BYTE), ("BlendFlags", wt.BYTE),
                ("SourceConstantAlpha", wt.BYTE), ("AlphaFormat", wt.BYTE)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.POINTER(BITMAPINFO), wt.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
gdi32.CreateDIBSection.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.CreateSolidBrush.argtypes = [wt.COLORREF]
gdi32.CreateSolidBrush.restype = wt.HBRUSH
gdi32.GetStockObject.argtypes = [ctypes.c_int]
gdi32.GetStockObject.restype = wt.HGDIOBJ
gdi32.RoundRect.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                            ctypes.c_int, ctypes.c_int, ctypes.c_int]
gdi32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
gdi32.SetTextColor.argtypes = [wt.HDC, wt.COLORREF]
gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR]
gdi32.CreateFontW.restype = wt.HFONT
gdi32.GetTextExtentPoint32W.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int,
                                        ctypes.POINTER(wt.SIZE)]
user32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT),
                                       ctypes.POINTER(wt.SIZE), wt.HDC,
                                       ctypes.POINTER(wt.POINT), wt.COLORREF,
                                       ctypes.POINTER(BLENDFUNCTION), wt.DWORD]
user32.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int,
                             ctypes.POINTER(wt.RECT), wt.UINT]
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]


def _coverage(x: float, y: float, w0: float, h0: float, r: float) -> float:
    """点到圆角矩形内部的有符号距离 → 0..1 覆盖率。"""
    cx = min(max(x, r), w0 - r)
    cy = min(max(y, r), h0 - r)
    dx = x - cx
    dy = y - cy
    d = (dx * dx + dy * dy) ** 0.5
    return max(0.0, min(1.0, r - d + 0.5))


def paint(hwnd: int, width: int, height: int, text: str,
          ink=(28, 28, 34), radius: int = 8,
          font_name: str = "Segoe UI", font_px: int = -12) -> None:
    """把窗口画成一颗白色胶囊，上面写 text。"""
    if isinstance(ink, str):
        h = ink.lstrip("#")
        ink = (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return
    hdc = gdi32.CreateCompatibleDC(hdc_screen)
    bits = ctypes.c_void_p()
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = width
    bi.bmiHeader.biHeight = -height
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bi.bmiHeader.biCompression = 0
    hbm = gdi32.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    if not hbm or not bits.value:
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(0, hdc_screen)
        return
    old = gdi32.SelectObject(hdc, hbm)
    brush = None
    font = None
    try:
        # 整块先清成透明黑
        ctypes.memset(bits, 0, width * height * 4)
        # 先铺一圈描边，保证在白色标题栏上也能看见
        border = gdi32.CreateSolidBrush(0x00FFFFFF)      # 白边
        gdi32.SelectObject(hdc, border)
        gdi32.RoundRect(hdc, 0, 0, width, height, radius * 2, radius * 2)
        gdi32.DeleteObject(border)
        # 白色胶囊（内缩 1px 露出描边）
        brush = gdi32.CreateSolidBrush(0x00FFFFFF)
        gdi32.SelectObject(hdc, brush)
        gdi32.RoundRect(hdc, 1, 1, width - 1, height - 1,
                        (radius - 1) * 2, (radius - 1) * 2)
        # 文字
        font = gdi32.CreateFontW(font_px, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0,
                                 font_name)
        gdi32.SelectObject(hdc, font)
        gdi32.SetBkMode(hdc, 1)
        gdi32.SetTextColor(hdc, ink[0] | (ink[1] << 8) | (ink[2] << 16))
        sz = wt.SIZE()
        gdi32.GetTextExtentPoint32W(hdc, text, len(text), ctypes.byref(sz))
        tx = (width - sz.cx) // 2
        ty = (height - sz.cy) // 2
        rc = wt.RECT(tx, ty, width, height)
        user32.DrawTextW(hdc, text, len(text), ctypes.byref(rc),
                         0x00000000 | 0x00000001)   # LEFT | VCENTER
        # 写 alpha：几何覆盖率 + 预乘
        raw = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
        for yy in range(height):
            for xx in range(width):
                cov = _coverage(xx + 0.5, yy + 0.5, width, height, radius)
                a = int(cov * 255 + 0.5)
                i = (yy * width + xx) * 4
                if a <= 0:
                    raw[i] = raw[i + 1] = raw[i + 2] = raw[i + 3] = 0
                else:
                    raw[i + 3] = a
                    for k in range(3):
                        raw[i + k] = (raw[i + k] * a) // 255
        # 贴上去
        r = w.rect_of(hwnd)
        pt_dst = wt.POINT(r.left, r.top)
        size = wt.SIZE(width, height)
        pt_src = wt.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(hwnd, hdc_screen, ctypes.byref(pt_dst),
                                   ctypes.byref(size), hdc, ctypes.byref(pt_src),
                                   0, ctypes.byref(blend), ULW_ALPHA)
    finally:
        if font:
            gdi32.DeleteObject(font)
        if brush:
            gdi32.DeleteObject(brush)
        gdi32.SelectObject(hdc, old)
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(0, hdc_screen)


def make_layered(hwnd: int) -> None:
    """打开 WS_EX_LAYERED（UpdateLayeredWindow 的前提）。"""
    ex = w.get_exstyle(hwnd)
    w.set_exstyle(hwnd, ex | 0x00080000)


def paint_strip(hwnd: int, width: int, height: int, segments,
                radius: int = 9, font_name: str = "Segoe UI", font_px: int = -12):
    """把窗口画成一条标签栏。segments = [(x0, x1, label, is_active), ...]"""
    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return
    hdc = gdi32.CreateCompatibleDC(hdc_screen)
    bits = ctypes.c_void_p()
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = width
    bi.bmiHeader.biHeight = -height
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bi.bmiHeader.biCompression = 0
    hbm = gdi32.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    if not hbm or not bits.value:
        gdi32.DeleteDC(hdc); user32.ReleaseDC(0, hdc_screen); return
    old = gdi32.SelectObject(hdc, hbm)
    br = fn = None
    try:
        ctypes.memset(bits, 0, width * height * 4)
        br = gdi32.CreateSolidBrush(0x00FFFFFF)          # 白边
        gdi32.SelectObject(hdc, br)
        gdi32.RoundRect(hdc, 0, 0, width, height, radius * 2, radius * 2)
        gdi32.DeleteObject(br); br = None
        br = gdi32.CreateSolidBrush(0x00FFFFFF)          # 底
        gdi32.SelectObject(hdc, br)
        gdi32.RoundRect(hdc, 1, 1, width - 1, height - 1,
                        (radius - 1) * 2, (radius - 1) * 2)
        gdi32.DeleteObject(br); br = None
        fn = gdi32.CreateFontW(font_px, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, font_name)
        gdi32.SelectObject(hdc, fn)
        gdi32.SetBkMode(hdc, 1)
        for seg in segments:
            x0, x1, label, active, close_x = seg[0], seg[1], seg[2], seg[3], seg[4]
            is_plus = len(seg) > 5 and seg[5]
            if active:
                br = gdi32.CreateSolidBrush(0x00F0E8DE)  # 选中：浅灰蓝底
                gdi32.SelectObject(hdc, br)
                gdi32.RoundRect(hdc, int(x0) + 2, 3, int(x1) - 2, height - 3, 12, 12)
                gdi32.DeleteObject(br); br = None
            gdi32.SetTextColor(hdc, 0x00141418 if active else 0x00505058)
            rc = wt.RECT(int(x0), 0, int(x1) - (18 if close_x else 0), height)
            user32.DrawTextW(hdc, label, len(label), ctypes.byref(rc),
                             0x00000001 | 0x00000004 | 0x00000020)
            if is_plus:
                gdi32.SetTextColor(hdc, 0x00303038)
                rcp = wt.RECT(int(x0), 0, int(x1), height)
                user32.DrawTextW(hdc, "+", 1, ctypes.byref(rcp),
                                 0x00000001 | 0x00000004 | 0x00000020)
                continue
            if close_x:
                gdi32.SetTextColor(hdc, 0x00808088)
                rc2 = wt.RECT(int(close_x) - 9, 0, int(close_x) + 9, height)
                user32.DrawTextW(hdc, "\u00d7", 1, ctypes.byref(rc2),
                                 0x00000001 | 0x00000004 | 0x00000020)  # CENTER|VCENTER|SINGLELINE
        raw = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
        for yy in range(height):
            for xx in range(width):
                cov = _coverage(xx + 0.5, yy + 0.5, width, height, radius)
                a = int(cov * 255 + 0.5)
                i = (yy * width + xx) * 4
                if a <= 0:
                    raw[i] = raw[i+1] = raw[i+2] = raw[i+3] = 0
                else:
                    raw[i+3] = a
                    for k in range(3):
                        raw[i+k] = (raw[i+k] * a) // 255
        r = w.rect_of(hwnd)
        pt_dst = wt.POINT(r.left, r.top); size = wt.SIZE(width, height)
        pt_src = wt.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(hwnd, hdc_screen, ctypes.byref(pt_dst),
                                   ctypes.byref(size), hdc, ctypes.byref(pt_src),
                                   0, ctypes.byref(blend), ULW_ALPHA)
    finally:
        if fn: gdi32.DeleteObject(fn)
        if br: gdi32.DeleteObject(br)
        gdi32.SelectObject(hdc, old); gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc); user32.ReleaseDC(0, hdc_screen)


def measure_text(text: str, font_name: str = "Segoe UI", font_px: int = -12) -> int:
    """用 GDI 量文字宽度，替代 Tk 的 font.measure。"""
    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return len(text) * 7
    hdc = gdi32.CreateCompatibleDC(hdc_screen)
    fn = gdi32.CreateFontW(font_px, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, font_name)
    old = gdi32.SelectObject(hdc, fn)
    sz = wt.SIZE()
    gdi32.GetTextExtentPoint32W(hdc, text, len(text), ctypes.byref(sz))
    gdi32.SelectObject(hdc, old)
    gdi32.DeleteObject(fn)
    gdi32.DeleteDC(hdc)
    user32.ReleaseDC(0, hdc_screen)
    return int(sz.cx)


def paint_box(hwnd: int, width: int, height: int, radius: int = 5,
              fill=(0x35, 0x35, 0x3F), border=(0x5B, 0x8C, 0xFF)) -> None:
    """画一个圆角小方块（手柄）。"""
    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return
    hdc = gdi32.CreateCompatibleDC(hdc_screen)
    bits = ctypes.c_void_p()
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = width; bi.bmiHeader.biHeight = -height
    bi.bmiHeader.biPlanes = 1; bi.bmiHeader.biBitCount = 32; bi.bmiHeader.biCompression = 0
    hbm = gdi32.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    if not hbm or not bits.value:
        gdi32.DeleteDC(hdc); user32.ReleaseDC(0, hdc_screen); return
    old = gdi32.SelectObject(hdc, hbm)
    br = None
    try:
        ctypes.memset(bits, 0, width * height * 4)
        br = gdi32.CreateSolidBrush(border[2] | (border[1] << 8) | (border[0] << 16))
        gdi32.SelectObject(hdc, br)
        gdi32.RoundRect(hdc, 0, 0, width, height, radius * 2, radius * 2)
        gdi32.DeleteObject(br); br = None
        br = gdi32.CreateSolidBrush(fill[2] | (fill[1] << 8) | (fill[0] << 16))
        gdi32.SelectObject(hdc, br)
        gdi32.RoundRect(hdc, 2, 2, width - 2, height - 2, radius * 2, radius * 2)
        raw = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
        for yy in range(height):
            for xx in range(width):
                cov = _coverage(xx + 0.5, yy + 0.5, width, height, radius)
                a = int(cov * 255 + 0.5)
                i = (yy * width + xx) * 4
                if a <= 0:
                    raw[i] = raw[i+1] = raw[i+2] = raw[i+3] = 0
                else:
                    raw[i+3] = a
                    for k in range(3):
                        raw[i+k] = (raw[i+k] * a) // 255
        r = w.rect_of(hwnd)
        pt_dst = wt.POINT(r.left, r.top); size = wt.SIZE(width, height); pt_src = wt.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(hwnd, hdc_screen, ctypes.byref(pt_dst),
                                   ctypes.byref(size), hdc, ctypes.byref(pt_src), 0,
                                   ctypes.byref(blend), ULW_ALPHA)
    finally:
        if br: gdi32.DeleteObject(br)
        gdi32.SelectObject(hdc, old); gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc); user32.ReleaseDC(0, hdc_screen)


def paint_list(hwnd: int, width: int, height: int, rows, radius: int = 8,
               row_h: int = 24, pad: int = 5) -> None:
    """白底下拉列表：每行一句文字。"""
    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return
    hdc = gdi32.CreateCompatibleDC(hdc_screen)
    bits = ctypes.c_void_p()
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = width; bi.bmiHeader.biHeight = -height
    bi.bmiHeader.biPlanes = 1; bi.bmiHeader.biBitCount = 32; bi.bmiHeader.biCompression = 0
    hbm = gdi32.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    if not hbm or not bits.value:
        gdi32.DeleteDC(hdc); user32.ReleaseDC(0, hdc_screen); return
    old = gdi32.SelectObject(hdc, hbm)
    br = fn = None
    try:
        ctypes.memset(bits, 0, width * height * 4)
        br = gdi32.CreateSolidBrush(0x00FFFFFF)
        gdi32.SelectObject(hdc, br)
        gdi32.RoundRect(hdc, 0, 0, width, height, radius * 2, radius * 2)
        gdi32.DeleteObject(br); br = None
        br = gdi32.CreateSolidBrush(0x00FFFFFF)
        gdi32.SelectObject(hdc, br)
        gdi32.RoundRect(hdc, 1, 1, width - 1, height - 1,
                        (radius - 1) * 2, (radius - 1) * 2)
        fn = gdi32.CreateFontW(-13, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, "Segoe UI")
        gdi32.SelectObject(hdc, fn)
        gdi32.SetBkMode(hdc, 1)
        for i, text in enumerate(rows):
            gdi32.SetTextColor(hdc, 0x00202028)
            rc = wt.RECT(pad + 8, pad + i * row_h, width - 8, pad + (i + 1) * row_h)
            user32.DrawTextW(hdc, text, len(text), ctypes.byref(rc),
                             0x00000000 | 0x00000004 | 0x00000020 | 0x00002000)
        raw = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
        for yy in range(height):
            for xx in range(width):
                cov = _coverage(xx + 0.5, yy + 0.5, width, height, radius)
                a = int(cov * 255 + 0.5)
                i = (yy * width + xx) * 4
                if a <= 0:
                    raw[i] = raw[i+1] = raw[i+2] = raw[i+3] = 0
                else:
                    raw[i+3] = a
                    for k in range(3):
                        raw[i+k] = (raw[i+k] * a) // 255
        r = w.rect_of(hwnd)
        pt_dst = wt.POINT(r.left, r.top); size = wt.SIZE(width, height); pt_src = wt.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(hwnd, hdc_screen, ctypes.byref(pt_dst),
                                   ctypes.byref(size), hdc, ctypes.byref(pt_src), 0,
                                   ctypes.byref(blend), ULW_ALPHA)
    finally:
        if fn: gdi32.DeleteObject(fn)
        if br: gdi32.DeleteObject(br)
        gdi32.SelectObject(hdc, old); gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc); user32.ReleaseDC(0, hdc_screen)


def paint_drawer(hwnd: int, width: int, height: int, labels, active: int,
                 title: str = "窗口切换", row_h: int = 40, pad: int = 8,
                 header_h: int = 26, font_px: int = -15,
                 title_px: int = -13) -> None:
    """左侧边缘自动弹出的窗口切换卡片（白底、圆角、当前项高亮）。"""
    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return
    hdc = gdi32.CreateCompatibleDC(hdc_screen)
    bits = ctypes.c_void_p()
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = width
    bi.bmiHeader.biHeight = -height
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bi.bmiHeader.biCompression = 0
    hbm = gdi32.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    if not hbm or not bits.value:
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(0, hdc_screen)
        return
    old = gdi32.SelectObject(hdc, hbm)
    br = fn = fn_title = None
    try:
        ctypes.memset(bits, 0, width * height * 4)
        # 外圈浅灰描边 + 白色内底
        br = gdi32.CreateSolidBrush(0x00DCD8D0)
        gdi32.SelectObject(hdc, br)
        gdi32.RoundRect(hdc, 0, 0, width, height, 16, 16)
        gdi32.DeleteObject(br); br = None
        br = gdi32.CreateSolidBrush(0x00FFFFFF)
        gdi32.SelectObject(hdc, br)
        gdi32.RoundRect(hdc, 1, 1, width - 1, height - 1, 15, 15)
        gdi32.DeleteObject(br); br = None
        # 标题
        fn_title = gdi32.CreateFontW(title_px, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0,
                                     "Segoe UI")
        gdi32.SelectObject(hdc, fn_title)
        gdi32.SetBkMode(hdc, 1)
        gdi32.SetTextColor(hdc, 0x00686058)
        rc = wt.RECT(pad + 8, pad, width - 8, pad + header_h)
        user32.DrawTextW(hdc, title, len(title), ctypes.byref(rc),
                         0x00000001 | 0x00000004 | 0x00000020 | 0x00002000)
        fn = gdi32.CreateFontW(font_px, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0,
                               "Segoe UI")
        gdi32.SelectObject(hdc, fn)
        for i, text in enumerate(labels):
            y = pad + header_h + i * row_h
            if i == active:
                br = gdi32.CreateSolidBrush(0x00F0E8DE)
                gdi32.SelectObject(hdc, br)
                gdi32.RoundRect(hdc, 4, y + 2, width - 4, y + row_h - 2, 16, 16)
                gdi32.DeleteObject(br); br = None
                gdi32.SelectObject(hdc, fn)
            gdi32.SetTextColor(hdc, 0x00141418 if i == active else 0x00505058)
            rc = wt.RECT(pad + 10, y, width - 10, y + row_h)
            user32.DrawTextW(hdc, text, len(text), ctypes.byref(rc),
                             0x00000000 | 0x00000004 | 0x00000020 | 0x00002000)
        raw = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
        for yy in range(height):
            for xx in range(width):
                cov = _coverage(xx + 0.5, yy + 0.5, width, height, 12)
                a = int(cov * 255 + 0.5)
                i = (yy * width + xx) * 4
                if a <= 0:
                    raw[i] = raw[i+1] = raw[i+2] = raw[i+3] = 0
                else:
                    raw[i+3] = a
                    for k in range(3):
                        raw[i+k] = (raw[i+k] * a) // 255
        r = w.rect_of(hwnd)
        pt_dst = wt.POINT(r.left, r.top)
        size = wt.SIZE(width, height)
        pt_src = wt.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(hwnd, hdc_screen, ctypes.byref(pt_dst),
                                   ctypes.byref(size), hdc, ctypes.byref(pt_src),
                                   0, ctypes.byref(blend), ULW_ALPHA)
    finally:
        if fn: gdi32.DeleteObject(fn)
        if fn_title: gdi32.DeleteObject(fn_title)
        if br: gdi32.DeleteObject(br)
        gdi32.SelectObject(hdc, old)
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(0, hdc_screen)


# ---------------------------------------------------------------- 图标化侧边弹窗
DRAWER_MARGIN = 10
DRAWER_TOP = 16
DRAWER_TILE = 40
DRAWER_GAP = 16
DRAWER_FOOTER = 40
DRAWER_RADIUS = 18
DRAWER_ACTIVE_RGB = (232, 241, 255)
DRAWER_IDLE_RGB = (245, 247, 250)
DRAWER_BRAND_RGB = (69, 121, 255)
DRAWER_INK_RGB = (23, 31, 45)
DRAWER_MUTED_RGB = (96, 108, 126)
DRAWER_BORDER_RGB = (224, 231, 241)
DRAWER_CARD_RGB = (253, 254, 255)
DRAWER_FOOT_RGB = (243, 246, 251)


def ui_px(value: float, scale: float = 1.0) -> int:
    """Round a 120-DPI design pixel to the current monitor's DPI scale."""
    return max(1, int(round(float(value) * float(scale))))


def _cref(rgb):
    """RGB tuple -> Win32 COLORREF (00BBGGRR)."""
    return rgb[0] | (rgb[1] << 8) | (rgb[2] << 16)


def drawer_height(tab_count: int, scale: float = 1.0) -> int:
    """含阴影留白的卡片总高。tab_count 不含最后的「＋」块。

    没有文字标题：自上而下只有图标列（含＋）和一枚齿轮设置图标，
    整张卡片收窄到 92px（含阴影留白）。
    """
    blocks = tab_count + 1
    return (ui_px(DRAWER_MARGIN, scale) * 2 + ui_px(DRAWER_TOP, scale) * 2
            + blocks * ui_px(DRAWER_TILE, scale) + blocks * ui_px(DRAWER_GAP, scale)
            + ui_px(DRAWER_FOOTER, scale))


def drawer_hits(width: int, height: int, tab_count: int, scale: float = 1.0):
    """返回卡片内各可点击块的窗口内坐标。"""
    tile = ui_px(DRAWER_TILE, scale)
    gap = ui_px(DRAWER_GAP, scale)
    x0 = (width - tile) // 2
    y0 = ui_px(DRAWER_MARGIN, scale) + ui_px(DRAWER_TOP, scale)
    tiles = []
    for i in range(tab_count + 1):
        y = y0 + i * (tile + gap)
        tiles.append((x0, y, x0 + tile, y + tile))
    footer_top = y0 + (tab_count + 1) * tile + (tab_count + 1) * gap
    footer = (x0, footer_top, x0 + tile, footer_top + ui_px(DRAWER_FOOTER, scale))
    return {"tabs": tiles[:tab_count], "plus": tiles[tab_count], "footer": footer}


def _paint_dock_gdi(hwnd: int, width: int, height: int, tab_count: int, active: int,
               labels, icons, hotkey: str = "", title: str = "窗口切换",
               settings_label: str = "快捷键设置") -> None:
    """图标化的侧边切换弹窗：软阴影圆角卡片 + 应用图标 + 添加入口 + 快捷键设置。

    icons: [(w, h, rgb_bytes)] 或 None 的列表，按 tab 顺序给出。
    labels: 取图标失败时用首字做占位。
    """
    hit = drawer_hits(width, height, tab_count)
    m = DRAWER_MARGIN
    card = (m, m, width - m, height - m)
    card_w = card[2] - card[0]
    card_h = card[3] - card[1]
    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return
    hdc = gdi32.CreateCompatibleDC(hdc_screen)
    bits = ctypes.c_void_p()
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = width
    bi.bmiHeader.biHeight = -height
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bi.bmiHeader.biCompression = 0
    hbm = gdi32.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    if not hbm or not bits.value:
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(0, hdc_screen)
        return
    old = gdi32.SelectObject(hdc, hbm)
    br = fn = fn_title = fn_small = None
    try:
        ctypes.memset(bits, 0, width * height * 4)
        old_pen = gdi32.SelectObject(hdc, gdi32.GetStockObject(8))  # NULL_PEN
        # 只画填充圆角矩形，描边/阴影随后由 alpha 覆盖率处理
        br = gdi32.CreateSolidBrush(_cref(DRAWER_BORDER_RGB))
        gdi32.SelectObject(hdc, br)
        gdi32.RoundRect(hdc, card[0], card[1], card[2], card[3],
                        DRAWER_RADIUS * 2, DRAWER_RADIUS * 2)
        gdi32.DeleteObject(br); br = None
        br = gdi32.CreateSolidBrush(_cref(DRAWER_CARD_RGB))
        gdi32.SelectObject(hdc, br)
        gdi32.RoundRect(hdc, card[0] + 1, card[1] + 1, card[2] - 1, card[3] - 1,
                        (DRAWER_RADIUS - 1) * 2, (DRAWER_RADIUS - 1) * 2)
        gdi32.DeleteObject(br); br = None
        gdi32.SetBkMode(hdc, 1)
        # 标题
        fn_title = gdi32.CreateFontW(-15, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0,
                                     "Microsoft YaHei UI")
        gdi32.SelectObject(hdc, fn_title)
        gdi32.SetTextColor(hdc, _cref(DRAWER_INK_RGB))
        rc = wt.RECT(card[0] + 16, card[1] + 7, card[2] - 16, card[1] + DRAWER_HEADER)
        user32.DrawTextW(hdc, title, len(title), ctypes.byref(rc),
                         0x00000000 | 0x00000004 | 0x00000020 | 0x00008000)
        # 应用图标块；最后一块是「＋」
        for i in range(tab_count + 1):
            x0, y0, x1, y1 = hit["tabs"][i] if i < tab_count else hit["plus"]
            is_active = i < tab_count and i == active
            if is_active:
                br = gdi32.CreateSolidBrush(_cref(DRAWER_BRAND_RGB))
                gdi32.SelectObject(hdc, br)
                gdi32.RoundRect(hdc, x0, y0, x1, y1, 18, 18)
                gdi32.DeleteObject(br); br = None
                br = gdi32.CreateSolidBrush(_cref(DRAWER_ACTIVE_RGB))
                gdi32.SelectObject(hdc, br)
                gdi32.RoundRect(hdc, x0 + 2, y0 + 2, x1 - 2, y1 - 2, 15, 15)
                gdi32.DeleteObject(br); br = None
            else:
                br = gdi32.CreateSolidBrush(_cref(DRAWER_IDLE_RGB))
                gdi32.SelectObject(hdc, br)
                gdi32.RoundRect(hdc, x0, y0, x1, y1, 16, 16)
                gdi32.DeleteObject(br); br = None
            if i == tab_count:
                fn_small = gdi32.CreateFontW(-24, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0,
                                             "Segoe UI")
                gdi32.SelectObject(hdc, fn_small)
                gdi32.SetTextColor(hdc, _cref(DRAWER_MUTED_RGB))
                rc = wt.RECT(x0, y0 - 1, x1, y1)
                user32.DrawTextW(hdc, "+", 1, ctypes.byref(rc),
                                 0x00000001 | 0x00000004 | 0x00000020)
                gdi32.DeleteObject(fn_small); fn_small = None
                continue
            icon = icons[i] if i < len(icons) else None
            if icon:
                iw, ih, px = icon
                left = x0 + (DRAWER_TILE - iw) // 2
                top = y0 + (DRAWER_TILE - ih) // 2
                raw = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
                for yy in range(ih):
                    for xx in range(iw):
                        src = (yy * iw + xx) * 3
                        dst = ((top + yy) * width + left + xx) * 4
                        if 0 <= left + xx < width and 0 <= top + yy < height:
                            raw[dst] = px[src + 2]
                            raw[dst + 1] = px[src + 1]
                            raw[dst + 2] = px[src]
            else:
                text = (labels[i] if i < len(labels) else "?")[:1]
                gdi32.SelectObject(hdc, fn_title)
                gdi32.SetTextColor(hdc, _cref(DRAWER_MUTED_RGB))
                rc = wt.RECT(x0, y0, x1, y1)
                user32.DrawTextW(hdc, text, len(text), ctypes.byref(rc),
                                 0x00000001 | 0x00000004 | 0x00000020)
        # 底部「快捷键设置」
        fx0, fy0, fx1, fy1 = hit["footer"]
        br = gdi32.CreateSolidBrush(_cref(DRAWER_FOOT_RGB))
        gdi32.SelectObject(hdc, br)
        gdi32.RoundRect(hdc, fx0, fy0, fx1, fy1, 12, 12)
        gdi32.DeleteObject(br); br = None
        fn = gdi32.CreateFontW(-14, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0,
                               "Microsoft YaHei UI")
        gdi32.SelectObject(hdc, fn)
        gdi32.SetTextColor(hdc, _cref(DRAWER_MUTED_RGB))
        rc = wt.RECT(fx0, fy0, fx1, fy1)
        user32.DrawTextW(hdc, settings_label, len(settings_label), ctypes.byref(rc),
                         0x00000001 | 0x00000004 | 0x00000020 | 0x00008000)
        # 覆盖率 alpha：卡片带 1px 无彩描边的圆角；外侧再补一层柔和投影。
        raw = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
        for yy in range(height):
            for xx in range(width):
                cov = _coverage(xx + 0.5 - card[0], yy + 0.5 - card[1],
                                card_w, card_h, DRAWER_RADIUS)
                i = (yy * width + xx) * 4
                if cov > 0:
                    a = int(cov * 255 + 0.5)
                    raw[i + 3] = a
                    raw[i] = raw[i] * a // 255
                    raw[i + 1] = raw[i + 1] * a // 255
                    raw[i + 2] = raw[i + 2] * a // 255
                else:
                    sh = _coverage(xx + 0.5 - (m - 4), yy + 0.5 - (m - 1),
                                   card_w + 8, card_h + 10, DRAWER_RADIUS + 5)
                    if sh > 0:
                        a = int(sh * 44 + 0.5)
                        raw[i] = 15 * a // 255
                        raw[i + 1] = 23 * a // 255
                        raw[i + 2] = 42 * a // 255
                        raw[i + 3] = a
        r = w.rect_of(hwnd)
        pt_dst = wt.POINT(r.left, r.top)
        size = wt.SIZE(width, height)
        pt_src = wt.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(hwnd, hdc_screen, ctypes.byref(pt_dst),
                                   ctypes.byref(size), hdc, ctypes.byref(pt_src),
                                   0, ctypes.byref(blend), ULW_ALPHA)
    finally:
        if fn: gdi32.DeleteObject(fn)
        if fn_title: gdi32.DeleteObject(fn_title)
        if fn_small: gdi32.DeleteObject(fn_small)
        if br: gdi32.DeleteObject(br)
        gdi32.SelectObject(hdc, old)
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(0, hdc_screen)


_DOCK_FONT_CACHE = {}


def _dock_font(px: int, bold: bool = False, latin: bool = False):
    """Pillow font with Windows' nicer UI faces; cached per (px, weight, script)."""
    key = (int(px), bool(bold), bool(latin))
    cached = _DOCK_FONT_CACHE.get(key)
    if cached is not None:
        return cached
    if latin:
        names = ["seguisb.ttf", "segoeui.ttf"] if bold else ["segoeui.ttf"]
    else:
        names = ["msyhbd.ttc", "msyh.ttc"] if bold else ["msyh.ttc"]
    font = None
    for name in names:
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/" + name, int(px))
            break
        except Exception:
            pass
    if font is None:
        try:
            font = ImageFont.load_default(size=int(px))
        except Exception:
            font = ImageFont.load_default()
    _DOCK_FONT_CACHE[key] = font
    return font


def _dock_symbol_font(px: int):
    key = ("symbol", int(px))
    cached = _DOCK_FONT_CACHE.get(key)
    if cached is not None:
        return cached
    font = None
    for name in ("segmdl2.ttf", "SegoeIcons.ttf"):
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/" + name, int(px))
            break
        except Exception:
            pass
    if font is None:
        font = _dock_font(px)
    _DOCK_FONT_CACHE[key] = font
    return font


_DOCK_SCENES = {}
_DOCK_ICON_CACHE = {}


def _dock_scene_key(width, height, tab_count, active, labels, icons, scale):
    return (width, height, tab_count, active, tuple(labels), id(icons), round(scale, 4))


def _draw_dock_slot(canvas, draw, i, sc, tab_count, active, labels, icons,
                    hit, ss, hover, footer_hover, scale=1.0):
    """Paint one slot (app tile, plus tile or gear tile) at scale ``sc``."""
    if i < tab_count:
        x0, y0, x1, y1 = hit["tabs"][i]
    elif i == tab_count:
        x0, y0, x1, y1 = hit["plus"]
    else:
        x0, y0, x1, y1 = hit["footer"]
    cx, cy = (x0 + x1) * ss / 2.0, (y0 + y1) * ss / 2.0
    tw = (x1 - x0) * sc * ss
    th = (y1 - y0) * sc * ss
    box = (cx - tw / 2.0, cy - th / 2.0, cx + tw / 2.0, cy + th / 2.0)
    radius = int(round(12 * sc * ss * scale))

    if i == tab_count + 1:
        f_hover = footer_hover or hover == i
        draw.rounded_rectangle(
            box, radius=radius,
            fill=(*(DRAWER_ACTIVE_RGB if f_hover else DRAWER_IDLE_RGB), 255))
        sym_col = DRAWER_BRAND_RGB if f_hover else DRAWER_MUTED_RGB
        draw.text((cx, cy), "\ue713",
                  font=_dock_symbol_font(int(round(20 * sc * ss * scale))),
                  fill=(*sym_col, 255), anchor="mm")
        return

    is_active = i < tab_count and i == active
    is_plus = i == tab_count
    if is_active:
        # one clean hairline ring, concentric with the tile radius
        border = max(2, int(round(1.5 * sc * ss * scale)))
        draw.rounded_rectangle(
            box, radius=radius, fill=(*DRAWER_ACTIVE_RGB, 255),
            outline=(*DRAWER_BRAND_RGB, 255), width=border)
    else:
        fill = DRAWER_ACTIVE_RGB if (i == hover or (is_plus and sc > 1.02)) else DRAWER_IDLE_RGB
        draw.rounded_rectangle(box, radius=radius, fill=(*fill, 255))
    if is_plus:
        half = 7.0 * sc * ss * scale
        lw = max(2, int(round(2.2 * ss * scale)))
        col = (*DRAWER_MUTED_RGB, 255)
        draw.rounded_rectangle((cx - half, cy - lw / 2.0, cx + half, cy + lw / 2.0),
                               radius=lw / 2.0, fill=col)
        draw.rounded_rectangle((cx - lw / 2.0, cy - half, cx + lw / 2.0, cy + half),
                               radius=lw / 2.0, fill=col)
        return

    icon = icons[i] if i < len(icons) else None
    if icon:
        iw, ih, px = icon
        target = max(12, int(round(32 * sc * ss * scale)))
        ck = (hash(px), len(px), target)
        icon_rgba = _DOCK_ICON_CACHE.get(ck)
        if icon_rgba is None:
            try:
                icon_im = Image.frombytes("RGB", (int(iw), int(ih)), bytes(px))
                if icon_im.size != (target, target):
                    icon_im = icon_im.resize((target, target), Image.Resampling.LANCZOS)
                icon_rgba = icon_im.convert("RGBA")
                _DOCK_ICON_CACHE[ck] = icon_rgba
                if len(_DOCK_ICON_CACHE) > 96:
                    _DOCK_ICON_CACHE.clear()
                    _DOCK_ICON_CACHE[ck] = icon_rgba
            except Exception:
                icon_rgba = None
        if icon_rgba is not None:
            canvas.alpha_composite(icon_rgba, (int(round(cx - target / 2.0)),
                                               int(round(cy - target / 2.0))))
            return
    initial = (labels[i] if i < len(labels) else "?")[:1] or "?"
    draw.text((cx, cy), initial, font=_dock_font(int(19 * sc * ss * scale), bold=True),
              fill=(*DRAWER_MUTED_RGB, 255), anchor="mm")


def _build_dock_scene(width, height, tab_count, active, labels, icons, scale=1.0):
    """Render the expensive, static part of the dock once per state.

    Returns an RGBA 2x base (shadow + card) and a full 2x static frame. Hover
    frames only copy the static frame and repaint the one hovered slot on top;
    the base supplies the clean pixels for clearing its old footprint.
    """
    ss = 2
    W, H = width * ss, height * ss
    m = ui_px(DRAWER_MARGIN, scale)
    radius = ui_px(DRAWER_RADIUS, scale)
    shadow_off = ui_px(2, scale)
    hit = drawer_hits(width, height, tab_count, scale)

    shadow_mask = Image.new("L", (W, H), 0)
    sd = ImageDraw.Draw(shadow_mask)
    sd.rounded_rectangle(
        (m * ss, (m + shadow_off) * ss, (width - m) * ss, (height - m + shadow_off) * ss),
        radius=(radius + shadow_off) * ss, fill=64)
    shadow_mask = shadow_mask.filter(ImageFilter.GaussianBlur(3.2 * ss * scale))
    shadow = Image.new("RGBA", (W, H), (15, 23, 42, 0))
    shadow.putalpha(shadow_mask)

    # very light vertical gradient (top almost-white, bottom cool-white)
    grad = Image.new("RGBA", (1, H))
    gp = grad.load()
    for yy in range(H):
        k = yy / max(1, H - 1)
        gp[0, yy] = (254 - int(7 * k), 255 - int(5 * k), 255, 255)
    grad = grad.resize((W, H))
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (m * ss, m * ss, (width - m) * ss, (height - m) * ss),
        radius=radius * ss, fill=255)
    card = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    card.paste(grad, (0, 0), mask)
    cd = ImageDraw.Draw(card)
    cd.rounded_rectangle(
        (m * ss, m * ss, (width - m) * ss, (height - m) * ss),
        radius=radius * ss, outline=(*DRAWER_BORDER_RGB, 255), width=ss)

    base = Image.alpha_composite(shadow, card)
    static = base.copy()
    d = ImageDraw.Draw(static)
    for i in range(tab_count + 2):
        _draw_dock_slot(static, d, i, 1.0, tab_count, active, labels, icons,
                        hit, ss, hover=-1, footer_hover=False, scale=scale)
    static_final = static.resize((width, height), Image.Resampling.LANCZOS)
    return {"base": base, "static": static, "static_final": static_final,
            "hit": hit, "icons_ref": icons, "labels_ref": labels}


def paint_dock(hwnd: int, width: int, height: int, tab_count: int, active: int,
               labels, icons, hotkey: str = "", title: str = "窗口切换",
               settings_label: str = "快捷键设置", scales=None,
               footer_hover: bool = False, opacity: float = 1.0,
               hover: int = -1, scale: float = 1.0) -> None:
    """Pillow 抗锯齿的图标 dock，带静态缓存与单槽 hover 重绘。

    scales: 每个槽（应用图标、＋、齿轮）的当前缩放；用于鼠标悬停的 dock 放大。
    opacity: 0..1，打开/关闭动画的整窗透明度。
    hover: 当前悬停槽索引（footer 是 tab_count + 1），-1 为无 hover。
    """
    if Image is None:
        raise RuntimeError("Pillow is required for the icon dock")
    ss = 2
    W, H = width * ss, height * ss
    n = tab_count + 1
    total = n + 1
    if not scales:
        scales = [1.0] * total
    else:
        scales = list(scales)
        if len(scales) < total:
            scales += [1.0] * (total - len(scales))
    opacity = max(0.0, min(1.0, float(opacity)))
    if opacity <= 0:
        return
    if hover < 0 and footer_hover:
        hover = tab_count + 1
    if hover >= total:
        hover = -1

    key = _dock_scene_key(width, height, tab_count, active, labels, icons, scale)
    scene = _DOCK_SCENES.get(key)
    if scene is None:
        scene = _build_dock_scene(width, height, tab_count, active, labels, icons, scale)
        _DOCK_SCENES[key] = scene
        if len(_DOCK_SCENES) > 3:
            _DOCK_SCENES.pop(next(iter(_DOCK_SCENES)))

    hit = scene["hit"]
    dynamic = [i for i in range(total) if abs(float(scales[i]) - 1.0) > 1e-5]
    if 0 <= hover < total and hover not in dynamic:
        dynamic.append(hover)

    if dynamic:
        # Copy the cached full frame, erase only the affected slot(s) with the
        # clean card backdrop, then repaint them at their animated scale.
        frame = scene["static"].copy()
        for i in sorted(dynamic, key=lambda j: (float(scales[j]), j)):
            sc = max(0.85, min(1.35, float(scales[i])))
            if i < tab_count:
                x0, y0, x1, y1 = hit["tabs"][i]
            elif i == tab_count:
                x0, y0, x1, y1 = hit["plus"]
            else:
                x0, y0, x1, y1 = hit["footer"]
            cx, cy = (x0 + x1) * ss / 2.0, (y0 + y1) * ss / 2.0
            half = ((x1 - x0) * 0.5 * 1.2 + scale) * ss
            cl, ct = max(0, int(cx - half)), max(0, int(cy - half))
            cr, cb = min(W, int(cx + half) + 1), min(H, int(cy + half) + 1)
            frame.paste(scene["base"].crop((cl, ct, cr, cb)), (cl, ct))
            _draw_dock_slot(frame, ImageDraw.Draw(frame), i, sc, tab_count, active,
                            labels, icons, hit, ss, hover, footer_hover, scale)
        final = frame.resize((width, height), Image.Resampling.LANCZOS)
    else:
        final = scene["static_final"]

    if opacity < 1.0:
        final = final.copy()
        chan = final.getchannel("A").point(lambda v: int(v * opacity))
        final.putalpha(chan)
    data = final.tobytes()

    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return
    hdc = gdi32.CreateCompatibleDC(hdc_screen)
    bits = ctypes.c_void_p()
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = width
    bi.bmiHeader.biHeight = -height
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bi.bmiHeader.biCompression = 0
    hbm = gdi32.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    if not hbm or not bits.value:
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(0, hdc_screen)
        return
    old = gdi32.SelectObject(hdc, hbm)
    try:
        raw = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
        np = None
        try:
            import numpy as _np
            np = _np
        except Exception:
            pass
        if np is not None:
            arr = np.frombuffer(data, dtype=np.uint8).reshape(height, width, 4).astype(np.uint32)
            arr[:, :, :3] = (arr[:, :, :3] * arr[:, :, 3:4] + 127) // 255
            out = arr.astype(np.uint8)[:, :, [2, 1, 0, 3]]
            ctypes.memmove(bits.value, out.tobytes(), width * height * 4)
        else:
            for i in range(0, width * height * 4, 4):
                r, g, b, a = data[i], data[i + 1], data[i + 2], data[i + 3]
                raw[i] = b * a // 255
                raw[i + 1] = g * a // 255
                raw[i + 2] = r * a // 255
                raw[i + 3] = a
        r = w.rect_of(hwnd)
        pt_dst = wt.POINT(r.left, r.top)
        size = wt.SIZE(width, height)
        pt_src = wt.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(hwnd, hdc_screen, ctypes.byref(pt_dst),
                                   ctypes.byref(size), hdc, ctypes.byref(pt_src),
                                   0, ctypes.byref(blend), ULW_ALPHA)
    finally:
        gdi32.SelectObject(hdc, old)
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(0, hdc_screen)

PICKER_WIDTH = 320
PICKER_MARGIN = 10
PICKER_RADIUS = 16
PICKER_HEADER = 44
PICKER_ROW = 54
PICKER_BOTTOM = 8
PICKER_PAD_X = 14
PICKER_ACTION_W = 52
PICKER_ACTION_H = 28
PICKER_ACTION_Y = 13
PICKER_ICON = 30


def picker_height(count: int, scale: float = 1.0) -> int:
    """Height of the add/remove panel, including its 10px shadow margin."""
    return (ui_px(PICKER_MARGIN, scale) * 2 + ui_px(PICKER_HEADER, scale)
            + max(1, count) * ui_px(PICKER_ROW, scale) + ui_px(PICKER_BOTTOM, scale))


def picker_hits(width: int, height: int, count: int, scale: float = 1.0):
    """Per-row click rectangles and the right-hand action pill."""
    margin = ui_px(PICKER_MARGIN, scale)
    y0 = margin + ui_px(PICKER_HEADER, scale)
    row_h = ui_px(PICKER_ROW, scale)
    bx1 = width - margin - ui_px(PICKER_PAD_X, scale)
    bx0 = bx1 - ui_px(PICKER_ACTION_W, scale)
    action_y = ui_px(PICKER_ACTION_Y, scale)
    action_h = ui_px(PICKER_ACTION_H, scale)
    rows = []
    for i in range(count):
        top = y0 + i * row_h
        rows.append({
            "row": (margin + ui_px(6, scale), top, width - margin - ui_px(6, scale), top + row_h),
            "button": (bx0, top + action_y, bx1, top + action_y + action_h),
        })
    return rows


def paint_picker(hwnd: int, width: int, height: int, items, scale: float = 1.0) -> None:
    """Pillow-painted add/remove a client panel.

    items: [{"name", "detail", "icon": (w,h,rgb) or None, "action": add/remove/launch}]
    """
    if Image is None:
        raise RuntimeError("Pillow is required for the picker")
    ss = 2
    W, H = width * ss, height * ss
    m = ui_px(PICKER_MARGIN, scale)
    radius = ui_px(PICKER_RADIUS, scale)
    header_h = ui_px(PICKER_HEADER, scale)
    row_h = ui_px(PICKER_ROW, scale)
    pad_x = ui_px(PICKER_PAD_X, scale)
    action_w = ui_px(PICKER_ACTION_W, scale)
    action_h = ui_px(PICKER_ACTION_H, scale)
    icon_sz = ui_px(PICKER_ICON, scale)
    off = ui_px(2, scale)

    shadow_mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shadow_mask).rounded_rectangle(
        (m * ss, (m + off) * ss, (width - m) * ss, (height - m + off) * ss),
        radius=(radius + off) * ss, fill=64)
    shadow_mask = shadow_mask.filter(ImageFilter.GaussianBlur(3.2 * ss * scale))
    shadow = Image.new("RGBA", (W, H), (15, 23, 42, 0))
    shadow.putalpha(shadow_mask)

    grad = Image.new("RGBA", (1, H))
    gp = grad.load()
    for yy in range(H):
        k = yy / max(1, H - 1)
        gp[0, yy] = (254 - int(7 * k), 255 - int(5 * k), 255, 255)
    grad = grad.resize((W, H))
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (m * ss, m * ss, (width - m) * ss, (height - m) * ss),
        radius=radius * ss, fill=255)
    card = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    card.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(card)
    d.rounded_rectangle(
        (m * ss, m * ss, (width - m) * ss, (height - m) * ss),
        radius=radius * ss, outline=(*DRAWER_BORDER_RGB, 255), width=ss)
    canvas = Image.alpha_composite(shadow, card)
    d = ImageDraw.Draw(canvas)

    header_y = (m + header_h / 2.0) * ss
    d.text(((m + pad_x) * ss, header_y), "窗口列表",
           font=_dock_font(int(round(15 * ss * scale))),
           fill=(*DRAWER_INK_RGB, 255), anchor="lm")
    if items:
        d.text(((width - m - pad_x) * ss, header_y),
               f"{len(items)} 项", font=_dock_font(int(round(10 * ss * scale))),
               fill=(*DRAWER_MUTED_RGB, 255), anchor="rm")

    if not items:
        cy = (m + header_h + row_h / 2.0) * ss
        d.text((W / 2.0, cy - 8 * ss * scale), "没有发现可添加的客户端",
               font=_dock_font(int(round(12 * ss * scale))),
               fill=(*DRAWER_MUTED_RGB, 255), anchor="mm")
        d.text((W / 2.0, cy + 9 * ss * scale), "请先打开一个 AI 客户端窗口，再点「＋」",
               font=_dock_font(int(round(10 * ss * scale))),
               fill=(*DRAWER_MUTED_RGB, 255), anchor="mm")
    else:
        hits = picker_hits(width, height, len(items), scale)
        name_font = _dock_font(int(round(13 * ss * scale)))
        detail_font = _dock_font(int(round(10 * ss * scale)))
        action_font = _dock_font(int(round(11 * ss * scale)))
        text_x = (m + pad_x + icon_sz + ui_px(12, scale)) * ss
        bx1 = width - m - pad_x
        avail = bx1 * ss - action_w * ss - ui_px(8, scale) * ss - text_x
        for i, item in enumerate(items):
            top = m + header_h + i * row_h
            if i:
                sep_y = top * ss
                d.line([((m + pad_x) * ss, sep_y),
                        ((width - m - pad_x) * ss, sep_y)],
                       fill=(236, 240, 247, 255), width=ss)
            # app icon, softly rounded like the dock tiles
            ix = (m + pad_x) * ss
            iy = (top + (row_h - icon_sz) / 2.0) * ss
            sz = icon_sz * ss
            icon = item.get("icon")
            drawn = False
            if icon:
                try:
                    iw, ih, px = icon
                    icon_im = Image.frombytes("RGB", (int(iw), int(ih)), bytes(px))
                    icon_im = icon_im.resize((sz, sz), Image.Resampling.LANCZOS).convert("RGBA")
                    imask = Image.new("L", (sz, sz), 0)
                    ImageDraw.Draw(imask).rounded_rectangle(
                        (0, 0, sz - 1, sz - 1), radius=ui_px(9, scale) * ss, fill=255)
                    icon_im.putalpha(imask)
                    canvas.alpha_composite(icon_im, (int(ix), int(iy)))
                    drawn = True
                except Exception:
                    drawn = False
            if not drawn:
                d.rounded_rectangle((ix, iy, ix + sz, iy + sz),
                                    radius=ui_px(9, scale) * ss,
                                    fill=(*DRAWER_IDLE_RGB, 255))
                d.text((ix + sz / 2.0, iy + sz / 2.0), (item.get("name") or "?")[:1],
                       font=_dock_font(int(round(13 * ss * scale))),
                       fill=(*DRAWER_MUTED_RGB, 255), anchor="mm")

            name = item.get("name") or "客户端"
            while name and d.textlength(name, font=name_font) > avail:
                name = name[:-1]
            d.text((text_x, (top + row_h * 0.37) * ss), name, font=name_font,
                   fill=(*DRAWER_INK_RGB, 255), anchor="lm")
            detail = item.get("detail") or ""
            while detail and d.textlength(detail, font=detail_font) > avail:
                detail = detail[:-1]
            if detail:
                d.text((text_x, (top + row_h * 0.685) * ss), detail, font=detail_font,
                       fill=(*DRAWER_MUTED_RGB, 255), anchor="lm")

            action = item.get("action") or "add"
            labels = {"remove": "移除", "add": "添加", "launch": "启动"}
            bx0, by0, bx1b, by1b = hits[i]["button"]
            if action == "add":
                fill_rgb, text_rgb = DRAWER_ACTIVE_RGB, DRAWER_BRAND_RGB
            else:
                fill_rgb, text_rgb = DRAWER_FOOT_RGB, DRAWER_MUTED_RGB
            d.rounded_rectangle((bx0 * ss, by0 * ss, bx1b * ss, by1b * ss),
                                radius=action_h * ss / 2.0, fill=(*fill_rgb, 255))
            d.text(((bx0 + bx1b) * ss / 2.0, (by0 + by1b) * ss / 2.0),
                   labels.get(action, "添加"), font=action_font,
                   fill=(*text_rgb, 255), anchor="mm")

    canvas = canvas.resize((width, height), Image.Resampling.LANCZOS)
    data = canvas.tobytes()
    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return
    hdc = gdi32.CreateCompatibleDC(hdc_screen)
    bits = ctypes.c_void_p()
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = width
    bi.bmiHeader.biHeight = -height
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bi.bmiHeader.biCompression = 0
    hbm = gdi32.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    if not hbm or not bits.value:
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(0, hdc_screen)
        return
    old = gdi32.SelectObject(hdc, hbm)
    try:
        np = None
        try:
            import numpy as _np
            np = _np
        except Exception:
            pass
        if np is not None:
            arr = np.frombuffer(data, dtype=np.uint8).reshape(height, width, 4).astype(np.uint32)
            arr[:, :, :3] = (arr[:, :, :3] * arr[:, :, 3:4] + 127) // 255
            out = arr.astype(np.uint8)[:, :, [2, 1, 0, 3]]
            ctypes.memmove(bits.value, out.tobytes(), width * height * 4)
        else:
            raw = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
            for i in range(0, width * height * 4, 4):
                r, g, b, a = data[i], data[i + 1], data[i + 2], data[i + 3]
                raw[i] = b * a // 255
                raw[i + 1] = g * a // 255
                raw[i + 2] = r * a // 255
                raw[i + 3] = a
        r = w.rect_of(hwnd)
        pt_dst = wt.POINT(r.left, r.top)
        size = wt.SIZE(width, height)
        pt_src = wt.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(hwnd, hdc_screen, ctypes.byref(pt_dst),
                                   ctypes.byref(size), hdc, ctypes.byref(pt_src),
                                   0, ctypes.byref(blend), ULW_ALPHA)
    finally:
        gdi32.SelectObject(hdc, old)
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(0, hdc_screen)


def paint_alpha(hwnd: int, width: int, height: int, alpha: int = 1) -> None:
    """铺一层几乎全透明的白色。alpha=1 肉眼不可见，但仍能被鼠标命中。"""
    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return
    hdc = gdi32.CreateCompatibleDC(hdc_screen)
    bits = ctypes.c_void_p()
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = width; bi.bmiHeader.biHeight = -height
    bi.bmiHeader.biPlanes = 1; bi.bmiHeader.biBitCount = 32; bi.bmiHeader.biCompression = 0
    hbm = gdi32.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    if not hbm or not bits.value:
        gdi32.DeleteDC(hdc); user32.ReleaseDC(0, hdc_screen); return
    old = gdi32.SelectObject(hdc, hbm)
    try:
        a = max(1, min(255, int(alpha)))
        raw = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
        for i in range(0, width * height * 4, 4):
            raw[i] = a; raw[i+1] = a; raw[i+2] = a; raw[i+3] = a
        r = w.rect_of(hwnd)
        pt_dst = wt.POINT(r.left, r.top); size = wt.SIZE(width, height); pt_src = wt.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(hwnd, hdc_screen, ctypes.byref(pt_dst),
                                   ctypes.byref(size), hdc, ctypes.byref(pt_src), 0,
                                   ctypes.byref(blend), ULW_ALPHA)
    finally:
        gdi32.SelectObject(hdc, old); gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc); user32.ReleaseDC(0, hdc_screen)
