# -*- coding: utf-8 -*-
"""收款对账清账的配对引擎（一对一）。纯逻辑，**禁止 import PySide6**。

与公诚模式的差别
----------------
- 公诚：靠「项目编号 + 本金/利息」把若干条 SA 与若干条 ZR 配成一组（一屏）
- 收款：**一对一** —— SA 正额 ↔ ZR 同额负数，且 ZR 文本里含
  SA 文本中提取出的**收款对象名**，双重条件缩小范围

文本规律（实测 45/45 提取成功）
------------------------------
- SA：`收中国电信股份有限公司广东分公司款项` / `…未确认款项`
  → 正则 `收(.+?)(未确认)?款项`
- ZR：`261000110TX2500339085#结算收款业务-…_中国电信股份有限公司广东分公司_6202000000000000009`
  结构不统一（还有「结算收款业务-支撑费代理…长讯通信服务有限公司（银行入账时间：…）」这种），
  所以**不从 ZR 提名字**，改为反查「ZR 文本是否包含 SA 提的名字」——稳且与数据形态无关。

确定性铁律（与公诚引擎一致）
---------------------------
1. 输出顺序全部来自输入原序（SA/ZR 都按行号升序），不依赖 set 迭代序
2. 金额一律 `Decimal`，判等走 `engine.eq()`（容差 0.005）
3. 同一输入跑两次，`ReceiptResult.fingerprint()` 必须一致
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from engine import eq
from models import Unmatched, Voucher, fmt_amount, fmt_amount_display
from textutil import one_line as _one_line          # 唯一来源：见 textutil.one_line

# 收款对象：`收XXX款项` / `收XXX未确认款项`，XXX 不含「款项」二字。
# ⚠️ 「未确认」必须吃掉：漏掉的话会提出「中国电信股份有限公司广东分公司未确认」，
#    拿去 ZR 文本里找不到（ZR 侧只有「…广东分公司」）—— 实测因此漏配 13 对。
PAYEE_RE = re.compile(r"^收(.+?)(?:未确认)?款项$")
# 宽松兜底：款项后面还跟着说明文字时用
PAYEE_LOOSE_RE = re.compile(r"^收(.+?)(?:未确认)?款项")


def extract_payee(text) -> str:
    """从 SA 文本里提收款对象名；提不到返回空串。

    先试严格形态（整串就是「收…款项」），再退一步允许后缀，
    绝不贪心匹配到句尾 —— 否则会把说明文字一起吃进来。
    """
    t = one_line(text)
    if not t:
        return ""
    m = PAYEE_RE.match(t)
    if m:
        return m.group(1).strip()
    m = PAYEE_LOOSE_RE.match(t)
    return m.group(1).strip() if m else ""


def one_line(text) -> str:      # noqa: F811
    """兼容别名 —— 实现见 `textutil.one_line`（三处口径共用一个）。"""
    return _one_line(text)


# --------------------------------------------------------------------------- #
# 数据模型
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class ReceiptPair:
    """一对收款配对。`index` 是 1 基序号 —— 界面左右两栏就是按它对齐的。"""

    index: int
    sa: Voucher
    zr: Voucher
    payee: str = ""          # 从 SA 文本提出的收款对象名
    note: str = ""           # 「同额多解，按顺序配对」之类的提醒

    @property
    def amount(self) -> Optional[Decimal]:
        """配对金额（取绝对值；SA 正额与 ZR 负额绝对值相等）。"""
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
class ReceiptResult:
    """收款模式的分析结果：一对一配对表 + 未匹配清单。"""

    source_path: str = ""
    source_mtime: float = 0.0
    headers: list = field(default_factory=list)
    sheet_name: str = ""
    sa: list = field(default_factory=list)            # 全部 SA（原序）
    zr: list = field(default_factory=list)            # 全部 ZR（原序）
    pairs: list = field(default_factory=list)         # tuple[ReceiptPair]，1 基序号
    unmatched_sa: list = field(default_factory=list)  # tuple[Unmatched]：SA 正额没配上
    unmatched_zr: list = field(default_factory=list)  # tuple[Unmatched]：ZR 负额没配上
    stats: dict = field(default_factory=dict)

    # ------------------------------------------------------------------ 复制文本
    def sa_texts(self) -> list:
        """左栏要填进网页的文本（一条一行、单行化）。"""
        return [p.sa_text for p in self.pairs]

    def zr_texts(self) -> list:
        """右栏要填进网页的文本。"""
        return [p.zr_text for p in self.pairs]

    def batches(self, size, start=1) -> list:
        """按 size 分批；size 为 None 或 <=0 表示不分批（全部一批）。

        `start` 是**起始序号**（1 基，即 `pair.index`）：已经清掉的对不必重来 ——
        从第 N 对开始往后跑即可（2026-10-12 加了「起始序号」控件，就是因为
        重跑时第一批已经不在「待清账」列表里了，硬跑只会卡在第一批）。

        返回 `[[ReceiptPair, ...], ...]`，每批保持原顺序 —— 序号因此天然连续。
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
                                   p.payee)))
        blob = "\n".join(parts).encode("utf-8")
        return hashlib.sha1(blob).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# 配对
# --------------------------------------------------------------------------- #

