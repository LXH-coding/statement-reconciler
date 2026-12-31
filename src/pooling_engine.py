# -*- coding: utf-8 -*-
"""资金归集对账清账的配对引擎。纯逻辑，**禁止 import PySide6**。

业务口径（用户 2026-10-13 定）
------------------------------
1. **先按文本缩小范围**（导出表里不止资金归集一种业务）：
   - SA 文本含「资金归集」—— 实测这份导出 293/293 都是「中信银行资金归集」；
   - ZR 文本含「归集」或「下拨」，形态是
     `1000000143830_归集NO:GZ0002,GZ5235_1000000143830_广东省通信产业服务有限公司_6202000000000000005`
     （「下拨」同构）。**注意这两个词只用来收窄范围，不用来配对**
     —— 用户说文本「一般」含这些字，不是铁律。
2. **金额正负相反、绝对值相等**才算一对：
   - SA `+17,602,206.66` ↔ ZR `-17,602,206.66`
   - SA `-50,000.00`     ↔ ZR `+50,000.00`
   ⚠️ 与收款模式**相反**：收款是单向的「SA 正额 ↔ ZR 同额负数」；
   资金归集是**双向**的（归集时 SA 为负、下拨时 SA 为正），所以判据是
   `符号相反` + `|金额| 相等`，而不是「SA 必须为正」。
3. **方向自洽**（额外判据，实测 293/293 成立，只用于同额多解时再筛一刀）：
   SA 为负 = 归集（资金上划到总部）↔ ZR 文本为「归集」；
   SA 为正 = 下拨（总部把钱拨下来）↔ ZR 文本为「下拨」。
   万一数据里出现反例也**不会漏配** —— 方向筛不出候选时会退回只按金额配。
4. **同额多解**（金额、方向都相同，数据上不可区分）→ 按出现顺序两两配，
   并在 `note` 里标注让人工核对（与收款模式同一口径）。

确定性铁律（与另两个引擎一致）
------------------------------
1. 输出顺序全部来自输入原序（SA/ZR 都按行号升序），不依赖 set 迭代序
2. 金额一律 `Decimal`，判等走 `engine.eq()`（容差 0.005）
3. 同一输入跑两次，`PoolingResult.fingerprint()` 必须一致

实测（`清账管理全部导出 (4).xlsx`，293 SA + 293 ZR）：**293 对全配平、
零未匹配、零剩余**，其中 SA 负↔归集 236 对、SA 正↔下拨 57 对，方向 100% 一致。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from engine import eq
from models import Unmatched, Voucher, fmt_amount, fmt_amount_display

# 范围收窄用的关键词（只做「是不是这类业务」的判断，不参与配对）
SA_KEYWORD = "资金归集"
ZR_COLLECT = "归集"
ZR_DISBURSE = "下拨"
ZR_KEYWORDS = (ZR_COLLECT, ZR_DISBURSE)


def one_line(text) -> str:
    """清洗成单行：网页「批量粘贴」按行拆分，文本里绝不能有换行。

    （与 `receipt_engine.one_line` 同一个实现 —— 两个引擎刻意保持互不 import，
      这点小重复换来「改一个不会连带弄坏另一个」。）
    """
    t = "" if text is None else str(text)
    for ch in ("\r", "\n", "\t"):
        t = t.replace(ch, "")
    return t.strip()


def direction_of(text) -> str:
    """ZR 文本的方向：「归集」/「下拨」；都不是返回空串。"""
    t = one_line(text)
    for word in ZR_KEYWORDS:
        if word in t:
            return word
    return ""


def is_pooling_sa(voucher) -> bool:
    """这条企业账算不算资金归集业务。"""
    return SA_KEYWORD in one_line(voucher.text)


def is_pooling_zr(voucher) -> bool:
    """这条银行账算不算资金归集业务（文本里带「归集」或「下拨」）。"""
    return direction_of(voucher.text) != ""


def expected_direction(amount) -> str:
    """SA 金额对应的应有方向：为负 = 归集，为正 = 下拨。"""
    if amount is None:
        return ""
    return ZR_COLLECT if amount < 0 else ZR_DISBURSE


# --------------------------------------------------------------------------- #
# 数据模型
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class PoolingPair:
    """一对资金归集配对。`index` 是 1 基序号 —— 界面左右两栏就是按它对齐的。"""

    index: int
    sa: Voucher
    zr: Voucher
    direction: str = ""      # ZR 的方向：归集 / 下拨
    note: str = ""           # 「同额多解，按顺序配对」之类的提醒

    @property
    def amount(self) -> Optional[Decimal]:
        """配对金额（取绝对值：SA 与 ZR 绝对值相等、符号相反）。"""
        return self.sa.abs_amount if self.sa.abs_amount is not None else self.zr.abs_amount

    @property
    def sa_text(self) -> str:
        return one_line(self.sa.text)

    @property
    def zr_text(self) -> str:
        return one_line(self.zr.text)

    @property
    def is_multi(self) -> bool:
        return bool(self.note)

    def sa_lines(self) -> list:
        """左侧要粘进网页「凭证编号」的行（一条一行）。

        ⚠️ 网页载荷 / 两个复制按钮 / 自动填单**共用这一个取值**——
        金额配平模式那边一对可能占两行（本金条 + 利息条），所以接口统一成
        「返回行列表」而不是「取 voucher_no 属性」（见 `balance_engine.BalancePair`）。
        """
        return [self.sa.voucher_no] if self.sa.voucher_no else []

    def zr_lines(self) -> list:
        """右侧要粘进网页「文本」的行。"""
        return [self.zr_text] if self.zr_text else []


@dataclass
class PoolingResult:
    """资金归集模式的分析结果：一对一配对表 + 未匹配清单。"""

    source_path: str = ""
    source_mtime: float = 0.0
    headers: list = field(default_factory=list)
    sheet_name: str = ""
    sa: list = field(default_factory=list)            # 全部 SA（原序）
    zr: list = field(default_factory=list)            # 全部 ZR（原序）
    pairs: list = field(default_factory=list)         # tuple[PoolingPair]，1 基序号
    unmatched_sa: list = field(default_factory=list)  # 范围内但没配上的 SA
    unmatched_zr: list = field(default_factory=list)  # 范围内但没配上的 ZR
    stats: dict = field(default_factory=dict)

    # ------------------------------------------------------------------ 复制文本
    def sa_texts(self) -> list:
        """左栏要填进网页的文本（SA 凭证号，一条一行、单行化）。"""
        return [p.sa_text for p in self.pairs]

    def zr_texts(self) -> list:
        """右栏要填进网页的文本（ZR 全串文本）。"""
        return [p.zr_text for p in self.pairs]

    def batches(self, size, start=1) -> list:
        """按 size 分批；size 为 None 或 <=0 表示不分批（全部一批）。

        `start` 是**起始序号**（1 基，即 `pair.index`）：已经清掉的对不必重来
        —— 它们已不在网页「待清账」列表里，硬跑只会卡在第一批。
        返回 `[[PoolingPair, ...], ...]`，每批保持原顺序 —— 序号因此天然连续。
        """
        first = max(1, int(start or 1))
        pairs = [p for p in self.pairs if p.index >= first]
        if not size or size <= 0 or size >= len(pairs):
            return [pairs] if pairs else []
        return [pairs[i:i + size] for i in range(0, len(pairs), size)]

    def fingerprint(self) -> str:
        parts = [self.source_path]
        for p in self.pairs:
            parts.append("|".join((str(p.index), str(p.sa.excel_row), str(p.zr.excel_row),
                                   p.direction)))
        blob = "\n".join(parts).encode("utf-8")
        return hashlib.sha1(blob).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# 配对
# --------------------------------------------------------------------------- #

def _why_sa_unmatched(sa: Voucher, zr_scope, used) -> str:
    """SA 没配上时给出人话原因（排查全靠它）。"""
    amt = sa.abs_amount
    same = [z for z in zr_scope if eq(z.abs_amount, amt)]
    if not same:
        return "银行账里没有同额的记录（应有一条 %s%s）" % (
            "-" if (sa.amount or 0) > 0 else "+", fmt_amount_display(amt))
    same_sign = [z for z in same if z.amount is not None
                 and sa.amount is not None and z.amount * sa.amount > 0]
    if len(same_sign) == len(same):
        return ("同额的一条同号了（%s）—— 资金归集要求正负相反"
                % "、".join(fmt_amount_display(z.amount) for z in same_sign[:3]))
    free = [z for z in same if z.excel_row not in used]
    if not free:
        return "同额记录共 %d 条，但都已被前面的配对用掉" % len(same)
    return ("同额反向的有 %d 条未被占用，但方向都不是「%s」"
            % (len(free), expected_direction(sa.amount) or "?"))


def _why_zr_unmatched(zr: Voucher) -> str:
    """范围内 ZR 剩下的：多半是另一方向没有对应的企业账。"""
    amt = abs(zr.amount) if zr.amount is not None else None
    return ("企业账里没有同额反向的记录（应有一条 %s%s）"
            % ("-" if (zr.amount or 0) > 0 else "+",
               fmt_amount_display(amt) if amt is not None else "?"))


def build_pooling_result(sa, zr, source_path="", source_mtime=0.0,
                         headers=None, sheet_name="") -> PoolingResult:
    """资金归集配对：**同额反向**（SA 与 ZR 绝对值相等、符号相反）。

    范围先按文本收窄（SA 含「资金归集」，ZR 含「归集」/「下拨」），
    再按金额配；同额多解时用方向（归集/下拨）再筛一刀，仍多解则按出现顺序配并标注。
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
    sa_scope = [v for v in sa if is_pooling_sa(v) and v.amount is not None and v.amount != 0]
    zr_scope = [v for v in zr if is_pooling_zr(v) and v.amount is not None and v.amount != 0]
    zr_pool = [v for v in zr_scope if not is_dup_zr(v, zr_dups)]   # 参与配对的 ZR

    # 同额多解组：同一「金额 + 符号」有多条 SA → 整组都是顺序配对出来的，
    # **每一对都要提醒人工核对**（不能只提醒还有多候选的那几对：
    # 组里最后一条配对时只剩一个候选，但它同样不可区分）。
    # 凭证号重复的 SA 不进组计数（它们根本不配）。
    group_size = {}
    for v in sa_scope:
        if is_dup_sa(v, dups):
            continue
        key = (v.abs_amount, v.amount > 0)
        group_size[key] = group_size.get(key, 0) + 1

    used = set()
    pairs, unmatched_sa = [], []
    for v in sa_scope:
        if is_dup_sa(v, dups):
            unmatched_sa.append(Unmatched(v, dup_sa_reason(v, dups)))
            continue
        cands = [z for z in zr_pool
                 if z.excel_row not in used
                 and z.amount is not None and v.amount is not None
                 and z.amount * v.amount < 0            # 正负相反
                 and eq(abs(z.amount), abs(v.amount))]  # 绝对值相等
        if not cands:
            unmatched_sa.append(Unmatched(v, _why_sa_unmatched(v, zr_pool, used)))
            continue
        # 方向自洽（归集/下拨）只用来再筛一刀；筛完为空就退回全部候选，宁可配也不漏
        want = expected_direction(v.amount)
        prefer = [z for z in cands if direction_of(z.text) == want]
        z = (prefer or cands)[0]                       # 同额多解 → 按顺序取第一条未占用的
        used.add(z.excel_row)
        note = ""
        size = group_size.get((v.abs_amount, v.amount > 0), 1)
        if size > 1:
            note = ("同额多解：本组共 %d 条金额与方向都相同，已按出现顺序配对，"
                    "请人工核对" % size)
        pairs.append(PoolingPair(index=len(pairs) + 1, sa=v, zr=z,
                                 direction=direction_of(z.text), note=note))

    unmatched_zr = []
    for z in zr_scope:
        if z.excel_row in used:
            continue
        if is_dup_zr(z, zr_dups):
            unmatched_zr.append(Unmatched(z, dup_zr_reason(z, zr_dups)))
        else:
            unmatched_zr.append(Unmatched(z, _why_zr_unmatched(z)))

    result = PoolingResult(
        source_path=str(source_path), source_mtime=source_mtime,
        headers=list(headers or []), sheet_name=sheet_name,
        sa=sa, zr=zr, pairs=pairs,
        unmatched_sa=unmatched_sa, unmatched_zr=unmatched_zr,
    )
    collect = sum(1 for p in pairs if p.direction == ZR_COLLECT)
    disburse = sum(1 for p in pairs if p.direction == ZR_DISBURSE)
    result.stats = {
        "sa_total": len(sa),
        "zr_total": len(zr),
        "sa_scope": len(sa_scope),
        "zr_scope": len(zr_scope),
        "sa_out_scope": len(sa) - len(sa_scope),
        "zr_out_scope": len(zr) - len(zr_scope),
        "collect": collect,          # 归集（SA 负）对数
        "disburse": disburse,        # 下拨（SA 正）对数
        "pairs": len(pairs),
        "multi": sum(1 for p in pairs if p.is_multi),
        "dup_sa_skipped": sum(1 for u in unmatched_sa if "凭证编号" in u.reason
                              and "次" in u.reason),
        "dup_zr_skipped": sum(1 for u in unmatched_zr if "文本在本表出现了" in u.reason),
        "unmatched_sa": len(unmatched_sa),
        "unmatched_zr": len(unmatched_zr),
        "amount_total": sum((p.amount or Decimal("0") for p in pairs), Decimal("0")),
    }
    return result


# --------------------------------------------------------------------------- #
# 对外入口
# --------------------------------------------------------------------------- #

def analyze_pooling(path, sheet=None) -> PoolingResult:
    """一步到位：读文件 → 资金归集配对 → 返回 PoolingResult。"""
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
    return build_pooling_result(sa, zr, source_path=str(path), source_mtime=mtime,
                                headers=headers, sheet_name=chosen["name"])
