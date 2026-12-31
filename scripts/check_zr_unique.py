# -*- coding: utf-8 -*-
"""ZR（银行账）唯一性自查 + 「网页会多命中几行」预演。

**为什么需要它**：网页右侧只能用「文本」筛（值集合匹配），而 ZR 文本在导出表里
**不唯一**。于是"复制了 N 条、网页查出 N+1 条"是**正常现象**，不是程序配错了 ——
但用户看到多出来的那一行会怀疑配平配错了。这个脚本在跑清账**之前**把话说清楚：

1. 各字段/组合键在 ZR 里的唯一性（一份表到底能不能靠值定位到唯一一行）；
2. 本批配对的 ZR 行数 → 网页按「文本」「文本+金额」「文本+金额+记账日期」分别会查出几条；
3. 会多命中的到底是哪几行（行号 / 日期 / 金额 / 摘要），以及多出来的金额合计；
4. 表里有没有「所有列都完全相同」的行 —— 那种行**任何值搜索都分不开**，只能靠金额合计。

用法：
    D:/python.exe scripts/check_zr_unique.py "C:/.../清账管理全部导出 (8).xlsx"
    D:/python.exe scripts/check_zr_unique.py <表> --engine receipt    # 收款模式口径
    D:/python.exe scripts/check_zr_unique.py <表> --engine balance --page all

⚠️ 只读：本脚本只读 Excel + 跑引擎，**不碰网页、不点任何东西**。
"""
from __future__ import annotations

import argparse
import collections
import os
import sys
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import openpyxl                                                    # noqa: E402
from receipt_engine import one_line                                # noqa: E402


def say(text=""):
    print(text, flush=True)


def read_rows(path):
    """读出数据行（自动跳过表格上方的标题行与表头行）。

    表头 = **含「凭证类型」的那一行** —— 导出表前面可能有一行大标题。
    """
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    rows = [r for r in ws.iter_rows(values_only=True)]
    head_i = next(i for i, r in enumerate(rows)
                  if any(str(x).strip() == "凭证类型" for x in r if x is not None))
    head = [str(x).strip() if x is not None else "" for x in rows[head_i]]
    data = [r for r in rows[head_i + 1:]
            if any(x not in (None, "") for x in r)]
    return head, data


