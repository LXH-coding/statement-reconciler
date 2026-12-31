"""桌面集成三件套的真实平台端到端验证：钉住 / 托盘 / 全局唤醒键。

**为什么不在 `tests/test_gui_flow.py` 里跑**：那份测试跑在 `offscreen` 平台下，
没有真实窗口句柄、也没有 shell 通知区——托盘建不起来，`WS_EX_TOPMOST` 位根本读不到，
测出来的只是 Qt 的降级路径。这三件事恰恰"只能在真环境里验"，所以单独一份脚本。

**不抢用户的按键**：脚本临时把唤醒键换成 `Ctrl+Alt+F9`（不是默认的 Alt+Space），
跑完把 `settings.json` 原样写回。

用法：
    D:/python.exe scripts/smoke_desktop.py

退出码 0 = 全过；1 = 有失败项。
"""
import ctypes
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

# 同目录辅助脚本
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import kill_residual  # noqa: E402

# 必须用真实平台插件：offscreen 下既没有通知区，也没有真的窗口句柄
os.environ.pop("QT_QPA_PLATFORM", None)

TEST_HOTKEY = "Ctrl+Alt+F9"     # 刻意避开默认的 Alt+Space，别在验证时抢用户/系统的按键
KEYUP = 0x0002
VK_CONTROL, VK_MENU, VK_F9 = 0x11, 0x12, 0x78

FAILURES = []


def check(name, cond, detail=""):
    print(("  [OK] " if cond else "  [!!] ") + name
          + (f"  → {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(name)


def press_hotkey():
    """合成一次 Ctrl+Alt+F9（真实按键，而不是直接发信号——那才是端到端）。"""
    u = ctypes.windll.user32
    for vk in (VK_CONTROL, VK_MENU, VK_F9):
        u.keybd_event(vk, 0, 0, 0)
    for vk in (VK_F9, VK_MENU, VK_CONTROL):
        u.keybd_event(vk, 0, KEYUP, 0)


def _cleanup_smoke():
    """杀无窗口残留；可见窗口留给用户自己处理。"""
    stats = kill_residual.cleanup(interactive=False)
    if stats["visible_skipped"]:
        print(f"  注意：保留了 {stats['visible_skipped']} 个可见窗口")


def main():
    if sys.platform != "win32":
        print("跳过：桌面集成的真实平台验证目前只覆盖 Windows")
        return 0

    print("[smoke] 开始前先清理可能存在的残留实例")
    _cleanup_smoke()

    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication

    import appsettings
    import theme
    import winpin
    from gui import MainWindow

    settings_file = appsettings.path()
    original = None
    if os.path.isfile(settings_file):
        with open(settings_file, encoding="utf-8") as f:
            original = f.read()
    # 用测试组合覆盖唤醒键；其余偏好保持用户原样
    appsettings.save({**appsettings.load(), "hotkey": TEST_HOTKEY})

    app = QApplication(sys.argv[:1])
    theme.apply(app)

    print("A. 建立带桌面集成的窗口")
    window = MainWindow(with_desktop=True)
    window.setAttribute(Qt.WA_DontShowOnScreen, True)   # 不在屏幕上闪出来
    window.show()
    app.processEvents()
    check("托盘图标已建立", window.tray.icon is not None)
    check("托盘悬浮文字是程序名",
          window.tray.icon is not None and window.tray.icon.toolTip(),
          window.tray.icon.toolTip() if window.tray.icon else "无托盘")
    check(f"唤醒键已注册（{TEST_HOTKEY}）",
          window.hotkeys.registered and window.hotkeys.spec == TEST_HOTKEY,
          window.hotkeys.spec)
    menu_texts = [a.text() for a in window.tray.menu.actions() if a.text()]
    check("托盘菜单有退出入口", "退出" in menu_texts, str(menu_texts))
    check("托盘菜单标出当前唤醒键",
          any(TEST_HOTKEY in t for t in menu_texts), str(menu_texts))

    print("\nB. 钉住 = 系统级「总在最前」（读真实的 WS_EX_TOPMOST 样式位）")
    window.btn_pin.setChecked(False)
    app.processEvents()
    check("初始未置顶", not winpin.is_pinned(window))
    geo = (window.pos().x(), window.pos().y(), window.width(), window.height())
    window.btn_pin.setChecked(True)
    app.processEvents()
    check("钉住后系统置顶位为真", winpin.is_pinned(window))
    check("钉住不改变窗口几何（位置照旧可拖）",
          (window.pos().x(), window.pos().y(), window.width(), window.height()) == geo)
    check("托盘菜单的钉住项已同步勾选", window.tray.act_pin.isChecked())

    print("\nC. 最小化 → 收进托盘")
    window.showMinimized()
    app.processEvents()
    app.processEvents()
    check("最小化后窗口隐藏（不是留在任务栏）", window.isHidden())

    print("\nD. 全局唤醒键（合成真实按键）→ 唤回窗口")
    fired = []
    window.hotkeys.activated.connect(lambda: fired.append(1))
    window.hide()
    QTimer.singleShot(200, press_hotkey)
    QTimer.singleShot(1600, app.quit)
    app.exec()
    check("合成按键触发了一次唤醒", len(fired) >= 1, f"触发 {len(fired)} 次")
    check("窗口已被唤回并置前", not window.isHidden() and not window.isMinimized())
    check("唤回后仍保持钉住", winpin.is_pinned(window))

    print("\nE. 点 × → 收进托盘（不退出）")
    window.close()
    app.processEvents()
    check("窗口隐藏", window.isHidden())
    check("没有退出进程", not window._quit_requested)
    check("托盘图标仍在", window.tray.icon is not None)
    check("唤醒键仍可用", window.hotkeys.registered)

    print("\nF. 托盘「退出」→ 真退出并释放系统资源")
    window.tray.quit_requested.emit()
    app.processEvents()
    check("标记为主动退出", window._quit_requested)
    check("唤醒键已注销", not window.hotkeys.registered)
    check("托盘图标已移除", window.tray.icon is None)

    # 收尾：还原用户设置
    if original is not None:
        with open(settings_file, "w", encoding="utf-8") as f:
            f.write(original)
        print("\n已还原 settings.json")

    print("\n[smoke] 结束后再清理一次残留实例")
    _cleanup_smoke()

    print("\n" + "=" * 60)
    if FAILURES:
        print(f"失败 {len(FAILURES)} 项：")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
