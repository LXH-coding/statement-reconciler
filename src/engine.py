"""清账配对引擎：纯逻辑，**禁止 import PySide6**，可脱离 Qt 单测。

匹配分三级（编号只在企业账 SA 侧存在，银行账 ZR 侧没有编号，所以最终都落到金额上）：

  L1 高可信  结息 ZR 的 金额 − 结息额 = 本金、结息额 = 利息，
             且「本金」与「利息」同属一个 SA 编号组 → 双证吻合。
  L2 低可信  放宽到「同编号组内 本金 + 利息 = 金额」（或仅本金吻合）→ 需人工复核。
  L3 保证金  企业账「收…保证金」正额 ↔ 银行账保证金负额，按同额 1:1 消耗配对。

### 确定性铁律
1. 一切输出序列都来自显式 `sorted()`；`set` 只用于成员判断，绝不用于产生顺序。
2. 金额一律 `Decimal`，判等走 `eq()`（容差 0.005）；禁止用 float 算钱。
3. 同一输入跑两次，`MatchResult.fingerprint()` 必须完全一致。
"""
from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal

from models import (
    Confidence,
    MatchResult,
    Pair,
    Role,
    SaDetail,
    Screen,
    TOL,
    Unmatched,
    Voucher,
    fmt_amount,
)
from textutil import clean_text, one_line, parse_amount

# 编号形态：2026-D-F-A21954 / 2026-D-F-A03686C01。出现新形态只加这里。
CODE_RE = re.compile(r"\d{4}-[A-Z]+-[A-Z]+-[A-Z0-9]+")
# 结息额：`结息2.17元`。文本列与摘要列都试。
INTEREST_RE = re.compile(r"结息([0-9]+(?:\.[0-9]+)?)元")

# 列名兜底（excel_reader.pick_columns 找不到时按位置猜）
_FALLBACK_COLUMNS = {"vtype": 2, "vno": 1, "amount": 4, "text": 5, "abstract": 10,
                     "status": 0, "date": 3, "account": 8}

MARKER_INTEREST = "利息"
MARKER_SETTLE = "结息"
MARKER_MARGIN = "保证金"


def eq(a, b) -> bool:
    """金额判等（含容差）。任一侧为 None 判否。"""
    if a is None or b is None:
        return False
    return abs(Decimal(a) - Decimal(b)) <= TOL


def extract_code(text) -> str:
    """从文本里提编号；提不到返回空串。"""
    m = CODE_RE.search(text or "")
    return m.group(0) if m else ""


def extract_interest(text, abstract="") -> Decimal:
    """提结息额。先文本后摘要，都提不到返回 None。"""
    for src in (text, abstract):
        m = INTEREST_RE.search(src or "")
        if m:
            try:
                return Decimal(m.group(1))
            except Exception:
                continue
    return None


# --------------------------------------------------------------------------- #
# SA 凭证号 / ZR 文本唯一性过滤（2026-12-01 用户最终拍板：**剔除版**）
# --------------------------------------------------------------------------- #
# 网页两侧都是**值集合匹配**：一个键（SA 凭证编号 / ZR 文本）在表里出现几行，
# 查询就会查出几行。键重复时"两边在系统上查询后平不了"，所以含重复键的
# **整对剔除**、不进配对列表，只配键唯一的 —— **绝对准确优先**。
# （中间曾按"精细版"实现过一轮：覆盖全包含的重复保留。用户 2026-12-01 最终
#   拍板回到剔除版：宁少配、绝不平不了。两个版本的量化对比见
#   scripts/ 的验证记录 —— 剔除版 (8)(1) 表 392/17/1226 对，精细版 502/20/1445。）
# 判据只有这一处，六个引擎（收款一对一 / 多对一 / 资金归集 / 金额配平 / 税金 /
# 公诚）都走 `split_dup_sa()` / `split_dup_zr()`，不许各写一套。

def dup_sa_numbers(sa) -> Counter:
    """表内出现 >1 次的 SA 凭证号 → {编号: 行数}。空编号不参与。"""
    cnt = Counter(v.voucher_no for v in sa if v.voucher_no and v.voucher_no.strip())
    return Counter({no: n for no, n in cnt.items() if n > 1})


