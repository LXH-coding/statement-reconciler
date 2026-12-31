# -*- coding: utf-8 -*-
"""「配对模式」的通用界面：**左右对照表，序号 1..N 严格一一对应**。

一套实现供两个模式共用（差异全部收在 `PageSpec` 里，见文末）：
- 收款对账清账一对一（`receipt`）
- 资金归集对账清账（`pooling`）

与公诚模式的差别
----------------
- 公诚：一次一屏（一个编号组）的卡片向导，靠翻屏推进
- 配对模式：不分屏，**全部配对一次列完**；左栏企业账(SA)、右栏银行账(ZR)，
  第 n 行对着第 n 行；底部选「一次处理 10/20/30/全部」后整批自动跑

滚动同步：两个表共用一个垂直滚动位置（行数相同，错位会让人读错行）。

⚠️ 底部的执行工具条（起始序号 / 批量档 / 每批间隔确认 / 下一批 / 停止 / 清账 / 日志）
**只有这一份实现** —— 里面有几个踩过的坑（批间闸门只在真等时才点亮按钮、
运行中要禁用全部参数控件），复制一份迟早会改漏一边。
"""
from __future__ import annotations

import collections
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import theme
from balance_engine import (KIND_BALANCE, KIND_MARGIN, KIND_RECEIPT,  # 三类对的常量
                            split_dup_text)
from models import TOL
from receipt_engine import extract_payee, one_line   # 文本单行化 + 收款对象（与引擎同源）
from tax_engine import extract_ticket  # 税金模式：右表 tooltip 要显示税单链

STATUS_CLEARED = "✓ 已清账"
_GREEN = QColor(theme.SUCCESS)
_MUTED = QColor(theme.TEXT_TERTIARY)
_WARN = QColor(theme.WARNING)
# 配对底纹（同一对左右同色、相邻对交替）预转成画笔 —— `setBackground` 不收字符串
_PAIR_BG = [theme.brush(c) for c in theme.PAIR_ROW_BG]

# 批量档位：显示文案 → 条数（0 = 全部）
BATCH_CHOICES = (("一次 10 条", 10), ("一次 20 条", 20),
                 ("一次 30 条", 30), ("全部一次", 0))


def _configure(table):
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setAlternatingRowColors(False)
    table.setWordWrap(False)
    table.verticalHeader().setDefaultSectionSize(28)
    # ⚠️ **必须设成按像素滚动**：默认的 `ScrollPerItem` 下滚动条的值是**行号**，
    # `_sync_scroll` 却按像素（行号 × 行高）换算 → 拆行模式下算出来恒为 0，
    # 右表一动不动（用户 2026-10-16 反馈"要自己左右找配对"的根因）。
    # 顺带：按像素滚比按行滚更跟手，滚轮是平滑的小步而不是整行跳。
    table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)


def _paint_row(table, row, bg):
    """把一行的所有格子刷上底色（`bg` 为 None 就跳过 = 保持默认白）。

    ⚠️ 逐格设置而不是 QSS 着色：见 `theme` 模块头那两条性能约定；而且这里的颜色
    是按**对**算的（同一对左右同色、相邻对交替），选择器也表达不出来。
    """
    if bg is None:
        return
    for col in range(table.columnCount()):
        item = table.item(row, col)
        if item is not None:
            item.setBackground(bg)


def _money(value):
    item = QTableWidgetItem("" if value is None else f"{value:,.2f}")
    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return item


def _text(value, tip=True):
    item = QTableWidgetItem(value or "")
    if tip and value:
        item.setToolTip(value)
    return item


