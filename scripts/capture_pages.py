"""把三个页面各截一张图，用于肉眼验收（不是测试，是给人看的）。

用法：
    D:/python.exe scripts/capture_pages.py [输出目录]

⚠️ 必须用**真实平台插件**（不加 QT_QPA_PLATFORM=offscreen）：offscreen 拿不到系统字体，
中文会渲染成方框。窗口用 `WA_DontShowOnScreen` 属性隐藏，不会在屏幕上闪出来。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

# ⚠️ 用独立的设置目录：本脚本会切到收款模式，模式是**落盘**的 ——
#    不隔离就会把用户真实的「上次用的模式」改成收款。
os.environ.setdefault("QZ_SETTINGS_DIR",
                      os.path.join(ROOT, "tests", "_settings_test"))

WORKSPACE = os.path.dirname(ROOT)
DESKTOP = os.path.dirname(WORKSPACE)   # 用户有时把导出表放桌面
SOURCE = os.environ.get("QZ_XLSX", os.path.join(WORKSPACE, "清账管理全部导出.xlsx"))


def mode_index(window, key):
    """按模式键找下拉框下标（公诚隐藏后下标会变，不能写死 0/1/2/3）。"""
    for i in range(window.mode_combo.count()):
        if window.mode_combo.itemData(i) == key:
            return i
    raise ValueError("下拉框里没有模式 %r：%s" % (
        key, [window.mode_combo.itemData(i) for i in range(window.mode_combo.count())]))


def check_combo_popup(window, outdir):
    """展开「业务模式」下拉、造一个悬浮态，截图并**用像素采样验三态配色**。

    为什么放在这个脚本而不是回归测试里：**离屏平台渲染不出弹层**
    （实测整层全黑、行高也不生效），所以只能真实平台验；回归测试那边只断言样式表结构。

    ⚠️ 悬浮只能靠**合成一个 HoverMove 事件**造 —— `QtTest.mouseMove` 在这台机器上
       会把进程直接干掉（试过：SIGTERM、无任何输出），别用它。
    """
    from collections import Counter

    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtGui import QHoverEvent
    from PySide6.QtWidgets import QApplication

    combo = window.mode_combo
    combo.showPopup()
    QApplication.processEvents()
    view = combo.view()
    view.viewport().setAttribute(Qt.WA_Hover, True)
    row1 = view.visualRect(view.model().index(1, 0))          # 第 2 项当"被划过"的那一项
    QApplication.sendEvent(view.viewport(),
                           QHoverEvent(QEvent.HoverMove, row1.center(), QPoint(0, 0)))
    QApplication.processEvents()
    img = view.grab().toImage()

    def bg(idx):
        """取该项右侧一条（避开文字）出现次数最多的颜色。"""
        rr = view.visualRect(view.model().index(idx, 0))
        return Counter(img.pixelColor(x, rr.center().y()).name()
                       for x in range(rr.right() - 40, rr.right() - 4)).most_common(1)[0][0]

    print("  下拉展开态：项高 %d px" % view.sizeHintForRow(0))
    bad = 0
    for label, idx, expect in (("选中（当前模式）", 0, "#ecf2fe"),
                               ("鼠标划过", 1, "#f3f3f3"),
                               ("常态", 2, "#ffffff")):
        got = bg(idx)
        ok = got == expect
        bad += 0 if ok else 1
        print("    %s %-14s 期望 %s 实测 %s" % ("[OK]" if ok else "[!!]", label, expect, got))
    path = os.path.join(outdir, "13_业务模式下拉展开.png")
    img.save(path)
    print("已截图", path)
    combo.hidePopup()
    QApplication.processEvents()
    return bad == 0


def main():
    outdir = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "results", "截图")
    os.makedirs(outdir, exist_ok=True)

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    import appsettings
    import engine
    import modes
    import theme
    import version

    # 截图工具要覆盖公诚向导页（其余页面共用 PairPage，但公诚页是独立实现）。
    # 临时恢复公诚；文件末尾会用"实际隐藏态"的第二个窗口重截下拉框（13_）。
    modes.HIDDEN_MODES = ()

    # ⚠️ 截图必须走**自动填单版**的真实路径（与 main_auto.py 完全一致的改写）：
    #    否则 gui 不会创建「对准网页」这类版本专有控件，截出来的图跟用户实际看到的
    #    不是同一个界面 —— 2026-10-14 用户就是看着没有「对准网页」的截图来问
    #    "按钮功能哪去了"。截图是验收材料，必须与被验收的程序一致。
    version.AUTO_VARIANT = True
    version.APP_NAME = version.AUTO_NAME
    version.VERSION = version.AUTO_VERSION
    version.FULL_NAME = version.AUTO_FULL_NAME
    version.DISPLAY_NAME = version.AUTO_DISPLAY_NAME

    from gui import MainWindow

    app = QApplication(sys.argv[:1])
    theme.apply(app)

    # 截图不该抢用户的 Alt+Space，也不该在通知区留下图标 → 关掉桌面集成
    window = MainWindow(with_desktop=False)
    window.setAttribute(Qt.WA_DontShowOnScreen, True)
    window.resize(1240, 800)
    window.show()

    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.No)
    result = engine.analyze(SOURCE)
    window._on_loaded(result)

    shots = []

    def snap(name):
        """⚠️ 必须**当场** grab：`grab()` 抓的是调用那一刻的画面，
        攒到最后统一抓的话，五张图会全是最终页面的状态。"""
        app.processEvents()
        print(f"   [{name}] 浮标是否可见: {not window.toast.isHidden()}")
        shots.append((name, window.grab()))
    # 1) 向导页：最大编号屏（24 对 → SA 48 条 / ZR 24 条，最能体现「整组复制」）
    screens = result.screens
    big_code = max((s for s in screens if s.kind == "code"), key=lambda s: s.pair_count)
    window.nav_group.button(0).setChecked(True)
    window._switch_page(0)
    window.wizard.goto_index(big_code.order - 1)
    snap("1_向导_最大编号屏")

    # 2) 向导页：多解屏（ZR 表多解标 + 提示条）
    multi = next((i for i, s in enumerate(screens) if s.is_multi_count), None)
    if multi is not None:
        window.wizard.goto_index(multi)
        snap("2_向导_多解屏")

    # 3) 向导页：普通小屏 + 几屏已处理 + 复制浮标
    for order in range(3):
        window.wizard.goto_index(order)
        window.wizard.mark_done()
    window.wizard.goto_index(4)
    window._show_toast("已复制 SA 凭证号（4 条）")
    # 截图期间停掉自动消失定时器：脚本里的 processEvents() 会一次性冲刷累积的
    # 延迟删除，耗时可能超过 1.4 秒，浮标会在 grab 之前就自动消失（应用里不会）。
    window._toast_timer.stop()
    snap("3_向导_已处理与浮标")
    window._hide_toast()          # 后面几张别带着浮标，否则看着像常驻提示

    # 4) 总览页
    window.nav_group.button(1).setChecked(True)
    window._switch_page(1)
    snap("4_全部配对总览")

    # 5) 未匹配页
    window.nav_group.button(2).setChecked(True)
    window._switch_page(2)
    snap("5_未匹配清单")

    # 5b) 公诚「需核对」屏（2026-10-16 加：银行账文本重复的对搬到最后这一屏）
    #     要肉眼确认：屏头/徽标/提示条说清了「为什么在这、会多命中几行」。
    dup_screen = next((s for s in screens if s.is_dup), None)
    if dup_screen is not None:
        window.nav_group.button(0).setChecked(True)
        window._switch_page(0)
        window.wizard.goto_index(dup_screen.order - 1)
        window._hide_toast()
        snap("5b_向导_需核对屏（银行账文本重复）")

    # 6) 收款模式页（一对一左右对照 + 起始序号 / 批量档位 / 每批间隔确认 / 下一批）
    #    附一张**最小窗口**（1080×620）的，专门看窄窗口下按钮和文字会不会被挤掉。
    receipt_src = os.environ.get(
        "QZ_RECEIPT_XLSX", os.path.join(WORKSPACE, "清账管理全部导出收款.xlsx"))
    if os.path.isfile(receipt_src):
        import receipt_engine

        window._on_mode_changed(mode_index(window, modes.MODE_RECEIPT))
        window._on_pair_loaded(receipt_engine.analyze_receipt(receipt_src))
        window._hide_toast()          # 切模式的浮标别糊在截图右上角
        # 把「开始下一批」点亮，顺便截它在等待态的样子
        window.receipt.set_waiting(True, 2, 5)
        snap("8_收款模式界面")
        window.receipt.set_waiting(False)
        window.resize(*window.minimumSize().toTuple())
        snap("9_收款模式界面_最小窗口")
        window.resize(1240, 800)
        window._on_mode_changed(mode_index(window, modes.MODE_GONGCHENG))
    else:
        print("  （跳过收款模式截图：未找到收款源表）")

    # 6b) 收款多对一（2026-10-30 加）—— 一对多：左表 2 行 SA、右表 1 行 ZR 占 2 行
    #     用用户给的样例凭证（3,865.98 + 60.00 = 3,925.98）造一份小结果，
    #     真实导出表里目前没有这种拆单收款的业务，用它才能看到「多对一」长什么样。
    from decimal import Decimal as _D

    import receipt_m2o_engine
    from models import Voucher as _Voucher

    window._on_mode_changed(mode_index(window, modes.MODE_RECEIPT_M2O))
    window._hide_toast()
    snap("30_收款多对一_空状态")

    # 优先用用户 2026-10-30 给的真实表（4 对，其中 2 对「部分同名」会标橙）；
    # 没有这份表时才用样例凭证造一份，保证截图脚本在任何机器上都能跑完。
    m2o_src = os.environ.get(
        "QZ_M2O_XLSX", os.path.join(DESKTOP, "清账管理全部导出 (收款一对多).xlsx"))
    if os.path.isfile(m2o_src):
        window._on_pair_loaded(receipt_m2o_engine.analyze_m2o(m2o_src))
        window._hide_toast()
        snap("31_收款多对一（真实表：2 对匹配，2 条收款对象不一致未配）")
        window._on_mode_changed(mode_index(window, modes.MODE_GONGCHENG))

    _company = "内蒙古泰昕通信网络工程有限责任公司"
    _sa = [
        _Voucher(excel_row=2, kind="SA", voucher_no="0100068174", vtype="SA",
                 date="2026-10-16", amount=_D("3865.98"),
                 text="收%s未确认款项" % _company),
        _Voucher(excel_row=3, kind="SA", voucher_no="0100067638", vtype="SA",
                 date="2026-10-28", amount=_D("60.00"),
                 text="收%s款项" % _company),
    ]
    _zr = [
        _Voucher(excel_row=4, kind="ZR", voucher_no="4810000351", vtype="ZR",
                 date="2026-10-16", amount=_D("-3925.98"),
                 text="1000000165464_DFSB_1000000165464_%s_6202000000000000001"
                      % _company),
    ]
    if not os.path.isfile(m2o_src):
        window._on_pair_loaded(receipt_m2o_engine.build_m2o_result(
            _sa, _zr, source_path=os.path.join(WORKSPACE, "收款多对一示例.xlsx")))
        window._hide_toast()
        snap("31_收款多对一_一对多样例")
        window._on_mode_changed(mode_index(window, modes.MODE_GONGCHENG))

    # 7) 资金归集模式页（与收款同一份 PairPage，只是列头多一列「方向」）
    pooling_src = os.environ.get(
        "QZ_POOLING_XLSX", os.path.join(WORKSPACE, "清账管理全部导出 (4).xlsx"))
    if os.path.isfile(pooling_src):
        import pooling_engine

        window._on_mode_changed(mode_index(window, modes.MODE_POOLING))
        window._hide_toast()
        snap("10_资金归集模式界面_空状态")     # 还没选文件时的引导文案
        window._on_pair_loaded(pooling_engine.analyze_pooling(pooling_src))
        window._hide_toast()
        snap("11_资金归集模式界面")
        window.resize(*window.minimumSize().toTuple())
        snap("12_资金归集模式界面_最小窗口")
        window.resize(1240, 800)
        window._on_mode_changed(mode_index(window, modes.MODE_GONGCHENG))
    else:
        print("  （跳过资金归集模式截图：未找到源表）")

    # 7b) 金额配平快捷模式页（2026-10-15 加）—— 同一份 PairPage，
    #     左表多一列「类型」，一对可能含**两条 SA**（本金 + 利息），
    #     所以要肉眼确认「两条拼一格 + 金额与右侧相反」的呈现没走样。
    balance_src = os.environ.get(
        "QZ_BALANCE_XLSX", os.path.join(WORKSPACE, "清账管理全部导出 (7).xlsx"))
    if os.path.isfile(balance_src):
        import balance_engine

        window._on_mode_changed(mode_index(window, modes.MODE_BALANCE))
        window._hide_toast()
        snap("15_金额配平模式界面_空状态")
        window._on_pair_loaded(balance_engine.analyze_balance(balance_src))
        window._hide_toast()
        snap("16_金额配平模式界面")
        window.resize(*window.minimumSize().toTuple())
        snap("17_金额配平模式界面_最小窗口")
        window.resize(1240, 800)
        # 导航栏有三页（用户 2026-10-16 要求把「配平」类型单独开一页，排在第 2 位）
        window._switch_page(1)          # 仅配平
        window._hide_toast()
        snap("18_金额配平模式_仅配平页")
        window._switch_page(2)          # 未匹配清单
        window._hide_toast()
        snap("19_金额配平模式_未匹配清单")
        window._switch_page(0)
        window._on_mode_changed(mode_index(window, modes.MODE_GONGCHENG))
    else:
        print("  （跳过金额配平模式截图：未找到源表）")

    # 7c) 税金对账清账（2026-10-19 加）—— 两个文件、一对多（左一条 SA / 右多条 ZR）
    tax_src = os.environ.get(
        "QZ_TAX_XLSX", os.path.join(WORKSPACE, "税金1019.XLSX"))
    tre_src = os.environ.get(
        "QZ_TREASURY_XLSX", os.path.join(WORKSPACE, "清账管理全部导出 (9).xlsx"))
    if os.path.isfile(tax_src) and os.path.isfile(tre_src):
        import tax_engine

        window._on_mode_changed(mode_index(window, modes.MODE_TAX))
        window._hide_toast()
        snap("24_税金模式_空状态")
        window._tax_path = tax_src
        window._treasury_path = tre_src
        window._on_tax_loaded(tax_engine.analyze_tax(tax_src, tre_src))
        window._hide_toast()
        snap("25_税金模式界面")
        # 每对 ZR 下面那行「Σ 本对小计」+ 勾上第一对后的「✓ 已清账」一起留证：
        # 小计行灰底、金额加粗，且**不写状态列**（清账只标真 ZR 行）。
        window.tax.mark_cleared([window.tax._pairs()[0].index])
        snap("27_税金模式_小计行与已清账")
        window.resize(*window.minimumSize().toTuple())
        snap("26_税金模式界面_最小窗口")
        window.resize(1240, 800)
        window._on_mode_changed(mode_index(window, modes.MODE_GONGCHENG))
    else:
        print("  （跳过税金模式截图：未找到税金明细账或司库待清账）")

    # 8) 业务模式下拉的展开态 —— 顺便**用像素采样验三态配色**
    #    （离屏平台渲染不出弹层，所以这项只能在真实平台验，测试里只断言样式表结构）
    check_combo_popup(window, outdir)

    # 8b) 实际用户界面：公诚已隐藏，用第二个窗口重截下拉框（覆盖上面的四项版本）。
    #     上半段恢复公诚只是为了截向导页，不代表用户能看到它。
    modes.HIDDEN_MODES = (modes.MODE_GONGCHENG,)
    hidden = MainWindow(with_desktop=False)
    hidden.setAttribute(Qt.WA_DontShowOnScreen, True)
    hidden.resize(1240, 800)
    hidden.show()
    app.processEvents()
    check_combo_popup(hidden, outdir)
    hidden.close()

    saved = []
    for name, pixmap in shots:
        path = os.path.join(outdir, f"{name}.png")
        pixmap.save(path)
        saved.append(path)
        print("已截图", path)
    # 6) 顶栏「钉住」按钮的两种状态对比图。
    #    按钮只有 ~80px 宽，整窗截图里根本看不出区别，所以裁顶栏右侧放大后上下拼接。
    original_pinned = appsettings.load().get("pinned", False)
    states = []
    for state, tag in ((False, "off"), (True, "on")):
        window.btn_pin.setChecked(state)      # 会真的置顶（这就是要给人看的状态）
        app.processEvents()
        path = os.path.join(outdir, f"_pin_{tag}.png")
        window.grab().save(path)
        states.append(path)
    window.btn_pin.setChecked(original_pinned)   # 还原用户自己的钉住偏好

    try:
        from PIL import Image

        box = (window.width() - 160, 0, window.width(), 58)
        tiles = [Image.open(p).crop(box) for p in states]
        scale = 3
        tw, th = tiles[0].width * scale, tiles[0].height * scale
        canvas = Image.new("RGB", (tw, th * len(tiles) + 10), "#FFFFFF")
        for i, tile in enumerate(tiles):
            canvas.paste(tile.resize((tw, th), Image.LANCZOS), (0, i * (th + 10)))
        compare = os.path.join(outdir, "6_顶栏_钉住按钮两态.png")
        canvas.save(compare)
        saved.append(compare)
        print("已截图", compare, "（上=未钉住，下=已钉住）")
    except Exception as exc:                          # noqa: BLE001 —— 对比图只是给人看
        print("拼对比图失败（不影响其它截图）：", exc)
    finally:
        for p in states:
            try:
                os.remove(p)
            except OSError:
                pass
    return saved


if __name__ == "__main__":
    main()
