"""处理后 Excel 导出：五张表，静态填色，不依赖 Excel 环境。

设计取舍：**全部用 `PatternFill` 静态填色，不用条件格式规则**。
条件格式在 Excel / WPS / 腾讯文档里的渲染差异很大，而且「同一对的行同一种颜色」
这种表达用条件格式根本写不出来（它只能按单元格值判断，无法按「配对序号相同」分组）。
静态色在哪都长一样，逻辑完全可控。

五张表：
    汇总                一眼看结果
    配对总览            一对一行，含可直接整列复制的列
    原始数据_带配对标记  原表 2308 行原样保留，同一对的行同一种底纹
    未匹配清单          带未匹配原因
    全部凭证_矩阵视图    每对竖排一块，适合打印/截屏
"""
from __future__ import annotations

import os
from datetime import datetime
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

import models
from models import Confidence, Role, fmt_amount, fmt_amount_display

# --------------------------------------------------------------------------- #
# 设计令牌
# --------------------------------------------------------------------------- #

BRAND = "0052D9"          # 品牌蓝（与界面 QSS 同一支）
TEXT_MAIN = "1A1A1A"
TEXT_MUTED = "666666"
LINE = "D9D9D9"

# 一种编号一种底色，**相邻编号必不同色**（6 色循环 + 按屏号顺序取色 → 相邻必不同）。
# 为什么不按可信度着色：凭证号拆成多行后，用户得靠底色一眼数清某一块占哪几行；
# 而他真正关心的「哪几行是同一个编号」正好由这条表达。可信度另有独立列，不靠颜色。
PAIR_CYCLE = ["E8F5E9", "E8F1FE", "F3E8FF", "E0F7FA", "FFF3E0", "FCE4EC"]
# 「需核对」屏（银行账文本在整张表里重复、网页搜索会多命中，见 engine.split_text_risky）
# 的专用底色：与上面 6 色都不同，一眼能认出"这一块要人工看"。
DUP_FILL = "FFE0B2"


def _group_key_of(pair) -> str:
    """一对的「所属组」键：有编号按编号、没有按保证金同额 —— 与 `engine.build_screens` 一致。"""
    if pair.code:
        return "C:" + pair.code
    return "A:%s:%s" % (pair.confidence.value,
                        fmt_amount(abs(pair.zr_amount() or Decimal("0"))))


def _pair_fills(result) -> dict:
    """`pair.index` → 底色。规则：**同一个编号/同额组同色、相邻组不同色**。

    ⚠️ 不能再用「屏号 % 6」（2026-10-16 修正）：现在**一屏不再等于一个编号组** ——
    「银行账文本重复」的对被抽到最后一屏（`engine.split_text_risky`），同一个编号的对
    会同时出现在两屏里，按屏号上色会出现"同一编号两种底色"；而且被搬空的屏去掉后
    屏序前移，6 色循环会撞色（实测同一编号出现 3 处双色、相邻撞色 3 处）。
    改成：按**组键首次出现的顺序**取色，并保证相邻两组不同色（贪心，确定性）。

    「需核对」屏的那些对**统一用 DUP_FILL（浅橙）**：它们本来就不好用"编号组"来读
    （跨屏抽出来的、金额配平的），一眼认出"这几行要人工看"比"同编号同色"更有用；
    四张表口径也一致。
    """
    is_dup = {p.index for s in result.screens if s.is_dup for p in s.pairs}
    fills, color_of, prev = {}, {}, None
    for screen in result.screens:
        for p in screen.pairs:
            if p.index in is_dup:
                fills[p.index] = DUP_FILL
                prev = DUP_FILL
                continue
            key = _group_key_of(p)
            if key not in color_of:
                color_of[key] = next((c for c in PAIR_CYCLE if c != prev),
                                     PAIR_CYCLE[0])
            prev = color_of[key]
            fills[p.index] = color_of[key]
    return fills


