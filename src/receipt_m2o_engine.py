# -*- coding: utf-8 -*-
"""收款对账清账的配对引擎（**多对一**）。纯逻辑，**禁止 import PySide6**。

规则（用户 2026-10-30 定死）
--------------------------
> **SA 中有多条正数金额合计 = ZR 中的一条金额，匹配为一对。**

- **只配多对一**：至少要 **2 条** SA 合计才成一对。一条 SA 正好等于一条 ZR 的，
  属于「收款一对一」模式，本模式**不配**（会进未匹配，原因写明"请用一对一模式"）。
- 金额一律 `Decimal`，判等走 `engine.eq()`（容差 0.005）—— 合计与 ZR 金额必须相等。
- 收款对象（公司名 / 人名）用作**佐证**，不是硬条件：
  - 全部 SA 的收款对象都出现在 ZR 文本里 → 正常对；
  - 有 SA 的名字对不上（例如 SA 写「其他客户」、或税单那种非客户往来）→ **仍然配**，
    但这一对标 `warn=True`（界面上「序号」列标橙 + tooltip 说明），交人工核对。
    实测用户给的两份表里就各有一对属于这种（`其他客户` / 税务局），金额是分毫不差的。
  - 一条都对不上 → **不配**，进未匹配。
- 最多 `MAX_SA` 条 SA 合计一条 ZR；再多就不是"一笔收款分几张单"，而是金额凑数。

匹配顺序（确定性的关键）
------------------------
1. 按 **ZR 行号升序**逐条处理（一条银行流水 = 一次收款事件，先认它）；
2. 先用「收款对象在 ZR 文本里的 SA」搜 **2~6 条**合计，取**条数最少**的一档；
3. 搜不到时，允许**再补 1 条名字对不上的 SA**（其余仍须同名）再搜 —— 这样
   「中科信创 5,783.13 + 税务局 10.80 = 5,793.93」这类真实数据才配得上；
4. 同一档多组解 → 取**行号最靠前**的一组，并在 note 标「多解，请人工核对」；
5. 一条 SA 只会被用一次（跨 ZR 也不重复占用）。

同一份输入跑两次，`fingerprint()` 必须一致。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from engine import eq
from models import TOL, Unmatched, Voucher, fmt_amount_display
from receipt_engine import ReceiptResult, extract_payee, one_line

# 一条 ZR 的金额最多由几条 SA 合计出来。再多就不是「一笔收款分几张单」，
# 而是金额凑数，宁可留给人工核对 —— 也避免了组合爆炸。
MAX_SA = 6
# 同一 ZR、同一档条数里最多保留几组解（用来判断"多解"并提示人工核对）。
MAX_SOLUTIONS = 20


# --------------------------------------------------------------------------- #
# 组合求解
# --------------------------------------------------------------------------- #

def find_combinations(cands, target, min_items=2, max_items=MAX_SA,
                      limit=MAX_SOLUTIONS):
    """在 `cands` 里找「若干条金额之和 == target」的组合。

    返回 `(solutions, k)`：
    - `solutions` 只保留**条数最少**的那一档（多解也都在这一档里），每组按行号升序；
    - `k` 是这一档的条数；没找到返回 `([], 0)`。

    做法 = 按 k 递进 + 带剪枝的回溯（**不是**全排列）：
    - 候选按金额降序排，同层跳过同额项（结果与顺序无关，只是去掉重复分支）；
    - 每个节点用「从当前位置起最大的 k 条之和」当上界，够不到 target 就直接剪掉；
    - 找到第一档就停，不继续找更多条数的解。

    `min_items=1` 用于"补一条名字对不上的 SA"之后、在剩余金额上再搜的那一步。
    """
    pool = [v for v in cands if v.amount is not None and v.amount <= target + TOL]
    # 降序：大额先定，剪枝更快；同额时按行号升序，保证结果可复现
    pool.sort(key=lambda v: (-v.amount, v.excel_row))
    n = len(pool)

    for k in range(max(1, min_items), max_items + 1):
        found = []
        chosen = []

        def dfs(start, slots, acc):
            if len(found) >= limit:
                return
            if slots == 0:
                if eq(acc, target):
                    found.append(list(chosen))
                return
            if start >= n:
                return
            ub = sum(pool[i].amount for i in range(start, min(n, start + slots)))
            if acc + ub < target - TOL:
                return
            for i in range(start, n):
                if i > start and pool[i].amount == pool[i - 1].amount:
                    continue                     # 同额不走重复分支
                v = pool[i]
                if acc + v.amount > target + TOL:
                    continue
                chosen.append(v)
                dfs(i + 1, slots - 1, acc + v.amount)
                chosen.pop()
                if len(found) >= limit:
                    return

        dfs(0, k, Decimal("0"))
        if found:
            return [sorted(s, key=lambda v: v.excel_row) for s in found], k
    return [], 0


# --------------------------------------------------------------------------- #
# 数据模型
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class ReceiptM2OPair:
    """一条 ZR ↔ **两条或更多** SA（多对一）。

    提供 `sa_vouchers` / `sa_lines()` / `zr_lines()`，与 `balance_engine.BalancePair`
    同一套接口 —— 所以复制按钮、网页载荷、导出、配对页全都不用为这个模式改。
    """

    index: int
    sa_vouchers: tuple          # tuple[Voucher]，按行号升序，至少 2 条
    zr: Voucher
    payee: str = ""             # 首条 SA 的收款对象（正常都同一个人）
    note: str = ""
    solutions: int = 1          # 同一条 ZR 有几组解（>1 = 多解，要人工核对）
    warn: bool = False          # True = 有 SA 的收款对象不在银行文本里，需人工核对
    name_hits: int = 0          # 有几条 SA 的收款对象确实出现在 ZR 文本里

    # ---------------------------------------------------------------- 基本属性
    @property
    def sa(self) -> Voucher:
        """首条 SA —— 给只认单条的下游用（`PairPage.batch_expect` 等按 `sa_vouchers` 遍历）。"""
        return self.sa_vouchers[0]

    @property
    def kind(self) -> str:
        return "多对一"

    @property
    def is_multi(self) -> bool:
        return True                 # 本模式只产多对一

    @property
    def sa_total(self) -> Decimal:
        return sum((v.amount for v in self.sa_vouchers if v.amount is not None),
                   Decimal("0"))

    @property
    def amount(self) -> Optional[Decimal]:
        return self.sa_total

    @property
    def sa_text(self) -> str:
        return " / ".join(one_line(v.text) for v in self.sa_vouchers)

    @property
    def zr_text(self) -> str:
        return one_line(self.zr.text)

    @property
    def zr_amount(self) -> Decimal:
        return self.zr.abs_amount or Decimal("0")

    def diff(self) -> Decimal:
        return self.sa_total - self.zr_amount

    @property
    def sa_rows(self) -> tuple:
        return tuple(v.excel_row for v in self.sa_vouchers)

    @property
    def zr_rows(self) -> tuple:
        return (self.zr.excel_row,)

    # ---------------------------------------------------------------- 复制载荷
    def sa_lines(self) -> list:
        """左侧要粘进网页「凭证编号」的行：**一条 SA 一行**。"""
        return [v.voucher_no for v in self.sa_vouchers if v.voucher_no]

    def zr_lines(self) -> list:
        """右侧要粘进网页「文本」的行：这条 ZR 一行。"""
        return [self.zr_text] if self.zr_text else []


class ReceiptM2OResult(ReceiptResult):
    """与 `ReceiptResult` 同一套字段/方法（配对页、复制、未匹配页都认），
    只有 `fingerprint` 要按「多条 SA」算 —— 否则换一组 SA 凑出同样金额也会同指纹。"""

    def fingerprint(self) -> str:
        parts = [self.source_path]
        for p in self.pairs:
            parts.append("|".join(
                [str(p.index)]
                + ["SA:%d" % v.excel_row for v in p.sa_vouchers]
                + ["ZR:%d" % p.zr.excel_row, p.payee]))
        blob = "\n".join(parts).encode("utf-8")
        return hashlib.sha1(blob).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# 未匹配原因
# --------------------------------------------------------------------------- #

def _why_sa_unmatched(sa: Voucher, payee: str, zr_neg, used) -> str:
    amt = sa.abs_amount
    if not payee:
        return "SA 文本里提不出收款对象（应为「收…款项」形态）"
    named = [z for z in zr_neg if payee in one_line(z.text)]
    if not named:
        return "银行账文本里没有收款对象「%s」" % payee
    free = [z for z in named if z.excel_row not in used]
    if not free:
        return "文本含「%s」的 ZR 共 %d 条，但都已被前面的配对用掉" % (payee, len(named))
    biggest = max((z.abs_amount or Decimal("0")) for z in free)
    if amt > biggest + TOL:
        return ("文本含「%s」的 ZR 里，最大一条只有 %s，装不下这条 %s"
                % (payee, fmt_amount_display(biggest), fmt_amount_display(amt)))
    if any(eq(z.abs_amount, amt) for z in free):
        return ("文本含「%s」的 ZR 里有同额 %s —— 那是**一对一**，本模式只配多对一，"
                "请用「收款对账清账一对一」" % (payee, fmt_amount_display(amt)))
    return ("文本含「%s」的 ZR 有 %d 条，但 2~%d 条的合计都不等于其中任何一条的金额"
            % (payee, len(free), MAX_SA))


def _why_zr_unmatched(zr: Voucher, sa_pos, used) -> str:
    text = one_line(zr.text)
    target = zr.abs_amount
    free = [v for v in sa_pos
            if v.excel_row not in used and v.amount <= target + TOL]
    named = [v for v in free
             if extract_payee(v.text) and extract_payee(v.text) in text]
    if not named:
        return ("企业账里没有文本含同一收款对象的 SA（多为「双向委贷资金池 / "
                "支撑费代理」等非收款业务）")

    # 金额能凑上、但 SA 之间的收款对象不一致（或有一条根本不在 ZR 文本里）→ 不配。
    # 这是用户 2026-10-30 明确要求的：同一对必须是同一个收款对象。
    mixed = _mixed_payee_hit(free, target, text)
    if mixed:
        payees = []
        for v in mixed:
            p = extract_payee(v.text) or "（提不出）"
            if p not in payees:
                payees.append(p)
        return ("金额能凑上 %s（%s），但这几条 SA 的收款对象不一致（%s）"
                "—— 同一对必须同一个收款对象，所以不配，请人工核对"
                % (fmt_amount_display(target),
                   " + ".join(fmt_amount_display(v.amount) for v in mixed),
                   "、".join("「%s」" % p for p in payees)))

    payees = []
    for v in named:
        p = extract_payee(v.text)
        if p not in payees:
            payees.append(p)
    if len(named) < 2:
        return ("同收款对象的 SA 只有 %d 条，凑不出多对一（本模式只配 2 条以上合计）"
                % len(named))
    if len(payees) == 1:
        return ("同收款对象的 SA 有 %d 条（%s），但 2~%d 条的合计都不等于 %s"
                % (len(named), "、".join(str(v.amount) for v in named[:4]),
                   MAX_SA, fmt_amount_display(target)))
    return ("这 %d 条 SA 分属 %d 个收款对象（%s），任何一组同名的 2~%d 条合计都"
            "不等于 %s" % (len(named), len(payees),
                          "、".join(payees[:3]), MAX_SA,
                          fmt_amount_display(target)))


def _mixed_payee_hit(pool, target, text):
    """找一组「金额凑得上、但收款对象不一致」的 SA，用来把未匹配原因说具体。

    只在候选不多时算（≤60 条）：这是给人看的诊断信息，不值得为它拖慢大表加载。
    返回那一组 SA（按行号升序），没有就返回 None。
    """
    if len(pool) > 60:
        return None
    sols, _k = find_combinations(pool, target, min_items=2)
    if not sols:
        return None
    group = min(sols, key=lambda s: tuple(v.excel_row for v in s))
    payees = [extract_payee(v.text) for v in group]
    if all(p and p == payees[0] and p in text for p in payees):
        return None                     # 其实是同名的一组（不该走到这里），别误报
    return group


# --------------------------------------------------------------------------- #
# 配对
# --------------------------------------------------------------------------- #

def _pick(solutions, n_named_by_solution):
    """多组解里挑一组：条数已由 `find_combinations` 定死，这里按「名字命中多、行号靠前」。"""
    return min(solutions, key=lambda s: (-n_named_by_solution(s),
                                         tuple(v.excel_row for v in s)))


def build_m2o_result(sa, zr, source_path="", source_mtime=0.0,
                     headers=None, sheet_name="") -> ReceiptM2OResult:
    """多对一配对：按 ZR 逐条找「2 条以上 SA 合计相等 + 收款对象对得上」的一组。

    ⚠️ SA 凭证号在表内重复的**不参与配对**（2026-12-01 用户最终拍板：剔除版，
    绝对准确优先），直接进未匹配并写明原因。
    ⚠️ ZR 文本在表内重复的同样**整对剔除**（2026-12-01）。
    """
    from engine import (dup_sa_numbers, dup_sa_reason, dup_zr_reason, dup_zr_texts,
                        is_dup_sa, is_dup_zr)

    sa = sorted(sa, key=lambda v: v.excel_row)
    zr = sorted(zr, key=lambda v: v.excel_row)
    dups = dup_sa_numbers(sa)
    zr_dups = dup_zr_texts(zr)
    sa_pos = [v for v in sa if v.amount is not None and v.amount > 0]
    sa_pool = [v for v in sa_pos if not is_dup_sa(v, dups)]   # 参与配对的池子
    zr_neg = [v for v in zr if v.amount is not None and v.amount < 0]
    zr_pool = [v for v in zr_neg if not is_dup_zr(v, zr_dups)]  # 参与配对的 ZR

    used = set()          # 已被占用的 SA 行号
    used_zr = set()       # 已经配上的 ZR 行号（未匹配清单要排除它们）
    pairs = []
    for z in zr_pool:
        target = z.abs_amount
        text = one_line(z.text)
        free = [v for v in sa_pool
                if v.excel_row not in used and v.amount <= target + TOL]
        if len(free) < 2:
            continue
        # 只按**收款对象**分组：同一对的 SA 必须同名，且该名字出现在 ZR 文本里。
        # 不同名的 SA 哪怕金额凑得上也不配（用户 2026-10-30：不一致的不匹配）。
        groups = {}
        for v in free:
            p = extract_payee(v.text)
            if not p or p not in text:
                continue
            groups.setdefault(p, []).append(v)

        chosen, solutions, payee = None, 0, ""
        best_key = None
        for p, group in groups.items():          # dict 保序 → 结果可复现
            if len(group) < 2:
                continue
            sols, _k = find_combinations(group, target, min_items=2)
            if not sols:
                continue
            cand = min(sols, key=lambda s: tuple(v.excel_row for v in s))
            key = (len(cand), tuple(v.excel_row for v in cand))
            if best_key is None or key < best_key:
                chosen, best_key, payee = cand, key, p
                solutions = len(sols)
        if chosen is None:
            continue

        notes = []
        if solutions > 1:
            notes.append("多解：这 %d 条 SA 有 %d 组合计都等于 %s，已取名字命中最多、"
                         "行号最靠前的一组，请人工核对"
                         % (len(chosen), solutions, fmt_amount_display(target)))
        if len(chosen) == MAX_SA:
            notes.append("这条 ZR 由 %d 条 SA 合计而成（已达上限）" % len(chosen))

        for v in chosen:
            used.add(v.excel_row)
        used_zr.add(z.excel_row)
        pairs.append(ReceiptM2OPair(
            index=len(pairs) + 1, sa_vouchers=tuple(chosen), zr=z,
            payee=payee, note="；".join(notes),
            solutions=max(solutions, 1), warn=bool(notes),
            name_hits=len(chosen)))

    unmatched_sa = []
    for v in sa_pos:
        if v.excel_row not in used:
            if is_dup_sa(v, dups):
                unmatched_sa.append(Unmatched(v, dup_sa_reason(v, dups)))
            else:
                unmatched_sa.append(Unmatched(
                    v, _why_sa_unmatched(v, extract_payee(v.text), zr_pool, used)))
    unmatched_zr = []
    for z in zr_neg:
        if z.excel_row in used_zr:
            continue
        if is_dup_zr(z, zr_dups):
            unmatched_zr.append(Unmatched(z, dup_zr_reason(z, zr_dups)))
        else:
            unmatched_zr.append(Unmatched(z, _why_zr_unmatched(z, sa_pool, used)))

    result = ReceiptM2OResult(
        source_path=str(source_path), source_mtime=source_mtime,
        headers=list(headers or []), sheet_name=sheet_name,
        sa=sa, zr=zr, pairs=pairs,
        unmatched_sa=unmatched_sa, unmatched_zr=unmatched_zr,
    )
    sa_neg = [v for v in sa if v.amount is not None and v.amount < 0]
    zr_pos = [v for v in zr if v.amount is not None and v.amount > 0]
    result.stats = {
        "sa_total": len(sa),
        "zr_total": len(zr),
        "sa_pos": len(sa_pos),
        "sa_neg": len(sa_neg),
        "zr_neg": len(zr_neg),
        "zr_pos": len(zr_pos),
        "pairs": len(pairs),
        # 本模式只产多对一，`multi_pairs` 与 `pairs` 相等（保留键是为了与另两个模式的统计口径一致）
        "multi_pairs": len(pairs),
        "single_pairs": 0,
        "sa_used": len(used),
        # 每一对的 SA 收款对象都一致（规则本身要求的），这两个键留着兼容统计口径
        "full_name_pairs": len(pairs),
        "partial_name_pairs": 0,
        "mixed_payee_skipped": sum(
            1 for u in unmatched_zr if "收款对象不一致" in u.reason),
        "dup_sa_skipped": sum(1 for u in unmatched_sa if "凭证编号" in u.reason
                              and "次" in u.reason),
        "dup_zr_skipped": sum(1 for u in unmatched_zr if "文本在本表出现了" in u.reason),
        "multi_solution": sum(1 for p in pairs if p.solutions > 1),
        "max_sa": MAX_SA,
        "unmatched_sa": len(unmatched_sa),
        "unmatched_zr": len(unmatched_zr),
        "amount_total": sum((p.zr_amount for p in pairs), Decimal("0")),
    }
    return result


# --------------------------------------------------------------------------- #
# 对外入口
# --------------------------------------------------------------------------- #

def analyze_m2o(path, sheet=None) -> ReceiptM2OResult:
    """一步到位：读文件 → 多对一配对 → 返回 ReceiptM2OResult。"""
    import os

    from excel_reader import choose_sheet, read_table
    from engine import load_vouchers

    sheets = read_table(path)
    chosen = sheet or choose_sheet(sheets)
    if isinstance(chosen, str):
        matched = [s for s in sheets if s["name"] == chosen]
        chosen = matched[0] if matched else choose_sheet(sheets)
    sa, zr, headers = load_vouchers(chosen)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0.0
    return build_m2o_result(sa, zr, source_path=str(path), source_mtime=mtime,
                            headers=headers, sheet_name=chosen["name"])
