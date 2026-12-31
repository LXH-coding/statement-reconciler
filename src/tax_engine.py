# -*- coding: utf-8 -*-
"""税金对账清账：读**两个**文件，按「凭证号 → 税单号 → ZR」三层匹配。

用户 2026-10-19 定的口径：

1. **税金明细账**（如 `税金1019.XLSX`）
   - 行金额按「借贷」定符号：**借正贷负**（红字行金额本身为负时，乘方向后保留冲销方向）。
   - 先按 `凭证编号` 透视；同一凭证下再按 `凭证行项目摘要` 里的**税单号**聚合，
     得到「一张税单的净额 = Σ带符号行金额」。
2. **司库待清账**（如 `清账管理全部导出 (9).xlsx`）
   - SA 凭证号首位多一个 `0`：去掉这一个 0 后与税金明细账的 `凭证编号` 关联。
   - `|SA 金额| == 该凭证下所有税单净额之和`。
   - ZR 文本里含「税单号为…」：按税单号把 ZR 行挂到对应 SA 下。
     ⚠️ 「摘要」**不是**直接拿去和 ZR 文本比字符串 —— 摘要（`…预缴税金3451…`）与 ZR
     文本（`流水号_TIPS扣国地税，税单号为3451…_…_账号`）原文并不相同（实测同批 0 条相等）。
     摘要提供的是**税单号 + 该税单的科目/税种拆分**，真正对上 ZR 的键是那串 18 位税单号；
     金额再做第二道校验（税单净额 == ZR 金额）。
3. 于是一个 SA 可以对应**多条 ZR**（一张税单一条 ZR；同一税单若有多行则都收进来）。

纯逻辑模块：不 import GUI，金额一律 Decimal，输出显式排序，保证同输入同结果。
"""
from __future__ import annotations

import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Optional

import excel_reader
from models import TOL, Unmatched, Voucher
from textutil import one_line

# 税单号：实测两个文件里**统一 18 位**（ZR 侧 229 条全是 18 位；摘要侧 1468 行末尾 18 位）。
# ZR 文本里写成「税单号为 342…」；摘要里没有这个前缀，只是把号**贴在末尾**。
_TICKET_RE = re.compile(r"(\d{15,})")
_TICKET_18 = re.compile(r"(\d{18})")
_TICKET_TAIL = re.compile(r"(\d{18})\s*$")
_TIPS_RE = re.compile(r"税单号(?:为|是|[:：])?\s*(\d{10,})")


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    return str(value).strip()


def _decimal(value) -> Optional[Decimal]:
    t = _text(value).replace(",", "").replace("，", "").replace("¥", "").replace("￥", "")
    if not t:
        return None
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


def normalize_voucher(value) -> str:
    """凭证号归一：去空白；去掉首位多出来的 0（SA 侧会多一个 0）。

    税金明细账里的凭证号是 8/9/10 位、没有前导 0；司库 SA 是 10 位、首位多一个 0。
    统一 `lstrip("0")` 后两边就能对上。全部是 0 的极端值保留 "0"。
    """
    s = _text(value)
    s = s.lstrip("0")
    return s or "0"


def extract_ticket(text, *, strict_tips=False, prefer_last=False) -> str:
    """从文本里提取税单号。

    ⚠️ 摘要与 ZR 文本**不是原文一致**（实测同一批 246 条 ZR，与 3780 行摘要精确相等 0 条）：
    - 摘要：`报六分公司西林县预缴税金6202000000000000003` —— 号**贴在末尾**，没有前缀；
    - ZR  ：`1000000194516_TIPS扣国地税，税单号为6202000000000000002_…_账号`
      —— 号前面有「税单号为」，但整串是银行流水文本。

    两边唯一稳定的公共键就是这个 18 位税单号，所以按它关联，不按文本相等：

    - ZR（`strict_tips=True`）：**只认**「税单号为…」。绝不退回"任意长数字" —— ZR 文本里
      还有 13 位流水号、19 位银行账号，松匹配会把它们当税单号。
    - 摘要（`prefer_last=True`）：先认「税单号…」，再取**末尾 18 位**；都没有才退回
      最后一个 15+ 位数字（兼容别的账套写法）。
      （本账套 1468 行是「末尾 18 位」，2312 行完全不含长数字，没有中间/多段长数字的情况，
      所以"末尾 18 位"不会误抓发票号。）
    """
    s = one_line(text)
    if strict_tips:
        m = _TIPS_RE.search(s)
        return m.group(1) if m else ""
    m = _TIPS_RE.search(s)
    if m:
        return m.group(1)
    if prefer_last:
        m = _TICKET_TAIL.search(s)
        if m:
            return m.group(1)
        found = _TICKET_RE.findall(s)
        return found[-1] if found else ""
    m = _TICKET_18.search(s)
    if m:
        return m.group(1)
    m = _TICKET_RE.search(s)
    return m.group(1) if m else ""


