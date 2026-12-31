"""总览页与未匹配清单页。

- `OverviewPage`  全部配对一张表，双击任意一行直接跳到向导的那一对；
- `UnmatchedPage` 未匹配凭证，按银行账/企业账分两个页签，每条都写明未匹配原因。
"""
from decimal import Decimal

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import theme
from models import fmt_amount

OVERVIEW_HEADERS = ["序号", "屏号", "可信度", "编号", "SA凭证号", "SA本金", "SA利息",
                    "ZR金额", "差异", "状态", "备注"]
UNMATCHED_HEADERS = ["凭证编号", "类型", "记账日期", "金额", "文本", "摘要", "未匹配原因"]
# 列号一律按表头名取（别写死数字，插一列就全错）
UNMATCHED_TEXT_COL = UNMATCHED_HEADERS.index("文本")
UNMATCHED_ABSTRACT_COL = UNMATCHED_HEADERS.index("摘要")
UNMATCHED_REASON_COL = UNMATCHED_HEADERS.index("未匹配原因")

# 列号用表头名取，别写死数字——插一列就会全错
OV_DIFF_COL = OVERVIEW_HEADERS.index("差异")
OV_STATUS_COL = OVERVIEW_HEADERS.index("状态")

STATUS_DONE = "✓ 已处理"
_GREEN = QColor(theme.SUCCESS)
_RED = QColor(theme.DANGER)
_NEUTRAL = QColor(theme.TEXT_PRIMARY)


def _configure(table, wrap_cols=()):
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setAlternatingRowColors(False)
    table.setWordWrap(False)
    table.verticalHeader().setDefaultSectionSize(28)
    for col in wrap_cols:
        table.setWordWrap(True)


def _wrap_tip(text, width=32):
    """给 tooltip 用的**硬折行**（每 width 个字符一个换行）。

    ⚠️ 不能指望 Qt 自己折：这些列里装的是**单行长文本**（中文、没有空格），
    tooltip 在某些环境下会整行铺出去、顶出屏幕，用户看到的就是"悬浮了但看不全"
    （用户 2026-10-16 反馈的就是这个）。自己折好最稳。
    """
    text = "" if text is None else str(text)
    if len(text) <= width:
        return text
    return "\n".join(text[i:i + width] for i in range(0, len(text), width))


def _money_cell(value):
    item = QTableWidgetItem(fmt_amount(value) if value is not None else "")
    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return item


def ov_note(pair):
    """总览行的备注完整文本（多解时把候选编号都列出来）。"""
    parts = []
    if pair.is_multi:
        parts.append(f"编号有多组候选：{'、'.join(pair.candidates)}")
    if pair.note:
        parts.append(pair.note)
    return "\n".join(parts)


def _set_widths(table, fixed, stretch_col):
    """列宽策略：窄列自适应，长文本列给固定宽，最后一列吃掉剩余宽度。

    全用 ResizeToContents 会让长文本列把总宽撑爆，右侧列被挤出可视区
    （未匹配清单的「原因」列就这么被藏过），所以长文本列一律给固定宽。
    """
    header = table.horizontalHeader()
    for col in range(table.columnCount()):
        name = table.horizontalHeaderItem(col).text()
        if col == stretch_col:
            header.setSectionResizeMode(col, QHeaderView.Stretch)
        elif name in fixed:
            header.setSectionResizeMode(col, QHeaderView.Interactive)
            table.setColumnWidth(col, fixed[name])
        else:
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)


class OverviewPage(QWidget):
    open_pair = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pairs = []
        self._row_of = {}          # 配对序号 → 表内行号，供 mark_processed 单行更新
        self._screen_order_of = {}  # 配对序号 → 所属屏号
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self.lbl_head = QLabel("全部配对")
        self.lbl_head.setProperty("role", "cardTitle")
        root.addWidget(self.lbl_head)

        self.table = QTableWidget(0, len(OVERVIEW_HEADERS))
        self.table.setHorizontalHeaderLabels(OVERVIEW_HEADERS)
        _configure(self.table)
        _set_widths(self.table, {"SA凭证号": 180}, len(OVERVIEW_HEADERS) - 1)
        self.table.cellDoubleClicked.connect(self._on_double_click)
        root.addWidget(self.table, 1)

        self.lbl_hint = QLabel("双击任意一行，跳到包含它的那一屏（向导里一屏 = 一个编号组）")
        self.lbl_hint.setProperty("role", "muted")
        root.addWidget(self.lbl_hint)

    def set_result(self, result, processed):
        pairs = result.pairs if result else []
        self._pairs = pairs
        self._row_of = {}
        self._screen_order_of = {}
        for index, screen in (result.screen_of_pair.items() if result else ()):
            self._screen_order_of[index] = screen.order
        self.table.setUpdatesEnabled(False)      # 6000+ 个单元格逐格上色，关掉重绘快一个量级
        try:
            self.table.setRowCount(len(pairs))
            for row, pair in enumerate(pairs):
                self._row_of[pair.index] = row
                cells = self._row_cells(pair, pair.index in processed)
                color = theme.BADGE.get(pair.confidence.value, theme.BADGE["none"])[0]
                for col, item in enumerate(cells):
                    item.setBackground(theme.brush(color))
                    self.table.setItem(row, col, item)
                # 备注可能很长（多解时会列出全部候选编号），列宽放不下，挂 tooltip 补足
                if pair.note or pair.is_multi:
                    cells[-1].setToolTip(ov_note(pair))
        finally:
            self.table.setUpdatesEnabled(True)
        self.refresh_head(processed)

    def _row_cells(self, pair, done):
        cells = [
            QTableWidgetItem(str(pair.index)),
            QTableWidgetItem(str(self._screen_order_of.get(pair.index, ""))),
            QTableWidgetItem(pair.confidence.label),
            QTableWidgetItem(pair.code or "—"),
            QTableWidgetItem(pair.sa_copy_text().replace("\n", " / ")),
            _money_cell(pair.sa_principal),
            _money_cell(pair.sa_interest),
            _money_cell(abs(pair.zr_amount()) if pair.zr_amount() is not None else None),
            _money_cell(pair.diff()),
            QTableWidgetItem(STATUS_DONE if done else ""),
            QTableWidgetItem(ov_note(pair)),
        ]
        if done:
            cells[OV_STATUS_COL].setForeground(_GREEN)
        if pair.confidence.value != "loose" and pair.diff() != 0:
            cells[OV_DIFF_COL].setForeground(_RED)
        return cells

    def mark_processed(self, index, done=True):
        """只更新这一行的状态列。

        ⚠️ 别在这里重建整张表：612 行 × 11 列 = 6700 个单元格重建要 1.3 秒，
        而这是「每点一次已处理」都会走的路径——用户会明显感到卡顿。
        """
        row = self._row_of.get(index)
        if row is None:
            return
        cell = self.table.item(row, OV_STATUS_COL)
        if cell is None:
            return
        cell.setText(STATUS_DONE if done else "")
        cell.setForeground(_GREEN if done else _NEUTRAL)

    def refresh_head(self, processed):
        pairs = getattr(self, "_pairs", [])
        total = len(pairs)
        strict = sum(1 for p in pairs if p.confidence.value == "strict")
        done_pairs = len([i for i in processed if 1 <= i <= total])
        self.lbl_head.setText(
            f"全部配对　共 {total} 对（高可信 {strict} · 低可信 {total - strict}）"
            f"　已处理 {done_pairs} 对")

    def _on_double_click(self, row, _col):
        item = self.table.item(row, 0)
        if item:
            try:
                self.open_pair.emit(int(item.text()))
            except ValueError:
                pass


class UnmatchedPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self.lbl_head = QLabel("未匹配清单")
        self.lbl_head.setProperty("role", "cardTitle")
        root.addWidget(self.lbl_head)

        self.lbl_note = QLabel(
            "这些凭证在当前文件里找不到对手方。导出文件常是「部分快照」，"
            "未匹配属于正常现象——程序不会为了凑数而臆造配对。")
        self.lbl_note.setProperty("role", "hint")
        self.lbl_note.setWordWrap(True)
        root.addWidget(self.lbl_note)

        self.tabs = QTabWidget()
        self.tbl_zr = self._make_table()
        self.tbl_sa = self._make_table()
        self.tabs.addTab(self.tbl_zr, "银行账 ZR")
        self.tabs.addTab(self.tbl_sa, "企业账 SA")
        root.addWidget(self.tabs, 1)

    def _make_table(self):
        table = QTableWidget(0, len(UNMATCHED_HEADERS))
        table.setHorizontalHeaderLabels(UNMATCHED_HEADERS)
        _configure(table)
        _set_widths(table, {"文本": 420, "摘要": 150}, len(UNMATCHED_HEADERS) - 1)
        return table

    def set_result(self, result):
        if not result:
            return
        zr_items = list(result.unmatched_zr)
        sa_items = list(result.unmatched_sa)
        self._fill(self.tbl_zr, zr_items)
        self._fill(self.tbl_sa, sa_items)
        # 两侧的金额汇总（用户 2026-10-16 要求）—— 未匹配的总量有多大，一眼可见
        zr_amt = sum((abs(u.voucher.amount or Decimal("0")) for u in zr_items),
                     Decimal("0"))
        sa_amt = sum((abs(u.voucher.amount or Decimal("0")) for u in sa_items),
                     Decimal("0"))
        self.tabs.setTabText(0, f"银行账 ZR（{len(zr_items)}）")
        self.tabs.setTabText(1, f"企业账 SA（{len(sa_items)}）")
        self.lbl_head.setText(
            f"未匹配清单　共 {len(zr_items) + len(sa_items)} 条"
            f"　·　银行账 {len(zr_items)} 条 合计 {zr_amt:,.2f}"
            f"　·　企业账 {len(sa_items)} 条 合计 {sa_amt:,.2f}")

    def _fill(self, table, items):
        items = sorted(items, key=lambda u: -abs(u.voucher.amount or Decimal("0")))
        table.setRowCount(len(items))
        for row, u in enumerate(items):
            v = u.voucher
            cells = [
                QTableWidgetItem(v.voucher_no),
                QTableWidgetItem(v.vtype),
                QTableWidgetItem(v.date),
                _money_cell(v.amount),
                QTableWidgetItem(v.text),
                QTableWidgetItem(v.abstract),
                QTableWidgetItem(u.reason),
            ]
            for col, item in enumerate(cells):
                item.setBackground(theme.brush(theme.PAGE_BG))
                table.setItem(row, col, item)
            cells[UNMATCHED_REASON_COL].setForeground(Qt.GlobalColor.darkYellow)
            # 列宽装不下的长文本一律挂 tooltip（**自己折行**，见 _wrap_tip）——
            # 「文本 / 摘要 / 未匹配原因」三列都容易比列宽长
            for col in (UNMATCHED_TEXT_COL, UNMATCHED_ABSTRACT_COL,
                        UNMATCHED_REASON_COL):
                cells[col].setToolTip(_wrap_tip(cells[col].text()))
            cells[UNMATCHED_REASON_COL].setToolTip(
                "未匹配原因：\n" + _wrap_tip(u.reason))
