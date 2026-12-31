"""窗口置顶（界面上的「钉住」）。

钉住的语义：**窗口始终显示在其它程序之上**——点别的窗口不会把它盖住，
它也不会因为失去焦点而被挤到后面。窗口位置照旧可以随便拖。

### 为什么用 Win32 `SetWindowPos` 而不是 Qt 的 `setWindowFlag`
`setWindowFlag(Qt.WindowStaysOnTopHint)` 会**销毁并重建原生窗口**：实测窗口会闪一下、
掉焦点，位置与最大化状态也可能被重算。`SetWindowPos(HWND_TOPMOST)` 只改窗口的扩展样式位，
实测置顶/取消都保持原位原尺寸，`hide()`/`show()` 往返之后置顶状态也不丢
（「收进托盘再唤回」走的就是这条路径）。

非 Windows 或调用失败时回退到 Qt 的 `setWindowFlag`：功能不丢，代价只是窗口闪一下。
"""
import ctypes
import sys

from PySide6.QtCore import Qt

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x0008

# 所有调用显式声明 argtypes/restype：64 位下句柄不能按默认 c_int 传（会被截断成野指针）。
if sys.platform == "win32":                                  # pragma: no cover
    _u = ctypes.windll.user32
    _u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_uint]
    _u.SetWindowPos.restype = ctypes.c_bool
    # 64 位优先用 GetWindowLongPtrW：句柄/返回值都不会被按 32 位截断。
    # GWL_EXSTYLE 本身只有 32 位，但统一走指针版更稳妥，也避免以后再踩同类坑。
    _get_window_long = getattr(_u, "GetWindowLongPtrW", None) or _u.GetWindowLongW
    _get_window_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _get_window_long.restype = ctypes.c_ssize_t
    _u.IsWindow.argtypes = [ctypes.c_void_p]
    _u.IsWindow.restype = ctypes.c_bool
else:
    _u = None
    _get_window_long = None


def _hwnd(widget):
    """窗口的原生句柄；窗口尚未建立句柄时返回 None。"""
    try:
        handle = int(widget.winId())
    except Exception:
        return None
    if not handle:
        return None
    if _u is not None and not _u.IsWindow(ctypes.c_void_p(handle)):
        return None
    return ctypes.c_void_p(handle)


def is_pinned(widget):
    """窗口当前是否置顶。

    从**系统实际状态**读（`WS_EX_TOPMOST` 样式位），而不是读我们自己记的标志——
    这样断言测的是真实结果，也不会因为外部程序改过窗口状态而骗自己。
    """
    handle = _hwnd(widget)
    if handle is not None and _u is not None and _get_window_long is not None:
        try:
            return bool(_get_window_long(handle, GWL_EXSTYLE) & WS_EX_TOPMOST)
        except Exception:
            pass
    return bool(widget.windowFlags() & Qt.WindowStaysOnTopHint)


def set_pinned(widget, on):
    """钉住 / 取消钉住，返回**实际生效**的结果。"""
    handle = _hwnd(widget)
    if handle is not None and _u is not None:
        try:
            _u.SetWindowPos(handle, ctypes.c_void_p(HWND_TOPMOST if on else HWND_NOTOPMOST),
                            0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            return is_pinned(widget)
        except Exception:
            pass
    # 回退路径：Qt 会重建原生窗口。只在窗口本来就可见时补一次 show()——
    # 从托盘隐藏着的窗口被这里 show 出来，等于"用户没点它却自己弹出来"。
    widget.setWindowFlag(Qt.WindowStaysOnTopHint, bool(on))
    if widget.isVisible():
        widget.show()
    return bool(widget.windowFlags() & Qt.WindowStaysOnTopHint)


def toggle(widget):
    return set_pinned(widget, not is_pinned(widget))
