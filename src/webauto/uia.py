# -*- coding: utf-8 -*-
"""UI Automation 的最小封装（纯 ctypes，零第三方依赖）。

为什么不用 playwright / selenium / pywinauto：内网装不上，而且会把单文件 exe
从 54 MB 炸到 300 MB+。
为什么不用 MSAA（oleacc）：**读不到 Chromium 的网页内容**，递归到底只有窗口按钮。

⚠️ 下面这些 vtable 下标是**实测**出来的（不是查文档得来的），改动前先看
skill `windows-uia-web-automation` 的第二节：

    IUIAutomation::ElementFromHandle            = 6
    IUIAutomation::ElementFromPoint             = 7
    IUIAutomation::GetFocusedElement            = 9
    IUIAutomation::CreatePropertyCondition      = 23   ← 写成 21 会当场崩溃
    IUIAutomationElement::SetFocus              = 3
    IUIAutomationElement::FindAll               = 6
    IUIAutomationElement::GetCurrentPropertyValue = 10

下标错一位不是抛异常，是**整个进程 access violation 硬崩**。
要新增调用，先按 skill 里的「子进程隔离扫描」把下标实测出来。

⚠️ 本文件任何地方都不许 import 引擎/GUI（它只负责"跟系统对话"）。
"""
from __future__ import annotations

import ctypes
import uuid
from ctypes import POINTER, byref, c_int, c_long, c_ulong, c_void_p
from ctypes import wintypes

u32 = ctypes.windll.user32
ole32 = ctypes.windll.ole32
oleaut = ctypes.windll.oleaut32

oleaut.SysFreeString.argtypes = [c_void_p]
# ⚠️ 不设 restype 的话 SysAllocString 默认按 32 位 int 返回，64 位堆指针被截断，
#    拿它传给 SetValue 一用就崩（跟 GetForegroundWindow 不设 restype 是同一类坑）。
oleaut.SysAllocString.argtypes = [wintypes.LPCWSTR]
oleaut.SysAllocString.restype = c_void_p
oleaut.SafeArrayAccessData.argtypes = [c_void_p, POINTER(c_void_p)]
oleaut.SafeArrayUnaccessData.argtypes = [c_void_p]

u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, c_int]
u32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, c_int]

CLSID_UIA = "{FF48DBA4-60EF-4201-AA87-54103EEF594E}"
IID_UIA = "{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}"

VT_I4, VT_BSTR = 3, 8
VT_ARRAY_R8 = 0x2000 | 5

# 控件类型
CT_BUTTON, CT_EDIT, CT_TEXT, CT_LISTITEM = 50000, 50004, 50020, 50030
# 表格单元格：Element UI 的表格把每个单元格暴露成 DataItem —— 结果表格的
# 「状态」表头就是靠它才定位得到（复选框本身 UIA 读不到，见 session._select_all）
CT_DATAITEM = 50029
# 滚动条 50014 / 滑块 50027（2026-12-30 隔离子进程实测：竖直/水平 ScrollBar 及其内部 Thumb 均可读出矩形）
CT_SCROLLBAR, CT_THUMB = 50014, 50027

# 属性 ID
P_BOUNDING, P_CONTROLTYPE, P_NAME = 30001, 30003, 30005
P_ISENABLED, P_AUTOMATIONID, P_CLASSNAME = 30010, 30011, 30012
P_OFFSCREEN = 30022

# FindAll 的作用域
SCOPE_DESCENDANTS = 4

# ---------------------------------------------------------------- Patterns
# ⚠️ 以下全部实测确认（2026-09-28，本机 Edge + Element UI 页面）：
#   IUIAutomationElement::GetCurrentPattern = 16
#     第一个参数是**整数 patternId**（Value=10002、Invoke=10000），**不是 GUID**！
#     传 GUID 会一直返回 E_INVALIDARG（我在这上面卡了一轮 —— 不是下标错，是参数错）。
#   IUIAutomationValuePattern::SetValue = 4（参数是 BSTR，按值传；SysAllocString
#     必须 restype=c_void_p，否则 64 位指针被截断，一用就崩）
#   IUIAutomationInvokePattern::Invoke  = 3（**无参数** —— 多传一个就崩）
#   注意：IValuePattern::get_Value（下标 3）对 Chromium 返回空值 —— **读不回**，
#   所以「填进去了没有」只能靠截图（见 wincap.py）。
PATTERN_INVOKE, PATTERN_VALUE = 10000, 10002
IDX_CREATE_AND_COND = 25
IDX_GET_PATTERN, IDX_INVOKE, IDX_SET_VALUE = 16, 3, 4