def is_dup_sa(voucher, dups) -> bool:
    """这条 SA 的凭证号是否在表内重复（`dups` = `dup_sa_numbers(sa)` 的结果）。"""
    no = (voucher.voucher_no or "").strip()
    return bool(no) and dups.get(no, 0) > 1


def split_dup_sa(sa):
    """把 SA 按「凭证号唯一 / 重复」分成两堆：返回 `(unique, dup, dups)`。

    `unique` 是凭证号在整张表里只出现一次的 SA（可以安全拿去网页查询）；
    `dup` 是编号重复的 SA（不管金额、文本是什么，一律不参与配对）。
    """
    dups = dup_sa_numbers(sa)
    unique = [v for v in sa if not is_dup_sa(v, dups)]
    dup = [v for v in sa if is_dup_sa(v, dups)]
    return unique, dup, dups


def dup_sa_reason(voucher, dups) -> str:
    """重复编号 SA 的未匹配原因（人话，写明出现了几次 —— 排查全靠它）。"""
    no = (voucher.voucher_no or "").strip()
    n = dups.get(no, 0)
    return ("凭证编号 %s 在本表出现了 %d 次，网页按凭证编号查询会同时查出这几行、"
            "金额对不平，所以不参与配对（如需处理请在网页里人工按金额勾选）"
            % (no or "（空）", n))


# --------------------------------------------------------------------------- #
# ZR 文本唯一性过滤（与 SA 过滤同一条口径；见上面 SA 段的说明）
# --------------------------------------------------------------------------- #

def dup_zr_texts(zr) -> Counter:
    """表内出现 >1 次的 ZR 文本（one_line 单行化后）→ {文本: 行数}。空文本不参与。"""
    cnt = Counter(one_line(v.text) for v in zr if one_line(v.text))
    return Counter({t: n for t, n in cnt.items() if n > 1})


def has_zr_semicolon(voucher) -> bool:
    """ZR 文本是否含英文分号 `;`（网页多值框的分隔符，拆出的短词会被 SQL LIKE 放大命中）。"""
    return ";" in one_line(voucher.text)


def is_dup_zr(voucher, dups) -> bool:
    """这条 ZR 是否不参与配对：文本在表内重复（`dups`），或文本含英文分号 `;`。

    含 `;` 的文本在多值筛选框里会被拆成多行（如 `__保证金;天翼物联...` 拆出 `__保证金`），
    拆出的短词经 SQL `LIKE %值%`（`_` 单字通配）会带出大量其它行，故与重复文本同口径整对剔除。
    """
    text = one_line(voucher.text)
    return has_zr_semicolon(voucher) or (bool(text) and dups.get(text, 0) > 1)


def split_dup_zr(zr):
    """把 ZR 按「可参与配对 / 不参与（文本重复或含英文分号 `;`）」分两堆：返回 `(unique, dup, dups)`。"""
    dups = dup_zr_texts(zr)
    unique = [v for v in zr if not is_dup_zr(v, dups)]
    dup = [v for v in zr if is_dup_zr(v, dups)]
    return unique, dup, dups


def dup_zr_reason(voucher, dups) -> str:
    """不参与配对 ZR 的未匹配原因：含英文分号 `;` 优先说明分号原因，否则说明重复次数。"""
    text = one_line(voucher.text)
    if has_zr_semicolon(voucher):
        return ("银行账文本含英文分号 ;，网页多值查询会把它拆成多条并按通配符查出其它行，"
                "所以不参与配对（文本：%s…，请在网页里人工按金额勾选）" % text[:30])
    n = dups.get(text, 0)
    return ("银行账文本在本表出现了 %d 次，网页按文本查询会同时查出这几行、"
            "金额对不平，所以不参与配对（文本：%s…，如需处理请在网页里人工按金额勾选）"
            % (n, text[:30]))


