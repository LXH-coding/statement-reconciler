# -*- coding: utf-8 -*-
"""网页自动化（测试阶段）。

与匹配程序的关系：**完全独立**。本包不 import engine / gui / wizard，
匹配程序也不知道它的存在。第 1 步先用独立脚本验证，确认无误后再接界面。

模块：
    uia.py        UI Automation 薄封装（纯 ctypes，读浏览器网页元素、点坐标反查元素）
    wininput.py   剪贴板 + SendInput（填值靠"粘贴"、点按钮靠"在元素中心单击"）
    targets.py    元素描述符（记元素不记坐标）+ 存盘 + 回放时找回
    screen.py     把「一屏」的数据整理成要填进网页的那两个多行文本
"""
