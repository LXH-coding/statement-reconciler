"""应用图标：exe / 任务栏 / 窗口共用同一个 assets/app.ico。

图标由 `scripts/make_icon.py` 生成（唯一美术来源），打包时经 PyInstaller
`--add-data` 放进 `_internal/assets/`，运行时由 `icon_path()` 定位。

**读不到图标不算错误**：图标缺失不影响任何功能，所以失败全部静默降级。
"""
import os
import sys

from PySide6.QtGui import QIcon

_ICON = {}


def icon_path():
    """app.ico 的绝对路径。

    PyInstaller 把 `--add-data` 的内容解包到 `sys._MEIPASS`：
    - **onedir** 下它是 `_internal/`；
    - **onefile** 下它是 `%TEMP%\\_MEIxxxx`（每次启动临时解包、退出即删）。
    两种布局都一样能读到，所以本函数不用区分。开发态则回到项目根
    ——本文件在 src/ 下，上一级即项目根。

    ⚠️ 绝不能往 `sys._MEIPASS` 写任何东西（onefile 退出就删）。程序自己产生的
    `进度.json` / `error.log` 一律走 exe 同目录，见 `progress_store` / `main`。
    """
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None) or os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", "app.ico")


def app_icon():
    """QIcon 实例（进程内只读一次盘）。文件缺失时返回空 QIcon，不抛错。"""
    if "v" not in _ICON:
        try:
            _ICON["v"] = QIcon(icon_path())
        except Exception:
            _ICON["v"] = QIcon()
    return _ICON["v"]