# --------------------------------------------------------------------------- #
# 数据模型
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class TaxLine:
    """税金明细账的一行（已按借贷定好符号）。"""

    excel_row: int
    voucher_no: str
    line_no: str
    debit_credit: str
    amount: Decimal
    signed_amount: Decimal
    summary: str
    ticket: str
    account: str


@dataclass(frozen=True)
class TaxTicket:
    """同一凭证下、同一税单号的一组明细行。"""

    ticket: str
    lines: tuple
    amount: Decimal                 # Σ signed_amount
    summaries: tuple
    first_row: int


@dataclass(frozen=True)
class TaxGroup:
    """一个税金凭证（按凭证编号透视后的结果）。"""

    voucher_no: str
    lines: tuple
    tickets: tuple
    total: Decimal                  # Σ 所有行 signed_amount
    first_row: int

    @property
    def ticket_count(self) -> int:
        return sum(1 for t in self.tickets if t.ticket)

    @property
    def no_ticket_lines(self) -> tuple:
        return tuple(x for x in self.lines if not x.ticket)


@dataclass(frozen=True)
class TaxPair:
    """一对税金配对：**一条 SA ↔ 一条或多条 ZR**。

    末端提供 `.sa_vouchers` / `.sa_lines()` / `.zr_lines()`，让 PairPage、复制按钮、
    网页载荷共用同一套取值（与 BalancePair 的接口对齐）。
    """

    index: int
    sa: Voucher
    zr_vouchers: tuple
    group: TaxGroup
    note: str = ""
    warn: bool = False
    zr_text_n: int = 1

    @property
    def sa_vouchers(self) -> tuple:
        return (self.sa,)

    @property
    def zr(self) -> Voucher:
        """首条 ZR —— 给只认单条的下游用；税金页自己的右侧拆行会遍历 zr_vouchers。"""
        return self.zr_vouchers[0]

    @property
    def kind(self) -> str:
        return "税金"

    @property
    def sa_text(self) -> str:
        return one_line(self.sa.text)

    @property
    def zr_text(self) -> str:
        return one_line(self.zr_vouchers[0].text) if self.zr_vouchers else ""

    @property
    def zr_amount(self) -> Decimal:
        return sum((abs(v.amount) for v in self.zr_vouchers if v.amount is not None),
                   Decimal("0"))

    def sa_lines(self) -> list:
        return [self.sa.voucher_no] if self.sa.voucher_no else []

    def zr_lines(self) -> list:
        return [one_line(v.text) for v in self.zr_vouchers if one_line(v.text)]

    def diff(self) -> Decimal:
        amount = abs(self.sa.amount) if self.sa.amount is not None else Decimal("0")
        return amount - self.zr_amount

    @property
    def sa_rows(self) -> tuple:
        return (self.sa.excel_row,)

    @property
    def zr_rows(self) -> tuple:
        return tuple(v.excel_row for v in self.zr_vouchers)


@dataclass
class TaxResult:
    """税金模式的分析结果（与 PairPage / 统计 / 未匹配页的接口对齐）。"""

    source_path: str = ""           # 司库待清账文件（截图目录也按它放）
    source_mtime: float = 0.0
    tax_path: str = ""              # 税金明细账文件
    tax_mtime: float = 0.0
    headers: list = field(default_factory=list)
    sheet_name: str = ""
    tax_sheet: str = ""
    sa: list = field(default_factory=list)
    zr: list = field(default_factory=list)
    tax_lines: list = field(default_factory=list)
    tax_groups: dict = field(default_factory=dict)
    pairs: list = field(default_factory=list)
    unmatched_sa: list = field(default_factory=list)
    unmatched_zr: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# 读表
# --------------------------------------------------------------------------- #

def _pick_sheet(sheets, required):
    """多 sheet 时选「命中必需列最多、行数最多」的那张。"""
    def score(sh):
        headers = sh["headers"]
        hits = sum(1 for name in required
                   if any(name == h or (name and name in h) for h in headers))
        return (hits, len(sh["rows"]))

    return max(sheets, key=score)


