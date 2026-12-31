# -*- coding: utf-8 -*-
"""收款模式引擎回归测试：规模、收款对象提取、配对不变量、同额多解、分批、确定性。

用法：
    D:/python.exe tests/test_receipt.py

需要真实源文件（默认工作区根目录的「清账管理全部导出收款.xlsx」，
可用环境变量 `QZ_RECEIPT_XLSX` 指定）。文件缺失时整组跳过并提示，不算失败。
"""
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

WORKSPACE = os.path.dirname(ROOT)
SOURCE = os.environ.get(
    "QZ_RECEIPT_XLSX", os.path.join(WORKSPACE, "清账管理全部导出收款.xlsx"))

import models          # noqa: E402
import receipt_engine as rx  # noqa: E402

FAILURES = []
_GROUP = [""]
_result = None


def group(name):
    _GROUP[0] = name
    print("\n" + name)


def check(name, cond, detail=""):
    tag = "  [OK] " if cond else "  [!!] "
    line = f"{tag}{name}"
    if detail and not cond:
        line += f"  → {detail}"
    print(line)
    if not cond:
        FAILURES.append(f"{_GROUP[0]} / {name}: {detail}")


def result():
    global _result
    if _result is None:
        _result = rx.analyze_receipt(SOURCE)
    return _result


def eq_amount(a, b):
    if a is None:
        return False
    from decimal import Decimal
    return abs(Decimal(a) - Decimal(str(b))) <= models.TOL


# --------------------------------------------------------------------------- #

def test_scale():
    group("A. 规模与分类（真实数据事实）")
    r = result()
    s = r.stats
    check("SA 共 71 条", s["sa_total"] == 71, str(s["sa_total"]))
    check("ZR 共 58 条", s["zr_total"] == 58, str(s["zr_total"]))
    check("SA 正额 45 条（收款）", s["sa_pos"] == 45, str(s["sa_pos"]))
    check("SA 负额 26 条（付款，不参与收款配对）", s["sa_neg"] == 26, str(s["sa_neg"]))
    check("ZR 负额 50 条", s["zr_neg"] == 50, str(s["zr_neg"]))
    check("ZR 正额 8 条", s["zr_pos"] == 8, str(s["zr_pos"]))
    check("配对 45 对（SA 正额全部配上）", s["pairs"] == 45, str(s["pairs"]))
    check("未匹配 SA = 0", s["unmatched_sa"] == 0, str(s["unmatched_sa"]))
    check("未匹配 ZR = 5（非收款业务）", s["unmatched_zr"] == 5, str(s["unmatched_zr"]))


def test_payee():
    group("B. 收款对象名提取")
    cases = [
        ("收中国电信股份有限公司广东分公司款项", "中国电信股份有限公司广东分公司"),
        ("收中国电信股份有限公司广东分公司未确认款项", "中国电信股份有限公司广东分公司"),
        ("收广州市大全机电设备有限公司款项", "广州市大全机电设备有限公司"),
        ("收中国电信股份有限公司广西分公司款项", "中国电信股份有限公司广西分公司"),
        ("付黄胜泉过路费", ""),
        ("", ""),
    ]
    for text, want in cases:
        got = rx.extract_payee(text)
        check("「%s」→「%s」" % (text[:18] or "(空)", want), got == want, "得到「%s」" % got)

    r = result()
    ok = sum(1 for p in r.pairs if p.payee)
    check("45 对里 45 对都提得出收款对象", ok == len(r.pairs), "%d/%d" % (ok, len(r.pairs)))
    names = sorted({p.payee for p in r.pairs})
    check("收款对象共 2 种（广东电信 43 + 广西电信 1 + 广州大全 1 → 3 种）",
          len(names) == 3, str(names))


def test_pair_invariants():
    group("C. 配对不变量（核心）")
    r = result()
    bad_amt, bad_sign, bad_text = [], [], []
    for p in r.pairs:
        if not eq_amount(p.sa.abs_amount, p.zr.abs_amount):
            bad_amt.append(p.index)
        if not (p.sa.amount > 0 and p.zr.amount < 0):
            bad_sign.append(p.index)
        if p.payee and p.payee not in p.zr_text:
            bad_text.append(p.index)
    check("每对 |SA金额| == |ZR金额|", not bad_amt, str(bad_amt[:5]))
    check("每对 SA 为正、ZR 为负", not bad_sign, str(bad_sign[:5]))
    check("每对 ZR 文本都含该对的收款对象名", not bad_text, str(bad_text[:5]))

    check("序号 1..N 连续",
          [p.index for p in r.pairs] == list(range(1, len(r.pairs) + 1)))
    sa_rows = [p.sa.excel_row for p in r.pairs]
    zr_rows = [p.zr.excel_row for p in r.pairs]
    check("SA 行不重复使用", len(sa_rows) == len(set(sa_rows)))
    check("ZR 行不重复使用", len(zr_rows) == len(set(zr_rows)))
    check("顺序与 SA 行号升序一致", sa_rows == sorted(sa_rows))
    check("只有 SA 正额进配对", all(p.sa.amount > 0 for p in r.pairs))


def test_multi():
    group("D. 同额多解：按出现顺序两两配对")
    r = result()
    multi = [p for p in r.pairs if p.is_multi]
    check("多解 3 对", len(multi) == 3, str(len(multi)))
    check("都是 2725.00", all(eq_amount(p.amount, "2725.00") for p in multi),
          str([str(p.amount) for p in multi]))
    check("每对都带提醒文案", all("按出现顺序" in p.note for p in multi),
          str([p.note[:16] for p in multi]))
    check("SA 序号连续、ZR 序号连续（顺序配对）",
          [p.sa.excel_row for p in multi] == sorted(p.sa.excel_row for p in multi)
          and [p.zr.excel_row for p in multi] == sorted(p.zr.excel_row for p in multi),
          "%s / %s" % ([p.sa.voucher_no for p in multi], [p.zr.voucher_no for p in multi]))
    check("三对的 ZR 互不相同", len({p.zr.excel_row for p in multi}) == 3)