def load_vouchers(sheet):
    """把 excel_reader 的单张 sheet 转成 (sa, zr, headers)，全部按行号升序。"""
    headers = sheet.get("headers") or []
    from excel_reader import pick_columns

    cols = pick_columns(headers)
    for field, fallback in _FALLBACK_COLUMNS.items():
        if cols.get(field) is None and fallback < len(headers):
            cols[field] = fallback

    def cell(values, field):
        idx = cols.get(field)
        if idx is None or idx >= len(values):
            return ""
        return values[idx]

    sa, zr = [], []
    for item in sorted(sheet["rows"], key=lambda r: r["row"]):
        values = item["values"]
        vtype = clean_text(cell(values, "vtype")).upper()
        if vtype not in ("SA", "ZR"):
            continue
        voucher = Voucher(
            excel_row=item["row"],
            kind=vtype,
            voucher_no=cell(values, "vno").strip(),
            vtype=vtype,
            date=cell(values, "date").strip(),
            amount=parse_amount(cell(values, "amount")),
            text=cell(values, "text").strip(),
            abstract=cell(values, "abstract").strip(),
            source=cell(values, "status").strip(),
            raw=tuple(values),
        )
        (sa if vtype == "SA" else zr).append(voucher)
    return sa, zr, headers


# --------------------------------------------------------------------------- #
# 编号分组
# --------------------------------------------------------------------------- #

class _Groups:
    """SA 侧按编号分组：组内拆「本金 / 利息 / 正额收款」。"""

    def __init__(self, sa):
        self.by_code = {}
        for v in sa:
            if v.amount is None:
                continue
            code = extract_code(v.text)
            if not code:
                continue
            g = self.by_code.setdefault(code, {"P": [], "I": [], "R": []})
            if MARKER_INTEREST in v.text:
                g["I"].append(v)
            elif v.amount < 0:
                g["P"].append(v)
            else:
                g["R"].append(v)
        for g in self.by_code.values():
            for key in ("P", "I", "R"):
                g[key].sort(key=lambda v: v.excel_row)
        self.codes = sorted(self.by_code)

    def get(self, code):
        return self.by_code.get(code)

    def all_rows(self):
        rows = set()
        for g in self.by_code.values():
            for key in ("P", "I", "R"):
                rows.update(v.excel_row for v in g[key])
        return rows


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #

def build_result(sa, zr, source_path="", source_mtime=0.0,
                 headers=(), sheet_name="") -> MatchResult:
    """跑完整套匹配，返回 MatchResult（pairs 已排序并编号）。

    ⚠️ SA 凭证号在表内重复的**不参与配对**（2026-12-01 用户要求，全部模式通用）。
    ⚠️ ZR 文本在表内重复的同样**整对剔除**（2026-12-01 用户最终拍板：剔除版，
    绝对准确优先 —— 分桶前剔除，三个桶都不会出现重复文本的行）。
    """
    sa = sorted(sa, key=lambda v: v.excel_row)
    zr = sorted(zr, key=lambda v: v.excel_row)
    dups = dup_sa_numbers(sa)
    zr_dups = dup_zr_texts(zr)
    sa_participating = [v for v in sa if not is_dup_sa(v, dups)]
    groups = _Groups(sa_participating)

    settle, settle_unparsed, margin = [], [], []
    for v in zr:
        if is_dup_zr(v, zr_dups):
            continue                # 文本重复的 ZR 三个桶都不进，直接进未匹配
        if MARKER_SETTLE in v.text:
            interest = extract_interest(v.text, v.abstract)
            if v.amount is None or interest is None:
                settle_unparsed.append((v, interest))
            else:
                settle.append((v, interest))
        else:
            margin.append(v)

    used_sa = set()
    used_zr = set()
    pairs = []

    strict_pairs = _match_strict(settle, groups, used_sa, used_zr)
    pairs.extend(strict_pairs)
    loose_pairs = _match_loose(settle, settle_unparsed, groups, used_sa, used_zr,
                               sa_participating)
    pairs.extend(loose_pairs)
    margin_pairs = _match_margin(sa_participating, margin, used_sa, used_zr)
    pairs.extend(margin_pairs)

    # 排序 + 编号（高可信先看）
    rank = {Confidence.STRICT: 0, Confidence.LOOSE: 1, Confidence.MARGIN: 2}
    pairs.sort(key=lambda p: (rank.get(p.confidence, 9),
                              min(p.zr_rows) if p.zr_rows else 10 ** 9,
                              p.code or "",
                              min(p.sa_rows) if p.sa_rows else 10 ** 9))
    for i, p in enumerate(pairs, start=1):
        p.index = i

    unmatched_sa = _collect_unmatched_sa(sa, used_sa, groups, dups)
    unmatched_zr = _collect_unmatched_zr(zr, settle, settle_unparsed, margin,
                                         used_zr, zr_dups)

    screens = build_screens(pairs)
    # 「银行账文本覆盖不全」的对单独成屏（追加在最后）—— 见 split_text_risky 的注释：
    # 不搬的话那些屏的自动清账会被金额闸门拦下、白跑一趟。
    screens = split_text_risky(screens, zr)
    result = MatchResult(
        source_path=source_path,
        source_mtime=source_mtime,
        sa=sa,
        zr=zr,
        headers=list(headers),
        sheet_name=sheet_name,
        pairs=pairs,
        screens=screens,
        screen_of_pair={p.index: s for s in screens for p in s.pairs},
        unmatched_sa=unmatched_sa,
        unmatched_zr=unmatched_zr,
        groups={c: tuple(groups.get(c)[k] for k in ("P", "I", "R")) for c in groups.codes},
    )
    result.stats = {
        "sa_total": len(sa),
        "zr_total": len(zr),
        "settle_total": len(settle) + len(settle_unparsed),
        "settle_parsed": len(settle),
        "settle_unparsed": len(settle_unparsed),
        "margin_total": len(margin),
        "codes": len(groups.codes),
        "strict": sum(1 for p in pairs if p.confidence is Confidence.STRICT),
        "strict_multi": sum(1 for p in pairs
                            if p.confidence is Confidence.STRICT and p.is_multi),
        "loose": sum(1 for p in pairs if p.confidence is Confidence.LOOSE),
        "margin": sum(1 for p in pairs if p.confidence is Confidence.MARGIN),
        "pairs": len(pairs),
        "dup_sa_skipped": sum(1 for u in unmatched_sa
                              if "凭证编号" in u.reason and "次" in u.reason),
        "dup_zr_skipped": sum(1 for u in unmatched_zr
                              if "文本在本表出现了" in u.reason),
        "screens": len(screens),
        "screens_code": sum(1 for s in screens if s.kind == "code"),
        "screens_amount": sum(1 for s in screens if s.kind == "amount"),
        "screens_dup": sum(1 for s in screens if s.kind == DUP_SCREEN_KIND),
        "dup_pairs": sum(s.pair_count for s in screens if s.kind == DUP_SCREEN_KIND),
        "screens_single": sum(1 for s in screens if s.pair_count == 1),
        "unmatched_sa": len(unmatched_sa),
        "unmatched_zr": len(unmatched_zr),
    }
    return result


# --------------------------------------------------------------------------- #
# 分屏：把已排序的配对归并成「屏」，作为界面与导出的展示单位
# --------------------------------------------------------------------------- #

def build_screens(pairs) -> list:
    """把配对归并成屏。纯函数、确定性：**只依赖 pairs 的顺序**。

    - 有编号的对（高可信 + 低可信·仅本金）→ 按编号归为一屏；
    - 无编号的对（保证金同额）→ 按银行账金额归为一屏。

    ⚠️ 必须用「**首现顺序**」归并，不能靠相邻合并、也不能重排：
    `build_result` 里的排序键是 `(可信度, 最早ZR行号, code, 最早SA行号)`，
    同一编号的多对**在列表里不相邻**（中间夹着别的编号），
    按相邻合并会把一个编号拆成好几屏。

    屏序 = 首次出现的顺序，因此翻屏顺序与配对排序一致：高可信在前、低可信在后。
    """
    screens, by_key = [], {}
    for p in pairs:
        if p.code:
            key, kind, code, amount = f"C:{p.code}", "code", p.code, None
        else:
            amount = abs(p.zr_amount() or Decimal("0"))
            # 键里带上可信度：万一将来出现「无编号的低可信对」，也不会和保证金屏串在一起
            key = f"A:{p.confidence.value}:{fmt_amount(amount)}"
            kind, code = "amount", None
        screen = by_key.get(key)
        if screen is None:
            screen = Screen(kind=kind, key=key, code=code, amount=amount, pairs=[])
            by_key[key] = screen
            screens.append(screen)
        screen.pairs.append(p)

    for order, screen in enumerate(screens, start=1):
        screen.order = order
        screen.pairs = tuple(screen.pairs)
    return screens


