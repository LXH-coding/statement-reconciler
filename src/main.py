"""程序入口。

用法：`python main.py [--tray]`
`--tray`：静默启动到系统托盘、不弹窗口（开机自启项用的就是这个）。

三件必须在最早期做完的事：
1. **崩溃可见**——窗口程序（`--windowed`）没有控制台，异常会静默消失；
   这里把 traceback 落到程序目录的 `error.log`，出问题有迹可查。
2. **任务栏图标身份**——不设 AppUserModelID，Windows 会把 exe 图标换成默认的 python 图标。
3. **主题与图标**——统一在 QApplication 上套一次。
"""
import os
import sys
import traceback


def _base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _setup_error_log():
    import faulthandler

    log_path = os.path.join(_base_dir(), "error.log")
    try:
        stream = open(log_path, "a", encoding="utf-8", buffering=1)
    except OSError:
        return
    faulthandler.enable(stream)

    def hook(exc_type, exc_value, exc_tb):
        with open(log_path, "a", encoding="utf-8") as f:
            f.write("\n" + "=" * 60 + "\n")
            traceback.print_exception(exc_type, exc_value, exc_tb, file=f)
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = hook


def _set_taskbar_identity():
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes

        import version

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            f"Qingzhang.{version.APP_NAME}.{version.VERSION}")
    except Exception:
        pass


def main():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

    # 开机自启带上 --tray：登录后静默起在托盘，别用弹窗打断人
    start_hidden = "--tray" in sys.argv

    _setup_error_log()
    _set_taskbar_identity()

    from PySide6.QtWidgets import QApplication

    import appicon
    import theme
    import version
    from gui import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(version.APP_NAME)
    app.setApplicationDisplayName(version.DISPLAY_NAME)
    app.setWindowIcon(appicon.app_icon())
    theme.apply(app)

    window = MainWindow(start_hidden=start_hidden)
    # 尺寸按屏幕可用区域收一收（小屏或高缩放下不至于被压得放不下结果表），并居中显示
    screen = app.primaryScreen().availableGeometry()
    window.resize(min(window.width(), max(960, screen.width() - 60)),
                  min(window.height(), max(620, screen.height() - 60)))
    window.move(screen.center() - window.rect().center())

    if start_hidden and window.tray.icon is not None:
        # 静默起在托盘：**必须提示一次**，否则开机后什么都没出现，用户不知道程序在不在
        window.tray.notify(
            "已启动到系统托盘",
            f"{version.APP_NAME} 已在后台运行。双击托盘图标"
            + (f"、或按 {window.hotkeys.spec}" if window.hotkeys.registered else "")
            + "可打开窗口。")
    else:
        # 托盘没能建立时也要把窗口显示出来——否则程序会变成"看不见也打不开"
        window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