def _screen_fill(screen, fills) -> str:
    """整块一个底色的表用：需核对屏单独一色，其余屏用屏内第一对的组色。"""
    if screen.is_dup:
        return DUP_FILL
    if not screen.pairs:
        return PAIR_CYCLE[0]
    return fills.get(screen.pairs[0].index, PAIR_CYCLE[0])

UNMATCHED_BG = "F5F5F5"
DIFF_BAD_BG = "FFEBEE"
DIFF_BAD_FG = "D54941"
OK_FG = "2BA471"
WARN_FG = "E37318"

MONEY_FMT = "#,##0.00;[Red]-#,##0.00"

TITLE_FONT = Font(name="微软雅黑", size=18, bold=True, color=TEXT_MAIN)
HEAD_FONT = Font(name="微软雅黑", size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name="微软雅黑", size=10, color=TEXT_MAIN)
BOLD_FONT = Font(name="微软雅黑", size=10, bold=True, color=TEXT_MAIN)
MUTED_FONT = Font(name="微软雅黑", size=10, color=TEXT_MUTED)
OK_FONT = Font(name="微软雅黑", size=10, bold=True, color=OK_FG)
WARN_FONT = Font(name="微软雅黑", size=10, color=WARN_FG)
BAD_FONT = Font(name="微软雅黑", size=10, bold=True, color=DIFF_BAD_FG)

THIN = Side(style="thin", color=LINE)
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
LEFT_ACCENT = Side(style="thick", color=BRAND)
# 块与块之间的分隔线：同一编号的多行占好几行，没有这条线数不清该拖到哪一行
BLOCK_TOP = Side(style="medium", color="BFBFBF")

ALIGN_LEFT = Alignment(horizontal="left", vertical="center")
ALIGN_CENTER = Alignment(horizontal="center", vertical="center")
ALIGN_RIGHT = Alignment(horizontal="right", vertical="center")
ALIGN_WRAP = Alignment(horizontal="left", vertical="top", wrap_text=True)


def _fill(color):
    return PatternFill(start_color=color, end_color=color, fill_type="solid")


def _disp_len(text):
    """显示宽度：中文/全角算 2 个字符。"""
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in str(text))


def _fit_columns(ws, headers, rows, cap=60, minimum=8):
    """按内容自适应列宽（中文折半算），上限 cap。"""
    for idx, head in enumerate(headers, start=1):
        width = _disp_len(head)
        for row in rows:
            if idx - 1 < len(row):
                for part in str(row[idx - 1]).split("\n"):
                    width = max(width, _disp_len(part))
        ws.column_dimensions[get_column_letter(idx)].width = max(minimum, min(cap, width + 3))


def _write_title(ws, text, ncols, subtitle=""):
    ws.cell(row=1, column=1, value=text).font = TITLE_FONT
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(ncols, 2))
    ws.row_dimensions[1].height = 30
    if subtitle:
        ws.cell(row=2, column=1, value=subtitle).font = MUTED_FONT
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=max(ncols, 2))
        return 3
    return 2


def _write_header(ws, row_idx, headers):
    for idx, head in enumerate(headers, start=1):
        cell = ws.cell(row=row_idx, column=idx, value=head)
        cell.font = HEAD_FONT
        cell.fill = _fill(BRAND)
        cell.alignment = ALIGN_CENTER
        cell.border = BORDER
    ws.row_dimensions[row_idx].height = 24


def _styled_row(ws, row_idx, values, headers_len, fill=None, font=None):
    """写一行并按列插入值；金额列按数字写、其余按文本写。"""
    cells = []
    for idx in range(1, headers_len + 1):
        value = values[idx - 1] if idx - 1 < len(values) else ""
        cell = ws.cell(row=row_idx, column=idx, value=value)
        cell.font = font or BODY_FONT
        cell.border = BORDER
        if fill:
            cell.fill = _fill(fill)
        if isinstance(value, (int, float, Decimal)):
            cell.number_format = MONEY_FMT
            cell.alignment = ALIGN_RIGHT
        else:
            cell.alignment = ALIGN_LEFT
        cells.append(cell)
    return cells