DUP_SCREEN_KIND = "dup"          # 「银行账文本重复」屏（覆盖不全的对集中到这里）


def split_text_risky(screens, zr) -> list:
    """把「银行账文本在本屏覆盖不全」的对抽出来，单独成屏、**追加在最后**。

    为什么必须这样做（2026-10-16 实测）：网页右侧按「文本」筛选是**值集合匹配** ——
    某个文本在整张表里有 3 行、本屏只占 2 行时，点查询会查出 3 行，两边「全选」后
    表尾金额合计必然对不上，`_amount_gate` 当场拦下、**不点清账**（等于这一屏
    白跑一趟还得人工做）。(7) 那份 310 屏里有 **56 屏**会这样，(8) 是 3/57。

    判据 = **整张表里该文本的行数 > 本屏该文本的行数**（用户 2026-10-16 定的口径）。
    ⚠️ 不是"文本在整张表里不唯一"：那会把"整份副本都在本屏里"的对也拉出来，
    搬完本屏**仍然会多命中**（实测按那个口径搬完还剩 80 行对不上）。

    搬完后其余屏的文本覆盖都是完整的 → 网页查出的行数与屏内行数一致、金额闸门能过，
    自动化照旧可跑；需要人工核对的集中到最后一屏（屏级提示见 `models.Screen.note()`，
    那两行"预计查出几行"由这里算好填进 `dup_extra` / `dup_texts`）。

    ⚠️ 只做一轮，不再对"需核对屏"本身递归判 —— 它的覆盖天然不全（就是为人工看的）。
    屏序：被搬空的屏直接去掉，其余屏**保持原相对顺序**，新屏排最后（progress 里
    `schema` 因屏序可能前移而升到 3）。
    """
    full = Counter(one_line(v.text) for v in zr)
    moved = []
    for s in screens:
        cnt = Counter(one_line(v.text) for _n, _p, v in s.zr_rows_with_ordinal())
        bad = {t for t, n in cnt.items() if full.get(t, 0) > n}
        if not bad:
            continue
        moved += [p for p in s.pairs
                  if any(one_line(v.text) in bad for v in p.zr_vouchers)]
    if not moved:
        return list(screens)

    gone = {p.index for p in moved}
    kept = []
    for s in screens:
        rest = tuple(p for p in s.pairs if p.index not in gone)
        if rest:
            s.pairs = rest
            kept.append(s)
    dup = Screen(kind=DUP_SCREEN_KIND, key="D:dup", code=None, amount=None, pairs=())
    dup.pairs = tuple(sorted(moved, key=lambda p: p.index))      # 确定性：按配对序号
    # 本屏（人工核对屏）自身的多命中规模 —— 屏级提示要用，边界在 models.Screen.note()
    cnt = Counter(one_line(v.text) for p in dup.pairs for v in p.zr_vouchers)
    rows = sum(cnt.values())
    dup.dup_texts = sum(1 for t, n in cnt.items() if full.get(t, 0) > n)
    dup.dup_extra = max(0, sum(full[t] for t in cnt) - rows)
    kept.append(dup)
    for order, s in enumerate(kept, start=1):
        s.order = order
    return kept


# --------------------------------------------------------------------------- #
# L1 · 高可信
# --------------------------------------------------------------------------- #