def release(punk):
    """释放 COM 引用（IUnknown::Release 在下标 2）。"""
    if punk and punk.value:
        _vcall(punk, 2, [])


class GUID(ctypes.Structure):
    _fields_ = [("d1", c_ulong), ("d2", ctypes.c_ushort), ("d3", ctypes.c_ushort),
                ("d4", ctypes.c_ubyte * 8)]


class VARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort),
                ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort), ("value", c_void_p)]


class POINT(ctypes.Structure):
    _fields_ = [("x", c_long), ("y", c_long)]


class RECT(ctypes.Structure):
    _fields_ = [("left", c_long), ("top", c_long), ("right", c_long), ("bottom", c_long)]


def _guid(text):
    u = uuid.UUID(text)
    return GUID(u.time_low, u.time_mid, u.time_hi_version,
                (ctypes.c_ubyte * 8)(*u.bytes[8:]))


def _vcall(obj, index, argtypes, *args):
    """按下标调 COM 虚函数。obj 是 c_void_p。"""
    vtable = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(c_long, c_void_p, *argtypes)
    return proto(vtable[index])(obj, *args)


def make_dpi_aware():
    """⚠️ 必须在任何取坐标/取矩形之前调用。

    不做这一步，缩放屏上 UIA 给的矩形和光标坐标是**两套口径**，
    `element_from_point` 会静默取到完全不相干的元素（不报错，只是错）。
    """
    try:
        u32.SetProcessDpiAwarenessContext.argtypes = [c_void_p]
        u32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if u32.SetProcessDpiAwarenessContext(c_void_p(-4 & 0xFFFFFFFFFFFFFFFF)):
            return "per-monitor-v2"
    except (AttributeError, OSError):
        pass
    try:
        if u32.SetProcessDPIAware():
            return "system"
    except (AttributeError, OSError):
        pass
    return "none"


def find_window(title_needle):
    """按标题片段找可见的顶层窗口，返回 HWND 或 None。"""
    found = {"h": None}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lparam):
        if not u32.IsWindowVisible(hwnd):
            return True
        n = u32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, buf, n + 1)
            if title_needle in buf.value:
                found["h"] = int(hwnd)
        return True

    u32.EnumWindows(cb, 0)
    return found["h"]


def window_title(hwnd):
    n = u32.GetWindowTextLengthW(wintypes.HWND(hwnd))
    buf = ctypes.create_unicode_buffer(n + 1)
    u32.GetWindowTextW(wintypes.HWND(hwnd), buf, n + 1)
    return buf.value


def window_rect(hwnd):
    r = RECT()
    u32.GetWindowRect(wintypes.HWND(hwnd), byref(r))
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