def _lines(text):
    """把「一格多条」的文本拆成列表；空文本给一个空串，保证每块至少占一行。"""
    return text.split("\n") if text else [""]


def _block_border(done=False):
    """块首行的边框：上边加粗做块分隔；已处理时左侧加一条品牌色粗条。"""
    return Border(left=LEFT_ACCENT if done else THIN, right=THIN,
                  top=BLOCK_TOP, bottom=THIN)


# --------------------------------------------------------------------------- #
# 各表
# --------------------------------------------------------------------------- #

def _sheet_summary(wb, result, processed):
    ws = wb.create_sheet("汇总")
    s = result.stats
    header_col = _write_title(ws, "清账配对结果 · 汇总",
                              ncols=2,
                              subtitle=f"源文件：{os.path.basename(result.source_path)}　"
                                       f"工作表：{result.sheet_name}　"
                                       f"生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}")
    headers = ["指标", "值"]
    _write_header(ws, header_col, headers)

    # 差异按可信度分组算：高可信与保证金对**必须**配平；
    # 低可信·仅本金对只配了本金、没并入利息行，差额恒等于未并入的结息额，属正常而非异常。
    def diff_of(conf):
        return sum((p.diff() for p in result.pairs if p.confidence is conf), Decimal("0"))

    d_strict, d_loose, d_margin = (diff_of(Confidence.STRICT), diff_of(Confidence.LOOSE),
                                   diff_of(Confidence.MARGIN))
    core_diff = d_strict + d_margin

    done = len([i for i in processed if 1 <= i <= len(result.pairs)])
    done_screens = result.done_screen_count(processed)
    rows = [
        ("—— 数据规模 ——", ""),
        ("企业账(SA) 行数", s["sa_total"]),
        ("银行账(ZR) 行数", s["zr_total"]),
        ("　其中 结息类 ZR", s["settle_total"]),
        ("　其中 保证金类 ZR", s["margin_total"]),
        ("结息额可解析的 ZR", s["settle_parsed"]),
        ("企业账编号组数", s["codes"]),
        ("—— 配对结果 ——", ""),
        ("配对总数", s["pairs"]),
        ("　高可信（编号 + 本金 + 利息 双证）", s["strict"]),
        ("　　其中 多解·需人工确认", s["strict_multi"]),
        ("　低可信 · 仅本金吻合", s["loose"]),
        ("　低可信 · 保证金同额", s["margin"]),
        ("—— 分屏（按编号归并）——", ""),
        ("屏数合计", s["screens"]),
        ("　编号屏（一屏 = 一个编号）", s["screens_code"]),
        ("　保证金同额屏（按银行账金额归拢）", s["screens_amount"]),
        ("　需核对屏（银行账文本重复，需人工核对）", s["screens_dup"]),
        ("　其中 仅 1 对的屏", s["screens_single"]),
        ("—— 未匹配 ——", ""),
        ("未匹配总数", s["unmatched_zr"] + s["unmatched_sa"]),
        ("　银行账(ZR) 未匹配", s["unmatched_zr"]),
        ("　企业账(SA) 未匹配", s["unmatched_sa"]),
        ("—— 处理进度 ——", ""),
        ("已处理 屏", done_screens),
        ("已处理 对", done),
        ("未处理 对", len(result.pairs) - done),
        ("—— 金额配平 ——", ""),
        ("高可信对 差异合计（应为 0.00）", d_strict),
        ("保证金同额对 差异合计（应为 0.00）", d_margin),
        ("—— 以下不影响配平 ——", ""),
        ("低可信·仅本金 差异合计", d_loose),
        ("　说明：该层只配了本金、未并入利息行，"
         "差额恒等于未并入的结息额，属正常", ""),
    ]

    row = header_col
    for label, value in rows:
        cells = _styled_row(ws, row, [label, value], 2)
        if label.startswith("——"):
            for c in cells:
                c.fill = _fill("F0F4FF")
                c.font = BOLD_FONT
        elif label.startswith(("配对总数", "未匹配总数", "已处理", "高可信对 差异", "保证金同额对 差异")):
            for c in cells:
                c.font = BOLD_FONT
        if label.startswith(("高可信对 差异", "保证金同额对 差异")):
            bad = (value or Decimal("0")) != 0
            for c in cells:
                c.fill = _fill(DIFF_BAD_BG if bad else "F0FFF4")
                c.font = BAD_FONT if bad else OK_FONT
        row += 1

    ok = core_diff == 0
    total_cells = _styled_row(ws, row, [
        "配平状态",
        "✅ 高可信对与保证金对全部配平（差异 0.00）" if ok
        else f"⚠️ 高可信/保证金对存在差异 {fmt_amount(core_diff)}，请检查",
    ], 2)
    for c in total_cells:
        c.font = OK_FONT if ok else BAD_FONT
        c.fill = _fill("F0FFF4" if ok else DIFF_BAD_BG)

    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 52