class _SideCard(QFrame):
    """一侧的表格卡片：标题条 + 表格。"""

    def __init__(self, title, headers, tip="", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        head = QFrame()          # 裸 QFrame 无 QSS 背景=透明，正好压在白色卡片上
        hl = QHBoxLayout(head)
        hl.setContentsMargins(12, 8, 12, 8)
        hl.setSpacing(8)
        bar = QFrame()
        bar.setObjectName("cardBar")
        bar.setFixedSize(3, 14)
        hl.addWidget(bar)
        lbl = QLabel(title)
        lbl.setProperty("role", "cardTitle")
        hl.addWidget(lbl)
        hl.addStretch(1)
        self.lbl_tip = QLabel(tip)
        self.lbl_tip.setProperty("role", "muted")
        hl.addWidget(self.lbl_tip)
        root.addWidget(head)

        self.table = QTableWidget(0, len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        _configure(self.table)
        header = self.table.horizontalHeader()
        # ⚠️ 列宽是按「窗口最小宽度 1080 时两张表各 ~520px」定的：
        #    固定列总计必须留得下「文本」列，否则窄窗口下**「状态」列会被整列推出可视区**
        #    （实测 960 宽时就是那样 —— 而「状态」正是看勾选情况的那一列）。
        for col in range(len(headers)):
            name = headers[col]
            if name == "序号":
                header.setSectionResizeMode(col, QHeaderView.Fixed)
                # 56 而不是 46：序号最大到 4 位数（1563），46 会显示成「1…」；
                # 拆行模式副行还要放「↳」，同样需要这点宽度。
                self.table.setColumnWidth(col, 56)
            elif name == "金额":
                header.setSectionResizeMode(col, QHeaderView.Fixed)
                self.table.setColumnWidth(col, 104)
            elif name == "状态":
                header.setSectionResizeMode(col, QHeaderView.Fixed)
                # 88 而不是 72：打完勾是「✓ 已清账」（1 个符号 + 3 个汉字 + 空格），
                # 72 下会被截成「✓ 已…」—— 那正是要看的那一列，不能说半句话。
                self.table.setColumnWidth(col, 88)
            elif name == "凭证编号":
                header.setSectionResizeMode(col, QHeaderView.Fixed)
                self.table.setColumnWidth(col, 104)
            elif name == "收款对象":
                header.setSectionResizeMode(col, QHeaderView.Interactive)
                self.table.setColumnWidth(col, 110)
            elif name == "方向":                      # 资金归集：归集 / 下拨
                header.setSectionResizeMode(col, QHeaderView.Fixed)
                self.table.setColumnWidth(col, 64)
            elif name == "类型":                      # 金额配平：收款 / 保证金 / 配平
                header.setSectionResizeMode(col, QHeaderView.Fixed)
                self.table.setColumnWidth(col, 72)
            else:                                    # 「文本」：吃掉剩下的宽度
                header.setSectionResizeMode(col, QHeaderView.Stretch)
        # ⚠️ 这一行丢过一次（重写本文件时漏掉）：表格没进布局 → parent 为 None、
        # isHidden() 恒为 True，**界面上整块空白、截图里两张表都没有**，
        # 而单测里 rowCount()/item() 全部照常 —— 所以必须有断言盯着它（见测试）。
        root.addWidget(self.table, 1)


# --------------------------------------------------------------------------- #
# 模式差异（文字与列头）—— 页面实现完全共用
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class PageSpec:
    """一个配对模式在界面上的差异。

    `summary_fn(result)` → `(标题, 摘要行, 未匹配行)`：三个都是纯字符串，
    取值只用 `result.stats` / `result.pairs` / `result.unmatched_*`，
    所以两个模式各自的文案写法互不干扰。
    """

    key: str
    title: str
    left_card: str
    left_tip: str
    right_card: str
    right_tip: str
    left_headers: tuple
    right_headers: tuple
    summary_fn: Callable
    # 需不需要「自动填单清账」那一整套（执行参数行 / 动作按钮 / 执行日志）。
    # 这个模式要不要自动化（起始序号 / 批量档 / 每批间隔确认 / 动作按钮 / 执行日志）。
    # 2026-10-15 曾经关掉（金额配平只做匹配 + 复制）；**2026-10-16 用户要求恢复**，
    # 现在三个配对模式都是 True。设 False 时那些控件一律收起，只留左边两个复制按钮。
    automation: bool = True
    # 左表要不要把一对**拆成多行**（每条 SA 一行，副行的序号列用 ↳ 标出从属）。
    # 金额配平模式设 True（用户 2026-10-16：「左边本金 + 利息 = 右边本利和，为一对；
    # 序号也要对上 —— SA 序号 1 是两条数据、ZR 序号 1 是一条数据，界面要做区分」）。
    split_left: bool = False
    # 右表要不要把一对**拆成多行**（每条 ZR 一行，副行的序号列用 ↳ 标出从属）。
    # 税金模式设 True（用户 2026-10-19：「一对可以是一条 SA 对应多条 ZR，
    # 界面显示左边一条 SA 对应右边一条或者多条 ZR」）。
    split_right: bool = False
    # 本模式是否**不分批**（隐藏起始序号 / 批量档 / 每批间隔确认 / 下一批 / 停止，
    # 点一次「开始自动填单清账」直接跑全部）。金额配平与税金模式都是 True。
    no_batch: bool = False
    # 空状态提示（默认文案是「点左上选择 Excel」；税金模式有两个文件按钮，要换一句）。
    empty_hint: str = ""
    # 本页只显示哪几类对（`balance_engine.KIND_*`）；**空元组 = 全部显示**。
    #
    # 用户 2026-10-16：三类里的「配平」单独放在「仅配平」页 →
    # 「配对结果」页就只留 收款 + 保证金（1256 对），另一页 302 对，两页合计才是全量 1558。
    # 顺带把「看哪几类」从构造参数挪到 spec 上：这一份实现的两个页面除了文案就只有
    # 这一处差异，挂在 spec 上才是**唯一来源**（构造参数与 spec 两套迟早会打架）。
    kinds: tuple = ()
    # 「银行账文本在整张表里重复、本页覆盖不全」的对怎么分（用户 2026-10-16 定的方案）：
    #   "off"   不分（收款 / 资金归集那张单页表用）
    #   "clean" 本页**只要覆盖完整的**（金额配平「配对结果」页）
    #   "dup"   本页**收下那些覆盖不全的**（「仅配平，需核对」页）
    # 口径 = **整张表里该文本的行数 > 本批该文本的行数**（见 balance_engine.split_dup_text）。
    # 为什么搬：网页右侧「文本」是值集合匹配，覆盖不全就会"查出比本批多几行"，
    # 两边全选后表尾金额合计必然对不上 → 自动清账被拦下。搬完主页面条数自洽、可照数核对。
    risky: str = "off"
    # 保证金匹配模式的方向页过滤：0 = 全部、1 = 退保证金（SA-<0 / ZR>0）、
    # 2 = 收保证金（SA>0 / ZR<0）。**只由 PageSpec 声明，过滤在 _make_view 统一做**。
    direction: str = "all"
    # 保证金匹配模式的三页共用筛选栏（默认全部 / 仅一对一 / 多对一·一对多）。
    # 开关放在 gui 顶层（三页共用同一个 QComboBox），筛选值通过 set_pair_filter 下发。
    filterable: bool = False


def _receipt_texts(result):
    """收款模式的三行文案（口径与 receipt_engine 的 stats 一一对应）。"""
    s = result.stats
    head = "收款对账清账　一对一　共 %d 对" % s["pairs"]
    amount = s.get("amount_total") or Decimal("0")
    summary = ("企业账 %d 条（收款 %d · 付款 %d）　·　银行账 %d 条（负数 %d）　·　"
               "配对 %d 对　·　金额合计 ¥%s"
               % (s["sa_total"], s["sa_pos"], s["sa_neg"], s["zr_total"], s["zr_neg"],
                  s["pairs"], f"{amount:,.2f}"))
    if result.unmatched_zr or result.unmatched_sa:
        zr_amt = "、".join(sorted({f"{u.voucher.abs_amount:,.2f}"
                                   for u in result.unmatched_zr})[:6])
        more = "…" if len(result.unmatched_zr) > 6 else ""
        unmatched = ("未匹配：银行账 %d 条（金额 %s%s，多为「双向委贷资金池 / 支撑费代理」"
                     "等非收款业务）　企业账 %d 条"
                     % (len(result.unmatched_zr), zr_amt, more, len(result.unmatched_sa)))
    else:
        unmatched = ""          # 全配上时**不显示这一行**（没有要注意的事就别占地方）
    return head, summary, unmatched


def _receipt_m2o_texts(result):
    """收款多对一模式的三行文案。"""
    s = result.stats
    head = "收款对账清账　多对一　共 %d 对" % s["pairs"]
    amount = s.get("amount_total") or Decimal("0")
    summary = ("企业账 %d 条（收款 %d · 付款 %d）　·　银行账 %d 条（负数 %d）　·　"
               "配对 %d 对（每对 SA 收款对象一致、合计 = 一条 ZR）　·　金额合计 ¥%s"
               % (s["sa_total"], s["sa_pos"], s["sa_neg"], s["zr_total"],
                  s["zr_neg"], s["pairs"], f"{amount:,.2f}"))
    notes = []
    mixed = s.get("mixed_payee_skipped", 0)
    if mixed:
        notes.append("%d 条 ZR 金额能凑上、但 SA 的收款对象不一致 —— 按规则不配，"
                     "已在「未匹配清单」写明是哪几条" % mixed)
    if result.unmatched_zr or result.unmatched_sa:
        zr_amt = "、".join(sorted({f"{u.voucher.abs_amount:,.2f}"
                                   for u in result.unmatched_zr})[:6])
        more = "…" if len(result.unmatched_zr) > 6 else ""
        notes.append("未匹配：银行账 %d 条（金额 %s%s）　企业账 %d 条 —— 本模式只配"
                     "「2~%d 条 SA 合计 = 一条 ZR」；同额一对一请用一对一模式"
                     % (len(result.unmatched_zr), zr_amt, more,
                        len(result.unmatched_sa), s.get("max_sa", 6)))
    many = s.get("multi_solution", 0)
    if many:
        notes.append("%d 对有多组解（金额能凑出不止一种组合）——「序号」列 tooltip 写了原因，"
                     "请人工核对" % many)
    return head, summary, "　·　".join(notes)


def _pooling_texts(result):
    """资金归集模式的三行文案。"""
    s = result.stats
    head = "资金归集对账清账　共 %d 对" % s["pairs"]
    amount = s.get("amount_total") or Decimal("0")
    summary = ("企业账 %d 条　·　银行账 %d 条　·　配对 %d 对"
               "（归集 %d · 下拨 %d）　·　金额合计 ¥%s"
               % (s["sa_total"], s["zr_total"], s["pairs"],
                  s["collect"], s["disburse"], f"{amount:,.2f}"))
    notes = []
    if result.unmatched_zr or result.unmatched_sa:
        notes.append("未匹配：银行账 %d 条　企业账 %d 条 —— 资金归集要求"
                     "「同额、正负相反」，对不上的多半不是资金归集业务"
                     % (len(result.unmatched_zr), len(result.unmatched_sa)))
    outside = s.get("sa_out_scope", 0) + s.get("zr_out_scope", 0)
    if outside:
        notes.append("范围外（文本不含「资金归集 / 归集 / 下拨」）%d 条，本项目不处理"
                     % outside)
    # 一条要注意的都没有 → 整行不显示（别用"未匹配：无"白占一行）
    return head, summary, "　·　".join(notes)


def _balance_only_texts(result):
    """「仅配平，需核对」页的三行文案。

    这一页放两类对（见 `MAIN_KINDS` 的注释）：
    ①「配平」类 —— 跨编号兜底配出来的；②**银行账文本在整张表里重复、本页覆盖不全**的对
    （用户 2026-10-16：这种对会让网页"查出比本批多几行"，单独放一页人工核对）。
    所以**不复用**通用摘要（通用摘要会写「收款 N · 保证金 M · 配平 K」）。
    """
    s = result.stats
    n = len(result.pairs)
    two = s.get("pair_two_sa", 0)
    amount = s.get("amount_total") or Decimal("0")
    rows = s.get("web_rows", n)
    hits = s.get("web_hits", n)
    extra = max(0, hits - rows)
    head = "金额配平快捷模式　·　仅配平，需核对　共 %d 对" % n
    parts = ["配平类 %d 对" % s.get("balance", 0),
             "文本重复 %d 对" % s.get("risky", 0)]
    summary = ("本页 %s　·　金额合计 ¥%s"
               % (" + ".join(parts), f"{amount:,.2f}"))
    if rows:
        if extra:
            summary += ("　·　⚠️ 网页按「文本」搜索预计查出 %d 行（本页 %d 行，多 %d 行）"
                        "—— 多出来的行请按金额合计核对、或取消勾选" % (hits, rows, extra))
        else:
            summary += "　·　网页搜索条数与本页一致（%d 行）" % rows
    if two:
        summary += "　·　其中 %d 对是两条企业账合计" % two
    warn = s.get("warn", 0)
    if warn:
        summary += "　·　%d 对跨编号兜底 / 跨主体（「类型」列标橙，建议核对）" % warn
    moved = s.get("moved_other", 0)
    if moved:      # 另一半在哪要说清，否则用户会以为"对数少了"
        summary += "　·　收款 / 保证金的 %d 对在「配对结果」页" % moved
    return head, summary, ""


def _balance_texts(result):
    """金额配平快捷模式「配对结果」页的三行文案。

    这一页只放 收款 + 保证金，且**已经剔掉"银行账文本覆盖不全"的对**
    （见 `PageSpec.risky` / `BALANCE_SPEC`），所以：
    - 分类只列本页真有的那几类（不写「配平 0」）；
    - 可以明确告诉用户"网页搜出的条数 == 本页对数"，一屏就能照数核对。

    ⚠️ 列位置与 `BALANCE_HEADERS` **必须一致**（`set_result` 是按位置写单元格的：
    序号=0 / 凭证编号=1 / 金额=2 / 模式列=3 / 文本=4 / 状态=最后）。
    """
    s = result.stats
    head = "金额配平快捷模式　共 %d 对" % s["pairs"]
    amount = s.get("amount_total") or Decimal("0")
    parts = ["%s %d" % (label, s.get(key, 0))
             for key, label in (("receipt", "收款"), ("margin", "保证金"),
                                ("balance", "配平"))
             if s.get(key)]
    summary = ("企业账 %d 条　·　银行账 %d 条　·　本页配对 %d 对（%s）　·　"
               "金额合计 ¥%s"
               % (s["sa_amount"], s["zr_amount"], s["pairs"],
                  " · ".join(parts) or "无", f"{amount:,.2f}"))
    notes = []
    rows, hits = s.get("web_rows", 0), s.get("web_hits", 0)
    if rows:
        notes.append("✅ 本页 %d 对：银行账文本在表里都能覆盖全 → 网页按「文本」搜索"
                     "会查出 %d 行，与本页对数一致，可直接照数核对"
                     % (rows, hits))
    moved = s.get("moved_balance", 0)
    risky = s.get("risky", 0)
    if moved or risky:
        bits = []
        if moved:
            bits.append("「配平」类 %d 对" % moved)
        if risky:
            bits.append("银行账文本重复、网页会多命中的 %d 对" % risky)
        notes.append("%s已单独放在「仅配平，需核对」页，本页不显示" % "、".join(bits))
    # ⚠️ 双证对数要**按本页算**（用 pair 上的标记）：`stats["double_cert"]` 是全量口径，
    #    分页后会比本页实际对数多（实测 (8) 全量 141 / 本页只有 139）。
    cert = sum(1 for p in result.pairs if p.by_double_cert)
    if cert:
        notes.append("其中 %d 对按「项目编号 + 结息双证」配上（公诚规则，最可信）" % cert)
    if result.unmatched_zr or result.unmatched_sa:
        notes.append("未匹配：银行账 %d 条　企业账 %d 条 —— 这些怎么组合金额都配不平"
                     % (len(result.unmatched_zr), len(result.unmatched_sa)))
    warn = s.get("warn", 0)
    if warn:
        notes.append("%d 对需要留意（「类型」列标橙：两条企业账跨主体组合）" % warn)
    return head, summary, "　·　".join(notes)


def _tax_texts(result):
    """税金模式三行文案：按「凭证 → 税单 → ZR」三层说清匹配规模。"""
    s = result.stats
    head = "税金对账清账　共 %d 对" % s["pairs"]
    amount = s.get("amount_total") or Decimal("0")
    summary = ("税金明细账 %d 行（透视 %d 个凭证）　·　司库 SA %d 条 / ZR %d 条　·　"
               "本页 %d 对：%d 张税单 → %d 条 ZR　·　金额合计 ¥%s"
               % (s["tax_rows"], s["tax_groups"], s["sa_rows"], s["zr_rows"],
                  s["pairs"], s["tickets"], s["zr_pairs"], f"{amount:,.2f}"))
    notes = []
    no_group = s.get("unmatched_sa_no_group", 0)
    amount_bad = s.get("unmatched_sa_amount", 0)
    ticket_bad = s.get("unmatched_sa_ticket", 0)
    zr_amount_bad = s.get("unmatched_sa_zr_amount", 0)
    if no_group or amount_bad or ticket_bad or zr_amount_bad:
        bits = []
        if no_group:
            bits.append("税金明细账没有这个凭证号 %d 条" % no_group)
        if amount_bad:
            bits.append("SA 金额与税金合计不等 %d 条" % amount_bad)
        if ticket_bad:
            bits.append("税单号找不到 ZR %d 条" % ticket_bad)
        if zr_amount_bad:
            bits.append("税单金额与 ZR 不等 %d 条" % zr_amount_bad)
        notes.append("未匹配 SA %d 条：%s" % (len(result.unmatched_sa), "；".join(bits)))
    zr_tax = s.get("unmatched_zr_tax", 0)
    zr_other = s.get("unmatched_zr_other", 0)
    if zr_tax or zr_other:
        notes.append("未匹配 ZR %d 条（税单号没有对应 SA %d 条 · 非税/无税单号 %d 条）"
                     % (len(result.unmatched_zr), zr_tax, zr_other))
    if not notes:
        notes.append("全部 SA 都已匹配，且每条 SA 的税单净额与 ZR 合计一致")
    return head, summary, "　·　".join(notes)


SA_HEADERS = ("序号", "凭证编号", "金额", "收款对象", "文本", "状态")
ZR_HEADERS = ("序号", "凭证编号", "金额", "文本", "状态")
# 资金归集：两侧文本固定（「中信银行资金归集」/ 长串归集文本），所以第 4 列放「方向」
POOL_HEADERS = ("序号", "凭证编号", "金额", "方向", "文本", "状态")
# 金额配平：第 4 列放「类型」（这对是「收款 / 保证金 / 配平」哪种规则配出来的）
BALANCE_HEADERS = ("序号", "凭证编号", "金额", "类型", "文本", "状态")
# 税金：第 4 列放「税单数」（这一条 SA 对应右边几张税单 / 几条 ZR）
TAX_HEADERS = ("序号", "凭证编号", "金额", "税单数", "文本", "状态")

# 「配对结果」页认的那两类（= 网页能直接照数核对的那批）。另一页「仅配平，需核对」放：
# ①「配平」类（跨编号兜底配出来的）②银行账文本在整张表里重复、本页覆盖不全的对。
MAIN_KINDS = (KIND_RECEIPT, KIND_MARGIN)

# 保证金匹配模式三页共用的文案（按方向拆页、按形状筛选，摘要只统计本页当前所见）
def _margin_texts(result):
    s = result.stats
    head = "保证金匹配模式　·　%s　共 %d 对" % (s.get("margin_page_title", "全部配对结果"),
                                          s["pairs"])
    amount = s.get("amount_total") or Decimal("0")
    filter_label = {"all": "全部", "one": "仅一对一",
                    "multi": "多对一 / 一对多"}.get(s.get("margin_filter", "all"), "全部")
    summary = ("企业账 %d 条　·　银行账 %d 条　·　本页配对 %d 对（筛选：%s）　·　"
               "金额合计 ¥%s"
               % (s["sa_amount"], s["zr_amount"], s["pairs"],
                  filter_label, f"{amount:,.2f}"))
    notes = []
    if s.get("margin_total_pairs", s["pairs"]) != s["pairs"]:
        notes.append("共 %d 对保证金配对，当前筛选显示 %d 对"
                     % (s.get("margin_total_pairs", s["pairs"]), s["pairs"]))
    if result.unmatched_sa or result.unmatched_zr:
        notes.append("未匹配：银行账 %d 条 · 企业账 %d 条（含重复键/含分号文本剔除与金额配不平的）"
                     % (len(result.unmatched_zr), len(result.unmatched_sa)))
    return head, summary, "　·　".join(notes)


MARGIN_SPECS = (
    PageSpec(
        key="margin_all",
        title="保证金匹配模式　全部配对结果",
        left_card="企业账 SA —— 要填进网页左侧「凭证编号」",
        left_tip="退保证金（SA-）+ 收保证金（SA+）",
        right_card="银行账 ZR —— 要填进网页右侧「文本」",
        right_tip="与左侧金额相反、绝对值相等",
        left_headers=BALANCE_HEADERS,
        right_headers=ZR_HEADERS,
        summary_fn=_margin_texts,
        split_left=True,
        no_batch=True,
        direction="all",
        filterable=True,
    ),
    PageSpec(
        key="margin_return",
        title="保证金匹配模式　退保证金（SA- ↔ ZR+）",
        left_card="企业账 SA —— 要填进网页左侧「凭证编号」",
        left_tip="SA 负数（退保证金）",
        right_card="银行账 ZR —— 要填进网页右侧「文本」",
        right_tip="ZR 正数",
        left_headers=BALANCE_HEADERS,
        right_headers=ZR_HEADERS,
        summary_fn=_margin_texts,
        split_left=True,
        no_batch=True,
        direction="return",
        filterable=True,
    ),
    PageSpec(
        key="margin_collect",
        title="保证金匹配模式　收保证金（SA+ ↔ ZR-）",
        left_card="企业账 SA —— 要填进网页左侧「凭证编号」",
        left_tip="SA 正数（收保证金）",
        right_card="银行账 ZR —— 要填进网页右侧「文本」",
        right_tip="ZR 负数",
        left_headers=BALANCE_HEADERS,
        right_headers=ZR_HEADERS,
        summary_fn=_margin_texts,
        split_left=True,
        no_batch=True,
        direction="collect",
        filterable=True,
    ),
)

RECEIPT_SPEC = PageSpec(
    key="receipt",
    title="收款对账清账　一对一",
    left_card="企业账 SA —— 要填进网页左侧「凭证编号」",
    left_tip="收款（正额）",
    right_card="银行账 ZR —— 要填进网页右侧「文本」",
    right_tip="同额负额",
    left_headers=SA_HEADERS,
    right_headers=ZR_HEADERS,
    summary_fn=_receipt_texts,
)

RECEIPT_M2O_SPEC = PageSpec(
    key="receipt_m2o",
    title="收款对账清账　多对一",
    left_card="企业账 SA —— 要填进网页左侧「凭证编号」",
    left_tip="收款（正额），一对可能含多条 SA",
    right_card="银行账 ZR —— 要填进网页右侧「文本」",
    right_tip="一条 ZR 对上多条 SA 的合计",
    left_headers=SA_HEADERS,
    right_headers=ZR_HEADERS,
    summary_fn=_receipt_m2o_texts,
    # 一对可能占左表多行（几条 SA 合计 = 一条 ZR），与金额配平同一种拆行方式；
    # 右表那一条 ZR 占首行，其余行留空占位 —— 两表逐行同高、滚动才不错位。
    split_left=True,
    # 分批控件保留（与收款一对一一致）；`batch_expect` 按「每对全部 SA」求和。
    no_batch=False,
)

POOLING_SPEC = PageSpec(
    key="pooling",
    title="资金归集对账清账",
    left_card="企业账 SA —— 要填进网页左侧「凭证编号」",
    left_tip="归集为负 · 下拨为正",
    right_card="银行账 ZR —— 要填进网页右侧「文本」",
    right_tip="同额反向（归集 / 下拨）",
    left_headers=POOL_HEADERS,
    right_headers=ZR_HEADERS,
    summary_fn=_pooling_texts,
)

BALANCE_SPEC = PageSpec(
    key="balance",
    title="金额配平快捷模式",
    left_card="企业账 SA —— 要填进网页左侧「凭证编号」",
    left_tip="一对可能含本金 + 利息两条",
    right_card="银行账 ZR —— 要填进网页右侧「文本」",
    right_tip="与左侧金额相反、绝对值相等",
    left_headers=BALANCE_HEADERS,
    right_headers=ZR_HEADERS,
    summary_fn=_balance_texts,
    # 2026-10-16 恢复自动化：金额配平也能自动填单清账（用户要求恢复这个按钮与功能）。
    # 网页流程与另两个模式完全一样（左「凭证编号」= SA 凭证号、右「文本」= ZR 文本）——
    # 唯一差别是"两条 SA 的对"要把两条凭证号都填上、金额期望值按 `batch_expect` 算。
    automation=True,
    split_left=True,           # 一对占两行（本金 / 利息各一行），与右侧一行对齐
    # 🔴 用户 2026-10-16：「配平」类型已经单独放到「仅配平」页 → 本页只留 收款 + 保证金；
    #    同时把"银行账文本在整张表里重复、本页覆盖不全"的对也剔出去（`risky="clean"`）
    #    —— 这样本页的文本覆盖一定完整，网页搜出的条数 == 本页对数，能直接照数核对。
    kinds=MAIN_KINDS,
    risky="clean",
)

TAX_SPEC = PageSpec(
    key="tax",
    title="税金对账清账",
    left_card="企业账 SA —— 要填进网页左侧「凭证编号」",
    left_tip="一条 SA 对应右侧多张税单",
    right_card="银行账 ZR —— 要填进网页右侧「文本」",
    right_tip="按税单号匹配，一行一张",
    left_headers=TAX_HEADERS,
    right_headers=ZR_HEADERS,
    summary_fn=_tax_texts,
    automation=True,
    split_right=True,          # 一对多：左一条 SA，右侧一条或多条 ZR
    no_batch=True,             # 用户 2026-10-19：税金模式直接全部，不分批
    empty_hint="尚未选择文件 —— 点上方「上传税金明细账」和「上传司库待清账」两个按钮",
)

# 金额配平模式的第二页：「仅配平，需核对」（按钮在「配对结果」右边）。
# 收两类：① kind == 配平（跨编号兜底配出来的）② 银行账文本覆盖不全、网页会多命中的对。
# 与 BALANCE_SPEC 的差别只有「看哪几类 + 怎么分 risky + 文案」，挂在 spec 上是唯一来源。
BALANCE_ONLY_SPEC = replace(
    BALANCE_SPEC,
    key="balance_only",
    title="金额配平快捷模式 · 仅配平，需核对",
    summary_fn=_balance_only_texts,
    kinds=(KIND_BALANCE,),
    risky="dup",
)


class PairPage(QWidget):
    """配对模式的整页：左右对照 + 批量执行。两个模式共用这一份实现。"""

    run_requested = Signal(int, int, bool)   # (批量档位, 起始序号, 是否每批间隔确认)
    cancel_requested = Signal()
    next_requested = Signal()            # 手动档：用户点了「开始下一批」
    cleared_changed = Signal()           # 已清账集合变化（顶栏统计要跟着刷新）
    # 手动兜底：把本批内容复制出去，自己粘进网页（2026-10-14 用户要求，
    # 与公诚模式那两个复制按钮对齐）
    copy_sa = Signal(str)
    copy_zr = Signal(str)
    # 点击反馈：页面要往顶栏浮标上说一句话（批量档位 / 每批间隔确认 / 停止 / 下一批…）
    hint = Signal(str)

    def __init__(self, spec: PageSpec, parent=None):
        super().__init__(parent)
        self.spec = spec
        self.pair_filter = "all"        # all / one / multi（三页共用，由 gui 下发）
        self._st_left = spec.left_headers.index("状态")
        self._st_right = spec.right_headers.index("状态")
        # 「手动档」是否正在等用户点「开始下一批」（只有后台线程会等，见 set_waiting）
        self._waiting = False
        # 是否正在跑批（决定执行参数控件能不能点）
        self._running = False
        # 左表是否拆行（见 PageSpec.split_left）；行高用于滚动同步换算行号
        self._split_left = bool(getattr(spec, "split_left", False))
        self._split_right = bool(getattr(spec, "split_right", False))
        # 本页只显示哪几类对（`None` = 全都显示，见 PageSpec.kinds）。金额配平模式的
        # 「配对结果」页 = 收款 + 保证金、「仅配平，需核对」页 = 配平 + 文本覆盖不全的对；
        # 过滤出的"视图结果"放在 `_view`（见 _make_view）。
        self._kinds = tuple(getattr(spec, "kinds", ()) or ()) or None
        self._is_balance = bool(self.spec.key.startswith("balance"))
        # 金额配平与税金模式都不分批（用户 2026-10-16 / 2026-10-19）
        self._no_batch = (self._is_balance
                          or bool(getattr(spec, "no_batch", False)))
        self._view = None
        self.ROW_H = 28
        self._left_pair_at = []        # 左表行号 -> 对序号
        self._right_pair_at = []       # 右表行号 -> 对序号
        self._left_first_row_of = {}   # 对序号 -> 左表首行
        self._left_rows_of = {}        # 对序号 -> 左表全部行（mark_cleared 用）
        self._right_row_of = {}        # 对序号 -> 右表首行
        self._right_rows_of = {}       # 对序号 -> 右表全部行（一对多 ZR 用）
        self._summary_rows = {}        # 对序号 -> 该对的小计行（税金/一对多才有）
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # ---------------- 顶部摘要 ----------------
        self.lbl_head = QLabel(spec.title)
        self.lbl_head.setProperty("role", "cardTitle")
        root.addWidget(self.lbl_head)

        self.lbl_summary = QLabel("")
        self.lbl_summary.setProperty("role", "summary")
        # ⚠️ 要能折行：摘要是有可能很长的（金额配平页要写清「收款 / 保证金 / 配平」
        # 各多少对、另一半挪去了哪一页），不折行就会被窗口右缘**直接切掉**
        # （1240 宽就已经切了实测；最小窗口 1080 更严重）—— 切掉的是"要去哪找另一半"。
        self.lbl_summary.setWordWrap(True)
        root.addWidget(self.lbl_summary)

        # ---------------- 左右对照 ----------------
        center = QHBoxLayout()
        center.setSpacing(10)
        self.left = _SideCard(spec.left_card, list(spec.left_headers), spec.left_tip)
        self.right = _SideCard(spec.right_card, list(spec.right_headers), spec.right_tip)
        center.addWidget(self.left, 1)
        center.addWidget(self.right, 1)
        root.addLayout(center, 1)

        # 滚动同步（行数相同，错位会读错行）
        self._syncing = False
        for a, b in ((self.left.table, self.right.table),
                     (self.right.table, self.left.table)):
            a.verticalScrollBar().valueChanged.connect(
                lambda v, _a=a, _b=b: self._sync_scroll(_a, _b, v))

        # ---------------- 未匹配提示 ----------------
        self.lbl_unmatched = QLabel("")
        self.lbl_unmatched.setWordWrap(True)
        self.lbl_unmatched.setProperty("role", "noteStrip")
        root.addWidget(self.lbl_unmatched)

        # ---------------- 底部工具条（分两行：窄窗口也不至于把按钮挤没） ----------------
        # 第 1 行：执行参数（起始序号 / 批量档位 / 批间确认）
        # ⚠️ 金额配平快捷模式**不分批**（用户 2026-10-16：直接全部），所以这些控件
        # 在该模式下会隐藏，但逻辑仍走同一套 —— 只是批量档被强制成「全部一次」、
        # 每批间隔确认被强制成 False。
        params = QHBoxLayout()
        params.setSpacing(8)

        self._lbl_start = QLabel("从第")
        self._lbl_start.setProperty("role", "muted")
        params.addWidget(self._lbl_start)
        self.spin_start = QSpinBox()
        self.spin_start.setRange(1, 1)
        self.spin_start.setFixedWidth(66)
        self.spin_start.setToolTip(
            "从第几对开始跑（就是本页「序号」列那个号）。\n"
            "⚠️ 已经清掉的对不要再跑：它们已经不在网页的「待清账」列表里，\n"
            "  再跑会查不到 —— 表尾金额对不上时程序会当场中止、不点清账。")
        self.spin_start.valueChanged.connect(self._on_start_changed)
        params.addWidget(self.spin_start)
        self._lbl_start2 = QLabel("对开始")
        self._lbl_start2.setProperty("role", "muted")
        params.addWidget(self._lbl_start2)

        params.addSpacing(12)
        self._lbl_batch = QLabel("批量：")
        self._lbl_batch.setProperty("role", "muted")
        params.addWidget(self._lbl_batch)

        self.batch_group = QButtonGroup(self)
        self.batch_group.setExclusive(True)
        for i, (text, size) in enumerate(BATCH_CHOICES):
            btn = QPushButton(text)
            btn.setObjectName("segTab")
            btn.setCheckable(True)
            btn.setChecked(size == 10)
            btn.setToolTip(
                "一次往网页填 %s，然后：点查询 → 两边点表格「全选」→ "
                "表尾金额对账（企业账 ↔ 银行账 正负匹配、对应本批、配平）→ 点「清账」"
                % ("全部" if size == 0 else "%d 对" % size))
            self.batch_group.addButton(btn, size)
            params.addWidget(btn)
        self.batch_group.idClicked.connect(self._on_batch_changed)

        params.addSpacing(12)
        self.chk_step = QCheckBox("每批间隔确认")
        self.chk_step.setObjectName("stepCheck")   # 供样式表定位（禁用时要跟着变灰）
        self.chk_step.setToolTip(
            "勾上（默认）：一批做完就停下来，你到网页上核对「查出的行 / 勾选情况 / "
            "表尾计算结果」，确认了再点「开始下一批」；中途想收工就点「停止」。\n"
            "取消勾选：全程自动，一批成功就接着做下一批（任何一批没走通仍然会停）。")
        self.chk_step.setChecked(True)
        self.chk_step.toggled.connect(self._on_step_toggled)
        params.addWidget(self.chk_step)
        params.addStretch(1)
        root.addLayout(params)

        # 第 2 行：**左边**两个复制按钮（手工兜底）、**右边**执行按钮
        # （用户 2026-10-16 定的排布：复制在左、开始自动填单清账在右）
        bar = QHBoxLayout()
        bar.setSpacing(8)

        # 手工兜底的两个复制按钮：不想用自动填单时，复制出去自己粘。
        # ⚠️ 取值与自动填单**同源**（见 _copy_pairs / pair_payload），别在这里另写一套。
        self.btn_copy_sa = QPushButton("复制 SA 凭证号")
        self.btn_copy_sa.setToolTip(
            "复制本次要处理的全部企业账凭证编号（一条一行），\n"
            "可直接粘到网页左侧「凭证编号」框里。")
        self.btn_copy_sa.clicked.connect(self._on_copy_sa)
        bar.addWidget(self.btn_copy_sa)

        self.btn_copy_zr = QPushButton("复制 ZR 文本")
        self.btn_copy_zr.setToolTip(
            "复制本次要处理的全部银行账文本（一条一行），\n"
            "可直接粘到网页右侧「文本」框里。")
        self.btn_copy_zr.clicked.connect(self._on_copy_zr)
        bar.addWidget(self.btn_copy_zr)

        bar.addSpacing(10)
        self.lbl_progress = QLabel("")
        self.lbl_progress.setProperty("role", "hint")
        bar.addWidget(self.lbl_progress)
        bar.addStretch(1)

        self.btn_next = QPushButton("开始下一批")
        self.btn_next.setObjectName("segTab")
        self.btn_next.setMinimumWidth(150)
        self.btn_next.setEnabled(False)
        self.btn_next.setToolTip("勾了「每批间隔确认」时，一批做完、程序停下来等你的时候可用")
        self.btn_next.clicked.connect(self._on_next_clicked)
        bar.addWidget(self.btn_next)

        self.btn_cancel = QPushButton("停止")
        self.btn_cancel.setObjectName("segTab")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel_requested.emit)
        bar.addWidget(self.btn_cancel)

        self.btn_run = QPushButton("开始自动填单清账")
        self.btn_run.setObjectName("goButton")
        self.btn_run.setMinimumWidth(180)
        self.btn_run.setEnabled(False)
        self.btn_run.clicked.connect(self._on_run_clicked)
        bar.addWidget(self.btn_run)
        root.addLayout(bar)
        self._sync_run_text()

        # ---------------- 执行日志 ----------------
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(76)
        self.log.setPlaceholderText("执行日志：每批一行（批号 / 条数 / 结果）")
        root.addWidget(self.log)

        # ---------------- 不做自动化的模式：把执行那一套收起来 ----------------
        # 现在三个配对模式都开着自动化（`automation=True`），这段是**保留的开关**：
        # 将来要加"只匹配不自动化"的模式，把 spec 里的 automation 设回 False 即可。
        # ⚠️ 用**隐藏**而不是"不创建"：`_apply_enabled()` / `_refresh_progress()` /
        # `set_waiting()` / `set_running()` 都会直接访问这些控件，删掉就得在七八处判空，
        # 漏一处就是 AttributeError。隐藏只影响外观，逻辑一个字不用改。
        if not self.spec.automation:
            for widget in (self._lbl_start, self.spin_start, self._lbl_start2, self._lbl_batch,
                           self.chk_step, self.lbl_progress,
                           self.btn_next, self.btn_cancel, self.btn_run, self.log):
                widget.setVisible(False)
            for btn in self.batch_group.buttons():
                btn.setVisible(False)

        if self._no_batch:
            self._hide_batch_controls()

    # ------------------------------------------------------------------ 滚动
    def _sync_scroll(self, src, dst, value):
        """两表滚动同步：**逐行像素同步**（滚哪边另一边立刻跟到同一位置）。

        用户 2026-10-16：「鼠标在屏幕下滑时，左右应该一起下滑……配对的显示左右不要错位」。

        为什么可以这么简单：**两张表行数一定相同** —— 拆行模式里右表按左表的行结构
        占位（`_fill_split`：一对占几行就占几行，副行留空），一对一行时更是天然相同。
        所以滚动条范围一致，`value` 直接对应即可，**不需要任何"按对映射"**，
        也就没有映射误差、没有抖动（原来按"对"换算 + 防抖，滚到某些位置会差半行）。

        ⚠️ 两个必须守住的点：
        1. 滚动条按像素（`_configure` 里的 `ScrollPerPixel`）—— 默认 `ScrollPerItem`
           下值是**行号**，两边语义不同，同步必然错；
        2. 源表到底 → 目标也到底：两侧 viewport 高度可能差几个像素（横向滚动条占位），
           靠这一条兜底，避免"我到底了、另一边还差一截"。
        """
        if self._syncing:
            return
        self._syncing = True
        try:
            bar = dst.verticalScrollBar()
            src_bar = src.verticalScrollBar()
            if src_bar.maximum() > 0 and value >= src_bar.maximum():
                target = bar.maximum()
            else:
                target = value
            if bar.value() != target:
                bar.setValue(target)
        finally:
            self._syncing = False

    @staticmethod
    def _pair_at(rows, row):
        """行号 → 对序号（越界就取最后一行，滚到底时不至于跳空）。"""
        if not rows:
            return None
        return rows[min(max(0, row), len(rows) - 1)]

    # ------------------------------------------------------------------ 批量档
    def batch_size(self) -> int:
        return self.batch_group.checkedId()

    def start_index(self) -> int:
        """起始序号（1 基）。已经清掉的对从它往后跳过。"""
        return int(self.spin_start.value())

    def step_mode(self) -> bool:
        """「每批间隔确认」：一批做完停下来等用户点「开始下一批」（不勾就是全程自动）。"""
        return bool(self.chk_step.isChecked())

    def _on_batch_changed(self, size):
        # 点击反馈：这一档决定"一次往网页填几对"，改完立刻说出来（用户 2026-10-16 要求
        # 每个按钮点了都要看得出效果），同时刷新进度行里的批数。
        self.hint.emit("批量已改成：%s" % ("全部一次" if not size else "一次 %d 对" % size))
        self._refresh_progress()

    def _on_start_changed(self, value):
        self._refresh_progress()

    def _on_step_toggled(self, checked):
        self.hint.emit("已开启「每批间隔确认」：每批做完会停下等你点「开始下一批」"
                       if checked else
                       "已取消「每批间隔确认」：批与批之间不停，一批成功就继续下一批")
        self._sync_run_text()

    def _sync_run_text(self, *_):
        if self._no_batch:
            self.btn_run.setText("开始自动填单清账")
            self.btn_run.setToolTip(
                "对本页**全部对**一次执行：清空左侧「凭证编号」/ 右侧「文本」→ 批量粘贴\n"
                "→ 点查询 → 两边点表格「全选」→ 表尾金额对账（企业账 ↔ 银行账 正负匹配、\n"
                "对应本批、配平）→ 点「清账」。\n"
                "⚠️「清账」是不可逆的资金操作：只要表尾那两组数与本批对不上，就绝不点它。")
            self._refresh_progress()
            return
        step = ("每批做完会停下等你点「开始下一批」。" if self.step_mode()
                else "批与批之间**不停**，一批成功就接着做下一批（失败仍会停）。")
        self.btn_run.setText("开始自动填单清账")
        self.btn_run.setToolTip(
            "对每一批执行：清空左侧「凭证编号」/ 右侧「文本」→ 批量粘贴 → 点查询 →\n"
            "两边点表格「全选」→ 表尾金额对账（企业账 ↔ 银行账 正负匹配、对应本批、\n"
            "配平）→ 点「清账」。\n"
            + step +
            "\n⚠️「清账」是不可逆的资金操作：只要表尾那两组数与本批对不上，就绝不点它。")
        self._refresh_progress()      # 批间档要体现在进度文案里

    # ------------------------------------------------------------------ 批间
    def set_waiting(self, waiting, prev_no=0, total=0):
        """一批做完、程序停下来等用户点「开始下一批」时点亮那个按钮。

        只有**后台线程真的在等**（`run_receipt_batches` 的 gate）时才调它 ——
        按钮亮着但没人等，等于骗用户。
        """
        self._waiting = bool(waiting)
        self.btn_next.setEnabled(self._waiting)
        if self._waiting:
            self.btn_next.setText("开始下一批（已完成 %d/%d 批）" % (prev_no, total))
            self.lbl_progress.setText(
                "第 %d/%d 批已完成 —— 到网页确认无误后点「开始下一批」（或点「停止」收工）"
                % (prev_no, total))
        else:
            self.btn_next.setText("开始下一批")
            self._refresh_progress()

    def _on_next_clicked(self):
        if not self._waiting:
            return
        self.set_waiting(False)
        self.next_requested.emit()

    # ------------------------------------------------------------------ 数据
    def cleared_set(self):
        """已清账的 pair.index 集合（**唯一数据源**：主窗口的统计也读这里）。"""
        return set(getattr(self, "_cleared", ()))

    def _make_view(self, result):
        """按 `spec.kinds` + `spec.risky` 过滤出一份「视图结果」（没设 kinds 就原样返回）。

        为什么造副本而不是到处加 if：摘要、复制条数、进度行、左右两表全都读
        `self._view` —— 于是「配对结果」页与「仅配平，需核对」页上的数字
        天然只统计它自己那批（用户 2026-10-16）。序号仍用 `pair.index`（**不重排**），
        这样两页的序号能互相对上。

        `risky` 的两段划分（用户 2026-10-16 定的方案）：
        - 先把「配对结果页该有的那批」（`MAIN_KINDS` = 收款 + 保证金）按
          **整张表份数 > 本批份数** 分成 clean / dup（口径见 `balance_engine.split_dup_text`）；
        - `risky="clean"` 的页面只要 clean 的，`risky="dup"` 的页面把 dup 收进来
          （连同它自己 `kinds` 那一类）。两边**不重不漏**，合起来仍是全量。

        ⚠️ `unmatched_*` **保留原样、不过滤**：未匹配本来就不属于任何一类，两页都该看得见
        （「仅配平，需核对」页由它自己的文案返回空串把那一行收起来）。
        """
        if result is None:
            return result
        if not self._kinds:
            pairs = list(result.pairs)
        else:
            risky_idx = set()
            if self.spec.risky != "off":
                base = [p for p in result.pairs if p.kind in MAIN_KINDS]
                risky_idx = {p.index for p in split_dup_text(base)[1]}

            if self.spec.risky == "clean":
                pairs = [p for p in result.pairs
                         if p.kind in self._kinds and p.index not in risky_idx]
            elif self.spec.risky == "dup":
                pairs = [p for p in result.pairs
                         if p.kind in self._kinds or p.index in risky_idx]
            else:
                pairs = [p for p in result.pairs if p.kind in self._kinds]

        # 保证金匹配模式：方向页 + 形状筛选（三页共用 pair_filter）
        if self.spec.filterable or self.spec.direction != "all":
            pairs = [p for p in pairs if self._direction_ok(p)]
            pairs = [p for p in pairs if self._shape_ok(p)]

        batch = collections.Counter(p.zr_text for p in pairs)
        risky_idx = set()
        if self.spec.risky != "off":
            base = [p for p in result.pairs if p.kind in MAIN_KINDS]
            risky_idx = {p.index for p in split_dup_text(base)[1]}
        pairs = [self._dup_note(p, batch[p.zr_text]) if p.index in risky_idx else p
                 for p in pairs]

        stats = dict(result.stats)
        stats["margin_total_pairs"] = len(result.pairs)
        stats["margin_page_title"] = {
            "all": "全部配对结果", "return": "退保证金（SA- ↔ ZR+）",
            "collect": "收保证金（SA+ ↔ ZR-）",
        }.get(self.spec.direction, "全部配对结果")
        stats["margin_filter"] = self.pair_filter
        old = {k: stats.get(k, 0) for k in ("receipt", "margin", "balance")}
        stats["pairs"] = len(pairs)
        stats["amount_total"] = sum((p.amount or Decimal("0") for p in pairs),
                                    Decimal("0"))
        for key, label in (("receipt", "收款"), ("margin", "保证金"),
                           ("balance", "配平")):
            stats[key] = sum(1 for p in pairs if getattr(p, "kind", None) == label)
        # 被过滤掉的各类各有多少 —— 两页的摘要靠它说清"另一半在哪、有几对"
        # （没有这两行，用户会以为对数少了）。
        stats["moved_balance"] = old["balance"] - stats["balance"]
        stats["moved_other"] = (old["receipt"] + old["margin"]
                                - stats["receipt"] - stats["margin"])
        stats["pair_two_sa"] = sum(1 for p in pairs
                                   if len(getattr(p, "sa_vouchers", ())) > 1)
        stats["warn"] = sum(1 for p in pairs if getattr(p, "warn", False))
        stats["zr_text_multi"] = sum(1 for p in pairs
                                     if getattr(p, "zr_text_n", 1) > 1)
        stats["risky"] = sum(1 for p in pairs if p.index in risky_idx)
        # 「网页按『文本』筛选会查出几行」—— 本页口径：每个不同文本各贡献"它在整张表里的份数"
        # （网页是值集合匹配，同一个文本查几次都只会把这些行查出来）。
        n_of = {p.zr_text: getattr(p, "zr_text_n", 1) for p in pairs}
        stats["web_rows"] = sum(len(p.zr_lines()) for p in pairs)
        stats["web_hits"] = sum(n_of.values())
        stats["web_extra"] = max(0, stats["web_hits"] - stats["web_rows"])
        return replace(result, pairs=pairs, stats=stats)

    def _direction_ok(self, pair):
        """保证金匹配模式的方向页判定：退保证金 SA-<0 / ZR>0；收保证金 SA>0 / ZR<0。"""
        d = self.spec.direction
        if d == "return":
            return pair.sa.amount < 0 and pair.zr.amount > 0
        if d == "collect":
            return pair.sa.amount > 0 and pair.zr.amount < 0
        return True

    def _shape_ok(self, pair):
        """保证金匹配模式的形状筛选：一对一 = 1 SA ↔ 1 ZR；多对一/一对多 = 任一侧 >1。"""
        n_sa = len(pair.sa_vouchers)
        n_zr = len(pair.zr_lines())
        many = n_sa > 1 or n_zr > 1
        if self.pair_filter == "one":
            return not many
        if self.pair_filter == "multi":
            return many
        return True

    def set_pair_filter(self, value):
        """三页共用筛选值变化时重算当前视图（不重读文件）。

        ⚠️ 必须用原始 `self.result` 重算，不能用已过滤的 `self._view` ——
        否则从「全部」切到「仅一对一」再切回「全部」会不断收窄成 0 对。
        """
        self.pair_filter = value
        result = getattr(self, "result", None)
        if result is not None:
            self.set_result(result, getattr(self, "_cleared", set()))

    @staticmethod
    def _dup_note(pair, batch_n):
        """给"需核对"的对挂说明并标橙 —— **按本页口径**写多命中几行。

        ⚠️ 这句话以前是引擎按"全量 pairs"写的，分页后就不准了（(7) 里引擎只标了 2 对，
        而主页面实际会多命中 39 行）：本批是哪些对只有页面知道，所以放在这里算。
        """
        n = getattr(pair, "zr_text_n", 1)
        tip = ("银行账文本在整张表里出现 %d 次、本页只占 %d 次 —— 网页按「文本」筛选"
               "会把 %d 行都查出来（多 %d 行），请以表尾金额合计为准"
               % (n, batch_n, n, max(0, n - batch_n)))
        return replace(pair, note=(pair.note + "；" if pair.note else "") + tip,
                       warn=True)

    def _pairs(self):
        """本页要显示 / 复制的那些对（已按 `_kinds` 过滤）。"""
        view = getattr(self, "_view", None)
        if view is None:
            view = getattr(self, "result", None)
        return list(view.pairs) if view else []

    def set_result(self, result, cleared=None):
        self.result = result
        self._view = self._make_view(result)
        cleared = cleared or set()
        pairs = self._pairs()
        self._cleared = set(cleared)

        # 起始序号的范围跟着数据走（序号就是 pair.index，1..N）
        self.spin_start.setRange(1, max(1, len(pairs)))
        self.spin_start.setValue(1)

        self.left.table.setUpdatesEnabled(False)
        self.right.table.setUpdatesEnabled(False)
        try:
            if self._split_right:
                self._fill_split_right(pairs)
            elif self._split_left:
                self._fill_split(pairs)
            else:
                self._fill_flat(pairs)
        finally:
            self.left.table.setUpdatesEnabled(True)
            self.right.table.setUpdatesEnabled(True)

        # 载入新结果后两张表都回到顶部（否则会沿用上一次的滚动位置，停在半截数据上）
        self._syncing = True
        try:
            self.left.table.verticalScrollBar().setValue(0)
            self.right.table.verticalScrollBar().setValue(0)
        finally:
            self._syncing = False

        self._refresh_summary(self._view)
        self._apply_enabled()

    def _fill_flat(self, pairs):
        """一对一行（收款 / 资金归集模式）。"""
        lt, rt = self.left.table, self.right.table
        lt.setRowCount(len(pairs))
        rt.setRowCount(len(pairs))
        self._left_pair_at = [p.index for p in pairs]
        self._right_pair_at = [p.index for p in pairs]
        self._left_first_row_of = {p.index: i for i, p in enumerate(pairs)}
        self._left_rows_of = {p.index: [i] for i, p in enumerate(pairs)}
        self._right_row_of = {p.index: i for i, p in enumerate(pairs)}
        self._right_rows_of = {p.index: [i] for i, p in enumerate(pairs)}
        for i, p in enumerate(pairs):
            done = p.index in self._cleared
            v_no, v_amount, extra, v_text = self._left_cells(p)
            lt.setItem(i, 0, _text(str(p.index), tip=False))
            lt.setItem(i, 1, _text(v_no))
            lt.setItem(i, 2, _money(v_amount))
            lt.setItem(i, 3, _text(extra))
            lt.setItem(i, 4, _text(v_text))
            lt.setItem(i, self._st_left, self._status_item(done, p.note))
            lt.item(i, 0).setTextAlignment(Qt.AlignCenter)
            lt.item(i, self._st_left).setTextAlignment(Qt.AlignCenter)
            # 标橙 = 「需要你注意」：优先看 pair 自己的 warn 标记（保证金里
            # 「本金 + 利息」两条是常态，一律标橙等于没提示）；老 pair 没有该字段，
            # 退回「有 note 就标」。
            warn = getattr(p, "warn", None)
            if bool(p.note) if warn is None else bool(warn):
                lt.item(i, 3).setForeground(_WARN)
            if p.note:
                lt.item(i, 0).setToolTip(p.note)

            z_no, z_amount, z_text = self._right_cells(p)
            rt.setItem(i, 0, _text(str(p.index), tip=False))
            rt.setItem(i, 1, _text(z_no))
            rt.setItem(i, 2, _money(z_amount))
            rt.setItem(i, 3, _text(z_text))
            rt.setItem(i, self._st_right, self._status_item(done, p.note))
            rt.item(i, 0).setTextAlignment(Qt.AlignCenter)
            rt.item(i, self._st_right).setTextAlignment(Qt.AlignCenter)
            # 同一对左右同色（相邻对交替）—— 一眼看出"左边这几行 ↔ 右边这一行"
            bg = _PAIR_BG[i % len(_PAIR_BG)]
            _paint_row(lt, i, bg)
            _paint_row(rt, i, bg)

    def _fill_split(self, pairs):
        """拆行模式：左表**一条 SA 一行**（本金一行、利息一行），**右表同高**（副行留空）。

        用户 2026-10-16 的两条要求合成在这里：
        - 「左边本金 + 利息 = 右边本利和，为一对；序号也要对上」→ 左表一对占多行，
          序号列首行写数字、副行写「↳」，副行「类型」列写角色（本金 / 利息）；
        - 「划到某些地方配对显示会错位」→ **右表按左表的行结构占位**：一对占几行，
          右表就占几行（首行写内容、副行留空且同色）。两表**行数完全一致** →
          滚动条范围一致 → 任意滚动位置都逐行对齐，不会出现"左边还在滚、右边到底了"。
          （改之前：左 2315 行 / 右 1558 行，max 64371 vs 43175 —— 左表滚过 2/3
          之后右表就动不动了，看着就是错位。）
        """
        lt, rt = self.left.table, self.right.table
        total = sum(len(p.sa_vouchers) for p in pairs)
        lt.setRowCount(total)
        rt.setRowCount(total)                  # ⚠️ 与左表同高，不是 len(pairs)
        self._left_pair_at, self._right_pair_at = [], []
        self._left_first_row_of, self._left_rows_of, self._right_row_of = {}, {}, {}
        self._right_rows_of = {}
        row = 0
        for i, p in enumerate(pairs):
            done = p.index in self._cleared
            z_no, z_amount, z_text = self._right_cells(p)

            # ---- 右表：首行写内容，副行留空占位（保证与左表逐行对应）----
            self._right_row_of[p.index] = row
            rt.setItem(row, 0, _text(str(p.index), tip=False))
            rt.setItem(row, 1, _text(z_no))
            rt.setItem(row, 2, _money(z_amount))
            rt.setItem(row, 3, _text(z_text))
            rt.setItem(row, self._st_right, self._status_item(done, p.note))
            rt.item(row, 0).setTextAlignment(Qt.AlignCenter)
            rt.item(row, self._st_right).setTextAlignment(Qt.AlignCenter)

            rows = []
            for k, v in enumerate(p.sa_vouchers):
                first = (k == 0)
                rows.append(row)
                self._left_pair_at.append(p.index)
                self._right_pair_at.append(p.index)          # 右表逐行也归属这一对
                lt.setItem(row, 0, _text(str(p.index) if first else "↳", tip=False))
                lt.setItem(row, 1, _text(v.voucher_no))
                lt.setItem(row, 2, _money(v.amount))
                lt.setItem(row, 3, _text(self._left_role(p, v, first)))
                lt.setItem(row, 4, _text(one_line(v.text)))
                lt.setItem(row, self._st_left, self._status_item(done, p.note))
                lt.item(row, 0).setTextAlignment(Qt.AlignCenter)
                if not first:
                    lt.item(row, 0).setForeground(_MUTED)
                lt.item(row, self._st_left).setTextAlignment(Qt.AlignCenter)
                if self._left_role_warn(p, v):
                    lt.item(row, 3).setForeground(_WARN)
                if p.note:
                    lt.item(row, 0).setToolTip(p.note)
                if not first:
                    # 右表副行：空 item（要占位、才能着色 —— 没有 item 的格子不着色）
                    for col in range(rt.columnCount()):
                        rt.setItem(row, col, QTableWidgetItem(""))
                row += 1
            self._left_first_row_of[p.index] = rows[0]
            self._left_rows_of[p.index] = rows
            self._right_rows_of[p.index] = list(rows)
            # 一对占的**多行同色**（左表那几行 + 右表那几行），
            # 这样"本金 + 利息 = 右边本利和"在视觉上就是一个整体
            bg = _PAIR_BG[i % len(_PAIR_BG)]
            for rr in rows:
                _paint_row(lt, rr, bg)
                _paint_row(rt, rr, bg)

    def _fill_split_right(self, pairs):
        """税金模式：**左表一条 SA 一行**，右表一条 ZR 一行（一对多）。

        与 `_fill_split` 刚好反过来：
        - 左表首行写 SA，右表每行写一条 ZR（第 2 条起序号列写「↳」）；
        - 左表多出来的行是**占位行**（留空、同色），保证两表逐行同高、滚动不错位；
        - 同一对的所有行同色，一眼看出「这一条 SA 对应右边这几条 ZR」；
        - 每对的 ZR 后面**再补一行「Σ 本对小计」**（用户 2026-10-19 要求）：
          金额 = 该组 ZR 的**带符号实际之和**（不是绝对值 —— 这样列上的数字直接相加
          就等于小计，手算能对上），文本写「本对小计 · N 条 ZR」。
          小计行**留空状态列**、不参与 `mark_cleared`，所以"已清账"只标真 ZR 行。
        """
        lt, rt = self.left.table, self.right.table
        # 每条 ZR 一行 + 每对一行小计
        total = sum(len(p.zr_vouchers) + 1 for p in pairs if p.zr_vouchers)
        lt.setRowCount(total)
        rt.setRowCount(total)
        self._left_pair_at, self._right_pair_at = [], []
        self._left_first_row_of, self._left_rows_of, self._right_row_of = {}, {}, {}
        self._right_rows_of = {}
        self._summary_rows = {}
        l_headers = list(self.spec.left_headers)
        r_headers = list(self.spec.right_headers)
        l_no = l_headers.index("凭证编号")
        l_amt = l_headers.index("金额")
        l_extra = (l_headers.index("税单数") if "税单数" in l_headers
                   else l_headers.index("类型") if "类型" in l_headers else None)
        l_txt = l_headers.index("文本")
        r_no = r_headers.index("凭证编号")
        r_amt = r_headers.index("金额")
        r_txt = r_headers.index("文本")

        row = 0
        for i, p in enumerate(pairs):
            done = p.index in self._cleared
            zs = list(p.zr_vouchers)
            if not zs:
                continue
            rows, left_rows, right_rows = [], [], []
            for k, z in enumerate(zs):
                rows.append(row)
                self._left_pair_at.append(p.index)
                self._right_pair_at.append(p.index)

                # 左表：首行 SA，副行留空占位
                if k == 0:
                    lt.setItem(row, 0, _text(str(p.index), tip=False))
                    lt.setItem(row, l_no, _text(p.sa.voucher_no))
                    lt.setItem(row, l_amt, _money(p.sa.amount))
                    if l_extra is not None:
                        lt.setItem(row, l_extra, _text(self._left_extra(p)))
                    lt.setItem(row, l_txt, _text(p.sa_text))
                    lt.setItem(row, self._st_left, self._status_item(done, p.note))
                    lt.item(row, 0).setTextAlignment(Qt.AlignCenter)
                    lt.item(row, self._st_left).setTextAlignment(Qt.AlignCenter)
                    if p.note:
                        lt.item(row, 0).setToolTip(p.note)
                else:
                    for col in range(lt.columnCount()):
                        lt.setItem(row, col, QTableWidgetItem(""))
                    lt.setItem(row, 0, _text("↳", tip=False))
                    lt.item(row, 0).setForeground(_MUTED)
                    lt.item(row, 0).setTextAlignment(Qt.AlignCenter)
                left_rows.append(row)

                # 右表：每条 ZR 一行（首行带序号，后续行「↳」）
                rt.setItem(row, 0, _text(str(p.index) if k == 0 else "↳", tip=False))
                rt.setItem(row, r_no, _text(z.voucher_no))
                rt.setItem(row, r_amt, _money(z.amount))
                zt = one_line(z.text)
                rt.setItem(row, r_txt, _text(zt, tip=zt))
                if k == 0:
                    rt.setItem(row, self._st_right, self._status_item(done, p.note))
                    rt.item(row, self._st_right).setTextAlignment(Qt.AlignCenter)
                else:
                    rt.setItem(row, self._st_right, QTableWidgetItem(""))
                rt.item(row, 0).setTextAlignment(Qt.AlignCenter)
                if k > 0:
                    rt.item(row, 0).setForeground(_MUTED)
                tip = self._zr_tip(p, z)
                if tip:
                    rt.item(row, 0).setToolTip(tip)
                right_rows.append(row)
                row += 1

            self._left_first_row_of[p.index] = left_rows[0]
            self._left_rows_of[p.index] = left_rows
            self._right_row_of[p.index] = right_rows[0]
            self._right_rows_of[p.index] = right_rows
            bg = _PAIR_BG[i % len(_PAIR_BG)]
            for rr in rows:
                _paint_row(lt, rr, bg)
                _paint_row(rt, rr, bg)

            # ---- 本对小计行（不属于任何 ZR，单独占一行，左右都占位）----
            self._fill_subtotal(lt, rt, p, zs, row, l_amt, r_amt, r_txt)
            self._summary_rows[p.index] = row
            row += 1

    def _fill_subtotal(self, lt, rt, pair, zs, row, l_amt, r_amt, r_txt):
        """一对多模式：每对 ZR 下面补一行「Σ 本对小计」（用户 2026-10-19 要求）。

        三条口径：
        - 金额是**带符号实际和**，和上面每条 ZR 显示的数字同口径 —— 手算一列相加就等
          于小计（取绝对值反而对不上，列上就"假"了）；
        - 小计行**不写状态列**、也不进 `_right_rows_of` —— 所以清账只标真正的 ZR 行；
        - 左表同样占一行：写 Σ + **这一对的 SA 金额**，和右边 ZR 合计并排做左右对照
          （2026-10-19 用户要求）。SA 是负数、ZR 合计是正数，符号相反属正常，
          看的是绝对值是否相等；不相等时两边金额都标红。
        """
        self._left_pair_at.append(None)
        self._right_pair_at.append(None)
        total = sum((z.amount for z in zs if z.amount is not None), Decimal("0"))
        sa_abs = abs(pair.sa.amount) if pair.sa.amount is not None else None
        same = sa_abs is not None and abs(abs(total) - sa_abs) < TOL

        for col in range(lt.columnCount()):
            lt.setItem(row, col, QTableWidgetItem(""))
        lt.setItem(row, 0, _text("Σ", tip=False))
        lt.item(row, 0).setForeground(_MUTED)
        lt.item(row, 0).setTextAlignment(Qt.AlignCenter)
        lt.item(row, 0).setToolTip(
            "本对小计：右边这 %d 条 ZR 加起来 = %s（左表 SA 金额 %s）"
            % (len(zs), f"{total:,.2f}",
               f"{sa_abs:,.2f}" if sa_abs is not None else "—"))
        left_money = _money(pair.sa.amount)
        sa_text = f"{pair.sa.amount:,.2f}" if pair.sa.amount is not None else "—"
        left_money.setToolTip(
            "这一对 SA 的金额（%s）\n右边 %d 条 ZR 合计：%s\n%s"
            % (sa_text, len(zs), f"{total:,.2f}",
               "两者绝对值一致（SA 为负、ZR 为正，符号相反属正常）。" if same
               else "两者绝对值不等，请核对。"))
        lt.setItem(row, l_amt, left_money)

        for col in range(rt.columnCount()):
            rt.setItem(row, col, QTableWidgetItem(""))
        rt.setItem(row, 0, _text("Σ", tip=False))
        rt.item(row, 0).setForeground(_MUTED)
        rt.item(row, 0).setTextAlignment(Qt.AlignCenter)
        money = _money(total)
        money.setToolTip("本对 %d 条 ZR 合计；%s左表 SA 金额（绝对值）"
                         % (len(zs), "与之一致；" if same else "与它不等，需核对；"))
        rt.setItem(row, r_amt, money)
        note = _text("本对小计 · %d 条 ZR" % len(zs), tip=False)
        note.setToolTip("本对小计：%s\n左表 SA 金额（绝对值）：%s\n%s"
                        % (f"{total:,.2f}",
                           f"{sa_abs:,.2f}" if sa_abs is not None else "—",
                           "两者一致。" if same else "两者不等，请核对。"))
        rt.setItem(row, r_txt, note)

        bg = QColor(theme.SUMMARY_ROW_BG)
        for table in (lt, rt):
            for col in range(table.columnCount()):
                table.item(row, col).setBackground(bg)
        for item in (left_money, money, note):
            font = QFont(item.font())
            font.setWeight(QFont.DemiBold)
            item.setFont(font)
            if not same:
                # 两边对不上是**要人注意**的事，小计行直接给红色，不用再点开看
                item.setForeground(QColor(theme.DANGER))

    def _apply_enabled(self):
        """控件可用性统一在这里算（**一处判断**，免得 set_result 与 set_running 两处各写一套、
        越改越不一致）。

        规则：**没有配对数据时，执行参数一律不可点** —— 空页面上还能点「一次 10 条」、
        还能调「从第 N 对开始」，点了也毫无反馈，是纯噪音。
        """
        res = getattr(self, "result", None)
        has_data = bool(res and res.pairs)
        idle = has_data and not self._running
        self.btn_run.setEnabled(idle)
        self.btn_cancel.setEnabled(self._running)
        for btn in self.batch_group.buttons():
            btn.setEnabled(idle)
        self.spin_start.setEnabled(idle)
        self.chk_step.setEnabled(idle)
        self.btn_copy_sa.setEnabled(idle)
        self.btn_copy_zr.setEnabled(idle)

    def _left_cells(self, pair):
        """左表一行的 4 个值：(凭证编号, 金额, 模式列, 文本)。

        默认 = **一条 SA** 的形态（收款 / 资金归集都是一对一条 SA）；
        金额配平模式会覆盖它 —— 那边一对可能是两条 SA（本金条 + 利息条）。
        ⚠️ 金额一律用**真实带符号**的值，不取绝对值：资金归集的负号（归集）
        与配平模式里 SA↔ZR 的相反符号，本身就是业务信息，抹掉就看不出配平了。
        """
        return (pair.sa.voucher_no, pair.sa.amount,
                self._left_extra(pair), pair.sa_text)

    def _right_cells(self, pair):
        """右表一行的 3 个值：(凭证编号, 金额, 文本)。"""
        return pair.zr.voucher_no, pair.zr.amount, pair.zr_text

    def _left_extra(self, pair):
        """左表那一列「模式专属信息」：收款 = 收款对象；资金归集 = 归集/下拨方向；
        金额配平 = 配对类型（收款 / 保证金 / 配平）。

        三者字段名不同、列名也不同，所以按 spec 分派；列宽已在 `_SideCard` 里
        按列名配好（「收款对象」/「方向」/「类型」都在那里）。
        """
        if self.spec.key == "pooling":
            return getattr(pair, "direction", "")
        if self.spec.key == "balance":
            return getattr(pair, "kind", "")
        return getattr(pair, "payee", "")

    def _left_role_warn(self, pair, voucher):
        """左表第 4 列这一行要不要标橙。默认 = 这对有备注（多解 / 跨主体）就标。"""
        return bool(getattr(pair, "note", ""))

    def _left_role(self, pair, voucher, first):
        """拆行模式左表「金额右边那一列」（类型 / 收款对象）的取值。

        默认 = 金额配平的口径：首行写配对类型（收款 / 保证金 / 配平），副行写本金 / 利息。
        多对一模式覆盖它 —— 那边这一列是「收款对象」，同一对的每一行都一样。
        """
        if first:
            return pair.kind
        return "利息" if "利息" in one_line(voucher.text) else "本金"

    def _zr_tip(self, pair, zr):
        """右表某条 ZR 行的 tooltip。默认就是这对的备注；税金模式覆盖它补上税单链。"""
        return pair.note

    def _status_item(self, done, note):
        item = QTableWidgetItem(STATUS_CLEARED if done else "")
        item.setForeground(_GREEN if done else _MUTED)
        if note:
            item.setToolTip(note)
        return item

    def _refresh_summary(self, result):
        if not result:
            # 空状态：告诉用户下一步点哪，别让人对着一片空白猜
            self.lbl_head.setText(self.spec.title)
            self.lbl_summary.setText(
                self.spec.empty_hint or
                "尚未选择文件 —— 点左上「选择 Excel」载入「%s」用的导出表"
                % self.spec.title.strip())
            self.lbl_unmatched.setText("")
            self.lbl_unmatched.setVisible(False)
            self.lbl_progress.setText("")
            return
        head, summary, unmatched = self.spec.summary_fn(result)
        self.lbl_head.setText(head)
        self.lbl_summary.setText(summary)
        self.lbl_unmatched.setText(unmatched)
        # 没有要注意的事就整行收起 —— 把纵向空间还给表格
        self.lbl_unmatched.setVisible(bool(unmatched))
        self._refresh_progress()

    def _refresh_progress(self):
        total = len(self._pairs())
        done = len(getattr(self, "_cleared", ()))
        if self._no_batch:
            # 金额配平 / 税金模式**不分批**（直接全部），进度行只报已清账 / 总数
            self.lbl_progress.setText("已清账 %d / %d 对" % (done, total))
        else:
            size = self.batch_size()
            start = self.start_index()
            todo = max(0, total - start + 1)          # 起始序号之前的对不再跑
            # size == 0 表示「全部一次」→ 1 批（早先写成 total 会显示成 45 批，误人）
            batches = 1 if (not size or not todo) else (todo + size - 1) // size
            tail = "　·　每批间隔确认" if self.step_mode() else "　·　批间自动继续"
            self.lbl_progress.setText(
                "已清账 %d / %d 对　·　本次从第 %d 对起共 %d 对，需 %d 批%s"
                % (done, total, start, todo, batches, tail))
        # 复制按钮上的数字 = **实际会复制的行数**，不是对数。
        # ⚠️ 金额配平里一对可能占**两条** SA（本金 + 利息），左侧行数必然多于右侧 ——
        # 用户 2026-10-15 指出「左边两条 = 右边一条，两个数字怎么可能是同一个」。
        picked = self._copy_pairs()
        self.btn_copy_sa.setText("复制 SA 凭证号（%d）"
                                 % sum(len(p.sa_lines()) for p in picked))
        self.btn_copy_zr.setText("复制 ZR 文本（%d）"
                                 % sum(len(p.zr_lines()) for p in picked))

    def _on_run_clicked(self):
        # 金额配平 / 税金模式强制全部一次、不停顿；其它模式按用户选择的档位/起始/步进来
        if self._no_batch:
            self.run_requested.emit(0, 1, False)
        else:
            self.run_requested.emit(self.batch_size(), self.start_index(), self.step_mode())
        # 点击反馈：按钮立刻变成「正在…」，让用户知道点下去了
        self.btn_run.setText("正在自动填单清账")

    # ------------------------------------------------------------------ 批次与期望值
    def batches(self, batch_size):
        """本页要跑的批次：**从「起始序号」起**的那些对，按批量档切块（`0` = 全部一次）。

        ⚠️ 必须按**本页**取（金额配平有两页，各页序号范围不同）——
        以前 `_on_pair_run` 直接用 `result.batches(...)`（全量 pairs），
        在分页之后会把另一页的对也填进网页。

        键唯一性由引擎保证（2026-12-01 剔除版：凭证号/文本重复的整对不配），
        所以简单切块即可 —— 同键的对不存在，不会跨批多查。
        """
        pairs = self._copy_pairs()
        size = batch_size or len(pairs)
        if not pairs or not size:
            return []
        return [pairs[i:i + size] for i in range(0, len(pairs), size)]

    def batch_expect(self, pairs):
        """这批的「网页表尾应该等于多少」→ `(企业账合计, 银行账合计)`（绝对值）。

        默认 = Σ|SA| / Σ|ZR| —— 收款 / 资金归集都是**一对一条 SA**，可以逐对累加。
        金额配平一对可能有**两条 SA**（本金 + 利息），那边覆盖本方法（见 `BalancePage`）。
        """
        sa = sum((abs(p.sa.abs_amount) for p in pairs), Decimal("0"))
        zr = sum((abs(p.zr.abs_amount) for p in pairs), Decimal("0"))
        return sa, zr

    def _hide_batch_controls(self):
        """不分批的模式（金额配平 / 税金）专用：隐藏所有分批控件。

        用户 2026-10-16 金额配平、2026-10-19 税金都要求「直接全部」——
        所以隐藏起始序号、批量档位、每批间隔确认、开始下一批、停止这些按钮，
        只保留：左边两个复制按钮、右边「开始自动填单清账」按钮、执行日志。
        """
        self.spin_start.setVisible(False)
        self._lbl_start.setVisible(False)
        self._lbl_start2.setVisible(False)
        self._lbl_batch.setVisible(False)
        self.chk_step.setVisible(False)
        self.btn_next.setVisible(False)
        self.btn_cancel.setVisible(False)
        for btn in self.batch_group.buttons():
            btn.setVisible(False)
        # 逻辑上强制成「全部一次、不停顿」：隐藏后代码路径不变，只是用户调不了
        self.chk_step.setChecked(False)
        self.batch_group.button(0).setChecked(True)
        # 隐藏后进度文案不再出现「每批间隔确认」等字眼；日志占位也别再写「每批」
        self.log.setPlaceholderText("执行日志：每次一行（条数 / 结果）")
        self._refresh_progress()

    # ------------------------------------------------------------------ 复制
    def _copy_pairs(self):
        """本次要处理的那些对（从「起始序号」起）。

        ⚠️ 与自动填单要粘贴的内容**同源**：`pair_payload` 就是按这份 pairs 生成两串文本的
        （左 SA 凭证号 / 右 ZR 文本，一条一行、**不去重**）。手工复制与自动填单必须一致，
        否则"复制的"和"自动填进去的"会对不上。
        """
        start = self.start_index()
        return [p for p in self._pairs() if p.index >= start]

    def _on_copy_sa(self):
        lines = [x for p in self._copy_pairs() for x in p.sa_lines()]
        self.copy_sa.emit("\n".join(lines))

    def _on_copy_zr(self):
        lines = [x for p in self._copy_pairs() for x in p.zr_lines()]
        self.copy_zr.emit("\n".join(lines))

    # ------------------------------------------------------------------ 执行态
    def set_running(self, running):
        self._running = bool(running)
        if running:
            self.set_waiting(False)       # 开跑前先灭掉上一轮可能留下的「下一批」
            self.btn_run.setText("正在自动填单清账")
        else:
            self._sync_run_text()
        self._apply_enabled()

    def mark_cleared(self, indexes):
        """把若干对标记为已清账（左表与右表同时更新那一行的状态列）。"""
        self._cleared.update(indexes)
        for i, p in enumerate(self.result.pairs):
            if p.index not in indexes:
                continue
            if self._split_right:
                # 税金模式：左表只有首行是真 SA（其余是占位行），右表每一行都是真 ZR
                left_row = self._left_first_row_of.get(p.index, i)
                targets = [(self.left.table, self._st_left, left_row)]
                targets += [(self.right.table, self._st_right, r)
                            for r in self._right_rows_of.get(p.index, [])]
            elif self._split_left:
                # 一对占左表多行，全部都要标上；右表行号要用映射取（不再等于对序号）
                targets = [(self.left.table, self._st_left, r)
                           for r in self._left_rows_of.get(p.index, [])]
                targets.append((self.right.table, self._st_right,
                                self._right_row_of.get(p.index, i)))
            else:
                targets = [(self.left.table, self._st_left, i),
                           (self.right.table, self._st_right, i)]
            for table, col, row in targets:
                item = table.item(row, col)
                if item is not None:
                    item.setText(STATUS_CLEARED)
                    item.setForeground(_GREEN)
        self._refresh_progress()
        self.cleared_changed.emit()

    def append_log(self, text):
        self.log.appendPlainText(text)

    def clear_log(self):
        self.log.clear()


class ReceiptPage(PairPage):
    """收款对账清账一对一（`receipt`）。"""

    def __init__(self, parent=None):
        super().__init__(RECEIPT_SPEC, parent)


class ReceiptM2OPage(PairPage):
    """收款对账清账多对一（`receipt_m2o`）：**多条 SA 正额合计 ↔ 一条 ZR 负额**。

    与一对一只有引擎不同（`receipt_m2o_engine.py`）；界面上多一步「一对占左表多行」，
    所以 spec 开了 `split_left`（与金额配平同一套拆行呈现，副行序号「↳」、右表占位对齐）。
    """

    def __init__(self, parent=None):
        super().__init__(RECEIPT_M2O_SPEC, parent)

    def _left_role_warn(self, pair, voucher):
        """只有**这一条** SA 的收款对象不在 ZR 文本里才标橙（按行给信号，不是整对涂色）。"""
        payee = extract_payee(voucher.text)
        text = one_line(pair.zr.text)
        # 「多解」时整对标橙（哪一条都可能选错）；「部分同名」只标对不上的那一行
        return (not payee or payee not in text
                or "多解" in getattr(pair, "note", ""))

    def _left_role(self, pair, voucher, first):
        """第 4 列是「收款对象」：**按每条 SA 自己的文本提**，不是整对共用一个名字。

        为什么：一对里可能出现「客户款项 + 其他客户 / 税务局」这种拆单，统一写成首条的名字
        会让人误以为第二条也是那个客户（实测截图里就看错了）。标橙仍按**对**给信号。
        """
        return extract_payee(voucher.text)

    def batch_expect(self, pairs):
        """期望值按**每对的全部 SA** 求和 —— 只算首条会漏掉后面几条，表尾必然对不上。"""
        sa = sum((abs(v.amount) for p in pairs for v in p.sa_vouchers
                  if v.amount is not None), Decimal("0"))
        zr = sum((abs(p.zr.abs_amount) for p in pairs), Decimal("0"))
        return sa, zr


class PoolingPage(PairPage):
    """资金归集对账清账（`pooling`）。"""

    def __init__(self, parent=None):
        super().__init__(POOLING_SPEC, parent)


class BalancePage(PairPage):
    """金额配平快捷模式（`balance`）的一页。

    这个模式在界面上有**两个页面**，都是这一份实现，只差「看哪几类 + 怎么分 risky」与文案
    （都挂在 spec 上）：

    - `only_balance=False`（默认）= 导航第 1 项「配对结果」：只放 收款 + 保证金，
      且**银行账文本覆盖一定完整**（网页按「文本」搜索查出的条数 == 本页对数，能直接照数核）
    - `only_balance=True` = 导航第 2 项「仅配平，需核对」：放 ①`kind == 配平`（跨编号兜底）
      ②银行账文本在整张表里重复、本页覆盖不全的对（网页会多命中几行 → 人工核对）

    ⚠️ 与另两个配对模式只差一处**呈现**：一对可能占**两条 SA**（本金条 + 利息条），
    所以左表把两条凭证号各占一行（副行序号写「↳」），右表那一条正好是两行之和；
    复制 / 自动填单取的是 `sa_lines()`，仍是**一条一行**，网页上是分开的两行。
    """

    def __init__(self, parent=None, only_balance=False):
        super().__init__(BALANCE_ONLY_SPEC if only_balance else BALANCE_SPEC, parent)

    def batch_expect(self, pairs):
        """金额配平的期望值：左侧粘的是**每对的所有 SA 凭证号**（本金 + 利息两条），

        所以「企业账合计」必须是 **Σ|每一条 SA 的金额|** —— 用 `pair.sa`（首条）会漏掉
        利息条，表尾金额对账必然对不上（这一条是自动填单能不能跑通的关键）。
        右侧一对一条 ZR，直接累加。
        """
        sa = sum((abs(v.amount) for p in pairs for v in p.sa_vouchers
                  if v.amount is not None), Decimal("0"))
        zr = sum((abs(p.zr.abs_amount) for p in pairs), Decimal("0"))
        return sa, zr

    def _left_cells(self, pair):
        nos = pair.sa_lines()
        total = Decimal("0")
        for v in pair.sa_vouchers:
            if v.amount is not None:
                total += v.amount
        return "、".join(nos), total, pair.kind, pair.sa_text


class TaxPage(PairPage):
    """税金对账清账（`tax`）：**一条 SA ↔ 一条或多条 ZR**。

    与金额配平刚好相反：左表一条 SA 一行，右表按 `pair.zr_vouchers` 逐条 ZR 展开；
    复制 / 自动填单都走 `sa_lines()` / `zr_lines()`，与界面同源。
    """

    def __init__(self, parent=None):
        super().__init__(TAX_SPEC, parent)

    def _left_extra(self, pair):
        return "%d 张" % len(pair.zr_vouchers)

    def _zr_tip(self, pair, zr):
        """把「SA 凭证 → 税单号 → 税金明细账摘要 → 净额」这条**匹配链**摊在 tooltip 里。

        用户 2026-10-19 问「摘要是不是能在 ZR 里一模一样匹配到」—— 实测不是原文一致，
        所以至少让人能一眼看到：这条 ZR 是靠哪张税单挂上来的、对应税金账里哪几行摘要、
        净额是否等于 ZR 金额。摘要多时只列前 4 条（259 行的税单全列会把浮标撑爆）。
        """
        ticket = extract_ticket(zr.text, strict_tips=True)
        hit = None
        for t in pair.group.tickets:
            if ticket and t.ticket == ticket:
                hit = t
                break
        bits = []
        if ticket:
            bits.append("税单号：%s" % ticket)
        else:
            bits.append("这条 ZR 文本里没有「税单号为…」，不是按税单号挂上来的")
        if hit is not None:
            bits.append("税金明细账摘要（%d 行，净额 %s）："
                        % (len(hit.lines), hit.amount))
            for s in hit.summaries[:4]:
                bits.append("  · " + s)
            if len(hit.summaries) > 4:
                bits.append("  · …共 %d 条不同摘要" % len(hit.summaries))
        elif ticket:
            bits.append("税金明细账里没有这个税单号")
        if pair.note:
            bits.append(pair.note)
        return "\n".join(bits)

    def batch_expect(self, pairs):
        sa = sum((abs(p.sa.amount) for p in pairs if p.sa.amount is not None),
                 Decimal("0"))
        zr = sum((abs(z.amount) for p in pairs for z in p.zr_vouchers
                  if z.amount is not None), Decimal("0"))
        return sa, zr


# --------------------------------------------------------------------------- #
# 月底金额配平模式（2026-12-30）：纯金额配平，两页「配对结果 / 未配对差异」
# --------------------------------------------------------------------------- #
def _monthend_texts(result):
    s = result.stats
    head = "月底金额配平模式　·　配对结果　共 %d 组" % s["pairs"]
    summary = ("配入企业账 SA %d 行（净额 %s）　↔　银行账 ZR %d 行（净额 %s）　·　"
               "两侧配平差额 %s"
               % (s["sa_selected_rows"], f"{s['sa_selected_net']:,.2f}",
                  s["zr_selected_rows"], f"{s['zr_selected_net']:,.2f}",
                  f"{s['net_diff']:,.2f}"))
    notes = [
        "配对只按金额凑平（单条为主 + 多条凑和）；只选「凭证号 / 文本唯一且无分号」的干净行，"
        "网页查询 1:1 精确对应",
        "未配对差异：企业账 %d 条、银行账 %d 条（见「未配对差异」页，含重复键剔除与未配平部分）"
        % (len(result.unmatched_sa), len(result.unmatched_zr)),
    ]
    return head, summary, "　·　".join(notes)


MONTHEND_SPEC = PageSpec(
    key="monthend",
    title="月底金额配平模式",
    left_card="企业账 SA —— 按金额配平（默认复制凭证号 / 自动填凭证号）",
    left_tip="SA 侧配入行",
    right_card="银行账 ZR —— 按金额配平（默认复制文本 / 自动填文本）",
    right_tip="ZR 侧配入行",
    left_headers=BALANCE_HEADERS,
    right_headers=ZR_HEADERS,
    summary_fn=_monthend_texts,
    no_batch=True,
    empty_hint="尚未选择文件 —— 点左上「选择 Excel」载入「全部导出」表（只需这一个文件）",
)


class MonthEndPage(PairPage):
    """月底金额配平：第 1 页「配对结果」。

    配对按金额、查询默认用凭证号+文本（按钮：复制 SA 凭证号 / 复制 ZR 文本 / 自动操作）；
    下方额外提供「复制 SA 金额 / 复制 ZR 金额」辅助按钮供人工核对金额用。
    """

    copy_amount_sa = Signal(str)
    copy_amount_zr = Signal(str)

    def __init__(self, parent=None):
        super().__init__(MONTHEND_SPEC, parent)
        self.btn_copy_sa.setToolTip("复制本页配对的全部 SA 凭证号（一条一行）→ 粘进网页左侧「凭证编号」")
        self.btn_copy_zr.setToolTip("复制本页配对的全部 ZR 文本（一条一行）→ 粘进网页右侧「文本」")
        self.btn_run.setText("自动操作")
        self.btn_run.setToolTip("对本页全部配对一次执行：按「凭证编号 + 文本」自动填单清账（表尾净额配平才点清账）")

        # 附加两个「复制金额」按钮，放在进度行上方一行（避免挤占主按钮行）
        extra = QHBoxLayout()
        extra.setSpacing(8)
        lbl = QLabel("按金额核对用：")
        lbl.setProperty("role", "muted")
        extra.addWidget(lbl)
        self.btn_copy_amt_sa = QPushButton("复制 SA 金额")
        self.btn_copy_amt_sa.clicked.connect(self._on_copy_amt_sa)
        extra.addWidget(self.btn_copy_amt_sa)
        self.btn_copy_amt_zr = QPushButton("复制 ZR 金额")
        self.btn_copy_amt_zr.clicked.connect(self._on_copy_amt_zr)
        extra.addWidget(self.btn_copy_amt_zr)
        extra.addStretch(1)
        self.log.setVisible(False)
        # 插到执行日志前面（执行日志上方）
        self.layout().insertLayout(max(0, self.layout().count() - 1), extra)

    def _amount_keys(self, pairs):
        ks = {abs(v.amount) for p in pairs for v in p.sa_vouchers if v.amount}
        kz = {abs(v.amount) for p in pairs for v in p.zr_vouchers if v.amount}
        return tuple(sorted(ks)), tuple(sorted(kz))

    def _refresh_progress(self):
        super()._refresh_progress()
        if not hasattr(self, "btn_copy_amt_sa"):
            return
        ks, kz = self._amount_keys(self._copy_pairs())
        self.btn_copy_amt_sa.setText("复制 SA 金额（%d）" % len(ks))
        self.btn_copy_amt_zr.setText("复制 ZR 金额（%d）" % len(kz))

    def _apply_enabled(self):
        super()._apply_enabled()
        idle = self.btn_copy_sa.isEnabled()
        if hasattr(self, "btn_copy_amt_sa"):
            self.btn_copy_amt_sa.setEnabled(idle)
            self.btn_copy_amt_zr.setEnabled(idle)

    def _on_copy_amt_sa(self):
        ks, _ = self._amount_keys(self._copy_pairs())
        self.copy_amount_sa.emit("\n".join("%.2f" % k for k in ks))

    def _on_copy_amt_zr(self):
        _, kz = self._amount_keys(self._copy_pairs())
        self.copy_amount_zr.emit("\n".join("%.2f" % k for k in kz))

    def _on_run_clicked(self):
        # 不分批：对本页全部配对一次执行（与金额配平 / 税金一致）
        self.run_requested.emit(0, 1, False)
        self.btn_run.setText("正在自动操作…")

    def batches(self, batch_size):
        """按「配平金额组」切批：同 |金额| 的对放同一批（金额互不影响，凭证号/文本本就唯一），
        同时保证每批内 SA 净额 + ZR 净额 = 0，表尾金额闸门稳稳通过。"""
        pairs = self._copy_pairs()
        if not pairs:
            return []
        if not batch_size or batch_size <= 0:
            return [list(pairs)]
        # 先按共享 |金额| 用并查集把互相牵连的对合并成净额配平的原子块
        parent = list(range(len(pairs)))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        owner = {}
        for idx, p in enumerate(pairs):
            for k in ({abs(v.amount) for v in p.sa_vouchers if v.amount} |
                      {abs(v.amount) for v in p.zr_vouchers if v.amount}):
                if k in owner:
                    ra, rb = find(idx), find(owner[k])
                    if ra != rb:
                        parent[max(ra, rb)] = min(ra, rb)
                else:
                    owner[k] = idx
        by_root = collections.OrderedDict()
        for idx, p in enumerate(pairs):
            by_root.setdefault(find(idx), []).append(p)
        units = list(by_root.values())
        out, cur, cnt = [], [], 0
        for unit in units:
            cur.extend(unit)
            cnt += len(unit)
            if cnt >= batch_size:
                out.append(cur)
                cur, cnt = [], 0
        if cur:
            out.append(cur)
        return out

    def batch_expect(self, pairs):
        """期望表尾（绝对值）：本批全部 SA 行净额绝对值、ZR 行净额绝对值（与凭证号/文本查询查出的行一致）。"""
        sa_net = sum((v.amount or Decimal("0") for p in pairs for v in p.sa_vouchers), Decimal("0"))
        zr_net = sum((v.amount or Decimal("0") for p in pairs for v in p.zr_vouchers), Decimal("0"))
        return abs(sa_net), abs(zr_net)

    def _left_cells(self, pair):
        nos = [v.voucher_no for v in pair.sa_vouchers]
        label = "、".join(nos) if len(nos) <= 3 else "%s 等%d条" % ("、".join(nos[:2]), len(nos))
        return label, pair.sa_signed_total, pair.kind, pair.sa_text


class MonthEndDiffPage(QWidget):
    """月底金额配平：第 2 页「未配对差异」—— 左右并排展示未配对 SA 与未配对 ZR。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        self.lbl_head = QLabel("未配对差异")
        self.lbl_head.setProperty("role", "cardTitle")
        root.addWidget(self.lbl_head)
        self.lbl_summary = QLabel("尚未选择文件 —— 点左上「选择 Excel」载入全部导出表")
        self.lbl_summary.setProperty("role", "muted")
        self.lbl_summary.setWordWrap(True)
        root.addWidget(self.lbl_summary)

        row = QHBoxLayout()
        row.setSpacing(12)
        self.left_table = self._make_table()
        self.right_table = self._make_table()
        row.addWidget(self.left_table, 1)
        row.addWidget(self.right_table, 1)
        root.addLayout(row, 1)

    @staticmethod
    def _make_table():
        headers = ("凭证编号", "金额", "记账日期", "文本")
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.verticalHeader().setVisible(False)
        t.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        t.setColumnWidth(0, 110)
        t.setColumnWidth(1, 110)
        t.setColumnWidth(2, 100)
        return t

    def set_result(self, result, cleared=None):
        if result is None:
            self.lbl_head.setText("未配对差异")
            self.lbl_summary.setText("尚未选择文件 —— 点左上「选择 Excel」载入全部导出表")
            self.left_table.setRowCount(0)
            self.right_table.setRowCount(0)
            return
        sa_rows = sorted((u.voucher for u in result.unmatched_sa), key=lambda v: -(v.amount or 0))
        zr_rows = sorted((u.voucher for u in result.unmatched_zr), key=lambda v: -(v.amount or 0))
        sa_net = sum((v.amount or Decimal("0") for v in sa_rows), Decimal("0"))
        zr_net = sum((v.amount or Decimal("0") for v in zr_rows), Decimal("0"))
        self.lbl_head.setText("未配对差异　·　企业账 SA %d 条　｜　银行账 ZR %d 条" % (len(sa_rows), len(zr_rows)))
        self.lbl_summary.setText(
            "未配对企业账净额 %s　｜　未配对银行账净额 %s　｜　两侧净差额（SA + ZR）= %s\n"
            "以上金额均未出现在「配对结果」页的复制金额里。"
            % (f"{sa_net:,.2f}", f"{zr_net:,.2f}", f"{sa_net + zr_net:,.2f}"))
        for table, rows in ((self.left_table, sa_rows), (self.right_table, zr_rows)):
            table.setRowCount(len(rows))
            for i, v in enumerate(rows):
                for col, val in enumerate((v.voucher_no, f"{v.amount:,.2f}", str(v.date or ""), one_line(v.text))):
                    item = QTableWidgetItem(val)
                    if col == 1:
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    table.setItem(i, col, item)