def _index(headers, *names):
    """按列名找下标：先精确，再包含。找不到返回 None。"""
    for name in names:
        for i, h in enumerate(headers):
            if h == name:
                return i
    for name in names:
        for i, h in enumerate(headers):
            if name and name in h:
                return i
    return None


def _need(headers, path, *names):
    idx = _index(headers, *names)
    if idx is None:
        raise ValueError("%s 缺少列：%s\n实际列：%s"
                         % (os.path.basename(path), " / ".join(names),
                            "、".join(h for h in headers if h)))
    return idx


def _read_tax_lines(path):
    sheets = excel_reader.read_table(path)
    sh = _pick_sheet(sheets, ("凭证编号", "借贷", "行金额", "凭证行项目摘要"))
    headers = sh["headers"]
    i_vno = _need(headers, path, "凭证编号", "凭证号")
    i_dc = _need(headers, path, "借贷", "借贷方向")
    i_amt = _need(headers, path, "行金额", "金额")
    i_sum = _need(headers, path, "凭证行项目摘要", "摘要")
    i_line = _index(headers, "凭证行", "行号")
    i_acct = _index(headers, "科目描述(新)", "科目描述")

    lines = []
    for row in sh["rows"]:
        values = row["values"]
        vno = _text(values[i_vno])
        if not vno:
            continue
        amount = _decimal(values[i_amt])
        if amount is None:
            continue
        dc = _text(values[i_dc])
        # 借正贷负；兼容「借方 / 贷方」写法。金额本身为负（红字）时乘方向后保留冲销方向。
        sign = (Decimal("1") if dc.startswith("借")
                else Decimal("-1") if dc.startswith("贷") else Decimal("0"))
        summary = _text(values[i_sum])
        ticket = extract_ticket(summary, prefer_last=True)
        lines.append(TaxLine(
            excel_row=row["row"],
            voucher_no=vno,
            line_no=_text(values[i_line]) if i_line is not None else "",
            debit_credit=dc,
            amount=amount,
            signed_amount=amount * sign,
            summary=summary,
            ticket=ticket,
            account=_text(values[i_acct]) if i_acct is not None else "",
        ))
    lines.sort(key=lambda x: x.excel_row)
    return lines, sh["name"], headers


def _read_treasury(path):
    sheets = excel_reader.read_table(path)
    sh = _pick_sheet(sheets, ("清账状态", "凭证编号", "凭证类型", "金额", "文本"))
    headers = sh["headers"]
    i_status = _index(headers, "清账状态", "状态")
    i_vno = _need(headers, path, "凭证编号", "凭证号")
    i_type = _need(headers, path, "凭证类型", "凭证类别", "类型")
    i_date = _index(headers, "记账日期", "日期")
    i_amt = _need(headers, path, "金额", "发生额")
    i_text = _need(headers, path, "文本", "摘要说明", "用途")
    i_abs = _index(headers, "摘要")

    sa, zr = [], []
    for row in sh["rows"]:
        values = row["values"]
        kind = _text(values[i_type]).upper()
        if kind not in ("SA", "ZR"):
            continue
        amount = _decimal(values[i_amt])
        v = Voucher(
            excel_row=row["row"],
            kind=kind,
            voucher_no=_text(values[i_vno]),
            vtype=kind,
            date=_text(values[i_date]) if i_date is not None else "",
            amount=amount,
            text=_text(values[i_text]),
            abstract=_text(values[i_abs]) if i_abs is not None else "",
            source=path,
            raw=tuple(values),
        )
        (sa if kind == "SA" else zr).append(v)
    sa.sort(key=lambda v: v.excel_row)
    zr.sort(key=lambda v: v.excel_row)
    return sa, zr, sh["name"], headers


# --------------------------------------------------------------------------- #
# 透视与配对
# --------------------------------------------------------------------------- #