PAIR_HEADERS = ["序号", "可信度", "编号", "SA凭证号_粘贴", "SA本金", "SA利息", "SA收保证金",
                "SA合计", "ZR凭证号", "ZR金额", "记账日期", "银行侧文本", "差异", "备注", "处理状态"]

# ⚠️ 带 `_粘贴` 后缀的列是**多条换行的文本**（可整格复制去网页粘），其余是数值。
# 两者别混：数值列用于核对，文本列用于操作。
GROUP_HEADERS = ["屏号", "类型", "编号/金额", "可信度", "配对数", "多解数",
                 "SA凭证号_粘贴", "SA本金", "SA利息", "SA收保证金", "SA合计",
                 "ZR金额_粘贴", "ZR凭证号_粘贴", "差异", "处理状态", "备注"]


def _pair_row(pair, processed):
    sa_total = pair.sa_principal + pair.sa_interest + pair.sa_receipt
    zr = pair.zr_amount()
    zr_v = pair.zr_vouchers[0] if pair.zr_vouchers else None
    done = pair.index in processed
    note = pair.note
    if pair.is_multi:
        note = (note + "；" if note else "") + f"编号有多组候选：{'、'.join(pair.candidates)}"
    return [
        pair.index,
        pair.confidence.label,
        pair.code or "—",
        pair.sa_copy_text(),
        pair.sa_principal or None,
        pair.sa_interest or None,
        pair.sa_receipt or None,
        sa_total,
        "\n".join(v.voucher_no for v in pair.zr_vouchers),
        abs(zr) if zr is not None else None,
        zr_v.date if zr_v else "",
        zr_v.text if zr_v else "",
        pair.diff(),
        note,
        "✓ 已处理" if done else "",
    ]


