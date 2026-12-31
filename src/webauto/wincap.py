# -*- coding: utf-8 -*-
"""把窗口截成 PNG。

用途：**验证"到底填进去了没有"** —— 比程序化读值更直观，也能直接把图给用户看。
（试过 `GetCurrentPattern` + `ValuePattern` 读值：那个 vtable 下标没实测通，
返回一律是参数错误。截图这条路不需要任何未验证的接口。）

⚠️ Chromium 是合成窗口，普通 `BitBlt` 抓到的常是黑块/白块，
必须用 `PrintWindow(..., PW_RENDERFULLCONTENT=2)`；再不行才退回抓屏幕对应区域
（前提是窗口可见且没被别的窗口盖住）。
"""
from __future__ import annotations

import ctypes
import os
from ctypes import POINTER, byref, c_long, c_void_p
from ctypes import wintypes

from . import uia

u32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

SRCCOPY = 0x00CC0020
PW_RENDERFULLCONTENT = 0x00000002
DIB_RGB_COLORS = 0

u32.GetWindowDC.argtypes = [wintypes.HWND]
u32.GetWindowDC.restype = wintypes.HDC
u32.GetDC.argtypes = [wintypes.HWND]
u32.GetDC.restype = wintypes.HDC
u32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
u32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
u32.PrintWindow.restype = wintypes.BOOL
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int,
                         wintypes.DWORD]
gdi32.BitBlt.restype = wintypes.BOOL


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", c_long), ("biHeight", c_long),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", c_long), ("biYPelsPerMeter", c_long),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                            c_void_p, POINTER(BITMAPINFO), wintypes.UINT]
gdi32.GetDIBits.restype = ctypes.c_int


def _grab(hwnd, w, h, origin, use_print=True):
    """抓一次像素，返回 BGRA 原始缓冲（交给 PIL 解释）。失败返回 None。"""
    hdc = u32.GetWindowDC(wintypes.HWND(hwnd))
    if not hdc:
        return None, "拿不到窗口 DC"
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    old = gdi32.SelectObject(mem, bmp)
    try:
        ok = bool(u32.PrintWindow(wintypes.HWND(hwnd), mem, PW_RENDERFULLCONTENT)) \
            if use_print else False
        note = "PrintWindow" if ok else "BitBlt(屏幕区域)"
        if not ok:
            desk = u32.GetDC(None)
            ok = bool(gdi32.BitBlt(mem, 0, 0, w, h, desk, origin[0], origin[1], SRCCOPY))
            u32.ReleaseDC(None, desk)
        if not ok:
            return None, "PrintWindow 与 BitBlt 都失败"

        bi = BITMAPINFO()
        bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.bmiHeader.biWidth = w
        bi.bmiHeader.biHeight = -h               # 负=自上而下，省掉一次翻转
        bi.bmiHeader.biPlanes = 1
        bi.bmiHeader.biBitCount = 32
        bi.bmiHeader.biCompression = 0
        buf = ctypes.create_string_buffer(w * h * 4)
        if gdi32.GetDIBits(mem, bmp, 0, h, buf, byref(bi), DIB_RGB_COLORS) == 0:
            return None, "GetDIBits 失败"
        return buf, note
    finally:
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        u32.ReleaseDC(wintypes.HWND(hwnd), hdc)


def capture_window(hwnd, path=None, crop=None, min_distinct_colors=3):
    """截图。(返回 image, note)；失败返回 (None, 原因)。

    `min_distinct_colors`：抓到的图如果几乎是纯色（Chromium 未渲染/被遮挡），
    当成失败 —— 免得把一张黑图当"填好了"的证据。
    """
    from PIL import Image, ImageGrab

    r = uia.window_rect(hwnd)
    if r[2] <= 0 or r[3] <= 0:
        return None, "窗口尺寸异常 %s" % (r,)

    for use_print in (True, False):
        buf, note = _grab(hwnd, r[2], r[3], (r[0], r[1]), use_print)
        if buf is None:
            continue
        img = Image.frombuffer("RGBA", (r[2], r[3]), buf, "raw", "BGRA", 0, 1).convert("RGB")
        colors = img.resize((min(img.width, 300), min(img.height, 300))).getcolors(4096)
        if colors is None or len(colors) < min_distinct_colors:
            continue                                  # 近乎纯色，换另一种抓法
        out = img.crop(crop) if crop else img
        if path:
            d = os.path.dirname(os.path.abspath(path))
            if d:
                os.makedirs(d, exist_ok=True)
            out.save(path)
        return out, "%s，%dx%d" % (note, out.width, out.height)

    # 兜底：PIL ImageGrab（all_screens=True 支持虚拟屏幕跨显示器）。
    # ⚠️ 窗口在**副屏/跨屏**时 PrintWindow 与窗口 DC 的 BitBlt 都可能拿到
    # 纯色（不同 DPI 显示器上 Chromium 合成路径的怪癖，2026-09-29 实测），
    # 屏幕级抓取是唯一可靠的。前提：窗口可见且在前台（调用方已保证）。
    try:
        img = ImageGrab.grab(bbox=(r[0], r[1], r[0] + r[2], r[1] + r[3]),
                             all_screens=True).convert("RGB")
        colors = img.resize((min(img.width, 300), min(img.height, 300))).getcolors(4096)
        if colors is not None and len(colors) >= min_distinct_colors:
            out = img.crop(crop) if crop else img
            if path:
                d = os.path.dirname(os.path.abspath(path))
                if d:
                    os.makedirs(d, exist_ok=True)
                out.save(path)
            return out, "ImageGrab(屏幕)，%dx%d" % (out.width, out.height)
    except Exception as exc:                              # noqa: BLE001
        note = "ImageGrab 失败：%s" % exc
    else:
        note = "ImageGrab 也是纯色"
    return None, "抓不到可用画面（窗口最小化 / 被完全遮挡？%s）" % note
