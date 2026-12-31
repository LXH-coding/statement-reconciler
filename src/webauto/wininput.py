# -*- coding: utf-8 -*-
"""键盘鼠标注入与剪贴板。

为什么要「粘贴」而不是直接写值：网页那个选择框的「支持批量粘贴多个值」很可能
是前端挂在 `paste` 事件上的 —— 用 UIA 的 ValuePattern.SetValue 直接写会**绕过它**，
多值不会被拆分，表现成"填了一大串却查不出东西"。粘贴才忠实还原用户的操作。

⚠️ 所有按键都发给**前台窗口**。点击/粘贴之前必须先确认目标窗口是前台，
否则会打到别的窗口上。见 `click_at()` 里的校验。
"""
from __future__ import annotations

import ctypes
import time
from ctypes import POINTER, byref, c_long, c_ulong, c_void_p
from ctypes import wintypes

u32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32

VK_CONTROL, VK_V, VK_F8 = 0x11, 0x56, 0x77
VK_A, VK_DELETE, VK_RETURN = 0x41, 0x2E, 0x0D
VK_MENU, VK_LBUTTON = 0x12, 0x01
VK_ESCAPE = 0x1B
VK_END, VK_HOME = 0x23, 0x24

SW_RESTORE = 9

INPUT_KEYBOARD, INPUT_MOUSE = 1, 0
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
k32.GlobalAlloc.restype = wintypes.HGLOBAL
k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
k32.GlobalLock.restype = c_void_p
k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
u32.OpenClipboard.argtypes = [wintypes.HWND]
u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
u32.SetClipboardData.restype = wintypes.HANDLE
u32.GetClipboardData.argtypes = [wintypes.UINT]
u32.GetClipboardData.restype = wintypes.HANDLE
u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
u32.GetAsyncKeyState.restype = ctypes.c_short
u32.IsIconic.argtypes = [wintypes.HWND]
u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
u32.GetWindowThreadProcessId.restype = wintypes.DWORD
u32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
u32.AttachThreadInput.restype = wintypes.BOOL
# ⚠️ 不设 restype 的话 GetForegroundWindow 默认按 32 位 int 返回，
#    拿它跟 64 位 HWND 比较永远不相等 —— 会"明明切到前台了却以为没成功"。
u32.GetForegroundWindow.restype = wintypes.HWND
k32.GetCurrentThreadId.restype = wintypes.DWORD


def foreground_hwnd():
    h = u32.GetForegroundWindow()
    return int(h) if h else 0


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", POINTER(c_ulong))]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", c_long), ("dy", c_long), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", POINTER(c_ulong))]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


u32.SendInput.argtypes = [wintypes.UINT, POINTER(INPUT), ctypes.c_int]
u32.SendInput.restype = wintypes.UINT


# --------------------------------------------------------------------- 剪贴板
def get_clipboard():
    if not u32.OpenClipboard(None):
        return ""
    try:
        h = u32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        p = k32.GlobalLock(h)
        if not p:
            return ""
        try:
            return ctypes.c_wchar_p(p).value or ""
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


def set_clipboard(text):
    # ⚠️ 统一转成 Windows 惯例的 \r\n 行尾：网页「批量粘贴」按行拆分时对裸 \n
    # 认不出来（实测提示「无剪贴板数据」）；Qt 程序「复制」按钮落到剪贴板上
    # 本来就是 \r\n，这里保持一致。
    text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    if not u32.OpenClipboard(None):
        return False
    try:
        u32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        p = k32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k32.GlobalUnlock(h)
        u32.SetClipboardData(CF_UNICODETEXT, h)
        return True
    finally:
        u32.CloseClipboard()


# --------------------------------------------------------------------- 注入
def _key_event(vk, up=False):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki.wVk = vk
    inp.u.ki.dwFlags = KEYEVENTF_KEYUP if up else 0
    u32.SendInput(1, byref(inp), ctypes.sizeof(INPUT))


def _mouse_event(flags):
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.u.mi.dwFlags = flags
    u32.SendInput(1, byref(inp), ctypes.sizeof(INPUT))