def test_unmatched():
    group("E. 未匹配清单")
    r = result()
    zr_rows = {p.zr.excel_row for p in r.pairs}
    rest = [u for u in r.unmatched_zr]
    check("未匹配 ZR 全部是负数", all(u.voucher.amount < 0 for u in rest))
    check("未匹配 ZR 与配对表无重叠",
          not (zr_rows & {u.voucher.excel_row for u in rest}))
    check("原因写明「不属于收款业务」",
          all("不属于收款业务" in u.reason for u in rest),
          str([u.reason[:22] for u in rest[:2]]))
    check("配对数 + 未匹配 ZR = ZR 负额总数",
          len(r.pairs) + len(rest) == r.stats["zr_neg"],
          "%d + %d vs %d" % (len(r.pairs), len(rest), r.stats["zr_neg"]))
    check("SA 负数不出现在配对表里",
          all(p.sa.amount > 0 for p in r.pairs))


def test_texts():
    group("F. 复制文本：单行化、条数对齐")
    r = result()
    sa_t, zr_t = r.sa_texts(), r.zr_texts()
    check("条数 = 配对数", len(sa_t) == len(r.pairs) == len(zr_t))
    check("SA 文本没有换行/制表符",
          all(not any(c in t for c in "\r\n\t") for t in sa_t))
    check("ZR 文本没有换行/制表符",
          all(not any(c in t for c in "\r\n\t") for t in zr_t))
    check("SA 文本与配对表一致（逐条）",
          sa_t == [p.sa_text for p in r.pairs])
    zr_long = max(len(t) for t in zr_t)
    check("ZR 文本确实很长（含流水号与账号）", zr_long > 60, "最长 %d 字符" % zr_long)


def test_batches():
    group("G. 分批（10/20/30/全部）")
    r = result()
    for size, want in ((10, 5), (20, 3), (30, 2), (None, 1)):
        bs = r.batches(size)
        check("按 %s 条分批 → %d 批" % (size, want), len(bs) == want, str(len(bs)))
        flat = [p for b in bs for p in b]
        check("  分批后序号仍连续且不丢",
              [p.index for p in flat] == list(range(1, len(r.pairs) + 1)))
        if size:
            check("  除最后一批外每批 %d 条" % size,
                  all(len(b) == size for b in bs[:-1]),
                  str([len(b) for b in bs]))
    check("最后一批余数正确（45 → 10×4 + 5）", [len(b) for b in r.batches(10)] == [10]*4 + [5],
          str([len(b) for b in r.batches(10)]))
    check("空结果分批返回空列表", rx.ReceiptResult().batches(10) == [])

    # 起始序号（2026-10-12 加）：已经清掉的对不必重跑
    bs = r.batches(10, 11)
    check("从第 11 对起 → 4 批（35 对）", len(bs) == 4, str(len(bs)))
    check("  第一批就是第 11-20 对",
          [p.index for p in bs[0]] == list(range(11, 21)), str([p.index for p in bs[0]]))
    check("  末批到第 45 对为止", bs[-1][-1].index == len(r.pairs),
          str(bs[-1][-1].index))
    check("起始序号越界（>45）→ 空列表", r.batches(10, 46) == [])
    check("起始序号为 1 与不传等价",
          [p.index for b in r.batches(10, 1) for p in b]
          == [p.index for b in r.batches(10) for p in b])
    check("起始序号 0/None 按 1 处理（不返回空）",
          len(r.batches(10, 0)) == len(r.batches(10)) and len(r.batches(10, None)) > 0)


def test_deterministic():
    group("H. 确定性")
    a = rx.analyze_receipt(SOURCE)
    b = rx.analyze_receipt(SOURCE)
    check("两次运行指纹一致", a.fingerprint() == b.fingerprint(),
          "%s / %s" % (a.fingerprint(), b.fingerprint()))
    ka = [(p.index, p.sa.excel_row, p.zr.excel_row) for p in a.pairs]
    kb = [(p.index, p.sa.excel_row, p.zr.excel_row) for p in b.pairs]
    check("两次运行配对序列完全一致", ka == kb)


def test_no_gui():
    group("I. 引擎不依赖 GUI")
    src = open(os.path.join(ROOT, "src", "receipt_engine.py"), encoding="utf-8").read()
    import ast
    tree = ast.parse(src)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.level == 0:
                imported.add(node.module.split(".")[0])
    check("import 表里没有 PySide6 / PyQt",
          not ({"PySide6", "PyQt5", "PyQt6"} & imported), str(sorted(imported)))
    check("import 里没有 webauto（引擎与网页层解耦）",
          "webauto" not in imported, str(sorted(imported)))


def main():
    if not os.path.isfile(SOURCE):
        print("跳过：未找到源文件 %s（可用环境变量 QZ_RECEIPT_XLSX 指定）" % SOURCE)
        return 0
    print("源文件：%s" % os.path.basename(SOURCE))
    test_scale()
    test_payee()
    test_pair_invariants()
    test_multi()
    test_unmatched()
    test_texts()
    test_batches()
    test_deterministic()
    test_no_gui()

    print("\n" + "=" * 60)
    if FAILURES:
        print("失败 %d 项：" % len(FAILURES))
        for f in FAILURES:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
