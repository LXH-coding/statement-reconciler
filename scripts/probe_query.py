# -*- coding: utf-8 -*-
"""只读查询探针：往网页某个筛选框填几个值 → 点「查询」→ 报「一共查出几条」+ 前几行。

**不勾选、不点清账**（只填值 + 点查询），所以随时可以跑。用途有两个：

1. **对照实验**：拿一个你眼睛看得见的、确实还在「待清账」的凭证号填进去，
   看能不能查出 1 条 —— 用来把"查不到"的两种原因分开：
       · 筛选字段没生效 / 值格式不对 → 连存在的行也查不出来
       · 这些行真被清掉了             → 存在的行查得出、目标行查不出
2. **量范围**：一次填进一批凭证号，用「共 N 条」读出这批里还剩几条在「待清账」。

用法：
    D:/python.exe scripts/probe_query.py --voucher 0100048719
    D:/python.exe scripts/probe_query.py --voucher 0100048719,0100048474
    D:/python.exe scripts/probe_query.py --text "收广州市大全机电设备有限公司款项"
    D:/python.exe scripts/probe_query.py --side right --voucher 4810000386
"""
from __future__ import annotations

import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from webauto import grid, session, targets, uia, wininput              # noqa: E402
from webauto.screen import FIELD_CREDENTIAL, FIELD_TEXT, QUERY_BUTTON  # noqa: E402


def say(text=""):
    print(text, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--side", choices=("left", "right"), default="left")
    ap.add_argument("--voucher", help="填入该侧「凭证编号」，多个用逗号分隔")
    ap.add_argument("--text", help="填入该侧「文本」，多个用逗号分隔")
    args = ap.parse_args()

    if not args.voucher and not args.text:
        say("✗ 至少要给 --voucher 或 --text 之一")
        return 2
    label = FIELD_TEXT if args.text else FIELD_CREDENTIAL
    values = [v.strip() for v in (args.text or args.voucher).split(",") if v.strip()]
    side_name = "左/企业账" if args.side == "left" else "右/银行账"

    api, hwnd, win_el, _notes = session.find_page()
    if not hwnd:
        say("✗ 没找到清账页面（浏览器切到清账页签后重试）")
        return 2
    wr = uia.window_rect(hwnd)
    say("窗口：%s" % uia.window_title(hwnd)[:56])
    say("将往 %s 的「%s」填 %d 个值：%s"
        % (side_name, label, len(values),
           ", ".join(values[:4]) + ("…" if len(values) > 4 else "")))

    if not wininput.force_foreground(hwnd):
        say("✗ 浏览器唤不到前台（批量粘贴要用真实鼠标点击）；点一下浏览器再试")
        return 2
    time.sleep(0.4)

    el, note, err = targets.auto_locate(win_el, wr, label, args.side)
    if el is None:
        say("✗ 定位「%s」失败：%s" % (label, err))
        return 2
    say("✅ 定位：%s" % note)

    if el.is_offscreen:
        say("… 筛选区被折叠，先点「更多」展开")
        log = []
        session._expand_panel(win_el, hwnd, wr, el, log, label, label=label,
                              pick=args.side)
        for step in log:
            say("   %s %s" % ("✅" if step.ok else "✗", step.text))
        el, _n, _e = targets.auto_locate(win_el, wr, label, args.side)
        if el is None:
            say("✗ 展开后仍定位不到")
            return 2

    log = []
    session._clear_via_x(hwnd, el, log, label)
    ok = session._fill_via_bulk_dialog(win_el, hwnd, wr, el, "\n".join(values), log, label)
    for step in log:
        say("   %s %s" % ("✅" if step.ok else "✗", step.text))
    if not ok:
        say("✗ 填值没走通，后面不做了")
        return 1

    qel = session._find_btn(win_el, wr, QUERY_BUTTON, timeout=5.0)
    if qel is None:
        say("✗ 找不到「查询」按钮")
        return 1
    session._click_el(hwnd, qel, settle=1.0)
    time.sleep(2.0)
    say("✅ 已点「查询」")

    # 「共 N 条」是**最可靠**的条数来源：结果表只渲染当前页，数行会少数
    say("")
    pager = [(r, grid.norm(e.name)) for r, e in targets.page_elements(win_el, uia.CT_TEXT, wr)
             if "共" in (e.name or "") and "条" in (e.name or "")]
    if pager:
        for r, name in pager:
            say("分页条：x=%-6s %s  （左小右大：左边那条=企业账，右边那条=银行账）"
                % (round(r[0]), name))
    else:
        say("分页条：没读到「共 N 条」文字")

    cells = session._page_cells(win_el, wr)
    heads = session._status_heads(cells)
    for side in ("left", "right"):
        rows = session._table_rows(cells, side, heads)
        name = "企业账" if side == "left" else "银行账"
        say("")
        say("%s：当前页渲染出 %d 行" % (name, len(rows)))
        for i, row in enumerate(rows[:5], start=1):
            money = next((c.money() for c in row if c.money() is not None), None)
            tags = [grid.norm(c.name) for c in row
                    if grid.norm(c.name) and c.money() is None]
            say("   第 %d 行：%s  ｜ 金额 %s"
                % (i, " / ".join(tags[:4])[:70], grid.fmt(money)))

    say("")
    say("⚠️ 这只是「查询」的结果：没有勾选、没有点清账。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
