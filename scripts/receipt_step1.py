# -*- coding: utf-8 -*-
"""收款模式跑一批：填左侧「凭证编号」/ 右侧「文本」→ 查询 → 按对逐行勾选 → 金额对账
（**默认不点「清账」**）。

加 `--clear` 才会真的点清账（不可逆）—— 并且点之前必须过两道锁：
逐行勾选（按 凭证编号+金额 定位本批的行）与金额对账（网页表尾 企业账/银行账
必须等于本批合计）。任一不过就中止，不点清账。

真正干活的是 `src/webauto/session.py` 的 `fill_receipt_batch`（GUI 也用它）。

用法：
    D:/python.exe scripts/receipt_step1.py                    # 第 1 批 10 对，只跑到对账
    D:/python.exe scripts/receipt_step1.py --start 11         # 从第 11 对开始（已清过的不重跑）
    D:/python.exe scripts/receipt_step1.py --batch 20         # 换档位
    D:/python.exe scripts/receipt_step1.py --batch 0          # 全部一次
    D:/python.exe scripts/receipt_step1.py --clear            # 连清账一起点（谨慎）
    D:/python.exe scripts/receipt_step1.py --no-ask           # 不问 y/n
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from webauto import session                              # noqa: E402
import receipt_engine                                     # noqa: E402

WORKSPACE = os.path.dirname(ROOT)
DEFAULT_SOURCE = os.path.join(WORKSPACE, "清账管理全部导出收款.xlsx")
SHOT_DIR = os.path.join(ROOT, "results")


def say(text=""):
    print(text, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default=DEFAULT_SOURCE, help="收款源表路径")
    ap.add_argument("--batch", type=int, default=10,
                    help="一次填多少对（0 = 全部一次）")
    ap.add_argument("--start", type=int, default=1,
                    help="从第几对开始（1 基序号；已经清掉的对不必重跑）")
    ap.add_argument("--clear", action="store_true",
                    help="连「清账」一起点（⚠️ 不可逆，默认关）")
    ap.add_argument("--dry-run", action="store_true",
                    help="试跑：明确不点清账（与默认行为相同，写出来更醒目）")
    ap.add_argument("--no-ask", action="store_true", help="不问 y/n")
    ap.add_argument("--no-shot", action="store_true", help="不截图")
    args = ap.parse_args()

    click_clear = bool(args.clear) and not args.dry_run

    if not os.path.isfile(args.source):
        say("✗ 找不到源文件：%s" % args.source)
        return 2

    say("读表并配对 …")
    r = receipt_engine.analyze_receipt(args.source)
    say("  配对 %d 对（企业账收款 %d 条 · 银行账负数 %d 条）"
        % (len(r.pairs), r.stats["sa_pos"], r.stats["zr_neg"]))
    say("  未匹配：企业账 %d 条 · 银行账 %d 条"
        % (len(r.unmatched_sa), len(r.unmatched_zr)))
    if not r.pairs:
        say("✗ 没有配出任何一对，检查源表是不是收款导出")
        return 2

    batches = r.batches(args.batch, args.start)
    if not batches:
        say("✗ 起始序号 %d 超过总对数 %d —— 请把 --start 改小" % (args.start, len(r.pairs)))
        return 2
    first = batches[0]
    todo = sum(len(b) for b in batches)
    sa_total = sum((abs(p.sa.abs_amount) for p in first), 0)
    zr_total = sum((abs(p.zr.abs_amount) for p in first), 0)
    say("")
    say("本次：从第 %d 对起共 %d 对，分 %d 批；本批 %d 对（序号 %d-%d）"
        % (args.start, todo, len(batches), len(first), first[0].index, first[-1].index))
    say("  本批合计：企业账 %s　银行账 %s（对账时网页表尾必须等于这两个数）"
        % ("{:,}".format(sa_total), "{:,}".format(zr_total)))
    say("  左侧「凭证编号」前 3 条：")
    for p in first[:3]:
        say("    %d) %s" % (p.index, p.sa.voucher_no))
    say("  右侧「文本」前 3 条：")
    for p in first[:3]:
        say("    %d) %s…" % (p.index, p.zr_text[:70]))

    say("")
    say("=" * 70)
    say("开始（会短暂把浏览器带到最前，那几秒别动鼠标键盘）")
    say("  清账按钮：%s" % ("**会点**（--clear）" if click_clear else "不点（默认 / --dry-run）"))
    say("=" * 70)
    res = session.fill_receipt_batch(
        first, do_query=True, clear_fields=True, click_clear=click_clear,
        shot_dir=None if args.no_shot else SHOT_DIR, shot_tag="收款第1批")
    for line in res.lines():
        say(line)

    say("")
    if not res.ok:
        say("⚠️ 有步骤没走通，上面每行都写了原因；**没有点清账**。")
    say("请看一眼网页：")
    say("  ① 左侧「凭证编号」填的是本批 SA 凭证号、右侧「文本」是本批 ZR 文本？")
    say("  ② 结果表格是不是只查出本批那几行（不是几十行）？")
    say("  ③ 两侧表格里本批的行是不是都被勾上了？")
    say("  ④ 表尾「计算结果」的企业账/银行账，是不是等于上面那两个合计数？")
    if args.no_ask or not click_clear:
        return 0 if res.ok else 1
    try:
        ans = input("清账结果对吗？(y=对，其他=有问题) > ").strip().lower()
    except EOFError:
        return 0
    return 0 if ans == "y" else 1


if __name__ == "__main__":
    sys.exit(main())
