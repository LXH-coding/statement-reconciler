"""全局快捷键唤醒窗口：Win32 `RegisterHotKey` + 自建 message-only 窗口。

**为什么不用第三方热键库**：多一个依赖就多一份打包体积与「某个 Python 版本装不上」的风险。
`RegisterHotKey` 是系统自带能力，而且**注册失败会立刻返回 False**——快捷键被别的程序
占用时我们能当场告诉用户，而不是让它静默失效（用户会以为是自己按错了）。

**为什么不用 `QAbstractNativeEventFilter`（实测踩过）**：本机 PySide6 下，无论是
`RegisterHotKey(None, …)`（消息进线程队列）还是注册到主窗口句柄，`WM_HOTKEY` **都到不了**
过滤器——连同步 `SendMessage(hwnd, WM_HOTKEY, …)` 都到不了。而自己建一个 message-only
窗口注册热键，同一套合成按键立刻就能收到（`keybd_event` 与 `SendInput` 都验过）。
自己持窗口还顺带解决两个问题：热键不再依赖主窗口是否已建原生句柄、是否可见。

**为什么必须有修饰键**：裸键（如 F5）注册成全局热键会抢走所有程序的该按键，用户在别的
软件里按一下就跳到这里来。所以 `parse()` 拒绝没有修饰键的组合。

**默认值 Alt+Space 的代价**：它是 Windows 打开窗口系统菜单的快捷键，全局注册后本程序
运行期间，其它程序里按 Alt+Space 会被本程序接管（不再弹出窗口菜单）。`RegisterHotKey`
对此**不会报错**，所以用户很难联想到是这里——调用方必须主动说明一次，别让它静默生效。
"""
import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QObject, Signal

WM_HOTKEY = 0x0312

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 0x1, 0x2, 0x4, 0x8
MOD_NOREPEAT = 0x4000       # 长按不重复触发（否则按住会刷出一串窗口）
HOTKEY_ID = 0x515A          # 热键 ID 起始值；每次注册换一个（见 register 的原子性说明）
HOTKEY_ID_SPAN = 16         # 可用 ID 个数：够轮换，且远小于系统上限
HWND_MESSAGE = -3
ERROR_CLASS_ALREADY_EXISTS = 1410

# 抢系统键的默认组合及其代价；调用方据此提示用户（文案是给用户看的，别改名）
SYSTEM_KEY_NOTE = {
    "Alt+Space": "这是 Windows 打开窗口系统菜单的快捷键",
    "Alt+Esc": "这是 Windows 依次切换窗口的快捷键",
}

_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT,
         "shift": MOD_SHIFT, "win": MOD_WIN, "meta": MOD_WIN}

_VK_SPECIAL = {
    "space": 0x20, "tab": 0x09, "backspace": 0x08, "enter": 0x0D,
    "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "ins": 0x2D, "insert": 0x2D,
    "del": 0x2E, "delete": 0x2E, "home": 0x24, "end": 0x23, "pgup": 0x21,
    "pgdown": 0x22, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27,
    "down": 0x28, "minus": 0xBD, "equal": 0xBB, "comma": 0xBC,
    "period": 0xBE, "slash": 0xBF, "semicolon": 0xBA, "quote": 0xDE,
    "bracketleft": 0xDB, "bracketright": 0xDD, "backslash": 0xDC, "grave": 0xC0,
}


def parse(spec):
    """把 `"Ctrl+Alt+K"` 解析成 `(修饰键掩码, 虚拟键码)`；无效组合返回 `(0, 0)`。

    刻意自己解析文本，而不是读 Qt 的按键枚举：文本是**持久化**的形式（settings.json 里
    存的就是它），解析逻辑与 Qt 版本无关，也便于单测。
    """
    if not spec:
        return 0, 0
    text = str(spec).split(",")[0].strip()          # 只取第一组组合键
    mods, vk = 0, 0
    for token in [t for t in text.split("+") if t.strip()]:
        low = token.strip().lower()
        if low in _MODS:
            mods |= _MODS[low]
            continue
        # 主键只允许一个：`Ctrl+A+B` 不是合法热键，取最后一个会把用户的意思猜错。
        # ASCII 判定不能省——Python 里 "中".isalnum() 也是 True，漏了它会把汉字当成
        # 键码送进 RegisterHotKey，注册必然失败却被报成"已被占用"，误导用户。
        if vk:
            return 0, 0
        if len(low) == 1 and low.isascii() and low.isalnum():
            vk = ord(low.upper())                   # A-Z / 0-9：VK 即大写字符的 ASCII
            continue
        if len(low) >= 2 and low[0] == "f" and low[1:].isdigit():
            n = int(low[1:])
            if 1 <= n <= 24:
                vk = 0x6F + n                       # VK_F1 = 0x70
                continue
            return 0, 0
        if low in _VK_SPECIAL:
            vk = _VK_SPECIAL[low]
            continue
        return 0, 0                                 # 有无法识别的键 → 整条判为无效
    if not vk or not mods:
        return 0, 0                                 # 必须有修饰键，理由见模块 docstring
    return mods, vk


def normalize(spec):
    """把用户输入整理成存储格式（只保留第一组组合键、去掉空白）。"""
    if not spec:
        return ""
    return "+".join(t.strip() for t in str(spec).split(",")[0].split("+") if t.strip())