def _sheet_pairs(wb, result, processed):
    """「配对总览」：一对占「SA 凭证号条数」行。

    **只有「SA凭证号_粘贴」这一个单元格被拆开**，其余各列保持原来的一行
    （值只写在每块首行，副行留空）。
    """
    ws = wb.create_sheet("配对总览")
    header_col = _write_title(
        ws, "配对总览（一对一块 · 只拆 SA凭证号 这一个单元格）", ncols=len(PAIR_HEADERS),
        subtitle="用途：单对粘贴。**只有「SA凭证号_粘贴」被拆成一行一条**，其余各列仍是一行"
                 "（只写在每块的第一行）——拖选 SA 那几行复制即可。"
                 "同一编号一种底色、相邻编号不同色。要一次复制整组请看「分组总览」表。")
    _write_header(ws, header_col, PAIR_HEADERS)

    idx = {name: i for i, name in enumerate(PAIR_HEADERS)}
    rows = [_pair_row(p, processed) for p in result.pairs]
    head_of = {p.index: r for p, r in zip(result.pairs, rows)}
    row_idx = header_col + 1
    fills = _pair_fills(result)
    # ⚠️ 按「屏」遍历，而不是按 pairs 自己的顺序：pairs 的排序键含 min(zr_rows)，
    # 同一编号的多对**可能被别的编号隔开**。取色按**组键**（见 `_pair_fills`）——
    # 一屏不再等于一个编号组（「银行账文本重复」的对会被抽到最后一屏），
    # 所以同一编号的对即使分处两屏也是**同一个**底色。
    for screen in result.screens:
        for pair in screen.pairs:                    # 屏内保持原有的配对顺序
            fill = fills.get(pair.index, PAIR_CYCLE[0])
            head = head_of[pair.index]
            sa_lines = _lines(pair.sa_copy_text())
            done = pair.index in processed
            for i, sa_no in enumerate(sa_lines):
                # 副行只填 SA 凭证号，其余列留空——其他单元格「还是一行」
                values = list(head) if i == 0 else [""] * len(PAIR_HEADERS)
                values[idx["SA凭证号_粘贴"]] = sa_no
                cells = _styled_row(ws, row_idx, values, len(PAIR_HEADERS), fill=fill)
                if i == 0:
                    for c in cells:
                        c.border = _block_border(done)
                    # 差异列：高可信/保证金对不为 0 是真异常（红底）；仅本金对本来就未并入
                    # 利息行，差额属预期，只标橙字不标红底，免得满屏红反而看不出真问题。
                    diff_cell = cells[idx["差异"]]
                    if pair.diff() != 0:
                        if pair.confidence is Confidence.LOOSE:
                            diff_cell.font = WARN_FONT
                        else:
                            diff_cell.fill = _fill(DIFF_BAD_BG)
                            diff_cell.font = BAD_FONT
                    if pair.is_multi:
                        cells[idx["备注"]].font = WARN_FONT
                    if done:
                        cells[idx["处理状态"]].font = OK_FONT
                row_idx += 1

    _fit_columns(ws, PAIR_HEADERS, rows, cap=45)
    ws.column_dimensions[get_column_letter(PAIR_HEADERS.index("SA凭证号_粘贴") + 1)].width = 20
    ws.freeze_panes = ws.cell(row=header_col + 1, column=4)
    ws.auto_filter.ref = (f"A{header_col}:"
                          f"{get_column_letter(len(PAIR_HEADERS))}{row_idx - 1}")