def top_level_windows(class_prefix=None):
    """可见的顶层窗口 → [(hwnd, class_name, title)]。

    ⚠️ 找浏览器窗口**别只按标题**：标题跟着用户当前页签变
    （实测过一次，用户切了页签后标题里就没有目标站点了）。
    正确做法是拿候选窗口去**看内容**——见 `targets.find_page_window`。
    """
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lparam):
        if not u32.IsWindowVisible(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(256)
        u32.GetClassNameW(hwnd, buf, 256)
        if class_prefix and not buf.value.startswith(class_prefix):
            return True
        out.append((int(hwnd), buf.value, window_title(int(hwnd))))
        return True

    u32.EnumWindows(cb, 0)
    return out


CHROMIUM_CLASS_PREFIX = "Chrome_WidgetWin"


def cursor_pos():
    p = POINT()
    u32.GetCursorPos(byref(p))
    return (p.x, p.y)


def foreground_window():
    return int(u32.GetForegroundWindow())


def set_foreground(hwnd):
    u32.SetForegroundWindow(wintypes.HWND(hwnd))


class Element:
    """IUIAutomationElement 的薄包装。字段每次都现读（页面刷新后旧指针会失效）。"""

    __slots__ = ("_p", "_uia")

    def __init__(self, ptr, uia):
        self._p = ptr
        self._uia = uia

    # ---------------------------------------------------------------- 属性
    def _prop(self, pid):
        v = VARIANT()
        if self._p.value and _vcall(self._p, 10, [c_int, POINTER(VARIANT)], pid, byref(v)) == 0:
            if v.vt == VT_BSTR and v.value:
                s = ctypes.cast(v.value, ctypes.c_wchar_p).value
                oleaut.SysFreeString(v.value)
                return s
            if v.vt == VT_I4:
                return v.value
            if v.vt == 11:                        # VT_BOOL
                return bool(v.value)
        return None

    @property
    def control_type(self):
        return self._prop(P_CONTROLTYPE)

    @property
    def name(self):
        return self._prop(P_NAME) or ""

    @property
    def automation_id(self):
        return self._prop(P_AUTOMATIONID) or ""

    @property
    def class_name(self):
        return self._prop(P_CLASSNAME) or ""

    @property
    def is_enabled(self):
        return self._prop(P_ISENABLED)

    @property
    def is_offscreen(self):
        """元素当前**可见与否**（被折叠收起 / 滚出屏幕都算 True）。

        ⚠️ **被折叠隐藏的元素仍然在 UIA 树里**，位置还是收起前的旧值 ——
        所以「找到了元素」「SetValue 返回成功」都不代表看得见、更不代表前端认账。
        写入前必须查这一项，否则就是把值写进一个看不见的框里
        （2026-09-29 实测：筛选区被「更多」收起后照样"填成功"，用户却什么都没看到）。
        """
        v = VARIANT()
        if _vcall(self._p, 10, [c_int, POINTER(VARIANT)], P_OFFSCREEN, byref(v)) == 0:
            if v.vt in (11, 3):                    # VT_BOOL（个别实现给 int）
                return bool(v.value)
        return False                               # 读不到就当可见，别误伤

    @property
    def rect(self):
        """(x, y, w, h)。BoundingRectangle 在 VARIANT 里是 VT_ARRAY|VT_R8。"""
        v = VARIANT()
        if _vcall(self._p, 10, [c_int, POINTER(VARIANT)], P_BOUNDING, byref(v)) != 0:
            return None
        if v.vt != VT_ARRAY_R8 or not v.value:
            return None
        pv = c_void_p()
        if oleaut.SafeArrayAccessData(c_void_p(v.value), byref(pv)) != 0:
            return None
        d = ctypes.cast(pv, POINTER(ctypes.c_double))
        out = (d[0], d[1], d[2], d[3])
        oleaut.SafeArrayUnaccessData(c_void_p(v.value))
        return out

    @property
    def center(self):
        r = self.rect
        if not r:
            return None
        return (int(r[0] + r[2] / 2), int(r[1] + r[3] / 2))

    # ---------------------------------------------------------------- 动作
    def set_focus(self):
        return _vcall(self._p, 3, []) == 0

    # ------------------------------------------------------------ 后台模式
    def pattern(self, pattern_id):
        """取组件的 Pattern（如 Value/Invoke）。失败返回 None。"""
        out = c_void_p()
        hr = _vcall(self._p, IDX_GET_PATTERN, [c_int, POINTER(c_void_p)],
                    pattern_id, byref(out))
        return out if hr == 0 and out.value else None

    def set_value(self, text):
        """**后台**写值（不打扰前台窗口）。

        这条路不经过剪贴板、不需要浏览器在最前 —— 你在别的窗口打字也不受影响。
        ⚠️ 对"只认 paste 事件"的组件无效，那种情况退回聚焦+粘贴（见 wininput）。
        成功返回 True。
        """
        pat = self.pattern(PATTERN_VALUE)
        if not pat:
            return False
        bstr = oleaut.SysAllocString(text)
        try:
            return _vcall(pat, IDX_SET_VALUE, [c_void_p], bstr) == 0
        finally:
            oleaut.SysFreeString(bstr)
            release(pat)

    def invoke(self):
        """**后台**点按钮（不打扰前台窗口）。成功返回 True。"""
        pat = self.pattern(PATTERN_INVOKE)
        if not pat:
            return False
        try:
            return _vcall(pat, IDX_INVOKE, []) == 0
        finally:
            release(pat)

    def find_all(self, control_type=None, scope=SCOPE_DESCENDANTS):
        cond = self._uia.make_condition(control_type)
        arr = c_void_p()
        if _vcall(self._p, 6, [c_int, c_void_p, POINTER(c_void_p)],
                  scope, cond, byref(arr)) != 0 or not arr.value:
            return []
        n = c_int()
        _vcall(arr, 3, [POINTER(c_int)], byref(n))
        out = []
        for i in range(n.value):
            e = c_void_p()
            _vcall(arr, 4, [c_int, POINTER(c_void_p)], i, byref(e))
            if e.value:
                out.append(Element(e, self._uia))
        return out


    def find_buttons_by_name(self, name):
        """在子树里按「按钮控件类型 + Name 精确相等」原生过滤（CreateAndCondition 下标 25）。

        2026-12-30 隔离子进程实测确认下标：24/26 报 E_INVALIDARG、25 返回 S_OK；
        单次查询约 47ms（旧写法遍历全部按钮逐个读属性在 490 行弹窗下要好几秒）。
        仅新增组合条件，不改动任何既有 vtable 下标。
        """
        cond_type = self._uia.make_condition(CT_BUTTON)
        if not cond_type:
            return []
        bstr = oleaut.SysAllocString(name)
        cond_and = c_void_p()
        cond_name = c_void_p()
        try:
            var = VARIANT()
            var.vt, var.value = VT_BSTR, bstr
            hr = _vcall(self._uia._p, 23, [c_int, VARIANT, POINTER(c_void_p)],
                        P_NAME, var, byref(cond_name))
            if hr == 0 and cond_name.value:
                hr = _vcall(self._uia._p, IDX_CREATE_AND_COND,
                            [c_void_p, c_void_p, POINTER(c_void_p)],
                            cond_type, cond_name.value, byref(cond_and))
            if hr != 0 or not cond_and.value:
                return []
        finally:
            oleaut.SysFreeString(bstr)
            release(cond_name)
            release(cond_type)
        try:
            arr = c_void_p()
            if _vcall(self._p, 6, [c_int, c_void_p, POINTER(c_void_p)],
                      SCOPE_DESCENDANTS, cond_and.value, byref(arr)) != 0 or not arr.value:
                return []
            try:
                n = c_int()
                out = []
                _vcall(arr, 3, [POINTER(c_int)], byref(n))
                for i in range(n.value):
                    e = c_void_p()
                    _vcall(arr, 4, [c_int, POINTER(c_void_p)], i, byref(e))
                    if e.value:
                        out.append(Element(e, self._uia))
                return out
            finally:
                release(arr)
        finally:
            release(cond_and)


class Uia:
    def __init__(self):
        ole32.CoInitialize(None)
        p = c_void_p()
        hr = ole32.CoCreateInstance(byref(_guid(CLSID_UIA)), None, 1,
                                    byref(_guid(IID_UIA)), byref(p))
        if hr != 0 or not p.value:
            raise RuntimeError("拿不到 IUIAutomation（hr=%s）" % hr)
        self._p = p

    # ---------------------------------------------------------------- 构造
    def window_from_hwnd(self, hwnd):
        el = c_void_p()
        hr = _vcall(self._p, 6, [wintypes.HWND, POINTER(c_void_p)],
                    wintypes.HWND(hwnd), byref(el))
        return Element(el, self) if hr == 0 and el.value else None

    def window(self, title_needle):
        """按标题片段取窗口元素。找不到返回 (None, None)。

        ⚠️ 优先用 `targets.find_page_window`（按内容认窗口）；本方法只在
        你已经确定标题稳定时才用。
        """
        hwnd = find_window(title_needle)
        if not hwnd:
            return None, None
        return self.window_from_hwnd(hwnd), hwnd

    def element_from_point(self, x, y):
        """点坐标反查元素 —— 「录制」的地基（记元素，不记坐标）。"""
        if x < 0 or y < 0:
            return None
        el = c_void_p()
        hr = _vcall(self._p, 7, [POINT, POINTER(c_void_p)],
                    POINT(int(x), int(y)), byref(el))
        return Element(el, self) if hr == 0 and el.value else None

    def focused(self):
        el = c_void_p()
        hr = _vcall(self._p, 9, [POINTER(c_void_p)], byref(el))
        return Element(el, self) if hr == 0 and el.value else None

    def make_condition(self, control_type=None):
        if control_type is None:
            return None
        cond = c_void_p()
        var = VARIANT()
        var.vt = VT_I4
        var.value = c_void_p(control_type)
        if _vcall(self._p, 23, [c_int, VARIANT, POINTER(c_void_p)],
                  30003, var, byref(cond)) != 0:
            return None
        return cond
