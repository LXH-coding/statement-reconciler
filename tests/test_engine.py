"""引擎回归测试：黄金样例、分类规模、资源约束不变量、确定性、与 GUI 解耦。

用法：
    D:/python.exe tests/test_engine.py

需要真实源文件（默认取工作区根目录的「清账管理全部导出.xlsx」，可用环境变量
`QZ_XLSX` 指定别的路径）。文件缺失时整组跳过并提示，不算失败。

首次跑通后会把各层配对条数与结果指纹写进 tests/golden.json。
之后每次改动都与它比对——**基线是跑出来的，不是拍脑袋写死的**：
    D:/python.exe tests/test_engine.py --update-golden   # 确认口径变化是预期的，再更新基线
"""
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

WORKSPACE = os.path.dirname(ROOT)
SOURCE = os.environ.get("QZ_XLSX", os.path.join(WORKSPACE, "清账管理全部导出.xlsx"))
GOLDEN = os.path.join(ROOT, "tests", "golden.json")

import collections  # noqa: E402

import engine  # noqa: E402
import models  # noqa: E402

_result = None


def _screen_text_counts(screen):
    """屏内「银行账文本 → 出现行数」：网页按文本搜索时，本批（本屏）覆盖到的份数。"""
    from textutil import one_line
    c = collections.Counter()
    for _n, _p, v in screen.zr_rows_with_ordinal():
        c[one_line(v.text)] += 1
    return c


def eq_amount(value, expected):
    """按金额判等，不按字符串比——`Decimal('68000.00') != '68000'` 会把对的判成错的。"""
    from decimal import Decimal
    if value is None:
        return False
    return abs(Decimal(value) - Decimal(str(expected))) <= models.TOL


def result():
    global _result
    if _result is None:
        _result = engine.analyze(SOURCE)
    return _result


FAILURES = []
_GROUP = [""]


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


def requires_source():
    if not os.path.isfile(SOURCE):
        print(f"跳过：未找到源文件 {SOURCE}（可用环境变量 QZ_XLSX 指定）")
        sys.exit(0)


# --------------------------------------------------------------------------- #
# A. 黄金样例（用户给的业务事实，硬断言）
# --------------------------------------------------------------------------- #

def test_golden_case():
    group("A. 黄金样例：编号 2026-D-F-A21954")
    r = result()
    got = sorted([p for p in r.pairs if p.code == "2026-D-F-A21954"],
                 key=lambda p: -p.zr_amount())
    check("恰好配出 2 对", len(got) == 2, f"实际 {len(got)} 对")

    by_amount = {}
    for p in got:
        by_amount[str(p.zr_amount())] = p
    check("存在 ZR 金额 68002.17 / 68001.41 两对",
          set(by_amount) == {"68002.17", "68001.41"}, f"实际 {sorted(by_amount)}")
    if set(by_amount) != {"68002.17", "68001.41"}:
        return

    p17, p41 = by_amount["68002.17"], by_amount["68001.41"]
    check("两对都是高可信",
          all(p.confidence is models.Confidence.STRICT for p in got))
    check("结息额 2.17 / 1.41 提取正确",
          str(p17.interest) == "2.17" and str(p41.interest) == "1.41",
          f"{p17.interest} / {p41.interest}")
    check("派生本金均为 68000",
          eq_amount(p17.principal, "68000") and eq_amount(p41.principal, "68000"),
          f"{p17.principal} / {p41.principal}")
    check("68002.17 那对含利息凭证 0100790450",
          "0100790450" in p17.sa_copy_text(), p17.sa_copy_text())
    check("68001.41 那对含利息凭证 0100790449",
          "0100790449" in p41.sa_copy_text(), p41.sa_copy_text())
    check("两对 SA 凭证号并集 = 4 条原始凭证（每条只用一次）",
          set(p17.sa_copy_text().split("\n")) | set(p41.sa_copy_text().split("\n"))
          == {"0100790505", "0100790498", "0100790450", "0100790449"},
          f"{p17.sa_copy_text()} | {p41.sa_copy_text()}")
    check("两对 diff 都为 0.00",
          all(p.diff() == 0 for p in got), f"{[str(p.diff()) for p in got]}")
    check("本金明细标 PRINCIPAL、利息明细标 INTEREST",
          all({d.role for d in p.sa_details}
              == {models.Role.PRINCIPAL, models.Role.INTEREST} for p in got))


