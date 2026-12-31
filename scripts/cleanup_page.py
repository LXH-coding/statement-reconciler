# -*- coding: utf-8 -*-
"""把网页收拾干净：关掉残留的「批量录入」弹窗 + 清空左右两个筛选框 + 截图留证。

什么时候用：自动填单**中途被中止**（跑到一半报错、或你按了停止、或直接关了程序）以后 ——
页面上可能留着没关掉的批量录入弹窗，它会把后面所有点击都挡住，
表现成"再跑就点什么都没反应"。

只做三件事，全部可逆：
  1. 按 3 次 Esc（关弹窗；没弹窗时按了也无害）
  2. 对左侧「凭证编号」与右侧「文本」各点一次 ❌（**只清这两个框**）
  3. 截一张图留证

⚠️ 刻意**不做**的事：不点「重置」（那会清掉你手工设的筛选条件）、不勾选、不清账。

用法：
    D:/python.exe scripts/cleanup_page.py
    D:/python.exe scripts/cleanup_page.py --keep-fields   # 只关弹窗，不动筛选框
"""
import argparse
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from webauto import session, targets, uia, wincap, wininput  # noqa: E402


def say(t=""):
    print(t, flush=True)


ap = argparse.ArgumentParser()
ap.add_argument("--keep-fields", action="store_true",
                help="只关残留弹窗，不清空左右两个筛选框")
args = ap.parse_args()

api, hwnd, win_el, _ = session.find_page()
if not hwnd:
    say("✗ 没找到清账页面")
    sys.exit(2)
wr = uia.window_rect(hwnd)
say("窗口：%s" % uia.window_title(hwnd)[:56])
say("唤到前台：%s" % wininput.force_foreground(hwnd))
time.sleep(0.5)

# 1) 关掉残留弹窗（Esc；开着就关，没开也无害）
for i in range(3):
    wininput.press(wininput.VK_ESCAPE)
    time.sleep(0.7)
say("已按 3 次 Esc")

# 2) 清掉左侧「凭证编号」与右侧「文本」（只清这两个框；--keep-fields 可跳过）
if args.keep_fields:
    say("按 --keep-fields 要求：两个筛选框保持原样")
for pick, label in (() if args.keep_fields else (("left", "凭证编号"), ("right", "文本"))):
    el, _note, err = targets.auto_locate(win_el, wr, label, pick)
    if el is None:
        say("  ✗ 定位「%s」失败：%s" % (label, err))
        continue
    if el.is_offscreen:
        say("  … 「%s」被折叠，跳过（不点「更多」，免得动用户的筛选区）" % label)
        continue
    log = []
    session._clear_via_x(hwnd, el, log, label)
    for s in log:
        say("  %s %s（%s）" % ("✅" if s.ok else "✗", s.text, pick))

time.sleep(0.8)
out = os.path.join(ROOT, "results", "诊断")
os.makedirs(out, exist_ok=True)
path = os.path.join(out, "清理后_%s.png" % time.strftime("%H%M%S"))
img, note = wincap.capture_window(hwnd, path=path)
say("截图：%s（%s）" % (path if img else "失败", note))
