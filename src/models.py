"""数据模型：凭证、配对、未匹配项、可信度。

纯数据结构，**不 import 任何第三方库、不 import GUI**——引擎、导出、界面三方共用。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Optional

# 金额比较容差：两个 Decimal 差值不超过它即视为相等（防浮点/小数位噪声）
TOL = Decimal("0.005")


class Confidence(Enum):
    """配对可信度。值决定导出与界面里的排序与配色。"""

    STRICT = "strict"      # 高可信：同编号组内 本金 与 利息 双证吻合
    LOOSE = "loose"        # 低可信：同编号组内仅本金吻合（金额兜底）
    MARGIN = "margin"      # 低可信：保证金同额配对（无编号可用）
    NONE = "none"          # 未匹配

    @property
    def label(self) -> str:
        return {
            "strict": "高可信",
            "loose": "低可信·仅本金",
            "margin": "低可信·保证金同额",
            "none": "未匹配",
        }[self.value]


class Role(Enum):
    """一笔 SA 在配对里扮演的角色。"""

    PRINCIPAL = "principal"    # 退保证金本金
    INTEREST = "interest"      # 退保证金利息
    RECEIPT = "receipt"        # 收公众客商招标保证金（正额）

    @property
    def label(self) -> str:
        return {"principal": "本金", "interest": "利息", "receipt": "收保证金"}[self.value]


@dataclass(frozen=True)
class Voucher:
    """一行凭证。excel_row 是文件内 1 基行号，用作稳定且唯一的主键。"""

    excel_row: int
    kind: str                              # "SA"（企业账） | "ZR"（银行账）
    voucher_no: str
    vtype: str
    date: str
    amount: Optional[Decimal]              # 带符号；解析失败为 None
    text: str
    abstract: str = ""
    source: str = ""
    raw: tuple = ()                        # 原始列文本，界面/导出直接复用

    @property
    def abs_amount(self) -> Optional[Decimal]:
        return None if self.amount is None else abs(self.amount)

    @property
    def side_label(self) -> str:
        return "企业账(SA)" if self.kind == "SA" else "银行账(ZR)"


@dataclass(frozen=True)
class SaDetail:
    """配对里的一条 SA 侧明细（凭证 + 它在本次配对中的角色）。"""

    voucher: Voucher
    role: Role


@dataclass
class Pair:
    """一对清账配对：若干条 SA ↔ 若干条 ZR。"""

    index: int = 0                                     # 1 基序号，决定向导顺序
    confidence: Confidence = Confidence.NONE
    code: Optional[str] = None                         # 采用的编号（保证金队列为 None）
    candidates: tuple = ()                             # 严配的全部候选编号（>1 即多解）
    sa_details: tuple = ()                             # tuple[SaDetail, ...]
    zr_vouchers: tuple = ()                            # tuple[Voucher, ...]
    interest: Optional[Decimal] = None                 # ZR 结息额
    principal: Optional[Decimal] = None                # 派生本金 = |ZR金额| − 结息额
    note: str = ""

    @property
    def is_multi(self) -> bool:
        """是否多解（多个编号组都能满足等式，需要人工裁决）。"""
        return len(self.candidates) > 1

    def sa_copy_text(self) -> str:
        """SA 凭证号：纯编号、一条一行、去重、按原有顺序。"""
        seen, out = set(), []
        for d in self.sa_details:
            no = d.voucher.voucher_no
            if no and no not in seen:
                seen.add(no)
                out.append(no)
        return "\n".join(out)

    def zr_copy_text(self) -> str:
        """ZR 金额：两个小数、无货币符号、无千分位，一条一行。"""
        return "\n".join(fmt_amount(v.amount) for v in self.zr_vouchers)

    def zr_amount(self) -> Optional[Decimal]:
        if not self.zr_vouchers:
            return None
        total = Decimal("0")
        for v in self.zr_vouchers:
            if v.amount is not None:
                total += v.amount
        return total

    @property
    def sa_principal(self) -> Decimal:
        total = Decimal("0")
        for d in self.sa_details:
            if d.role is Role.PRINCIPAL and d.voucher.abs_amount is not None:
                total += d.voucher.abs_amount
        return total

    @property
    def sa_interest(self) -> Decimal:
        total = Decimal("0")
        for d in self.sa_details:
            if d.role is Role.INTEREST and d.voucher.abs_amount is not None:
                total += d.voucher.abs_amount
        return total

    @property
    def sa_receipt(self) -> Decimal:
        total = Decimal("0")
        for d in self.sa_details:
            if d.role is Role.RECEIPT and d.voucher.abs_amount is not None:
                total += d.voucher.abs_amount
        return total

    def diff(self) -> Decimal:
        """SA 侧合计（取绝对值的本金+利息+收款）与 ZR 金额的差额，应为 0。"""
        zr = self.zr_amount()
        if zr is None:
            return Decimal("0")
        return self.sa_principal + self.sa_interest + self.sa_receipt - abs(zr)

    @property
    def sa_rows(self) -> tuple:
        return tuple(d.voucher.excel_row for d in self.sa_details)

    @property
    def zr_rows(self) -> tuple:
        return tuple(v.excel_row for v in self.zr_vouchers)


_CONF_RANK = {Confidence.STRICT: 0, Confidence.LOOSE: 1, Confidence.MARGIN: 2,
              Confidence.NONE: 9}


@dataclass
class Screen:
    """一屏 = 一个编号组，或一个保证金同额组。

    **为什么要有这一层**：同一编号下可能有几十条配对（实测最大 24 条），
    用户要一次性把整组的企业账凭证号 / 银行账金额复制出去，而不是一条一条来。
    所以**界面与导出的展示单位是「屏」，配对的粒度仍然是 `Pair`**。

    ⚠️ 与 `MatchResult.groups` 的区别：`groups` 是「编号 → 该编号下的 SA 凭证三桶
    （本金/利息/正额收款）」，是引擎分组时用的中间结构；`Screen` 是**配对结果**的归并，
    屏内每一对的明细都已经确定好了。
    """

    order: int = 0                                  # 1 基屏序号，决定翻屏顺序
    kind: str = "code"                              # "code" 编号屏 | "amount" 保证金金额屏
                                                    # | "dup" 需核对屏（银行账文本重复，
                                                    #   见 engine.split_text_risky）
    key: str = ""                                   # 稳定唯一键："C:<编号>" / "A:margin:<金额>"
    code: Optional[str] = None                      # kind=="code" 时有效
    amount: Optional[Decimal] = None                # kind=="amount" 时有效（|ZR 金额|）
    pairs: tuple = ()                               # tuple[Pair, ...]，按首现顺序
    # kind=="dup" 时由引擎填：本屏的文本在整张表里还有别的行，网页会多命中几行
    dup_extra: int = 0                              # 预计多命中行数（= 命中数 − 本屏行数）
    dup_texts: int = 0                              # 覆盖不全的文本个数

    @property
    def is_dup(self) -> bool:
        """是否是「需核对」屏（银行账文本在整张表里重复、网页搜索会多命中）。"""
        return self.kind == "dup"

    # ------------------------------------------------------------------ 计数
    @property
    def pair_count(self) -> int:
        return len(self.pairs)

    @property
    def multi_pairs(self) -> tuple:
        return tuple(p for p in self.pairs if p.is_multi)

    @property
    def is_multi_count(self) -> int:
        return sum(1 for p in self.pairs if p.is_multi)

    @property
    def indexes(self) -> tuple:
        return tuple(p.index for p in self.pairs)

    @property
    def label(self) -> str:
        if self.kind == "code":
            return f"编号 {self.code}"
        if self.kind == "dup":
            return f"需核对 · 文本重复 {self.pair_count} 对"
        return f"保证金同额 {fmt_amount_display(self.amount)}"

    # ------------------------------------------------- 展平（带「组内第几对」序号）
    def sa_rows_with_ordinal(self) -> list:
        """[(组内第几对(1基), SaDetail), ...] —— 让「哪几条 SA 属于同一条 ZR」一眼可读。"""
        out = []
        for n, p in enumerate(self.pairs, start=1):
            for d in p.sa_details:
                out.append((n, d))
        return out

    def zr_rows_with_ordinal(self) -> list:
        """[(组内第几对(1基), Pair, Voucher), ...] —— 当前引擎每对恒为 1 条 ZR。"""
        out = []
        for n, p in enumerate(self.pairs, start=1):
            for v in p.zr_vouchers:
                out.append((n, p, v))
        return out

    # ------------------------------------------------------------ 整组复制文本
    def sa_copy_text(self) -> str:
        """整屏的企业账凭证号：跨对并集、按凭证号去重、保持出现顺序。"""
        seen, out = set(), []
        for _n, d in self.sa_rows_with_ordinal():
            no = d.voucher.voucher_no
            if no and no not in seen:
                seen.add(no)
                out.append(no)
        return "\n".join(out)

    def zr_copy_text(self) -> str:
        """整屏的银行账金额：**不去重**——保证金同额屏里本来就有一堆相同的金额，
        它们是不同的银行账行，去重会把要粘的条数弄少。"""
        return "\n".join(fmt_amount(v.amount) for _n, _p, v in self.zr_rows_with_ordinal())

    def zr_no_copy_text(self) -> str:
        """整屏的银行账凭证号：并集 + 去重 + 保序。"""
        seen, out = set(), []
        for _n, _p, v in self.zr_rows_with_ordinal():
            if v.voucher_no and v.voucher_no not in seen:
                seen.add(v.voucher_no)
                out.append(v.voucher_no)
        return "\n".join(out)

    def zr_text_copy_text(self) -> str:
        """整屏的银行账**文本**：并集 + 保序 + 单行化。

        2026-10-14 起网页右侧填的是**文本**（原来是金额），所以要有这一份取值。
        ⚠️ 单行化不能省：网页「批量粘贴」按行拆分，文本里混进换行会多粘出一条。
        ⚠️ 去重：网页「文本」筛选是**值集合匹配**，重复值没有意义，只会把粘贴内容撑长。
        """
        seen, out = set(), []
        for _n, _p, v in self.zr_rows_with_ordinal():
            t = "" if v.text is None else str(v.text)
            for ch in ("\r", "\n", "\t"):
                t = t.replace(ch, "")
            t = t.strip()
            if t and t not in seen:
                seen.add(t)
                out.append(t)
        return "\n".join(out)

    # ------------------------------------------------------------ 屏级派生量
    @property
    def sa_principal(self) -> Decimal:
        return sum((p.sa_principal for p in self.pairs), Decimal("0"))

    @property
    def sa_interest(self) -> Decimal:
        return sum((p.sa_interest for p in self.pairs), Decimal("0"))

    @property
    def sa_receipt(self) -> Decimal:
        return sum((p.sa_receipt for p in self.pairs), Decimal("0"))

    def zr_amount(self) -> Optional[Decimal]:
        """屏内 ZR 金额合计（带符号）。空屏返回 None。"""
        if not self.pairs:
            return None
        total = Decimal("0")
        for p in self.pairs:
            value = p.zr_amount()
            if value is not None:
                total += value
        return total

    def diff(self) -> Decimal:
        """屏级差异 = 各对差异之和。

        ⚠️ 含「低可信·仅本金」的屏差异恒不为 0（那一层只配了本金、没并利息行），
        这是预期而非错误，界面/导出都**不要**标红。
        """
        return sum((p.diff() for p in self.pairs), Decimal("0"))

    # ------------------------------------------------------------------ 徽章
    def confidence_summary(self) -> tuple:
        """((Confidence, 条数), ...)，按 高可信 → 仅本金 → 保证金 排序。"""
        counts = {}
        for p in self.pairs:
            counts[p.confidence] = counts.get(p.confidence, 0) + 1
        return tuple(sorted(counts.items(), key=lambda kv: _CONF_RANK.get(kv[0], 9)))

    @property
    def primary_confidence(self) -> Confidence:
        """屏里最高的一档（用于徽章配色）。"""
        summary = self.confidence_summary()
        return summary[0][0] if summary else Confidence.NONE

    @property
    def is_mixed(self) -> bool:
        return len(self.confidence_summary()) > 1

    @property
    def is_margin(self) -> bool:
        return self.kind == "amount"

    def note(self) -> str:
        """屏级提示：混合可信 / 多解 / 保证金同额语义 / 需核对。"""
        parts = []
        if self.is_dup:
            rows = sum(len(p.zr_vouchers) for p in self.pairs)
            hits = rows + self.dup_extra
            parts.append(
                "⚠️ 本屏需要人工核对：这些对的**银行账文本在整张表里还有别的行** ——"
                "网页按「文本」筛选是值集合匹配，会把它们一起查出来"
                f"（本屏 {rows} 行，预计查出 {hits} 行，多 {self.dup_extra} 行，"
                f"涉及 {self.dup_texts} 个文本）。\n"
                "所以**自动清账会卡在表尾金额对账、不会点清账**（这是保护，不是故障）："
                "请人工核对后在网页里把多出来的行取消勾选，或手工逐条勾选本屏那几行。")
        summary = self.confidence_summary()
        if len(summary) > 1:
            parts.append("本屏混有两个可信度："
                         + "、".join(f"{c.label} {n} 对" for c, n in summary))
        if self.is_multi_count:
            parts.append(
                f"本屏有 {self.is_multi_count} 对是「多解」：金额完全一致、只是编号组不同，"
                "程序按最冷门优先挑了一个。金额配平不受影响，但与哪个项目编号对应需要人工判断。")
        if self.is_margin:
            parts.append("本屏按「银行账金额相同」归拢，**只表示金额相同，不代表属于同一笔业务**。")
        if self.pair_count == 1:
            parts.append("本屏仅 1 对。")
        return "\n".join(parts)

    # ------------------------------------------------------------------ 已处理
    def is_done(self, processed) -> bool:
        """屏已处理 = 屏内所有对都已处理。这样进度仍然按 pair.index 存，不用改 schema。"""
        return bool(self.pairs) and all(p.index in processed for p in self.pairs)

    def done_pair_count(self, processed) -> int:
        return sum(1 for p in self.pairs if p.index in processed)


@dataclass(frozen=True)
class Unmatched:
    """未匹配的凭证 + 原因。"""

    voucher: Voucher
    reason: str


@dataclass
class MatchResult:
    source_path: str
    source_mtime: float
    sa: list = field(default_factory=list)             # 全部 SA 行（原序）
    zr: list = field(default_factory=list)             # 全部 ZR 行（原序）
    headers: list = field(default_factory=list)
    sheet_name: str = ""
    pairs: list = field(default_factory=list)          # 全部配对（已排序、已编号）
    screens: list = field(default_factory=list)        # ★ 按编号/金额归并后的「屏」，界面与导出的展示单位
    screen_of_pair: dict = field(default_factory=dict)  # pair.index -> Screen
    unmatched_sa: list = field(default_factory=list)
    unmatched_zr: list = field(default_factory=list)
    # ⚠️ groups 是「编号 -> (本金行, 利息行, 正额收款行)」三桶，引擎分组用的中间结构；
    #    展示用的归并请看 screens，两者语义不同，别混用。
    groups: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)

    def find(self, index: int) -> Optional[Pair]:
        for p in self.pairs:
            if p.index == index:
                return p
        return None

    def screen_of(self, pair_index: int) -> Optional[Screen]:
        return self.screen_of_pair.get(pair_index)

    @property
    def screen_count(self) -> int:
        return len(self.screens)

    def count(self, conf: Confidence) -> int:
        return sum(1 for p in self.pairs if p.confidence is conf)

    def done_pair_count(self, processed) -> int:
        return sum(1 for p in self.pairs if p.index in processed)

    def done_screen_count(self, processed) -> int:
        return sum(1 for s in self.screens if s.is_done(processed))

    def fingerprint(self) -> str:
        """结果指纹：同输入两次运行必须完全一致。进度记忆也用它防串文件。

        ⚠️ 只遍历 `pairs`，不含 `screens`——分屏是从已排序的 pairs 派生的，
        改分屏规则不该让进度失效。
        """
        import hashlib

        parts = [self.source_path]
        for p in self.pairs:
            parts.append("|".join((
                str(p.index), p.confidence.value, p.code or "",
                ",".join(str(r) for r in sorted(p.sa_rows)),
                ",".join(str(r) for r in p.zr_rows),
                str(p.interest), str(p.principal),
            )))
        blob = "\n".join(parts).encode("utf-8")
        return hashlib.sha1(blob).hexdigest()[:16]


def fmt_amount(value: Optional[Decimal]) -> str:
    """金额显示/复制格式：两个小数、无千分位、保留负号。None → 空串。"""
    if value is None:
        return ""
    return f"{value:.2f}"


def fmt_amount_display(value: Optional[Decimal]) -> str:
    """金额给人看的格式：带千分位。"""
    if value is None:
        return ""
    return f"{value:,.2f}"