# --------------------------------------------------------------------------- #
# B. 分类规模
# --------------------------------------------------------------------------- #

def test_scale():
    group("B. 分类规模")
    r = result()
    s = r.stats
    check("SA 行数 = 1087", s["sa_total"] == 1087, str(s["sa_total"]))
    check("ZR 行数 = 1221", s["zr_total"] == 1221, str(s["zr_total"]))
    check("结息类 ZR = 607", s["settle_total"] == 607, str(s["settle_total"]))
    check("保证金类 ZR = 614", s["margin_total"] == 614, str(s["margin_total"]))
    check("结息额可解析 = 587", s["settle_parsed"] == 587, str(s["settle_parsed"]))
    check("编号组数 = 160", s["codes"] == 160, str(s["codes"]))
    check("表头识别到 13 列", len(r.headers) == 13, str(len(r.headers)))
    check("工作表名 = 清账管理全部导出", r.sheet_name == "清账管理全部导出", r.sheet_name)


# --------------------------------------------------------------------------- #
# C. 快照冻结
# --------------------------------------------------------------------------- #

def test_golden_snapshot(update=False):
    group("C. 快照冻结（各层条数 + 结果指纹）")
    r = result()
    snapshot = {
        "stats": {k: r.stats[k] for k in
                  ("strict", "loose", "margin", "pairs",
                   "unmatched_sa", "unmatched_zr", "strict_multi")},
        "fingerprint": r.fingerprint(),
    }
    if update or not os.path.isfile(GOLDEN):
        with open(GOLDEN, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, ensure_ascii=False, indent=2)
        print(f"  [--] 已写入基线 {os.path.relpath(GOLDEN, ROOT)}：{snapshot['stats']}")
        return
    with open(GOLDEN, encoding="utf-8") as f:
        old = json.load(f)
    for key, want in old["stats"].items():
        got = snapshot["stats"][key]
        check(f"{key} = {want}", got == want, f"实际 {got}")
    check(f"指纹 = {old['fingerprint']}",
          snapshot["fingerprint"] == old["fingerprint"],
          f"实际 {snapshot['fingerprint']}（若口径变化是预期的，跑 --update-golden）")


# --------------------------------------------------------------------------- #
# D. 资源约束不变量
# --------------------------------------------------------------------------- #

def test_invariants():
    group("D. 资源约束不变量")
    r = result()
    sa_rows = [d.voucher.excel_row for p in r.pairs for d in p.sa_details]
    zr_rows = [v.excel_row for p in r.pairs for v in p.zr_vouchers]
    check("每条 SA 行最多被一对占用", len(sa_rows) == len(set(sa_rows)),
          f"{len(sa_rows) - len(set(sa_rows))} 条重复")
    check("每条 ZR 行最多被一对占用", len(zr_rows) == len(set(zr_rows)),
          f"{len(zr_rows) - len(set(zr_rows))} 条重复")
    check("已用 SA + 未匹配 SA = 1087",
          len(set(sa_rows)) + len(r.unmatched_sa) == len(r.sa),
          f"{len(set(sa_rows))} + {len(r.unmatched_sa)} != {len(r.sa)}")
    check("已配 ZR + 未匹配 ZR = 1221",
          len(set(zr_rows)) + len(r.unmatched_zr) == len(r.zr),
          f"{len(set(zr_rows))} + {len(r.unmatched_zr)} != {len(r.zr)}")
    check("配对序号从 1 起且连续",
          [p.index for p in r.pairs] == list(range(1, len(r.pairs) + 1)))
    strict = [p for p in r.pairs if p.confidence is models.Confidence.STRICT]
    check("高可信对：|ZR金额| − 结息额 = 本金",
          all(p.principal is not None and p.diff() == 0 for p in strict),
          f"{sum(1 for p in strict if p.diff() != 0)} 对不符")
    check("高可信对：|SA利息额| = 结息额",
          all(p.sa_interest == p.interest for p in strict),
          f"{sum(1 for p in strict if p.sa_interest != p.interest)} 对不符")
    check("高可信对每条明细角色与金额方向自洽",
          all((d.role is models.Role.INTEREST) == ("利息" in d.voucher.text)
              for p in strict for d in p.sa_details))
    check("保证金对：SA 侧为正额且文本含「保证金」",
          all(d.voucher.amount > 0 and "保证金" in d.voucher.text
              for p in r.pairs if p.confidence is models.Confidence.MARGIN
              for d in p.sa_details))
    check("未匹配项都带原因",
          all(u.reason for u in r.unmatched_sa + r.unmatched_zr))


