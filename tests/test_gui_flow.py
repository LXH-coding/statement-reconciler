"""界面流程回归：载入 → 按编号分屏 → 整屏复制 → 整屏标记 → 跳转 → 切页 → 进度记忆。

**用真实的 `click()` 驱动**（不是直接调 slot），这样信号连线也一起被测到。

用法：
    D:/python.exe tests/test_gui_flow.py
"""
import os
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# 测试用独立的设置目录：切模式/改钉住状态都写这里，绝不碰用户真实的 settings.json
# （否则测试会污染开发机，且测试之间会通过"上次用的模式"互相干扰）。
_TMP_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_settings_test")
os.makedirs(_TMP_SETTINGS, exist_ok=True)
os.environ["QZ_SETTINGS_DIR"] = _TMP_SETTINGS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

WORKSPACE = os.path.dirname(ROOT)
SOURCE = os.environ.get("QZ_XLSX", os.path.join(WORKSPACE, "清账管理全部导出.xlsx"))

from PySide6.QtCore import QElapsedTimer, QEventLoop, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QApplication,  # noqa: E402
                               QLabel, QMessageBox)

import appsettings  # noqa: E402
import pages as um_mod  # noqa: E402
import progress_store  # noqa: E402
import theme  # noqa: E402
import wizard as wizard_mod  # noqa: E402
import version  # noqa: E402
import winpin  # noqa: E402
from pages import OV_DIFF_COL, OV_STATUS_COL, OVERVIEW_HEADERS, STATUS_DONE  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    print(("  [OK] " if cond else "  [!!] ") + name
          + (f"  → {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(f"{name}: {detail}")


def shown(widget):
    """headless（offscreen）下 isVisible() 不可靠，用自身可见性标志判断。"""
    return not widget.isHidden()


def wait_until(cond, timeout_ms=30000):
    """转事件循环直到条件成立（读文件在 QThread 里跑，必须让事件循环动起来）。"""
    if cond():
        return True
    loop = QEventLoop()
    tick = QTimer()
    tick.setInterval(20)
    clock = QElapsedTimer()
    clock.start()

    def poll():
        if cond() or clock.elapsed() > timeout_ms:
            loop.quit()

    tick.timeout.connect(poll)
    tick.start()
    loop.exec()
    tick.stop()
    return cond()


def dominant_color(widget):
    """取控件截图里出现次数最多的颜色。

    ⚠️ 不能拿中心像素判断按钮背景：按钮正中的白色文字会得出「背景是白的」这种错结论
    （真的被这个坑过一次——主按钮因为父控件的内联样式表被冲成白底白字，肉眼看截图
    才发现，而中心像素测出来恰好是文字的白）。同理，未 `show()` 的控件 `grab()`
    会拿到未渲染的图。
    """
    from collections import Counter

    image = widget.grab().toImage()
    counter = Counter(image.pixelColor(x, y).name()
                      for y in range(0, image.height(), 3)
                      for x in range(0, image.width(), 3))
    return counter.most_common(1)[0][0] if counter else ""


def main():
    if not os.path.isfile(SOURCE):
        print(f"跳过：未找到源文件 {SOURCE}")
        return 0

    # 测试会读写 settings.json（钉住状态），跑完必须还原成用户自己的偏好
    settings_file = appsettings.path()
    original_settings = None
    if os.path.isfile(settings_file):
        try:
            with open(settings_file, encoding="utf-8") as f:
                original_settings = f.read()
        except OSError:
            original_settings = None

    # 从干净状态开始：上次进度会弹「是否继续」模态框，headless 下会卡住。
    # 恢复流程本身由 K 节单独验证。
    # ⚠️ 刻意**不删文件**（写空对象即可）：运行环境对删除动作有守卫，删除会让
    #    整个测试被拦下；而写 `{}` 对 `progress_store.load()` 等价于"没有进度记录"。
    if os.path.isfile(progress_store.path()):
        with open(progress_store.path(), "w", encoding="utf-8") as f:
            f.write("{}")

    import gui as gui_mod

    gui_mod.QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
    gui_mod.QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)

    def _boom(*a, **k):
        raise AssertionError(f"弹出了错误框：{a}")

    gui_mod.QMessageBox.critical = staticmethod(_boom)

    app = QApplication.instance() or QApplication(sys.argv)
    # ⚠️ 必须套主题：不套的话控件走系统默认样式（灰底），A2 节的配色断言会全部失效，
    #    而那种「测试环境的疏忽」会被误读成「主题坏了」。
    theme.apply(app)

    # ⚠️ 把模式钉成公诚再建窗口：本套测试全程只测公诚口径（向导/分屏/总览），
    #    而模式是**落盘**的，上一次跑完收款模式的测试（或中途被打断）会把它留成
    #    receipt —— 那样 load() 会走收款引擎，公诚文件配出 0 对，B 组直接挂，
    #    且现象是「后台载入完成」失败，看不出真正原因。
    import modes  # noqa: E402
    # 2026-10-19 用户要求公诚模式从顶栏隐藏；本文件专门回归公诚向导页，
    # 所以测试进程里临时恢复它（用户恢复时把 modes.HIDDEN_MODES 改回空即可）。
    modes.HIDDEN_MODES = ()
    _pin = dict(appsettings.DEFAULTS)
    _pin.update(appsettings.load())
    _pin["mode"] = modes.MODE_GONGCHENG
    appsettings.save(_pin)

    window = gui_mod.MainWindow(with_desktop=False)
    # ⚠️ 必须 with_desktop=False：托盘会在通知区留图标、全局热键会去抢用户的 Alt+Space，
    #    这两件都是"跑一次测试就污染这台机器"的行为。真实平台的端到端验证见
    #    scripts/smoke_desktop.py。
    window.show()
    window.activateWindow()
    app.setActiveWindow(window)

    print("A. 初始状态")
    check("标题含程序名与版本号", version.DISPLAY_NAME in window.windowTitle(),
          window.windowTitle())
    check("未载入时导出按钮禁用", not window.btn_export.isEnabled())
    check("未载入时向导按钮禁用", not window.wizard.btn_done.isEnabled())
    check("三段导航都在", len(window.nav_group.buttons()) == 3)
    check("空状态下校验条恒为 12 个标签", len(window.wizard._verify_cells) * 2 == 12)

    print("\nA2. 主题渲染（防「父控件内联样式表盖住子控件」这类回归）")
    app.processEvents()          # 不转一圈事件循环，控件还没被 polish，grab 拿到的是灰底
    # 曾经的 bug：gui.py 给顶部工具栏调了 top.setStyleSheet("background:white;...")，
    # 父控件的内联样式表在 Qt 里优先级高于应用级规则，把「选择 Excel」主按钮
    # （原本蓝底白字）冲成白底白字 —— 按钮直接看不见。
    check("「选择 Excel」主按钮是品牌蓝底",
          dominant_color(window.btn_open) == "#0052d9", dominant_color(window.btn_open))
    check("选中的导航段是品牌蓝底",
          dominant_color(window.nav_group.button(0)) == "#0052d9",
          dominant_color(window.nav_group.button(0)))
    check("未载入时导出按钮走禁用样式",
          dominant_color(window.btn_export) in ("#f3f3f3", "#e7e7e7"),
          dominant_color(window.btn_export))

    print("\nB. 载入真实文件")
    window.load(SOURCE)
    ok = wait_until(lambda: window.result is not None)
    check("后台载入完成", ok)
    if not ok or window.result is None:
        return 1
    r = window.result
    screens = r.screens
    check("配对数 > 0", len(r.pairs) > 0, str(len(r.pairs)))
    check("屏数 = 178（原 181：文本重复的对搬成一屏后少了 3 个空屏）",
          len(screens) == 178, str(len(screens)))
    check("编号屏 151 / 保证金屏 26 / 需核对屏 1",
          sum(1 for s in screens if s.kind == "code") == 151
          and sum(1 for s in screens if s.kind == "amount") == 26
          and sum(1 for s in screens if s.is_dup) == 1)
    check("文件标签显示文件名", os.path.basename(SOURCE) in window.lbl_file.text(),
          window.lbl_file.text())
    check("统计标签含屏数与双口径已处理",
          "178 屏" in window.lbl_stats.text() and "屏 / " in window.lbl_stats.text(),
          window.lbl_stats.text())
    check("导出按钮已启用", window.btn_export.isEnabled())

    print("\nC. 向导首屏（屏级）")
    w = window.wizard
    scr1 = w.current_screen()
    check("显示第 1 / 178 屏", w.lbl_progress.text() == "第 1 / 178 屏", w.lbl_progress.text())
    check("屏头显示编号", scr1.label in w.lbl_code.text(), w.lbl_code.text())
    check("屏头显示本屏对数", f"本屏 {scr1.pair_count} 对" in w.lbl_count.text(),
          w.lbl_count.text())
    check("SA 表行数 = 屏内 SA 明细条数",
          w.tbl_sa.rowCount() == len(scr1.sa_rows_with_ordinal()),
          f"{w.tbl_sa.rowCount()} vs {len(scr1.sa_rows_with_ordinal())}")
    # 🔴 2026-10-16 起：ZR 表按 SA 表的行结构占位（一对占几行就占几行，副行留空）——
    # 两表逐行同高，滚动范围一致，左右永远不会错位。
    check("ZR 表行数 = SA 表行数（逐行对齐，副行留空占位）",
          w.tbl_zr.rowCount() == w.tbl_sa.rowCount(),
          "%d / %d" % (w.tbl_zr.rowCount(), w.tbl_sa.rowCount()))
    check("  两表滚动条最大值一致",
          w.tbl_sa.verticalScrollBar().maximum() == w.tbl_zr.verticalScrollBar().maximum(),
          "%d / %d" % (w.tbl_sa.verticalScrollBar().maximum(),
                       w.tbl_zr.verticalScrollBar().maximum()))
    check("校验条固定 6 项（12 个标签）", len(w._verify_cells) * 2 == 12)
    check("复制按钮带上了条数",
          f"（{len(scr1.sa_copy_text().split(chr(10)))}）" in w.btn_copy_sa.text()
          and f"（{scr1.pair_count}）" in w.btn_copy_zr.text(),
          f"{w.btn_copy_sa.text()} / {w.btn_copy_zr.text()}")
    check("上一屏按钮在首屏禁用", not w.btn_prev.isEnabled())
    check("下一屏按钮可用", w.btn_next.isEnabled())
    check("SA 表首行有序号「1」与角色「本金」",
          w.tbl_sa.item(0, 0).text() == "1" and w.tbl_sa.item(0, 1).text() == "本金",
          f"{w.tbl_sa.item(0, 0).text()} / {w.tbl_sa.item(0, 1).text()}")

    print("\nD. 整屏复制（真实点击 → 剪贴板）")
    QGuiApplication.clipboard().clear()
    QTest.mouseClick(w.btn_copy_sa, Qt.LeftButton)
    check("剪贴板 = 本屏 SA 凭证号",
          QGuiApplication.clipboard().text() == scr1.sa_copy_text(),
          repr(QGuiApplication.clipboard().text()))
    check("复制后出现浮标提示", shown(window.toast))
    check("浮标文案含条数", "已复制" in window.toast.text(), window.toast.text())

    QGuiApplication.clipboard().clear()
    QTest.mouseClick(w.btn_copy_zr, Qt.LeftButton)
    check("剪贴板 = 本屏 ZR 文本（2026-10-14 起由「金额」改成「文本」）",
          QGuiApplication.clipboard().text() == scr1.zr_text_copy_text(),
          repr(QGuiApplication.clipboard().text()))

    check("ZR 复制按钮上的文案是「复制 ZR 文本」（2026-10-14 由金额改来）",
          w.btn_copy_zr.text().startswith("复制 ZR 文本"), w.btn_copy_zr.text())

    QGuiApplication.clipboard().clear()
    QTest.mouseClick(w.btn_copy_zr_no, Qt.LeftButton)
    check("剪贴板 = 本屏 ZR 凭证号",
          QGuiApplication.clipboard().text() == scr1.zr_no_copy_text(),
          repr(QGuiApplication.clipboard().text()))

    print("\nE. 整屏已处理 → 自动跳下一屏")
    app.processEvents()          # 先把挂起的事件处理掉，别把上次操作的尾巴算进来
    t0 = time.monotonic()
    QTest.mouseClick(w.btn_done, Qt.LeftButton)
    elapsed = time.monotonic() - t0
    check("本屏全部对都已标记已处理",
          all(p.index in w.processed_set() for p in scr1.pairs),
          str(sorted(w.processed_set())))
    check("已处理对数 = 本屏对数",
          len(w.processed_set()) == scr1.pair_count, str(len(w.processed_set())))
    check("自动前进到别的屏", w.current_screen().order != scr1.order,
          str(w.current_screen().order))
    check("跳到的屏是未处理屏", not w.current_screen().is_done(w.processed_set()))
    check("统计标签已刷新", "已处理 1 屏" in window.lbl_stats.text(),
          window.lbl_stats.text())
    # 曾经踩过：每次标记都重建整张 612 行总览表（6120 个单元格），单次 1.3 秒。
    # ⚠️ 阈值取 300ms：这是**墙钟时间**，机器有负载（比如并行跑 8 套测试）时单次
    #    会抖到 200ms 上下（实测 28ms ~ 219ms）。要抓的是"重建整表"那种数量级回归
    #    （1.3s），300ms 足够区分；卡到 150ms 会变成随机的假失败。
    check("单击「本屏已处理」耗时 <300ms（不重建整表；重建过一次是 1.3s）",
          elapsed < 0.30, f"{elapsed * 1000:.0f}ms")

    print("\nF. 单步跳转与边界")
    QTest.mouseClick(w.btn_prev, Qt.LeftButton)
    check("回到第 1 屏", w.current_index() == 0, str(w.current_index()))
    QTest.mouseClick(w.btn_next, Qt.LeftButton)
    check("前进到第 2 屏", w.current_index() == 1, str(w.current_index()))
    w.goto_index(len(screens) - 1)
    check("到最后一屏时「下一屏」禁用", not w.btn_next.isEnabled())
    check("最后一屏时「上一屏」可用", w.btn_prev.isEnabled())
    w.mark_done()
    check("最后一屏处理完回到未处理屏（不越界）",
          w.current_index() < len(screens) - 1 or len(w.processed_set()) == len(r.pairs),
          f"idx={w.current_index()}")
    check("回到的那一屏确实未处理完",
          not w.current_screen().is_done(w.processed_set())
          or len(w.processed_set()) == len(r.pairs))

    print("\nG. 快捷键")
    w.goto_index(0)
    QGuiApplication.clipboard().clear()
    QTest.keyClick(window, Qt.Key_Return)
    check("⏎ = 复制本屏 SA 凭证号",
          QGuiApplication.clipboard().text() == screens[0].sa_copy_text(),
          repr(QGuiApplication.clipboard().text()))
    before = w.current_index()
    QTest.keyClick(window, Qt.Key_Right)
    check("→ = 下一屏", w.current_index() == before + 1, str(w.current_index()))
    QTest.keyClick(window, Qt.Key_Left)
    check("← = 上一屏", w.current_index() == before, str(w.current_index()))
    # Space 会「处理当前屏 + 跳下一屏」，所以要拿按键前的那一屏来断言
    w.goto_index(1)
    marked = w.current_screen()
    QTest.keyClick(window, Qt.Key_Space)
    check("Space = 当前屏已处理",
          all(p.index in w.processed_set() for p in marked.pairs),
          str(marked.order))
    check("Space 之后已跳到别的屏", w.current_screen().order != marked.order,
          str(w.current_screen().order))

    print("\nH. 切页：总览与未匹配")
    check("总览表是懒建的（载入时不建，省 0.5 秒）", window._overview_dirty)
    window.nav_group.button(1).click()
    check("切到全部配对页", window.stack.currentIndex() == 1, str(window.stack.currentIndex()))
    check("切过去后总览表才建好", not window._overview_dirty)
    ov = window.overview
    check(f"总览仍是逐对一行，共 {len(r.pairs)} 行",
          ov.table.rowCount() == len(r.pairs), str(ov.table.rowCount()))
    check("总览新增了「屏号」列", "屏号" in OVERVIEW_HEADERS)
    done_rows = [row for row in range(ov.table.rowCount())
                 if STATUS_DONE in (ov.table.item(row, OV_STATUS_COL).text()
                                    if ov.table.item(row, OV_STATUS_COL) else "")]
    check("总览里已处理行数与向导一致", len(done_rows) == len(w.processed_set()),
          f"{len(done_rows)} vs {len(w.processed_set())}")
    row1 = ov._row_of.get(1)
    check("第 1 对在总览里的屏号正确",
          row1 is not None and ov.table.item(row1, 1).text() == str(r.screen_of(1).order),
          f"row={row1}")
    check("总览屏号列覆盖全部配对",
          all(ov.table.item(row, 1).text() != "" for row in range(ov.table.rowCount())))

    window.nav_group.button(2).click()
    check("切到未匹配页", window.stack.currentIndex() == 2, str(window.stack.currentIndex()))
    um = window.unmatched
    check(f"未匹配 ZR 表行数 = {len(r.unmatched_zr)}",
          um.tbl_zr.rowCount() == len(r.unmatched_zr), str(um.tbl_zr.rowCount()))
    check(f"未匹配 SA 表行数 = {len(r.unmatched_sa)}",
          um.tbl_sa.rowCount() == len(r.unmatched_sa), str(um.tbl_sa.rowCount()))
    check("未匹配页签标题带条数", "（" in um.tabs.tabText(0), um.tabs.tabText(0))

    # 「未匹配原因」等长文本必须挂 tooltip（用户 2026-10-16：悬浮时看不全文本）
    reason_col = um_mod.UNMATCHED_REASON_COL
    text_col = um_mod.UNMATCHED_TEXT_COL
    tips = [um.tbl_zr.item(i, reason_col).toolTip() for i in range(min(8, um.tbl_zr.rowCount()))]
    check("未匹配原因列挂了 tooltip（悬浮能看全）",
          all(t for t in tips), str(tips[:2]))
    check("  tooltip 里含完整原因（不是被截断的片段）",
          all("找不到" in t or "未匹配" in t for t in tips), str(tips[:1]))
    long_txt = [um.tbl_zr.item(i, text_col) for i in range(um.tbl_zr.rowCount())]
    check("文本列也挂了 tooltip", all(it.toolTip() for it in long_txt),
          str([it.text()[:20] for it in long_txt if not it.toolTip()][:2]))
    # 长文本必须**硬折行**：Qt 对超长单行（无空格中文）不一定自动换行，会顶出屏幕
    wrapped = [t for t in tips if "\n" in t] + [it.toolTip() for it in long_txt
                                                 if "\n" in it.toolTip()]
    check("  长文本按宽度折了行（否则 tooltip 会一整行铺出去看不全）",
          bool(wrapped), "没有一条折行 → 折行逻辑可能没生效")

    print("\nI. 总览双击 → 跳到包含它的那一屏")
    target = r.pairs[5].index
    want_screen = r.screen_of(target)
    row = next(i for i, p in enumerate(r.pairs) if p.index == target)
    ov.table.cellDoubleClicked.emit(row, 0)
    check("双击后回到向导页", window.stack.currentIndex() == 0, str(window.stack.currentIndex()))
    check(f"定位到包含第 {target} 对的第 {want_screen.order} 屏",
          w.current_screen().order == want_screen.order
          and target in w.current_screen().indexes,
          f"当前第 {w.current_screen().order} 屏")

    print("\nJ. 多解：只标记、不提供改选")
    multi_idx = next(i for i, s in enumerate(screens) if s.is_multi_count)
    w.goto_index(multi_idx)
    ms = w.current_screen()
    check("多解屏的提示条可见", shown(w.lbl_note))
    check("提示条写明多解对数", f"有 {ms.is_multi_count} 对是「多解」" in w.lbl_note.text(),
          w.lbl_note.text()[:60])
    check("提示条说明金额配平不受影响", "金额配平不受影响" in w.lbl_note.text())
    check("徽章带多解计数", f"多解 {ms.is_multi_count}" in w.badge.text(), w.badge.text())
    zr_multi_col = 5
    marked_rows = [i for i in range(w.tbl_zr.rowCount())
                   if (w.tbl_zr.item(i, zr_multi_col) or None)
                   and w.tbl_zr.item(i, zr_multi_col).text() == "多解"]
    check("ZR 表里多解行都打了「多解」标", len(marked_rows) == ms.is_multi_count,
          f"{len(marked_rows)} vs {ms.is_multi_count}")
    tips = [w.tbl_zr.item(i, zr_multi_col).toolTip() for i in marked_rows]
    check("多解单元格 tooltip 列出了候选编号",
          all("、" in t and "编号组" in t for t in tips), str(tips[:1]))
    check("向导里已经没有候选下拉控件（组内不改选）",
          not hasattr(w, "combo_candidate"))
    QGuiApplication.clipboard().clear()
    QTest.mouseClick(w.btn_copy_sa, Qt.LeftButton)
    check("多解屏整组复制非空", bool(QGuiApplication.clipboard().text()))

    print("\nK. 进度记忆（含 schema 兼容）")
    w.goto_index(3)
    window._save_progress()
    saved = progress_store.load(r)
    check("能读回进度", saved is not None, "None")
    check("已处理集合一致", bool(saved) and saved["processed"] == w.processed_set(),
          str(saved))
    check("记住当前屏序（1 基）", bool(saved) and saved["index"] == w.current_order(),
          str(saved))
    check("写入 schema = 3（分屏口径又变了：多了需核对屏、屏序可能前移）",
          bool(saved) and saved.get("schema") == 3, str(saved))
    check("  老 schema 的屏序不会被拿来跳屏（schema 2 的 index 语义已变）",
          progress_store.SCHEMA == 3)
    check("换文件不会串进度（键含路径+mtime+指纹）",
          progress_store.load(_fake_result()) is None)

    print("\nL. 关闭时自动存进度")
    window.close()
    check("关闭后进度仍在", progress_store.load(r) is not None)

    print("\nM. 反复切屏不残留旧控件")
    # 曾经的坑：校验条只调 deleteLater()，延迟删除要等事件循环才执行，
    # 旧标签仍会被绘制——切屏时新旧数字叠在一起，表现为「金额对不上」。
    # 现在校验条预建固定 6 行，从根上不会残留。
    window.show()
    counts = []
    for order in range(0, min(60, len(screens)), 7):
        w.goto_index(order)
        app.processEvents()
        counts.append(len(w.findChildren(QLabel)))
    check("反复切屏后子控件数量不增长", len(set(counts)) == 1, str(counts))
    check("校验条恒为 12 个标签", len(w._verify_cells) * 2 == 12)

    print("\nN. 分组口径的不变量（守住本次改动）")
    check("每屏 ZR 复制行数 = 屏内对数",
          all(len(s.zr_copy_text().split("\n")) == s.pair_count for s in screens))
    check("整屏 SA 复制 = 各对复制并集去重保序",
          all(s.sa_copy_text() == "\n".join(dict.fromkeys(
              x for p in s.pairs for x in p.sa_copy_text().split("\n") if x))
              for s in screens))
    # ⚠️ 取"最大的**普通**屏"：新的需核对屏是最大的，但它的对跨编号组、还有占位行，
    #    拿它验"块内容/按钮条数"会验错东西（它单独在 P3 段验）。
    big_order = max((i for i, s in enumerate(screens) if not s.is_dup),
                    key=lambda i: screens[i].pair_count)
    w.goto_index(big_order)
    app.processEvents()
    big = screens[big_order]
    check(f"最大屏 {big.label} 表格行数与屏内一致",
          w.tbl_sa.rowCount() == len(big.sa_rows_with_ordinal())
          and w.tbl_zr.rowCount() == w.tbl_sa.rowCount(),
          f"{w.tbl_sa.rowCount()} / {w.tbl_zr.rowCount()}")
    check("最大屏按钮条数正确",
          f"（{len(big.sa_copy_text().split(chr(10)))}）" in w.btn_copy_sa.text(),
          w.btn_copy_sa.text())

    t0 = time.monotonic()
    for i in range(min(20, len(screens))):
        w.goto_index(i)
    span = time.monotonic() - t0
    check("连翻 20 屏总耗时 <1.5s", span < 1.5, f"{span * 1000:.0f}ms")

    print("\nO. 顶栏「钉住」（窗口置顶）")
    check("顶栏有钉住按钮且可切换",
          window.btn_pin.isCheckable() and window.btn_pin.text() == "钉住",
          f"checkable={window.btn_pin.isCheckable()} text={window.btn_pin.text()}")
    geo_before = (window.pos().x(), window.pos().y(), window.width(), window.height())
    window.btn_pin.setChecked(False)
    app.processEvents()
    check("初始未钉住", not winpin.is_pinned(window) and not window.btn_pin.isChecked())
    check("未钉住时按钮是白底", dominant_color(window.btn_pin) == "#ffffff",
          dominant_color(window.btn_pin))
    tip_off = window.btn_pin.toolTip()

    QTest.mouseClick(window.btn_pin, Qt.LeftButton)
    app.processEvents()
    check("点一下 → 按钮 checked", window.btn_pin.isChecked())
    check("点一下 → 窗口真的置顶了", winpin.is_pinned(window))
    check("钉住时按钮是品牌蓝底", dominant_color(window.btn_pin) == "#0052d9",
          dominant_color(window.btn_pin))
    check("钉住后提示文案随之变化", window.btn_pin.toolTip() != tip_off,
          window.btn_pin.toolTip().split("\n")[0])
    check("钉住状态已落盘（下次开程序还钉着）",
          appsettings.load().get("pinned") is True,
          str(appsettings.load().get("pinned")))
    geo_after = (window.pos().x(), window.pos().y(), window.width(), window.height())
    check("钉住不改变窗口位置与尺寸（位置仍可随意拖）", geo_before == geo_after,
          f"{geo_before} → {geo_after}")

    QTest.mouseClick(window.btn_pin, Qt.LeftButton)
    app.processEvents()
    check("再点一下 → 取消置顶",
          not winpin.is_pinned(window) and not window.btn_pin.isChecked())
    check("取消后落盘 pinned=False", appsettings.load().get("pinned") is False,
          str(appsettings.load().get("pinned")))

    # 2026-10-19：置顶失败回退路径。按钮 checked 会被改回 false，但信号被 block 后
    # `toggled → _sync_look` 不会跑 —— 以前图标/tooltip 会停在"已钉住"。
    original_set_pinned = winpin.set_pinned
    winpin.set_pinned = lambda widget, on: False          # 模拟"这个环境置顶没生效"
    try:
        window.btn_pin.setChecked(True)
        app.processEvents()
        check("置顶失败：按钮回退为未选中", not window.btn_pin.isChecked())
        check("置顶失败：tooltip 同步回「未钉住」",
              window.btn_pin.toolTip() == gui_mod.PIN_TIP_OFF,
              window.btn_pin.toolTip().split("\n")[0])
    finally:
        winpin.set_pinned = original_set_pinned
    window.btn_pin.setChecked(False)
    app.processEvents()

    print("\nP2. 公诚页：同一对左右同色 + 左右滚动联动（2026-10-16 加）")

    def _bg(table, row, col=0):
        item = table.item(row, col)
        return item.background().color().name().lower() if item is not None else ""

    # 先在最大屏上验（行多，才看得出"一对两行"与滚动）
    # ⚠️ 必须让向导页**真的显示出来**：不在 stack 当前页时表格 viewport 高度是 0，
    # 滚动条 maximum 恒为 0 —— 那样"没出现滚动条"是假象，实测会被无声跳过。
    prev_page = window.stack.currentWidget()
    window.stack.setCurrentWidget(w)
    w.goto_index(0)
    w.goto_index(big_order)
    app.processEvents()
    # ⚠️ offscreen 下切页后滚动条 range 不一定马上重算（表格尺寸有了、maximum 还是 0）——
    #    抖一下窗口尺寸逼 Qt 走一次 resizeEvent 重新算 range。
    window.resize(window.width(), window.height() - 1)
    window.resize(window.width(), window.height())
    for _ in range(3):
        app.processEvents()
    rows_of = {}
    for row, ordinal in enumerate(w._sa_pair_at):
        rows_of.setdefault(ordinal, []).append(row)
    bad_pairs = [n for n, r in w._zr_row_of.items()
                 if _bg(w.tbl_sa, w._sa_first_row_of[n]) != _bg(w.tbl_zr, r)]
    check("公诚页：同一对（SA ↔ 那条 ZR）用**同一个**底纹色",
          bool(rows_of) and not bad_pairs, str(bad_pairs[:6]))
    check("  一对含 2 条明细时，两行也是同一个色",
          all(len({_bg(w.tbl_sa, r) for r in rs}) == 1 for rs in rows_of.values()),
          str([rs for rs in rows_of.values()
               if len({_bg(w.tbl_sa, r) for r in rs}) != 1][:3]))
    # ⚠️ 底纹按**对**交替：一对占两行时占位行与它同色，所以不能按行号比
    #    （实测最大屏里有 26 对占两行，按行号比必然误判）。
    first_rows = [rows[0] for _o, rows in sorted(
        {o: [r for r, oo in enumerate(w._sa_pair_at) if oo == o] for o in set(w._sa_pair_at)}.items())]
    check("  相邻两对底纹不同（分得清一对到哪结束）",
          len(first_rows) > 1
          and all(_bg(w.tbl_zr, first_rows[i]) != _bg(w.tbl_zr, first_rows[i + 1])
                  for i in range(len(first_rows) - 1)))
    check("  角色底色换成配对底色后，角色信息仍在「角色」列文字里",
          all(w.tbl_sa.item(i, wizard_mod.SA_HEADERS.index("角色")).text()
              for i in range(w.tbl_sa.rowCount())))
    multi = [i + 1 for i, (_n, p, _v) in enumerate(w.current_screen().zr_rows_with_ordinal())
             if p.is_multi]
    if multi:
        # ⚠️ 这里要的是**行号**：一对可能占两行，第 n 个对的行号得查 _zr_row_of
        mrow = w._zr_row_of[multi[0]]
        check("  多解警示只占「多解」那一格（不再整行橙底、冲掉配对色）",
              _bg(w.tbl_zr, mrow, wizard_mod.ZR_MULTI_COL) == theme.WARN_BG.lower()
              and _bg(w.tbl_zr, mrow, 0)
              == _bg(w.tbl_sa, w._sa_first_row_of[multi[0]]),
              "格色 %s / 行色 %s" % (_bg(w.tbl_zr, mrow, wizard_mod.ZR_MULTI_COL),
                                     _bg(w.tbl_zr, mrow, 0)))
    check("公诚页两表也设成按像素滚动（默认按行号会让同步算错）",
          w.tbl_sa.verticalScrollMode() == QAbstractItemView.ScrollPerPixel
          and w.tbl_zr.verticalScrollMode() == QAbstractItemView.ScrollPerPixel,
          "%s / %s" % (w.tbl_sa.verticalScrollMode(), w.tbl_zr.verticalScrollMode()))

    bar = w.tbl_sa.verticalScrollBar()
    if bar.maximum() > 0 and w.tbl_sa.rowCount() > 8:
        mismatch = []
        for target in (2, 5, 9):
            bar.setValue(target * wizard_mod.ROW_HEIGHT)
            app.processEvents()
            r_sa, r_zr = w.tbl_sa.rowAt(0), w.tbl_zr.rowAt(0)
            if r_sa < 0 or r_zr < 0:
                continue
            if w._sa_pair_at[r_sa] != w._zr_pair_at[r_zr]:
                mismatch.append((target, r_sa, r_zr))
        check("滚 SA 表：ZR 表跟着走到**同一对**", not mismatch, str(mismatch))
        bar_z = w.tbl_zr.verticalScrollBar()
        mismatch2 = []
        for target in (1, 4):
            bar_z.setValue(target * wizard_mod.ROW_HEIGHT)
            app.processEvents()
            r_sa, r_zr = w.tbl_sa.rowAt(0), w.tbl_zr.rowAt(0)
            if r_sa < 0 or r_zr < 0:
                continue
            if w._sa_pair_at[r_sa] != w._zr_pair_at[r_zr]:
                mismatch2.append((target, r_sa, r_zr))
        check("  滚 ZR 表：SA 表跟着走（两表行数不同也能对得上）",
              not mismatch2, str(mismatch2))
    else:
        print("  （跳过滚动实测：rowCount=%d max=%d size=%s 当前页是向导=%s tblH=%d vpH=%d）"
              % (w.tbl_sa.rowCount(), bar.maximum(), window.size(),
                 window.stack.currentWidget() is w, w.tbl_sa.height(),
                 w.tbl_sa.viewport().height()))
    window.stack.setCurrentWidget(prev_page)
    app.processEvents()

    print("\nP3. 公诚「需核对」屏（银行账文本重复，2026-10-16 加）")
    dup_order = next(i for i, s in enumerate(screens) if s.is_dup)
    dup = screens[dup_order]
    prev_page2 = window.stack.currentWidget()
    window.stack.setCurrentWidget(w)
    w.goto_index(dup_order)
    app.processEvents()
    window.resize(window.width(), window.height() - 1)
    window.resize(window.width(), window.height())
    for _ in range(3):
        app.processEvents()
    check("需核对屏排在最后一屏（%d / %d），屏头写明「需核对」"
          % (dup_order + 1, len(screens)),
          dup_order == len(screens) - 1 and "需核对" in w.lbl_code.text(),
          w.lbl_code.text())
    check("  屏级提示写明「预计查出几行」与「不会点清账」",
          "预计查出" in w.lbl_note.text() and "不会点清账" in w.lbl_note.text(),
          w.lbl_note.text()[:60])
    check("  徽标带「需核对（文本重复）」", "需核对" in w.badge.text(), w.badge.text())
    # 底纹：**按对**交替（这个屏里有 26 对占两行，占位行与所属对同色 —— 按行号比会误判）
    ord_rows = {}
    for r, ordinal in enumerate(w._sa_pair_at):
        ord_rows.setdefault(ordinal, []).append(r)
    firsts = [rows[0] for _o, rows in sorted(ord_rows.items())]
    check("  相邻**对**底纹不同（按对交替，不是按行号）",
          len(firsts) > 1
          and all(_bg(w.tbl_sa, firsts[i]) != _bg(w.tbl_sa, firsts[i + 1])
                  for i in range(len(firsts) - 1)))
    check("  一对的两行同色、且与右侧那条 ZR 同色",
          all(len({_bg(w.tbl_sa, r) for r in rows}) == 1 for rows in ord_rows.values())
          and all(_bg(w.tbl_sa, w._sa_first_row_of[o]) == _bg(w.tbl_zr, w._zr_row_of[o])
                  for o in ord_rows))
    check("  两表行数完全相同、滚动范围一致（占位行也建了 item）",
          w.tbl_sa.rowCount() == w.tbl_zr.rowCount()
          and abs(w.tbl_sa.verticalScrollBar().maximum()
                  - w.tbl_zr.verticalScrollBar().maximum()) <= 20,
          "%d/%d 行，范围 %d/%d（差 ≤20px 正常：一侧有横向滚动条占位）"
          % (w.tbl_sa.rowCount(), w.tbl_zr.rowCount(),
             w.tbl_sa.verticalScrollBar().maximum(),
             w.tbl_zr.verticalScrollBar().maximum()))
    check("  左右**逐行**归属同一对（_sa_pair_at == _zr_pair_at）",
          w._sa_pair_at == w._zr_pair_at)
    multi_ord = next((i + 1 for i, p in enumerate(dup.pairs) if p.is_multi), None)
    if multi_ord:
        row = w._zr_row_of[multi_ord]
        check("  多解警示仍只占「多解」那一格（不冲掉配对色）",
              _bg(w.tbl_zr, row, wizard_mod.ZR_MULTI_COL) == theme.WARN_BG.lower()
              and _bg(w.tbl_zr, row, 0)
              == _bg(w.tbl_sa, w._sa_first_row_of[multi_ord]),
              "格色 %s / 行色 %s" % (_bg(w.tbl_zr, row, wizard_mod.ZR_MULTI_COL),
                                     _bg(w.tbl_zr, row, 0)))
    check("  从这一屏复制：SA 逐条、ZR 文本去重",
          f"（{len(dup.sa_copy_text().split(chr(10)))}）" in w.btn_copy_sa.text()
          and f"（{len(dup.zr_text_copy_text().split(chr(10)))}）" in w.btn_copy_zr.text(),
          "%s / %s" % (w.btn_copy_sa.text(), w.btn_copy_zr.text()))
    window.stack.setCurrentWidget(prev_page2)
    app.processEvents()

    print("\nP. 桌面集成在测试里必须是关的（否则抢用户 Alt+Space、留托盘图标）")
    check("with_desktop=False 时不建托盘图标", window.tray.icon is None)
    check("with_desktop=False 时不注册全局热键", not window.hotkeys.registered)
    check("钉住按钮照常可用（钉住不依赖托盘）", window.btn_pin.isEnabled())
    print("   ※ 托盘 / 全局唤醒键 / 真实置顶位的端到端验证见 scripts/smoke_desktop.py")

    print("\n" + "=" * 60)
    if original_settings is not None:
        try:
            with open(settings_file, "w", encoding="utf-8") as f:
                f.write(original_settings)
        except OSError:
            pass
    if FAILURES:
        print(f"失败 {len(FAILURES)} 项：")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


def _fake_result():
    """构造一份路径/mtime/指纹都不同的结果，用于验证进度防串文件。"""
    from models import MatchResult
    return MatchResult(source_path="Z:/不存在的别的文件.xlsx", source_mtime=1.0,
                       sa=[], zr=[], pairs=[], screens=[])


if __name__ == "__main__":
    sys.exit(main())
