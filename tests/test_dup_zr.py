# -*- coding: utf-8 -*-
"""ZR 文本唯一性过滤回归（2026-12-01 用户最终拍板：**剔除版**）。

用法：
    D:/python.exe tests/test_dup_zr.py

口径演进（用户三轮拍板，当前 = 剔除版）：
> 2026-12-01 第一版：ZR 文本在表内重复 → 整对剔除。
> 2026-12-01 精细版：覆盖全包含的重复保留。
> 2026-12-01 **最终：回到剔除版** —— 绝对准确优先，宁少配、绝不平不了。

本文件验证：六个引擎里重复文本的 ZR 都不参与配对、进未匹配写明原因；
以及（剔除版下）分批恢复为简单切块。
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
os.environ.setdefault("QZ_SETTINGS_DIR", os.path.join(ROOT, "tests", "_settings_test"))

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


def zr(row, no, amt, text):
    return Voucher(excel_row=row, kind="ZR", voucher_no=no, vtype="ZR",
                   date="2026-12-01", amount=D(amt), text=text)


def is_dup_zr_reason(u):
    return "文本在本表出现了" in u.reason


def main():
    print("A. 公共过滤层（engine.py）")
    zrs = [zr(2, "Z1", "-100.00", "流水A"), zr(3, "Z2", "-200.00", "流水B"),
           zr(4, "Z3", "-300.00", "流水A")]
    dups = eng.dup_zr_texts(zrs)
    check("dup_zr_texts：流水A 出现 2 次", dups.get("流水A") == 2, str(dict(dups)))
    check("空文本不参与计数", dups.get("") is None, str(dict(dups)))
    uniq, dup, _d = eng.split_dup_zr(zrs)
    check("split_dup_zr：唯一 1 条 / 重复 2 条",
          len(uniq) == 1 and len(dup) == 2, "%d / %d" % (len(uniq), len(dup)))
    reason = eng.dup_zr_reason(zrs[0], dups)
    check("dup_zr_reason 写明次数与文本片段",
          "2 次" in reason and "流水A" in reason, reason)

    # -------------------------------------------------------------- 收款一对一
    print("\nB. 收款一对一：重复文本 ZR → 整对剔除")
    rb = rx.build_receipt_result(
        [sa(2, "A1", "100.00"), sa(3, "A2", "200.00")],
        [zr(3, "Z1", "-100.00", "结息1元_甲公司_6202000000000000008"),
         zr(4, "Z2", "-100.00", "结息1元_甲公司_6202000000000000008"),
         zr(5, "Z3", "-200.00", "结息2元_甲公司_6202000000000000008")])
    check("只配 1 对（A2 ↔ Z3；Z1/Z2 同文本不配）",
          len(rb.pairs) == 1 and rb.pairs[0].zr.voucher_no == "Z3",
          str([(p.sa.voucher_no, p.zr.voucher_no) for p in rb.pairs]))
    check("Z1/Z2 在未匹配里写重复文本原因",
          len(rb.unmatched_zr) == 2
          and all(is_dup_zr_reason(u) for u in rb.unmatched_zr),
          str([u.reason[:30] for u in rb.unmatched_zr]))
    check("SA 侧 A1 因此配不上进未匹配（同额 ZR 都被剔了）",
          any(u.voucher.voucher_no == "A1" for u in rb.unmatched_sa),
          str([u.voucher.voucher_no for u in rb.unmatched_sa]))
    check("统计 dup_zr_skipped = 2", rb.stats.get("dup_zr_skipped") == 2,
          str(rb.stats.get("dup_zr_skipped")))

    print("\nB2. 旧口径的「同额多解」其实是文本重复 → 直接不配")
    rb2 = rx.build_receipt_result(
        [sa(2, "A1", "100.00")],
        [zr(3, "Z1", "-100.00", "同文"), zr(4, "Z2", "-100.00", "同文")])
    check("0 对（文本重复整对剔除）", not rb2.pairs, str(len(rb2.pairs)))
    check("两条 ZR 都进未匹配写重复原因",
          len(rb2.unmatched_zr) == 2
          and all(is_dup_zr_reason(u) for u in rb2.unmatched_zr),
          str([u.reason[:30] for u in rb2.unmatched_zr]))

    # -------------------------------------------------------------- 收款多对一
    print("\nC. 收款多对一：重复文本的 ZR 不当目标")
    rc = m2o.build_m2o_result(
        [sa(2, "A1", "100.00", "收甲公司款项"), sa(3, "A2", "200.00", "收甲公司款项"),
         sa(4, "B1", "300.00", "收甲公司款项"), sa(5, "B2", "300.00", "收甲公司款项")],
        [zr(6, "Z1", "-600.00", "同文_甲公司"), zr(7, "Z2", "-600.00", "同文_甲公司"),
         zr(8, "Z3", "-300.00", "独文_甲公司")])
    check("同文本的 Z1/Z2（600）都不配（剔除；Z3 与 A1+A2 是合法多对一）",
          not any(p.zr.voucher_no in ("Z1", "Z2") for p in rc.pairs),
          str([(p.zr.voucher_no, [v.voucher_no for v in p.sa_vouchers])
               for p in rc.pairs]))
    check("Z1/Z2 进未匹配写重复原因",
          sum(1 for u in rc.unmatched_zr if is_dup_zr_reason(u)) == 2,
          str([u.voucher.voucher_no for u in rc.unmatched_zr]))
    check("统计 dup_zr_skipped = 2", rc.stats.get("dup_zr_skipped") == 2,
          str(rc.stats.get("dup_zr_skipped")))

    # -------------------------------------------------------------- 资金归集
    print("\nD. 资金归集：重复文本 ZR → 不配")
    text_sa = "中信银行资金归集"
    rd = po.build_pooling_result(
        [sa(2, "A1", "-500.00", text_sa), sa(3, "A2", "-500.00", text_sa)],
        [zr(4, "Z1", "500.00", "1000_归集NO:GZ0002_甲"),
         zr(5, "Z2", "500.00", "1000_归集NO:GZ0002_甲"),
         zr(6, "Z3", "500.00", "1000_归集NO:GZ0009_甲")])
    check("只配 1 对（A? ↔ Z3）",
          len(rd.pairs) == 1 and rd.pairs[0].zr.voucher_no == "Z3",
          str([(p.sa.voucher_no, p.zr.voucher_no) for p in rd.pairs]))
    check("Z1/Z2 进未匹配写重复原因",
          len(rd.unmatched_zr) == 2
          and all(is_dup_zr_reason(u) for u in rd.unmatched_zr),
          str([u.reason[:30] for u in rd.unmatched_zr]))
    check("统计 dup_zr_skipped = 2", rd.stats.get("dup_zr_skipped") == 2,
          str(rd.stats.get("dup_zr_skipped")))

    # -------------------------------------------------------------- 金额配平
    print("\nE. 金额配平：重复文本 ZR 不进任何层（收款 / 保证金 / 兜底）")
    re_ = ba.build_balance_result(
        [sa(2, "A1", "100.00", "收甲公司款项"),
         sa(3, "M1P", "-1000.00", "退保证金2026-D-F-A1第八分公司"),
         sa(4, "M1I", "-0.50", "退保证金2026-D-F-A1第八分公司利息")],
        [zr(5, "Z1", "-100.00", "收款文_甲公司"),
         zr(6, "Z2", "-100.00", "收款文_甲公司"),
         zr(7, "Z3", "1000.50", "结息0.5元_第八分公司"),
         zr(8, "Z4", "1000.50", "结息0.5元_第八分公司")])
    check("0 对（同额的两个收款文本重复、两个结息文本也重复，全剔）",
          not re_.pairs, str([(p.kind, p.zr.voucher_no) for p in re_.pairs]))
    check("四条 ZR 都在未匹配写重复原因",
          len(re_.unmatched_zr) == 4
          and all(is_dup_zr_reason(u) for u in re_.unmatched_zr),
          str([u.voucher.voucher_no for u in re_.unmatched_zr]))
    check("统计 dup_zr_skipped = 4", re_.stats.get("dup_zr_skipped") == 4,
          str(re_.stats.get("dup_zr_skipped")))

    print("\nE2. 唯一文本 + 两条组合照常配（本金 + 利息不受影响）")
    re2 = ba.build_balance_result(
        [sa(2, "M1P", "-1000.00", "退保证金2026-D-F-A1第八分公司"),
         sa(3, "M1I", "-0.50", "退保证金2026-D-F-A1第八分公司利息")],
        [zr(4, "Z1", "1000.50", "结息0.5元_第八分公司_唯一")])
    check("配 1 对（保证金 本金+利息）",
          len(re2.pairs) == 1 and len(re2.pairs[0].sa_vouchers) == 2,
          str(len(re2.pairs)))
    check("自检 mixed_receipt / bad_two_sa 仍为 0",
          re2.stats["mixed_receipt"] == 0 and re2.stats["bad_two_sa"] == 0,
          "%s / %s" % (re2.stats["mixed_receipt"], re2.stats["bad_two_sa"]))

    # -------------------------------------------------------------- 公诚引擎
    print("\nF. 公诚引擎：重复文本 ZR 三个桶都不进、直接进未匹配")
    rg = eng.build_result(
        [sa(2, "A1", "-1200.00", "退保证金2026-D-F-A21954第八分公司"),
         sa(3, "A1I", "-0.03", "退保证金2026-D-F-A21954第八分公司利息")],
        [zr(4, "Z1", "1200.03", "__结息0.03元_第八分公司_6202000000000000008"),
         zr(5, "Z2", "1200.03", "__结息0.03元_第八分公司_6202000000000000008")])
    check("0 对（结息文本重复，双证层拿不到）", not rg.pairs,
          str([(p.confidence.value, [v.voucher_no for v in p.zr_vouchers])
               for p in rg.pairs]))
    check("Z1/Z2 进未匹配写重复原因",
          sum(1 for u in rg.unmatched_zr if is_dup_zr_reason(u)) == 2,
          str([(u.voucher.voucher_no, u.reason[:30]) for u in rg.unmatched_zr]))
    check("统计 dup_zr_skipped = 2", rg.stats.get("dup_zr_skipped") == 2,
          str(rg.stats.get("dup_zr_skipped")))
    check("没有「需核对屏」（重复文本已在分桶前剔除）",
          not any(s.is_dup for s in rg.screens),
          str([s.kind for s in rg.screens]))

    # -------------------------------------------------------------- 税金
    print("\nG. 税金：重复文本的 ZR 不进税单索引")
    import tax_engine as tx

    def fake_tax_lines(path):
        line = tx.TaxLine(excel_row=2, voucher_no="100023712", line_no="1",
                          debit_credit="借", amount=D("500.00"),
                          signed_amount=D("500.00"),
                          summary="预缴税金123456789012345678",
                          ticket="123456789012345678", account="应交税费")
        return [line], "税金", ["凭证编号", "借贷", "行金额", "凭证行项目摘要"]

    def fake_treasury(path):
        sa_one = Voucher(excel_row=10, kind="SA", voucher_no="0100023712",
                         vtype="SA", date="2026-12-01", amount=D("-500.00"),
                         text="付税款")
        zrs_t = [Voucher(excel_row=20, kind="ZR", voucher_no="4810000301",
                         vtype="ZR", date="2026-12-01", amount=D("-500.00"),
                         text="TIPS扣国地税，税单号为123456789012345678_同文"),
                 Voucher(excel_row=21, kind="ZR", voucher_no="4810000302",
                         vtype="ZR", date="2026-12-01", amount=D("-500.00"),
                         text="TIPS扣国地税，税单号为123456789012345678_同文")]
        return [sa_one], zrs_t, "司库", ["凭证编号", "凭证类型", "金额", "文本"]

    orig_tax, orig_tre, orig_mtime = (tx._read_tax_lines, tx._read_treasury,
                                      tx.os.path.getmtime)
    tx._read_tax_lines, tx._read_treasury = fake_tax_lines, fake_treasury
    tx.os.path.getmtime = lambda p: 0.0
    try:
        rt = tx.analyze_tax("税金.xlsx", "司库.xlsx")
    finally:
        tx._read_tax_lines, tx._read_treasury = orig_tax, orig_tre
        tx.os.path.getmtime = orig_mtime
    check("0 对（唯一的 ZR 文本重复，税单挂不上）", not rt.pairs,
          str(len(rt.pairs)))
    check("两条 ZR 进未匹配写重复原因",
          len(rt.unmatched_zr) == 2
          and all(is_dup_zr_reason(u) for u in rt.unmatched_zr),
          str([u.reason[:30] for u in rt.unmatched_zr]))
    check("SA 进未匹配（税单找不到 ZR）",
          len(rt.unmatched_sa) == 1 and "找不到 ZR" in rt.unmatched_sa[0].reason,
          rt.unmatched_sa[0].reason if rt.unmatched_sa else "无")
    check("统计 dup_zr_skipped = 2", rt.stats.get("dup_zr_skipped") == 2,
          str(rt.stats.get("dup_zr_skipped")))

    # -------------------------------------------------------------- 英文分号 `;` 剔除
    print("\nG2. 英文分号 `;`：本身全表唯一也整对剔除（与重复文本同口径）")

    def is_semi_reason(u):
        return "英文分号" in u.reason and ";" in u.reason

    szrs = [zr(2, "Z1", "-100.00", "流水A"),
            zr(3, "Z2", "-200.00", "__保证金;测试甲公司_123"),
            zr(4, "Z3", "-200.00", "__保证金_测试乙公司_456")]
    uniq, dup, _ = eng.split_dup_zr(szrs)
    check("split_dup_zr：含 `;` 的唯一文本也归入被剔除堆",
          [v.voucher_no for v in uniq] == ["Z1", "Z3"]
          and [v.voucher_no for v in dup] == ["Z2"],
          "%s / %s" % ([v.voucher_no for v in uniq], [v.voucher_no for v in dup]))
    sdups = eng.dup_zr_texts(szrs)
    check("dup_zr_reason 对含 `;` 优先给分号原因（不冒充重复）",
          "英文分号" in eng.dup_zr_reason(szrs[1], sdups)
          and "文本在本表出现了" not in eng.dup_zr_reason(szrs[1], sdups),
          eng.dup_zr_reason(szrs[1], sdups))

    rs1 = rx.build_receipt_result(
        [sa(2, "A1", "200.00", "收乙公司款项"), sa(3, "A2", "200.00", "收甲公司款项")],
        [zr(3, "Z2", "-200.00", "__保证金;测试甲公司_123"),
         zr(4, "Z3", "-200.00", "__保证金_测试乙公司_456")])
    check("收款一对一：含 `;` 的 Z2 不配并进未匹配写分号原因，Z3 正常配出",
          len(rs1.pairs) == 1 and rs1.pairs[0].zr.voucher_no == "Z3"
          and sum(1 for u in rs1.unmatched_zr if is_semi_reason(u)) == 1
          and rs1.stats.get("dup_zr_skipped") == 0,
          str([(p.sa.voucher_no, p.zr.voucher_no) for p in rs1.pairs]))

    rm2 = m2o.build_m2o_result(
        [sa(2, "B1", "100.00", "收甲公司款项"), sa(3, "B2", "100.00", "收甲公司款项"),
         sa(4, "B3", "100.00", "收丙公司款项"), sa(5, "B4", "100.00", "收丙公司款项")],
        [zr(6, "Z2", "-200.00", "__保证金;测试甲公司_123"),
         zr(7, "Z3", "-200.00", "独文_丙公司")])
    check("收款多对一：含 `;` 的 Z2 不当目标，正常 Z3 可配",
          not any(p.zr.voucher_no == "Z2" for p in rm2.pairs)
          and any(p.zr.voucher_no == "Z3" for p in rm2.pairs)
          and sum(1 for u in rm2.unmatched_zr if is_semi_reason(u)) == 1,
          str([p.zr.voucher_no for p in rm2.pairs]))

    rp = po.build_pooling_result(
        [sa(2, "P1", "-100.00", "中信银行资金归集"), sa(3, "P2", "-100.00", "中信银行资金归集")],
        [zr(4, "Z2", "100.00", "1000_归集;NO:GZ0002_甲"),
         zr(5, "Z3", "100.00", "1000_归集NO:GZ0009_甲")])
    check("资金归集：含 `;` 的 Z2 不配并进未匹配，Z3 正常配",
          len(rp.pairs) == 1 and rp.pairs[0].zr.voucher_no == "Z3"
          and sum(1 for u in rp.unmatched_zr if is_semi_reason(u)) == 1,
          str([(p.sa.voucher_no, p.zr.voucher_no) for p in rp.pairs]))

    rb3 = ba.build_balance_result(
        [sa(2, "M1P", "-1000.00", "退保证金2026-D-F-A1第八分公司"),
         sa(3, "M1I", "-0.50", "退保证金2026-D-F-A1第八分公司利息"),
         sa(4, "M2P", "-500.00", "退保证金2026-D-F-A2第九分公司"),
         sa(5, "M2I", "-0.20", "退保证金2026-D-F-A2第九分公司利息")],
        [zr(6, "Z2", "1000.50", "结息0.5元;第八分公司"),
         zr(7, "Z3", "500.20", "结息0.2元_第九分公司")])
    check("金额配平：含 `;` 的结息 Z2 不进任何层，正常 Z3 配出",
          len(rb3.pairs) == 1 and rb3.pairs[0].zr.voucher_no == "Z3"
          and sum(1 for u in rb3.unmatched_zr if is_semi_reason(u)) == 1,
          str([(p.kind, p.zr.voucher_no) for p in rb3.pairs]))

    rg2 = eng.build_result(
        [sa(2, "A1", "-1200.00", "退保证金2026-D-F-A21954第八分公司"),
         sa(3, "A1I", "-0.03", "退保证金2026-D-F-A21954第八分公司利息"),
         sa(4, "B1", "-800.00", "退保证金2026-D-F-A21955第九分公司"),
         sa(5, "B1I", "-0.03", "退保证金2026-D-F-A21955第九分公司利息")],
        [zr(5, "Z1", "1200.03", "__结息0.03元;第八分公司_6202000000000000008"),
         zr(6, "Z2", "800.03", "__结息0.03元_第九分公司_6202000000000000008")])
    check("公诚引擎：含 `;` 的 Z1 不配并进未匹配写分号原因",
          not any("Z1" in [v.voucher_no for v in p.zr_vouchers] for p in rg2.pairs)
          and sum(1 for u in rg2.unmatched_zr if is_semi_reason(u)) == 1,
          str([(p.code, [v.voucher_no for v in p.zr_vouchers]) for p in rg2.pairs]))

    def fake_tax_semi(path):
        line = tx.TaxLine(excel_row=2, voucher_no="100023712", line_no="1",
                          debit_credit="借", amount=D("500.00"),
                          signed_amount=D("500.00"),
                          summary="预缴税金123456789012345678",
                          ticket="123456789012345678", account="应交税费")
        return [line], "税金", ["凭证编号", "借贷", "行金额", "凭证行项目摘要"]

    def fake_tre_semi(path):
        sa_one = Voucher(excel_row=10, kind="SA", voucher_no="0100023712",
                         vtype="SA", date="2026-12-01", amount=D("-500.00"),
                         text="付税款")
        zrs_t = [Voucher(excel_row=20, kind="ZR", voucher_no="4810000301",
                         vtype="ZR", date="2026-12-01", amount=D("-500.00"),
                         text="TIPS;扣税，税单号为123456789012345678_唯一")]
        return [sa_one], zrs_t, "司库", ["凭证编号", "凭证类型", "金额", "文本"]

    orig_tax, orig_tre, orig_mtime = (tx._read_tax_lines, tx._read_treasury,
                                      tx.os.path.getmtime)
    tx._read_tax_lines, tx._read_treasury = fake_tax_semi, fake_tre_semi
    tx.os.path.getmtime = lambda p: 0.0
    try:
        rt2 = tx.analyze_tax("税金.xlsx", "司库.xlsx")
    finally:
        tx._read_tax_lines, tx._read_treasury = orig_tax, orig_tre
        tx.os.path.getmtime = orig_mtime
    check("税金：含 `;` 的唯一税单文本也不配，进未匹配写分号原因",
          not rt2.pairs and len(rt2.unmatched_zr) == 1
          and is_semi_reason(rt2.unmatched_zr[0]),
          str([(u.voucher.voucher_no, u.reason[:20]) for u in rt2.unmatched_zr]))

    # -------------------------------------------------------------- 分批（简单切块）
    print("\nH. 分批恢复简单切块（剔除版下键唯一，不会跨批）")
    from PySide6.QtWidgets import QApplication
    import appsettings
    import modes
    import theme
    import gui as gui_mod
    from PySide6.QtCore import Qt

    s = dict(appsettings.DEFAULTS)
    s.update(appsettings.load())
    s["mode"] = modes.MODE_RECEIPT
    appsettings.save(s)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    theme.apply(app)
    w = gui_mod.MainWindow(with_desktop=False)
    w.setAttribute(Qt.WA_DontShowOnScreen, True)
    w.show()
    app.processEvents()

    page = w._pair_page()
    pairs = []
    for i in range(5):
        p = rx.ReceiptPair(index=i + 1,
                           sa=sa(10 + i, "A%d" % i, "100.00", "收甲公司款项"),
                           zr=zr(30 + i, "Z%d" % i, "-100.00",
                                 "流水_%d_甲公司" % (30 + i)),
                           payee="甲公司")
        pairs.append(p)
    rH = rx.ReceiptResult(sa=[p.sa for p in pairs],
                          zr=[p.zr for p in pairs], pairs=pairs)
    rH.stats = dict(rx.build_receipt_result([p.sa for p in pairs],
                                            [p.zr for p in pairs]).stats)
    page.set_result(rH, set())
    app.processEvents()

    bs = page.batches(2)
    check("批量 2 → 3 批（2/2/1，简单切块）",
          [len(b) for b in bs] == [2, 2, 1],
          str([len(b) for b in bs]))
    check("所有对恰好出现一次、原序不变",
          [p.index for b in bs for p in b] == [1, 2, 3, 4, 5],
          str([p.index for b in bs for p in b]))
    bs_all = page.batches(0)
    check("批量 0（全部一次）= 1 批", len(bs_all) == 1, str([len(b) for b in bs_all]))

    w.close()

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