def build_groups(lines):
    """把税金明细账按凭证号透视，再按税单号聚合。"""
    by_vno = defaultdict(list)
    for line in lines:
        by_vno[normalize_voucher(line.voucher_no)].append(line)

    groups = {}
    for vno, rows in sorted(by_vno.items(),
                            key=lambda kv: min(x.excel_row for x in kv[1])):
        rows = sorted(rows, key=lambda x: x.excel_row)
        by_ticket = defaultdict(list)
        for line in rows:
            by_ticket[line.ticket].append(line)
        tickets = []
        for ticket, trows in sorted(by_ticket.items(),
                                    key=lambda kv: min(x.excel_row for x in kv[1])):
            trows.sort(key=lambda x: x.excel_row)
            tickets.append(TaxTicket(
                ticket=ticket,
                lines=tuple(trows),
                amount=sum((x.signed_amount for x in trows), Decimal("0")),
                summaries=tuple(dict.fromkeys(x.summary for x in trows if x.summary)),
                first_row=trows[0].excel_row,
            ))
        groups[vno] = TaxGroup(
            voucher_no=vno,
            lines=tuple(rows),
            tickets=tuple(tickets),
            total=sum((x.signed_amount for x in rows), Decimal("0")),
            first_row=rows[0].excel_row,
        )
    return groups