def _sheet_screens(wb, result, processed):
    """「分组总览」：一屏一行，专门给「整组复制」用。

    与「配对总览」（逐对）分工不同：逐对表用于单对粘贴，本表用于一次复制整组的
    凭证号 / 金额。两张表的副标题都写明了用途，别拿错列。
    """
    ws = wb.create_sheet("分组总览")
    header_col = _write_title(
        ws, "分组总览（一屏一块 · 只拆 SA凭证号 这一个单元格）", ncols=len(GROUP_HEADERS),
        subtitle="一屏 = 一个编号组（或一个保证金同额组）＋ 末尾的「需核对」屏（银行账文本重复）。"
                 "**只有「SA凭证号_粘贴」被拆成一行一条**，其余各列仍是一行（只写在每块的"
                 "第一行）——拖选 SA 那几行复制，粘到网页就是逐条。同一编号一种底色；"
                 "「需核对」屏单独用浅橙色。")
    _write_header(ws, header_col, GROUP_HEADERS)

    idx = {name: i for i, name in enumerate(GROUP_HEADERS)}
    screens = result.screens
    sample = []
    fills = _pair_fills(result)
    row_idx = header_col + 1
    for screen in screens:
        sa_total = screen.sa_principal + screen.sa_interest + screen.sa_receipt
        summary = screen.confidence_summary()
        conf_text = "　".join(f"{c.label} {n}" for c, n in summary)
        if len(summary) == 1:
            conf_text = summary[0][0].label
        note = screen.note()
        if screen.is_multi_count:
            note = (note + "；" if note else "") + \
                f"多解 {screen.is_multi_count} 对：金额一致、编号组不可区分"
        head = [
            screen.order,
            {"code": "编号", "amount": "保证金同额"}.get(screen.kind, "需核对"),
            screen.code or (fmt_amount_display(screen.amount) if not screen.is_dup
                            else "文本重复"),
            conf_text,
            screen.pair_count,
            screen.is_multi_count or "",
            screen.sa_copy_text(),
            screen.sa_principal or None,
            screen.sa_interest or None,
            screen.sa_receipt or None,
            sa_total,
            screen.zr_copy_text(),
            screen.zr_no_copy_text(),
            screen.diff(),
            "✓ 已处理" if screen.is_done(processed) else "",
            note,
        ]
        sample.append(head)

        sa_lines = _lines(screen.sa_copy_text())
        zr_lines = _lines(screen.zr_copy_text())
        # 同一编号一种底色、相邻组不同色（需核对屏单独用浅橙，见 `_screen_fill`）
        fill = _screen_fill(screen, fills)
        done = screen.is_done(processed)
        # ZR 那两列仍是「一格多条」，靠首行行高撑开才显示得全；
        # 副行只有一条凭证号，用默认行高（整块才不至于高得没法看）。
        head_height = max(18, 15 * min(len(zr_lines), 30))

        for i, sa_no in enumerate(sa_lines):
            # 副行只填 SA 凭证号，其余列留空——其他单元格「还是一行」
            values = list(head) if i == 0 else [""] * len(GROUP_HEADERS)
            values[idx["SA凭证号_粘贴"]] = sa_no
            cells = _styled_row(ws, row_idx, values, len(GROUP_HEADERS), fill=fill)
            if i == 0:
                for name in ("SA凭证号_粘贴", "ZR金额_粘贴", "ZR凭证号_粘贴"):
                    cells[idx[name]].alignment = ALIGN_WRAP
                for c in cells:
                    c.border = _block_border(done)
                diff_cell = cells[idx["差异"]]
                if screen.diff() != 0 and not any(p.confidence is Confidence.LOOSE
                                                  for p in screen.pairs):
                    diff_cell.fill = _fill(DIFF_BAD_BG)
                    diff_cell.font = BAD_FONT
                if screen.is_multi_count:
                    cells[idx["多解数"]].font = WARN_FONT
                    cells[idx["备注"]].font = WARN_FONT
                if done:
                    cells[idx["处理状态"]].font = OK_FONT
                ws.row_dimensions[row_idx].height = head_height
            row_idx += 1

    _fit_columns(ws, GROUP_HEADERS, sample[:200], cap=42)
    ws.column_dimensions[get_column_letter(GROUP_HEADERS.index("编号/金额") + 1)].width = 20
    ws.freeze_panes = ws.cell(row=header_col + 1, column=4)
    ws.auto_filter.ref = f"A{header_col}:{get_column_letter(len(GROUP_HEADERS))}{row_idx - 1}"


EXTRA_HEADERS = ["屏号", "配对序号", "可信度", "角色", "对手方凭证号", "对手方金额",
                 "处理状态", "备注"]


