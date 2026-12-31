"""系统托盘图标：悬浮文字、右键菜单与唤回窗口。

悬浮文字按要求就是**程序名称**（`version.APP_NAME`）——版本号放进右键菜单，
不占这一行提示：托盘提示是用户唯一一眼能看到的身份标识，塞版本号反而看不清是谁。

右键菜单同时充当「没有设置对话框」时的开关面板：钉住、最小化收托盘、关闭收托盘
三项都能在这里直接切换，勾选状态与窗口上的按钮双向同步。

托盘不可用时（极少数环境没有 shell 通知区）`start()` 返回 False，由调用方回退成
「最小化就是最小化到任务栏」。绝不能因为托盘起不来就把窗口藏起来——那会让程序变成
一个看得见进程却打不开的东西。
"""
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

import appicon
import version


class TrayController(QObject):
    show_requested = Signal()
    pin_toggled = Signal(bool)          # 用户在托盘菜单里切换「钉住」
    minimize_toggled = Signal(bool)
    close_toggled = Signal(bool)
    quit_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.icon = None
        self.menu = None
        self._actions = ()
        self._hinted = set()

    @staticmethod
    def available():
        return QSystemTrayIcon.isSystemTrayAvailable()

    def start(self):
        """建立托盘图标；成功返回 True。重复调用是幂等的。"""
        if self.icon is not None:
            return True
        if not self.available():
            return False
        icon = QSystemTrayIcon(appicon.app_icon(), self)
        icon.setToolTip(version.APP_NAME)            # 悬浮显示：程序名称

        menu = QMenu()
        act_show = QAction("显示主窗口", menu)
        act_show.triggered.connect(self.show_requested.emit)
        menu.addAction(act_show)
        # ⚠️ 勾选项不能写成 `connect(self.pin_toggled.emit)`：`QAction.triggered` 在 PySide 里
        # 可能匹配到**无参重载** `triggered()`，于是 `Signal(bool).emit` 收到 0 个参数直接抛
        # TypeError。改成用 lambda 显式读 action 的勾选状态——triggered 对 checkable 项
        # 是先切状态再发信号，所以这里读到的一定是新值。
        self.act_pin = QAction("钉住窗口（始终在最前）", menu)
        self.act_pin.setCheckable(True)
        self.act_pin.triggered.connect(
            lambda *_: self.pin_toggled.emit(self.act_pin.isChecked()))
        menu.addAction(self.act_pin)
        menu.addSeparator()
        self.act_min = QAction("最小化时收进托盘", menu)
        self.act_min.setCheckable(True)
        self.act_min.triggered.connect(
            lambda *_: self.minimize_toggled.emit(self.act_min.isChecked()))
        menu.addAction(self.act_min)
        self.act_close = QAction("关闭时收进托盘", menu)
        self.act_close.setCheckable(True)
        self.act_close.triggered.connect(
            lambda *_: self.close_toggled.emit(self.act_close.isChecked()))
        menu.addAction(self.act_close)
        menu.addSeparator()
        # 唤醒快捷键只作展示，不可点（本程序没有设置界面，改法是改 settings.json）
        self.act_hotkey = QAction("", menu)
        self.act_hotkey.setEnabled(False)
        menu.addAction(self.act_hotkey)
        menu.addSeparator()
        act_version = QAction(version.DISPLAY_NAME, menu)
        act_version.setEnabled(False)                # 版本号只作展示，不可点
        menu.addAction(act_version)
        menu.addSeparator()
        act_quit = QAction("退出", menu)
        act_quit.triggered.connect(self.quit_requested.emit)
        menu.addAction(act_quit)

        icon.setContextMenu(menu)
        icon.activated.connect(self._on_activated)
        icon.show()
        self.icon, self.menu = icon, menu
        # 持有引用，避免 QAction 被回收（PySide 不会替我们保活 C++ 侧不拥有的对象）
        self._actions = (act_show, act_version, act_quit)
        return True

    # ------------------------------------------------------------ 状态同步
    def sync(self, pinned=None, minimize=None, close=None, hotkey=None, hotkey_ok=True):
        """把窗口侧的状态刷到菜单勾选上（托盘菜单与顶部按钮共用同一份真值）。

        ⚠️ 用 `setChecked()`（不触发 `triggered`），别用 `trigger()`：
        后者会再发一次信号回到窗口，形成「同步 → 触发 → 同步」的回环。
        """
        if pinned is not None:
            self.act_pin.setChecked(bool(pinned))
        if minimize is not None:
            self.act_min.setChecked(bool(minimize))
        if close is not None:
            self.act_close.setChecked(bool(close))
        if hotkey is not None:
            self.act_hotkey.setText(
                f"唤醒快捷键：{hotkey}" if hotkey_ok
                else f"唤醒快捷键：{hotkey}（未生效·已被占用）")

    def _on_activated(self, reason):
        """单击与双击都唤回窗口：用户对托盘图标的直觉就是"点一下它该出来"。"""
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_requested.emit()

    def notify(self, title, text, msec=4000):
        if self.icon is not None:
            self.icon.showMessage(title, text, appicon.app_icon(), msec)

    def notify_once(self, key, title, text):
        """同一类提示只弹一次（"已收进托盘"这种首次引导，反复弹就是噪音）。

        按 `key` 去重，而不是一个全局开关：热点键提示与托盘提示是两件事，
        用一个开关会让第二条永远弹不出来。
        """
        if key in self._hinted:
            return
        self._hinted.add(key)
        self.notify(title, text)

    def stop(self):
        if self.icon is not None:
            self.icon.hide()
            self.icon = None
            self.menu = None
