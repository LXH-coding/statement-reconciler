"""一屏一组的清账向导页。

**展示单位是「屏」**：一屏 = 一个编号组（或一个保证金同额组）。
同一编号下可能有几十条配对（实测最大 24 条），用户要一次性把整组的
企业账凭证号 / 银行账金额复制出去，而不是一条一条来。

一屏的布局：
    头部   第 N / M 屏 · 徽章 · 编号 · 本屏 N 对 · 已处理标记
    主体   左：企业账 SA 明细（含「组内第几对」序号、本金/利息分色）
           右：银行账 ZR 明细（一对一行，多解行标橙 + tooltip 列候选编号）
    校验条 银行账合计 / 企业账本金 / 企业账利息 / 企业账收保证金 / 差异 / 多解
    按钮   复制 SA 凭证号 / 复制 ZR 金额 / 本屏已处理 · 次行：复制 ZR 凭证号 / 跳过 / 翻屏

多解只标记、不提供改选——实测 144 个多解对里 143 个的候选编号组凭证已被其它配对占满，
而且多解的定义就是「金额完全相同」，改选不影响配平（详见 docs/使用说明.md）。
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import theme
import version
from models import Confidence, fmt_amount_display

SA_HEADERS = ["序", "角色", "凭证编号", "金额", "文本"]
ZR_HEADERS = ["序", "凭证编号", "金额", "记账日期", "文本", "多解"]

SA_TEXT_COL = SA_HEADERS.index("文本")
ZR_TEXT_COL = ZR_HEADERS.index("文本")
ZR_MULTI_COL = ZR_HEADERS.index("多解")

# 行底纹 = **配对色**（用户 2026-10-16：「每个左右配对的用颜色底色对应区分，
# 每个模式界面配对显示都需要」）：同一对（SA 明细 ↔ 那一条 ZR）同色、相邻对交替。
# 原来按「角色」上色（本金蓝 / 利息绿 / 收保证金紫）已被替换 —— 角色没丢，
# 仍在「角色」列的文字里；底色改成配对色后，一眼能看出「这 2 条 SA 对那 1 条 ZR」。
_PAIR_BG = [theme.brush(c) for c in theme.PAIR_ROW_BG]

ROW_HEIGHT = 28

ROW_HEIGHT = 28


def _card(title):
    """白卡片（细边框 + 标题前的主色竖条），与主界面同一套层次语言。"""
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 12, 14, 14)
    layout.setSpacing(8)

    head = QHBoxLayout()
    head.setSpacing(8)
    bar = QFrame()
    bar.setObjectName("cardBar")
    bar.setFixedSize(4, 14)
    head.addWidget(bar)
    label = QLabel(title)
    label.setProperty("role", "cardTitle")
    head.addWidget(label)
    head.addStretch(1)
    layout.addLayout(head)
    return frame, layout, head


def _table(headers, widths, stretch_col):
    """只读表格。列宽**只在建表时设一次**——刷新时改列宽/逐行量宽是大表变慢的元凶。"""
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionMode(QTableWidget.NoSelection)
    table.setFocusPolicy(Qt.NoFocus)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
    # ⚠️ 按像素滚动：左右两表要按「对」联动（见 PairWizard._sync_scroll），
    # 默认的 ScrollPerItem 下滚动条的值是行号，按行号 × 行高换算会滚飞。
    table.setVerticalScrollMode(QTableWidget.ScrollPerPixel)
    header = table.horizontalHeader()
    for col, width in enumerate(widths):
        if col == stretch_col:
            header.setSectionResizeMode(col, QHeaderView.Stretch)
        elif width:
            header.setSectionResizeMode(col, QHeaderView.Interactive)
            table.setColumnWidth(col, width)
        else:
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
    return table


VERIFY_FIELDS = ("银行账合计", "企业账本金", "企业账利息", "企业账收保证金", "差异", "多解")


class WizardPage(QWidget):
    # 对外动作都发信号，页面自己不碰剪贴板也不写文件——便于测试与替换
    copy_sa = Signal(str)
    copy_zr = Signal(str)
    copy_zr_no = Signal(str)
    processed = Signal(int)        # 参数 = 1 基屏序
    skipped = Signal(int)          # 参数 = 1 基屏序
    index_changed = Signal(int)    # 参数 = 0 基屏序（列表位置），给进度落盘用
    auto_fill = Signal()           # 把本屏填进网页并点「查询」（仅自动填单变体有按钮）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._result = None
        self._processed = set()
        self._order = 0            # 0 基屏序
        self._build()
        # 左右两表按「对」滚动联动（见 _sync_scroll）：滚哪边另一边跟着走到同一对
        self._syncing = False
        self._sa_pair_at = []      # SA 表行 → 组内对序号(1基)
        self._zr_pair_at = []      # ZR 表行 → 组内对序号(1基)；每对只占首行有内容，
                                   # 但**逐行与 _sa_pair_at 相同**（占位行归属它那一对）
        self._sa_first_row_of = {}  # 对序号 → SA 表首行
        self._zr_row_of = {}       # 对序号 → ZR 表行
        for a, b in ((self.tbl_sa, self.tbl_zr), (self.tbl_zr, self.tbl_sa)):
            a.verticalScrollBar().valueChanged.connect(
                lambda v, _a=a, _b=b: self._sync_scroll(_a, _b, v))
        self._refresh()

    # ------------------------------------------------------------------ 构建
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        # ---- 头部 ----
        head = QHBoxLayout()
        head.setSpacing(10)
        self.lbl_progress = QLabel("—")
        self.lbl_progress.setProperty("role", "cardTitle")
        head.addWidget(self.lbl_progress)

        self.badge = QLabel("")
        head.addWidget(self.badge)

        self.lbl_code = QLabel("")
        self.lbl_code.setProperty("role", "kvValue")
        head.addWidget(self.lbl_code)

        self.lbl_count = QLabel("")
        self.lbl_count.setProperty("role", "hint")
        head.addWidget(self.lbl_count)
        head.addStretch(1)

        self.lbl_done = QLabel("")
        head.addWidget(self.lbl_done)
        root.addLayout(head)

        # ---- 提示条（多解 / 低可信 / 保证金同额 才出现）----
        self.lbl_note = QLabel("")
        self.lbl_note.setProperty("role", "warn")
        self.lbl_note.setWordWrap(True)
        self.lbl_note.setVisible(False)
        root.addWidget(self.lbl_note)

        # ---- 主体：左 SA 明细，右 ZR 明细 ----
        body = QHBoxLayout()
        body.setSpacing(10)
        body.addWidget(self._build_sa_card(), 3)
        body.addWidget(self._build_zr_card(), 2)
        root.addLayout(body, 1)

        # ---- 屏级校验条（预建固定 6 项，刷新只改文字，避免反复建删控件）----
        root.addWidget(self._build_verify_strip())

        # ---- 主要动作 ----
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.btn_copy_sa = self._big("复制 SA 凭证号", "goButton")
        self.btn_copy_sa.setToolTip("复制本屏全部企业账凭证编号（含本金与利息，多条换行），直接粘到网页里逐条勾选")
        self.btn_copy_sa.clicked.connect(self.copy_sa_clicked)
        actions.addWidget(self.btn_copy_sa)

        # 2026-10-14 用户要求：复制的是**文本**（原来复制金额）——
        # 网页右侧现在也填文本，复制与自动填单必须同源同口径。
        self.btn_copy_zr = self._big("复制 ZR 文本", "goButton")
        self.btn_copy_zr.setToolTip(
            "复制本屏全部银行账**文本**（多条换行、已单行化与去重），"
            "直接粘到网页右侧的「文本」框里")
        self.btn_copy_zr.clicked.connect(self.copy_zr_clicked)
        actions.addWidget(self.btn_copy_zr)

        # 自动填单（测试期）：把本屏直接填进网页并点查询，替代"复制→切窗口→粘→点查询"
        if version.AUTO_VARIANT:
            # 2026-10-14 用户要求：右侧改填「文本」，并补上最后两步
            # （两边全选 / 清账）—— 与后两个模式的流程完全一致。
            self.btn_auto_fill = self._big("自动填写并清账", "goButton")
            self.btn_auto_fill.setToolTip(
                "本屏一键走完：把 SA 凭证号 / ZR 文本填进网页的「凭证编号」「文本」\n"
                "→ 点「查询」→ **两边点表格「全选」** → 表尾金额对账 → 点「清账」。\n"
                "流程与你手工操作一致：hover 输入框点 ❌ 清旧值 → 点 ▼ 开批量弹窗\n"
                "→ 批量粘贴 → 确认 → 查询 → 全选 → 清账。\n"
                "不会动你手工设的其他筛选条件（不点「重置」）。\n"
                "定位每次实时按页面标签来：缩放切换、窗口挪动、换显示器都不影响。\n"
                "需要短暂把浏览器带到最前，期间别动鼠标键盘；筛选区被「更多」收起会先展开。\n"
                "⚠️「清账」不可逆：表尾「企业账 / 银行账」与本屏合计对不上就当场中止、不点清账。")
            self.btn_auto_fill.clicked.connect(self.auto_fill.emit)
            actions.addWidget(self.btn_auto_fill)

        self.btn_done = self._big("本屏已处理，下一屏  Space", "goButton")
        self.btn_done.clicked.connect(self.mark_done)
        actions.addWidget(self.btn_done)
        actions.addStretch(1)
        root.addLayout(actions)

        # ---- 次要动作 ----
        minor = QHBoxLayout()
        minor.setSpacing(10)
        self.btn_copy_zr_no = self._big("复制 ZR 凭证号")
        self.btn_copy_zr_no.clicked.connect(self.copy_zr_no_clicked)
        minor.addWidget(self.btn_copy_zr_no)

        self.btn_skip = self._big("跳过本屏  S")
        self.btn_skip.clicked.connect(self.skip)
        minor.addWidget(self.btn_skip)
        minor.addStretch(1)

        self.btn_prev = self._big("← 上一屏")
        self.btn_prev.clicked.connect(self.goto_prev)
        minor.addWidget(self.btn_prev)
        self.btn_next = self._big("下一屏 →")
        self.btn_next.clicked.connect(self.goto_next)
        minor.addWidget(self.btn_next)
        root.addLayout(minor)

        # ---- 底部进度 ----
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        bottom.addWidget(self.bar, 1)
        self.lbl_hint = QLabel("")
        self.lbl_hint.setProperty("role", "muted")
        bottom.addWidget(self.lbl_hint)
        root.addLayout(bottom)

    def _big(self, text, object_name="bigButton"):
        btn = QPushButton(text)
        btn.setObjectName(object_name)
        # 关键：按钮不接受焦点，否则空格/回车会被按钮吃掉，快捷键失效
        btn.setFocusPolicy(Qt.NoFocus)
        btn.setCursor(Qt.PointingHandCursor)
        return btn

    def _build_sa_card(self):
        frame, layout, head = _card("企业账 SA —— 要复制凭证编号的这一侧")
        self.lbl_sa_count = QLabel("")
        self.lbl_sa_count.setProperty("role", "hint")
        head.addWidget(self.lbl_sa_count)
        # 序/角色/凭证编号/金额 自适应，文本拉伸
        self.tbl_sa = _table(SA_HEADERS, [0, 0, 0, 0, 0], SA_TEXT_COL)
        layout.addWidget(self.tbl_sa, 1)
        return frame

    def _build_zr_card(self):
        frame, layout, head = _card("银行账 ZR —— 要复制金额的这一侧")
        self.lbl_zr_count = QLabel("")
        self.lbl_zr_count.setProperty("role", "hint")
        head.addWidget(self.lbl_zr_count)
        self.lbl_zr_total = QLabel("—")
        self.lbl_zr_total.setStyleSheet(
            f"color:{theme.BRAND};font-size:15px;font-weight:600;")
        head.addWidget(self.lbl_zr_total)
        # 序/凭证编号/金额/记账日期 自适应，文本拉伸，多解列固定窄
        self.tbl_zr = _table(ZR_HEADERS, [0, 0, 0, 0, 0, 56], ZR_TEXT_COL)
        layout.addWidget(self.tbl_zr, 1)
        return frame

    def _build_verify_strip(self):
        """屏级校验条：**预建固定 6 项**。

        之前是每屏 `deleteLater()` 清空重建，踩过「旧标签没被真正删除、仍被绘制，
        新旧数字叠在一起」的坑。项数固定后就不需要建删了，只 setText。
        """
        frame = QFrame()
        frame.setObjectName("card")
        row = QHBoxLayout(frame)
        row.setContentsMargins(14, 10, 14, 10)
        row.setSpacing(24)
        self._verify_cells = {}
        for field in VERIFY_FIELDS:
            col = QVBoxLayout()
            col.setSpacing(2)
            label = QLabel(field)
            label.setProperty("role", "kvLabel")
            value = QLabel("—")
            value.setStyleSheet(f"color:{theme.TEXT_PRIMARY};font-size:14px;font-weight:600;")
            col.addWidget(label)
            col.addWidget(value)
            row.addLayout(col)
            self._verify_cells[field] = (label, value)
        row.addStretch(1)
        return frame

    # ------------------------------------------------------------------ 数据
    def set_result(self, result, processed=None, index=0):
        self._result = result
        self._processed = set(processed or ())
        total = len(result.screens) if result else 0
        self._order = max(0, min(index, max(0, total - 1)))
        self._refresh()

    def current_screen(self):
        if not self._result or not self._result.screens:
            return None
        return self._result.screens[self._order]

    def current_index(self):
        """0 基屏序（给进度落盘用；`+1` 即 1 基屏序）。"""
        return self._order

    def current_order(self):
        """1 基屏序。"""
        return self._order + 1

    def processed_set(self):
        return set(self._processed)

    def goto_index(self, order):
        if not self._result or not self._result.screens:
            return
        total = len(self._result.screens)
        order = max(0, min(order, total - 1))
        if order != self._order:
            self._order = order
            self._refresh()
            self.index_changed.emit(order)

    def goto_next(self):
        self.goto_index(self._order + 1)

    def goto_prev(self):
        self.goto_index(self._order - 1)

    def goto_next_unprocessed(self):
        """跳到下一屏还没处理完的。

        先在后面找；后面都处理完了就回到前面找（跳过的还能找回来）；
        全部处理完则停在原地——此时界面显示「全部处理完」。
        """
        if not self._result or not self._result.screens:
            return
        total = len(self._result.screens)
        for step in range(1, total + 1):
            cand = (self._order + step) % total
            if not self._result.screens[cand].is_done(self._processed):
                self.goto_index(cand)
                return
        self._refresh()

    def goto_first_unprocessed(self):
        """落到第一条还没处理完的屏；全处理完就停在第一屏。"""
        if not self._result or not self._result.screens:
            return
        for order, screen in enumerate(self._result.screens):
            if not screen.is_done(self._processed):
                self.goto_index(order)
                return
        self.goto_index(0)

    def goto_pair(self, pair_index):
        """从「全部配对」页双击某一行跳过来：定位到包含该对的那一屏。"""
        if not self._result:
            return False
        screen = self._result.screen_of(pair_index)
        if screen is None:
            return False
        self.goto_index(screen.order - 1)
        return True

    # ------------------------------------------------------------------ 动作
    def copy_sa_clicked(self):
        screen = self.current_screen()
        if screen:
            self.copy_sa.emit(screen.sa_copy_text())

    def copy_zr_clicked(self):
        screen = self.current_screen()
        if screen:
            self.copy_zr.emit(screen.zr_text_copy_text())

    def copy_zr_no_clicked(self):
        screen = self.current_screen()
        if screen:
            self.copy_zr_no.emit(screen.zr_no_copy_text())

    def mark_done(self):
        """标记**整屏**已处理：把屏内每一对的 index 都加进去（进度粒度仍是「对」）。"""
        screen = self.current_screen()
        if not screen:
            return
        for p in screen.pairs:
            self._processed.add(p.index)
        self.processed.emit(screen.order)
        self.goto_next_unprocessed()

    def skip(self):
        screen = self.current_screen()
        if not screen:
            return
        self.skipped.emit(screen.order)
        self.goto_next_unprocessed()

    # ------------------------------------------------------------------ 渲染
    def _refresh(self):
        screens = self._result.screens if self._result else []
        total = len(screens)
        has = total > 0

        widgets = [self.btn_copy_sa, self.btn_copy_zr, self.btn_copy_zr_no,
                   self.btn_done, self.btn_skip, self.btn_prev, self.btn_next,
                   self.tbl_sa, self.tbl_zr]
        if version.AUTO_VARIANT:
            widgets.append(self.btn_auto_fill)
        for widget in widgets:
            widget.setEnabled(has)

        if not has:
            self.lbl_progress.setText("还没有配对结果")
            self.lbl_code.setText("")
            self.lbl_count.setText("")
            self.badge.setText("")
            self.badge.setVisible(False)
            self.lbl_note.setVisible(False)
            self.lbl_zr_total.setText("—")
            self.lbl_sa_count.setText("")
            self.lbl_zr_count.setText("")
            self.tbl_sa.setRowCount(0)
            self.tbl_zr.setRowCount(0)
            for _label, value in self._verify_cells.values():
                value.setText("—")
            self.lbl_hint.setText("")
            self.bar.setRange(0, 1)
            self.bar.setValue(0)
            self.lbl_done.setText("")
            return

        screen = screens[self._order]
        done_screens = self._result.done_screen_count(self._processed)
        done_pairs = self._result.done_pair_count(self._processed)

        self.lbl_progress.setText(f"第 {screen.order} / {total} 屏")
        self.lbl_code.setText(screen.label)
        self.lbl_count.setText(f"本屏 {screen.pair_count} 对"
                               + ("　仅 1 对" if screen.pair_count == 1 else ""))
        self.badge.setText(self._badge_text(screen))
        self.badge.setVisible(True)
        self._style_badge(screen)

        self.lbl_sa_count.setText(f"{self.tbl_rows_sa(screen)} 条")
        self.lbl_zr_count.setText(f"{screen.pair_count} 条")
        zr_total = screen.zr_amount()
        self.lbl_zr_total.setText(fmt_amount_display(abs(zr_total) if zr_total is not None else None))

        self._fill_sa(screen)
        self._fill_zr(screen)
        self._fill_verify(screen)
        self._reset_scroll()

        if screen.is_done(self._processed):
            self.lbl_done.setText("✓ 本屏已处理")
            self.lbl_done.setStyleSheet(f"color:{theme.SUCCESS};font-weight:600;")
        else:
            self.lbl_done.setText(f"本屏已处理 {screen.done_pair_count(self._processed)}"
                                 f" / {screen.pair_count} 对")
            self.lbl_done.setStyleSheet(f"color:{theme.TEXT_TERTIARY};")

        note = screen.note()
        self.lbl_note.setText(note)
        self.lbl_note.setVisible(bool(note))

        self.bar.setRange(0, total)
        self.bar.setValue(done_screens)
        self.btn_copy_sa.setText(f"复制 SA 凭证号（{self.tbl_rows_sa(screen)}）")
        zr_n = len([x for x in screen.zr_text_copy_text().split("\n") if x])
        self.btn_copy_zr.setText(f"复制 ZR 文本（{zr_n}）")
        if done_screens >= total:
            self.lbl_hint.setText(f"全部 {total} 屏已处理完 ✓　·　可以导出处理后的 Excel 了")
        else:
            self.lbl_hint.setText(f"已处理 {done_screens} / {total} 屏"
                                  f"（{len(self._result.pairs)} 对中 {done_pairs} 对）"
                                  f"　·　进度已记住，重开文件可续")

        self.btn_prev.setEnabled(self._order > 0)
        self.btn_next.setEnabled(self._order < total - 1)

    @staticmethod
    def tbl_rows_sa(screen):
        return len(screen.sa_rows_with_ordinal())

    def _badge_text(self, screen):
        summary = screen.confidence_summary()
        if len(summary) > 1:
            text = "　".join(f"{c.label} {n}" for c, n in summary)
        else:
            text = screen.primary_confidence.label
        if screen.is_multi_count:
            text += f"　·　多解 {screen.is_multi_count}"
        if screen.is_dup:
            text += "　·　需核对（文本重复）"      # 这一屏的自动清账会被金额闸门拦下
        return text

    def _style_badge(self, screen):
        bg, border, fg = theme.BADGE.get(screen.primary_confidence.value,
                                         theme.BADGE["none"])
        if screen.is_mixed:
            border = theme.WARN_BORDER        # 混合屏用橙边区分，一眼看出不是纯高可信
        if screen.is_multi_count or screen.is_dup:
            fg = theme.WARN_TEXT
        self.badge.setStyleSheet(
            f"background:{bg};border:1px solid {border};color:{fg};"
            "border-radius:11px;padding:3px 12px;font-size:12px;font-weight:500;")

    # ------------------------------------------------------------ 滚动联动
    def _reset_scroll(self):
        """换屏后两表都回到顶部（否则会沿用上一屏的滚动位置，停在半截数据上）。"""
        self._syncing = True
        try:
            for table in (self.tbl_sa, self.tbl_zr):
                table.verticalScrollBar().setValue(0)
        finally:
            self._syncing = False

    def _sync_scroll(self, src, dst, value):
        """左右两表**逐行像素同步**：滚哪边，另一边立刻跟到同一位置。

        用户 2026-10-16：「鼠标在屏幕下滑时，左右应该一起下滑……配对的显示左右不要错位」。

        能这么简单，是因为**两表行数一定相同**：ZR 表按 SA 表的行结构占位
        （`_fill_zr`：一条 ZR 写在它那一对的首行，该对的其余行留空）。滚动条范围一致，
        `value` 直接对应即可，不需要任何"按对映射"，也就没有映射误差与抖动。

        ⚠️ 源表到底 → 目标也到底：两侧 viewport 高度可能差几个像素（横向滚动条占位），
        靠这一条兜底，避免"我到底了、另一边还差一截"。
        """
        if self._syncing:
            return
        self._syncing = True
        try:
            bar = dst.verticalScrollBar()
            src_bar = src.verticalScrollBar()
            target = bar.maximum() if (src_bar.maximum() > 0
                                       and value >= src_bar.maximum()) else value
            if bar.value() != target:
                bar.setValue(target)
        finally:
            self._syncing = False

    def _fill_sa(self, screen):
        rows = screen.sa_rows_with_ordinal()
        table = self.tbl_sa
        table.setUpdatesEnabled(False)
        try:
            table.setRowCount(len(rows))          # 复用行，多退少补
            self._sa_pair_at = []
            self._sa_first_row_of = {}
            for i, (ordinal, detail) in enumerate(rows):
                voucher = detail.voucher
                texts = (str(ordinal), detail.role.label, voucher.voucher_no,
                         f"{voucher.amount:.2f}", voucher.text)
                # 同一对（含本金 + 利息两条明细）同色，与右侧那条 ZR 同色
                color = _PAIR_BG[(ordinal - 1) % len(_PAIR_BG)]
                self._sa_pair_at.append(ordinal)
                self._sa_first_row_of.setdefault(ordinal, i)
                for col, text in enumerate(texts):
                    item = table.item(i, col)
                    if item is None:              # 只在新增行时新建 item
                        item = QTableWidgetItem()
                        table.setItem(i, col, item)
                    if item.text() != text:
                        item.setText(text)
                    item.setBackground(color)      # color 已是 QBrush（见 _PAIR_BG）
                    if col == 3:
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    elif col == SA_TEXT_COL:
                        # 文本列会被挤窄，挂 tooltip 保证完整内容随时可查
                        item.setToolTip(voucher.text)
        finally:
            table.setUpdatesEnabled(True)

    def _fill_zr(self, screen):
        """填银行账表 —— **与 SA 表逐行同高**（一条 ZR 写在该对的首行，其余行留空）。

        ⚠️ 为什么不再"一对一行"（用户 2026-10-16：「划到某些地方配对显示会错位」）：
        两表行数不同时滚动范围不同 —— SA 表 60 行 / ZR 表 30 行那种屏，SA 表滚过一半
        ZR 表就到底了，继续滚就全是错位。按 SA 表的行结构占位后，两表逐行对应、
        滚动范围一致，怎么滚都不会错位（`_sync_scroll` 也因此简化成像素同步）。
        """
        rows = screen.zr_rows_with_ordinal()
        table = self.tbl_zr
        table.setUpdatesEnabled(False)
        try:
            total = self.tbl_sa.rowCount()          # = 本屏 SA 明细行数
            table.setRowCount(total)
            # ⚠️ `_zr_pair_at` 与 `_sa_pair_at` **逐行一致**（占位行也归属它那一对）——
            #    两表行结构相同，这样"左右同一行属于同一对"就是可以直接断言的不变量；
            #    原来占位行填 None，测试里按行号取对就会莫名对不上。
            # 一遍走完：建/清空格子 + 按行归属的对上底色（占位行也要有 item 才能着色）。
            # ⚠️ 别分两遍 —— 每屏都要重建 total×6 个格子，多一遍就多几十毫秒
            #   （测试里「单击本屏已处理」原本卡在 150ms 线上就是这个）。
            cols = range(table.columnCount())
            for r in range(total):
                ordinal = self._sa_pair_at[r] if r < len(self._sa_pair_at) else None
                bg = _PAIR_BG[((ordinal or 1) - 1) % len(_PAIR_BG)]
                for col in cols:
                    item = table.item(r, col)
                    if item is None:
                        item = QTableWidgetItem()
                        table.setItem(r, col, item)
                    elif item.text():
                        item.setText("")
                    item.setBackground(bg)
            self._zr_pair_at = [self._sa_pair_at[r] if r < len(self._sa_pair_at)
                                else None for r in range(total)]
            self._zr_row_of = {}
            for ordinal, pair, voucher in rows:
                r = self._sa_first_row_of.get(ordinal)
                if r is None or r >= total:
                    continue                        # 找不到归属行（理论上不会）
                multi = "多解" if pair.is_multi else ""
                self._zr_pair_at[r] = ordinal
                self._zr_row_of.setdefault(ordinal, r)
                texts = (str(ordinal), voucher.voucher_no, f"{voucher.amount:.2f}",
                         voucher.date, voucher.text, multi)
                for col, text in enumerate(texts):
                    item = table.item(r, col)
                    # ⚠️ **内容没变就别 setText**：`QTableWidgetItem.setText` 每次都会发
                    #    dataChanged → 视图重算，实测 297 次调用能吃掉 ~200ms
                    #    （cProfile：1485 次 setText = 1.02s，占 _refresh 的 96%）。
                    if item.text() != text:
                        item.setText(text)
                    item.setForeground(theme.brush(theme.TEXT_PRIMARY))
                    if col == 2:
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    elif col == ZR_TEXT_COL:
                        item.setToolTip(voucher.text)
                    elif col == ZR_MULTI_COL:
                        item.setTextAlignment(Qt.AlignCenter)
                        if pair.is_multi:
                            # 「多解」的警示**只占这一格**（橙底橙字）：整行橙底会把
                            # "左右同一对同色"冲掉 —— 而那正是要的效果。
                            item.setBackground(theme.brush(theme.WARN_BG))
                            item.setForeground(theme.brush(theme.WARN_TEXT))
                            item.setToolTip(
                                "该笔银行账的金额与多个编号组都能对上（金额完全相同）："
                                + "、".join(pair.candidates)
                                + "\n程序按最冷门优先挑了一个；金额配平不受影响。")
                        else:
                            item.setToolTip("")
                if pair.is_multi:
                    table.item(r, 0).setToolTip("本行与多个编号组金额相同，属「多解」")
                    # 橙底在写完内容后覆盖（上面统一刷了配对色）
                    table.item(r, ZR_MULTI_COL).setBackground(
                        theme.brush(theme.WARN_BG))
        finally:
            table.setUpdatesEnabled(True)

    def _fill_verify(self, screen):
        values = {
            "银行账合计": (fmt_amount_display(abs(screen.zr_amount())
                                          if screen.zr_amount() is not None else None), None),
            "企业账本金": (fmt_amount_display(screen.sa_principal), None),
            "企业账利息": (fmt_amount_display(screen.sa_interest), None),
            "企业账收保证金": (fmt_amount_display(screen.sa_receipt), None),
            "差异": (f"{screen.diff():.2f}",
                     # 含「仅本金」对的屏差异非 0 是预期（那一层没并利息行），不标红
                     "ok" if screen.diff() == 0 else
                     ("neutral" if any(p.confidence is Confidence.LOOSE
                                       for p in screen.pairs) else "bad")),
            "多解": (f"{screen.is_multi_count} 条" if screen.is_multi_count else "无",
                     "warn" if screen.is_multi_count else None),
        }
        for field, (text, tone) in values.items():
            label, value = self._verify_cells[field]
            value.setText(text)
            if field == "企业账收保证金" and screen.sa_receipt == 0:
                label.setVisible(False)
                value.setVisible(False)
                continue
            label.setVisible(True)
            value.setVisible(True)
            color = {"ok": theme.SUCCESS, "bad": theme.DANGER,
                     "warn": theme.WARNING, "neutral": theme.TEXT_SECONDARY}.get(
                         tone, theme.TEXT_PRIMARY)
            weight = "600" if tone in ("ok", "bad", "warn") else "500"
            value.setStyleSheet(f"color:{color};font-size:14px;font-weight:{weight};")