def _sheet_raw(wb, result, processed):
    ws = wb.create_sheet("原始数据_带配对标记")
    headers = list(result.headers) + EXTRA_HEADERS
    header_col = _write_title(ws, "原始数据（带配对标记）", ncols=len(headers),
                              subtitle="**同一个编号组的企业账/银行账凭证使用同一种底纹色**"
                                       "（末尾「需核对」屏的对用浅橙色）；"
                                       "灰色为未匹配行；已处理的屏在「屏号」列加粗色条")
    _write_header(ws, header_col, headers)
    fills = _pair_fills(result)

    # 行号 → 配对 / 屏 信息
    sa_role, zr_role = {}, {}
    pair_of_sa, pair_of_zr = {}, {}
    for pair in result.pairs:
        for d in pair.sa_details:
            sa_role[d.voucher.excel_row] = d.role.label
            pair_of_sa[d.voucher.excel_row] = pair
        for v in pair.zr_vouchers:
            zr_role[v.excel_row] = "银行账-结息" if "结息" in v.text else "银行账-保证金"
            pair_of_zr[v.excel_row] = pair
    reasons = {u.voucher.excel_row: u.reason
               for u in result.unmatched_sa + result.unmatched_zr}

    row_idx = header_col + 1
    for v in sorted(result.sa + result.zr, key=lambda x: x.excel_row):
        pair = pair_of_sa.get(v.excel_row) or pair_of_zr.get(v.excel_row)
        if pair is not None:
            screen = result.screen_of(pair.index)
            # 取色键 = 这一对所属的**编号组**（不是屏号：文本重复的对会被抽到「需核对」屏，
            # 那样同一编号就会出现两种底色，见 `_pair_fills`）
            fill = fills.get(pair.index, "FFFFFF") if screen else "FFFFFF"
            role = sa_role.get(v.excel_row) or zr_role.get(v.excel_row, "")
            if pair.zr_vouchers and v.kind == "SA":
                other = "\n".join(x.voucher_no for x in pair.zr_vouchers)
                other_amount = abs(pair.zr_amount() or Decimal("0"))
            elif v.kind == "ZR":
                other = "\n".join(d.voucher.voucher_no for d in pair.sa_details)
                other_amount = pair.sa_principal + pair.sa_interest + pair.sa_receipt
            else:
                other, other_amount = "", None
            done = screen.is_done(processed) if screen else False
            extra = [screen.order if screen else "", pair.index, pair.confidence.label,
                     role, other, other_amount or None,
                     "✓ 已处理" if done else "", pair.note]
        else:
            fill = UNMATCHED_BG
            extra = ["", "", "未匹配", "", "", None, "", reasons.get(v.excel_row, "")]

        cells = _styled_row(ws, row_idx, list(v.raw) + extra, len(headers), fill=fill)
        if pair is None:
            cells[len(headers) - 1].font = WARN_FONT
        elif screen and screen.is_done(processed):
            cells[len(result.headers)].font = OK_FONT       # 「屏号」列
            cells[len(result.headers)].border = Border(left=LEFT_ACCENT, right=THIN,
                                                      top=THIN, bottom=THIN)
        row_idx += 1

    _fit_columns(ws, headers, [list(v.raw) for v in (result.sa + result.zr)[:200]], cap=45)
    ws.freeze_panes = ws.cell(row=header_col + 1, column=1)
    ws.auto_filter.ref = f"A{header_col}:{get_column_letter(len(headers))}{row_idx - 1}"


UNMATCHED_HEADERS = ["侧别", "凭证编号", "凭证类型", "记账日期", "金额", "文本", "摘要", "未匹配原因"]


def _sheet_unmatched(wb, result):
    ws = wb.create_sheet("未匹配清单")
    header_col = _write_title(ws, "未匹配清单", ncols=len(UNMATCHED_HEADERS),
                              subtitle="这些凭证在当前文件里找不到对手方——源表是部分快照，"
                                       "属于正常现象，不做臆造匹配")
    _write_header(ws, header_col, UNMATCHED_HEADERS)

    items = list(result.unmatched_sa) + list(result.unmatched_zr)
    items.sort(key=lambda u: (u.voucher.kind, -abs(u.voucher.amount or Decimal("0"))))

    row_idx = header_col + 1
    for u in items:
        v = u.voucher
        values = [v.side_label, v.voucher_no, v.vtype, v.date, v.amount, v.text,
                  v.abstract, u.reason]
        cells = _styled_row(ws, row_idx, values, len(UNMATCHED_HEADERS),
                            fill=UNMATCHED_BG)
        cells[-1].font = WARN_FONT
        row_idx += 1

    _fit_columns(ws, UNMATCHED_HEADERS, [[u.voucher.side_label, u.voucher.voucher_no,
                                          u.voucher.vtype, u.voucher.date, "",
                                          u.voucher.text, u.voucher.abstract, u.reason]
                                         for u in items[:200]], cap=50)
    ws.freeze_panes = ws.cell(row=header_col + 1, column=1)
    ws.auto_filter.ref = f"A{header_col}:{get_column_letter(len(UNMATCHED_HEADERS))}{row_idx - 1}"