def _why_sa_unmatched(sa: Voucher, payee: str, zr_neg, used) -> str:
    """SA 正额没配上时，给出人话原因（排查全靠它）。"""
    amt = sa.abs_amount
    same = [z for z in zr_neg if eq(z.abs_amount, amt)]
    if not same:
        return "银行账里没有同额负数（应有一条 -%s）" % fmt_amount_display(amt)
    free = [z for z in same if z.excel_row not in used]
    if not free:
        return "同额负数共 %d 条，但都已被前面的配对用掉" % len(same)
    if not payee:
        return "SA 文本里提不出收款对象（应为「收…款项」形态）"
    return "同额负数有 %d 条，但文本里都不含收款对象「%s」" % (len(free), payee)


def _why_zr_unmatched(zr: Voucher, sa_pos) -> str:
    """ZR 负额剩下的：多半不是收款业务（双向委贷资金池 / 支撑费代理…）。"""
    amt = zr.abs_amount
    same = [v for v in sa_pos if eq(v.abs_amount, amt)]
    if not same:
        return "企业账里没有同额正数（该笔不属于收款业务）"
    payees = [extract_payee(v.text) for v in same]
    return ("同额企业账有 %d 条，收款对象为 %s，与本文本不匹配"
            % (len(same), "、".join(p or "?" for p in payees[:3])))


def build_receipt_result(sa, zr, source_path="", source_mtime=0.0,
                         headers=None, sheet_name="") -> ReceiptResult:
    """一对一配对：SA 正额 ↔ ZR 同额负数 + 文本含同一收款对象名。

    ⚠️ 同额多解（金额与收款对象名都相同，数据上不可区分）→ **按出现顺序两两配**，
    并在 note 里标注提醒人工核对。这是用户 2026-10-12 拍板的口径。
    ⚠️ SA 凭证号在表内重复的**不参与配对**（2026-12-01 用户最终拍板：剔除版，
    绝对准确优先 —— 网页按凭证编号查询会多查出几行、金额平不了），直接进未匹配
    并写明原因。
    ⚠️ ZR 文本在表内重复的同样**整对剔除**（2026-12-01：网页按文本查询同样会多查几行）。
    """
    from engine import (dup_sa_numbers, dup_sa_reason, dup_zr_reason, dup_zr_texts,
                        is_dup_sa, is_dup_zr)

    sa = sorted(sa, key=lambda v: v.excel_row)
    zr = sorted(zr, key=lambda v: v.excel_row)
    dups = dup_sa_numbers(sa)
    zr_dups = dup_zr_texts(zr)
    sa_pos = [v for v in sa if v.amount is not None and v.amount > 0]
    zr_neg = [v for v in zr if v.amount is not None and v.amount < 0]
    zr_pool = [v for v in zr_neg if not is_dup_zr(v, zr_dups)]   # 参与配对的 ZR

    # 同额多解组：同一「金额 + 收款对象」有多条 SA → 整组都是顺序配对出来的，
    # **每一对都要提醒人工核对**（不能只提醒还有多候选的那几对：
    # 组里最后一条配对时只剩一个候选，但它同样不可区分）。
    # 凭证号重复的 SA 不进组计数（它们根本不配）。
    group_size = {}
    for v in sa_pos:
        if is_dup_sa(v, dups):
            continue
        payee = extract_payee(v.text)
        if payee and v.abs_amount is not None:
            key = (v.abs_amount, payee)
            group_size[key] = group_size.get(key, 0) + 1

    used = set()
    pairs, unmatched_sa = [], []
    for v in sa_pos:
        payee = extract_payee(v.text)
        if is_dup_sa(v, dups):
            unmatched_sa.append(Unmatched(v, dup_sa_reason(v, dups)))
            continue
        cands = [z for z in zr_pool
                 if z.excel_row not in used
                 and eq(z.abs_amount, v.abs_amount)
                 and payee and payee in one_line(z.text)]
        if not cands:
            unmatched_sa.append(Unmatched(v, _why_sa_unmatched(v, payee, zr_pool, used)))
            continue
        z = cands[0]                      # 同额多解 → 按顺序取第一条未被占用的
        used.add(z.excel_row)
        note = ""
        size = group_size.get((v.abs_amount, payee), 1)
        if size > 1:
            note = ("同额多解：本组共 %d 条金额与收款对象都相同，已按出现顺序配对，"
                    "请人工核对" % size)
        pairs.append(ReceiptPair(index=len(pairs) + 1, sa=v, zr=z, payee=payee, note=note))

    # 凭证号重复的 SA / 文本重复的 ZR 被剔除后，剩下的各自进未匹配。
    unmatched_zr = []
    for z in zr_neg:
        if z.excel_row in used:
            continue
        if is_dup_zr(z, zr_dups):
            unmatched_zr.append(Unmatched(z, dup_zr_reason(z, zr_dups)))
        else:
            unmatched_zr.append(Unmatched(z, _why_zr_unmatched(
                z, [v for v in sa_pos if not is_dup_sa(v, dups)])))

    result = ReceiptResult(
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

def analyze_receipt(path, sheet=None) -> ReceiptResult:
    """一步到位：读文件 → 一对一配对 → 返回 ReceiptResult。"""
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
    return build_receipt_result(sa, zr, source_path=str(path), source_mtime=mtime,
                                headers=headers, sheet_name=chosen["name"])
