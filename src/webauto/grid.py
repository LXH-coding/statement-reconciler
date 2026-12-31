# -*- coding: utf-8 -*-
"""结果表格的读取、「按对逐行勾选」与「表尾金额对账」的**纯逻辑**。

为什么不能用表头「全选」（2026-10-12 血的教训，真清掉了一批）
--------------------------------------------------------------
网页的「文本」筛选**不是精确筛选，是值集合匹配**：把一批 10 条文本粘进去，
实际语义是「文本 ∈ 这 10 个值」。这批文本去重后只有 3 个值 → 命中 44（快照）/
34（实时）条，与本批 10 条完全不等；网页又按自己的顺序排，所以点表头「全选」
勾到的是**结果页首**那一页。

实测后果：勾中并清掉了第 11、13~21 对（合计 2,100,639.16），
而不是本来要清的第 1-10 对（合计 7,835,097.36）。

所以本模块给出两道锁，都在点「清账」之前 —— **2026-10-13 起只有第 2 道是硬闸门**：

1. `match_rows()` —— 按 **（凭证编号 + 金额）** 定位本批的每一行。**现在只用于诊断**
   （日志里告诉你"本批定位到几条"），**不再中止流程** —— 实测它会因为"分页只渲染
   当前页"而大面积"找不到"，那是正常的，不代表结果集错了；
2. `verify_amounts()` —— 用表尾「计算结果」对账：企业账 == 本批 SA 合计、
   银行账 == 本批 ZR 合计、未分配 == 已分配。**这是唯一硬判据**（用户 2026-10-13 明确：
   「只要点查询+全选后，网页底部的数字能正负匹配、对应本批、配平就可以」）。

结果集真的跑偏（混进本批以外的行）时，第 2 道一定对不上 —— 因为企业账/银行账
是"当前勾选"的合计，多勾少勾都会露出来。

⚠️ 行键必须**带金额**：凭证编号在这张表里**不唯一**。
实测 SA `0100048467` 有 `-263.50` 与 `-172.00` 两条；
ZR `4810000383` 有 `-17587.15` / `-377253.30` / `+102862.27` 三条。
只按凭证编号勾，必然勾错行。

⚠️ 勾选格本身的 UIA 枚举不到（Chromium 把 Element UI 的 span 复选框暴露成内部
视图类，没有 CheckBox 元素）；但**表头「状态」是一个可读 name 的 DataItem**，
勾选列就是它左边紧邻的同一行那个**窄格子**（实测宽 14~44px）—— 表体每一行同构，
所以「行内勾选格」用同一个规则就能算出来（见 `check_cell`）。
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import NamedTuple, Optional

# 同一行的 y 容差（单元格上下有内边距，同一行的 y 不会完全相等）
ROW_Y_TOL = 7

# 「状态」表头左侧那个勾选格的宽度区间（实测 14~44，留一点余量）
CHECK_MIN_W = 12
CHECK_MAX_W = 46
# 勾选格右缘与「状态」格左缘之间的最大间隙（实测紧贴，留一点余量）
CHECK_MAX_GAP = 14
# 候选都找不到时的推算点：勾选格中心在「状态」格左缘往左 14px（实测值）
CHECK_FALLBACK_DX = 14
# 左右两张表的分界：右表「状态」格左缘再往左这么多，就是右表的左边界
TABLE_SPLIT_MARGIN = 40

# 金额单元格：**必须带两位小数** —— 这样才不会把 10 位的凭证编号、
# 序号、日期误判成金额（实测凭证编号 0100048307 是纯数字）。
# ⚠️ 负号要允许：银行账那一列显示的是负数（实测 -17,587.15）。
MONEY_RE = re.compile(r"^-?[\d,]+(?:\.\d{1,2})?$")

# 分页条的「共 N 条」：**只作诊断线索**（说明结果集规模），不再作为中止依据 ——
# 2026-10-13 用户定了判据：唯一硬闸门是表尾「计算结果」（见 verify_amounts）。
# ⚠️ 用 `.search()` 而不是 `.match()`：实测 Element UI 有时把「共 36 条」与相邻文字
#    渲染进同一个 Text 元素，全串匹配会一个都读不到（那样诊断信息就成了"读不到"）。
TOTAL_RE = re.compile(r"共\s*([\d,]+)\s*条")

# 表尾「计算结果」的四个数。标签与数字可能是同一个元素（"未分配的2100639.16"），
# 也可能是两个相邻元素，所以中间允许少量非数字字符。
FOOTER_KEYS = ("unallocated", "allocated", "enterprise", "bank")
FOOTER_LABELS = {"unallocated": "未分配", "allocated": "已分配",
                 "enterprise": "企业账", "bank": "银行账"}
_FOOTER_RES = {
    key: re.compile(r"%s[^0-9]{0,8}([\d,]+(?:\.\d{1,2})?)" % label)
    for key, label in FOOTER_LABELS.items()
}


class Cell(NamedTuple):
    """表格里的一个单元格。`element` 只用于点击，纯逻辑测试里可以是 None。"""

    rect: tuple
    name: str = ""
    element: object = None

    @property
    def cx(self):
        return self.rect[0] + self.rect[2] / 2.0

    @property
    def cy(self):
        return self.rect[1] + self.rect[3] / 2.0

    def money(self) -> Optional[Decimal]:
        """这个格子的文本是不是金额；是就返回 Decimal，否则 None。"""
        return to_money(self.name)


# --------------------------------------------------------------------------- #
# 取值
# --------------------------------------------------------------------------- #
def norm(text) -> str:
    """比较用的规范化：去掉各种空白与零宽字符（UIA 的 name 里混过它们）。"""
    t = "" if text is None else str(text)
    for ch in ("\u200b", "\ufeff", "\r", "\n", "\t", "\u00a0"):
        t = t.replace(ch, "")
    return t.strip()


def to_money(text) -> Optional[Decimal]:
    """把 "953,788.04" / "-2,000.00" 解析成 Decimal；不像金额返回 None。"""
    t = norm(text)
    if not t or not MONEY_RE.match(t):
        return None
    if "." not in t:
        return None                      # 纯整数（凭证编号/序号/页码）不算金额
    try:
        return Decimal(t.replace(",", ""))
    except InvalidOperation:
        return None


def money_equal(a, b, tol=Decimal("0.005")) -> bool:
    """金额判等：一律 Decimal + 容差（与 engine.eq 同一个口径）。"""
    if a is None or b is None:
        return False
    return abs(Decimal(a) - Decimal(b)) <= tol


# --------------------------------------------------------------------------- #
# 表格结构
# --------------------------------------------------------------------------- #
def group_rows(cells, y_tol=ROW_Y_TOL):
    """把单元格按 y 分成「行」，行内按 x 排序。

    返回 `[[Cell, ...], ...]`，行自上而下。
    """
    out = []
    for cell in sorted(cells, key=lambda c: (c.cy, c.cx)):
        if out and abs(cell.cy - out[-1][0].cy) <= y_tol:
            out[-1].append(cell)
        else:
            out.append([cell])
    for row in out:
        row.sort(key=lambda c: c.cx)
    return out


def split_tables(cells, heads):
    """按左右两张「状态」表头把单元格分成两堆。

    `heads` 是该侧「状态」表头的矩形列表（可 1 个 = 页面上只有一张表）。
    分界取**右表「状态」左缘再往左 `TABLE_SPLIT_MARGIN`** ——
    不能用两张表的 x 中点：左表有 8 列，它的「文本」列会右移到中点以右，
    用中点会把左表的列错划给右表。
    """
    if not heads:
        return {"left": list(cells), "right": []}
    if len(heads) == 1:
        # 页面上只有一张表：不做分界，否则会把「状态」列右边的整张表切掉
        return {"left": list(cells), "right": []}
    xs = sorted(h[0] for h in heads)
    boundary = xs[-1] - TABLE_SPLIT_MARGIN
    left = [c for c in cells if c.cx < boundary]
    right = [c for c in cells if c.cx >= boundary]
    return {"left": left, "right": right}


def body_rows(cells, head):
    """去掉表头那一行，剩下的按行分组。"""
    if head is None:
        return group_rows(cells)
    top = head[1] + head[3] - 4          # 表头自身及以上的都不算表体
    return group_rows([c for c in cells if c.cy > top])


def data_rows(rows):
    """只留「像数据行」的行：行内至少有一个金额格，**且不是表尾那一行**。

    ⚠️ 表尾「计算结果：未分配 [0.00] 已分配 [0.00] 企业账 [0.00] 银行账 [0]」那一行
    也在表格的 x 范围里、y 又在表头之下（实测 y≈1369），而且还带 4 个金额格 ——
    会被当成一行数据混进来（探针里实测过）。靠"含未分配/企业账这类标签"把它排掉，
    别用 magic number 的 y 阈值（窗口大小一变就不准了）。

    顺带把页面上的分页条（「共 34 条」「10条/页」「前往 N 页」）与「当前选 N 条」
    这类标签行也滤掉 —— 它们没有金额格。
    """
    labels = set(FOOTER_LABELS.values())
    out = []
    for row in rows:
        if any(norm(c.name) in labels for c in row):
            continue
        if any(c.money() is not None for c in row):
            out.append(row)
    return out


def describe_row(row, limit=4):
    """一行的人类可读摘要（定位失败时打进日志，一次就能看出问题在哪）。"""
    parts = ["%s" % norm(c.name)[:22] for c in row if norm(c.name)]
    return " ｜ ".join(parts[:limit])


# --------------------------------------------------------------------------- #
# 按对定位
# --------------------------------------------------------------------------- #
def _voucher_in(row, voucher):
    want = norm(voucher).upper()
    if not want:
        return False
    for c in row:
        got = norm(c.name).upper()
        if got == want:
            return True
    return False


def _amount_in(row, amount):
    if amount is None:
        return False
    want = abs(Decimal(amount))
    for c in row:
        m = c.money()
        if m is not None and money_equal(abs(m), want):
            return True
    return False


def _text_in(row, sample):
    """行的某个格子里**包含**这段文本样本（取样本前 40 字，避免全串比对）。"""
    probe = norm(sample).upper()[:40]
    if len(probe) < 6:
        return False
    for c in row:
        got = norm(c.name).upper()
        if got and probe in got:
            return True
    return False


def _unpack(key):
    if len(key) >= 3:
        return key[0], key[1], key[2]
    return key[0], key[1], ""


def match_rows(rows, keys):
    """在结果表的行里，为本批每一条定位对应行。

    `keys`：`[(凭证编号, 金额[, 文本样本]), ...]`（金额用绝对值比对，页面可能带负号）。

    三级匹配，**先严后宽**，且都只认「未认领」的行：
        ① 凭证编号 + 金额（唯一可靠）
        ② 凭证编号在未认领行里**只出现一次** → 允许只看凭证号
           （页面金额列读不出来时的兜底；不唯一就宁可判"找不到"，不猜）
        ③ 文本样本在未认领行里只命中一次 → 允许只看文本
           （凭证号列读不出来时的兜底）

    返回 `(matched, missing)`：
        matched: `[(key_index, row_index, how)]`
        missing: `[key_index, ...]`
    一行只会被认领一次（同一凭证号的多行靠金额区分）。
    """
    used = set()
    matched, missing = [], []
    for ki, key in enumerate(keys):
        voucher, amount, sample = _unpack(key)
        hit = None
        # ① 双证齐全
        for ri, row in enumerate(rows):
            if ri not in used and _voucher_in(row, voucher) and _amount_in(row, amount):
                hit = (ri, "凭证号+金额")
                break
        # ② 只看凭证号，但必须唯一
        if hit is None:
            cands = [ri for ri, row in enumerate(rows)
                     if ri not in used and _voucher_in(row, voucher)]
            if len(cands) == 1:
                hit = (cands[0], "仅凭证号")
        # ③ 只看文本样本，同样必须唯一
        if hit is None and sample:
            cands = [ri for ri, row in enumerate(rows)
                     if ri not in used and _text_in(row, sample)]
            if len(cands) == 1:
                hit = (cands[0], "仅文本")
        if hit is None:
            missing.append(ki)
        else:
            used.add(hit[0])
            matched.append((ki, hit[0], hit[1]))
    return matched, missing


# --------------------------------------------------------------------------- #
# 表尾金额对账
# --------------------------------------------------------------------------- #
# ⚠️ 实测（2026-10-13 探针读到的真实页面）：标签与数字是**各自独立的元素**，
#    形如 `[0.00] 已分配的 [0] 企业账 [0] 银行账`，而且枚举顺序里四个数字
#    排在五个文字之前（数字那一行的 y 比标签小 1px）。所以**不能**把它们拼成
#    一串再去正则抠 —— 拼出来是 «0.000.0000计算结果:未分配的已分配的企业账银行账»，
#    一个数都读不到。必须**按位置配对**：标签右边、同一视觉行、最近的那个数。
FOOTER_LINE_TOL = 16            # 同一视觉行的 y 容差
FOOTER_X_TOL = 3               # 数字必须在标签右缘之外这么多
FOOTER_NUM_RE = re.compile(r"^-?[\d,]+(?:\.\d{1,2})?$")


def _as_cells(items):
    """把入参统一成 `[(rect 或 None, name)]` —— 兼容「字符串列表」的老形态。"""
    out = []
    for it in items:
        if (isinstance(it, (tuple, list)) and len(it) == 2
                and isinstance(it[0], (tuple, list))):
            out.append((tuple(it[0]), norm(it[1])))
        else:
            out.append((None, norm(it)))
    return out


def _footer_by_position(items, line_tol=FOOTER_LINE_TOL):
    """按「标签 → 右边同一行最近的那个数」配对。读不齐返回 {}。"""
    labels, numbers = [], []
    for rect, name in items:
        if rect is None or not name:
            continue
        hit = next((k for k, lab in FOOTER_LABELS.items()
                    if name == lab or name.startswith(lab)), None)
        if hit:
            labels.append((rect, hit))
            continue
        if FOOTER_NUM_RE.match(name):
            try:
                numbers.append((rect, Decimal(name.replace(",", ""))))
            except InvalidOperation:
                pass
    if not labels or not numbers:
        return {}
    out = {}
    for lrect, key in labels:
        ly = lrect[1] + lrect[3] / 2.0
        same_row = [n for n in numbers
                    if abs((n[0][1] + n[0][3] / 2.0) - ly) <= line_tol]
        # 数字在标签**右边**（实测形态）：取横向最靠近标签右缘的那个
        after = [n for n in same_row
                 if n[0][0] >= lrect[0] + lrect[2] - FOOTER_X_TOL]
        # 方向反过来（数字排在标签左边）也认：取最靠近标签左缘的那个
        before = [n for n in same_row
                  if n[0][0] + n[0][2] <= lrect[0] + FOOTER_X_TOL]
        if after:
            out[key] = min(after, key=lambda n: n[0][0])[1]
        elif before:
            out[key] = max(before, key=lambda n: n[0][0])[1]
    return out


def _footer_by_text(items):
    """退回按文本抠数：标签与数字**粘在同一个元素里**时（"未分配的2100639.16"）。"""
    blob = "".join(name for _r, name in items if name)
    out = {}
    for key in FOOTER_KEYS:
        m = _FOOTER_RES[key].search(blob)
        if not m:
            continue
        raw = m.group(1).rstrip(".")
        if not raw:
            continue
        try:
            out[key] = Decimal(raw.replace(",", ""))
        except InvalidOperation:
            continue
    return out


def parse_footer(items, line_tol=FOOTER_LINE_TOL):
    """读页面底部「计算结果」的四个数（未分配 / 已分配 / 企业账 / 银行账）。

    `items` 两种形态都吃：
      - `[(rect, name), ...]`（**首选**，探针给的就是这个）→ 先按位置配对；
      - `["未分配的2100639.16", ...]`（粘连形态）→ 退回按文本正则抠。

    返回 `{key: Decimal}`；**读不到的键直接缺省** —— 缺省就是不许点清账。
    """
    cells = _as_cells(items)
    if all(rect is not None for rect, _n in cells):
        out = _footer_by_position(cells, line_tol)
        if all(k in out for k in FOOTER_KEYS):
            return out
    return _footer_by_text(cells)


def in_view(rect, win_rect, top_margin=30, bottom_margin=6):
    """这个矩形是不是落在**窗口可视区**里（上下各留一点余量）。

    用途：判断弹窗里的按钮是不是被撑到可视区外面了。真到那一步，按它的坐标点击
    等于点在窗口外 —— 表现成"点了确认但没反应"。
    实测场景（2026-10-13）：批量粘贴的值一多，弹窗被撑得比窗口还高，
    「确认」跑到可视区之外，整批就卡在"弹窗关不掉"。
    """
    if not rect or not win_rect or len(rect) < 4 or len(win_rect) < 4:
        return False
    cx = rect[0] + rect[2] / 2.0
    cy = rect[1] + rect[3] / 2.0
    return (win_rect[1] + top_margin <= cy <= win_rect[1] + win_rect[3] - bottom_margin
            and win_rect[0] <= cx <= win_rect[0] + win_rect[2])


def fmt(value) -> str:
    return "—" if value is None else f"{Decimal(value):,.2f}"


def verify_amounts(footer, sa_total, zr_total, tol=Decimal("0.005")):
    """点「清账」之前的**金额闸门** —— 现在也是**唯一的硬判据**。

    用户 2026-10-13 定的口径：「只要点查询+全选后，网页底部的数字能正负匹配、
    对应本批、配平就可以」。翻成代码就是三条，缺一不可：

        企业账 == 本批 SA 合计　·　银行账 == 本批 ZR 合计　·　企业账 ↔ 银行账 正负匹配
        　·　未分配 == 已分配（配平）

    ⚠️ **一律按绝对值比对**（2026-10-13 实测踩过）：页面表尾的「银行账」是**带负号**的
    —— 实测一次两边都查对、全选也正确的运行里，表尾是
    `企业账 2,114,376.50　银行账 -2,114,376.50`，而我拿 `abs(ZR合计)=+2,114,376.50`
    去比，被判成"差 -4,228,753.00"当场中止。页面上那两列是**借贷两方**，
    符号天然相反，比对必须取绝对值（差多少仍然照实打印）。

    返回 `(ok, lines)`，`lines` 是要打进日志的说明（永远给出期望值与实际值，
    这样出问题时一眼能看出差在哪）。
    """
    missing = [FOOTER_LABELS[k] for k in FOOTER_KEYS if k not in footer]
    if missing:
        return False, [
            "表尾「计算结果」读数不完整（缺 %s）—— 读不到就不许点清账，已中止。" % "、".join(missing),
            "请确认页面底部那条「计算结果：未分配… 已分配… 企业账… 银行账…」可见，"
            "必要时把窗口调大或缩小页面缩放后重试。",
        ]

    lines = []
    ok = True

    def cmp(name, raw, want):
        nonlocal ok
        got, target = abs(Decimal(raw)), abs(Decimal(want))
        good = money_equal(got, target, tol)
        ok = ok and good
        note = ("" if Decimal(raw) == got
                else "（页面显示 %s，按绝对值比对）" % fmt(raw))
        lines.append("%s %s = %s（本批应为 %s%s）%s"
                     % ("✅" if good else "✗", name, fmt(got), fmt(target),
                        "" if good else "，差 %s" % fmt(got - target), note))

    cmp("企业账", footer["enterprise"], sa_total)
    cmp("银行账", footer["bank"], zr_total)

    # 正负匹配：页面这两列是借贷两方，符号天然相反，绝对值必须相等（= 两边配平）
    e_got, b_got = abs(Decimal(footer["enterprise"])), abs(Decimal(footer["bank"]))
    face = money_equal(e_got, b_got, tol)
    ok = ok and face
    lines.append("%s 企业账 %s ↔ 银行账 %s —— %s"
                 % ("✅" if face else "✗", fmt(footer["enterprise"]),
                    fmt(footer["bank"]),
                    "正负相抵、两边配平" if face
                    else "正负不匹配，差 %s" % fmt(e_got - b_got)))

    same = money_equal(abs(footer["unallocated"]), abs(footer["allocated"]), tol)
    ok = ok and same
    lines.append("%s 未分配 %s == 已分配 %s%s"
                 % ("✅" if same else "✗", fmt(footer["unallocated"]),
                    fmt(footer["allocated"]), "" if same else "（页面上的勾选不自洽）"))
    return ok, lines
