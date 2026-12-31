# -*- coding: utf-8 -*-
"""月底金额配平模式回归（2026-12-30）。

用法：
    D:/python.exe tests/test_monthend_mode.py

口径（用户 2026-12-30 最终拍板）：
> 「配对按金额、查询默认用凭证号 + 文本（按钮也提供金额复制）」。
> 配对只看金额正负相抵、净差为 0；只有「凭证号唯一 / 文本唯一且无分号」的干净行进入配对结果，
> 所以复制凭证号/文本或自动操作粘进网页查询精确 1:1。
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
from textutil import one_line                  # noqa: E402
import monthend_engine as me                  # noqa: E402
import modes                                  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    print(("  [OK] " if cond else "  [!!] ") + name
          + (f"  → {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(name)


def sa(row, no, amt, text="测试SA"):
    return Voucher(excel_row=row, kind="SA", voucher_no=no, vtype="SA",
                   date="2026-12-30", amount=D(amt), text=text)


def zr(row, no, amt, text="测试ZR"):
    return Voucher(excel_row=row, kind="ZR", voucher_no=no, vtype="ZR",
                   date="2026-12-30", amount=D(amt), text=text)


def main():
    print("A. 模式注册")
    check("MODE_MONTHEND 已注册且可见",
          modes.is_monthend(modes.MODE_MONTHEND) and modes.is_visible(modes.MODE_MONTHEND))
    check("下拉最后一项为「月底金额配平模式」",
          modes.combo_modes()[-1][1] == "月底金额配平模式")

    print("\nB. 引擎：金额配平 + 干净键（凭证号/文本查询精确 1:1）")
    sas = [
        sa(2, "A1", "100.00", "文本A1"),
        sa(3, "DUP", "50.00", "文本D1"),  # 凭证号重复 → 不进自动配对
        sa(4, "DUP", "50.00", "文本D2"),
        sa(5, "A2", "60.00", "甲"),
        sa(6, "A3", "40.00", "乙"),       # 60 + 40 = 100 可凑和
        sa(7, "A4", "200.00", "文本A4"),  # 多条 ZR 凑这一条 SA（一对多）
        sa(8, "A5", "777.00", "文本A5"),  # 孤立未配平
    ]
    zrs = [
        zr(20, "Z1", "-100.00", "文Z1"),
        zr(21, "Z2", "-100.00", "文Z2"),  # 供 60+40 凑和
        zr(22, "Z3", "-120.00", "文Z3"),  # 与 Z4 凑 200
        zr(23, "Z4", "-80.00", "文Z4"),
        zr(24, "Z5", "50.00", "含分号;文本A"),   # 含分号 → 不进自动配对
        zr(25, "Z6", "50.00", "含分号;文本B"),
    ]
    r = me.build_monthend_result(sas, zrs)
    check("配出净额配平的对组（net_diff == 0）", r.stats["net_diff"] == D("0"),
          str(r.stats["net_diff"]))
    check("包含多对一（60+40→100）与一对多（200←120+80）",
          r.stats["pair_two_plus_sa"] >= 1 and r.stats["pair_two_plus_zr"] >= 1,
          "%s / %s" % (r.stats["pair_two_plus_sa"], r.stats["pair_two_plus_zr"]))
    paired_sa_nos = [x for p in r.pairs for x in p.sa_lines()]
    paired_zr_txts = [x for p in r.pairs for x in p.zr_lines()]
    check("配入 SA 凭证号不重复且不含重复号 DUP",
          "DUP" not in paired_sa_nos and len(paired_sa_nos) == len(set(paired_sa_nos)),
          str(paired_sa_nos))
    check("配入 ZR 文本不含分号且唯一",
          all(";" not in t for t in paired_zr_txts) and len(paired_zr_txts) == len(set(paired_zr_txts)))
    # 网页按凭证号 / 文本查询精确命中验证
    hit_sa = [v for v in sas if v.voucher_no in set(paired_sa_nos)]
    hit_zr = [v for v in zrs if one_line(v.text) in set(paired_zr_txts)]
    check("模拟网页按凭证号+文本查询：命中行数 == 配入行数",
          len(hit_sa) == r.stats["sa_selected_rows"] and len(hit_zr) == r.stats["zr_selected_rows"],
          "%d/%d, %d/%d" % (len(hit_sa), r.stats["sa_selected_rows"],
                            len(hit_zr), r.stats["zr_selected_rows"]))
    check("确定性可复现",
          me.build_monthend_result(sas, zrs).fingerprint() == r.fingerprint())

    print("\nB2. 保证金「本金 + 利息 = 总」优先配对")
    sas_pi = [
        sa(2, "P1", "-1000.00", "退保证金2026-D-F-A999第八分公司"),
        sa(3, "P1I", "-0.50", "退保证金2026-D-F-A999第八分公司利息"),
        sa(4, "X1", "-1000.00", "普通支出"),          # 无 1对1 目标，留给凑和
    ]
    zrs_pi = [
        zr(20, "ZP", "1000.50", "结息0.5元_第八分公司_唯一"),
        zr(21, "ZX", "1000.00", "普通收款_唯一"),
    ]
    r_pi = me.build_monthend_result(sas_pi, zrs_pi)
    pi_notes = [p.note for p in r_pi.pairs]
    check("本金(-1000) + 利息(-0.5) 配成一组 1000.5 对 ZP（note=本金+利息）",
          "本金+利息" in pi_notes and r_pi.stats["net_diff"] == D("0"),
          str([(p.note, [float(v.amount) for v in p.sa_vouchers], float(p.zr.amount)) for p in r_pi.pairs]))

    print("\nC. 主窗口：按钮、复制内容与自动填单载荷")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    import appsettings
    import theme
    import gui as gui_mod

    s = dict(appsettings.DEFAULTS)
    s["mode"] = modes.MODE_MONTHEND
    appsettings.save(s)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    theme.apply(app)
    w = gui_mod.MainWindow(with_desktop=False)
    w.setAttribute(Qt.WA_DontShowOnScreen, True)
    w.show()
    app.processEvents()

    check("顶栏下拉含「月底金额配平模式」，导航为「配对结果 / 未配对差异」",
          any(w.mode_combo.itemText(i) == "月底金额配平模式" for i in range(w.mode_combo.count()))
          and w.nav_group.button(0).text() == "配对结果"
          and w.nav_group.button(1).text() == "未配对差异"
          and not w.nav_group.button(2).isVisible())

    w._on_pair_loaded(r)
    app.processEvents()
    check("主按钮：复制 SA 凭证号 / 复制 ZR 文本 / 自动操作",
          w.monthend.btn_copy_sa.text().startswith("复制 SA 凭证号（")
          and w.monthend.btn_copy_zr.text().startswith("复制 ZR 文本（")
          and w.monthend.btn_run.text() == "自动操作",
          "%s | %s | %s" % (w.monthend.btn_copy_sa.text(),
                            w.monthend.btn_copy_zr.text(), w.monthend.btn_run.text()))
    check("附加按钮：复制 SA 金额 / 复制 ZR 金额",
          w.monthend.btn_copy_amt_sa.text().startswith("复制 SA 金额（")
          and w.monthend.btn_copy_amt_zr.text().startswith("复制 ZR 金额（"))
    check("月底模式隐藏所有按批次操作控件，点自动操作直接全部一次",
          w.monthend._no_batch
          and not w.monthend.spin_start.isVisible()
          and not w.monthend.chk_step.isVisible()
          and not w.monthend.btn_next.isVisible()
          and not w.monthend.btn_cancel.isVisible()
          and all(not b.isVisible() for b in w.monthend.batch_group.buttons()))

    got = {}
    w.monthend.copy_sa.connect(lambda t: got.setdefault("sa_no", t))
    w.monthend.copy_zr.connect(lambda t: got.setdefault("zr_txt", t))
    w.monthend.copy_amount_sa.connect(lambda t: got.setdefault("sa_amt", t))
    w.monthend._on_copy_sa()
    w.monthend._on_copy_zr()
    w.monthend._on_copy_amt_sa()
    check("默认复制的是凭证号列表", got.get("sa_no", "").splitlines() == paired_sa_nos,
          str(got.get("sa_no")))
    check("默认复制的是 ZR 文本列表", got.get("zr_txt", "").splitlines() == paired_zr_txts)
    check("附加按钮复制出金额列表（两位小数）",
          all("." in x and len(x.split(".")[1]) == 2 for x in got.get("sa_amt", "").splitlines()))

    # 自动填单批次（不分批与分批）都净额配平、金额闸门期望值与凭证查询行一致
    bs = w.monthend.batches(0)
    check("全部一次批：期望金额等于全部配入行净额",
          len(bs) == 1 and w.monthend.batch_expect(bs[0])
          == (abs(r.stats["sa_selected_net"]), abs(r.stats["zr_selected_net"])),
          str(w.monthend.batch_expect(bs[0])))

    w._switch_page(1)
    app.processEvents()
    check("未配对差异页行数与未匹配一致",
          w.stack.currentWidget() is w.monthend_diff
          and w.monthend_diff.left_table.rowCount() == len(r.unmatched_sa)
          and w.monthend_diff.right_table.rowCount() == len(r.unmatched_zr))

    w.close()
    appsettings.save(dict(appsettings.DEFAULTS))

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