def drag_to(x1, y1, x2, y2, steps=10, expect_fg=None, settle=0.2):
    """按住鼠标左键从 (x1,y1) 拖到 (x2,y2) 再松开（拖浏览器右侧滚动条用）。

    `expect_fg` 非空时先校验前台窗口，不匹配则不按下、直接返回 False。
    """
    if expect_fg is not None and foreground_hwnd() != int(expect_fg):
        return False, "前台窗口不是目标窗口（%s ≠ %s）" % (foreground_hwnd(), expect_fg)
    move_to(x1, y1)
    time.sleep(0.05)
    _mouse_event(MOUSEEVENTF_LEFTDOWN)
    try:
        time.sleep(0.08)
        for i in range(1, max(1, steps) + 1):
            xi = int(x1 + (x2 - x1) * i / max(1, steps))
            yi = int(y1 + (y2 - y1) * i / max(1, steps))
            move_to(xi, yi)
            time.sleep(0.03)
    finally:
        _mouse_event(MOUSEEVENTF_LEFTUP)
    time.sleep(settle)
    return True, "ok"


def send_paste(text, restore=True):
    """把 text 粘到当前焦点处。会自动还原用户原来的剪贴板内容。"""
    old = get_clipboard()
    if not set_clipboard(text):
        return False
    time.sleep(0.06)
    _key_event(VK_CONTROL)
    _key_event(VK_V)
    _key_event(VK_V, up=True)
    _key_event(VK_CONTROL, up=True)
    time.sleep(0.25)
    if restore:
        set_clipboard(old)
    return True


def press(vk, settle=0.12):
    _key_event(vk)
    _key_event(vk, up=True)
    time.sleep(settle)


def press_combo(mod, vk, settle=0.15):
    """组合键：`mod` 为 'ctrl' 或 'alt'，与 `vk` 同时按下后一起抬起。"""
    mvk = VK_CONTROL if mod == "ctrl" else VK_MENU
    _key_event(mvk)
    try:
        _key_event(vk)
        _key_event(vk, up=True)
    finally:
        _key_event(mvk, up=True)
    time.sleep(settle)


def wheel(notches, settle=0.08):
    """在**鼠标当前位置**滚轮：notches > 0 向上、< 0 向下（1 格 = 120）。

    用于「批量录入弹窗被撑高、确认按钮跑到可视区外面」时把内容滑动出来
    （2026-10-13 用户指出的场景）。滚轮不点击、不键入，不会误伤别的窗口，
    所以这里不做 `expect_fg` 校验 —— 但也因此**调用方要先把鼠标挪到目标窗口上**。
    """
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.u.mi.dwFlags = MOUSEEVENTF_WHEEL
    inp.u.mi.mouseData = int(notches * WHEEL_DELTA) & 0xFFFFFFFF
    u32.SendInput(1, byref(inp), ctypes.sizeof(INPUT))
    time.sleep(settle)


def clear_focused():
    """Ctrl+A 全选 + Delete 清空当前焦点。

    ⚠️ 每次填之前**必须**先清空 —— 这个页面的输入框是可清空的（带 ✕），
    不清空的话上一屏的值会留在里面，两个值叠在一起查询结果就是错的。
    """
    _key_event(VK_CONTROL)
    _key_event(VK_A)
    _key_event(VK_A, up=True)
    _key_event(VK_CONTROL, up=True)
    time.sleep(0.08)
    press(VK_DELETE)


def send_one_value(text, restore=True):
    """填**单个**值：清空 → 粘贴 → 回车确认。

    回车是给 el-select 这类"下拉选择框"用的 —— 粘进去只是把文字填进内部输入框，
    要按回车才会真正选中（否则鼠标一点别处，值就没了）。
    """
    clear_focused()
    ok = send_paste(text, restore=restore)
    time.sleep(0.15)
    press(VK_RETURN)
    return ok


def move_to(x, y):
    u32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)


