# -*- coding: utf-8 -*-
"""「金额配平快捷模式」的配对引擎。纯逻辑，**禁止 import PySide6**。

用户 2026-10-15 定的三条规则
---------------------------
① **收款类**（SA 文本能提出「收…款项」的对象名）→ 收款模式的规则：
   对象名 + 同额（SA +5,000.00 ↔ ZR −5,000.00）。
   🔴 **收款类只走这一条规则**（用户 2026-10-16）：「文本中是收款类型的只能用
   收款类型匹配规则，不能混到本金加利息中去匹配」。所以收款类**不参与**
   下面任何金额配平 —— 它单独的候选池（`RCPT`），配不上就进未匹配，
   绝不被拿去"凑数"（实测踩过：`收安徽航辰…款项 -4,000.00` 被和
   `退保证金…四分利息 -0.15` 凑成一条 ZR，而那条 ZR 文本里的对象名是**另一家**）。
② **退保证金**（SA 文本带编号）→ **金额配平**：`Σ|SA| == |ZR|`。
   ⚠️ 比公诚模式宽松：不要求 ZR 文本里写明「结息 X 元」—— 只认金额。
   🔴 但**两条组合不是随便配**（用户 2026-10-16）：「退保证金类型的没用公诚咨询
   匹配到的**不是随便配平**，还是要退保证金类型的**本金加利息**」——
   两条必须满足 `_pi_pair_ok`：**两条都是退保证金类** + **一条含「利息」另一条不含**；
   编号只做「同编号优先」（2026-10-15 用户明确「不严格要求项目编号了」），不是硬条件。
③ **其他 / 剩余** → 走金额配平兜底（单条同额，或上面那种「本金 + 利息」两条）。

与公诚引擎的差别
----------------
公诚要「同编号组内本金 + 利息双证」，一份导出里只有一部分业务配得上；
这里是**金额配平优先、编号只做提权**，所以覆盖面大得多
（实测《清账管理全部导出 (7).xlsx》：1581 条 ZR 中 1563 条配上，覆盖 98.9%）。

为什么判据是「符号相反」
------------------------
实测这份导出 **SA 与 ZR 的符号天然相反**：
    收款       SA `+5,000.00`  ↔  ZR `-5,000.00`
    退保证金   SA `-1,200.00`  ↔  ZR `+1,200.03`（含结息 0.03）
所以配对统一写成 `SA 与 ZR 符号相反` + `|ΣSA| == |ZR|`，不做「SA 必须为正」的假设。
（⚠️ 与收款引擎的「SA 正 ↔ ZR 负」口径不同：那边只处理一个方向。）

一条 ZR 可能对**两条 SA**（本金条 + 利息条）—— 但**必须是同一编号下的
「本金条 + 利息条」**（见 `_pi_pair_ok`），不接受别的组合形态。
同编号的两条里，再用「同主体」（去掉编号与「退保证金 / 利息」后的剩余部分相同）
把"三分 / 第三分公司"这类同义写法排到前面 —— 既贴合业务，也避免巧合配平。

确定性铁律（与另两个引擎一致）
------------------------------
1. 输出顺序全部来自输入原序（SA/ZR 都按行号升序），不依赖 set 迭代序
2. 金额一律 `Decimal`，判等走 `engine.eq()`（容差 0.005）
3. 同一输入跑两次，`BalanceResult.fingerprint()` 必须一致
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Optional

from engine import eq, extract_code, extract_interest
from models import Unmatched, Voucher, fmt_amount, fmt_amount_display
from receipt_engine import extract_payee, one_line

# 一对是「怎么配出来的」——界面左表那一列显示它，人工核对时一眼能看出依据
KIND_RECEIPT = "收款"        # ① 收款对象名 + 同额
KIND_MARGIN = "保证金"       # ② 同编号组内金额配平
KIND_BALANCE = "配平"        # ③ 全局金额配平兜底


# --------------------------------------------------------------------------- #
# 数据模型
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class BalancePair:
    """一对配平。`index` 是 1 基序号 —— 界面左右两栏就是按它对齐的。

    ⚠️ 与收款 / 资金归集的 pair 不同：这里 **SA 侧可能不止一条**
    （保证金的本金条 + 利息条），所以用 `sa_vouchers` 而不是单个 `sa`。
    末端仍提供 `.sa`（首条）与 `sa_lines()`，让网页载荷 / 复制按钮共用一套取值。
    """

    index: int
    sa_vouchers: tuple                 # tuple[Voucher, ...]，1~2 条，按行号升序
    zr: Voucher
    kind: str = KIND_BALANCE
    note: str = ""
    # 是否**需要人工注意**（界面据此把「类型」列标橙）。
    # 为什么单独一个字段：保证金里 700+ 对都是「本金 + 利息」两条 SA，属于**常态**；
    # 若沿用「有 note 就标橙」，橙色会满屏、提示就失效了。标橙只留给真正的例外：
    # 跨主体组合、跨编号兜底（两条凑出来的）、以及「文本在文件里重复会多命中」。
    warn: bool = False
    # 这条银行账文本在**整张表**里出现了几次（网页右侧按「文本」筛选是**值集合匹配**，
    # 出现几次就会查出几行）。默认 1；由 `analyze_balance` 用全文计数填。
    # ⚠️ 只有它还不够：一条文本"该不该单独核对"要看**本页/本屏**覆盖没覆盖全，
    #    所以要配合 `split_dup_text(...)` 用（口径见它的注释）。
    zr_text_n: int = 1
    # 是不是按「项目编号 + 结息双证」配上的（公诚 L1 口径，最可信的一层）。
    # 页面上写"其中 N 对按双证配上"必须用它算 —— `stats["double_cert"]` 是全量口径，
    # 分页后会比本页实际的对数多。
    by_double_cert: bool = False

    @property
    def sa(self) -> Voucher:
        """主 SA（首条）—— 给只认单条 SA 的下游用（网页载荷取值等）。"""
        return self.sa_vouchers[0]

    @property
    def amount(self) -> Optional[Decimal]:
        """配对金额 = Σ|SA|（按定义就等于 |ZR|）。任一条金额解析失败则返回 None。"""
        total = Decimal("0")
        for v in self.sa_vouchers:
            if v.amount is None:
                return None
            total += abs(v.amount)
        return total

    @property
    def zr_amount(self) -> Optional[Decimal]:
        return None if self.zr.amount is None else abs(self.zr.amount)

    @property
    def sa_text(self) -> str:
        """两条 SA 时用「 ｜ 」连起来 —— 界面那一列只有一行，全靠 tooltip 看全。"""
        return " ｜ ".join(one_line(v.text) for v in self.sa_vouchers)

    @property
    def zr_text(self) -> str:
        return one_line(self.zr.text)

    def sa_lines(self) -> list:
        """左侧要粘进网页「凭证编号」的行（一条一行，含本金与利息两条）。"""
        return [v.voucher_no for v in self.sa_vouchers if v.voucher_no]

    def zr_lines(self) -> list:
        """右侧要粘进网页「文本」的行。"""
        return [self.zr_text] if self.zr_text else []

    @property
    def is_multi(self) -> bool:
        return bool(self.note)


@dataclass
class BalanceResult:
    """金额配平模式的分析结果：全量配对表 + 未匹配清单（与另两个 Result 同形）。"""

    source_path: str = ""
    source_mtime: float = 0.0
    headers: list = field(default_factory=list)
    sheet_name: str = ""
    sa: list = field(default_factory=list)            # 全部 SA（原序）
    zr: list = field(default_factory=list)            # 全部 ZR（原序）
    pairs: list = field(default_factory=list)         # tuple[BalancePair]，1 基序号
    unmatched_sa: list = field(default_factory=list)  # tuple[Unmatched]
    unmatched_zr: list = field(default_factory=list)  # tuple[Unmatched]
    stats: dict = field(default_factory=dict)

    # ------------------------------------------------------------------ 复制文本
    def sa_texts(self) -> list:
        return [t for p in self.pairs for t in p.sa_lines()]

    def zr_texts(self) -> list:
        return [t for p in self.pairs for t in p.zr_lines()]

    def batches(self, size, start=1) -> list:
        """按 size 分批；size 为 None 或 <=0 表示不分批（全部一批）。

        `start` 是**起始序号**（1 基，即 `pair.index`）：已经清掉的对不必重来
        —— 它们已不在网页「待清账」列表里，硬跑只会卡在第一批。
        返回 `[[BalancePair, ...], ...]`，每批保持原顺序 —— 序号因此天然连续。
        """
        first = max(1, int(start or 1))
        pairs = [p for p in self.pairs if p.index >= first]
        if not size or size <= 0 or size >= len(pairs):
            return [pairs] if pairs else []
        return [pairs[i:i + size] for i in range(0, len(pairs), size)]

    def fingerprint(self) -> str:
        parts = [self.source_path]
        for p in self.pairs:
            parts.append("|".join((
                str(p.index), p.kind,
                ",".join(str(v.excel_row) for v in p.sa_vouchers),
                str(p.zr.excel_row), p.note,
            )))
        blob = "\n".join(parts).encode("utf-8")
        return hashlib.sha1(blob).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# 配对
# --------------------------------------------------------------------------- #

def subject_of(text) -> str:
    """「同主体」判定的键：把编号、退保证金、利息这些噪声去掉后剩下的部分。

    本金条 `退保证金2026-D-F-A18469第八分公司` 与利息条
    `退保证金2026-D-F-A18469第八分公司利息` 去掉后都是「第八分公司」——
    于是两条优先凑一对（这正是保证金业务的真实形态）。
    """
    t = one_line(text)
    code = extract_code(t)
    if code:
        t = t.replace(code, "")
    for word in ("退保证金", "利息", "保证金"):
        t = t.replace(word, "")
    return t.strip()


# --------------------------------------------------------------------------- #
# 主体名提取（2026-12-28 新增：「主体名一致 + SA+↔ZR- 单条同额」规则用）
# --------------------------------------------------------------------------- #
# SA 文本形态（实测 598/611 命中）：
#   「招标业务部收中通服建设有限公司招标保证金」/「第七分公司收海南通信建设有限公司招标保证金」
#   → 提取「中通服建设有限公司」
# ZR 文本形态（实测 605/630 命中）：
#   「__保证金04-17-04A-2026_中通信息服务有限公司_6202000000000000007」
#   「261200210TX010016851___中通服建设有限公司_6202000000000000004」
#   → 按 `_` 分段，取含「公司/有限/股份/责任」的那一段
_SA_SUBJECT_RE = re.compile(
    r"(?:^|分公司|业务部|部)收(.+?)(?:招标|投标|询比|响应)?保证金$")


def sa_subject(text) -> str:
    """从 SA 文本提主体名（收…保证金 / 收…款项）；提不到返回空串。"""
    t = one_line(text)
    m = _SA_SUBJECT_RE.search(t)
    if m:
        return m.group(1).strip()
    payee = extract_payee(t)
    return payee or ""


def zr_subject(text) -> str:
    """从 ZR 文本提主体名：按 `_` 分段取含「公司/有限/股份/责任」的段。"""
    parts = [p.strip() for p in one_line(text).split("_") if p.strip()]
    for p in parts:
        if any(k in p for k in ("有限公司", "有限责任公司", "股份", "公司")):
            return p
    return ""


def is_margin_sa(v) -> bool:
    """是不是**退保证金类**的 SA —— 文本里带「保证金」。

    这是两条组合的准入条件（用户 2026-10-16）。用「保证金」而不是「退保证金」，
    是为了把「退业主没收保证金…」这种同族写法也算进来；而
    「工行…是公诚在电信平台作为项目收退保指定账户…」这种说明性文本（只含「退保」）
    和收款类的「收…未确认款项」都会被挡在外面。
    """
    return "保证金" in one_line(v.text)


def _pi_pair_ok(a, b, same_code=False) -> bool:
    """两条 SA 能不能构成「退保证金的本金 + 利息」这一对（`pi` = principal + interest）。

    用户 2026-10-16：「退保证金类型的没用公诚咨询匹配到的**不是随便配平**，
    还是要退保证金类型的**本金加利息**」。所以两条组合**必须同时满足**：

    ① **两条都是退保证金类**（`is_margin_sa`）—— 收款类与其他说明性文本不得混进来
       （收款类更彻底：它连候选池都进不去，见 `build_balance_result` 的 `RCPT` / `OTHER` 分流）；
    ② **一条含「利息」、另一条不含** —— 就是"本金条 + 利息条"这个形态；
       两条都不含（或都含）的，金额凑得上也不算。

    `same_code=True` 时额外要求**同编号** —— 用来做「同编号优先」的第一轮；
    编号本身**不是硬条件**（用户 2026-10-15 明确「不严格要求项目编号了」），
    第二轮放开编号，只要金额和精确相等即可。
    """
    if not (is_margin_sa(a) and is_margin_sa(b)):
        return False
    if ("利息" in one_line(a.text)) == ("利息" in one_line(b.text)):
        return False
    if same_code:
        ca = extract_code(one_line(a.text))
        return bool(ca) and ca == extract_code(one_line(b.text))
    return True


def _combos(vouchers) -> list:
    """组内候选组合，**按优先级排序**：先「同主体两条」，再「单条」，最后「异主体两条」。

    为什么异主体两条排最后：金额能凑上不代表是同一笔业务，
    只在实在配不上的时候才用它兜底（用户要求「尽量让两侧金额配平」）。
    """
    same, single, cross = [], [], []
    n = len(vouchers)
    for i in range(n):
        for j in range(i + 1, n):
            a, b = vouchers[i], vouchers[j]
            if not _pi_pair_ok(a, b):
                continue                # 不是「同编号本金 + 利息」→ 不成对
            (same if subject_of(a.text) == subject_of(b.text)
             else cross).append((a, b))
    for v in vouchers:
        single.append((v,))
    return same + single + cross


def _combo_amount(combo) -> Optional[Decimal]:
    total = Decimal("0")
    for v in combo:
        if v.amount is None:
            return None
        total += abs(v.amount)
    return total


def build_balance_result(sa, zr, source_path="", source_mtime=0.0,
                         headers=None, sheet_name="") -> BalanceResult:
    """三条规则依次跑，逐阶段消耗（每条 SA / ZR 只会用一次）。

    ⚠️ SA 凭证号在表内重复的**不参与配对**（2026-12-01 用户最终拍板：剔除版，
    绝对准确优先），直接进未匹配并写明原因 —— 收款类 / 保证金 / 配平兜底的
    候选池里都没有它们，两层组合里也不会出现。
    ⚠️ ZR 文本在表内重复的同样**整对剔除**（2026-12-01），全部四层规则的
    候选池里都没有它们。
    """
    from engine import (dup_sa_numbers, dup_sa_reason, dup_zr_reason, dup_zr_texts,
                        is_dup_sa, is_dup_zr)

    sa = sorted(sa, key=lambda v: v.excel_row)
    zr = sorted(zr, key=lambda v: v.excel_row)
    SA = [v for v in sa if v.amount is not None and v.amount != 0]
    ZR = [z for z in zr if z.amount is not None and z.amount != 0]
    dups = dup_sa_numbers(sa)
    zr_dups = dup_zr_texts(zr)
    ZR_POOL = [z for z in ZR if not is_dup_zr(z, zr_dups)]   # 参与配对的 ZR

    used_sa, used_zr = set(), set()
    pairs = []

    # 🔴 **收款类与配平类分池**（用户 2026-10-16）：
    #    收款类只走 ① 的收款规则；层 ②③④ 的候选池（sa_alive）里**没有**收款类，
    #    所以它不可能被拿去和"利息条"凑金额 —— 这是结构上的隔离，不是靠一层层 if。
    # 🔴 凭证号重复的 SA、文本重复的 ZR，各池都不进（用户 2026-12-01）。
    RCPT = [v for v in SA if extract_payee(v.text) and not is_dup_sa(v, dups)]
    OTHER = [v for v in SA if not extract_payee(v.text) and not is_dup_sa(v, dups)]

    # ---- 索引（随消耗动态更新，避免每次全表扫） ----
    sa_alive = defaultdict(list)
    for v in OTHER:
        sa_alive[(abs(v.amount), v.amount > 0)].append(v)
    zr_alive = defaultdict(list)
    for z in ZR_POOL:
        zr_alive[(abs(z.amount), z.amount > 0)].append(z)
    zr_text_of = {z.excel_row: one_line(z.text) for z in ZR}

    def free_sa(amount, positive):
        for v in sa_alive.get((amount, positive), ()):
            if v.excel_row not in used_sa:
                return v
        return None

    def free_zr(amount, positive, contains=None):
        for z in zr_alive.get((amount, positive), ()):
            if z.excel_row in used_zr:
                continue
            if contains and contains not in zr_text_of[z.excel_row]:
                continue
            return z
        return None

    def mark_sa(v):
        used_sa.add(v.excel_row)

    def mark_zr(z):
        used_zr.add(z.excel_row)

    def alive(amount, positive):
        return [v for v in sa_alive.get((amount, positive), ())
                if v.excel_row not in used_sa]

    def find_two(target, want_pos, same_code=False):
        """找**两条**未用的 SA，使 |Σ| == target、符号为 want_pos。

        ⚠️ 两条必须构成「退保证金类的本金 + 利息」（`_pi_pair_ok`）——
        用户 2026-10-16：「不是随便配平，还是要退保证金类型的本金加利息」。
        收款类连候选池都进不去（`RCPT` / `OTHER` 分流）。
        `same_code=True` 是「同编号优先」的第一轮；找不到再放开编号（第二轮）。
        ⚠️ 同额两条要取**两条不同的记录**。
        """
        for (amount, positive), _pool in sa_alive.items():
            if positive != want_pos or amount > target:
                continue
            rest = target - amount
            if rest <= 0:
                continue
            for a in alive(amount, positive):
                if rest == amount:
                    mates = [x for x in alive(amount, positive)
                             if x.excel_row != a.excel_row]
                else:
                    mates = alive(rest, positive)
                for b in mates:
                    if b.excel_row == a.excel_row:
                        continue
                    if not _pi_pair_ok(a, b, same_code=same_code):
                        continue
                    return (a, b)
        return None

    def add(sa_vouchers, z, kind, note="", warn=False, double_cert=False):
        pairs.append(BalancePair(index=len(pairs) + 1, sa_vouchers=tuple(sa_vouchers),
                                 zr=z, kind=kind, note=note, warn=warn,
                                 by_double_cert=double_cert))

    # ---------------------------------------------------------------- ① 收款类
    # 只遍历 RCPT（收款类）；**收款类也不会出现在下面的候选池里** ——
    # 所以"只能走收款规则"是由数据结构保证的（用户 2026-10-16）。
    for v in RCPT:
        if v.excel_row in used_sa:
            continue
        payee = extract_payee(v.text)
        z = free_zr(abs(v.amount), v.amount < 0, contains=payee)
        if z is None:
            continue
        mark_sa(v)
        mark_zr(z)
        add((v,), z, KIND_RECEIPT)

    # ---------------- ①-b 单条保证金：SA+ ↔ ZR- 单条同额 + 主体名一致
    # 用户 2026-12-28：「SA+↔ZR- 单条同额 + 主体名一致」纳入匹配范围并进第一页。
    # 实测 (1)(1) 表这批是「招标业务部收XX有限公司招标保证金」(+35000)
    # ↔ 「__保证金04-17-04A-2026_XX有限公司_银行账号」(-35000) 这类单保证金业务，
    # 以前落到第 ④ 层纯金额兜底 → kind=配平 → 第二页，且常跨主体错配。
    # 本层优先于双证/兜底：主体一致 + 同额 + 符号相反，比纯金额兜底更可信。
    # 索引：(主体名, |金额|) -> [SA+]，ZR 侧按 (主体名, |金额|) 直查。
    subject_sa = defaultdict(list)
    for v in OTHER:
        if v.amount > 0:
            subj = sa_subject(v.text)
            if subj:
                subject_sa[(subj, abs(v.amount))].append(v)
    for z in ZR_POOL:
        if z.amount >= 0 or z.excel_row in used_zr:
            continue
        subj = zr_subject(z.text)
        cands = subject_sa.get((subj, abs(z.amount)), ()) if subj else ()
        v = next((x for x in cands if x.excel_row not in used_sa), None)
        if v is None:
            continue
        mark_sa(v)
        mark_zr(z)
        add((v,), z, KIND_MARGIN, "单条保证金：主体一致、金额相等（SA 正 ↔ ZR 负）")

    # ------------------------------- ② 保证金：先按编号 + 结息双证（公诚咨询的规则）
    # 用户 2026-10-15：「现在先按编号匹配对的（即公诚咨询模式下的匹配规则），
    # 其余不能按编号匹配的再放宽。」这一层就是公诚的 L1 口径 ——
    # 同编号组内 `|ZR| − 结息额 = 本金条` 且 `结息额 = 利息条`（双证吻合）。
    # ⚠️ 必须先跑这一层：同样的 SA 组合，双证能对上的那一种更可信。
    double_cert = 0
    code_amt = defaultdict(lambda: defaultdict(list))   # 编号 -> (|金额|, 正负) -> [SA]
    for v in OTHER:
        code = extract_code(one_line(v.text))
        if code:
            code_amt[code][(abs(v.amount), v.amount > 0)].append(v)
    code_order = sorted(code_amt)
    for z in ZR_POOL:
        if z.excel_row in used_zr:
            continue
        interest = extract_interest(z.text, z.abstract)
        if interest is None or interest <= 0:
            continue                # 文本/摘要里没写结息额 → 双证无从谈起，交给下一层
        principal = abs(z.amount) - interest
        if principal < 0:
            continue
        want_pos = z.amount < 0     # SA 与 ZR 符号相反
        hit = None
        for code in code_order:
            pool = code_amt[code]
            ps = [v for v in pool.get((principal, want_pos), ())
                  if v.excel_row not in used_sa]
            if not ps:
                continue
            ins = [v for v in pool.get((interest, want_pos), ())
                   if v.excel_row not in used_sa and v.excel_row != ps[0].excel_row]
            if not ins:
                continue
            hit = (ps[0], ins[0])
            break
        if hit is None:
            continue
        for v in hit:
            mark_sa(v)
        mark_zr(z)
        add(hit, z, KIND_MARGIN, double_cert=True)
        double_cert += 1

    # --------------------------------------- ③ 保证金：编号组内放宽（金额配平即可）
    # 上一步没配上的（结息额对不上、或文本里根本没写结息），仍在**同编号组内**找组合。
    # 组内条数少（实测 2~10 条），可以枚举组合；ZR 侧没有编号，所以由 SA 侧驱动。
    groups = defaultdict(list)
    for v in OTHER:
        if v.excel_row in used_sa:
            continue
        code = extract_code(one_line(v.text))
        if code:
            groups[code].append(v)
    for code in sorted(groups):
        pool = [v for v in groups[code] if v.excel_row not in used_sa]
        if len(pool) < 1:
            continue
        for combo in _combos(pool):
            if any(v.excel_row in used_sa for v in combo):
                continue
            total = _combo_amount(combo)
            if total is None or total <= 0:
                continue
            want_pos = combo[0].amount < 0          # ZR 与 SA 符号相反
            z = free_zr(total, want_pos)
            if z is None:
                continue
            for v in combo:
                mark_sa(v)
            mark_zr(z)
            # ⚠️ 两条同主体是保证金的**常态**（本金 + 利息），不标橙；
            #    只有「异主体两条」（金额凑得上、但不是同一笔业务）才要人看一眼。
            cross = len(combo) > 1 and (
                subject_of(combo[0].text) != subject_of(combo[1].text))
            add(combo, z, KIND_MARGIN,
                "两条企业账跨主体合计配平（金额凑得上、名称不同，建议核对）" if cross
                else "", warn=cross)

    # -------------------------------------------- ④ 全局金额配平（丢开编号兜底）
    # ⚠️ **「结息类」优先凑两条**（用户 2026-10-16）：「结息类型的金额配平不是简单的
    #   左右一对一 —— 即使不在公诚那套严格要求里，也要做到左边两条（本金 + 利息）、
    #   右边一条 = 本利和」。
    #   判据：ZR 文本/摘要里写了结息额（`extract_interest` 提出 > 0）。
    #   ⚠️ 只对结息类这样做：一上来就全局「先两条」会把本来一条就能精确配上的记录
    #   拆散（实测未匹配会从 18 条暴涨到 139 条）—— 非结息类仍先试单条同额。
    for z in ZR_POOL:
        if z.excel_row in used_zr:
            continue
        target = abs(z.amount)
        want_pos = z.amount < 0                     # SA 的符号
        interest = extract_interest(z.text, z.abstract)
        two_first = interest is not None and interest > 0
        # 两条组合**先要同编号**（更可信），配不上再放开编号 —— 编号只做优先级，
        # 不是硬条件（用户 2026-10-15：「不严格要求项目编号了」）。
        hit, same_code = None, True
        if two_first:
            hit = find_two(target, want_pos, same_code=True)
            if hit is None:
                hit = find_two(target, want_pos, same_code=False)
        if hit is None:
            v = free_sa(target, want_pos)           # 单条同额（更精确，优先）
            if v is not None:
                mark_sa(v)
                mark_zr(z)
                add((v,), z, KIND_BALANCE, "按金额配平（单条同额）")
                continue
            if not two_first:
                hit = find_two(target, want_pos, same_code=True)
                if hit is None:
                    hit = find_two(target, want_pos, same_code=False)
        if hit is None:
            continue
        for v in hit:
            mark_sa(v)
        mark_zr(z)
        same_code = (extract_code(one_line(hit[0].text))
                     and extract_code(one_line(hit[0].text))
                     == extract_code(one_line(hit[1].text))
                     if len(hit) > 1 else False)
        add(hit, z, KIND_BALANCE,
            "按金额配平（退保证金「本金 + 利息」两条%s）"
            % ("，同编号" if same_code else "，编号不同、金额精确相等"), warn=True)

    # ---------------- ⑤ 标注「这条银行账文本在文件里不唯一」（网页会多命中）
    # 网页右侧按「文本」筛选是**值集合匹配**：一条文本会命中文件里所有同文本的行。
    # 这里只把「该文本在整张表里出现几次」记到每一对上（`zr_text_n`）——
    # **不在这里判"要不要单独核对"**：那是"本批覆盖没覆盖全"的问题，
    # 而"本批"取决于分页（配对结果页 / 仅配平页）或分屏，只有页面自己知道。
    # 页面用 `split_dup_text(pairs)` 判（口径见它的注释）。
    full_cnt = Counter(one_line(z.text) for z in ZR)
    pairs = [replace(pr, zr_text_n=full_cnt.get(pr.zr_text, 1)) for pr in pairs]

    # ---------------------------------------------------------------- 未匹配
    def why_sa(v):
        amt = fmt_amount_display(v.abs_amount)
        want = "+" if v.amount < 0 else "-"
        return ("银行账里找不到能配平它的记录（需要 %s%s，或两条合计 %s%s）"
                % (want, amt, want, amt))

    def why_zr(z):
        amt = fmt_amount_display(abs(z.amount))
        want = "+" if z.amount < 0 else "-"
        return ("企业账里找不到能配平它的记录（需要 %s%s，或两条合计 %s%s）"
                % (want, amt, want, amt))

    unmatched_sa = []
    for v in SA:
        if v.excel_row in used_sa:
            continue
        if is_dup_sa(v, dups):
            unmatched_sa.append(Unmatched(v, dup_sa_reason(v, dups)))
        else:
            unmatched_sa.append(Unmatched(v, why_sa(v)))
    unmatched_zr = []
    for z in ZR:
        if z.excel_row in used_zr:
            continue
        if is_dup_zr(z, zr_dups):
            unmatched_zr.append(Unmatched(z, dup_zr_reason(z, zr_dups)))
        else:
            unmatched_zr.append(Unmatched(z, why_zr(z)))

    result = BalanceResult(
        source_path=str(source_path), source_mtime=source_mtime,
        headers=list(headers or []), sheet_name=sheet_name,
        sa=sa, zr=zr, pairs=pairs,
        unmatched_sa=unmatched_sa, unmatched_zr=unmatched_zr,
    )
    by_kind = {k: sum(1 for p in pairs if p.kind == k)
               for k in (KIND_RECEIPT, KIND_MARGIN, KIND_BALANCE)}
    result.stats = {
        "sa_total": len(sa),
        "zr_total": len(zr),
        "sa_amount": len(SA),
        "zr_amount": len(ZR),
        "pairs": len(pairs),
        "receipt": by_kind[KIND_RECEIPT],
        "margin": by_kind[KIND_MARGIN],
        "balance": by_kind[KIND_BALANCE],
        "pair_two_sa": sum(1 for p in pairs if len(p.sa_vouchers) > 1),
        "double_cert": double_cert,                 # 按编号 + 结息双证配上的（公诚规则）
        "warn": sum(1 for p in pairs if p.warn),    # 需要人工注意的对数（界面标橙）
        # 银行账文本在整张表里出现 ≥2 次的对数（**只是事实**：覆盖全不全要看页面，
        # 见 `split_dup_text`）。原来这里叫 zr_text_dup，口径是"文件份数 > 本结果份数"，
        # 分页之后那个口径既不准也说不清是哪一页的。
        "zr_text_multi": sum(1 for p in pairs if p.zr_text_n > 1),
        # 两条自检（必须为 0，口径见用户 2026-10-16 的要求）：
        # ① 任何一对里混进收款类 SA？② 两条 SA 的组合不满足「同编号本金 + 利息」？
        "mixed_receipt": sum(1 for p in pairs
                             if len(p.sa_vouchers) > 1
                             and any(extract_payee(v.text) for v in p.sa_vouchers)),
        "bad_two_sa": sum(1 for p in pairs
                          if len(p.sa_vouchers) > 1 and not _pi_pair_ok(*p.sa_vouchers)),
        "dup_sa_skipped": sum(1 for u in unmatched_sa if "凭证编号" in u.reason
                              and "次" in u.reason),
        "dup_zr_skipped": sum(1 for u in unmatched_zr if "文本在本表出现了" in u.reason),
        "multi": sum(1 for p in pairs if p.is_multi),
        "unmatched_sa": len(unmatched_sa),
        "unmatched_zr": len(unmatched_zr),
        "amount_total": sum((p.amount or Decimal("0") for p in pairs), Decimal("0")),
    }
    return result


# --------------------------------------------------------------------------- #
# 对外入口
# --------------------------------------------------------------------------- #

def split_dup_text(pairs):
    """把「银行账文本在**本批**里覆盖不全」的对分出来 → 返回 `(clean, dup)`。

    判据（用户 2026-10-16 定的口径）：**整张表里该文本的行数 > 本批该文本的行数**。
    只有这种对才会让网页"查出比本批多几行"——因为网页右侧「文本」是**值集合匹配**，
    表里有几行同文本就会查出几行。

    ⚠️ 不是"文本在整张表里不唯一"：那会把"整份副本都在本批里"的对也拉出来，
    搬完本批**仍然会多命中**（实测 (7) 按那个口径搬完还剩 80 行对不上、白搬 80 对）。

    要求 `pairs` 来自 `analyze_balance`（每对带 `zr_text_n` = 该文本在整张表里的份数）；
    没有该信息时按 1 处理 → 全部算 clean（安全：不会把对搬错页）。

    ⚠️ 与公诚那边 `engine.split_text_risky`（批 = 一屏）是**同一条口径**，
    两处调用同一个"表里份数 vs 本批份数"的判据，别各写一套。
    """
    cnt = Counter(p.zr_text for p in pairs)
    clean, dup = [], []
    for p in pairs:
        (dup if getattr(p, "zr_text_n", 1) > cnt[p.zr_text] else clean).append(p)
    return clean, dup


def analyze_balance(path, sheet=None) -> BalanceResult:
    """一步到位：读文件 → 金额配平配对 → 返回 BalanceResult。"""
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
    return build_balance_result(sa, zr, source_path=str(path), source_mtime=mtime,
                                headers=headers, sheet_name=chosen["name"])
