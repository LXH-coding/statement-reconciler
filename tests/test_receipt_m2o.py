# -*- coding: utf-8 -*-
"""收款对账清账「多对一」回归：引擎规则 + 界面 + 两份真实导出表。

用法：
    D:/python.exe tests/test_receipt_m2o.py

规则（用户 2026-10-30 定死）：**只配多对一** —— 2 条及以上 SA 正额合计 = 一条 ZR 负额；
一条 SA 正好等于一条 ZR 的属于「一对一」，本模式不配。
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
WORKSPACE = os.path.dirname(ROOT)
DESKTOP = os.path.dirname(WORKSPACE)      # 用户有时把导出表直接放桌面


def _find(name):
    """在工作区根目录和桌面各找一次（这两个位置用户都用过）。"""
    for base in (WORKSPACE, DESKTOP):
        path = os.path.join(base, name)
        if os.path.isfile(path):
            return path
    return os.path.join(WORKSPACE, name)


# 用户 2026-10-30 给的两份真实表
REAL_MANY = os.environ.get(
    "QZ_M2O_XLSX", _find("清账管理全部导出 (收款一对多).xlsx"))
REAL_36 = os.environ.get(
    "QZ_M2O_XLSX_2", _find("清账管理全部导出 (36).xlsx"))

from models import Voucher          # noqa: E402
import receipt_m2o_engine as eng    # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    print(("  [OK] " if cond else "  [!!] ") + name
          + (f"  → {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(name)


def sa(row, no, amt, text):
    return Voucher(excel_row=row, kind="SA", voucher_no=no, vtype="SA",
                   date="2026-10-16", amount=D(amt), text=text)


def zr(row, no, amt, text):
    return Voucher(excel_row=row, kind="ZR", voucher_no=no, vtype="ZR",
                   date="2026-10-16", amount=D(amt), text=text)


COMPANY = "内蒙古泰昕通信网络工程有限责任公司"


def sample():
    """用户给的样例：3,865.98 + 60.00 = 3,925.98。"""
    sas = [sa(2, "0100068174", "3865.98", "收%s未确认款项" % COMPANY),
           sa(3, "0100067638", "60.00", "收%s款项" % COMPANY),
           sa(4, "0100069001", "100.00", "收别的公司款项")]
    zrs = [zr(5, "4810000351", "-3925.98",
              "1000000165464_DFSB_1000000165464_%s_6202000000000000001" % COMPANY)]
    return sas, zrs


def main():
    print("A. 用户样例：两条 SA 合计 = 一条 ZR")
    r = eng.build_m2o_result(*sample(), source_path="demo.xlsx")
    check("配出 1 对", r.stats["pairs"] == 1, str(r.stats["pairs"]))
    p = r.pairs[0]
    check("这一对含两条 SA、kind 固定为「多对一」",
          len(p.sa_vouchers) == 2 and p.kind == "多对一", p.kind)
    check("两条 SA 是 0100068174（3,865.98）+ 0100067638（60.00）",
          [(v.voucher_no, str(v.amount)) for v in p.sa_vouchers]
          == [("0100068174", "3865.98"), ("0100067638", "60.00")],
          str([(v.voucher_no, str(v.amount)) for v in p.sa_vouchers]))
    check("合计 3925.98 = |ZR|", p.sa_total == D("3925.98") == p.zr_amount,
          "%s / %s" % (p.sa_total, p.zr_amount))
    check("收款对象提到、且全部同名（warn=False）",
          p.payee == COMPANY and not p.warn and p.name_hits == 2,
          "%s / warn=%s / hits=%s" % (p.payee, p.warn, p.name_hits))
    check("另一家公司的 SA 未匹配，原因写「收款对象」",
          len(r.unmatched_sa) == 1 and "别的公司" in r.unmatched_sa[0].reason,
          r.unmatched_sa[0].reason if r.unmatched_sa else "无")
    check("已配上的 ZR 不在未匹配里", len(r.unmatched_zr) == 0, str(len(r.unmatched_zr)))
    check("左复制 = 2 条 SA（一条一行）", p.sa_lines() == ["0100068174", "0100067638"],
          str(p.sa_lines()))
    check("右复制 = 1 条 ZR 文本", len(p.zr_lines()) == 1)

    print("\nB. 只配多对一：一条 SA 同额 → 不配（那是「一对一」）")
    one = eng.build_m2o_result(
        [sa(2, "A1", "100.00", "收甲公司款项")],
        [zr(3, "Z1", "-100.00", "流水_甲公司")])
    check("0 对", not one.pairs, str(len(one.pairs)))
    check("两条都进未匹配", len(one.unmatched_sa) == 1 and len(one.unmatched_zr) == 1,
          "%d / %d" % (len(one.unmatched_sa), len(one.unmatched_zr)))
    check("SA 原因提示走「一对一」模式",
          "一对一" in one.unmatched_sa[0].reason, one.unmatched_sa[0].reason)
    check("ZR 原因提示「只配 2 条以上合计」",
          "2 条以上" in one.unmatched_zr[0].reason, one.unmatched_zr[0].reason)

    print("\nC. 有单条同额也不用：仍按 2 条合计配")
    rc = eng.build_m2o_result(
        [sa(2, "A", "100.00", "收甲公司款项"), sa(3, "B", "200.00", "收甲公司款项"),
         sa(4, "C", "300.00", "收甲公司款项")],
        [zr(5, "Z", "-300.00", "x_甲公司")])
    check("配 1 对，且用的是 A+B（100+200），不是单条 C",
          len(rc.pairs) == 1
          and [v.voucher_no for v in rc.pairs[0].sa_vouchers] == ["A", "B"],
          str([v.voucher_no for v in rc.pairs[0].sa_vouchers]) if rc.pairs else "无")
    check("单条 C 留在未匹配（说明它是同额一对一）",
          len(rc.unmatched_sa) == 1
          and rc.unmatched_sa[0].voucher.voucher_no == "C",
          str([u.voucher.voucher_no for u in rc.unmatched_sa]))

    print("\nD. 多解：同一条 ZR 有多组合计相等")
    rd = eng.build_m2o_result(
        [sa(2, "A", "100.00", "收甲公司款项"), sa(3, "B", "200.00", "收甲公司款项"),
         sa(4, "C", "120.00", "收甲公司款项"), sa(5, "D", "180.00", "收甲公司款项")],
        [zr(6, "Z", "-300.00", "x_甲公司")])
    pd = rd.pairs[0]
    check("标记多解（solutions = 2）", pd.solutions == 2, str(pd.solutions))
    check("note 提示人工核对", "多解" in pd.note and "人工核对" in pd.note, pd.note)
    check("取行号最靠前的 A+B",
          [v.voucher_no for v in pd.sa_vouchers] == ["A", "B"],
          str([v.voucher_no for v in pd.sa_vouchers]))

    print("\nE. 一条 SA 只能用一次")
    re_ = eng.build_m2o_result(
        [sa(2, "A", "60.00", "收甲公司款项"), sa(3, "B", "40.00", "收甲公司款项")],
        [zr(4, "Z1", "-100.00", "x_甲公司"), zr(5, "Z2", "-100.00", "y_甲公司")])
    check("只能配 1 对", len(re_.pairs) == 1, str(len(re_.pairs)))
    check("另一条 ZR 进未匹配", len(re_.unmatched_zr) == 1, str(len(re_.unmatched_zr)))

    print("\nF. 同对 SA 的收款对象不一致 → 不配（用户 2026-10-30 规则）")
    rf = eng.build_m2o_result(
        [sa(2, "A", "5783.13", "收中科信创技术有限公司未确认款项"),
         sa(3, "B", "10.80", "收国家税务总局广州市越秀区税务局款项")],
        [zr(4, "Z", "-5793.93", "流水_中科信创技术有限公司_账号")])
    check("0 对（金额凑得上也不配）", not rf.pairs, str(len(rf.pairs)))
    check("两条 SA 都进未匹配", len(rf.unmatched_sa) == 2, str(len(rf.unmatched_sa)))
    reason = rf.unmatched_zr[0].reason if rf.unmatched_zr else ""
    check("ZR 未匹配原因写明「收款对象不一致」并列出两条金额",
          "收款对象不一致" in reason and "5,783.13" in reason and "10.80" in reason,
          reason)
    check("原因里两个收款对象都点名了",
          "中科信创" in reason and "税务局" in reason, reason)
    check("统计：不一致未配 = 1", rf.stats["mixed_payee_skipped"] == 1,
          str(rf.stats["mixed_payee_skipped"]))

    print("\nF2. 同收款对象的三条 SA 合计 → 正常配")
    rf2 = eng.build_m2o_result(
        [sa(2, "A", "1000.00", "收甲公司款项"),
         sa(3, "B", "2000.00", "收甲公司款项"),
         sa(4, "C", "3000.00", "收甲公司款项")],
        [zr(5, "Z", "-6000.00", "流水_甲公司_账号")])
    check("配 1 对、三条同名 SA",
          len(rf2.pairs) == 1 and len(rf2.pairs[0].sa_vouchers) == 3,
          str(len(rf2.pairs)))
    check("payee 一致为「甲公司」", rf2.pairs[0].payee == "甲公司",
          rf2.pairs[0].payee)

    print("\nG. 一条名字都对不上 → 不配")
    rg = eng.build_m2o_result(
        [sa(2, "A", "60.00", "收甲公司款项"), sa(3, "B", "40.00", "收乙公司款项")],
        [zr(4, "Z", "-100.00", "流水_丙公司_账号")])
    check("0 对", not rg.pairs, str(len(rg.pairs)))
    check("原因里说明没有同一收款对象",
          any(k in rg.unmatched_zr[0].reason for k in ("同一收款对象", "凑不出")),
          rg.unmatched_zr[0].reason)

    print("\nH. 条数上限：超过 %d 条不配" % eng.MAX_SA)
    sas_h = [sa(2 + i, "A%d" % i, "10.00", "收甲公司款项")
             for i in range(eng.MAX_SA + 1)]
    rh = eng.build_m2o_result(
        sas_h, [zr(20, "Z", "-%d.00" % (10 * (eng.MAX_SA + 1)), "x_甲公司")])
    check("%d 条才能凑齐 → 不配" % (eng.MAX_SA + 1), not rh.pairs, str(len(rh.pairs)))
    check("ZR 原因写明「合计都不等于」",
          "合计都不等于" in rh.unmatched_zr[0].reason, rh.unmatched_zr[0].reason)

    print("\nI. 确定性")
    r1 = eng.build_m2o_result(*sample(), source_path="demo.xlsx")
    r2 = eng.build_m2o_result(*sample(), source_path="demo.xlsx")
    check("两次指纹一致", r1.fingerprint() == r2.fingerprint(), r1.fingerprint())
    fp_ab = eng.build_m2o_result(
        [sa(2, "A", "1.00", "收甲款项"), sa(3, "B", "2.00", "收甲款项")],
        [zr(4, "Z", "-3.00", "甲")]).fingerprint()
    fp_ac = eng.build_m2o_result(
        [sa(2, "A", "1.00", "收甲款项"), sa(5, "C", "2.00", "收甲款项")],
        [zr(6, "Z", "-3.00", "甲")]).fingerprint()
    check("换一组 SA 凑同样金额 → 指纹不同", fp_ab != fp_ac, "%s / %s" % (fp_ab, fp_ac))

    print("\nJ. 自动填单载荷（与复制按钮同源）")
    from webauto import screen as web_screen
    payload = {pick: text for pick, _side, _label, text
               in web_screen.pair_payload(r.pairs)}
    left = [x for x in payload["left"].split("\n") if x]
    right = [x for x in payload["right"].split("\n") if x]
    check("左侧 2 行 SA / 右侧 1 行 ZR", len(left) == 2 and len(right) == 1,
          "%d / %d" % (len(left), len(right)))
    check("载荷顺序 = sa_lines() / zr_lines()",
          left == [x for p in r.pairs for x in p.sa_lines()])

    print("\nK. 引擎不许碰界面")
    import ast
    src = open(os.path.join(ROOT, "src", "receipt_m2o_engine.py"),
               encoding="utf-8").read()
    modules = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            modules += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules.append(node.module or "")
    check("receipt_m2o_engine.py 没有 import PySide6 / gui",
          not any("PySide6" in m or m in ("gui", "pair_page") for m in modules),
          str(modules))

    # ------------------------------------------------------------------ 真实表
    print("\nL. 真实表：清账管理全部导出 (收款一对多).xlsx")
    if not os.path.isfile(REAL_MANY):
        print("  （跳过：未找到 %s）" % REAL_MANY)
    else:
        rm = eng.analyze_m2o(REAL_MANY)
        check("配出 2 对（收款对象一致的才配）",
              len(rm.pairs) == 2 and all(len(p.sa_vouchers) == 2 for p in rm.pairs),
              "%d 对 / 尺寸 %s" % (len(rm.pairs),
                                  [len(p.sa_vouchers) for p in rm.pairs]))
        check("3,925.98 = 3,865.98 + 60.00（内蒙古泰昕，两行同名）",
              any(p.zr_amount == D("3925.98") and p.sa_total == D("3925.98")
                  and not p.warn for p in rm.pairs),
              str([(str(p.zr_amount), str(p.sa_total), p.warn) for p in rm.pairs]))
        check("1,957.71 = 1,927.71 + 30.00（辽宁九先，两行同名）",
              any(p.zr_amount == D("1957.71") and p.sa_total == D("1957.71")
                  and not p.warn for p in rm.pairs))
        check("5,793.93 不配（中科信创 + 税务局 收款对象不一致）",
              not any(p.zr_amount == D("5793.93") for p in rm.pairs))
        check("3,936.54 不配（其他客户 + 中拓华盛 收款对象不一致）",
              not any(p.zr_amount == D("3936.54") for p in rm.pairs))
        mixed = [u for u in rm.unmatched_zr if "收款对象不一致" in u.reason]
        check("这两条 ZR 在未匹配里写明了原因", len(mixed) == 2,
              str([u.voucher.voucher_no for u in mixed]))
        check("统计：不一致未配 = 2", rm.stats["mixed_payee_skipped"] == 2,
              str(rm.stats["mixed_payee_skipped"]))
        check("6 条 ZR 未匹配（4 条非收款 + 2 条收款对象不一致）",
              len(rm.unmatched_zr) == 6, str(len(rm.unmatched_zr)))
        check("一条 SA 都没被重复使用",
              len({v.excel_row for p in rm.pairs for v in p.sa_vouchers})
              == sum(len(p.sa_vouchers) for p in rm.pairs))

    print("\nM. 真实表：清账管理全部导出 (36).xlsx")
    if not os.path.isfile(REAL_36):
        print("  （跳过：未找到 %s）" % REAL_36)
    else:
        r36 = eng.analyze_m2o(REAL_36)
        check("配出 4 对，每对两条 SA 且同收款对象（人名也认）",
              len(r36.pairs) == 4
              and all(len(p.sa_vouchers) == 2 for p in r36.pairs)
              and all(len({v.text and p.payee for v in p.sa_vouchers}) == 1
                      for p in r36.pairs),
              "%d 对" % len(r36.pairs))
        check("9,849.27 = 9,699.27 + 150.00（刘礼军）",
              any(p.zr_amount == D("9849.27") and p.sa_total == D("9849.27")
                  and p.payee == "刘礼军" for p in r36.pairs),
              str([(str(p.zr_amount), p.payee) for p in r36.pairs]))
        check("7,873.08 = 7,753.08 + 120.00（孙国成）",
              any(p.zr_amount == D("7873.08") and p.sa_total == D("7873.08")
                  and p.payee == "孙国成" for p in r36.pairs))

    # ------------------------------------------------------------------ 界面
    print("\nN. 界面：与收款一对一同一套布局 + 一对占多行 + 收款对象一致")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    import appsettings
    import gui as gui_mod
    import modes
    import theme

    s = dict(appsettings.DEFAULTS)
    s.update(appsettings.load())
    s["mode"] = modes.MODE_RECEIPT_M2O
    appsettings.save(s)

    app = QApplication.instance() or QApplication(sys.argv[:1])
    theme.apply(app)
    w = gui_mod.MainWindow(with_desktop=False)
    w.setAttribute(Qt.WA_DontShowOnScreen, True)
    w.show()
    app.processEvents()

    labels = [w.mode_combo.itemText(i) for i in range(w.mode_combo.count())]
    check("下拉框第 2 项是「收款对账清账多对一」",
          labels[1] == "收款对账清账多对一", str(labels))
    check("当前页是 ReceiptM2OPage",
          type(w._pair_page()).__name__ == "ReceiptM2OPage",
          type(w._pair_page()).__name__)

    w._on_pair_loaded(r)
    app.processEvents()
    page = w._pair_page()
    lt, rt = page.left.table, page.right.table
    check("两表同高 = SA 条数（2 行）",
          lt.rowCount() == rt.rowCount() == 2,
          "%d / %d" % (lt.rowCount(), rt.rowCount()))
    check("左表首行 = 1 / 0100068174 / 3,865.98 / 收款对象",
          [lt.item(0, c).text() for c in (0, 1, 2)] == ["1", "0100068174", "3,865.98"]
          and lt.item(0, 3).text() == COMPANY,
          str([lt.item(0, c).text() for c in range(4)]))
    check("左表副行序号「↳」、凭证号 0100067638、同收款对象",
          lt.item(1, 0).text() == "↳"
          and lt.item(1, 1).text() == "0100067638"
          and lt.item(1, 3).text() == COMPANY,
          str([lt.item(1, c).text() for c in range(4)]))
    check("右表首行 = -3,925.98 / 文本含公司名",
          rt.item(0, 2).text() == "-3,925.98" and COMPANY in rt.item(0, 3).text(),
          str([rt.item(0, c).text() for c in range(4)]))
    check("右表副行留空占位", all(not rt.item(1, c).text()
                              for c in range(rt.columnCount())))
    check("复制按钮按实际行数：SA 2 / ZR 1",
          page.btn_copy_sa.text() == "复制 SA 凭证号（2）"
          and page.btn_copy_zr.text() == "复制 ZR 文本（1）",
          "%s / %s" % (page.btn_copy_sa.text(), page.btn_copy_zr.text()))
    sa_exp, zr_exp = page.batch_expect(page._pairs())
    check("金额期望按两条 SA 求和：3,925.98 / 3,925.98",
          sa_exp == zr_exp == D("3925.98"), "%s / %s" % (sa_exp, zr_exp))
    check("顶栏胶囊：配对 1 对，tooltip 写「收款对象不一致未配 0 条」",
          "配对 1 对" in w.lbl_stats.text()
          and "收款对象不一致未配 0 条" in w.lbl_stats.toolTip(),
          "%s / %s" % (w.lbl_stats.text(), w.lbl_stats.toolTip()))
    check("分批控件保留", not page.spin_start.isHidden()
          and not page.btn_run.isHidden())

    page.mark_cleared([1])
    app.processEvents()
    check("清账标记落在左表两行 + 右表 ZR 行",
          lt.item(0, page._st_left).text() == "✓ 已清账"
          and lt.item(1, page._st_left).text() == "✓ 已清账"
          and rt.item(0, page._st_right).text() == "✓ 已清账")
    check("进度按对算：已清账 1 / 1 对",
          page.lbl_progress.text().startswith("已清账 1 / 1 对"),
          page.lbl_progress.text())

    # 同一对里两行的「收款对象」必须一致（这正是配对规则本身）
    check("同一对两行的收款对象一致",
          lt.item(0, 3).text() == lt.item(1, 3).text() == COMPANY,
          "%s / %s" % (lt.item(0, 3).text(), lt.item(1, 3).text()))
    check("这一对没有标橙（正常对不涂色）",
          lt.item(0, 3).foreground().color().name().lower() in ("#000000", "#1a1a1a"),
          lt.item(0, 3).foreground().color().name())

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
