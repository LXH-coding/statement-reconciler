"""主窗口：装配模式切换、导航、向导页、总览页、未匹配页、收款对照页。

两种业务模式（顶栏可切，见 modes.py）：
- **公诚咨询对账清账**：按编号分屏向导，一屏一组，点「已处理」跳下一屏
- **收款对账清账一对一**：左右对照表（序号 1..N 对应），按批自动填单清账

外部动作（读文件、导出 Excel、自动填单）都放后台线程，避免上千行数据时界面卡住。

桌面集成（顶栏「钉住」、最小化到托盘、全局唤醒键）三件事的共同原则：
**任何一项失败都只影响它自己**，绝不牵连核对功能本身；并且每一条"看起来没生效"的
路径都要能说出来（注册不上就说被占用、托盘不可用就退化成最小化到任务栏），
否则用户只会觉得"这功能坏了"。
"""
import ctypes
import os
import sys
import threading
from decimal import Decimal

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
    QShortcut,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import appicon
import appsettings
import balance_engine
import engine
import hotkey as hotkey_mod
import modes
import monthend_engine
import pooling_engine
import progress_store
import receipt_engine
import receipt_m2o_engine
import report_export
import tax_engine
import theme
import tray as tray_mod
import version
import winpin
from pages import OverviewPage, UnmatchedPage
from pair_page import (BalancePage, MARGIN_SPECS, MonthEndDiffPage, MonthEndPage,
                       PairPage, PoolingPage, ReceiptM2OPage, ReceiptPage, TaxPage)
from wizard import WizardPage

if version.AUTO_VARIANT:
    # 自动填单测试版才用得到（后台模式与网页交互都在 webauto 里，与匹配逻辑完全隔离）
    from webauto import session as webauto_session


def pin_pixmap(color, size=13, dpr=1.0):
    """图钉图标：帽 + 上宽下窄的身 + 针。

    用 QPainter 现画而不是用字体符号（📌）：不依赖系统字体是否带对应字形，
    避免在部分机器上渲染成方框（同类问题在标题栏按钮上踩过）。

    ⚠️ 形状用**填充**而不是描边：13px 下 1px 级的细线会糊成一团看不出是什么，
    填充的实心块在这个尺寸上才认得出。
    """
    pixels = max(1, int(round(size * dpr)))
    pm = QPixmap(pixels, pixels)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    tint = QColor(color)
    c = size / 2.0

    p.setPen(Qt.NoPen)
    p.setBrush(tint)
    p.fillRect(QRectF(c - 4.6, c - 4.7, 9.2, 1.7), tint)          # 顶上的压片
    p.drawPolygon(QPolygonF([                                       # 上宽下窄的身
        QPointF(c - 3.2, c - 3.0), QPointF(c + 3.2, c - 3.0),
        QPointF(c + 1.8, c + 1.3), QPointF(c - 1.8, c + 1.3)]))

    pen = QPen(tint, max(1.0, size * 0.11))                         # 针
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawLine(QPointF(c, c + 1.3), QPointF(c, c + 5.6))
    p.end()
    return pm


PIN_TIP_ON = ("已钉住：窗口始终显示在其它程序之上，点别的窗口也不会被挡住。\n"
              "窗口位置照旧可以随便拖。再点一下取消。")
PIN_TIP_OFF = ("钉住窗口：让窗口始终显示在其它程序之上——\n"
               "点其它窗口、切到别的程序，它都留在最前面，不会被盖住。\n"
               "（本程序里叫钉住，效果就是系统的「总在最前」）")


class PinButton(QPushButton):
    """顶栏的「钉住」按钮：自绘图钉 + 状态由 QSS 的 `:checked` 表达。"""

    def __init__(self, parent=None):
        super().__init__("钉住", parent)
        self.setObjectName("pinButton")
        self.setCheckable(True)
        self.setFocusPolicy(Qt.NoFocus)             # 不抢焦点，避免影响快捷键
        self.setCursor(Qt.PointingHandCursor)
        self.setIconSize(QSize(13, 13))
        self.setToolTip(PIN_TIP_OFF)
        self.toggled.connect(self._sync_look)
        self._sync_look(self.isChecked())

    def _sync_look(self, on):
        self.setToolTip(PIN_TIP_ON if on else PIN_TIP_OFF)
        color = theme.TEXT_ON_BRAND if on else theme.TEXT_SECONDARY
        self.setIcon(QIcon(pin_pixmap(color, 13, self.devicePixelRatioF() or 1.0)))

    def sync_state(self, on=None):
        """把**外观**（图标颜色 / tooltip）同步到给定状态。

        ⚠️ 这是钉住按钮最容易漏的一步：`_on_pin_toggled` 在置顶失败时会
        `blockSignals(True)` + `setChecked(actual)` 回退按钮，但信号被挡住后
        `toggled → _sync_look` 不会执行 —— 结果按钮已经弹回未选中，图标/tooltip
        却还停在"已钉住"。必须显式补这一下。
        """
        self._sync_look(self.isChecked() if on is None else bool(on))


