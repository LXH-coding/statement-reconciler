# -*- coding: utf-8 -*-
"""SA 凭证号唯一性过滤回归（2026-12-01 用户最终拍板：**剔除版**）。

用法：
    D:/python.exe tests/test_dup_sa.py

口径演进（用户三轮拍板，当前 = 剔除版）：
> 2026-12-01 第一版：SA 凭证号在表内重复 → 整对剔除。
> 2026-12-01 精细版：覆盖全包含的重复保留（经量化多救 332 对）。
> 2026-12-01 **最终：回到剔除版** —— 绝对准确优先，宁少配、绝不平不了。
> 用户原话要点：「不做精细，只做剔除保持绝对准确性」。

本文件验证：六个引擎里重复编号的 SA 都不参与配对、进未匹配写明原因。
"""
import os
import sys
from decimal import Decimal as D

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from models import Voucher                    # noqa: E402
import engine as eng                          # noqa: E402
import receipt_engine as rx                   # noqa: E402
import receipt_m2o_engine as m2o              # noqa: E402
import pooling_engine as po                   # noqa: E402
import balance_engine as ba                   # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    print(("  [OK] " if cond else "  [!!] ") + name
          + (f"  → {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(name)


def sa(row, no, amt, text="收甲公司款项"):
    return Voucher(excel_row=row, kind="SA", voucher_no=no, vtype="SA",
                   date="2026-12-01", amount=D(amt), text=text)


def zr(row, no, amt, text=None):
    # 默认给**每条不同的文本**（剔除版下 ZR 重复也会被剔，别让 ZR 干扰本组断言）
    if text is None:
        text = "流水_%d_甲公司" % row
    return Voucher(excel_row=row, kind="ZR", voucher_no=no, vtype="ZR",
                   date="2026-12-01", amount=D(amt), text=text)


def is_dup_reason(u):
    return "凭证编号" in u.reason and "次" in u.reason


def main():
    print("A. 公共过滤层（engine.py）")
    sas = [sa(2, "A1", "100.00"), sa(3, "A2", "200.00"), sa(4, "A1", "300.00"),
           sa(5, "", "400.00")]
    dups = eng.dup_sa_numbers(sas)
    check("dup_sa_numbers：A1 出现 2 次", dups.get("A1") == 2, str(dict(dups)))
    check("空编号不参与计数", dups.get("") is None, str(dict(dups)))
    uniq, dup, _d = eng.split_dup_sa(sas)
    check("split_dup_sa：唯一 2 条 / 重复 2 条",
          len(uniq) == 2 and len(dup) == 2, "%d / %d" % (len(uniq), len(dup)))
    check("重复的那两条是行 2 和行 4",
          sorted(v.excel_row for v in dup) == [2, 4],
          str([v.excel_row for v in dup]))
    reason = eng.dup_sa_reason(sas[0], dups)
    check("原因写明编号与出现次数",
          "A1" in reason and "2 次" in reason, reason)

    # -------------------------------------------------------------- 收款一对一
    print("\nB. 收款一对一：重复编号 → 不配，进未匹配写原因")
    rb = rx.build_receipt_result(
        [sa(2, "A1", "100.00"), sa(3, "A1", "100.00"), sa(4, "A2", "100.00")],
        [zr(5, "Z1", "-100.00"), zr(6, "Z2", "-100.00")])
    check("只配 1 对（A2 ↔ Z1）", len(rb.pairs) == 1
          and rb.pairs[0].sa.voucher_no == "A2", str(len(rb.pairs)))
    check("重复编号的两条 SA 都在未匹配里",
          len(rb.unmatched_sa) == 2
          and all(is_dup_reason(u) for u in rb.unmatched_sa),
          str([u.reason for u in rb.unmatched_sa]))
    check("它们没被拿去和 ZR 凑对（剩下的 Z2 在未匹配）",
          len(rb.unmatched_zr) == 1
          and rb.unmatched_zr[0].voucher.voucher_no == "Z2",
          str([u.voucher.voucher_no for u in rb.unmatched_zr]))
    check("统计 dup_sa_skipped = 2", rb.stats.get("dup_sa_skipped") == 2,
          str(rb.stats.get("dup_sa_skipped")))

    print("\nB2. 同额多解提示不再包含重复编号的 SA")
    rb2 = rx.build_receipt_result(
        [sa(2, "A1", "100.00"), sa(3, "A1", "100.00")],
        [zr(4, "Z1", "-100.00"), zr(5, "Z2", "-100.00")])
    check("0 对（全部重复）", not rb2.pairs, str(len(rb2.pairs)))
    check("两条 SA 都写重复原因", len(rb2.unmatched_sa) == 2
          and all(is_dup_reason(u) for u in rb2.unmatched_sa),
          str([u.reason for u in rb2.unmatched_sa]))

    # -------------------------------------------------------------- 收款多对一
    print("\nC. 收款多对一：重复编号的 SA 不进候选池")
    COMPANY = "甲公司"
    rc = m2o.build_m2o_result(
        [sa(2, "A1", "100.00", "收%s款项" % COMPANY),
         sa(3, "A1", "200.00", "收%s款项" % COMPANY),
         sa(4, "B1", "300.00", "收%s款项" % COMPANY),
         sa(5, "B2", "300.00", "收%s款项" % COMPANY)],
        [zr(6, "Z1", "-600.00"), zr(7, "Z2", "-300.00")])
    check("配 1 对：B1+B2 合计 600（重复编号的 A1 两条不参与）",
          len(rc.pairs) == 1
          and [v.voucher_no for v in rc.pairs[0].sa_vouchers] == ["B1", "B2"],
          str([(p.zr.voucher_no, [v.voucher_no for v in p.sa_vouchers])
               for p in rc.pairs]))
    check("A1 的两条进未匹配且写重复原因",
          len(rc.unmatched_sa) == 2
          and all(is_dup_reason(u) for u in rc.unmatched_sa),
          str([u.reason for u in rc.unmatched_sa]))
    check("Z2（300）没有拿重复的 A1 去凑（同额一对一也不配）",
          len(rc.unmatched_zr) == 1
          and rc.unmatched_zr[0].voucher.voucher_no == "Z2",
          str([u.voucher.voucher_no for u in rc.unmatched_zr]))
    check("统计 dup_sa_skipped = 2", rc.stats.get("dup_sa_skipped") == 2,
          str(rc.stats.get("dup_sa_skipped")))

    # -------------------------------------------------------------- 资金归集
    print("\nD. 资金归集：重复编号 → 不配")
    text_sa = "中信银行资金归集"
    rd = po.build_pooling_result(
        [sa(2, "A1", "-500.00", text_sa), sa(3, "A1", "-500.00", text_sa),
         sa(4, "A2", "-500.00", text_sa)],
        [zr(5, "Z1", "500.00", "1000000143830_归集NO:GZ0002_甲"),
         zr(6, "Z2", "500.00", "1000000143830_归集NO:GZ0003_甲")])
    check("只配 1 对（A2）", len(rd.pairs) == 1
          and rd.pairs[0].sa.voucher_no == "A2", str(len(rd.pairs)))
    check("重复的两条进未匹配写原因",
          len(rd.unmatched_sa) == 2
          and all(is_dup_reason(u) for u in rd.unmatched_sa),
          str([u.reason for u in rd.unmatched_sa]))
    check("剩下的 Z2 未匹配（没被重复编号凑掉）",
          len(rd.unmatched_zr) == 1
          and rd.unmatched_zr[0].voucher.voucher_no == "Z2",
          str([u.voucher.voucher_no for u in rd.unmatched_zr]))
    check("统计 dup_sa_skipped = 2", rd.stats.get("dup_sa_skipped") == 2,
          str(rd.stats.get("dup_sa_skipped")))

    # -------------------------------------------------------------- 金额配平
    print("\nE. 金额配平：重复编号不进任何候选池（收款类 / 配平类）")
    re_ = ba.build_balance_result(
        [sa(2, "A1", "100.00", "收甲公司款项"),
         sa(3, "A1", "100.00", "收甲公司款项"),
         sa(4, "A2", "100.00", "收甲公司款项"),
         sa(5, "M1", "-1000.00", "退保证金2026-D-F-A1第八分公司"),
         sa(6, "M1", "-0.50", "退保证金2026-D-F-A1第八分公司利息"),
         sa(7, "M2P", "-1000.00", "退保证金2026-D-F-A2第八分公司"),
         sa(8, "M2I", "-0.50", "退保证金2026-D-F-A2第八分公司利息")],
        [zr(9, "Z1", "-100.00", "流水_甲公司"),
         zr(10, "Z2", "1000.50", "结息0.5元_第八分公司")])
    got = {(p.kind, tuple(v.voucher_no for v in p.sa_vouchers)) for p in re_.pairs}
    check("收款只配 A2（A1 两条重复不配）",
          ("收款", ("A2",)) in got, str(got))
    margin_pairs = [p for p in re_.pairs if p.kind == "保证金"]
    check("保证金只配 M2P+M2I（M1 两条重复不配）",
          len(margin_pairs) == 1
          and tuple(v.voucher_no for v in margin_pairs[0].sa_vouchers)
          == ("M2P", "M2I"),
          str([(tuple(v.voucher_no for v in p.sa_vouchers)) for p in margin_pairs]))
    check("A1 与 M1 的重复条目都在未匹配里写原因",
          all(any(u.voucher.voucher_no == no and is_dup_reason(u)
                  for u in re_.unmatched_sa) for no in ("A1", "M1")),
          str([(u.voucher.voucher_no, u.reason[:30]) for u in re_.unmatched_sa]))
    check("统计 dup_sa_skipped = 4（A1×2 + M1×2）",
          re_.stats.get("dup_sa_skipped") == 4,
          str(re_.stats.get("dup_sa_skipped")))
    check("自检 mixed_receipt / bad_two_sa 仍为 0",
          re_.stats["mixed_receipt"] == 0 and re_.stats["bad_two_sa"] == 0,
          "%s / %s" % (re_.stats["mixed_receipt"], re_.stats["bad_two_sa"]))

    # -------------------------------------------------------------- 税金
    print("\nF. 税金：重复编号的 SA 直接进未匹配")
    import tax_engine as tx

    def fake_tax_lines(path):
        line = tx.TaxLine(excel_row=2, voucher_no="100023712", line_no="1",
                          debit_credit="借", amount=D("500.00"),
                          signed_amount=D("500.00"),
                          summary="预缴税金123456789012345678",
                          ticket="123456789012345678", account="应交税费")
        return [line], "税金", ["凭证编号", "借贷", "行金额", "凭证行项目摘要"]

    def fake_treasury(path):
        dup_sa = [Voucher(excel_row=10, kind="SA", voucher_no="0100023712",
                          vtype="SA", date="2026-12-01", amount=D("-500.00"),
                          text="付税款"),
                  Voucher(excel_row=11, kind="SA", voucher_no="0100023712",
                          vtype="SA", date="2026-12-01", amount=D("-500.00"),
                          text="付税款")]
        zrs = [Voucher(excel_row=20, kind="ZR", voucher_no="4810000301",
                       vtype="ZR", date="2026-12-01", amount=D("-500.00"),
                       text="TIPS扣国地税，税单号为123456789012345678_账号")]
        return dup_sa, zrs, "司库", ["凭证编号", "凭证类型", "金额", "文本"]

    orig_tax, orig_tre, orig_mtime = (tx._read_tax_lines, tx._read_treasury,
                                      tx.os.path.getmtime)
    tx._read_tax_lines, tx._read_treasury = fake_tax_lines, fake_treasury
    tx.os.path.getmtime = lambda p: 0.0        # 文件并不存在，mtime 假装 0
    try:
        rt = tx.analyze_tax("税金.xlsx", "司库.xlsx")
    finally:
        tx._read_tax_lines, tx._read_treasury = orig_tax, orig_tre
        tx.os.path.getmtime = orig_mtime
    check("重复编号的 SA（0100023712 ×2）进未匹配写原因",
          len(rt.unmatched_sa) == 2
          and all(is_dup_reason(u) for u in rt.unmatched_sa),
          str([u.reason for u in rt.unmatched_sa]))
    check("重复的 SA 没被配上（pairs 为空）", not rt.pairs,
          str([p.sa.voucher_no for p in rt.pairs]))
    check("统计 dup_sa_skipped = 2", rt.stats.get("dup_sa_skipped") == 2,
          str(rt.stats.get("dup_sa_skipped")))

    # -------------------------------------------------------------- 公诚引擎
    print("\nG. 公诚引擎（build_result）：重复编号 → 不归组、不配")
    # 两条本金同编号 "A1"（重复）+ 唯一编号的收款条 A2
    rg = eng.build_result(
        [sa(2, "A1", "-1200.00", "退保证金2026-D-F-A21954第八分公司"),
         sa(3, "A1", "-0.03", "退保证金2026-D-F-A21954第八分公司利息"),
         sa(4, "A2", "-100.00", "收某某招标保证金")],
        [zr(5, "Z1", "1200.03", "__结息0.03元_第八分公司_6202000000000000008"),
         zr(6, "Z2", "-100.00", "保证金_某某_账号")])
    used_nos = {d.voucher.voucher_no for p in rg.pairs for d in p.sa_details}
    check("重复编号 A1 的两条都没配上", "A1" not in used_nos, str(used_nos))
    dup_unmatched = [u for u in rg.unmatched_sa if is_dup_reason(u)]
    check("A1 两条进未匹配写重复原因", len(dup_unmatched) == 2,
          str([(u.voucher.voucher_no, u.reason[:40]) for u in dup_unmatched]))
    check("统计 dup_sa_skipped = 2", rg.stats.get("dup_sa_skipped") == 2,
          str(rg.stats.get("dup_sa_skipped")))

    # -------------------------------------------------------------- 确定性
    print("\nH. 确定性：重复编号过滤后指纹仍稳定")
    sas_h = [sa(2, "A1", "100.00"), sa(3, "A1", "100.00"), sa(4, "A2", "100.00")]
    zrs_h = [zr(5, "Z1", "-100.00"), zr(6, "Z2", "-100.00")]
    f1 = rx.build_receipt_result(sas_h, zrs_h).fingerprint()
    f2 = rx.build_receipt_result(sas_h, zrs_h).fingerprint()
    check("两次指纹一致", f1 == f2, "%s / %s" % (f1, f2))
    check("没有重复时结果与过滤无关",
          rx.build_receipt_result([sa(2, "A1", "100.00")],
                                  [zr(3, "Z1", "-100.00")]).stats["pairs"] == 1)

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
