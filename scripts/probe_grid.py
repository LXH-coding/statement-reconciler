# -*- coding: utf-8 -*-
"""只读探针：把清账页面上的表格行、表头、表尾「计算结果」原样打出来。

⚠️ **不做任何点击**：不发鼠标、不按键、不抢焦点，只枚举 UIA 元素并读属性。
   所以随时可以跑，不会动到账务数据。

什么时候用：程序报「按对勾选找不到行」时先跑它 —— 一眼就能看出是
查询条件没把行查出来，还是单元格读不出来（UIA name 为空），
或者左右表的「状态」表头没读到。

用法：
    D:/python.exe scripts/probe_grid.py                # 表头 + 前 14 行 + 表尾
    D:/python.exe scripts/probe_grid.py --rows 40      # 多看几行
    D:/python.exe scripts/probe_grid.py --shot         # 顺手存一张窗口截图
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from webauto import grid, session, targets, uia, wincap      # noqa: E402


def say(text=""):
    print(text, flush=True)


def short(text, n=46):
    t = grid.norm(text)
    return t if len(t) <= n else t[:n] + "…"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=14, help="每侧最多打印多少行")
    ap.add_argument("--shot", action="store_true", help="存一张窗口截图")
    args = ap.parse_args()

    api, hwnd, win_el, notes = session.find_page()
    if not hwnd:
        say("✗ 没找到清账页面。请在浏览器里切到清账页签"
            "（网址结尾 clearing-bills-international）后重试。")
        for line in notes:
            say("   " + line)
        return 2
    wr = uia.window_rect(hwnd)
    say("窗口：%s" % uia.window_title(hwnd)[:60])
    say("窗口矩形（屏幕坐标）：%s" % (tuple(round(v) for v in wr),))

    cells = session._page_cells(win_el, wr)
    say("页面单元格（DataItem+Text 去重后）：%d 个" % len(cells))

    heads = session._status_heads(cells)
    say("「状态」表头：%d 个 → %s" % (len(heads), [tuple(round(v) for v in h) for h in heads]))
    if len(heads) < 2:
        say("⚠️ 期望左右各一个「状态」表头；不足 2 个时程序会拒绝勾选。")

    for side, side_name in (("left", "企业账"), ("right", "银行账")):
        rows = session._table_rows(cells, side, heads)
        say("")
        say("=" * 74)
        say("%s（%s）数据行：%d 行" % (side_name, side, len(rows)))
        say("=" * 74)
        for i, row in enumerate(rows[:args.rows], start=1):
            say("  第 %-3d 行  y=%s" % (i, round(row[0].cy)))
            for c in row:
                tag = ""
                if c.money() is not None:
                    tag = "  ← 金额 %s" % c.money()
                say("      x=%-6s w=%-4s %s%s"
                    % (round(c.rect[0]), round(c.rect[2]),
                       short(c.name) or "（读不到内容）", tag))
        if len(rows) > args.rows:
            say("  …（还有 %d 行）" % (len(rows) - args.rows))

    say("")
    say("=" * 74)
    # 分页条（「共 N 条」「N条/页」）在两表下方、**不在**表尾金额带里 ——
    # 顺手读一下，用来判断"待清账到底还剩多少条"（核对上一次清账的真实范围）。
    pager = [(r, e.name) for r, e in targets.page_elements(win_el, uia.CT_TEXT, wr)
             if ("共" in (e.name or "") and "条" in (e.name or ""))
             or "条/页" in (e.name or "")]
    say("分页条信息：%d 条" % len(pager))
    for r, name in pager:
        say("   y=%-5s x=%-6s %s" % (round(r[1]), round(r[0]), short(name, 40)))

    say("")
    say("=" * 74)
    cells_ft = session._footer_cells(win_el, wr)
    say("表尾那一带的元素 %d 个（按 y、x 排序）：" % len(cells_ft))
    for r, name in cells_ft:
        say("   y=%-5s x=%-6s w=%-4s %s" % (round(r[1]), round(r[0]), round(r[2]),
                                            short(name, 40)))
    footer = grid.parse_footer(cells_ft)
    say("解析出的「计算结果」：%s" % {grid.FOOTER_LABELS[k]: grid.fmt(v)
                                     for k, v in footer.items()})
    missing = [grid.FOOTER_LABELS[k] for k in grid.FOOTER_KEYS if k not in footer]
    if missing:
        say("⚠️ 缺 %s —— 金额对账会因此拒绝对账（也就不会点清账）。"
            % "、".join(missing))

    if args.shot:
        out = os.path.join(ROOT, "results", "诊断")
        os.makedirs(out, exist_ok=True)
        import time
        p = os.path.join(out, "探针_%s.png" % time.strftime("%H%M%S"))
        img, note = wincap.capture_window(hwnd, path=p)
        say("")
        say("截图：%s（%s）" % (p if img else "失败", note))
    return 0


if __name__ == "__main__":
    sys.exit(main())