class Worker(QThread):
    """把耗时活儿（读 Excel、写 Excel）挪到后台，界面不卡。"""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        try:
            self.done.emit(self._fn())
        except Exception as exc:                      # noqa: BLE001 —— 要把原因显示给用户
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class MainWindow(QMainWindow):
    # 配对模式（收款 / 资金归集）：每批完成时从后台线程回主线程刷新界面
    # (批号, 总批数, 是否成功, 已清账的 pair.index 列表, 该批的日志行)
    pair_batch = Signal(int, int, bool, list, list)
    # 手动档：一批做完、后台线程已经挂起在等用户点「开始下一批」(刚完成的批号, 总批数)
    pair_waiting = Signal(int, int)

    WANT_W, WANT_H = 1180, 760          # 期望的默认尺寸（实际会按屏幕收窄）
    # 顶栏文件名最多占多少像素（超了中间省略）。
    # ⚠️ 不设上限的后果：QLabel 的最小宽度**就是整串文字的宽度**，导出表名一长
    #（常带「(4)」「- 副本」），顶栏总最小宽就超过窗口 —— Qt 布局宁可溢出也不压 QLabel，
    # 右侧的「对准网页」「钉住」会被挤出可视区（=用户说的"按钮哪去了"）。
    FILE_LABEL_MAX = 240

    def _default_size(self):
        """默认窗口尺寸：期望 1180×760，但**不超过屏幕可用区**。

        ⚠️ 实测（2026-10-13）：写死 1180×760 在 1288×708 的屏幕上会高出 52px，
        窗口底部的执行日志与按钮被顶出屏幕 —— 用户说的"显示不完整"就是它。
        留 40px 给任务栏和边缘，且不低于最小尺寸。
        """
        w, h = self.WANT_W, self.WANT_H
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            w = min(w, max(self.minimumWidth(), avail.width() - 40))
            h = min(h, max(self.minimumHeight(), avail.height() - 40))
        return w, h

    def __init__(self, with_desktop=True, start_hidden=False):
        """`with_desktop=False` 只用于自动化测试：不建托盘图标、不注册全局快捷键。

        ⚠️ 测试务必关掉它——托盘会在通知区留下图标，全局快捷键会去抢用户的按键，
        两者都是"跑一次测试就污染这台机器"的行为（模块本身另有独立断言覆盖）。
        """
        super().__init__()
        self.setWindowTitle(version.AUTO_DISPLAY_NAME if version.AUTO_VARIANT
                            else version.DISPLAY_NAME)
        self.setWindowIcon(appicon.app_icon())
        # ⚠️ 默认尺寸**不能超过屏幕可用区**：写死 1180×760 在 1288×708 的屏幕上
        #    会高出屏幕 52px，底部的执行日志与按钮就被顶出可视区了（"显示不完整"）。
        #    最小宽度定 1080：收款模式左右两张表并排，窄于这个「状态」列会被推出可视区。
        self.setMinimumSize(1080, 620)
        self.resize(*self._default_size())

        self.result = None
        # 配对模式（收款 / 资金归集）的分析结果 —— 同一时刻只可能有一个模式的
        # 结果在手上（切换模式会清空），所以两个模式共用这一个字段。
        self.pair_result = None
        # 税金模式要两个文件：税金明细账 + 司库待清账
        self._tax_path = ""
        self._treasury_path = ""
        # 程序内部同步下拉框选中项时的递归锁（setCurrentIndex 会再触发一次信号）
        self._mode_locked = False
        self._auto_stop = False
        # 批间确认：后台线程等「开始下一批」用的闸门（不勾「每批间隔确认」时为 None）
        self._next_event = None
        self._worker = None
        self._auto_worker = None
        self._overview_dirty = True
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._hide_toast)

        self.with_desktop = with_desktop
        self.start_hidden = bool(start_hidden)
        # 窗口还没显示前的置顶恢复不算"用户点击"：只应用状态，不弹「已钉住」浮标。
        self._pin_ready = False
        self.settings = appsettings.load()
        self.mode = self.settings.get("mode") or modes.DEFAULT
        # 隐藏的模式（2026-10-19 起是公诚）即使落在 settings 里也不能恢复成当前页，
        # 否则用户会看到一个下拉框里根本没有的页面。
        if not modes.is_visible(self.mode):
            self.mode = modes.DEFAULT
        self.tray = tray_mod.TrayController(self)
        self.hotkeys = hotkey_mod.HotkeyManager(self)
        self._quit_requested = False

        self._build()
        self._polish_buttons()
        self.pair_batch.connect(self._on_pair_batch)
        self._wire_shortcuts()
        self._setup_desktop()
        self._apply_mode_ui()
        self._update_stats()
        self._pin_ready = True

    def _polish_buttons(self):
        """统一所有按钮的"可点"外观：手型光标 + 悬停/按下态由 theme.py 的 QSS 给。

        用户 2026-10-16：「程序所有模式下的按钮点击的时候都要有效果反馈」——
        光标是**鼠标移上去第一眼**的反馈（有些按钮原来没有，看着像块死板子）；
        按下的一瞬间由 `:pressed` 给（见 theme.py，`#segTab`/`#pinButton` 这次补齐了）。
        ⚠️ 一处统一设置，别在每个按钮上各写一遍（漏一个就是一个"点着没反应"的按钮）。
        """
        for btn in self.findChildren(QPushButton):
            if btn.cursor().shape() != Qt.PointingHandCursor:
                btn.setCursor(Qt.PointingHandCursor)

    # ------------------------------------------------------------------ 构建
    def _build(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 顶部工具栏 ----
        # ⚠️ 别在这里 `top.setStyleSheet(...)`：**父控件上的内联样式表会盖住子控件的
        # 应用级样式表**（Qt 的层叠规则），会把「选择 Excel」主按钮的背景冲成白色，
        # 白字白底 → 按钮看不见。样式统一走 theme.py 里的 `#topBar` 规则。
        top = QFrame()
        top.setObjectName("topBar")
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(16, 12, 16, 12)
        top_layout.setSpacing(12)

        # ---- 业务模式：下拉选择（2026-10-14 由三个并排分段按钮改成下拉）----
        # 改的理由：三段按钮占掉顶栏左半边，选中态还是品牌蓝 —— 与紧挨着的
        # 「选择 Excel」主按钮**两个蓝块抢视线**，主次反而糊了；
        # 下拉只占一个控件位，品牌蓝也就还给了主操作。
        # 三种模式的表结构与口径完全不同，所以**切换后要重新选文件**
        # （沿用旧结果会让人拿另一套口径去读数字，比清空危险得多）。
        lbl_mode = QLabel("业务模式")
        lbl_mode.setProperty("role", "fieldLabel")
        top_layout.addWidget(lbl_mode)

        self.mode_combo = QComboBox()
        self.mode_combo.setObjectName("modeCombo")
        self.mode_combo.setFocusPolicy(Qt.NoFocus)
        self.mode_combo.setCursor(Qt.PointingHandCursor)
        for key, text in modes.combo_modes():
            self.mode_combo.addItem(text, key)
        self.mode_combo.setCurrentIndex([k for k, _t in modes.combo_modes()].index(self.mode))
        self.mode_combo.setToolTip(
            "先定业务模式，再选源文件。\n各口径的配对规则完全不同，"
            "切换后会清空当前结果并要求重新选文件。")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        top_layout.addWidget(self.mode_combo)
        top_layout.addSpacing(8)

        self.btn_open = QPushButton("选择 Excel")
        self.btn_open.setObjectName("primaryButton")
        self.btn_open.clicked.connect(self.choose_file)
        top_layout.addWidget(self.btn_open)

        # 税金模式专用：两个文件入口（用户 2026-10-19）
        self.btn_open_tax = QPushButton("上传税金明细账")
        self.btn_open_tax.setToolTip("第一步：选择税金明细账（如 税金1019.XLSX）")
        self.btn_open_tax.clicked.connect(self.choose_tax_file)
        self.btn_open_tax.setVisible(False)
        top_layout.addWidget(self.btn_open_tax)

        self.btn_open_treasury = QPushButton("上传司库待清账")
        self.btn_open_treasury.setToolTip("第二步：选择司库待清账（如 清账管理全部导出 (9).xlsx）")
        self.btn_open_treasury.clicked.connect(self.choose_treasury_file)
        self.btn_open_treasury.setVisible(False)
        top_layout.addWidget(self.btn_open_treasury)

        self.lbl_file = QLabel("尚未选择文件")
        self.lbl_file.setProperty("role", "hint")
        top_layout.addWidget(self.lbl_file)

        top_layout.addStretch(1)

        self.lbl_stats = QLabel("")
        self.lbl_stats.setProperty("role", "statChip")   # 浅底胶囊：读起来像"状态"而不是飘着的灰字
        top_layout.addWidget(self.lbl_stats)

        self.btn_export = QPushButton("导出处理后 Excel")
        self.btn_export.setEnabled(False)
        self.btn_export.clicked.connect(self.export_excel)
        top_layout.addWidget(self.btn_export)

        # 自动填单（测试期）：手工兜底对准。与「自动填写查询」配套，仅测试版有。
        if version.AUTO_VARIANT:
            self.btn_calibrate = QPushButton("对准网页")
            self.btn_calibrate.setToolTip(
                "平时**不用管**：每次自动填写都会实时按页面标签定位，\n"
                "缩放切换、窗口挪动、换显示器都不影响。\n"
                "只有网页大改版（标签文字都变了）时才需要点这里手工兜底。")
            self.btn_calibrate.clicked.connect(self.recalibrate_web)
            top_layout.addWidget(self.btn_calibrate)

        # 钉住：窗口控制类操作，刻意放在顶栏最右端——离「导出」这类主操作远一点，
        # 这个按钮一天要点很多次，挨着主按钮容易误点。
        top_layout.addSpacing(4)
        self.btn_pin = PinButton()
        self.btn_pin.toggled.connect(self._on_pin_toggled)
        top_layout.addWidget(self.btn_pin)

        root.addWidget(top)

        # ---- 分段导航 ----
        nav = QWidget()
        self.nav = nav                      # 收款模式只有一个页面，整条导航要能藏起来
        nav_layout = QHBoxLayout(nav)
        nav_layout.setContentsMargins(16, 10, 16, 0)
        nav_layout.setSpacing(8)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for idx, text in enumerate(("配对向导", "全部配对", "未匹配清单")):
            btn = QPushButton(text)
            btn.setObjectName("segTab")
            btn.setCheckable(True)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setChecked(idx == 0)
            self.nav_group.addButton(btn, idx)
            nav_layout.addWidget(btn)
        nav_layout.addStretch(1)
        # 保证金匹配模式三页共用的筛选（默认全部 / 仅一对一 / 多对一·一对多）。
        # 放在导航同一行右侧，切页保留；其它模式隐藏整组。
        self.margin_filter_bar = QWidget()
        mfl = QHBoxLayout(self.margin_filter_bar)
        mfl.setContentsMargins(0, 0, 0, 0)
        mfl.setSpacing(6)
        self.lbl_margin_filter = QLabel("筛选：")
        self.lbl_margin_filter.setProperty("role", "muted")
        mfl.addWidget(self.lbl_margin_filter)
        self.margin_filter_combo = QComboBox()
        self.margin_filter_combo.addItem("默认全部", "all")
        self.margin_filter_combo.addItem("仅一对一", "one")
        self.margin_filter_combo.addItem("多对一 / 一对多", "multi")
        self.margin_filter_combo.setFixedWidth(150)
        self.margin_filter_combo.setToolTip(
            "三页共用筛选：\n"
            "· 默认全部：显示本页所有对\n"
            "· 仅一对一：1 条 SA ↔ 1 条 ZR\n"
            "· 多对一 / 一对多：任一侧超过 1 条（如「本金 + 利息」两条 SA 对一条 ZR）")
        self.margin_filter_combo.currentIndexChanged.connect(self._on_margin_filter)
        mfl.addWidget(self.margin_filter_combo)
        self.margin_filter_bar.setVisible(False)
        nav_layout.addWidget(self.margin_filter_bar)
        self.nav_group.idClicked.connect(self._switch_page)
        root.addWidget(nav)

        # ---- 页面容器 ----
        self.stack = QStackedWidget()
        self.wizard = WizardPage()
        self.overview = OverviewPage()
        self.unmatched = UnmatchedPage()
        # 两个配对模式各一页（同一份 PairPage 实现，只差 PageSpec）：
        # 信号都接到同一批处理函数上，函数内部用 `_pair_page()` 认当前那一页。
        self.receipt = ReceiptPage()
        self.receipt_m2o = ReceiptM2OPage()
        self.pooling = PoolingPage()
        self.balance = BalancePage()
        self.tax = TaxPage()
        # 「仅配平，需核对」页（用户 2026-10-16）：同一份 BalancePage，收两类对 ——
        # ① kind == 配平（跨编号兜底配出来的）②银行账文本在整张表里重复、本页覆盖不全
        # （网页按「文本」搜索会多命中）的。反过来「配对结果」页只留 收款 + 保证金，
        # 且文本覆盖一定完整（BALANCE_SPEC.risky == "clean"）→ 能照数核对。
        self.balance_only = BalancePage(only_balance=True)
        # 保证金匹配模式三页（2026-12-28）：全部 / 退保证金 / 收保证金，共用筛选栏
        self.margin_all = PairPage(MARGIN_SPECS[0])
        self.margin_return = PairPage(MARGIN_SPECS[1])
        self.margin_collect = PairPage(MARGIN_SPECS[2])
        self.monthend = MonthEndPage()
        self.monthend.copy_amount_sa.connect(lambda t: self._copy(t, "SA 金额"))
        self.monthend.copy_amount_zr.connect(lambda t: self._copy(t, "ZR 金额"))
        self.monthend_diff = MonthEndDiffPage()
        for page in self._pair_pages():
            page.run_requested.connect(self._on_pair_run)
            page.cancel_requested.connect(self._on_pair_cancel)
            page.next_requested.connect(self._on_pair_next)
            page.cleared_changed.connect(self._update_stats)
            page.copy_sa.connect(lambda t: self._copy(t, "SA 凭证号"))
            page.copy_zr.connect(lambda t: self._copy(t, "ZR 文本"))
            page.hint.connect(self._show_toast)     # 按钮点击反馈（批量档位 / 每批间隔确认…）
        self.pair_waiting.connect(self._on_pair_waiting)
        for page in (self.wizard, self.overview, self.unmatched, self.monthend_diff) + self._pair_pages():
            self.stack.addWidget(page)
        root.addWidget(self.stack, 1)

        # ---- 复制反馈浮标 ----
        self.toast = QLabel("", central)
        self.toast.setProperty("role", "toast")
        self.toast.setAlignment(Qt.AlignCenter)
        self.toast.setVisible(False)

    def _wire_shortcuts(self):
        # 按钮全部 NoFocus，快捷键挂在窗口上，走到哪一页都有效
        def key(seq, slot):
            QShortcut(QKeySequence(seq), self, slot)

        key(Qt.Key_Return, self.wizard.copy_sa_clicked)
        key("Shift+Return", self.wizard.copy_zr_clicked)
        key(Qt.Key_Space, self.wizard.mark_done)
        key(Qt.Key_Right, self.wizard.goto_next)
        key(Qt.Key_Left, self.wizard.goto_prev)
        key("S", self.wizard.skip)
        key("Ctrl+O", self.choose_file)
        key("Ctrl+E", self.export_excel)

        self.wizard.copy_sa.connect(lambda t: self._copy(t, "SA 凭证号"))
        self.wizard.copy_zr.connect(lambda t: self._copy(t, "ZR 文本"))
        self.wizard.copy_zr_no.connect(lambda t: self._copy(t, "ZR 凭证号"))
        self.wizard.processed.connect(self._on_processed)
        self.wizard.skipped.connect(lambda _: self._save_progress())
        self.wizard.index_changed.connect(lambda _: self._save_progress())
        if version.AUTO_VARIANT:
            self.wizard.auto_fill.connect(self._on_auto_fill)
        self.overview.open_pair.connect(self._open_pair)

    # ------------------------------------------------------------ 桌面集成
    def _setup_desktop(self):
        """恢复钉住状态、建立托盘、注册全局唤醒键。

        钉住与托盘都尽量争取，但**任何一项失败都不影响核对功能**：
        钉不住就只是不能置顶，托盘起不来就退化成「最小化到任务栏」。
        """
        if self.settings.get("pinned"):
            self.btn_pin.setChecked(True)      # toggled → _on_pin_toggled 会真正去置顶

        if not self.with_desktop:
            return

        self.tray.show_requested.connect(self.restore_from_tray)
        self.tray.pin_toggled.connect(self.btn_pin.setChecked)
        self.tray.minimize_toggled.connect(self._on_minimize_toggled)
        self.tray.close_toggled.connect(self._on_close_toggled)
        self.tray.quit_requested.connect(self.quit_app)
        self.hotkeys.activated.connect(self.restore_from_tray)

        # 三项行为里只要有一项开着就必须让托盘图标在位：尤其"关闭收托盘"时，
        # 没有图标就等于程序消失了（看不见也打不开）。
        if (self.start_hidden or self.settings.get("minimize_to_tray")
                or self.settings.get("close_to_tray")
                or self.settings.get("hotkey_enabled")):
            self.tray.start()
        self.tray.sync(pinned=winpin.is_pinned(self),
                       minimize=self.settings.get("minimize_to_tray"),
                       close=self.settings.get("close_to_tray"))

        if self.settings.get("hotkey_enabled"):
            ok, msg = self._apply_hotkey()
            if ok:
                self._announce_system_hotkey_once()
            else:
                # 被别的程序占用不能静默：用户会以为"快捷键坏了"，而不是"被占了"。
                self.tray.notify_once(
                    "hotkey_failed", "全局快捷键未生效",
                    f"{msg}。窗口仍可双击托盘图标唤回。")

    def _apply_hotkey(self):
        """按当前设置注册全局唤醒键，返回 `(是否成功, 原因)`，并同步托盘菜单上的提示。"""
        spec = self.settings.get("hotkey")
        ok, msg = self.hotkeys.register(spec)
        self.tray.sync(hotkey=spec, hotkey_ok=ok)
        return ok, msg

    def _announce_system_hotkey_once(self):
        """首次启用「会抢系统键」的快捷键时说明一次，且只说明一次。

        默认组合 Alt+Space 是 Windows 打开窗口系统菜单的快捷键，而全局快捷键**默认开**
        ——也就是说开箱即接管其它程序的 Alt+Space。`RegisterHotKey` 对此不报错，
        用户根本无从联想，所以必须主动说；但每次启动都弹就是噪音，故用状态位只弹一次。
        """
        spec = self.settings.get("hotkey")
        note = hotkey_mod.SYSTEM_KEY_NOTE.get(spec)
        if not note or self.settings.get("hotkey_notice_shown"):
            return
        self.settings["hotkey_notice_shown"] = True
        self._save_settings()
        self.tray.notify(
            "唤醒快捷键已启用（会接管系统按键）",
            f"{spec} 是{note}；本工具运行期间，其它程序里按它也会把本窗口叫到最前。")

    def _save_settings(self):
        appsettings.save(self.settings)

    # ------------------------------------------------------------ 钉住 / 托盘
    def _on_pin_toggled(self, on):
        """钉住开关：把窗口设为 / 取消「始终在最前」，并记住这次选择。"""
        actual = winpin.set_pinned(self, on)
        if actual != on:
            # 少数环境设不上（句柄还没建立等）：把按钮退回**真实**状态，
            # 别让它显示成"已钉住"而其实没钉上——按钮说的必须是真的。
            self.btn_pin.blockSignals(True)
            self.btn_pin.setChecked(actual)
            self.btn_pin.blockSignals(False)
            # ⚠️ 信号被 block 后 `toggled → _sync_look` 不会跑，必须手动补：
            # 否则按钮弹回未选中、图标/tooltip 还停在"已钉住"。
            self.btn_pin.sync_state(actual)
            if self._pin_ready:
                self._show_toast("这个环境下窗口置顶没生效")
        elif self._pin_ready:
            # 点击反馈（2026-10-16 用户要求"每个按钮点了都要看得出效果"）：
            # 这一颗原来只在失败时说话，成功时按钮变色但用户不一定注意到。
            # `_pin_ready` 之前是启动时恢复上次的钉住状态，不是用户点击，不弹浮标。
            self._show_toast("已钉住窗口：切换到别的程序也压在最前面"
                             if actual else "已取消钉住")
        self.settings["pinned"] = actual
        self._save_settings()
        if self.tray.icon is not None:
            self.tray.sync(pinned=actual)

    def _sync_pin_from_system(self):
        """把按钮状态对齐到系统**实际**的 `WS_EX_TOPMOST` 位。

        什么时候会不一致：窗口隐藏/恢复、显示器 DPI 变化、别的程序改过窗口样式，
        或者上一次 `SetWindowPos` 没生效。按钮必须说真话，不能只信自己的 checked。
        同时借这次机会按当前 DPR 重画图标（换到高分屏后 13px 图标会糊）。
        """
        actual = winpin.is_pinned(self)
        self.btn_pin.sync_state()      # 图标按当前 DPR 重画
        if self.btn_pin.isChecked() == actual:
            return
        self.btn_pin.blockSignals(True)
        self.btn_pin.setChecked(actual)
        self.btn_pin.blockSignals(False)
        self.btn_pin.sync_state(actual)
        self.settings["pinned"] = actual
        self._save_settings()
        if self.tray.icon is not None:
            self.tray.sync(pinned=actual)

    def _on_minimize_toggled(self, on):
        self.settings["minimize_to_tray"] = bool(on)
        self._save_settings()

    def _on_close_toggled(self, on):
        self.settings["close_to_tray"] = bool(on)
        self._save_settings()

    def to_tray(self):
        """收进托盘：窗口隐藏但程序继续运行（托盘图标或快捷键随时唤回）。"""
        if self.tray.icon is None:
            return              # 没有托盘就别藏窗口——藏起来就再也叫不回来了
        self._save_progress()
        self.hide()
        hint = "双击托盘图标"
        if self.hotkeys.registered:
            hint += f"、或按 {self.hotkeys.spec}"
        self.tray.notify_once("tray", "已收进系统托盘",
                              f"{version.APP_NAME} 仍在后台运行，{hint}可唤回窗口。")

    def restore_from_tray(self):
        """把窗口唤到最前：托盘单击/双击与全局快捷键都走这里。"""
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        if self.btn_pin.isChecked():
            winpin.set_pinned(self, True)   # 唤回时补一次，确保仍钉在最前
        self.raise_()
        self.activateWindow()
        # Windows 的前台锁：别的程序在前台时，只 show/raise 往往只让任务栏闪一下。
        # 补一次 SetForegroundWindow（失败就退化为"窗口已恢复但没到最前"，不影响使用）。
        if sys.platform == "win32":
            try:
                # 句柄按 c_void_p 传：直接传 int 会被 ctypes 当成 c_int，64 位下可能截断
                ctypes.windll.user32.SetForegroundWindow(
                    ctypes.c_void_p(int(self.winId())))
            except Exception:
                pass

    def quit_app(self):
        """真正退出（托盘菜单的「退出」走这里）。"""
        self._quit_requested = True
        self.close()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowActivate:
            # 窗口重新拿到前台时对齐一次：系统可能在后台改过置顶位
            self._sync_pin_from_system()
        if (event.type() == QEvent.WindowStateChange and self.isMinimized()
                and self.settings.get("minimize_to_tray")
                and self.tray.icon is not None):
            # 延后一拍再隐藏：在状态切换事件里直接 hide()，Windows 偶尔会留下任务栏残影
            QTimer.singleShot(0, self.to_tray)

    def showEvent(self, event):
        super().showEvent(event)
        if self.btn_pin.isChecked():
            # 从托盘唤回后补一次置顶：保证"钉住"在隐藏/恢复往返后依然成立
            winpin.set_pinned(self, True)
        self._sync_pin_from_system()

    # ------------------------------------------------------------------ 载入
    def choose_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择清账管理导出文件", self._start_dir(),
            "表格文件 (*.xlsx *.xlsm *.xls *.csv);;所有文件 (*)")
        if path:
            self.load(path)

    def choose_tax_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择税金明细账", self._start_dir(),
            "表格文件 (*.xlsx *.xlsm *.xls *.csv);;所有文件 (*)")
        if not path:
            return
        self._tax_path = path
        self.btn_open_tax.setToolTip("已选税金明细账：\n%s\n点击可重新选择" % path)
        self._set_file_label(self._tax_file_text(), self._tax_file_tip())
        self._maybe_load_tax()

    def choose_treasury_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择司库待清账", self._start_dir(),
            "表格文件 (*.xlsx *.xlsm *.xls *.csv);;所有文件 (*)")
        if not path:
            return
        self._treasury_path = path
        self.btn_open_treasury.setToolTip("已选司库待清账：\n%s\n点击可重新选择" % path)
        self._set_file_label(self._tax_file_text(), self._tax_file_tip())
        self._maybe_load_tax()

    def _tax_file_text(self):
        # 两个文件名都放顶栏会太长（1080 下会把文件名切掉），这里只报状态；
        # 完整路径在 lbl_file 的 tooltip 与两个上传按钮的 tooltip 里。
        tax = "✓" if self._tax_path else "未选"
        tre = "✓" if self._treasury_path else "未选"
        return "税金 %s　·　司库 %s" % (tax, tre)

    def _tax_file_tip(self):
        return "税金明细账：%s\n司库待清账：%s" % (
            self._tax_path or "未选择", self._treasury_path or "未选择")

    def _maybe_load_tax(self):
        """两个文件都齐了才开始读；只选了一个就先提示，不跑引擎。"""
        if not (self._tax_path and self._treasury_path):
            missing = "税金明细账" if not self._tax_path else "司库待清账"
            self._show_toast("还差一个文件：请继续选择%s" % missing)
            return
        self.btn_open_tax.setEnabled(False)
        self.btn_open_treasury.setEnabled(False)
        self.mode_combo.setEnabled(False)      # 读表期间别切模式（结果会喂错页面）
        self._set_file_label("正在读取税金明细账 + 司库待清账 …", self._tax_file_tip())
        self._run_background(
            lambda: tax_engine.analyze_tax(self._tax_path, self._treasury_path),
            self._on_tax_loaded, self._on_tax_failed)

    def _on_tax_loaded(self, result):
        self.btn_open_tax.setEnabled(True)
        self.btn_open_treasury.setEnabled(True)
        self.mode_combo.setEnabled(True)
        self._on_pair_loaded(result)
        self._set_file_label(self._tax_file_text(), self._tax_file_tip())

    def _on_tax_failed(self, message):
        self.btn_open_tax.setEnabled(True)
        self.btn_open_treasury.setEnabled(True)
        self.mode_combo.setEnabled(True)
        self._set_file_label("读取失败", self._tax_file_tip())
        QMessageBox.critical(self, "读取失败", message)

    def _start_dir(self):
        for path in (self._treasury_path, self._tax_path,
                     getattr(self.result, "source_path", ""),
                     getattr(self.pair_result, "source_path", "")):
            if path:
                return os.path.dirname(path)
        return os.path.expanduser("~")

    def load(self, path):
        self.btn_open.setEnabled(False)
        self._set_file_label(f"正在读取 {os.path.basename(path)} …", path)
        if modes.is_receipt(self.mode):
            self._run_background(lambda: receipt_engine.analyze_receipt(path),
                                 self._on_pair_loaded, self._on_failed)
        elif modes.is_receipt_m2o(self.mode):
            self._run_background(lambda: receipt_m2o_engine.analyze_m2o(path),
                                 self._on_pair_loaded, self._on_failed)
        elif modes.is_pooling(self.mode):
            self._run_background(lambda: pooling_engine.analyze_pooling(path),
                                 self._on_pair_loaded, self._on_failed)
        elif modes.is_balance(self.mode) or modes.is_margin(self.mode):
            self._run_background(lambda: balance_engine.analyze_balance(path),
                                 self._on_pair_loaded, self._on_failed)
        elif modes.is_monthend(self.mode):
            self._run_background(lambda: monthend_engine.analyze_monthend(path),
                                 self._on_pair_loaded, self._on_failed)
        else:
            self._run_background(lambda: engine.analyze(path), self._on_loaded, self._on_failed)

    # ---------------------------------------------------- 模式切换（顶栏）
    def _pair_pages(self):
        """全部配对页（含金额配平的「仅配平，需核对」页）。

        信号连接 / 入栈 / 清空 / 复位都走这一份清单 —— 以前是四处手写元组，
        加一个模式要改四个地方，漏一处就出现"某一页没清空"这类怪问题。
        """
        return (self.receipt, self.receipt_m2o, self.pooling,
                self.balance, self.balance_only, self.tax,
                self.margin_all, self.margin_return, self.margin_collect,
                self.monthend)

    def _pair_page(self):
        """当前模式对应的配对页（收款 / 资金归集 / 金额配平 / 税金）—— 共用一套执行流程。"""
        if modes.is_monthend(self.mode):
            return self.monthend
        if modes.is_receipt_m2o(self.mode):
            return self.receipt_m2o
        if modes.is_pooling(self.mode):
            return self.pooling
        if modes.is_balance(self.mode):
            return self.balance
        if modes.is_tax(self.mode):
            return self.tax
        if modes.is_margin(self.mode):
            # 当前停在保证金哪一页，自动填单就处理哪一页（切到 1/2 页时按那页跑）
            cur = self.stack.currentWidget()
            if cur in (self.margin_all, self.margin_return, self.margin_collect):
                return cur
            return self.margin_all
        return self.receipt

    def _apply_mode_ui(self):
        """按当前模式摆放界面：配对模式只有一个页面，隐藏分段导航与导出。

        ⚠️ **金额配平模式**的导航栏保留三项 ——
        「配对结果 / 仅配平，需核对 / 未匹配清单」（用户 2026-10-15 要未匹配页，
        2026-10-16 又要求把「配平」类型与「网页会多命中」的对单独开一页，排在第 2 位）。
        """
        pair = modes.is_pair_mode(self.mode)
        balance = modes.is_balance(self.mode)
        tax = modes.is_tax(self.mode)
        margin = modes.is_margin(self.mode)
        monthend = modes.is_monthend(self.mode)
        self.nav.setVisible((not pair) or balance or tax or margin or monthend)
        self.margin_filter_bar.setVisible(margin)
        # 税金模式要两个文件入口；其余模式仍然是一个「选择 Excel」
        self.btn_open.setVisible(not tax)
        self.btn_open_tax.setVisible(tax)
        self.btn_open_treasury.setVisible(tax)
        if monthend:
            self.nav_group.button(0).setText("配对结果")
            self.nav_group.button(0).setVisible(True)
            self.nav_group.button(1).setText("未配对差异")
            self.nav_group.button(1).setVisible(True)
            self.nav_group.button(2).setVisible(False)
        elif margin:
            self.nav_group.button(0).setText("全部配对结果")
            self.nav_group.button(1).setText("退保证金（SA-↔ZR+）")
            self.nav_group.button(1).setVisible(True)
            self.nav_group.button(2).setText("收保证金（SA+↔ZR-）")
            self.nav_group.button(2).setVisible(True)
        elif tax:
            self.nav_group.button(0).setText("配对结果")
            self.nav_group.button(1).setVisible(False)
            self.nav_group.button(2).setText("未匹配清单")
            self.nav_group.button(2).setVisible(True)
        elif balance:
            self.nav_group.button(0).setText("配对结果")
            self.nav_group.button(1).setText("仅配平，需核对")
            self.nav_group.button(1).setVisible(True)
            self.nav_group.button(2).setText("未匹配清单")
            self.nav_group.button(2).setVisible(True)
        else:
            self.nav_group.button(0).setText("配对向导")
            self.nav_group.button(1).setText("全部配对")
            self.nav_group.button(1).setVisible(True)
            self.nav_group.button(2).setText("未匹配清单")
            self.nav_group.button(2).setVisible(True)
        # 窗口标题三种模式**一律只有程序名**（2026-10-14 用户要求）：
        # 之前配对模式会在后面接「　·　模式名」，而公诚模式没有 —— 同一个程序两种标题形态，
        # 任务栏/Alt+Tab 里看着不一致；模式本来就在顶栏下拉框里写着，标题不必再重复。
        self.setWindowTitle(version.AUTO_DISPLAY_NAME if version.AUTO_VARIANT
                            else version.DISPLAY_NAME)
        if pair:
            self.stack.setCurrentWidget(self._pair_page())
            if balance or tax or margin or monthend:
                self.nav_group.button(0).setChecked(True)
        else:
            self.stack.setCurrentIndex(0)
            self.nav_group.button(0).setChecked(True)
        # 导出 Excel 是公诚模式的口径（配对总览/分组总览…），配对模式暂不做
        self.btn_export.setVisible(not pair)
        self.btn_export.setEnabled((not pair) and bool(self.result))

    def _sync_mode_combo(self):
        """把下拉框的选中项同步到 `self.mode`（带锁，避免 currentIndexChanged 递归）。"""
        keys = [k for k, _t in modes.combo_modes()]
        if self.mode not in keys:
            return
        idx = keys.index(self.mode)
        if self.mode_combo.currentIndex() == idx:
            return
        self._mode_locked = True
        try:
            self.mode_combo.setCurrentIndex(idx)
        finally:
            self._mode_locked = False

    def _on_mode_changed(self, idx):
        if self._mode_locked:
            return                      # 程序内部同步选中项触发的，不算用户切换
        visible = modes.combo_modes()
        if not 0 <= idx < len(visible):
            return
        key = visible[idx][0]
        if key == self.mode:
            return
        if self._auto_worker is not None:
            # ⚠️ 跑批途中不能切模式：切模式会清空两个配对页，而后台线程还在往里写
            #    （`_pair_page()` 也会跟着换页）—— 会清掉正在跑的批次状态。
            self._show_toast("正在跑批 —— 先点「停止」再切换业务模式")
            self._sync_mode_combo()
            return
        self.mode = key
        self.settings["mode"] = key
        self._save_settings()
        # 代码路径切换时下拉框选中态也要跟上（用户点击时 Qt 已自动选中，
        # 但直接调用本方法时不会 —— 不补这一步界面会与实际模式不符）
        self._sync_mode_combo()

        # 三种模式的表结构与口径完全不同 —— 旧结果直接作废，提示重新选文件。
        # （沿用旧结果会让人拿收款的口径去读公诚的数字，比清空危险得多。）
        self.result = None
        self.pair_result = None
        self._tax_path = ""
        self._treasury_path = ""
        self.btn_open_tax.setToolTip("第一步：选择税金明细账（如 税金1019.XLSX）")
        self.btn_open_treasury.setToolTip("第二步：选择司库待清账（如 清账管理全部导出 (9).xlsx）")
        self.wizard.set_result(None, processed=set(), index=0)
        for page in self._pair_pages():
            page.set_result(None, set())
            page.clear_log()
        self.unmatched.set_result(None)
        self.monthend_diff.set_result(None)
        self.overview.set_result(None, set())
        self._overview_dirty = True
        self.btn_export.setEnabled(False)
        self.btn_open_tax.setEnabled(True)
        self.btn_open_treasury.setEnabled(True)
        self.lbl_stats.setText("")
        self._set_file_label("尚未选择文件")
        self._apply_mode_ui()
        self._update_stats()
        self._show_toast("已切到「%s」，请重新选择源文件" % modes.label(key))

    # ---------------------------------------------------- 公诚模式：载入
    def _on_loaded(self, result):
        self.btn_open.setEnabled(True)
        self.result = result
        self._set_file_label(os.path.basename(result.source_path),
                             result.source_path)
        self.btn_export.setEnabled(True)

        processed, index, resume_by_index = set(), 0, False
        saved = progress_store.load(result)
        if saved and saved["processed"]:
            answer = QMessageBox.question(
                self, "继续上次进度？",
                f"检测到这份文件上次已处理 {len(saved['processed'])} 对，"
                "是否从上次的位置继续？\n\n选「否」则从头开始，已处理标记会清空。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if answer == QMessageBox.Yes:
                processed = saved["processed"]
                # 只有**当前 schema** 的 index 才能当屏序用：更低版本的 index
                # 要么是「配对序号」（schema 1），要么是"文本覆盖不全的对还没单独成屏"
                # 时的屏序（schema 2，屏数/屏序都变了）→ 直接拿来跳会跳错屏。
                if saved.get("schema", 1) >= progress_store.SCHEMA:
                    index, resume_by_index = max(0, saved["index"] - 1), True

        self.wizard.set_result(result, processed=processed, index=index)
        if processed and not resume_by_index:
            self.wizard.goto_first_unprocessed()
        # 总览表 612 行 × 11 列，建一次约 0.5 秒。默认落在向导页，用不上它，
        # 所以改成首次切到「全部配对」时才建（见 _ensure_overview）。
        self._overview_dirty = True
        self.unmatched.set_result(result)
        self._switch_page(0)
        self.nav_group.button(0).setChecked(True)
        self._update_stats()
        if not result.pairs:
            QMessageBox.information(
                self, "没有可配对的记录",
                "没有配出任何一对。请确认选的是「清账管理导出」表，"
                "且「凭证类型」列里有 SA / ZR 两种值。")

    def _on_failed(self, message):
        self.btn_open.setEnabled(True)
        self.btn_open_tax.setEnabled(True)
        self.btn_open_treasury.setEnabled(True)
        self._set_file_label("读取失败")
        QMessageBox.critical(self, "读取失败", message)

    # ---------------------------------------------------- 配对模式：载入
    def _on_pair_loaded(self, result):
        """收款 / 资金归集 / 金额配平 / 税金四个模式共用：把结果交给当前那一页并刷新统计。"""
        self.btn_open.setEnabled(True)
        self.pair_result = result
        if modes.is_tax(self.mode):
            self._set_file_label(self._tax_file_text(), self._tax_file_tip())
        else:
            self._set_file_label(os.path.basename(result.source_path),
                                 result.source_path)
        page = self._pair_page()
        page.set_result(result, set())
        page.clear_log()
        if modes.is_margin(self.mode):
            # 保证金匹配模式三页共用同一份引擎结果，方向/形状过滤在 PairPage._make_view 里做
            for page in (self.margin_all, self.margin_return, self.margin_collect):
                page.set_pair_filter(self.margin_filter_combo.currentData())
                page.set_result(result, set())
                page.clear_log()
        elif modes.is_balance(self.mode):
            # 金额配平模式的导航栏有「仅配平，需核对」「未匹配清单」两页（2026-10-16 / 10-15），
            # 都要拿到同一份结果 —— 过滤在 `BalancePage._make_view` 里做。
            # 另两个配对模式的导航是隐藏的，不用喂。
            self.balance_only.set_result(result, set())
            self.balance_only.clear_log()
            self.unmatched.set_result(result)
        elif modes.is_tax(self.mode):
            # 税金模式也有「未匹配清单」页
            self.unmatched.set_result(result)
        elif modes.is_monthend(self.mode):
            self.monthend.set_result(result, set())
            self.monthend_diff.set_result(result)
        self._apply_mode_ui()
        self._update_stats()
        if not result.pairs:
            if modes.is_receipt_m2o(self.mode):
                QMessageBox.information(
                    self, "没有配出收款对",
                    "没有配出任何一对。收款多对一模式**只配多对一**：\n"
                    "① 企业账（SA）是正额、银行账（ZR）是负数；\n"
                    "② **2 条及以上** SA 的金额合计 = 这条 ZR 的金额"
                    "（最多 %d 条 SA 合计）；\n"
                    "③ 这些 SA 的**收款对象必须一致**，且出现在 ZR 文本里。\n"
                    "金额正好相等的「一条 SA ↔ 一条 ZR」属于一对一，"
                    "请切到「收款对账清账一对一」。"
                    % receipt_m2o_engine.MAX_SA)
            elif modes.is_pooling(self.mode):
                QMessageBox.information(
                    self, "没有配出资金归集对",
                    "没有配出任何一对。资金归集模式要求：\n"
                    "① 企业账（SA）文本含「资金归集」；\n"
                    "② 银行账（ZR）文本含「归集」或「下拨」；\n"
                    "③ 两侧**金额相同、正负相反**（SA -X ↔ ZR +X，或 SA +X ↔ ZR -X）。")
            elif modes.is_balance(self.mode):
                QMessageBox.information(
                    self, "没有配出配平对",
                    "没有配出任何一对。金额配平快捷模式要求\n"
                    "「企业账与银行账**金额相反、绝对值相等**」——\n"
                    "一条企业账对一条银行账，或「本金 + 利息」两条合计对一条银行账。\n"
                    "请确认选的是「清账管理全部导出」表，且「凭证类型」列里有 SA / ZR 两种值。")
            elif modes.is_tax(self.mode):
                QMessageBox.information(
                    self, "没有配出税金对",
                    "没有配出任何一对。税金模式要求：\n"
                    "① 税金明细账里有同凭证号（SA 去首位 0 后）的明细；\n"
                    "② 该凭证下税单净额合计 = SA 金额；\n"
                    "③ 每个税单号都能在司库 ZR 文本里找到「税单号为…」。\n"
                    "请检查两个文件是否选反、以及税单号是否在同一批待清账里。")
            elif modes.is_monthend(self.mode):
                QMessageBox.information(
                    self, "没有配出可配平的金额",
                    "没有配出可配平的金额组。全部 SA 与 ZR 已列在「未配对差异」页。")
            else:
                QMessageBox.information(
                    self, "没有配出收款对",
                    "没有配出任何一对。请确认选的是「清账管理全部导出」表，\n"
                    "且「凭证类型」列里有 SA / ZR 两种值 ——\n"
                    "收款模式要求企业账是正额、银行账是同额负数，"
                    "且两侧文本里能对上同一个收款对象。")

    # ------------------------------------------------------------------ 动作
    def _copy(self, text, what):
        if not text:
            return
        QGuiApplication.clipboard().setText(text)
        lines = len([x for x in text.split("\n") if x])
        suffix = f"（{lines} 条）" if lines > 1 else ""
        self._show_toast(f"已复制{what}{suffix}")

    def _show_toast(self, text):
        self.toast.setText(text)
        self.toast.adjustSize()
        self._place_toast()
        self.toast.setVisible(True)
        self.toast.raise_()
        self._toast_timer.start(1400)

    def _place_toast(self):
        parent = self.toast.parentWidget()
        if parent:
            self.toast.move(max(0, parent.width() - self.toast.width() - 24), 16)

    def _hide_toast(self):
        self.toast.setVisible(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_toast()

    def _on_processed(self, order):
        """整屏标记已处理：把屏内每一对的状态列都更新掉。

        只更新那一行：整表重建要 1.3 秒，而这是每次点「已处理」都会走的路径。
        """
        if not self._overview_dirty and self.result:
            screen = self.result.screens[order - 1] if 0 < order <= len(self.result.screens) else None
            if screen:
                for pair in screen.pairs:
                    self.overview.mark_processed(pair.index)
            self.overview.refresh_head(self.wizard.processed_set())
        self._save_progress()
        self._update_stats()

    def _save_progress(self):
        if self.result:
            progress_store.save(self.result, self.wizard.processed_set(),
                                self.wizard.current_order())

    def _open_pair(self, pair_index):
        """「全部配对」页双击某一行 → 跳到包含该对的那一屏。"""
        self.wizard.goto_pair(pair_index)
        self._switch_page(0)
        self.nav_group.button(0).setChecked(True)

    def _ensure_overview(self):
        if self._overview_dirty and self.result:
            self.overview.set_result(self.result, self.wizard.processed_set())
            self._overview_dirty = False

    def _on_margin_filter(self, _idx=0):
        """三页共用筛选值变化 → 同步给三个保证金页并重算当前页视图。"""
        value = self.margin_filter_combo.currentData()
        for page in (self.margin_all, self.margin_return, self.margin_collect):
            page.set_pair_filter(value)

    def _switch_page(self, index):
        if modes.is_monthend(self.mode):
            target = self.monthend if index == 0 else self.monthend_diff
            self.stack.setCurrentWidget(target)
            btn = self.nav_group.button(0 if index == 0 else 1)
            if btn:
                btn.setChecked(True)
            return
        if modes.is_margin(self.mode):
            target = {0: self.margin_all, 1: self.margin_return,
                      2: self.margin_collect}.get(index, self.margin_all)
            self.stack.setCurrentWidget(target)
            btn = self.nav_group.button(index)
            if btn:
                btn.setChecked(True)
            return
        if modes.is_tax(self.mode):
            # 税金模式两页：0 = 配对结果、2 = 未匹配清单（第 2 个按钮隐藏）
            target = {0: self.tax, 2: self.unmatched}.get(index, self.tax)
            self.stack.setCurrentWidget(target)
            btn = self.nav_group.button(index)
            if btn:
                btn.setChecked(True)
            return
        if modes.is_balance(self.mode):
            # 金额配平模式三页：0 = 配对结果、1 = 仅配平，需核对、2 = 未匹配清单
            # （导航按钮的文字已在 _apply_mode_ui 里改好）
            target = {0: self.balance, 1: self.balance_only,
                      2: self.unmatched}.get(index, self.balance)
            self.stack.setCurrentWidget(target)
            btn = self.nav_group.button(index)
            if btn:
                btn.setChecked(True)
            return
        if index == 1:
            self._ensure_overview()
        self.stack.setCurrentIndex(index)

    def _set_file_label(self, text, tip=""):
        """设置顶栏的文件名（**超长中间省略**，完整内容进 tooltip）。

        为什么必须自己收窄：QLabel 的 `minimumSizeHint` 就是整串文字宽度，而布局
        宁可溢出也不会把它压到最小宽以下 —— 名字一长，「对准网页」「钉住」就被顶出可视区。
        """
        fm = self.lbl_file.fontMetrics()
        self.lbl_file.setText(fm.elidedText(text or "", Qt.ElideMiddle, self.FILE_LABEL_MAX))
        self.lbl_file.setToolTip(tip or text or "")

    def _set_stats(self, text, detail=None):
        """统计胶囊：**没内容时整块收起来**。

        ⚠️ 只 `setText("")` 不够 —— 它带 `role="statChip"`（浅底 + 描边），
        空文本会留下一个**空白小胶囊**在右上角，看着像界面坏了（截图里一眼就看见）。

        2026-10-19：顶栏在 1080 最小宽度下会被这条长文本挤爆（右端「已清账」被切）。
        现在**胶囊只放三个关键数**：「配对 N 对 · 未匹配 M 条 · 已清账 K 对」，
        分类拆分/高可信拆分等全部进 tooltip —— 鼠标悬停能看全，右端进度不再被切。
        """
        self.lbl_stats.setText(text)
        self.lbl_stats.setToolTip(detail or text or "")
        self.lbl_stats.setVisible(bool(text))

    def _update_stats(self):
        if modes.is_pair_mode(self.mode):
            r = self.pair_result
            if not r:
                self._set_stats("")
                return
            s = r.stats
            if modes.is_receipt_m2o(self.mode):
                extra = "（收款对象不一致未配 %d 条）" % s.get(
                    "mixed_payee_skipped", 0)
            elif modes.is_pooling(self.mode):
                extra = "（归集 %d · 下拨 %d）" % (s["collect"], s["disburse"])
            elif modes.is_balance(self.mode):
                extra = "（收款 %d · 保证金 %d · 配平 %d）" % (
                    s["receipt"], s["margin"], s["balance"])
            elif modes.is_tax(self.mode):
                extra = "（%d 张税单 → %d 条 ZR）" % (
                    s.get("tickets", 0), s.get("zr_pairs", 0))
            elif modes.is_monthend(self.mode):
                extra = "（配入 SA %d 行 · ZR %d 行）" % (
                    s.get("sa_selected_rows", 0), s.get("zr_selected_rows", 0))
            else:
                extra = "（一对一）"
            unmatched = s["unmatched_sa"] + s["unmatched_zr"]
            cleared = len(self._pair_page().cleared_set())
            # 胶囊只放三个关键数（1080 宽也放得下），分类拆分放 tooltip
            self._set_stats(
                f"配对 {s['pairs']} 对 · 未匹配 {unmatched} 条 · 已清账 {cleared} 对",
                f"配对 {s['pairs']} 对{extra}　未匹配 {unmatched} 条　已清账 {cleared} 对")
            return
        if not self.result:
            self._set_stats("")
            return
        r = self.result
        strict = r.stats["strict"]
        low = r.stats["loose"] + r.stats["margin"]
        unmatched = r.stats["unmatched_sa"] + r.stats["unmatched_zr"]
        handled_pairs = len(self.wizard.processed_set())
        handled_screens = r.done_screen_count(self.wizard.processed_set())
        self._set_stats(
            f"{r.screen_count} 屏 / {r.stats['pairs']} 对"
            f" · 未匹配 {unmatched} · 已处理 {handled_screens} 屏",
            f"{r.screen_count} 屏（编号 {r.stats['screens_code']} · 保证金 {r.stats['screens_amount']}）"
            f"　配对 {r.stats['pairs']} 对（高可信 {strict} · 低可信 {low}）"
            f"　未匹配 {unmatched} 条"
            f"　已处理 {handled_screens} 屏 / {handled_pairs} 对")

    def export_excel(self):
        if not self.result:
            return
        outdir = os.path.join(os.path.dirname(self.result.source_path), "清账匹配结果")
        default = report_export.default_path(self.result, outdir)
        path, _ = QFileDialog.getSaveFileName(self, "导出处理后 Excel", default,
                                              "Excel 工作簿 (*.xlsx)")
        if not path:
            return
        processed = self.wizard.processed_set()
        result = self.result
        self.btn_export.setEnabled(False)
        self._show_toast("正在生成 Excel …")
        self._run_background(
            lambda: report_export.export(result, path, processed=processed),
            lambda saved: self._on_exported(saved), self._on_failed)

    def _on_exported(self, saved):
        self.btn_export.setEnabled(True)
        self._show_toast("已导出，正在打开所在文件夹")
        try:
            if sys.platform.startswith("win"):
                os.startfile(os.path.dirname(saved))       # noqa: S606
            elif sys.platform == "darwin":
                os.system(f'open "{os.path.dirname(saved)}"')
            else:
                os.system(f'xdg-open "{os.path.dirname(saved)}"')
        except Exception:
            pass

    # ------------------------------------------------------------------ 自动填单
    def _on_auto_fill(self):
        """本屏一键走完：填单 → 查询 → 两边全选 → 表尾金额对账 → **清账**。

        ⚠️ 必须放后台线程：UIA 的枚举/定位有几百毫秒级耗时，Invoke 之后还要
        等页面刷新，放主线程界面会假死。
        ⚠️「清账」不可逆，所以开跑前弹一次确认框，把本屏两侧合计写清楚；
        对不上就当场中止（见 session._amount_gate），绝不点清账。
        """
        if not self.result or self._auto_worker is not None:
            return
        screen = self.wizard.current_screen()
        if not screen:
            return
        sa_total, zr_total = webauto_session.screen_clear_totals(screen)
        answer = QMessageBox.warning(
            self, "确认对本屏执行「自动填写并清账」？",
            "本屏：%s\n"
            "将执行：填 SA 凭证号 / ZR 文本 → 点查询 → 两边点「全选」→ 金额对账 → 点「清账」。\n"
            "本屏合计：企业账 ¥%s　银行账 ¥%s\n"
            "（金额对账要求网页表尾「企业账 / 银行账」正负匹配、等于这两个数、"
            "且未分配 == 已分配；任一不符当场中止、不点清账）\n\n"
            "⚠️「清账」是不可逆的资金操作 —— 确认请点「是」。"
            % (screen.label, f"{sa_total:,.2f}", f"{zr_total:,.2f}"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        shot_dir = os.path.join(os.path.dirname(self.result.source_path), "清账匹配截图")
        self.wizard.btn_auto_fill.setEnabled(False)
        self.wizard.btn_auto_fill.setText("正在自动填单清账")
        self._show_toast("正在自动填写并清账 …")
        self._auto_worker = Worker(
            lambda: webauto_session.fill_screen_clear(
                screen, do_query=True, click_clear=True, shot_dir=shot_dir,
                shot_tag=f"第{screen.order}屏"),
            self)
        self._auto_worker.done.connect(self._on_auto_fill_done)
        self._auto_worker.failed.connect(self._on_auto_fill_failed)
        self._auto_worker.finished.connect(self._auto_worker.deleteLater)
        self._auto_worker.start()

    def _auto_fill_finished(self):
        self._auto_worker = None
        self.wizard.btn_auto_fill.setEnabled(True)
        self.wizard.btn_auto_fill.setText("自动填写并清账")
        # 跑批期间锁住业务模式下拉（见 _on_mode_changed 的说明），收尾时解锁
        self.mode_combo.setEnabled(True)
        # ⚠️ 顶栏「对准网页」与向导里的「自动填写查询」共用同一个 _auto_worker，
        # 完成时两个都要恢复 —— 之前只恢复了后者，「对准网页」点一次就永久灰掉。
        if hasattr(self, "btn_calibrate"):
            self.btn_calibrate.setEnabled(True)

    def _on_auto_fill_done(self, result):
        self._auto_fill_finished()
        if result.ok:
            # 清账成功了本屏就完结了 —— 自动标记已处理并跳下一屏（浮标说一句，不弹窗）
            self._show_toast("本屏已清账 ✓　已标记并跳到下一屏（截图在 源文件旁\\清账匹配截图\\）")
            self.wizard.mark_done()
            return
        box = QMessageBox(self)
        box.setWindowTitle("自动填写查询：有步骤没走通")
        box.setIcon(QMessageBox.Warning)
        box.setText("\n".join(result.lines()))
        box.setInformativeText(
            "每一步都写了原因。常见的两种：\n"
            "① 浏览器没打开清账页签 → 切过去再点一次；\n"
            "② 页面上找不到「凭证编号/文本」标签 → 确认停在清账查询界面；\n"
            "③ 网页大改版（标签都变了）→ 点顶栏「对准网页」重新对准。")
        box.exec()

    def _on_auto_fill_failed(self, message):
        self._auto_fill_finished()
        # 配对模式跑到一半抛异常时，别把界面留在「运行中 / 等你点下一批」的状态。
        # 两个页面都复位 —— 反正同一时刻只有一个在跑。
        self._next_event = None
        for page in self._pair_pages():
            page.set_waiting(False)
            page.set_running(False)
        QMessageBox.critical(self, "自动填写查询失败", message)

    def recalibrate_web(self):
        """网页改版后重新对准（后台线程）。"""
        if self._auto_worker is not None:
            return
        self.btn_calibrate.setEnabled(False)
        self._show_toast("正在重新对准网页 …")
        self._auto_worker = Worker(webauto_session.recalibrate, self)
        self._auto_worker.done.connect(self._on_recalibrated)
        self._auto_worker.failed.connect(self._on_auto_fill_failed)
        self._auto_worker.finished.connect(self._auto_worker.deleteLater)
        self._auto_worker.start()

    def _on_recalibrated(self, steps):
        self._auto_fill_finished()
        ok = all(s.ok for s in steps)
        box = QMessageBox(self)
        box.setWindowTitle("重新对准网页：%s" % ("完成" if ok else "有失败项"))
        box.setIcon(QMessageBox.Information if ok else QMessageBox.Warning)
        box.setText("\n".join(s.text for s in steps))
        box.exec()

    # ------------------------------------------------------ 配对模式：执行
    def _on_pair_run(self, batch_size, start_index=1, step_mode=True):
        """按批自动填单清账：填条件 → 查询 → 两边全选 → 表尾金额对账 → 清账。

        收款 / 资金归集 / 金额配平 / 税金**共用这一份**（差异只有引擎与页面，页面由 `_pair_page()` 认）。
        金额配平快捷模式**不分批**（用户 2026-10-16：直接全部），这里再强制一次。

        ⚠️ 清账不可逆：
        - 正式程序**只做清账**，没有试跑档（需要只填不清的验证跑，
          用 `scripts/receipt_step1.py`，它默认不点清账）；
        - `step_mode=True`（勾了「每批间隔确认」）时每批做完**挂起后台线程**，
          等用户点「开始下一批」；不勾则一批成功就接着做下一批；
        - 点清账前弹一次确认，并把本批的企业账/银行账合计数写在确认框里
          —— 对账时网页表尾必须等于这两个数；
        - 线程里**一批失败就停**（见 session.run_receipt_batches），绝不带着未知状态往下跑。
        """
        # 金额配平 / 税金 / 月底金额配平模式强制全部一次（界面已隐藏分批控件，这里再兜底）
        if modes.is_balance(self.mode) or modes.is_tax(self.mode) or modes.is_monthend(self.mode):
            batch_size, start_index, step_mode = 0, 1, False

        r = self.pair_result
        page = self._pair_page()
        if not r or not page._pairs() or self._auto_worker is not None:
            return
        if not version.AUTO_VARIANT:
            QMessageBox.information(
                self, "自动填单不可用",
                "自动填单清账只在「自动填单」版程序里可用（当前是普通版）。")
            return
        # ⚠️ 批次与金额期望值都**按当前页**取：金额配平有「配对结果 / 仅配平，需核对」
        #    两页，各页序号范围不同；一对还可能占两条 SA（金额配平），
        #    期望值必须按页算（见 PairPage.batches / batch_expect）。
        batches = page.batches(batch_size)
        if not batches:
            QMessageBox.information(
                self, "没有要跑的批次",
                "起始序号 %d 超过本页总对数 %d —— 请把「从第 N 对开始」改小。"
                % (start_index, len(page._pairs())))
            return
        todo = sum(len(b) for b in batches)
        flat = [p for b in batches for p in b]
        sa_total, zr_total = page.batch_expect(flat)
        answer = QMessageBox.warning(
            self, "确认自动操作？" if modes.is_monthend(self.mode) else "确认开始自动填单清账？",
            "将对 %d 对执行：清空左侧「凭证编号」/右侧「文本」→ 批量粘贴 → 点查询 → "
            "两边点表格「全选」→ 表尾金额对账 → 点「清账」。\n"
            "从第 %d 对开始，共 %d 对，分 %d 批；%s\n"
            "本次合计：企业账 ¥%s　银行账 ¥%s\n"
            "（金额对账要求网页表尾「企业账 / 银行账」正负匹配、等于这两个数、"
            "且未分配 == 已分配；任一不符当场中止、不点清账）\n\n"
            "⚠️「清账」是不可逆的资金操作 —— 确认开始请点「是」。"
            % (todo, start_index, todo, len(batches),
               "每批做完停下等你点「开始下一批」" if step_mode else "批间不停、自动继续",
               f"{sa_total:,.2f}", f"{zr_total:,.2f}"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return

        shot_dir = os.path.join(os.path.dirname(r.source_path), "清账匹配截图")
        self._auto_stop = False
        page.set_running(True)
        self.mode_combo.setEnabled(False)      # 跑批期间锁住模式（见 _on_mode_changed）
        page.append_log(
            "—— 开始清账：从第 %d 对起共 %d 对，分 %d 批，每批 %s，%s ——"
            % (start_index, todo, len(batches),
               "全部" if not batch_size else "%d 对" % batch_size,
               "每批完成后等你点「开始下一批」" if step_mode else "批间自动继续"))

        # 批间确认的闸门：后台线程每批做完在这里挂起，主线程点「开始下一批」才放行。
        # ⚠️ 必须用 threading.Event —— 跨线程等待不能靠 Qt 事件循环。
        self._next_event = threading.Event()
        gate = None
        if step_mode:
            def gate(prev_no, total):                       # noqa: E306
                self.pair_waiting.emit(prev_no, total)      # 主线程点亮「开始下一批」
                while True:
                    self._next_event.wait(0.2)
                    if self._auto_stop:                     # 等待期间点了「停止」
                        return False
                    if self._next_event.is_set():
                        self._next_event.clear()
                        return True

        self._auto_worker = Worker(
            lambda: webauto_session.run_receipt_batches(
                batches, shot_dir=shot_dir, gate=gate,
                on_batch=lambda *a: self.pair_batch.emit(*a),
                should_stop=lambda: self._auto_stop,
                expect_fn=page.batch_expect),
            self)
        self._auto_worker.done.connect(self._on_pair_all_done)
        self._auto_worker.failed.connect(self._on_auto_fill_failed)
        self._auto_worker.finished.connect(self._auto_worker.deleteLater)
        self._auto_worker.start()

    def _on_pair_waiting(self, prev_no, total):
        """一批做完、后台线程已经挂起在等用户 —— 点亮「开始下一批」（主线程执行）。"""
        page = self._pair_page()
        page.set_waiting(True, prev_no, total)
        page.append_log(
            "第 %d/%d 批已完成 —— 到网页确认无误后点「开始下一批」；想收工就点「停止」。"
            % (prev_no, total))
        self._show_toast("第 %d/%d 批已完成 —— 到网页核对后点「开始下一批」"
                         % (prev_no, total))

    def _on_pair_next(self):
        if self._next_event is not None:
            self._next_event.set()

    def _on_pair_cancel(self):
        self._auto_stop = True
        page = self._pair_page()
        page.set_waiting(False)
        page.append_log("… 已请求停止：当前这一批做完就停")
        self._show_toast("已请求停止：当前这一批做完就停")
        if self._next_event is not None:
            self._next_event.set()      # 若正停在批间，立刻放行让它走收尾流程

    def _on_pair_batch(self, batch_no, total, ok, indexes, lines):
        """一批完成（在主线程执行，可以放心刷界面）。"""
        page = self._pair_page()
        if ok:
            page.mark_cleared(indexes)
            page.append_log("第 %d/%d 批：已清账 %d 对 ✓"
                            % (batch_no, total, len(indexes)))
            self._show_toast("第 %d/%d 批：已清账 %d 对 ✓"
                             % (batch_no, total, len(indexes)))
        else:
            page.append_log("第 %d/%d 批：未完成 ✗（已中止，未点清账）"
                            % (batch_no, total))
            self._show_toast("第 %d/%d 批未完成 ✗ —— 已中止、**没有点清账**，请看执行日志"
                             % (batch_no, total))
            for line in lines:
                page.append_log("      " + line)
        self._update_stats()

    def _on_pair_all_done(self, results):
        page = self._pair_page()
        self._auto_fill_finished()
        page.set_waiting(False)
        self._next_event = None
        page.set_running(False)
        total = len(page._pairs())          # 按**本页**报进度（金额配平分两页）
        done = len(page.cleared_set())
        page.append_log("—— 结束：已清账 %d / %d 对 ——" % (done, total))
        self._show_toast("结束：本页已清账 %d / %d 对" % (done, total))
        self._update_stats()
        if done == total and total:
            self._show_toast("全部完成：%d 对已清账 ✓" % done)
        else:
            self._show_toast("已结束：清账 %d / %d 对" % (done, total))

    # ------------------------------------------------------------------ 线程
    def _run_background(self, fn, on_done, on_error):
        worker = Worker(fn, self)
        worker.done.connect(on_done)
        worker.failed.connect(on_error)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker                       # 持有引用，防被 GC
        worker.start()

    def closeEvent(self, event):
        """关闭：勾了「关闭时收进托盘」就只藏窗口；否则真退出并释放系统资源。"""
        self._save_progress()
        # 托盘没建起来时**绝不隐藏窗口**——隐藏后就没有任何唤回手段了，
        # 程序会变成"关不掉也打不开"。宁可真退出。
        if (not self._quit_requested and self.settings.get("close_to_tray")
                and self.tray.icon is not None):
            self.hide()
            # ⚠️「点 × 不退出」是这套默认值最容易被误会的地方（默认就勾着"关闭收托盘"）：
            # 用户会以为程序没退干净、又找不到退出入口，所以首次必须把退路说清楚。
            self.tray.notify_once(
                "closed_to_tray", "已收进系统托盘（并未退出）",
                f"点 × 已把 {version.APP_NAME} 收进托盘，程序仍在后台运行。"
                f"要退出请右键托盘图标 →「退出」；双击图标可唤回窗口。")
            event.ignore()
            return
        # 热键与托盘都属于系统资源，退出时显式释放（热键还要销毁那个隐藏窗口）
        self.hotkeys.shutdown()
        self.tray.stop()
        super().closeEvent(event)
