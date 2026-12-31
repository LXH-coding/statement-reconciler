# -*- coding: utf-8 -*-
"""收款模式与模式切换的界面回归。

用法：
    D:/python.exe tests/test_receipt_ui.py

覆盖：顶栏模式切换（含清空结果、落盘）、收款页左右对照（序号严格对应、金额符号、
分批档位、已清账标记、滚动同步）、两种模式的引擎分发。
真实源文件缺失时跳过需要数据的断言，不算失败。
"""
import io
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# 独立设置目录（理由同 test_gui_flow）
_TMP_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_settings_test")
os.makedirs(_TMP_SETTINGS, exist_ok=True)
os.environ["QZ_SETTINGS_DIR"] = _TMP_SETTINGS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

WORKSPACE = os.path.dirname(ROOT)
SOURCE = os.environ.get(
    "QZ_RECEIPT_XLSX", os.path.join(WORKSPACE, "清账管理全部导出收款.xlsx"))
# 金额配平快捷模式（2026-10-15 加）用的是公诚口径的导出表
BALANCE_SOURCE = os.environ.get(
    "QZ_BALANCE_XLSX", os.path.join(WORKSPACE, "清账管理全部导出 (7).xlsx"))
# 税金模式（2026-10-19 加）要两个文件
TAX_SOURCE = os.environ.get(
    "QZ_TAX_XLSX", os.path.join(WORKSPACE, "税金1019.XLSX"))
TREASURY_SOURCE = os.environ.get(
    "QZ_TREASURY_XLSX", os.path.join(WORKSPACE, "清账管理全部导出 (9).xlsx"))

from decimal import Decimal                        # noqa: E402

from PySide6.QtCore import Qt                      # noqa: E402
from PySide6.QtGui import QGuiApplication           # noqa: E402
from PySide6.QtTest import QTest                    # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QApplication,  # noqa: E402
                               QMessageBox, QPushButton)

import appsettings          # noqa: E402
import modes                # noqa: E402
import receipt_engine       # noqa: E402
import pair_page             # noqa: E402
import tax_engine            # noqa: E402
import theme                # noqa: E402
import version              # noqa: E402

FAILURES = []


def mode_index(window, key):
    """模式键 → 下拉框下标。

    ⚠️ **不要写死 0/1/2/3**：本文件里有一段会把 `modes.HIDDEN_MODES` 清空来测公诚页，
    这时下拉框比平时多一项，所有下标整体后移 —— 写死序号就会切错模式
    （2026-10-30 加「多对一」时就这么错过一次）。
    """
    for i in range(window.mode_combo.count()):
        if window.mode_combo.itemData(i) == key:
            return i
    raise AssertionError("下拉框里没有模式 %r" % key)
_GROUP = [""]
_result_cache = None


def _money_val(text):
    """把表格里 "5,000.11" 这样的显示值转成 Decimal（比金额用）。"""
    return Decimal((text or "0").replace(",", "") or "0")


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
    global _result_cache
    if _result_cache is None:
        _result_cache = receipt_engine.analyze_receipt(SOURCE)
    return _result_cache


def dominant_color(widget):
    """控件截图里出现次数最多的颜色。

    ⚠️ 别拿中心像素判断按钮背景：按钮正中的白色**文字**会得出"背景是白的"这种反向结论。
    （同款教训在 test_gui_flow 里记过一次。字号小、颜色淡的差异肉眼也看不出来，
    所以用像素直方图，不靠眼睛。）
    """
    from collections import Counter

    image = widget.grab().toImage()
    counter = Counter(image.pixelColor(x, y).name()
                      for y in range(0, image.height(), 3)
                      for x in range(0, image.width(), 3))
    return counter.most_common(1)[0][0] if counter else ""