# ---------------------------------------------------------------- Win32 细节
# 所有调用显式声明 argtypes/restype：64 位下句柄不能按默认 c_int 传（会被截断），
# 窗口过程返回 LRESULT 也必须声明，否则 DefWindowProc 报参数溢出。
if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32

    _LRESULT = ctypes.c_ssize_t
    _WPARAM = ctypes.c_size_t
    _WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, wintypes.HWND, ctypes.c_uint,
                                  _WPARAM, _LRESULT)

    # ⚠️ HMODULE 必须声明 restype：模块基址永远是高地址（如 0x7FF6xxxxxxxx），
    # 不声明时 ctypes 按默认 c_int 返回 → 高 32 位被丢掉，得到的是野指针。
    # 实测代价（打包版才暴露）：把截断后的 hInstance 传给 RegisterClassW 会直接
    # **access violation**（开发态碰巧没崩，因为地址低位恰好落在可容忍范围）。
    # 对比：HWND 一般是小数值，截断了也常常无害——所以不能靠"别的句柄没声明也没事"类推。
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    _kernel32.GetLastError.restype = wintypes.DWORD

    _user32.DefWindowProcW.argtypes = [wintypes.HWND, ctypes.c_uint,
                                       _WPARAM, _LRESULT]
    _user32.DefWindowProcW.restype = _LRESULT
    _user32.RegisterClassW.argtypes = [ctypes.c_void_p]
    _user32.RegisterClassW.restype = wintypes.ATOM
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int,
                                       ctypes.c_uint, ctypes.c_uint]
    _user32.RegisterHotKey.restype = wintypes.BOOL
    _user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.UnregisterHotKey.restype = wintypes.BOOL

    class _WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", ctypes.c_uint), ("lpfnWndProc", _WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", ctypes.c_void_p), ("hbrBackground", ctypes.c_void_p),
                    ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR)]
else:                                                   # pragma: no cover
    _user32 = _kernel32 = None


class _MessageWindow:
    """隐藏的 message-only 窗口：只为收 WM_HOTKEY 而存在。

    消息由 Qt 的事件循环投递给它的窗口过程（Qt 会派发非 Qt 窗口的消息，实测在
    `app.exec()` 里能收到），因此回调天然在 GUI 线程上——可以直接发 Qt 信号。
    """

    def __init__(self, on_hotkey):
        self._on_hotkey = on_hotkey
        # 回调对象**必须**由实例持有：交给 ctypes 的引用被回收后，窗口过程会成为野指针
        self._proc = _WNDPROC(self._wnd_proc)
        self.hwnd = None
        self._class = f"QzhkHotkey_{id(self):x}"
        self._create()

    def _create(self):
        cls = _WNDCLASSW()
        cls.lpfnWndProc = self._proc
        cls.hInstance = _kernel32.GetModuleHandleW(None)
        cls.lpszClassName = self._class
        if not _user32.RegisterClassW(ctypes.byref(cls)):
            err = _kernel32.GetLastError()
            if err != ERROR_CLASS_ALREADY_EXISTS:        # 同名类已注册可继续用
                raise OSError(f"RegisterClassW 失败（{err}）")
        self.hwnd = _user32.CreateWindowExW(
            0, self._class, "qingzhang-hotkey", 0, 0, 0, 0, 0,
            wintypes.HWND(HWND_MESSAGE), None, _kernel32.GetModuleHandleW(None), None)
        if not self.hwnd:
            raise OSError("创建 message-only 窗口失败")

    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        if msg == WM_HOTKEY:
            try:
                self._on_hotkey()
            except Exception:
                pass        # 回调异常不能穿回系统窗口过程（会打断消息循环）
            return 0
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def destroy(self):
        if self.hwnd:
            _user32.DestroyWindow(self.hwnd)
            self.hwnd = None


class HotkeyManager(QObject):
    """全局快捷键的注册/注销；按下时发 `activated` 信号。"""

    activated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._win = None
        self._id = 0                    # 当前生效的热键 ID（0 = 没有）
        self._next = HOTKEY_ID          # 下一次注册用的 ID（保证与当前那个不同）
        self._spec = ""

    def _ensure_window(self):
        if self._win is None:
            self._win = _MessageWindow(self.activated.emit)
        return self._win

    @property
    def registered(self):
        return bool(self._spec)

    @property
    def spec(self):
        return self._spec

    def register(self, spec):
        """注册（替换旧注册）。返回 `(是否成功, 给用户看的原因)`。

        **先抢新的、成功了再放旧的**：改快捷键失败（组合无效或被占用）时，手头那一个
        照旧可用——否则用户只是想换个组合，却把原本能用的唤醒键也弄丢了，等于失去
        唯一的唤回手段。用**不同 ID** 注册是这里的关键（同一个 ID 没法同时持有两个）。
        """
        if sys.platform != "win32":
            return False, "全局快捷键目前只支持 Windows"
        mods, vk = parse(spec)
        if not vk:
            return False, "快捷键无效：需要「修饰键 + 一个键」，例如 Ctrl+Alt+K"
        candidate = self._next
        try:
            win = self._ensure_window()
            if not _user32.RegisterHotKey(win.hwnd, candidate, mods | MOD_NOREPEAT, vk):
                return False, "这个组合已被其它程序占用，换一个试试"
        except Exception as e:                           # pragma: no cover
            self._win = None
            return False, f"注册失败：{e}"
        if self._spec:                                   # 新的到手后才放开旧的
            try:
                _user32.UnregisterHotKey(self._win.hwnd, self._id)
            except Exception:
                pass
        self._id = candidate
        self._next = HOTKEY_ID + (candidate - HOTKEY_ID + 1) % HOTKEY_ID_SPAN
        self._spec = normalize(spec)
        return True, ""

    def unregister(self):
        """注销。未注册时静默返回——调用方不需要关心当前状态。"""
        if not self._spec:
            return
        try:
            if self._win is not None and self._id:
                _user32.UnregisterHotKey(self._win.hwnd, self._id)
        except Exception:
            pass
        self._spec = ""
        self._id = 0

    def shutdown(self):
        """退出前彻底释放：注销热键并销毁窗口。"""
        self.unregister()
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:
                pass
            self._win = None
