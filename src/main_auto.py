"""自动填单版入口（第二个 exe）。

与 main.py **共用全部代码**，只有两处不同：
1. 身份：窗口标题 / 任务栏 / exe 名用 AUTO_*（对账单清账匹配_自动填单 v<版本>）
2. 多出「自动填写查询」等按钮（gui / wizard 看 `version.AUTO_VARIANT` 显隐）

⚠️ 必须在 import gui **之前**改写 version —— gui 在创建窗口时才读它，
但模块级常量（如 tray 文案）在 import 时取值，晚了就改不动了。

打包：`D:/python.exe scripts/build_exe.py --auto`
产物：dist/对账单清账匹配_自动填单_v<版本>.exe 与 results/ 同名副本（版本见 version.py）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import version                                   # noqa: E402

version.AUTO_VARIANT = True
version.APP_NAME = version.AUTO_NAME
version.VERSION = version.AUTO_VERSION
version.FULL_NAME = version.AUTO_FULL_NAME
version.DISPLAY_NAME = version.AUTO_DISPLAY_NAME

from main import main                            # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
