# -*- coding: utf-8 -*-
"""「月底金额配平模式」引擎。纯逻辑，**禁止 import PySide6**。

用户 2026-12-30 拍板的组合方案
------------------------------
**「配对按金额、查询默认用凭证号 + 文本（同时提供金额复制）」**

1. **配对只看金额**：SA 与 ZR 一正一负、净额配平（`ΣSA + ΣZR = 0`），不看收款对象、不看业务文本。
   粒度「单条为主 + 多条凑和」：
   - 第一层：**1对1 同额**（|金额| 相等、符号相反）；
   - 第二层：**多条凑和**（多对一 / 一对多，2~`MAX_COMBO` 条同侧净额合计 = 一条对方净额）；
   - 每组（对）内部两侧带符号合计差额 = 0。
2. **用于网页查询的对必须是干净键**：SA 凭证号在全表唯一、ZR 文本在全表唯一且不含英文分号 `;`
   （直接复用 `engine.dup_sa_numbers` / `dup_zr_texts` / `has_zr_semicolon`）。
   这样「复制 SA 凭证号 / 复制 ZR 文本 / 自动操作」粘进网页查询时精确 1:1，不受重复键、
   分号拆分或中途新入账同额凭证的影响。
   不满足干净键的候选行**不进入自动配对**，全部留给「未配对差异」页人工核对。
3. **金额复制**保留为辅助按钮（`sa_amount_text()` / `zr_amount_text()`）：复制配对结果页用到的
   去重金额绝对值，供人工核对金额；页面明确提示按金额查可能带出未配对的同额行。

确定性铁律：Decimal 计算；候选排序全部带行号 tie-break；同一输入两次 `fingerprint()` 一致。
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from engine import dup_sa_numbers, dup_zr_texts, has_zr_semicolon, extract_code
from balance_engine import _pi_pair_ok
from models import Unmatched, Voucher
from receipt_engine import one_line
from receipt_m2o_engine import find_combinations

MAX_COMBO = 6          # 多对一 / 一对多最多几条合计
MAX_CANDS = 60         # 每次子集搜索候选上限（防组合爆炸）
TOL = Decimal("0.005")


@dataclass(frozen=True)
class MonthEndPair:
    """一组金额配平：`sa_vouchers` ↔ `zr_vouchers`（支持多对一 / 一对多）。"""

    index: int
    sa_vouchers: tuple
    zr_vouchers: tuple
    note: str = ""
    kind: str = "金额配平"

    @property
    def sa(self) -> Voucher:
        return self.sa_vouchers[0]

    @property
    def zr(self) -> Voucher:
        return self.zr_vouchers[0]

    @property
    def sa_signed_total(self) -> Decimal:
        return sum((v.amount or Decimal("0") for v in self.sa_vouchers), Decimal("0"))

    @property
    def zr_signed_total(self) -> Decimal:
        return sum((v.amount or Decimal("0") for v in self.zr_vouchers), Decimal("0"))

    @property
    def amount(self) -> Decimal:
        return sum((v.amount or Decimal("0") for v in self.sa_vouchers), Decimal("0"))

    @property
    def zr_amount(self) -> Decimal:
        return sum((v.amount or Decimal("0") for v in self.zr_vouchers), Decimal("0"))

    @property
    def sa_text(self) -> str:
        return " ｜ ".join(one_line(v.text) for v in self.sa_vouchers)

    @property
    def zr_text(self) -> str:
        return " ｜ ".join(one_line(v.text) for v in self.zr_vouchers)

    def sa_lines(self) -> list:
        return [v.voucher_no for v in self.sa_vouchers if v.voucher_no]

    def zr_lines(self) -> list:
        return [one_line(v.text) for v in self.zr_vouchers if one_line(v.text)]


@dataclass
class MonthEndResult:
    source_path: str = ""
    source_mtime: float = 0.0
    headers: list = field(default_factory=list)
    sheet_name: str = ""
    sa: list = field(default_factory=list)
    zr: list = field(default_factory=list)
    pairs: tuple = ()
    unmatched_sa: tuple = ()
    unmatched_zr: tuple = ()
    stats: dict = field(default_factory=dict)

    @property
    def sa_amount_keys(self) -> tuple:
        return tuple(sorted({abs(v.amount) for p in self.pairs for v in p.sa_vouchers if v.amount}))

    @property
    def zr_amount_keys(self) -> tuple:
        return tuple(sorted({abs(v.amount) for p in self.pairs for v in p.zr_vouchers if v.amount}))

    def sa_amount_text(self) -> str:
        return "\n".join("%.2f" % k for k in self.sa_amount_keys)

    def zr_amount_text(self) -> str:
        return "\n".join("%.2f" % k for k in self.zr_amount_keys)

    def fingerprint(self) -> str:
        h = hashlib.sha256()
        for p in self.pairs:
            h.update(repr((p.index, [v.excel_row for v in p.sa_vouchers],
                          [v.excel_row for v in p.zr_vouchers])).encode("utf-8"))
        return h.hexdigest()


class _Pos:
    """给 `find_combinations` 传正数候选用的轻量包装（保留到原 Voucher 的映射）。"""

    def __init__(self, voucher: Voucher):
        self.v = voucher
        self.excel_row = voucher.excel_row
        self.amount = abs(voucher.amount)


def _m2o_group(sa_list, zr_list) -> Optional[MonthEndPair]:
    sa_sum = sum(v.amount for v in sa_list)
    zr_sum = sum(v.amount for v in zr_list)
    if abs(sa_sum + zr_sum) > TOL:
        return None
    return MonthEndPair(0, tuple(sa_list), tuple(zr_list))


def build_monthend_result(sa, zr, source_path="", source_mtime=0.0,
                          headers=None, sheet_name="") -> MonthEndResult:
    sa = sorted(sa, key=lambda v: v.excel_row)
    zr = sorted(zr, key=lambda v: v.excel_row)

    # 干净键过滤：凭证号全表唯一 / 文本全表唯一且不含英文分号（网页查询 1:1 的前提）
    dups_sa = dup_sa_numbers(sa)
    dups_zr = dup_zr_texts(zr)
    dup_sa_ids = {v.excel_row for v in sa if v.voucher_no and dups_sa.get(v.voucher_no, 0) > 1}
    dup_zr_ids = {v.excel_row for v in zr if has_zr_semicolon(v) or dups_zr.get(one_line(v.text), 0) > 1}

    clean_sa = [v for v in sa if v.amount is not None and v.amount != 0 and v.voucher_no and v.excel_row not in dup_sa_ids]
    clean_zr = [v for v in zr if v.amount is not None and v.amount != 0 and one_line(v.text) and v.excel_row not in dup_zr_ids]

    used_s: set = set()
    used_z: set = set()
    raw_pairs: list = []

    # ---- 1) 保证金「本金 + 利息」优先层（放在 1对1 之前，防止本金被同额单条抢走、利息落单） ----
    # 复用 balance_engine._pi_pair_ok：两条都是退保证金类、一条含「利息」一条不含；
    # 先严格同项目编号，再放宽编号，金额和精确等于一条 ZR。
    def _match_pi(require_same_code):
        for z in sorted(clean_zr, key=lambda v: (-abs(v.amount), v.excel_row)):
            if z.excel_row in used_z:
                continue
            t = abs(z.amount)
            zs = z.amount
            base = [s for s in clean_sa
                    if s.excel_row not in used_s and s.amount * zs < 0 and abs(s.amount) <= t + TOL]
            prin = [s for s in base if "利息" not in one_line(s.text)]
            intr = [s for s in base if "利息" in one_line(s.text)]
            found = None
            for p in sorted(prin, key=lambda v: (-abs(v.amount), v.excel_row)):
                cands = [s for s in intr
                         if abs(abs(p.amount + s.amount) - t) <= TOL
                         and _pi_pair_ok(p, s, same_code=require_same_code)]
                if cands:
                    cands.sort(key=lambda v: v.excel_row)
                    found = (p, cands[0])
                    break
            if found is not None:
                p, i = found
                used_s.update((p.excel_row, i.excel_row))
                used_z.add(z.excel_row)
                raw_pairs.append(MonthEndPair(0, (p, i), (z,), "本金+利息"))

    _match_pi(require_same_code=True)
    _match_pi(require_same_code=False)

    # ---- 2) 1对1 同额（单条为主） ----
    z_by_amt = {}
    for z in clean_zr:
        z_by_amt.setdefault(abs(z.amount), []).append(z)
    for s in clean_sa:
        if s.excel_row in used_s:
            continue
        pick = next((z for z in z_by_amt.get(abs(s.amount), [])
                     if z.excel_row not in used_z and z.amount * s.amount < 0), None)
        if pick is not None:
            used_s.add(s.excel_row)
            used_z.add(pick.excel_row)
            raw_pairs.append(MonthEndPair(0, (s,), (pick,), "单条同额"))

    # ---- 2) 多条凑和：SA 凑 ZR（多对一）与 ZR 凑 SA（一对多）双向各扫一遍 ----
    def m2o_pass(targets, sources, source_used):
        for z in sorted(targets, key=lambda v: (-abs(v.amount), v.excel_row)):
            if z.excel_row in used_z or z.amount == 0:
                continue
            t = abs(z.amount)
            cands = [v for v in sources if v.excel_row not in source_used
                     and v.amount * z.amount < 0 and abs(v.amount) <= t + TOL]
            cands.sort(key=lambda v: (-abs(v.amount), v.excel_row))
            if not cands:
                continue
            wrapped = [_Pos(v) for v in cands[:MAX_CANDS]]
            sols, _k = find_combinations(wrapped, t, min_items=2, max_items=MAX_COMBO, limit=5)
            for sol in sols:
                rows = [w.v for w in sol]
                # 正条数优先（净额配平而非正负抵消拼凑）
                if sum(v.amount for v in rows) + z.amount != 0:
                    continue
                for v in rows:
                    used_s.add(v.excel_row)
                used_z.add(z.excel_row)
                raw_pairs.append(MonthEndPair(0, tuple(rows), (z,), "多条凑和"))
                break

    rem_sa = [v for v in clean_sa if v.excel_row not in used_s]
    rem_zr = [v for v in clean_zr if v.excel_row not in used_z]
    # 2-a：多条干净 SA 凑一条 ZR（SA 正凑 ZR 负；SA 负凑 ZR 正）
    m2o_pass([z for z in rem_zr if z.amount < 0], [s for s in rem_sa if s.amount > 0], used_s)
    m2o_pass([z for z in rem_zr if z.amount > 0], [s for s in rem_sa if s.amount < 0], used_s)

    # 2-b：多条干净 ZR 凑一条 SA（一对多：用 SA 当目标，ZR 当来源）
    for s in sorted([v for v in clean_sa if v.excel_row not in used_s],
                    key=lambda v: (-abs(v.amount), v.excel_row)):
        t = abs(s.amount)
        cands = [z for z in clean_zr if z.excel_row not in used_z
                 and z.amount * s.amount < 0 and abs(z.amount) <= t + TOL]
        cands.sort(key=lambda v: (-abs(v.amount), v.excel_row))
        if not cands:
            continue
        wrapped = [_Pos(z) for z in cands[:MAX_CANDS]]
        sols, _k = find_combinations(wrapped, t, min_items=2, max_items=MAX_COMBO, limit=5)
        if sols:
            rows_z = [w.v for w in sols[0]]
            for z in rows_z:
                used_z.add(z.excel_row)
            used_s.add(s.excel_row)
            raw_pairs.append(MonthEndPair(0, (s,), tuple(rows_z), "一对多凑和"))

    # 过滤掉配对内正负混杂凑出的非 0 差（若有），并重新连续编号
    pairs = []
    for p in raw_pairs:
        if abs(p.sa_signed_total + p.zr_signed_total) <= TOL:
            pairs.append(MonthEndPair(len(pairs) + 1, p.sa_vouchers, p.zr_vouchers, p.note, p.kind))

    used_s_rows = {v.excel_row for p in pairs for v in p.sa_vouchers}
    used_z_rows = {v.excel_row for p in pairs for v in p.zr_vouchers}

    def why_sa(v):
        if not v.amount:
            return "金额为 0 或无法解析"
        if not v.voucher_no:
            return "缺少 SA 凭证号，无法用于网页查询"
        if v.excel_row in dup_sa_ids:
            return "SA 凭证号重复，网页按凭证号查询会多查，留在未配对供人工核对"
        return "剩余金额未能配平到干净键的对手方"

    def why_zr(v):
        if not v.amount:
            return "金额为 0 或无法解析"
        if has_zr_semicolon(v):
            return "ZR 文本含英文分号 ;，网页查询会拆成多条，留在未配对供人工核对"
        if v.excel_row in dup_zr_ids:
            return "ZR 文本重复，网页按文本查询会多查，留在未配对供人工核对"
        return "剩余金额未能配平到干净键的对手方"

    un_sa = tuple(Unmatched(v, why_sa(v)) for v in sa if v.excel_row not in used_s_rows)
    un_zr = tuple(Unmatched(v, why_zr(v)) for v in zr if v.excel_row not in used_z_rows)

    sa_net = sum((p.sa_signed_total for p in pairs), Decimal("0"))
    zr_net = sum((p.zr_signed_total for p in pairs), Decimal("0"))
    sa_abs = sum((sum(abs(v.amount) for v in p.sa_vouchers) for p in pairs), Decimal("0"))
    zr_abs = sum((sum(abs(v.amount) for v in p.zr_vouchers) for p in pairs), Decimal("0"))

    result = MonthEndResult(
        source_path=str(source_path or ""),
        source_mtime=source_mtime,
        headers=list(headers or []),
        sheet_name=sheet_name or "",
        sa=sa, zr=zr,
        pairs=tuple(pairs),
        unmatched_sa=un_sa,
        unmatched_zr=un_zr,
    )
    result.stats = {
        "sa_total": len(sa),
        "zr_total": len(zr),
        "pairs": len(pairs),
        "pair_two_plus_sa": sum(1 for p in pairs if len(p.sa_vouchers) > 1),
        "pair_two_plus_zr": sum(1 for p in pairs if len(p.zr_vouchers) > 1),
        "sa_selected_rows": sum(len(p.sa_vouchers) for p in pairs),
        "zr_selected_rows": sum(len(p.zr_vouchers) for p in pairs),
        "sa_selected_net": sa_net,
        "zr_selected_net": zr_net,
        "sa_selected_amount": sa_abs,
        "zr_selected_amount": zr_abs,
        "net_diff": sa_net + zr_net,
        "unmatched_sa": len(un_sa),
        "unmatched_zr": len(un_zr),
        "unmatched_sa_net": sum((u.voucher.amount or Decimal("0") for u in un_sa), Decimal("0")),
        "unmatched_zr_net": sum((u.voucher.amount or Decimal("0") for u in un_zr), Decimal("0")),
        "unmatched_sa_amount": sum((abs(u.voucher.amount or Decimal("0")) for u in un_sa), Decimal("0")),
        "unmatched_zr_amount": sum((abs(u.voucher.amount or Decimal("0")) for u in un_zr), Decimal("0")),
    }
    return result


def analyze_monthend(path, sheet=None) -> MonthEndResult:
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
    return build_monthend_result(sa, zr, source_path=str(path), source_mtime=mtime,
                                 headers=headers, sheet_name=chosen["name"])