def uniq_report(rows, idxs, head, name):
    """一个键（可多列）的唯一性：不同值 / 行数 / 重复组 / 多出行数。"""
    cnt = collections.Counter(tuple(str(r[i]) for i in idxs) for r in rows)
    dup = {k: v for k, v in cnt.items() if v > 1}
    extra = sum(v - 1 for v in dup.values())
    flag = "✅ 唯一" if not dup else ("⚠ 多出 %d 行" % extra)
    say("  %-22s 不同值 %4d / %4d 行  重复组 %3d  %s"
        % (name, len(cnt), len(rows), len(dup), flag))
    return dup


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--engine", choices=("balance", "receipt", "pooling"),
                    default="balance", help="按哪个模式的配对结果来预演（默认金额配平）")
    ap.add_argument("--page", choices=("main", "all"), default="main",
                    help="金额配平用：main=配对结果页（收款+保证金）；all=含配平类")
    ap.add_argument("--sheet-zr-type", default="ZR")
    args = ap.parse_args()

    head, data = read_rows(args.path)
    H = {h: i for i, h in enumerate(head)}
    ZR_rows = [r for r in data if str(r[H["凭证类型"]]) == args.sheet_zr_type]
    SA_rows = [r for r in data if str(r[H["凭证类型"]]) == "SA"]
    say("文件：%s" % os.path.basename(args.path))
    say("数据行 %d ＝ SA %d + ZR %d" % (len(data), len(SA_rows), len(ZR_rows)))
    say()

    # ---------------------------------------------------------------- A 唯一性
    say("=" * 72)
    say("A. 唯一性：能不能靠「字段值」定位到唯一一行")
    say("=" * 72)
    say("【ZR 银行账】")
    uniq_report(ZR_rows, [H["凭证编号"]], head, "凭证编号")
    uniq_report(ZR_rows, [H["记账日期"]], head, "记账日期")
    uniq_report(ZR_rows, [H["金额"]], head, "金额")
    uniq_report(ZR_rows, [H["文本"]], head, "文本  ← 网页右侧用的")
    if H.get("摘要") is not None:
        uniq_report(ZR_rows, [H["摘要"]], head, "摘要")
    say("  ---- 组合键 ----")
    uniq_report(ZR_rows, [H["凭证编号"], H["金额"]], head, "凭证编号 + 金额")
    uniq_report(ZR_rows, [H["文本"], H["金额"]], head, "文本 + 金额")
    uniq_report(ZR_rows, [H["文本"], H["金额"], H["记账日期"]], head,
                "文本 + 金额 + 记账日期")
    uniq_report(ZR_rows, list(range(len(head))), head, "全部 13 列")
    say()
    say("【SA 企业账】（网页左侧用的字段）")
    uniq_report(SA_rows, [H["凭证编号"]], head, "凭证编号  ← 网页左侧用的")
    uniq_report(SA_rows, [H["文本"]], head, "文本")
    say()

    # --------------------------------------------------- B 本批会多命中几行
    say("=" * 72)
    say("B. 本批配对后：网页会查出几行（%s 口径）" % args.engine)
    say("=" * 72)
    if args.engine == "balance":
        import balance_engine as bx
        res = bx.analyze_balance(args.path)
        pairs = list(res.pairs)
        if args.page == "main":
            pairs = [p for p in pairs if p.kind != bx.KIND_BALANCE]
    elif args.engine == "receipt":
        import receipt_engine as rx2
        res = rx2.analyze_receipt(args.path)
        pairs = list(res.pairs)
    else:
        import pooling_engine as px
        res = px.analyze_pooling(args.path)
        pairs = list(res.pairs)
    zr_all = res.zr                     # 引擎视角的整张表（带 amount/date/text）

    batch = [p.zr for p in pairs]
    say("配对 %d 对；这些对里的银行账行数 = %d"
        % (len(pairs), sum(len(p.zr_lines()) for p in pairs)))
    if args.engine == "balance":
        s = res.stats
        say("（模式统计：收款 %d / 保证金 %d / 配平 %d；未匹配 ZR %d）"
            % (s["receipt"], s["margin"], s["balance"], s["unmatched_zr"]))
    say()

    keys = {
        "文本": lambda z: one_line(z.text),
        "文本+金额": lambda z: (one_line(z.text), str(z.amount)),
        "文本+金额+记账日期": lambda z: (one_line(z.text), str(z.amount), str(z.date)),
    }
    rows_n = len(batch)
    hit_of = {}
    for name, key in keys.items():
        full = collections.Counter(key(z) for z in zr_all)
        need = set(key(z) for z in batch)
        hit = sum(full[k] for k in need)
        hit_of[name] = hit
        say("  网页按「%s」筛 → 命中 %d 行（本批 %d 行，多 %d）"
            % (name, hit, rows_n, hit - rows_n))
    say()
    bsum = sum((abs(z.amount) for z in batch), Decimal("0"))
    full_txt = collections.Counter(one_line(z.text) for z in zr_all)
    need_txt = set(one_line(z.text) for z in batch)
    hsum = sum((abs(z.amount) for z in zr_all if one_line(z.text) in need_txt),
               Decimal("0"))
    say("  金额合计：本批 %s ／ 按「文本」搜索命中 %s ／ 差 %s"
        % (f"{bsum:,.2f}", f"{hsum:,.2f}", f"{hsum - bsum:,.2f}"))
    say("  ↑ 这个差就是「多出来那几行的金额」—— 表尾「计算结果」当场就能看出来：")
    say("    对不上 → 程序不会点清账。**判断对错要看金额合计，不要看条数。**")
    say()

    # 明细：只列本批里**真正会多命中**的文本
    bc = collections.Counter(one_line(z.text) for z in batch)
    over = [(t, n, bc[t]) for t, n in full_txt.items()
            if t in need_txt and n > bc[t]]
    say("  会多命中的文本 %d 条：" % len(over))
    batch_rows = {b.excel_row for b in batch}
    for t, n_file, n_batch in sorted(over):
        say("    · 表里 %d 次 / 本批 %d 次 → 多 %d 行" % (n_file, n_batch, n_file - n_batch))
        say("      %s" % t)
        for z in zr_all:
            if one_line(z.text) == t:
                say("        行 %-4s 日期 %s 金额 %-12s 摘要 %-12s %s"
                    % (z.excel_row, z.date, z.amount, z.abstract,
                       "← 本批要点" if z.excel_row in batch_rows else "← 会被多勾进来"))
    if not over:
        say("    （无 —— 这批的文本在表里都是唯一出现，网页不会多命中）")
    say()

    # ------------------------------------------------ C 全列相同的行（分不开）
    say("=" * 72)
    say("C. 表里「所有列都完全相同」的 ZR 行（任何字段搜索都分不开）")
    say("=" * 72)
    allz = [tuple(str(x) for x in r) for r in ZR_rows]
    c = collections.Counter(allz)
    dup = {k: v for k, v in c.items() if v > 1}
    if not dup:
        say("  无 ✅")
    else:
        say("  %d 组、多出 %d 行 —— 它们的文本/金额/日期全一样，只能靠金额合计兜底："
            % (len(dup), sum(v - 1 for v in dup.values())))
        for k, v in sorted(dup.items(), key=lambda kv: -kv[1]):
            say("    %d 次  金额 %-12s 日期 %s  文本 %s"
                % (v, k[H["金额"]], k[H["记账日期"]], k[H["文本"]][:60]))
    say()
    say("结论：")
    best = max(hit_of, key=lambda k: hit_of[k])
    say("  · 单靠「文本」只能做到「尽量少多命中」；本表最细的口径是「%s」"
        % ("文本+金额+记账日期" if hit_of["文本+金额+记账日期"] == rows_n
           else "文本+金额"))
    say("  · 判据永远是**表尾金额合计**（多命中必然让合计对不上），不是「共 N 条」。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