def main():
    settings_file = appsettings.path()
    original = None
    if os.path.isfile(settings_file):
        with io.open(settings_file, encoding="utf-8") as f:
            original = f.read()

    # 启动前把模式钉成公诚：上一次跑测试可能把 receipt 写进了设置文件，
    # 否则「默认模式」这类断言测的就不是"默认"了（跑完会还原用户设置）。
    fresh = dict(appsettings.DEFAULTS)
    fresh.update(appsettings.load())
    fresh["mode"] = modes.MODE_GONGCHENG
    appsettings.save(fresh)

    app = QApplication.instance() or QApplication(sys.argv)
    theme.apply(app)

    import gui as gui_mod
    gui_mod.QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Yes)
    gui_mod.QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)

    def _boom(*a, **k):
        raise AssertionError("弹出了错误框：%s" % (a,))

    gui_mod.QMessageBox.critical = staticmethod(_boom)

    # 2026-10-19 用户要求：公诚模式暂时隐藏。先按"隐藏态"建一个窗口验一下；
    # 后面的公诚页回归需要覆盖它的页面/导出，所以验完临时恢复，跑完本进程即失效。
    hidden = gui_mod.MainWindow(with_desktop=False)
    hidden.setAttribute(Qt.WA_DontShowOnScreen, True)
    hidden.show()
    app.processEvents()
    hidden_labels = [hidden.mode_combo.itemText(i)
                     for i in range(hidden.mode_combo.count())]
    hidden_keys = [hidden.mode_combo.itemData(i)
                   for i in range(hidden.mode_combo.count())]
    check("公诚模式已从下拉框隐藏（可见模式与 combo_modes() 一致、含保证金模式）",
          len(hidden_labels) == len(modes.combo_modes())
          and modes.MODE_GONGCHENG not in hidden_keys
          and modes.MODE_RECEIPT_M2O in hidden_keys
          and modes.MODE_TAX in hidden_keys
          and modes.MODE_MARGIN in hidden_keys,
          str(hidden_labels))
    check("落盘里残留的公诚模式会回退到默认模式（收款）",
          hidden.mode == modes.MODE_RECEIPT, hidden.mode)
    hidden.close()
    # 临时恢复公诚，供本文件后续的向导/导出断言使用
    modes.HIDDEN_MODES = ()

    w = gui_mod.MainWindow(with_desktop=False)
    w.setAttribute(Qt.WA_DontShowOnScreen, True)
    w.show()

    # ------------------------------------------------------------------ A
    group("A. 顶栏业务模式（下拉框，2026-10-14 由分段按钮改来）")
    labels = [w.mode_combo.itemText(i) for i in range(w.mode_combo.count())]
    check("顶栏是**下拉框**、有 %d 项（公诚 / 收款 / 资金归集 / 金额配平 / 税金）"
          % len(modes.MODES),
          type(w.mode_combo).__name__ == "QComboBox"
          and len(labels) == len(modes.MODES), str(labels))
    check("下拉项文字 = 模式名", labels == [t for _k, t in modes.MODES], str(labels))
    check("每项挂了模式键（切换时靠它认模式，不靠下标）",
          [w.mode_combo.itemData(i) for i in range(len(modes.MODES))]
          == [k for k, _t in modes.MODES],
          str([w.mode_combo.itemData(i) for i in range(w.mode_combo.count())]))
    check("当前选中项 = 当前模式（公诚）",
          w.mode_combo.currentIndex() == 0 and w.mode == modes.MODE_GONGCHENG, w.mode)
    check("默认公诚模式", w.mode == modes.MODE_GONGCHENG, w.mode)
    check("未载入时统计胶囊**整块收起**（空文本会留个空白小壳，像界面坏了）",
          not w.lbl_stats.isVisible())
    check("公诚模式：导航可见", not w.nav.isHidden())
    check("公诚模式：导出按钮可见", not w.btn_export.isHidden())
    check("公诚模式：当前页是向导页",
          w.stack.currentWidget() is w.wizard,
          type(w.stack.currentWidget()).__name__)
    check("公诚模式：窗口标题就是程序名、没有模式后缀（三种模式一律如此）",
          w.windowTitle() == version.DISPLAY_NAME, w.windowTitle())

    # 造一个假结果，验证切模式会清掉它
    w.result = object()
    w._on_mode_changed(mode_index(w, modes.MODE_RECEIPT))
    check("切到收款模式", w.mode == modes.MODE_RECEIPT, w.mode)
    check("收款模式：导航隐藏", w.nav.isHidden())
    check("收款模式：导出按钮隐藏", w.btn_export.isHidden())
    check("收款模式：当前页是收款对照页",
          w.stack.currentWidget() is w.receipt,
          type(w.stack.currentWidget()).__name__)
    # ⚠️ 配对模式的标题**不带模式后缀**（2026-10-14 用户要求）：以前是
    # "程序名　·　模式名"，而公诚模式只有程序名 —— 同一个程序两种标题形态，
    # 任务栏/Alt+Tab 里看着不一致。模式本来就在顶栏下拉框里写着。
    check("收款模式：窗口标题仍只是程序名（与公诚模式一致，无后缀）",
          w.windowTitle() == version.DISPLAY_NAME, w.windowTitle())
    check("切模式会清空旧结果（两种口径不能混用）", w.result is None)
    check("切模式后下拉框选中态跟着走（收款项）",
          w.mode_combo.currentIndex() == mode_index(w, modes.MODE_RECEIPT),
          str(w.mode_combo.currentIndex()))
    check("切模式后提示重新选文件", "尚未选择文件" in w.lbl_file.text(), w.lbl_file.text())
    check("模式已落盘", appsettings.load().get("mode") == modes.MODE_RECEIPT,
          str(appsettings.load().get("mode")))

    # 真·用下拉框切（走 currentIndexChanged，而不是直接调方法）
    pooling_idx = mode_index(w, modes.MODE_POOLING)
    w.mode_combo.setCurrentIndex(pooling_idx)
    check("用下拉框切到资金归集：模式与页面都跟上",
          w.mode == modes.MODE_POOLING and w.stack.currentWidget() is w.pooling, w.mode)
    check("  同一下标不会重复触发（选中项已是它就直接返回）",
          w.mode_combo.currentIndex() == pooling_idx)
    # 跑批期间锁住模式：切不动，也不会把正在跑的批次结果清掉
    w._auto_worker = object()                 # 假装有个后台任务在跑
    w.mode_combo.setCurrentIndex(0)
    check("跑批期间切不动模式（下拉框会自己弹回）",
          w.mode == modes.MODE_POOLING
          and w.mode_combo.currentIndex() == pooling_idx,
          "%s / %s" % (w.mode, w.mode_combo.currentIndex()))
    w._auto_worker = None

    w._on_mode_changed(mode_index(w, modes.MODE_GONGCHENG))
    check("切回公诚模式复原（导航可见、回到向导页）",
          not w.nav.isHidden() and w.stack.currentWidget() is w.wizard)
    check("切回后下拉框与落盘都复原",
          w.mode_combo.currentIndex() == 0
          and appsettings.load().get("mode") == modes.MODE_GONGCHENG)

    # 下拉项的三态配色（用户 2026-10-14：「下拉选项要更美观，鼠标划到某个模式要有悬浮效果」）。
    # ⚠️ 这里只断言**样式表结构**：真实配色（浅蓝选中 / 灰底悬浮 / 白底常态）用像素采样验，
    #    但**离屏平台渲染不出弹层**（实测全黑、行高也不生效），所以那部分放在真实平台的
    #    `scripts/capture_pages.py` 里验并留图（13_业务模式下拉展开.png）。
    qss = theme.QSS
    check("下拉项有独立样式（高度/内边距/圆角）",
          "QComboBox QAbstractItemView::item {" in qss)
    check("有悬浮规则 :hover", "QAbstractItemView::item:hover" in qss)
    check("有选中规则 :selected —— 一旦给 ::item 写了样式，Qt 就不再认 "
          "selection-background-color，当前项会变成「只有蓝字没底色」",
          "QAbstractItemView::item:selected" in qss)
    # ⚠️ 顺序也是行为的一部分：`:hover` 必须写在 `:selected` 之前，
    #    这样"选中项被划过"时仍是蓝底（一眼看出当前模式），划过别的项才是灰底。
    check("样式表里 :hover 规则排在 :selected 之前（选中项被划过仍然保持蓝底）",
          qss.find("QAbstractItemView::item:hover")
          < qss.find("QAbstractItemView::item:selected"))

    # ------------------------------------------------- 按钮点击反馈（2026-10-16 用户要求
    # 「所有模式下的按钮点击都要有效果反馈」）：每个自定义按钮样式都必须有 :pressed。
    # ⚠️ 漏一个就是"点下去毫无变化"的按钮；`#segTab`/`#pinButton` 原来正是只有 hover/checked。
    for name in ("QPushButton:pressed", "QPushButton#goButton:pressed",
                 "QPushButton#bigButton:pressed", "QPushButton#segTab:pressed",
                 "QPushButton#pinButton:pressed", "QPushButton#primaryButton:pressed"):
        check("按下态样式存在：%s" % name, name + " {" in qss)
    check("「选中 + 按下」单独写（否则被 :checked 的蓝底盖住、按下去看不出变化）",
          "QPushButton#segTab:checked:pressed {" in qss
          and "QPushButton#pinButton:checked:pressed {" in qss)
    check("所有按钮统一手型光标（鼠标移上去就反馈「这里能点」）",
          all(b.cursor().shape() == Qt.PointingHandCursor
              for b in w.findChildren(QPushButton)),
          str([b.text() for b in w.findChildren(QPushButton)
               if b.cursor().shape() != Qt.PointingHandCursor][:5]))

    # ------------------------------------------------------------------ A2
    # 自动填单版专有控件。2026-10-14 用户问「对准网页按钮功能哪去了」——
    # 界面本身没问题，是当时的**验收截图**跑的是普通版路径（不建这个按钮），
    # 拿一张不是被验收对象的图去验收，才让人以为按钮没了。
    # 这里把两件事都钉住：① 自动填单版必须看得到它；② 顶栏不许把右侧按钮挤出可视区。
    group("A2. 自动填单版专有控件（与截图口径一致）")
    version.AUTO_VARIANT = True
    w2 = gui_mod.MainWindow(with_desktop=False)
    w2.setAttribute(Qt.WA_DontShowOnScreen, True)
    w2.show()
    app.processEvents()
    check("自动填单版：顶栏有「对准网页」且可见", 
          hasattr(w2, "btn_calibrate") and w2.btn_calibrate.isVisible())
    check("  带说明用的 tooltip（不是空壳按钮）", bool(w2.btn_calibrate.toolTip()))
    check("  窗口标题 = 自动填单版程序名（无模式后缀）",
          w2.windowTitle() == version.AUTO_DISPLAY_NAME, w2.windowTitle())
    w2._on_mode_changed(mode_index(w2, modes.MODE_POOLING))
    check("  切到资金归集模式后标题**依然没有后缀**",
          w2.windowTitle() == version.AUTO_DISPLAY_NAME, w2.windowTitle())
    check("普通版窗口确实没有它（刻意只在自动填单版出现）",
          not hasattr(w, "btn_calibrate"))

    # ⚠️ 这条守的是"按钮被挤出可视区"：QLabel 的最小宽**就是整串文字的宽度**，
    #    文件名一长，顶栏总最小宽超过窗口，右侧按钮就会被顶出去（Qt 宁可溢出也不压它）。
    w2.resize(w2.minimumWidth(), 700)
    w2._set_file_label("清账管理全部导出 (4) - 副本 - 2026年10月 - 最终确认版.xlsx")
    app.processEvents()
    bar = w2.btn_open.parent()
    right = w2.btn_calibrate.geometry().x() + w2.btn_calibrate.width()
    check("超长文件名下「对准网页」仍留在可视区内",
          right <= bar.width(), "右缘 %d > 顶栏宽 %d" % (right, bar.width()))
    check("  文件名超长时中间省略（不撑破布局）",
          "…" in w2.lbl_file.text() or len(w2.lbl_file.text()) < 30, w2.lbl_file.text())
    w2.close()
    version.AUTO_VARIANT = False

    # ------------------------------------------------------------------ B
    group("B. 收款页：左右对照（真实数据）")
    if not os.path.isfile(SOURCE):
        print("  （跳过：未找到收款源文件 %s）" % SOURCE)
    else:
        w._on_mode_changed(mode_index(w, modes.MODE_RECEIPT))
        r = result()
        w._on_pair_loaded(r)
        page = w.receipt
        n = len(r.pairs)
        check("配对数 = 45", n == 45, str(n))
        check("左表行数 = 配对数", page.left.table.rowCount() == n,
              str(page.left.table.rowCount()))
        check("右表行数 = 配对数", page.right.table.rowCount() == n,
              str(page.right.table.rowCount()))

        seq_l = [page.left.table.item(i, 0).text() for i in range(n)]
        seq_r = [page.right.table.item(i, 0).text() for i in range(n)]
        check("左表序号 = 1..N", seq_l == [str(i + 1) for i in range(n)], str(seq_l[:5]))
        check("左右序号逐行严格对应", seq_l == seq_r)

        amt_ok, sign_ok = [], []
        for i, p in enumerate(r.pairs):
            lt = page.left.table.item(i, 2).text().replace(",", "")
            rt = page.right.table.item(i, 2).text().replace(",", "")
            if lt != f"{p.amount:.2f}" or abs(float(rt)) != abs(float(lt)):
                amt_ok.append(i)
            if float(lt) <= 0 or float(rt) >= 0:
                sign_ok.append(i)
        check("每行左正右负、绝对值相等", not amt_ok and not sign_ok,
              "金额 %s / 符号 %s" % (amt_ok[:3], sign_ok[:3]))

        # 两个复制按钮（2026-10-14 加）：手工兜底，取值与自动填单同源
        check("复制按钮上带条数",
              page.btn_copy_sa.text() == "复制 SA 凭证号（%d）" % n
              and page.btn_copy_zr.text() == "复制 ZR 文本（%d）" % n,
              "%s / %s" % (page.btn_copy_sa.text(), page.btn_copy_zr.text()))
        page.spin_start.setValue(1)
        QGuiApplication.clipboard().clear()
        QTest.mouseClick(page.btn_copy_sa, Qt.LeftButton)
        check("「复制 SA 凭证号」= 各对 SA 凭证号（一条一行）",
              QGuiApplication.clipboard().text()
              == "\n".join(p.sa.voucher_no for p in r.pairs),
              repr(QGuiApplication.clipboard().text()[:40]))
        QGuiApplication.clipboard().clear()
        QTest.mouseClick(page.btn_copy_zr, Qt.LeftButton)
        check("「复制 ZR 文本」= 各对 ZR 文本（与自动填单同源）",
              QGuiApplication.clipboard().text()
              == "\n".join(p.zr_text for p in r.pairs),
              repr(QGuiApplication.clipboard().text()[:40]))
        page.spin_start.setValue(3)          # 从第 3 对起 → 复制范围跟着缩
        check("复制范围跟着「起始序号」走",
              page.btn_copy_sa.text() == "复制 SA 凭证号（%d）" % (n - 2),
              page.btn_copy_sa.text())
        QGuiApplication.clipboard().clear()
        QTest.mouseClick(page.btn_copy_zr, Qt.LeftButton)
        check("  从第 3 对起复制的就是第 3 对往后的文本",
              QGuiApplication.clipboard().text()
              == "\n".join(p.zr_text for p in r.pairs if p.index >= 3))
        page.spin_start.setValue(1)

        check("状态列初始为空",
              all(page.left.table.item(i, 5).text() == "" for i in range(n)))
        check("汇总标签含「共 45 对」", "共 45 对" in page.lbl_head.text(),
              page.lbl_head.text())
        check("摘要含收款/付款拆分", "收款 45" in page.lbl_summary.text(),
              page.lbl_summary.text())
        check("未匹配提示列出银行账 5 条", "银行账 5 条" in page.lbl_unmatched.text(),
              page.lbl_unmatched.text())
        check("  有未匹配 → 那一行显示出来", page.lbl_unmatched.isVisible())
        check("文本列已填充",
              bool(page.left.table.item(0, 4).text())
              and bool(page.right.table.item(0, 3).text()))
        check("ZR 文本框挂 tooltip（很长看不全）",
              bool(page.right.table.item(0, 3).toolTip()))
        check("多解行有提醒 tooltip",
              any(page.left.table.item(i, 0).toolTip() for i in range(n)))

        # ------------------------------------------------------------------ C
        group("C. 批量档位")
        check("默认档位 10", page.batch_size() == 10, str(page.batch_size()))
        page.batch_group.button(20).setChecked(True)
        page._on_batch_changed(20)
        check("切到 20", page.batch_size() == 20, str(page.batch_size()))
        check("进度文案按档位算批数（45 → 3 批）",
              "3 批" in page.lbl_progress.text(), page.lbl_progress.text())
        page.batch_group.button(0).setChecked(True)
        page._on_batch_changed(0)
        check("「全部」档位 = 0（不分批）", page.batch_size() == 0)
        check("全部档位 → 1 批", "1 批" in page.lbl_progress.text(),
              page.lbl_progress.text())

        # ------------------------------------------------------------------ C2
        group("C2. 起始序号（2026-10-12 加）")
        check("起始序号控件存在且范围 = 1..45",
              page.spin_start.minimum() == 1 and page.spin_start.maximum() == n,
              "%s..%s" % (page.spin_start.minimum(), page.spin_start.maximum()))
        check("起始序号默认 1", page.start_index() == 1, str(page.start_index()))
        page.batch_group.button(10).setChecked(True)
        page.spin_start.setValue(11)
        check("起始序号改成 11 → 进度按 35 对算批数（4 批）",
              "本次从第 11 对起共 35 对" in page.lbl_progress.text()
              and "4 批" in page.lbl_progress.text(), page.lbl_progress.text())

        # 正式程序**只做清账**，没有试跑档（2026-10-13 用户要求去掉）
        check("界面上已经没有「试跑」这个勾选框", not hasattr(page, "chk_dry"))
        check("主按钮只有「开始自动填单清账」这一种文案",
              page.btn_run.text() == "开始自动填单清账", page.btn_run.text())
        check("按钮提示里写明只做清账、且判据是表尾金额对账",
              "全选" in page.btn_run.toolTip() and "金额对账" in page.btn_run.toolTip()
              and "试跑" not in page.btn_run.toolTip(), page.btn_run.toolTip())

        got = []
        page.run_requested.connect(lambda *a: got.append(a))
        page._on_run_clicked()
        check("run_requested 带三个参数（档位, 起始序号, 每批间隔确认）",
              got and got[-1] == (10, 11, True), str(got))

        # ------------------------------------------------------------------ C3
        group("C3. 每批间隔确认：等你点「下一批」/ 全程自动")
        check("勾选框文字是「每批间隔确认」", page.chk_step.text() == "每批间隔确认",
              page.chk_step.text())
        check("默认勾上（每批停下等你确认）", page.chk_step.isChecked() and page.step_mode())
        check("进度文案标注「每批间隔确认」", "每批间隔确认" in page.lbl_progress.text(),
              page.lbl_progress.text())
        check("没在等待时「开始下一批」不可点", not page.btn_next.isEnabled())
        nxt = []
        page.next_requested.connect(lambda: nxt.append(1))
        page.btn_next.click()
        check("没在等待时点它也不发信号（防误触发）", not nxt)
        page.set_waiting(True, 2, 5)
        check("set_waiting(True) → 按钮可点且带批号进度",
              page.btn_next.isEnabled() and "2/5" in page.btn_next.text(),
              page.btn_next.text())
        check("  等待时进度条给出明确指引",
              "开始下一批" in page.lbl_progress.text(), page.lbl_progress.text())
        page.btn_next.click()
        check("点「开始下一批」→ 发 next_requested", bool(nxt))
        check("  点完按钮自己变回灰、进度文案复原",
              not page.btn_next.isEnabled() and "本次从第" in page.lbl_progress.text(),
              page.lbl_progress.text())
        page.chk_step.setChecked(False)
        check("取消勾选 → step_mode() 变 False（全程自动）", not page.step_mode())
        check("  自动档下按钮提示写明「批与批之间不停」",
              "不停" in page.btn_run.toolTip(), page.btn_run.toolTip())
        check("  进度文案跟着变成「批间自动继续」",
              "批间自动继续" in page.lbl_progress.text(), page.lbl_progress.text())
        page._on_run_clicked()
        check("  信号第 3 个参数跟着变 False", got and got[-1][2] is False, str(got[-1]))
        page.chk_step.setChecked(True)
        page.spin_start.setValue(1)
        page.batch_group.button(10).setChecked(True)
        check("恢复默认：每批间隔确认 ✓ 档位 10 ✓ 起始序号 1",
              page.step_mode() and page.batch_size() == 10 and page.start_index() == 1)

        # ------------------------------------------------------------------ D
        group("D. 已清账标记")
        page.mark_cleared([1, 2, 3])
        check("左表状态列已标记",
              all(pair_page.STATUS_CLEARED in page.left.table.item(i, 5).text()
                  for i in (0, 1, 2)))
        check("右表状态列同时标记",
              all(pair_page.STATUS_CLEARED in page.right.table.item(i, 4).text()
                  for i in (0, 1, 2)))
        check("未标记的行仍为空",
              page.left.table.item(3, 5).text() == "")
        check("进度显示已清账 3 对", "已清账 3 / 45" in page.lbl_progress.text(),
              page.lbl_progress.text())
        check("统计栏同步（已清账 3 对）", "已清账 3 对" in w.lbl_stats.text(),
              w.lbl_stats.text())

        # 重新载入同一份数据 → 清账标记归零
        w._on_pair_loaded(result())
        check("重新载入后清账标记归零",
              w.receipt.left.table.item(0, 5).text() == ""
              and not w.receipt.cleared_set())

        # ------------------------------------------------------------------ E
        group("E. 交互细节")
        check("表格只读（不可编辑）",
              page.left.table.editTriggers() == QAbstractItemView.NoEditTriggers)
        # ⚠️ 这条盯的是一次真事故：重写本文件时漏了 `root.addWidget(self.table, 1)`，
        #    表格没进布局 → parent 为 None、界面上整块空白，而 rowCount()/item()
        #    全部照常 —— 单测全绿、界面全空。所以必须断言"show 之后真的可见"。
        check("表格真的进了布局（show 之后必须可见）",
              page.left.table.isVisible() and page.right.table.isVisible())
        check("表格的 parent 是所在卡片",
              page.left.table.parentWidget() is page.left
              and page.right.table.parentWidget() is page.right)
        sb_l = page.left.table.verticalScrollBar()
        sb_r = page.right.table.verticalScrollBar()
        if sb_l.maximum() > 0:
            # ⚠️ 2026-10-16 起滚动条是**按像素**的（ScrollPerPixel），同步按「对」对齐 ——
            # 所以断言不能再看"两边滚动条值相等"，要看"两侧顶部落在同一对"。
            sb_l.setValue(5 * page.ROW_H)
            app.processEvents()
            check("左表滚动 → 右表跟随到同一对",
                  page.left.table.rowAt(0) == page.right.table.rowAt(0),
                  "左 %s / 右 %s" % (page.left.table.rowAt(0),
                                     page.right.table.rowAt(0)))
        else:
            # offscreen 平台表格没有实际滚动范围，改验证同步逻辑本身
            page._sync_scroll(page.right.table, 0)
            check("滚动同步逻辑可用（offscreen 下无滚动范围，只验逻辑）", True)
        page.set_running(True)
        check("运行中：主按钮禁用、停止可用",
              not page.btn_run.isEnabled() and page.btn_cancel.isEnabled())
        check("运行中：档位按钮禁用",
              all(not b.isEnabled() for b in page.batch_group.buttons()))
        check("运行中：起始序号与「每批间隔确认」都禁用",
              not page.spin_start.isEnabled() and not page.chk_step.isEnabled())
        page.set_running(False)
        check("结束后：主按钮恢复可用", page.btn_run.isEnabled())
        check("结束后：起始序号与「每批间隔确认」恢复可用",
              page.spin_start.isEnabled() and page.chk_step.isEnabled())
        check("日志可写可清",
              (page.append_log("test"), "test" in page.log.toPlainText(),
               page.clear_log(), page.log.toPlainText() == "")[-1])

    # ------------------------------------------------------------------ F
    group("F. 引擎分发（load 按模式选引擎）")

    import pooling_engine as pooling_mod
    import receipt_engine as receipt_mod

    calls = []
    w._run_background = lambda fn, ok, err: calls.append(fn)
    n_visible = w.mode_combo.count()
    for idx in range(n_visible):
        w._on_mode_changed(idx)
        w.load("dummy.xlsx")
    check("每个可见模式各派一次后台任务（%d 项）" % n_visible,
          len(calls) == n_visible, str(len(calls)))
    check("切模式后结果清空（口径不同，旧结果作废）", w.pair_result is None)

    def run_lambda(key, mod_name, attr, stub):
        """切到 key 模式、load 一次，然后执行派出去的后台函数（引擎换成桩）。"""
        import importlib
        mod = importlib.import_module(mod_name)
        w._on_mode_changed(mode_index(w, key))
        w.load("dummy.xlsx")
        orig = getattr(mod, attr)
        setattr(mod, attr, stub)
        try:
            calls[-1]()
        finally:
            setattr(mod, attr, orig)

    seen = []
    run_lambda(modes.MODE_POOLING, "pooling_engine", "analyze_pooling",
               lambda p, sheet=None: seen.append(p))
    check("资金归集模式走 pooling_engine.analyze_pooling", seen == ["dummy.xlsx"], str(seen))
    seen2 = []
    run_lambda(modes.MODE_RECEIPT, "receipt_engine", "analyze_receipt",
               lambda p, sheet=None: seen2.append(p))
    check("收款模式走 receipt_engine.analyze_receipt", seen2 == ["dummy.xlsx"], str(seen2))
    seen3 = []
    run_lambda(modes.MODE_RECEIPT_M2O, "receipt_m2o_engine", "analyze_m2o",
               lambda p, sheet=None: seen3.append(p))
    check("多对一模式走 receipt_m2o_engine.analyze_m2o", seen3 == ["dummy.xlsx"], str(seen3))

    w._on_mode_changed(mode_index(w, modes.MODE_POOLING))
    check("资金归集模式 → 当前配对页是 PoolingPage",
          isinstance(w._pair_page(), pair_page.PoolingPage))
    check("  页面绑的是 POOLING_SPEC", w._pair_page().spec is pair_page.POOLING_SPEC)
    w._on_mode_changed(mode_index(w, modes.MODE_RECEIPT))
    check("收款模式 → 当前配对页是 ReceiptPage",
          isinstance(w._pair_page(), pair_page.ReceiptPage))
    check("  页面绑的是 RECEIPT_SPEC", w._pair_page().spec is pair_page.RECEIPT_SPEC)
    w._on_mode_changed(mode_index(w, modes.MODE_RECEIPT_M2O))
    check("多对一模式 → 当前配对页是 ReceiptM2OPage",
          isinstance(w._pair_page(), pair_page.ReceiptM2OPage))
    check("  页面绑的是 RECEIPT_M2O_SPEC",
          w._pair_page().spec is pair_page.RECEIPT_M2O_SPEC)

    # ------------------------------------------------------------------ G
    group("G. 资金归集页（PoolingPage）")
    psrc = os.environ.get(
        "QZ_POOLING_XLSX", os.path.join(WORKSPACE, "清账管理全部导出 (4).xlsx"))
    if not os.path.isfile(psrc):
        print("  跳过：未找到资金归集源文件 %s" % psrc)
    else:
        w._on_mode_changed(mode_index(w, modes.MODE_POOLING))
        pr = pooling_mod.analyze_pooling(psrc)
        w._on_pair_loaded(pr)
        page = w.pooling
        n = len(pr.pairs)
        heads_l = [page.left.table.horizontalHeaderItem(i).text()
                   for i in range(page.left.table.columnCount())]
        check("标题含「资金归集对账清账」",
              "资金归集对账清账" in page.lbl_head.text(), page.lbl_head.text())
        check("左表多一列「方向」（归集 / 下拨）", "方向" in heads_l, str(heads_l))
        check("  方向列填的是归集或下拨",
              page.left.table.item(0, 3).text() in ("归集", "下拨"),
              page.left.table.item(0, 3).text())
        check("左右两表行数都 = 配对数",
              page.left.table.rowCount() == n and page.right.table.rowCount() == n)
        check("左右序号逐行严格对应",
              [page.left.table.item(i, 0).text() for i in range(n)]
              == [page.right.table.item(i, 0).text() for i in range(n)])
        # ⚠️ 扫全表：这份数据前 60 行清一色是归集（负号），下拨（正号）在后面
        amts = [page.left.table.item(i, 2).text() for i in range(n)]
        r_amts = [page.right.table.item(i, 2).text() for i in range(n)]
        check("左表金额显示**真实符号**（归集是负号，不能抹掉）",
              any(a.startswith("-") for a in amts) and any(not a.startswith("-")
                                                           for a in amts),
              str(amts[:4]))
        check("  左右同行的符号相反（一正一负）",
              all((a.startswith("-")) != (b.startswith("-"))
                  for a, b in zip(amts, r_amts)),
              str(list(zip(amts[:3], r_amts[:3]))))
        check("摘要含归集/下拨拆分",
              "归集 %d · 下拨 %d" % (pr.stats["collect"], pr.stats["disburse"])
              in page.lbl_summary.text(), page.lbl_summary.text())
        # 2026-10-19：胶囊只放关键数，归集/下拨拆分移进 tooltip（窄窗口不再被切）
        check("统计栏同样拆分归集/下拨（tooltip 里看全）",
              "归集 %d · 下拨 %d" % (pr.stats["collect"], pr.stats["disburse"])
              in w.lbl_stats.toolTip(), w.lbl_stats.toolTip())
        check("主按钮可用（有配对就能跑）", page.btn_run.isEnabled())
        check("有数据时执行参数控件都可用",
              page.spin_start.isEnabled() and page.chk_step.isEnabled()
              and all(b.isEnabled() for b in page.batch_group.buttons()))
        check("全部配上时「未匹配」那一行**收起**（没有要注意的事就不占地方）",
              not page.lbl_unmatched.isVisible() and page.lbl_unmatched.text() == "",
              repr(page.lbl_unmatched.text()))
        check("资金归集页的表格同样在布局里（可见、有 parent）",
              page.left.table.isVisible() and page.right.table.isVisible()
              and page.left.table.parentWidget() is page.left)
        page.mark_cleared([1, 2])
        check("标记已清账后统计跟着走", "已清账 2 对" in w.lbl_stats.text(),
              w.lbl_stats.text())
        w._on_mode_changed(mode_index(w, modes.MODE_RECEIPT))
        w._on_mode_changed(mode_index(w, modes.MODE_POOLING))
        check("切走再切回来：页面已清空（提示重新选文件）",
              page.left.table.rowCount() == 0 and page.right.table.rowCount() == 0)
        check("  空状态给出下一步指引（点左上「选择 Excel」）",
              "尚未选择文件" in page.lbl_summary.text()
              and "选择 Excel" in page.lbl_summary.text(), page.lbl_summary.text())
        check("  空状态下「未匹配」行也是收起的", not page.lbl_unmatched.isVisible())
        check("  空状态下执行参数都不可点（点了没反应 = 纯噪音）",
              not page.btn_run.isEnabled() and not page.spin_start.isEnabled()
              and not page.chk_step.isEnabled()
              and all(not b.isEnabled() for b in page.batch_group.buttons()))
        # 禁用必须**看得出来**：只写 `:disabled` 时选中态那颗会被 `:checked` 的白字压住，
        # 渲染出来还是蓝底白字 —— 看着完全能点、点下去没反应（截图放大才发现的）。
        app.processEvents()
        check("  禁用时选中的档位按钮变成淡蓝（不是品牌蓝，看着就知道点不动）",
              dominant_color(page.batch_group.buttons()[0]) == "#b5c7f7",
              dominant_color(page.batch_group.buttons()[0]))

    # ------------------------------------------------------------------ H
    group("H. 金额配平快捷模式页（BalancePage，2026-10-15 加）")
    if not os.path.isfile(BALANCE_SOURCE):
        print("  （跳过：未找到源文件 %s）" % BALANCE_SOURCE)
    else:
        import balance_engine as bx
        w._on_mode_changed(mode_index(w, modes.MODE_BALANCE))
        check("下拉里的「金额配平快捷模式」选中后 w.mode 跟上",
              w.mode == modes.MODE_BALANCE, w.mode)
        check("  当前页是 BalancePage（与另两个配对模式共用一份实现）",
              type(w._pair_page()).__name__ == "BalancePage",
              type(w._pair_page()).__name__)
        rb = bx.analyze_balance(BALANCE_SOURCE)
        w._on_pair_loaded(rb)
        page = w.balance
        n = len(rb.pairs)
        # 🔴 用户 2026-10-16：「配平」类挪到「仅配平，需核对」页后，**配对结果页不再显示
        #    配平类的数据**；**并且**把"银行账文本在整表里重复、本页覆盖不全（网页会多命中）"
        #    的对也搬过去 —— 这样本页的文本覆盖一定完整，网页搜出的条数 == 本页对数。
        main_base = [p for p in rb.pairs if p.kind != bx.KIND_BALANCE]
        _clean, _dup = bx.split_dup_text(main_base)
        main_pairs = _clean
        risky_idx = {p.index for p in _dup}
        only_pairs = [p for p in rb.pairs if p.kind == bx.KIND_BALANCE] + _dup
        check("配对数 = 1558", n == 1558, str(n))
        check("配对结果页 = 收款 + 保证金 里「覆盖完整」的 %d 对（搬走 %d 对，配平类 %d 对）"
              % (len(main_pairs), len(_dup), len(rb.pairs) - len(main_base)),
              len(page._pairs()) == len(main_pairs)
              and all(p.kind != bx.KIND_BALANCE for p in page._view.pairs)
              and not (risky_idx & {p.index for p in page._pairs()})
              and len(main_pairs) + len(only_pairs) == n,
              "%d / %d" % (len(page._pairs()), len(main_pairs)))
        check("  🔴 本页**条数自洽**：网页按「文本」命中行数 == 本页对数（%d == %d）"
              % (page._view.stats["web_hits"], page._view.stats["web_rows"]),
              page._view.stats["web_hits"] == page._view.stats["web_rows"] == len(main_pairs),
              "%s / %s" % (page._view.stats["web_hits"], page._view.stats["web_rows"]))
        sa_rows = sum(len(p.sa_vouchers) for p in main_pairs)
        # 🔴 2026-10-16 起：**右表与左表逐行同高**（一对占几行就占几行，副行留空）——
        # 两表行数一致，滚动范围才一致，才不会"划到某些地方就错位"。
        check("左表行数 = 本页 SA 条数合计（%d > %d：一对可能占两行）"
              % (sa_rows, len(main_pairs)),
              page.left.table.rowCount() == sa_rows,
              str(page.left.table.rowCount()))
        check("右表行数 = 左表行数（逐行对齐，副行留空占位）",
              page.right.table.rowCount() == page.left.table.rowCount() == sa_rows,
              "%d / %d" % (page.right.table.rowCount(), sa_rows))
        check("  两表滚动条范围也完全一致（错位的根因就是范围不同）",
              page.left.table.verticalScrollBar().maximum()
              == page.right.table.verticalScrollBar().maximum(),
              "%d / %d" % (page.left.table.verticalScrollBar().maximum(),
                           page.right.table.verticalScrollBar().maximum()))
        heads_l = [page.left.table.horizontalHeaderItem(i).text()
                   for i in range(page.left.table.columnCount())]
        check("左表多一列「类型」（收款 / 保证金 / 配平）", "类型" in heads_l, str(heads_l))
        check("右表列头与收款页一致",
              [page.right.table.horizontalHeaderItem(i).text()
               for i in range(page.right.table.columnCount())]
              == ["序号", "凭证编号", "金额", "文本", "状态"])

        # 一对可能占两条 SA（本金 + 利息）→ 左表**拆成两行**，序号列首行写数字、
        # 副行写「↳」；右表那一行正好是两行之和（用户 2026-10-16 的口径）。
        two = [p for p in main_pairs if len(p.sa_vouchers) > 1]
        check("存在「两条 SA」的对（本金 + 利息）", len(two) > 600, str(len(two)))
        p0 = two[0]
        rows = page._left_rows_of[p0.index]
        check("两条 SA 的对在左表占**两行**", len(rows) == 2, str(rows))
        check("  首行写序号、副行写「↳」（一眼看出是一对）",
              page.left.table.item(rows[0], 0).text() == str(p0.index)
              and page.left.table.item(rows[1], 0).text() == "↳",
              "%r / %r" % (page.left.table.item(rows[0], 0).text(),
                           page.left.table.item(rows[1], 0).text()))
        check("  两行凭证号各自独立（不再用「、」挤在一格）",
              page.left.table.item(rows[0], 1).text()
              != page.left.table.item(rows[1], 1).text())
        check("  类型列：首行写配对类型、副行写角色（本金 / 利息）",
              page.left.table.item(rows[0], 3).text() == p0.kind
              and page.left.table.item(rows[1], 3).text() in ("本金", "利息"),
              "%r / %r" % (page.left.table.item(rows[0], 3).text(),
                           page.left.table.item(rows[1], 3).text()))
        r0 = page._right_row_of[p0.index]      # ⚠️ 右表行号不再等于"第几对"
        l_sum = abs(sum(_money_val(page.left.table.item(r, 2).text()) for r in rows))
        r_val = abs(_money_val(page.right.table.item(r0, 2).text()))
        check("  两行金额之和 == 右表那一行（本金 + 利息 = 本利和）",
              l_sum == r_val, "%s vs %s" % (l_sum, r_val))
        warned = [p for p in only_pairs if p.warn]
        bo0 = w.balance_only
        # ⚠️ warn（标橙）现在只出现在「仅配平，需核对」页：跨编号兜底 + 文本重复都在那一页
        check("需要留意的对（warn：跨编号兜底 / 文本重复）在「仅配平，需核对」页且标橙",
              bool(warned)
              and all(bo0.left.table.item(bo0._left_rows_of[p.index][0], 3)
                      .foreground().color().name().lower() == theme.WARNING.lower()
                      for p in warned[:20]),
              "%d 对 warn" % len(warned))
        check("  配对结果页**没有** warn 对（会多命中 / 兜底的都搬走了）",
              not any(p.warn for p in main_pairs)
              and page._view.stats["warn"] == 0,
              str(page._view.stats["warn"]))
        check("  常态的「本金 + 利息两条」**不**标橙（否则橙色满屏、提示失效）",
              page.left.table.item(rows[0], 3).foreground().color().name().lower()
              != theme.WARNING.lower(),
              page.left.table.item(rows[0], 3).foreground().color().name())

        # 摘要只统计本页真有的那几类：**不能出现「配平 0」**（它已经不在这一页了），
        # 但要写清它去哪了，否则用户看到"对数少了"会以为漏配。
        check("摘要只列本页真有的两类（收款 / 保证金），不出现「配平 0」",
              "收款" in page.lbl_summary.text()
              and "保证金" in page.lbl_summary.text()
              and "配平 0" not in page.lbl_summary.text()
              and "本页配对 %d 对" % len(main_pairs) in page.lbl_summary.text(),
              page.lbl_summary.text())
        txt = page.lbl_unmatched.text()
        check("备注行说清「本页条数自洽」+ 搬走的去了「仅配平，需核对」页 + 未匹配条数",
              page.lbl_unmatched.isVisible()
              and "与本页对数一致" in txt
              and "仅配平，需核对" in txt
              and str(len(rb.unmatched_zr)) in txt,
              txt[:110])
        check("表格在布局里（可见、有 parent）—— 丢了 addWidget 整块空白那条坑",
              page.left.table.isVisible() and page.right.table.isVisible()
              and page.left.table.parentWidget() is page.left)

        # 复制按钮：两条 SA 的对会展开成**两行**（网页左侧要一条一行地粘）
        page.spin_start.setValue(1)
        QGuiApplication.clipboard().clear()
        QTest.mouseClick(page.btn_copy_sa, Qt.LeftButton)
        want = "\n".join(x for p in main_pairs for x in p.sa_lines())
        check("「复制 SA 凭证号」= 本页每个 SA 一条一行（两条的展开两行）",
              QGuiApplication.clipboard().text() == want,
              repr(QGuiApplication.clipboard().text()[:50]))
        check("  复制的行数 > 配对数（因为有些对占两行）",
              len(want.split("\n")) > len(main_pairs),
              "%d vs %d" % (len(want.split("\n")), len(main_pairs)))
        QGuiApplication.clipboard().clear()
        QTest.mouseClick(page.btn_copy_zr, Qt.LeftButton)
        check("「复制 ZR 文本」= 本页一对一行（不含配平类）",
              QGuiApplication.clipboard().text()
              == "\n".join(p.zr_text for p in main_pairs),
              repr(QGuiApplication.clipboard().text()[:50]))

        # ---- 2026-10-16 金额配平模式：直接全部，不需要按批次执行 ----
        # 用户要求：删除该模式下的分批控件，只保留「复制 SA / ZR」+「开始自动填单清账」。
        w._switch_page(0)
        app.processEvents()
        check("金额配平模式：分批控件已隐藏（起始序号 / 批量档 / 每批间隔确认 / 下一批 / 停止）",
              page.spin_start.isHidden() and page.chk_step.isHidden()
              and all(b.isHidden() for b in page.batch_group.buttons())
              and page.btn_next.isHidden() and page.btn_cancel.isHidden())
        check("  日志与进度标签仍可见（给用户反馈）",
              not page.log.isHidden() and not page.lbl_progress.isHidden())
        check("  批量被强制成「全部一次」、每批间隔确认被强制成 False",
              page.batch_size() == 0 and not page.step_mode(),
              "size=%s step=%s" % (page.batch_size(), page.step_mode()))
        check("  进度文案不再出现「批」「每批间隔确认」等分批字眼",
              "批" not in page.lbl_progress.text()
              and "每批间隔确认" not in page.lbl_progress.text(),
              page.lbl_progress.text())
        check("「开始自动填单清账」按钮可见、可用（有数据且空闲）",
              not page.btn_run.isHidden() and page.btn_run.isEnabled()
              and page.btn_run.text() == "开始自动填单清账",
              "%s / enabled=%s" % (page.btn_run.text(), page.btn_run.isEnabled()))
        check("两个复制按钮也在，且**都排在执行按钮左边**（用户定的排布）",
              not page.btn_copy_sa.isHidden() and not page.btn_copy_zr.isHidden()
              and page.btn_copy_sa.x() < page.btn_run.x()
              and page.btn_copy_zr.x() < page.btn_run.x(),
              "复制 x=%d/%d，执行 x=%d"
              % (page.btn_copy_sa.x(), page.btn_copy_zr.x(), page.btn_run.x()))
        # 点击反馈：点了「开始自动填单清账」后按钮文案要变成「正在自动填单清账」
        page.set_running(True)
        check("运行中：「开始自动填单清账」按钮文案变成「正在自动填单清账」",
              page.btn_run.text() == "正在自动填单清账", page.btn_run.text())
        page.set_running(False)
        check("运行结束后：文案恢复",
              page.btn_run.text() == "开始自动填单清账", page.btn_run.text())
        # 金额配平模式实际运行时仍按「本页」全部一次走；_copy_pairs 不受隐藏影响。
        flat = page._copy_pairs()
        check("_copy_pairs 取到本页全部对（直接全部）",
              len(flat) == len(main_pairs) and flat[0].index == main_pairs[0].index,
              "%d vs %d" % (len(flat), len(main_pairs)))
        # ⚠️ 期望值必须是 **Σ|每一条 SA|**：一对可能有两条 SA（本金 + 利息），
        #    只按首条算会少算利息（实测 (7) 少 279.42），表尾金额对账必然对不上。
        sa_exp, zr_exp = page.batch_expect(flat)
        sa_total = sum((abs(v.amount) for p in flat for v in p.sa_vouchers
                       if v.amount is not None), Decimal("0"))
        zr_total = sum((abs(p.zr.abs_amount) for p in flat), Decimal("0"))
        check("期望值按「所有 SA 条」累加（与本页合计一致）",
              sa_exp == sa_total and zr_exp == zr_total and sa_exp > 0,
              "%s / %s（本页合计 %s / %s）" % (sa_exp, zr_exp, sa_total, zr_total))
        check("  只算首条会少算利息（证明这个覆盖是必须的）",
              sa_total != sum((abs(p.sa.abs_amount) for p in flat), Decimal("0")),
              "差 %s" % (sa_total - sum((abs(p.sa.abs_amount) for p in flat),
                                        Decimal("0"))))
        check("「仅配平，需核对」页同样只保留运行按钮 + 复制按钮（分批控件隐藏）",
              not w.balance_only.btn_run.isHidden()
              and not w.balance_only.btn_copy_sa.isHidden()
              and w.balance_only.spin_start.isHidden()
              and w.balance_only.btn_next.isHidden())
        check("顶栏统计胶囊恢复显示（本页进度：配对 / 未匹配 / 已清账）",
              not w.lbl_stats.isHidden() and "已清账" in w.lbl_stats.text(),
              repr(w.lbl_stats.text()))
        check("  胶囊只放关键数，分类拆分进 tooltip（1080 宽不再被切）",
              "（收款" not in w.lbl_stats.text()
              and "（收款" in w.lbl_stats.toolTip(),
              "%s / %s" % (w.lbl_stats.text(), w.lbl_stats.toolTip()))
        check("  摘要与说明条用了新的视觉角色（summary / noteStrip）",
              page.lbl_summary.property("role") == "summary"
              and page.lbl_unmatched.property("role") == "noteStrip")
        # ⚠️ 用户 2026-10-15 指出：「左边两条（本金+利息）= 右边一条，两个数字
        # 怎么可能是同一个」—— 按钮上的数字必须是**实际行数**，不是对数。
        sa_rows = len([x for x in want.split("\n") if x])
        check("复制按钮上的数字 = 实际行数（SA %d > ZR %d，不是对数）"
              % (sa_rows, len(main_pairs)),
              page.btn_copy_sa.text() == "复制 SA 凭证号（%d）" % sa_rows
              and page.btn_copy_zr.text() == "复制 ZR 文本（%d）" % len(main_pairs),
              "%s / %s" % (page.btn_copy_sa.text(), page.btn_copy_zr.text()))
        check("  左多右少的差 = 两条 SA 的对数",
              sa_rows - len(main_pairs) == len(two),
              "%d - %d vs %d" % (sa_rows, len(main_pairs), len(two)))
        # 胶囊文案在「恢复自动化」那段已经断言过（现在是有内容的），这里只补一句口径
        check("顶栏胶囊里的对数是**全量**口径（分页不影响它）",
              "配对 1558 对" in w.lbl_stats.text()
              and "已清账 0 对" in w.lbl_stats.text(),
              repr(w.lbl_stats.text()))

        # ---- 未匹配清单页（用户 2026-10-15：这个模式下也要能看未匹配）----
        check("导航栏可见，文字改成「配对结果 / 仅配平，需核对 / 未匹配清单」（三项都在）",
              not w.nav.isHidden()
              and [w.nav_group.button(i).text() for i in range(3)]
              == ["配对结果", "仅配平，需核对", "未匹配清单"]
              and all(w.nav_group.button(i).isVisible() for i in range(3)),
              str([w.nav_group.button(i).text() for i in range(3)]))
        w._switch_page(2)
        check("点「未匹配清单」切到未匹配页", w.stack.currentWidget() is w.unmatched)
        check("  两个页签的条数与本模式一致",
              w.unmatched.tabs.tabText(0) == "银行账 ZR（%d）" % len(rb.unmatched_zr)
              and w.unmatched.tabs.tabText(1) == "企业账 SA（%d）" % len(rb.unmatched_sa),
              "%s / %s" % (w.unmatched.tabs.tabText(0), w.unmatched.tabs.tabText(1)))
        check("  未匹配表真的有行（ZR %d 行 / SA %d 行）"
              % (len(rb.unmatched_zr), len(rb.unmatched_sa)),
              w.unmatched.tbl_zr.rowCount() == len(rb.unmatched_zr)
              and w.unmatched.tbl_sa.rowCount() == len(rb.unmatched_sa))
        check("  每条都写了未匹配原因",
              bool(w.unmatched.tbl_zr.item(0, 6).text())
              and bool(w.unmatched.tbl_sa.item(0, 6).text()))
        w._switch_page(0)
        check("点回「配对结果」切回配平页", w.stack.currentWidget() is page)
        w._on_mode_changed(mode_index(w, modes.MODE_GONGCHENG))
        check("切回公诚模式：导航可见且按钮文字复原",
              not w.nav.isHidden() and w.nav_group.button(0).text() == "配对向导"
              and w.nav_group.button(1).text() == "全部配对"
              and not w.nav_group.button(2).isHidden(),
              str([w.nav_group.button(i).text() for i in range(3)]))
        w._on_mode_changed(mode_index(w, modes.MODE_BALANCE))
        check("切走再切回：页面已清空（提示重新选文件）",
              page.left.table.rowCount() == 0
              and "尚未选择文件" in page.lbl_summary.text(), page.lbl_summary.text())

        # ---- 「仅配平」页（用户 2026-10-16：把「配平」类型单独开一页，
        #      按钮排在「配对结果」右边，界面与按钮功能和配对结果页一样）
        # ⚠️ 上面刚做过"切走再切回 → 页面清空"，这里必须**重新载入**再验数据
        w._on_pair_loaded(rb)
        app.processEvents()
        check("金额配平模式下导航是三项：配对结果 / 仅配平，需核对 / 未匹配清单",
              [w.nav_group.button(i).text() for i in range(3)]
              == ["配对结果", "仅配平，需核对", "未匹配清单"]
              and all(w.nav_group.button(i).isVisible() for i in range(3)),
              str([w.nav_group.button(i).text() for i in range(3)]))
        bo = w.balance_only
        only = only_pairs
        check("「仅配平，需核对」页 = 配平类 + 文本覆盖不全的对（%d 对 = %d + %d）"
              % (len(only), len(only_pairs) - len(_dup), len(_dup)),
              len(bo._pairs()) == len(only) and len(only) > 0
              and {p.index for p in bo._view.pairs} == {p.index for p in only},
              "%d / %d" % (len(bo._pairs()), len(only)))
        check("  两页**互补**：配对结果 %d 对 + 仅配平 %d 对 = 全量 %d 对"
              % (len(page._pairs()), len(bo._pairs()), n),
              len(page._pairs()) + len(bo._pairs()) == n
              and len(page._pairs()) == len(main_pairs),
              "%d + %d vs %d" % (len(page._pairs()), len(bo._pairs()), n))
        check("  它的「视图结果」也只含这一类",
              all(p.kind == bx.KIND_BALANCE or p.index in risky_idx
                  for p in bo._view.pairs))
        check("  左右两表行数 = 该类的 SA 明细行数（仍逐行同高、无错位）",
              bo.left.table.rowCount() == bo.right.table.rowCount()
              == sum(len(p.sa_vouchers) for p in only),
              "%d / %d" % (bo.left.table.rowCount(), bo.right.table.rowCount()))
        # 序号不重排：本页第一行 = 本页**序号最小**的那一对（页内按 result.pairs 顺序排）
        check("  序号**不重排**（仍用全量结果的号，两页能互相对照）",
              bo.left.table.item(0, 0).text() == str(min(p.index for p in only)),
              "%s vs %s" % (bo.left.table.item(0, 0).text(),
                            min(p.index for p in only)))
        check("  标题写明「仅配平，需核对」",
              "仅配平，需核对" in bo.lbl_head.text(), bo.lbl_head.text())
        check("  摘要写明本页两类构成 + 网页会多命中几行",
              "配平类" in bo.lbl_summary.text()
              and "文本重复" in bo.lbl_summary.text()
              and "预计查出" in bo.lbl_summary.text(), bo.lbl_summary.text()[:90])
        check("  多命中的规模与本页统计一致（命中 %d 行 / 本页 %d 行）"
              % (bo._view.stats["web_hits"], bo._view.stats["web_rows"]),
              bo._view.stats["web_hits"] - bo._view.stats["web_rows"]
              == bo._view.stats["web_extra"] > 0,
              str(bo._view.stats["web_extra"]))
        # 摘要只报这一类：不再出现配对结果页那种「（收款 N · 保证金 M · 配平 K）」统计
        # （文案里解释这类对是什么时会出现「保证金」字样，所以判据看统计格式而不是关键词）
        check("  摘要只统计这一类（没有「（收款 N · 保证金 M · 配平 K）」那种统计）",
              "（收款" not in bo.lbl_summary.text()
              and "金额合计" in bo.lbl_summary.text(), bo.lbl_summary.text()[:70])
        check("  摘要写明另一半（收款 / 保证金 %d 对）在「配对结果」页"
              % len(main_pairs),
              "配对结果" in bo.lbl_summary.text()
              and str(len(main_pairs)) in bo.lbl_summary.text(),
              bo.lbl_summary.text()[-60:])
        check("  未匹配那行收起（这一页只关心本页那两类对）",
              not bo.lbl_unmatched.isVisible())
        check("  两个复制按钮与配对结果页同款，数字只算本页对",
              bo.btn_copy_sa.text() == "复制 SA 凭证号（%d）"
              % sum(len(p.sa_lines()) for p in only)
              and bo.btn_copy_zr.text() == "复制 ZR 文本（%d）" % len(bo._pairs()),
              "%s / %s" % (bo.btn_copy_sa.text(), bo.btn_copy_zr.text()))
        QGuiApplication.clipboard().clear()
        QTest.mouseClick(bo.btn_copy_zr, Qt.LeftButton)
        check("  点「复制 ZR 文本」拿到的是**这一类**的文本（取值与配对结果页同源）",
              QGuiApplication.clipboard().text() == "\n".join(
                  p.zr_text for p in bo._pairs()),
              repr(QGuiApplication.clipboard().text()[:40]))
        QGuiApplication.clipboard().clear()
        QTest.mouseClick(bo.btn_copy_sa, Qt.LeftButton)
        check("  点「复制 SA 凭证号」也只含这一类（%d 行）"
              % sum(len(p.sa_lines()) for p in only),
              len(QGuiApplication.clipboard().text().splitlines())
              == sum(len(p.sa_lines()) for p in only))
        # 切页
        check("两页是两个不同实例（互不干扰）", w.balance is not w.balance_only)
        w.nav_group.button(1).click()
        app.processEvents()
        check("点「仅配平，需核对」→ 切到仅配平实例",
              w.stack.currentWidget() is w.balance_only)
        w.nav_group.button(2).click()
        app.processEvents()
        check("点「未匹配清单」→ UnmatchedPage", w.stack.currentWidget() is w.unmatched)
        w.nav_group.button(0).click()
        app.processEvents()
        check("点「配对结果」→ 回到 BalancePage", w.stack.currentWidget() is w.balance)

    # ------------------------------------------------------------------ I
    group("I. 配对底纹 + 左右滚动联动（2026-10-16 加）")
    if not os.path.isfile(BALANCE_SOURCE):
        print("  （跳过：未找到源文件 %s）" % BALANCE_SOURCE)
    else:
        w._on_mode_changed(mode_index(w, modes.MODE_BALANCE))
        w._on_pair_loaded(rb)
        app.processEvents()
        page = w.balance
        lt, rt = page.left.table, page.right.table

        def bg_of(table, row, col=2):
            item = table.item(row, col)
            return item.background().color().name().lower() if item is not None else ""

        # ⚠️ 这一页只显示 收款 + 保证金（配平类挪去「仅配平」页），所以取样一律用它
        #    自己的 pairs —— 拿全量 `rb.pairs` 的前若干对会取到本页没有的对。
        mp = list(page._pairs())
        first40 = [page._left_first_row_of[p.index] for p in mp[:40]]
        check("左右同一对用**同一个**底纹色",
              bg_of(lt, 0) != ""
              and all(bg_of(lt, r) == bg_of(rt, i) for i, r in enumerate(first40)),
              "%s vs %s" % (bg_of(lt, 0), bg_of(rt, 0)))
        check("相邻两对的底纹不同（分得清一对到哪结束）",
              all(bg_of(lt, first40[i]) != bg_of(lt, first40[i + 1]) for i in range(39)))
        check("底纹是极淡的两色交替（抢眼就把橙/绿信息色盖掉了）",
              len(theme.PAIR_ROW_BG) == 2
              and all(c.upper().startswith("#F")
                      for c in theme.PAIR_ROW_BG), str(theme.PAIR_ROW_BG))
        two = [p for p in mp if len(p.sa_vouchers) > 1][:30]
        check("一对占两行时**两行同色**（否则看不出这两行是一对）",
              all(len({bg_of(lt, r) for r in page._left_rows_of[p.index]}) == 1
                  for p in two), str(len(two)))
        check("  那两行与右侧那一行也是同色",
              all(bg_of(lt, page._left_rows_of[p.index][0])
                  == bg_of(rt, page._right_row_of[p.index]) for p in two))

        # ⚠️ 必须按像素滚动：默认 ScrollPerItem 下滚动条的值是**行号**，
        # 同步里却按「行号 × 行高」换算 → 拆行模式下算出来恒为 0，右表一动不动。
        check("两表都设成按像素滚动（ScrollPerPixel）",
              lt.verticalScrollMode() == QAbstractItemView.ScrollPerPixel
              and rt.verticalScrollMode() == QAbstractItemView.ScrollPerPixel,
              "%s / %s" % (lt.verticalScrollMode(), rt.verticalScrollMode()))

        def top_pair(table, at):
            row = table.rowAt(0)
            if row < 0:
                return None
            return page._pair_at(at, row)

        def bottom_pair(table, at):
            row = table.rowAt(max(0, table.viewport().height() - 6))
            if row < 0:
                row = table.rowCount() - 1
            return page._pair_at(at, row)

        bad = []
        for target in (5, 17, 120, 600):
            lt.verticalScrollBar().setValue(target * page.ROW_H)
            app.processEvents()
            if top_pair(lt, page._left_pair_at) != top_pair(rt, page._right_pair_at):
                bad.append(target)
        check("滚左表：右表跟着滚，顶部落在**同一对**",
              not bad, "错位的行号 %s" % bad)

        bad2 = []
        for target in (3, 400):
            rt.verticalScrollBar().setValue(target * page.ROW_H)
            app.processEvents()
            if top_pair(lt, page._left_pair_at) != top_pair(rt, page._right_pair_at):
                bad2.append(target)
        check("滚右表：左表跟着滚到同一对", not bad2, "错位的行号 %s" % bad2)

        # 两表**行数完全相同**（右表副行留空占位）→ 滚动位置逐行对应，不需要任何映射
        check("  两表行数完全相同（%d / %d）—— 逐行对应，没有映射误差"
              % (lt.rowCount(), rt.rowCount()),
              lt.rowCount() == rt.rowCount())
        check("  两表滚动条最大值也相同（range 一致，任意位置都对齐）",
              lt.verticalScrollBar().maximum() == rt.verticalScrollBar().maximum(),
              "%d / %d" % (lt.verticalScrollBar().maximum(),
                           rt.verticalScrollBar().maximum()))
        # 全位置扫描：每 200px 一个采样点，左滚/右滚都必须完全同步
        drift = []
        for target in range(0, max(1, lt.verticalScrollBar().maximum()), 200):
            lt.verticalScrollBar().setValue(target)
            app.processEvents()
            if lt.verticalScrollBar().value() != rt.verticalScrollBar().value():
                drift.append(target)
        check("  左表滚遍全程：右表每个采样点都同步（无错位）", not drift, str(drift[:5]))
        drift2 = []
        for target in range(0, max(1, rt.verticalScrollBar().maximum()), 200):
            rt.verticalScrollBar().setValue(target)
            app.processEvents()
            if rt.verticalScrollBar().value() != lt.verticalScrollBar().value():
                drift2.append(target)
        check("  右表滚遍全程：左表每个采样点都同步", not drift2, str(drift2[:5]))

        # 拖到绝对底部：两侧内容高度不同，无法让同一对严格置顶，
        # 但**屏幕里必须还有共同的对**，否则就是"要自己左右找"（用户的原话）
        lt.verticalScrollBar().setValue(lt.verticalScrollBar().maximum())
        app.processEvents()
        l0, l1 = top_pair(lt, page._left_pair_at), bottom_pair(lt, page._left_pair_at)
        r0, r1 = top_pair(rt, page._right_pair_at), bottom_pair(rt, page._right_pair_at)
        check("拖到最底：两侧屏幕里仍有共同的对（能一眼对上）",
              max(l0, r0) <= min(l1, r1),
              "左 %s..%s 右 %s..%s" % (l0, l1, r0, r1))
        check("  右表已跟着到底（不会卡在中间）",
              rt.verticalScrollBar().value() >= rt.verticalScrollBar().maximum(),
              "%s / %s" % (rt.verticalScrollBar().value(),
                           rt.verticalScrollBar().maximum()))

        # 一对一行的那两个模式走的是同一份同步实现，也要同色 + 对齐
        w._on_mode_changed(mode_index(w, modes.MODE_RECEIPT))
        w._on_pair_loaded(result())
        app.processEvents()
        rp_page = w.receipt
        lt2, rt2 = rp_page.left.table, rp_page.right.table
        check("收款模式：左右同一对同色、相邻对异色",
              all(bg_of(lt2, i) == bg_of(rt2, i) for i in range(20))
              and all(bg_of(lt2, i) != bg_of(lt2, i + 1) for i in range(19)))
        lt2.verticalScrollBar().setValue(20 * rp_page.ROW_H)
        app.processEvents()
        check("  收款模式（一对一行）也按对联动",
              lt2.rowAt(0) == rt2.rowAt(0),
              "%s vs %s" % (lt2.rowAt(0), rt2.rowAt(0)))

    # ------------------------------------------------------------------ T
    group("T. 税金对账清账（2026-10-19 加，两个源文件）")
    if not (os.path.isfile(TAX_SOURCE) and os.path.isfile(TREASURY_SOURCE)):
        print("  （跳过：未找到 %s 或 %s）" % (TAX_SOURCE, TREASURY_SOURCE))
    else:
        tax_idx = [i for i in range(w.mode_combo.count())
                   if w.mode_combo.itemData(i) == modes.MODE_TAX]
        check("下拉框里有「税金对账清账」", bool(tax_idx), str(tax_idx))
        w._on_mode_changed(tax_idx[0])
        app.processEvents()
        check("税金模式：两个上传按钮可见，单个「选择 Excel」隐藏",
              w.btn_open_tax.isVisible() and w.btn_open_treasury.isVisible()
              and not w.btn_open.isVisible())
        check("税金模式：导航两项可见（配对结果 / 未匹配清单），中间隐藏",
              w.nav_group.button(0).isVisible()
              and not w.nav_group.button(1).isVisible()
              and w.nav_group.button(2).isVisible()
              and w.nav_group.button(0).text() == "配对结果")
        w._tax_path = TAX_SOURCE
        w._treasury_path = TREASURY_SOURCE
        tr = tax_engine.analyze_tax(TAX_SOURCE, TREASURY_SOURCE)
        w._on_tax_loaded(tr)
        app.processEvents()
        page = w.tax
        lt, rt = page.left.table, page.right.table

        check("税金配对数 = 11", len(page._pairs()) == 11, str(len(page._pairs())))
        check("左表一行 SA、右表多行 ZR + 每对一行小计，两表同高（%d / %d）"
              % (lt.rowCount(), rt.rowCount()),
              lt.rowCount() == rt.rowCount() == 76)
        check("每对 ZR 最下面一行「Σ 本对小计」：首对 9 条 = 475.67",
              rt.item(9, 0).text() == "Σ"
              and rt.item(9, 2).text() == "475.67"
              and "本对小计 · 9 条 ZR" in rt.item(9, 3).text(),
              str([rt.item(9, c).text() for c in range(4)]))
        check("小计行与左表 SA 绝对值一致（|SA| 475.67）",
              abs(abs(sum(z.amount for z in page._pairs()[0].zr_vouchers))
                  - abs(page._pairs()[0].sa.amount)) < 0.005)
        check("小计行左表也有占位 Σ + SA 金额（左右对照：-475.67 ↔ 475.67）",
              lt.item(9, 0).text() == "Σ" and lt.item(9, 2).text() == "-475.67",
              str([lt.item(9, c).text() for c in range(3)]))
        check("小计行不写状态列（清账勾选只落在真 ZR 行上）",
              rt.item(9, page._st_right).text() == ""
              and lt.item(9, page._st_left).text() == "")
        check("小计行底纹是中性灰、金额/文本加粗",
              rt.item(9, 0).background().color().name().lower() == theme.SUMMARY_ROW_BG.lower()
              and rt.item(9, 2).font().weight() >= 600)
        check("左表首行 = SA 0100058349 / -475.67 / 9 张",
              [lt.item(0, c).text() for c in (1, 2, 3)]
              == ["0100058349", "-475.67", "9 张"],
              str([lt.item(0, c).text() for c in (1, 2, 3)]))
        check("右表首行 = ZR / 137.91 / 文本含税单号",
              rt.item(0, 1).text() == "4810000225"
              and rt.item(0, 2).text() == "137.91"
              and "TIPS" in rt.item(0, 3).text(),
              str([rt.item(0, c).text() for c in (1, 2, 3)]))
        check("右表同一对的后续行序号是「↳」", rt.item(1, 0).text() == "↳",
              rt.item(1, 0).text())
        bg = lambda table, row: table.item(row, 0).background().color().name().lower()
        check("同一对左右同色、且同对的多行同色",
              bg(lt, 0) == bg(rt, 0) == bg(lt, 1) == bg(rt, 1),
              "%s / %s / %s / %s" % (bg(lt, 0), bg(rt, 0), bg(lt, 1), bg(rt, 1)))
        check("下一对的底纹不同（按对交替）",
              bg(lt, 0) != bg(lt, page._left_first_row_of[2]),
              "%s vs %s" % (bg(lt, 0), bg(lt, page._left_first_row_of[2])))
        check("复制按钮按实际行数：SA 11 / ZR 65",
              page.btn_copy_sa.text() == "复制 SA 凭证号（11）"
              and page.btn_copy_zr.text() == "复制 ZR 文本（65）",
              "%s / %s" % (page.btn_copy_sa.text(), page.btn_copy_zr.text()))
        sa_exp, zr_exp = page.batch_expect(page._pairs())
        check("金额期望 = SA 12,748.56 / ZR 12,748.56",
              str(sa_exp) == "12748.56" and str(zr_exp) == "12748.56",
              "%s / %s" % (sa_exp, zr_exp))
        check("进度文案不分批：已清账 0 / 11 对",
              page.lbl_progress.text() == "已清账 0 / 11 对",
              page.lbl_progress.text())
        check("税金模式：分批控件隐藏，只留复制 + 开始自动填单清账",
              page.spin_start.isHidden() and page.chk_step.isHidden()
              and page.btn_next.isHidden() and page.btn_cancel.isHidden()
              and not page.btn_run.isHidden())
        check("顶栏文件状态：税金 ✓ · 司库 ✓",
              w.lbl_file.text() == "税金 ✓　·　司库 ✓", w.lbl_file.text())
        check("顶栏胶囊：配对 11 对，tooltip 里有 65 张税单",
              "配对 11 对" in w.lbl_stats.text()
              and "65 张税单" in w.lbl_stats.toolTip(),
              "%s / %s" % (w.lbl_stats.text(), w.lbl_stats.toolTip()))
        check("摘要写明 65 张税单 → 65 条 ZR",
              "65 张税单 → 65 条 ZR" in page.lbl_summary.text(),
              page.lbl_summary.text()[:120])
        check("未匹配提示写明 ZR 181 条（164 条税单无 SA + 17 条非税）",
              "181" in page.lbl_unmatched.text()
              and "164" in page.lbl_unmatched.text()
              and "17" in page.lbl_unmatched.text(),
              page.lbl_unmatched.text()[:160])

        w.nav_group.button(2).click()
        app.processEvents()
        check("点「未匹配清单」→ UnmatchedPage", w.stack.currentWidget() is w.unmatched)
        check("未匹配页：ZR 181 行 / SA 4 行",
              w.unmatched.tbl_zr.rowCount() == 181
              and w.unmatched.tbl_sa.rowCount() == 4,
              "%d / %d" % (w.unmatched.tbl_zr.rowCount(), w.unmatched.tbl_sa.rowCount()))
        w.nav_group.button(0).click()
        app.processEvents()
        check("点回「配对结果」→ TaxPage", w.stack.currentWidget() is page)

    # ------------------------------------------------------------------ 收尾
    print("\n" + "=" * 60)
    if original is not None:
        with io.open(settings_file, "w", encoding="utf-8") as f:
            f.write(original)
        print("已还原用户设置文件")
    if FAILURES:
        print("失败 %d 项：" % len(FAILURES))
        for f in FAILURES:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