def _alt_unlock():
    """合成一次 ALT 按下/抬起。

    Windows 规定「最近收到过输入的进程」才能抢前台。后台进程直接
    SetForegroundWindow 会被**静默拒绝**（不报错，就是不生效）——
    这一下就是让本进程"收到过输入"，把锁解开。单独按 ALT 不会产生任何字符。
    """
    down = INPUT()
    down.type = INPUT_KEYBOARD
    down.u.ki.wVk = VK_MENU
    up = INPUT()
    up.type = INPUT_KEYBOARD
    up.u.ki.wVk = VK_MENU
    up.u.ki.dwFlags = KEYEVENTF_KEYUP
    u32.SendInput(1, byref(down), ctypes.sizeof(INPUT))
    u32.SendInput(1, byref(up), ctypes.sizeof(INPUT))


def force_foreground(hwnd, timeout=4.0):
    """把窗口可靠地唤到前台并**验证**。返回 True/False。

    单靠 `SetForegroundWindow` 不行（前台锁，静默拒绝）。组合拳按顺序试：
      ① 最小化的先还原（最小化窗口设不了前台）
      ② 合成 ALT 解锁 + SetForegroundWindow
      ③ AttachThreadInput 借当前前台线程的输入权限再设一次
    每一步之后都读 `GetForegroundWindow()` 确认真的成功了 —— 不能只信返回值。
    """
    target = wintypes.HWND(hwnd)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if foreground_hwnd() == int(hwnd):
            return True
        if u32.IsIconic(target):
            u32.ShowWindow(target, SW_RESTORE)
            time.sleep(0.35)
        _alt_unlock()
        u32.SetForegroundWindow(target)
        time.sleep(0.35)
        if foreground_hwnd() == int(hwnd):
            return True
        fg = foreground_hwnd()
        my_tid = u32.GetWindowThreadProcessId(target, None)
        fg_tid = u32.GetWindowThreadProcessId(wintypes.HWND(fg), None) if fg else 0
        if fg and fg_tid and my_tid:
            u32.AttachThreadInput(my_tid, fg_tid, True)
            u32.SetForegroundWindow(target)
            u32.AttachThreadInput(my_tid, fg_tid, False)
        time.sleep(0.3)
        if foreground_hwnd() == int(hwnd):
            return True
    return False


def click_at(x, y, expect_fg=None, settle=0.35):
    """在 (x, y) 单击。expect_fg 非空时先校验前台窗口，不匹配就拒绝点。

    ⚠️ 校验不能省：用户随便点一下就可能把焦点弄走，那时按键会打到别的窗口上，
    变成"莫名其妙在别处点了两下"。
    """
    if expect_fg is not None and foreground_hwnd() != int(expect_fg):
        return False, "前台窗口不是目标窗口（%s ≠ %s）" % (foreground_hwnd(), expect_fg)
    move_to(x, y)
    _mouse_event(MOUSEEVENTF_LEFTDOWN)
    time.sleep(0.05)
    _mouse_event(MOUSEEVENTF_LEFTUP)
    time.sleep(settle)
    return True, "ok"


# --------------------------------------------------------------------- 录制
def left_button_down():
    return bool(u32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)


def wait_for_click(timeout=None, poll=0.03):
    """等用户点一下鼠标左键，返回点击坐标；超时返回 None。

    轮询 `GetAsyncKeyState` 而不是挂钩子（SetWindowsHookEx）：不需要消息循环、
    不需要管理员权限，也不会因 `LowLevelHooksTimeout` 被系统悄悄摘掉。
    人点鼠标的速度用 30ms 轮询足够。
    """
    start = time.monotonic()
    while left_button_down():                 # 等用户把手松开，避免接住上一次点击
        time.sleep(poll)
    while True:
        if left_button_down():
            pt = wintypes.POINT()
            u32.GetCursorPos(byref(pt))
            while left_button_down():         # 等松开，确保这是一次完整点击
                time.sleep(0.01)
            return (pt.x, pt.y)
        if timeout is not None and time.monotonic() - start > timeout:
            return None
        time.sleep(poll)