def analyze_tax(tax_path, treasury_path):
    """读两个文件 → 透视 → 配对。返回 `TaxResult`。

    ⚠️ SA 凭证号在司库表内重复的**不参与配对**（2026-12-01 用户最终拍板：剔除版，
    绝对准确优先），直接进未匹配并写明原因。
    ⚠️ ZR 文本在表内重复的同样**整对剔除**（2026-12-01），不进税单索引。
    """
    from engine import (dup_sa_numbers, dup_sa_reason, dup_zr_reason, dup_zr_texts,
                        is_dup_sa, is_dup_zr)

    tax_lines, tax_sheet, _tax_headers = _read_tax_lines(tax_path)
    sa_all, zr_all, tre_sheet, _tre_headers = _read_treasury(treasury_path)

    groups = build_groups(tax_lines)
    dups = dup_sa_numbers(sa_all)
    zr_dups = dup_zr_texts(zr_all)

    # 税单号 → ZR 行（同一税单可能有多条 ZR）；文本重复的 ZR 不进索引（不配）
    zr_by_ticket = defaultdict(list)
    for z in zr_all:
        ticket = extract_ticket(z.text, strict_tips=True)
        if ticket and not is_dup_zr(z, zr_dups):
            zr_by_ticket[ticket].append(z)
    for rows in zr_by_ticket.values():
        rows.sort(key=lambda v: v.excel_row)

    pairs, unmatched_sa = [], []
    used_zr = set()
    for sa in sa_all:
        if is_dup_sa(sa, dups):
            unmatched_sa.append(Unmatched(sa, dup_sa_reason(sa, dups)))
            continue
        key = normalize_voucher(sa.voucher_no)
        group = groups.get(key)
        if group is None:
            unmatched_sa.append(Unmatched(
                sa, "税金明细账中没有凭证号 %s（SA %s 去掉首位 0 后）"
                    % (key, sa.voucher_no)))
            continue
        if sa.amount is None:
            unmatched_sa.append(Unmatched(sa, "SA 金额解析失败"))
            continue
        sa_abs = abs(sa.amount)
        # 税金账的净额方向可能与 SA 相反（付款 SA 为负、税金凭证借方为正），按绝对值比
        if abs(abs(group.total) - sa_abs) > TOL:
            unmatched_sa.append(Unmatched(
                sa, "SA 金额 %.2f 与税金明细账合计 %.2f 不等"
                    % (sa_abs, abs(group.total))))
            continue
        if group.no_ticket_lines:
            unmatched_sa.append(Unmatched(
                sa, "税金明细账有 %d 行没有税单号，无法匹配 ZR"
                    % len(group.no_ticket_lines)))
            continue

        missing, mismatch = [], []
        zr_rows = []
        for t in group.tickets:
            if not t.ticket:
                continue
            zs = zr_by_ticket.get(t.ticket, [])
            if not zs:
                missing.append(t.ticket)
                continue
            zr_rows.extend(zs)
            zsum = sum((abs(z.amount) for z in zs if z.amount is not None),
                       Decimal("0"))
            if abs(abs(t.amount) - zsum) > TOL:
                mismatch.append((t.ticket, t.amount, zsum))
        if missing:
            more = "…" if len(missing) > 5 else ""
            unmatched_sa.append(Unmatched(
                sa, "税单号在司库待清账中找不到 ZR：%s%s"
                    % ("、".join(missing[:5]), more)))
            continue
        if mismatch:
            t, tax_amt, zr_amt = mismatch[0]
            unmatched_sa.append(Unmatched(
                sa, "税单号 %s 的税金净额 %.2f 与 ZR 合计 %.2f 不等%s"
                    % (t, abs(tax_amt), zr_amt,
                       "（还有 %d 张同样不等）" % (len(mismatch) - 1)
                       if len(mismatch) > 1 else "")))
            continue

        # 同一 ZR 只收一次；按行号排序，保证确定性
        by_row = {z.excel_row: z for z in zr_rows}
        zr_rows = sorted(by_row.values(), key=lambda z: z.excel_row)
        zr_total = sum((abs(z.amount) for z in zr_rows if z.amount is not None),
                       Decimal("0"))
        if abs(zr_total - sa_abs) > TOL:
            unmatched_sa.append(Unmatched(
                sa, "税单对应 ZR 合计 %.2f 与 SA 金额 %.2f 不等"
                    % (zr_total, sa_abs)))
            continue

        pairs.append(TaxPair(
            index=len(pairs) + 1,
            sa=sa,
            zr_vouchers=tuple(zr_rows),
            group=group,
            note="%d 张税单 / %d 条 ZR" % (group.ticket_count, len(zr_rows)),
        ))
        used_zr.update(z.excel_row for z in zr_rows)

    unmatched_zr = []
    for z in zr_all:
        if z.excel_row in used_zr:
            continue
        if is_dup_zr(z, zr_dups):
            unmatched_zr.append(Unmatched(z, dup_zr_reason(z, zr_dups)))
            continue
        ticket = extract_ticket(z.text, strict_tips=True)
        if ticket:
            reason = "税单号 %s 没有对应的已配对 SA" % ticket
        else:
            reason = "文本里没有税单号，无法与税金明细账匹配"
        unmatched_zr.append(Unmatched(z, reason))

    stats = {
        "pairs": len(pairs),
        "sa_rows": len(sa_all),
        "zr_rows": len(zr_all),
        "tax_rows": len(tax_lines),
        "tax_groups": len(groups),
        "tickets": sum(p.group.ticket_count for p in pairs),
        "zr_pairs": sum(len(p.zr_vouchers) for p in pairs),
        "unmatched_sa": len(unmatched_sa),
        "unmatched_zr": len(unmatched_zr),
        "unmatched_sa_no_group": sum(
            1 for u in unmatched_sa if u.reason.startswith("税金明细账中没有凭证号")),
        "dup_sa_skipped": sum(1 for u in unmatched_sa if "凭证编号" in u.reason
                              and "次" in u.reason),
        "dup_zr_skipped": sum(1 for u in unmatched_zr if "文本在本表出现了" in u.reason),
        "unmatched_sa_amount": sum(
            1 for u in unmatched_sa if "与税金明细账合计" in u.reason),
        "unmatched_sa_ticket": sum(
            1 for u in unmatched_sa
            if "找不到 ZR" in u.reason or "没有税单号" in u.reason),
        "unmatched_sa_zr_amount": sum(
            1 for u in unmatched_sa if "与 ZR 合计" in u.reason),
        # 注意：无税单号的 reason 里也含「税单号」三个字，必须按前缀区分
        "unmatched_zr_tax": sum(
            1 for u in unmatched_zr if u.reason.startswith("税单号")),
        "unmatched_zr_other": sum(
            1 for u in unmatched_zr if u.reason.startswith("文本里没有税单号")),
        "amount_total": sum((abs(p.sa.amount) for p in pairs
                             if p.sa.amount is not None), Decimal("0")),
        "warn": sum(1 for p in pairs if p.warn),
    }

    return TaxResult(
        source_path=treasury_path,
        source_mtime=os.path.getmtime(treasury_path),
        tax_path=tax_path,
        tax_mtime=os.path.getmtime(tax_path),
        headers=_tre_headers,
        sheet_name=tre_sheet,
        tax_sheet=tax_sheet,
        sa=sa_all,
        zr=zr_all,
        tax_lines=tax_lines,
        tax_groups=groups,
        pairs=pairs,
        unmatched_sa=unmatched_sa,
        unmatched_zr=unmatched_zr,
        stats=stats,
    )


def fingerprint(result):
    """结果指纹（测试/进度记忆用）：同输入两次运行必须一致。"""
    import hashlib

    parts = [result.source_path, result.tax_path]
    for p in result.pairs:
        parts.append("|".join((
            str(p.index), p.sa.voucher_no,
            ",".join(str(v.excel_row) for v in p.zr_vouchers),
            str(p.group.total), str(p.sa.amount),
        )))
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16]
