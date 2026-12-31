# -*- coding: utf-8 -*-
"""保证金匹配模式回归（2026-12-28）：三页按方向分 + 三页共用筛选。

用法：
    D:/python.exe tests/test_margin_mode.py

口径（用户 2026-12-28）：
> 保证金匹配模式结果分三页：①全部配对结果 ②退保证金（SA-↔ZR+）
> ③收保证金（SA+↔ZR-）；三个页面都支持筛选：默认全部 / 仅一对一 /
> 多对一·一对多（任一侧 >1 条）。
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
import balance_engine as ba                   # noqa: E402
import modes                                  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    print(("  [OK] " if cond else "  [!!] ") + name
          + (f"  → {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(name)


def sa(row, no, amt, text):
    return Voucher(excel_row=row, kind="SA", voucher_no=no, vtype="SA",
                   date="2026-12-28", amount=D(amt), text=text)


def zr(row, no, amt, text):
    return Voucher(excel_row=row, kind="ZR", voucher_no=no, vtype="ZR",
                   date="2026-12-28", amount=D(amt), text=text)


def main():
    print("A. 模式注册")
    check("modes.MODE_MARGIN 存在且可见",
          modes.is_margin(modes.MODE_MARGIN)
          and modes.is_visible(modes.MODE_MARGIN))
    check("属于配对模式", modes.is_pair_mode(modes.MODE_MARGIN))

    print("\nB. 构造三类对（退一对一 / 退多对一 / 收一对一）")
    # 退保证金：SA- ↔ ZR+，本金+利息两条 SA（多对一）
    # 收保证金：SA+ ↔ ZR-，单条同额 + 主体一致
    sas = [
        sa(2, "A1", "-1000.00", "退保证金2026-D-F-A1第八分公司"),
        sa(3, "A2", "-0.50", "退保证金2026-D-F-A1第八分公司利息"),
        sa(4, "A3", "-500.00", "退保证金2026-D-F-A2第九分公司"),
        sa(5, "A4", "35000.00", "招标业务部收中通服建设有限公司招标保证金"),
        sa(6, "A5", "200.00", "招标业务部收甲公司招标保证金"),
    ]
    zrs = [
        zr(10, "Z1", "1000.50", "__结息0.5元_丙公司_111"),
        zr(11, "Z2", "500.00", "__保证金_丁公司_222"),
        zr(12, "Z3", "-35000.00",
           "261200210TX010016851___中通服建设有限公司_6202000000000000004"),
        zr(13, "Z4", "-200.00", "__保证金_甲公司_333"),
    ]
    r = ba.build_balance_result(sas, zrs)
    check("引擎配出 4 对", len(r.pairs) == 4,
          str([(p.kind, p.sa.amount, p.zr.amount) for p in r.pairs]))

    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    import appsettings
    import theme
    import gui as gui_mod

    s = dict(appsettings.DEFAULTS)
    s["mode"] = modes.MODE_MARGIN
    appsettings.save(s)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    theme.apply(app)
    w = gui_mod.MainWindow(with_desktop=False)
    w.setAttribute(Qt.WA_DontShowOnScreen, True)
    w.show()
    app.processEvents()

    check("下拉框包含「保证金匹配模式」",
          any(w.mode_combo.itemText(i) == "保证金匹配模式"
              for i in range(w.mode_combo.count())))
    check("导航栏三页文字正确",
          [w.nav_group.button(i).text() for i in range(3)]
          == ["全部配对结果", "退保证金（SA-↔ZR+）", "收保证金（SA+↔ZR-）"],
          str([w.nav_group.button(i).text() for i in range(3)]))
    check("筛选栏可见且三项",
          w.margin_filter_bar.isVisible()
          and [w.margin_filter_combo.itemText(i) for i in range(3)]
          == ["默认全部", "仅一对一", "多对一 / 一对多"],
          str([w.margin_filter_combo.itemText(i) for i in range(3)]))

    w._on_pair_loaded(r)
    app.processEvents()

    print("\nC. 三页方向过滤")
    check("全部配对结果 = 4 对", len(w.margin_all._pairs()) == 4,
          str(len(w.margin_all._pairs())))
    check("退保证金页 = 2 对（全部 SA-↔ZR+）",
          len(w.margin_return._pairs()) == 2
          and all(p.sa.amount < 0 and p.zr.amount > 0
                  for p in w.margin_return._pairs()),
          str(len(w.margin_return._pairs())))
    check("收保证金页 = 2 对（全部 SA+↔ZR-）",
          len(w.margin_collect._pairs()) == 2
          and all(p.sa.amount > 0 and p.zr.amount < 0
                  for p in w.margin_collect._pairs()),
          str(len(w.margin_collect._pairs())))

    # 切页
    w._switch_page(1)
    check("切到第 2 页显示 margin_return", w.stack.currentWidget() is w.margin_return)
    w._switch_page(2)
    check("切到第 3 页显示 margin_collect", w.stack.currentWidget() is w.margin_collect)
    w._switch_page(0)
    check("切回第 1 页显示 margin_all", w.stack.currentWidget() is w.margin_all)

    print("\nD. 三页共用筛选")
    w.margin_filter_combo.setCurrentIndex(1)   # 仅一对一
    app.processEvents()
    check("仅一对一：全部 3 对（两条 SA 的本金+利息对不算）",
          len(w.margin_all._pairs()) == 3, str(len(w.margin_all._pairs())))
    check("仅一对一：退保证金 1 对（单条 SA↔ZR）",
          len(w.margin_return._pairs()) == 1, str(len(w.margin_return._pairs())))
    check("仅一对一：收保证金 2 对不受影响",
          len(w.margin_collect._pairs()) == 2, str(len(w.margin_collect._pairs())))

    w.margin_filter_combo.setCurrentIndex(2)   # 多对一 / 一对多
    app.processEvents()
    check("多对一/一对多：全部 1 对（本金+利息两条 SA）",
          len(w.margin_all._pairs()) == 1, str(len(w.margin_all._pairs())))
    check("多对一/一对多：退保证金 1 对、收保证金 0 对",
          len(w.margin_return._pairs()) == 1
          and len(w.margin_collect._pairs()) == 0,
          "%d / %d" % (len(w.margin_return._pairs()),
                       len(w.margin_collect._pairs())))

    w.margin_filter_combo.setCurrentIndex(0)   # 默认全部
    app.processEvents()
    check("切回默认全部：4 / 2 / 2（幂等，无累积收窄）",
          (len(w.margin_all._pairs()), len(w.margin_return._pairs()),
           len(w.margin_collect._pairs())) == (4, 2, 2),
          str((len(w.margin_all._pairs()), len(w.margin_return._pairs()),
               len(w.margin_collect._pairs()))))

    print("\nE. 三页都能正常读复制载荷与批次")
    w._switch_page(2)
    page = w.stack.currentWidget()
    check("收保证金页 复制 SA 行数 = 2 / ZR 行数 = 2",
          sum(len(p.sa_lines()) for p in page._copy_pairs()) == 2
          and sum(len(p.zr_lines()) for p in page._copy_pairs()) == 2)
    check("不分批（no_batch=True）", page._no_batch)
    check("批次一次跑完", len(page.batches(0)) == 1)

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