# --------------------------------------------------------------------------- #
# E. 确定性
# --------------------------------------------------------------------------- #

def test_deterministic():
    group("E. 确定性")
    a = engine.analyze(SOURCE)
    b = engine.analyze(SOURCE)
    check("两次运行指纹一致", a.fingerprint() == b.fingerprint(),
          f"{a.fingerprint()} vs {b.fingerprint()}")
    check("两次运行配对序列完全一致",
          [(p.index, p.confidence.value, p.code, p.sa_rows, p.zr_rows) for p in a.pairs]
          == [(p.index, p.confidence.value, p.code, p.sa_rows, p.zr_rows) for p in b.pairs])


# --------------------------------------------------------------------------- #
# F. 引擎与 GUI 解耦
# --------------------------------------------------------------------------- #

def test_engine_is_gui_free():
    group("F. 引擎不依赖 GUI")
    import ast
    import importlib

    # 用 AST 看**真实的 import 语句**，不搜字符串——engine.py 的 docstring 里
    # 就写着「禁止 import PySide6」，按子串搜会把自己的注释当成违规。
    banned = set()
    for rel in ("engine.py", "models.py", "textutil.py", "excel_reader.py"):
        tree = ast.parse(open(os.path.join(ROOT, "src", rel), encoding="utf-8").read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                if name.split(".")[0] in ("PySide6", "PyQt5", "PyQt6"):
                    banned.add(f"{rel}: {name}")
    check("引擎与数据层源码没有 import PySide6/PyQt", not banned, str(sorted(banned)))

    for mod in ("PySide6", "PySide6.QtWidgets", "PySide6.QtCore"):
        sys.modules.pop(mod, None)
    importlib.reload(importlib.import_module("engine"))
    check("import engine 之后 sys.modules 里没有 PySide6", "PySide6" not in sys.modules)


# --------------------------------------------------------------------------- #
# G. 复制格式
# --------------------------------------------------------------------------- #

def test_copy_format():
    group("G. 复制格式")
    r = result()
    bad_nl, bad_fmt = [], []
    for p in r.pairs:
        text = p.sa_copy_text()
        if text != text.strip() or "  " in text or "\n\n" in text:
            bad_nl.append(p.index)
        lines = [x for x in text.split("\n") if x]
        if len(lines) != len(set(lines)):
            bad_nl.append(p.index)
        for zr_text in p.zr_copy_text().split("\n"):
            if zr_text and ("," in zr_text or "¥" in zr_text
                            or len(zr_text.split(".")[-1]) != 2):
                bad_fmt.append(p.index)
    check("SA 凭证号：无首尾空白/无重复/无空行", not bad_nl, f"异常对 {bad_nl[:5]}")
    check("ZR 金额：两位小数、无千分位、无货币符号", not bad_fmt, f"异常对 {bad_fmt[:5]}")
    sample = next(p for p in r.pairs if p.code == "2026-D-F-A21954")
    check("样例 SA 复制文本为两条换行",
          len([x for x in sample.sa_copy_text().split("\n") if x]) == 2,
          repr(sample.sa_copy_text()))


# --------------------------------------------------------------------------- #
# H. 分屏（按编号 / 按金额归并）
# --------------------------------------------------------------------------- #

def test_screens():
    group("H. 分屏：按编号归并 + 保证金按金额归并")
    r = result()
    screens = r.screens

    # ⚠️ 2026-10-16 起分屏多了一步：**银行账文本覆盖不全的对被抽到最后一屏**（需核对屏），
    #    被搬空的屏直接去掉 → 屏数/屏序都变了（181 → 178）。见 engine.split_text_risky。
    check("屏总数 = 178（原 181：抽走 46 对后搬空 3 屏、多 1 个需核对屏）",
          len(screens) == 178, str(len(screens)))
    check("编号屏 = 151（4 个编号屏被搬空）",
          sum(1 for s in screens if s.kind == "code") == 151,
          str(sum(1 for s in screens if s.kind == "code")))
    check("保证金金额屏 = 26", sum(1 for s in screens if s.kind == "amount") == 26,
          str(sum(1 for s in screens if s.kind == "amount")))
    check("需核对屏（银行账文本重复）= 1 个",
          sum(1 for s in screens if s.is_dup) == 1,
          str([s.label for s in screens if s.is_dup]))
    check("单对屏 = 50", sum(1 for s in screens if s.pair_count == 1) == 50,
          str(sum(1 for s in screens if s.pair_count == 1)))

    check("屏完整划分全部 612 对（不重不漏）",
          sum(s.pair_count for s in screens) == len(r.pairs)
          and sorted(i for s in screens for i in s.indexes) == list(range(1, len(r.pairs) + 1)))
    check("屏序号从 1 起且连续",
          [s.order for s in screens] == list(range(1, len(screens) + 1)))
    check("每个配对都能反查到所属屏",
          all(r.screen_of(p.index) is not None for p in r.pairs))

    check("编号屏内的 pair.code 全部等于屏 code",
          all(all(p.code == s.code for p in s.pairs)
              for s in screens if s.kind == "code"))
    check("金额屏内全是保证金对且金额相同",
          all(all(p.confidence is models.Confidence.MARGIN and abs(p.zr_amount()) == s.amount
                  for p in s.pairs)
              for s in screens if s.kind == "amount"))

    big_code = max((s for s in screens if s.kind == "code"), key=lambda s: s.pair_count)
    check("最大编号屏 = 2026-D-F-A23279 且 24 对",
          big_code.code == "2026-D-F-A23279" and big_code.pair_count == 24,
          f"{big_code.code} / {big_code.pair_count}")
    check("最大编号屏：SA 复制 48 行、ZR 复制 24 行",
          len(big_code.sa_copy_text().split("\n")) == 48
          and len(big_code.zr_copy_text().split("\n")) == 24,
          f"{len(big_code.sa_copy_text().split(chr(10)))} / "
          f"{len(big_code.zr_copy_text().split(chr(10)))}")
    check("最大编号屏：多解 16 对", big_code.is_multi_count == 16,
          str(big_code.is_multi_count))

    big_amount = max((s for s in screens if s.kind == "amount"), key=lambda s: s.pair_count)
    check("最大保证金金额屏 = 14000.00 且 24 对（原 27 对：3 对搬到需核对屏）",
          str(big_amount.amount) == "14000.00" and big_amount.pair_count == 24,
          f"{big_amount.amount} / {big_amount.pair_count}")

    # ---- 需核对屏（2026-10-16 加）：把"网页会多命中"的对集中到最后 ----
    dup = next(s for s in screens if s.is_dup)
    check("需核对屏排在最后（其余屏的屏序不变）",
          dup.order == len(screens), "%d / %d" % (dup.order, len(screens)))
    check("需核对屏 46 对，且按配对序号升序（确定性）",
          dup.pair_count == 46
          and [p.index for p in dup.pairs] == sorted(p.index for p in dup.pairs),
          str(dup.pair_count))
    check("  它记下了本屏规模：涉及 %d 个文本、预计多命中 %d 行"
          % (dup.dup_texts, dup.dup_extra),
          dup.dup_texts > 0 and dup.dup_extra > 0,
          "%d / %d" % (dup.dup_texts, dup.dup_extra))
    check("  屏级提示点明「自动清账会被金额对账拦下、不会点清账」",
          "不会点清账" in dup.note() and "人工核对" in dup.note(),
          dup.note().splitlines()[0][:50])
    # 核心不变量：**其余屏的文本覆盖必须完整** —— 否则自动化到那一屏就会失败
    from textutil import one_line
    full = collections.Counter(one_line(v.text) for v in r.zr)
    dirty = [s.order for s in screens if not s.is_dup
             and any(full.get(t, 0) > n for t, n in _screen_text_counts(s).items())]
    check("除需核对屏外，没有任何屏会多命中（网页查出的条数 == 屏内行数）",
          not dirty, str(dirty[:5]))
    check("屏划分仍然不重不漏（含需核对屏）",
          {p.index for s in screens for p in s.pairs} == {p.index for p in r.pairs})

    check("全库多解合计 = 144",
          sum(s.is_multi_count for s in screens) == 144,
          str(sum(s.is_multi_count for s in screens)))

    # 整组复制 = 屏内各对复制的并集（SA 去重保序；ZR 不去重——同额本来就是不同银行账行）
    def union_sa(screen):
        return "\n".join(dict.fromkeys(
            no for p in screen.pairs for no in p.sa_copy_text().split("\n") if no))

    check("整屏 SA 复制 = 各对复制的并集去重保序",
          all(s.sa_copy_text() == union_sa(s) for s in screens),
          next((s.label for s in screens if s.sa_copy_text() != union_sa(s)), ""))
    check("整屏 ZR 复制行数 = 屏内对数（不去重）",
          all(len(s.zr_copy_text().split("\n")) == s.pair_count for s in screens))
    check("整屏 ZR 凭证号无重复",
          all(len(s.zr_no_copy_text().split("\n"))
              == len(set(s.zr_no_copy_text().split("\n"))) for s in screens))

    # 屏级金额自洽
    bad = [s.label for s in screens
           if s.kind == "code"
           and all(p.confidence is models.Confidence.STRICT for p in s.pairs)
           and s.diff() != 0]
    check("纯高可信屏的差异合计为 0", not bad, str(bad[:3]))

    mixed = [s for s in screens if s.is_mixed]
    # 4 = 原来的 3 个 + 需核对屏（它跨编号组抽对，可信度天然是混的）
    check("混合可信度屏 = 4 个", len(mixed) == 4, str(len(mixed)))
    check("混合屏的 primary_confidence 是最高档（高可信）",
          all(s.primary_confidence is models.Confidence.STRICT for s in mixed))
    check("混合屏的 note 说明了两个可信度的条数",
          all("低可信·仅本金" in s.note() for s in mixed))
    check("保证金屏的 note 说明「只表示金额相同」",
          all("不代表属于同一笔业务" in s.note()
              for s in screens if s.kind == "amount"))


def test_screens_deterministic():
    group("H2. 分屏的确定性")
    a = engine.analyze(SOURCE)
    b = engine.analyze(SOURCE)
    key = lambda r: [(s.order, s.key, s.kind, s.pair_count, s.indexes) for s in r.screens]
    check("两次运行屏结构完全一致", key(a) == key(b))

    # 配对排序是 高可信 → 低可信 → 保证金，屏序按首现顺序，所以编号屏一定全部排在金额屏前面
    code_orders = [s.order for s in a.screens if s.kind == "code"]
    amount_orders = [s.order for s in a.screens if s.kind == "amount"]
    check("编号屏全部排在保证金金额屏之前",
          bool(code_orders) and bool(amount_orders) and max(code_orders) < min(amount_orders),
          f"编号屏最大 order={max(code_orders)}，金额屏最小 order={min(amount_orders)}")


# --------------------------------------------------------------------------- #

def main():
    update = "--update-golden" in sys.argv
    requires_source()
    test_golden_case()
    test_scale()
    test_golden_snapshot(update=update)
    test_invariants()
    test_deterministic()
    test_engine_is_gui_free()
    test_copy_format()
    test_screens()
    test_screens_deterministic()

    print("\n" + "=" * 60)
    if FAILURES:
        print(f"失败 {len(FAILURES)} 项：")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