def _match_strict(settle, groups, used_sa, used_zr):
    """同编号组内 本金(金额−结息) + 利息(结息额) 双证吻合。"""
    plan = []
    for v, interest in settle:
        principal = abs(v.amount) - interest
        if principal < 0:
            plan.append((v, interest, [], []))
            continue
        edges = []
        for code in groups.codes:
            g = groups.get(code)
            ps = [p for p in g["P"] if eq(p.abs_amount, principal)]
            if not ps:
                continue
            ins = [i for i in g["I"] if eq(i.abs_amount, interest)]
            if not ins:
                continue
            for p in ps:
                for i in ins:
                    edges.append((code, p, i))
        candidates = sorted({e[0] for e in edges})
        plan.append((v, interest, edges, candidates))

    demand = {}
    for v, interest, edges, candidates in plan:
        seen = set()
        for code, p, i in edges:
            for row in (p.excel_row, i.excel_row):
                if row not in seen:
                    seen.add(row)
                    demand[row] = demand.get(row, 0) + 1

    out = []
    # 先处理「可选边最少」的 ZR：约束最紧的先定，避免冷门 SA 行被抢走
    for v, interest, edges, candidates in sorted(
            plan, key=lambda t: (len(t[2]), t[0].excel_row)):
        best = None
        for code, p, i in edges:
            if p.excel_row in used_sa or i.excel_row in used_sa:
                continue
            cost = demand.get(p.excel_row, 0) + demand.get(i.excel_row, 0)
            key = (cost, code, p.excel_row, i.excel_row)
            if best is None or key < best[0]:
                best = (key, code, p, i)
        if best is None:
            continue
        _, code, p, i = best
        used_sa.add(p.excel_row)
        used_sa.add(i.excel_row)
        used_zr.add(v.excel_row)
        out.append(Pair(
            confidence=Confidence.STRICT,
            code=code,
            candidates=tuple(candidates),
            sa_details=(SaDetail(p, Role.PRINCIPAL), SaDetail(i, Role.INTEREST)),
            zr_vouchers=(v,),
            interest=interest,
            principal=principal_of(v, interest),
            # 多解信息由 candidates 承载，界面/导出各自渲染，这里不再重复写 note
            note="",
        ))
    return out


# --------------------------------------------------------------------------- #
# L2 · 低可信（编号优先 + 金额兜底）
# --------------------------------------------------------------------------- #

def _match_loose(settle, settle_unparsed, groups, used_sa, used_zr, sa):
    """金额兜底：**丢开编号约束**，只按金额找。

    两条优先级：
    1. 有结息额时——找一条未被占用的 SA 本金行，金额等于 `|ZR金额| − 结息额`；
    2. 结息额提不出来时——先试「某编号组内 本金+利息 = 金额」的组合，
       不行再退到「本金行金额 = 金额」。
    """
    # 全局本金池：所有负额且非利息的 SA 行（不分编号，含无编号行）
    principal_pool = [v for v in sa
                      if v.amount is not None and v.amount < 0
                      and MARKER_INTEREST not in v.text]
    interest_pool = [v for v in sa
                     if v.amount is not None and MARKER_INTEREST in v.text]

    todo = [(v, i) for v, i in settle if v.excel_row not in used_zr]
    todo += [(v, i) for v, i in settle_unparsed if v.excel_row not in used_zr]
    todo.sort(key=lambda t: t[0].excel_row)

    plans = []
    for v, interest in todo:
        if v.amount is None:
            plans.append((v, interest, []))
            continue
        amount = abs(v.amount)
        cands = []
        if interest is not None:
            principal = amount - interest
            if principal >= 0:
                for p in principal_pool:
                    if eq(p.abs_amount, principal):
                        mate = [i for i in interest_pool if eq(i.abs_amount, interest)]
                        cands.append((extract_code(p.text), p, mate[0] if mate else None))
        else:
            for code in groups.codes:
                g = groups.get(code)
                for p in g["P"]:
                    for i in g["I"]:
                        if eq(p.abs_amount + i.abs_amount, amount):
                            cands.append((code, p, i))
            if not cands:
                for p in principal_pool:
                    if eq(p.abs_amount, amount):
                        cands.append((extract_code(p.text), p, None))
        plans.append((v, interest, cands))

    demand = {}
    for v, interest, cands in plans:
        seen = set()
        for code, p, i in cands:
            for row in ((p.excel_row,) + ((i.excel_row,) if i else ())):
                if row not in seen:
                    seen.add(row)
                    demand[row] = demand.get(row, 0) + 1

    out = []
    for v, interest, cands in sorted(plans, key=lambda t: (len(t[2]), t[0].excel_row)):
        best = None
        for code, p, i in cands:
            if p.excel_row in used_sa or (i is not None and i.excel_row in used_sa):
                continue
            cost = demand.get(p.excel_row, 0) + (demand.get(i.excel_row, 0) if i else 0)
            key = (cost, code or "", p.excel_row, i.excel_row if i else 0)
            if best is None or key < best[0]:
                best = (key, code, p, i)
        if best is None:
            continue
        _, code, p, i = best
        used_sa.add(p.excel_row)
        details = [SaDetail(p, Role.PRINCIPAL)]
        if i is not None:
            used_sa.add(i.excel_row)
            details.append(SaDetail(i, Role.INTEREST))
        used_zr.add(v.excel_row)
        out.append(Pair(
            confidence=Confidence.LOOSE,
            code=code or None,
            candidates=(code,) if code else (),
            sa_details=tuple(details),
            zr_vouchers=(v,),
            interest=interest,
            principal=principal_of(v, interest),
            note="仅本金金额吻合、编号未能对齐，请人工复核",
        ))
    return out