MATRIX_HEADERS = ["屏号", "对号", "可信度", "编号", "角色", "凭证编号", "金额", "文本", "摘要/结息"]


def _sheet_matrix(wb, result, processed):
    ws = wb.create_sheet("全部凭证_矩阵视图")
    header_col = _write_title(ws, "全部凭证 · 矩阵视图", ncols=len(MATRIX_HEADERS),
                              subtitle="每一屏竖着摆成一块（同一编号组的各对连在一起）："
                                       "先企业账明细、后银行账，屏与屏之间空一行；"
                                       "末尾「需核对」屏用浅橙色")
    _write_header(ws, header_col, MATRIX_HEADERS)
    fills = _pair_fills(result)

    row_idx = header_col + 1
    for screen in result.screens:
        fill = _screen_fill(screen, fills)
        done = screen.is_done(processed)
        for pair in screen.pairs:
            for d in pair.sa_details:
                v = d.voucher
                values = [screen.order, pair.index, pair.confidence.label, pair.code or "—",
                          d.role.label, v.voucher_no, v.amount, v.text, v.abstract]
                cells = _styled_row(ws, row_idx, values, len(MATRIX_HEADERS), fill=fill)
                if done:
                    cells[0].border = Border(left=LEFT_ACCENT, right=THIN, top=THIN, bottom=THIN)
                row_idx += 1
            for v in pair.zr_vouchers:
                role = "银行账-结息" if "结息" in v.text else "银行账-保证金"
                values = [screen.order, pair.index, pair.confidence.label, pair.code or "—",
                          role, v.voucher_no, v.amount, v.text, v.abstract]
                cells = _styled_row(ws, row_idx, values, len(MATRIX_HEADERS), fill=fill)
                if done:
                    cells[0].border = Border(left=LEFT_ACCENT, right=THIN, top=THIN, bottom=THIN)
                row_idx += 1
        row_idx += 1  # 屏间空行

    _fit_columns(ws, MATRIX_HEADERS,
                 [["", "", "", "", "", "", "", v.text, v.abstract]
                  for v in (result.sa + result.zr)[:200]], cap=50)
    ws.freeze_panes = ws.cell(row=header_col + 1, column=1)


# --------------------------------------------------------------------------- #

def export(result, path, processed=None):
    """把匹配结果写成一份直观的 xlsx，返回写入的绝对路径。"""
    processed = set(processed or ())
    wb = Workbook()
    wb.remove(wb.active)          # 去掉默认空白表，五张表按顺序自己建

    _sheet_summary(wb, result, processed)
    _sheet_pairs(wb, result, processed)
    _sheet_screens(wb, result, processed)
    _sheet_raw(wb, result, processed)
    _sheet_unmatched(wb, result)
    _sheet_matrix(wb, result, processed)

    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    wb.save(path)
    return path


def default_path(result, outdir):
    """默认文件名：清账配对结果_<源文件名去扩展名>_<时间戳>.xlsx"""
    stem = os.path.splitext(os.path.basename(result.source_path))[0]
    return os.path.join(outdir, f"清账配对结果_{stem}_{datetime.now():%Y%m%d_%H%M}.xlsx")