# --------------------------------------------------------------------------- #
# L3 · 保证金同额配对
# --------------------------------------------------------------------------- #

def _match_margin(sa, margin, used_sa, used_zr):
    """企业账「收…保证金」正额 ↔ 银行账保证金负额，同额 1:1 消耗（FIFO）。"""
    pool = {}
    for v in sa:
        if v.amount is None or v.amount <= 0 or MARKER_MARGIN not in v.text:
            continue
        if v.excel_row in used_sa:
            continue
        pool.setdefault(v.abs_amount, []).append(v)
    for amount in pool:
        pool[amount].sort(key=lambda v: v.excel_row)

    out = []
    for v in sorted(margin, key=lambda x: x.excel_row):
        if v.amount is None:
            continue
        bucket = pool.get(abs(v.amount))
        if not bucket:
            continue
        sa_v = bucket[0]
        note = "" if len(bucket) == 1 else f"同额企业账共 {len(bucket)} 条，任选一条即可"
        bucket.pop(0)
        used_sa.add(sa_v.excel_row)
        used_zr.add(v.excel_row)
        out.append(Pair(
            confidence=Confidence.MARGIN,
            code=None,
            candidates=(),
            sa_details=(SaDetail(sa_v, Role.RECEIPT),),
            zr_vouchers=(v,),
            note="保证金同额配对（无编号可用）" + (f"；{note}" if note else ""),
        ))
    return out


def principal_of(voucher, interest):
    """派生本金 = |ZR 金额| − 结息额。"""
    if voucher.amount is None or interest is None:
        return None
    return abs(voucher.amount) - interest


# --------------------------------------------------------------------------- #
# 未匹配归因
# --------------------------------------------------------------------------- #

def _collect_unmatched_sa(sa, used_sa, groups, dups=None):
    out = []
    dups = dups if dups is not None else dup_sa_numbers(sa)
    for v in sa:
        if v.excel_row in used_sa:
            continue
        if is_dup_sa(v, dups):
            out.append(Unmatched(v, dup_sa_reason(v, dups)))
            continue
        if extract_code(v.text):
            reason = "同编号组内未找到可配对的银行账(结息)凭证"
        elif MARKER_INTEREST in v.text:
            reason = "文本中无编号（利息调整行），无法归组"
        else:
            reason = "文本中无编号，无法归组"
        out.append(Unmatched(v, reason))
    return out


def _collect_unmatched_zr(zr, settle, settle_unparsed, margin, used_zr, zr_dups=None):
    parsed = {v.excel_row for v, _ in settle}
    unparsed = {v.excel_row for v, _ in settle_unparsed}
    margin_rows = {v.excel_row for v in margin}
    dups = zr_dups if zr_dups is not None else dup_zr_texts(zr)

    out = []
    for v in zr:
        if v.excel_row in used_zr:
            continue
        if is_dup_zr(v, dups):
            out.append(Unmatched(v, dup_zr_reason(v, dups)))
            continue
        if v.excel_row in unparsed:
            reason = "结息金额无法从文本/摘要中解析"
        elif v.excel_row in parsed:
            reason = "编号组内未找到「本金+利息」同时吻合的凭证"
        elif v.excel_row in margin_rows:
            reason = "企业账中无同额「收保证金」凭证"
        else:
            reason = "非结息类且未能同额配对"
        out.append(Unmatched(v, reason))
    return out


# --------------------------------------------------------------------------- #
# 对外便捷入口
# --------------------------------------------------------------------------- #

def analyze(path, sheet=None):
    """一步到位：读文件 → 匹配 → 返回 MatchResult。"""
    import os

    from excel_reader import choose_sheet, read_table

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
    return build_result(sa, zr, source_path=str(path), source_mtime=mtime,
                        headers=headers, sheet_name=chosen["name"])
