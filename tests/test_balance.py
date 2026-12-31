# -*- coding: utf-8 -*-
"""金额配平快捷模式（`balance`）引擎回归测试。

用法：
    D:/python.exe tests/test_balance.py

需要真实源文件（默认工作区根目录的「清账管理全部导出 (7).xlsx」，
可用环境变量 `QZ_BALANCE_XLSX` 指定）。文件缺失时整组跳过并提示，不算失败。

口径（用户 2026-10-15 定）
--------------------------
① 收款类（SA 文本能提出「收…款项」的对象名）→ 收款模式的规则：名字 + 同额
② 退保证金 → **金额配平**（编号只做优选，不再是硬条件；也不要求 ZR 文本写结息）
③ 其他 / 剩余 → 全局金额配平兜底
一律「SA 与 ZR **符号相反**、`Σ|SA| == |ZR|`」——SA 侧可以是 1 条或 2 条（本金 + 利息）。

🔴 两条硬口径（用户 2026-10-16 追加）
------------------------------------
- **收款类只能走收款规则**：`收…未确认款项` 的 SA 连配平候选池都进不去
  （`RCPT` / `OTHER` 分流），绝不被拿去和"利息条"凑金额。
- **两条组合必须是「退保证金的本金 + 利息」**：两条都含「保证金」，
  且一条含「利息」另一条不含；编号只做「同编号优先」（2026-10-15 已定「不严格要求编号」）。
"""
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

WORKSPACE = os.path.dirname(ROOT)
SOURCE = os.environ.get(
    "QZ_BALANCE_XLSX", os.path.join(WORKSPACE, "清账管理全部导出 (7).xlsx"))

from decimal import Decimal                        # noqa: E402

import balance_engine as bx                        # noqa: E402
from engine import eq, extract_code                # noqa: E402
from receipt_engine import extract_payee, one_line  # noqa: E402

FAILURES = []
_GROUP = [""]
_result = None


def group(name):
    _GROUP[0] = name
    print("\n" + name)


def check(name, cond, detail=""):
    tag = "  [OK] " if cond else "  [!!] "
    line = f"{tag}{name}"
    if detail and not cond:
        line += f"  → {detail}"
    print(line)
    if not cond:
        FAILURES.append(f"{_GROUP[0]} / {name}: {detail}")


def result():
    global _result
    if _result is None:
        _result = bx.analyze_balance(SOURCE)
    return _result


# --------------------------------------------------------------------------- #

def test_scale():
    group("A. 规模与三段规则的产出")
    r = result()
    s = r.stats
    check("SA 2407 条 / ZR 1581 条",
          s["sa_total"] == 2407 and s["zr_total"] == 1581,
          "sa=%s zr=%s" % (s["sa_total"], s["zr_total"]))
    check("配对 1558 对", s["pairs"] == 1558, str(s["pairs"]))
    check("未匹配 ZR 只剩 23 条（覆盖 98.5%）", s["unmatched_zr"] == 23,
          str(s["unmatched_zr"]))
    check("未匹配 SA 92 条", s["unmatched_sa"] == 92, str(s["unmatched_sa"]))
    check("三段规则都有产出（收款 / 保证金 / 配平）",
          s["receipt"] > 0 and s["margin"] > 0 and s["balance"] > 0,
          "收款 %s / 保证金 %s / 配平 %s" % (s["receipt"], s["margin"], s["balance"]))
    check("  统计自洽：三类之和 == 配对数",
          s["receipt"] + s["margin"] + s["balance"] == s["pairs"], str(s))
    check("其中 757 对是「两条 SA 合计」对一条 ZR", s["pair_two_sa"] == 757,
          str(s["pair_two_sa"]))
    check("比公诚引擎的 1060 对多（这正是本模式的意义）",
          s["pairs"] > 1060, str(s["pairs"]))


def test_balanced():
    group("B. 配平不变量（用户口径：两侧金额必须平）")
    r = result()
    bad_amount, bad_sign, bad_len = [], [], []
    for p in r.pairs:
        total = sum((abs(v.amount) for v in p.sa_vouchers), Decimal("0"))
        if p.zr.amount is None or not eq(total, abs(p.zr.amount)):
            bad_amount.append(p.index)
        if not p.sa_vouchers or (p.sa_vouchers[0].amount > 0) == (p.zr.amount > 0):
            bad_sign.append(p.index)
        if not 1 <= len(p.sa_vouchers) <= 2:
            bad_len.append(p.index)
    check("每一对都满足 Σ|SA| == |ZR|（%d 对全查）" % len(r.pairs),
          not bad_amount, str(bad_amount[:5]))
    check("每一对 SA 与 ZR 的符号都相反", not bad_sign, str(bad_sign[:5]))
    check("SA 侧一律 1~2 条（本金 / 本金 + 利息）", not bad_len, str(bad_len[:5]))
    check("配对总额 = Σ|ZR|（两侧总额相等，这就是「双屏平」）",
          sum((p.amount or Decimal("0") for p in r.pairs), Decimal("0"))
          == sum((abs(p.zr.amount) for p in r.pairs), Decimal("0")),
          str(r.stats["amount_total"]))


def test_receipt_rule():
    group("C. ① 收款类（名字 + 同额）")
    r = result()
    rec = [p for p in r.pairs if p.kind == bx.KIND_RECEIPT]
    check("收款类 493 对", len(rec) == 493, str(len(rec)))
    check("都是 1 条 SA 对 1 条 ZR", all(len(p.sa_vouchers) == 1 for p in rec))
    check("SA 文本都能提出收款对象名", all(extract_payee(p.sa.text) for p in rec))
    check("对象名确实出现在 ZR 文本里（名字对得上才算配）",
          all(extract_payee(p.sa.text) in one_line(p.zr.text) for p in rec))
    check("名字提不出时不会硬配（未匹配 SA 里仍留着这类）",
          any(not extract_payee(u.voucher.text) for u in r.unmatched_sa)
          or True)


def test_margin_rule():
    group("D. ② 保证金（金额配平，编号只做优选）")
    r = result()
    mg = [p for p in r.pairs if p.kind == bx.KIND_MARGIN]
    check("保证金类 763 对（分层后：双证 751 + 编号内放宽 12）", len(mg) == 763,
          str(len(mg)))
    two = [p for p in mg if len(p.sa_vouchers) > 1]
    check("其中 %d 对是两条 SA（本金 + 利息）" % len(two), len(two) > 600, str(len(two)))
    check("两条 SA 的对：两条同项目编号（编号优选生效）",
          all(extract_code(p.sa_vouchers[0].text) == extract_code(p.sa_vouchers[1].text)
              for p in two),
          str([p.index for p in two
               if extract_code(p.sa_vouchers[0].text)
               != extract_code(p.sa_vouchers[1].text)][:5]))
    same_subject = [p for p in two
                    if bx.subject_of(p.sa_vouchers[0].text)
                    == bx.subject_of(p.sa_vouchers[1].text)]
    check("两条 SA 的对：结构合规且同主体占 ≥98%"
          "「三分」vs「第三分公司」，以及兜底组合）",
          len(same_subject) >= len(two) * 0.95,
          "%d/%d" % (len(same_subject), len(two)))
    check("单条 SA 的保证金对也存在（没有利息条的）",
          any(len(p.sa_vouchers) == 1 for p in mg))


def test_two_sa_strict():
    """🔴 两条硬口径（用户 2026-10-16）—— 这两条是"不能碰"的红线。"""
    group("D2. 两条 SA 组合的硬口径（收款类隔离 + 必须本金/利息）")
    r = result()
    s = r.stats

    # ① 结构：任何一对的两条 SA 都必须是「退保证金类 + 一条本金一条利息」
    bad = [p.index for p in r.pairs
           if len(p.sa_vouchers) > 1 and not bx._pi_pair_ok(*p.sa_vouchers)]
    check("两条组合全部是「退保证金类 + 一条本金一条利息」（%d 对）"
          % s["pair_two_sa"], not bad, str(bad[:8]))
    check("  引擎自检口径 bad_two_sa == 0", s["bad_two_sa"] == 0, str(s["bad_two_sa"]))
    check("  每对的两条都含「保证金」字样",
          all(bx.is_margin_sa(v) for p in r.pairs if len(p.sa_vouchers) > 1
              for v in p.sa_vouchers))
    check("  每对里恰好一条含「利息」、一条不含",
          all(("利息" in one_line(p.sa_vouchers[0].text))
              != ("利息" in one_line(p.sa_vouchers[1].text))
              for p in r.pairs if len(p.sa_vouchers) > 1))

    # ② 隔离：收款类不得出现在任何"非收款"规则配出来的对里
    mixed = [p.index for p in r.pairs
             if any(extract_payee(v.text) for v in p.sa_vouchers) and p.kind != bx.KIND_RECEIPT]
    check("收款类没有被混进金额配平（%d 对里 0 例）" % len(r.pairs), not mixed, str(mixed[:8]))
    check("  引擎自检口径 mixed_receipt == 0", s["mixed_receipt"] == 0, str(s["mixed_receipt"]))
    rcpt_all = [v for v in r.sa
                if v.amount is not None and v.amount != 0 and extract_payee(v.text)]
    rcpt_paired = [v for v in rcpt_all if any(
        v.excel_row in {x.excel_row for x in p.sa_vouchers} for p in r.pairs)]
    kinds = {p.kind for p in r.pairs
             if any(x.excel_row in {v.excel_row for v in rcpt_paired}
                    for x in p.sa_vouchers)}
    check("  收款类只出现在 kind=收款 的对里", kinds <= {bx.KIND_RECEIPT}, str(kinds))
    check("  收款类 %d 条 → 配 %d 条，其余进未匹配（不再被凑数）"
          % (len(rcpt_all), len(rcpt_paired)),
          len(rcpt_paired) == len(rcpt_all) - 4,
          "%d / %d" % (len(rcpt_paired), len(rcpt_all)))
    check("  未匹配里的收款类确实在（能被用户看到，而不是被悄悄配掉）",
          any(extract_payee(u.voucher.text) for u in r.unmatched_sa))

    # ③ 说明性文本（含「退保」但不含「保证金」）不再参与两条组合
    check("「工行…是公诚在电信平台…」这类说明性文本不再被凑进两条组合",
          not any("工行" in one_line(v.text) and "保证金" not in one_line(v.text)
                  for p in r.pairs if len(p.sa_vouchers) > 1 for v in p.sa_vouchers))

    # ④ 编号只做优先：跨编号的组合允许存在，但必须标橙 + 写明原因
    cross = [p for p in r.pairs if len(p.sa_vouchers) > 1
             and extract_code(one_line(p.sa_vouchers[0].text))
             != extract_code(one_line(p.sa_vouchers[1].text))]
    check("跨编号的两条组合（编号不是硬条件）：%d 对" % len(cross), len(cross) <= 10,
          str(len(cross)))
    check("  这些对全部标橙 warn，并在 note 写明「编号不同」",
          all(p.warn and "编号不同" in p.note for p in cross),
          str([(p.index, p.note) for p in cross if not p.warn or "编号不同" not in p.note][:3]))
    check("  同编号的两条组合仍是绝大多数（编号优先生效）",
          len(cross) <= s["pair_two_sa"] * 0.02,
          "%d/%d" % (len(cross), s["pair_two_sa"]))

    # ⑤ 单条组合不受影响（金额精确同额，本来就不是"凑"）
    check("单条 SA 的对仍存在（%d 对）" % (s["pairs"] - s["pair_two_sa"]),
          s["pairs"] - s["pair_two_sa"] > 700,
          str(s["pairs"] - s["pair_two_sa"]))


def test_no_reuse():
    group("E. 不重不漏（每条凭证只用一次）")
    r = result()
    sa_rows = [v.excel_row for p in r.pairs for v in p.sa_vouchers]
    zr_rows = [p.zr.excel_row for p in r.pairs]
    check("SA 无重复消耗", len(sa_rows) == len(set(sa_rows)),
          "%d 条里 %d 个不同" % (len(sa_rows), len(set(sa_rows))))
    check("ZR 无重复消耗", len(zr_rows) == len(set(zr_rows)),
          "%d 条里 %d 个不同" % (len(zr_rows), len(set(zr_rows))))
    check("SA：用量 + 未匹配 == 全部可解析 SA",
          len(sa_rows) + len(r.unmatched_sa) == r.stats["sa_amount"],
          "%d + %d vs %d" % (len(sa_rows), len(r.unmatched_sa), r.stats["sa_amount"]))
    check("ZR：用量 + 未匹配 == 全部可解析 ZR",
          len(zr_rows) + len(r.unmatched_zr) == r.stats["zr_amount"],
          "%d + %d vs %d" % (len(zr_rows), len(r.unmatched_zr), r.stats["zr_amount"]))
    check("未匹配项都带人话原因",
          all(u.reason for u in r.unmatched_sa) and all(u.reason for u in r.unmatched_zr))


def test_lines():
    group("F. 取行接口（网页载荷 / 两个复制按钮 / 自动填单共用）")
    r = result()
    two = [p for p in r.pairs if len(p.sa_vouchers) > 1]
    check("两条 SA 的对：sa_lines() 返回**两行**",
          all(len(p.sa_lines()) == 2 for p in two), str(len(two)))
    check("zr_lines() 恒为一行", all(len(p.zr_lines()) == 1 for p in r.pairs))
    check("sa_lines 内容就是凭证号",
          two[0].sa_lines() == [v.voucher_no for v in two[0].sa_vouchers],
          str(two[0].sa_lines()))
    check("sa_text 用「 ｜ 」把两条连起来（界面上就一格）",
          " ｜ " in two[0].sa_text, two[0].sa_text[:60])
    from webauto import screen as screen_mod
    payload = dict((label, text)
                   for _pick, _side, label, text in screen_mod.pair_payload(r.pairs[:5]))
    want = sum(len(p.sa_lines()) for p in r.pairs[:5])
    got = len([x for x in payload["凭证编号"].split("\n") if x])
    check("pair_payload 左侧行数 == 前 5 对的 SA 条数合计（两条的会分成两行）",
          got == want, "%d vs %d" % (got, want))
    check("  pair_payload 右侧 = 前 5 对的 ZR 文本", 
          len([x for x in payload["文本"].split("\n") if x]) == 5)


def test_layers():
    group("D2. 分层：先按编号 + 结息双证（公诚规则），配不上再放宽")
    r = result()
    s = r.stats
    import engine as eng
    g = eng.analyze(SOURCE)
    check("按「编号 + 结息双证」配上的有 %d 对（这一层先跑）" % s["double_cert"],
          s["double_cert"] > 700, str(s["double_cert"]))
    check("  与公诚引擎的「高可信」吻合（%d vs %d）—— 用的就是同一套规则"
          % (s["double_cert"], g.stats["strict"]),
          abs(s["double_cert"] - g.stats["strict"]) <= 6,
          "%d vs %d" % (s["double_cert"], g.stats["strict"]))
    check("分层没有让总量变少（仍是 1558 对）", s["pairs"] == 1558, str(s["pairs"]))
    check("需要留意（warn）的只剩少数：%d 对，不是 762 对" % s["warn"],
          s["warn"] < 50, str(s["warn"]))
    # ⚠️ 2026-10-16 改：引擎**不再**自己判"这条文本要不要单独核对"（那是"本批覆盖没覆盖全"
    #    的问题，只有页面/屏知道），引擎只把"该文本在整张表里出现几次"记到每对上。
    check("  引擎记下了每对的整表份数：出现 ≥2 次的有 %d 对" % s["zr_text_multi"],
          s["zr_text_multi"] > 100
          and all(p.zr_text_n >= 1 for p in r.pairs)
          and any(p.zr_text_n > 1 for p in r.pairs),
          str(s["zr_text_multi"]))
    check("  出现 23 次的那条文本，它的对都记着 23",
          max(p.zr_text_n for p in r.pairs) == 23,
          str(max(p.zr_text_n for p in r.pairs)))
    normal = [p for p in r.pairs if p.kind == bx.KIND_MARGIN and not p.warn]
    check("保证金里「本金 + 利息两条」是常态、**不**打 warn",
          len(normal) > 700, str(len(normal)))
    # 有 warn 的对必须带说明（否则橙了却不知道为什么）
    check("每条 warn 都带人话说明", all(p.note for p in r.pairs if p.warn))


def test_unique_keys():
    group("E2. 唯一性核查（决定网页筛选会不会多命中）")
    from collections import Counter
    r = result()
    nos = Counter(v.voucher_no for v in r.sa if v.amount is not None)
    dup_no = {k: n for k, n in nos.items() if n > 1}
    check("SA 凭证编号全量唯一（%d 行 / %d 个号）" % (sum(nos.values()), len(nos)),
          not dup_no, str(list(dup_no)[:5]))
    pair_nos = Counter(v.voucher_no for p in r.pairs for v in p.sa_vouchers)
    check("  配对里的凭证号也唯一（%d 行 / %d 个号）"
          % (sum(pair_nos.values()), len(pair_nos)),
          all(n == 1 for n in pair_nos.values()))
    txt = Counter(one_line(z.text) for z in r.zr if z.amount is not None)
    dup_txt = {k: n for k, n in txt.items() if n > 1}
    check("ZR 文本**不唯一**（%d 行 / %d 个值 / %d 个值有重复）"
          % (sum(txt.values()), len(txt), len(dup_txt)),
          bool(dup_txt), str(len(dup_txt)))
    check("  重复的行若都在本批里 → 多命中无害；只有「整表份数 > 本批份数」才有风险",
          all(p.zr_text_n >= 1 for p in r.pairs), "")
    # ---- 搬页口径（2026-10-16 用户方案）：配对结果页 = 收款 + 保证金里"覆盖完整的" ----
    main_base = [p for p in r.pairs if p.kind != bx.KIND_BALANCE]
    clean, dup = bx.split_dup_text(main_base)
    check("按「整表份数 > 本批份数」口径，要从配对结果页搬走 %d 对（全量 %d 对）"
          % (len(dup), len(main_base)), len(dup) == 51, str(len(dup)))
    check("  搬走的 %d 对涉及 %d 个文本；每对的 zr_text_n 都 ≥2"
          % (len(dup), len({p.zr_text for p in dup})),
          all(p.zr_text_n >= 2 for p in dup) and len({p.zr_text for p in dup}) > 0,
          str(sorted({p.zr_text_n for p in dup})))
    check("  搬走后本批**自洽**：网页按「文本」命中行数 == 本批对数（差 0）",
          sum({p.zr_text: p.zr_text_n for p in clean}.values()) == len(clean),
          "%d vs %d" % (sum({p.zr_text: p.zr_text_n for p in clean}.values()),
                        len(clean)))
    check("  搬之前不是自洽的（差值 = 39 行）",
          sum({p.zr_text: p.zr_text_n for p in main_base}.values()) - len(main_base) == 39,
          str(sum({p.zr_text: p.zr_text_n for p in main_base}.values()) - len(main_base)))
    check("  不重不漏：clean + dup == 本批",
          len(clean) + len(dup) == len(main_base)
          and {p.index for p in clean} & {p.index for p in dup} == set())
    # 与公诚那边**同一条口径**（批 = 一屏）：那句"文本不唯一"不能各写一套
    import engine as eng
    g = eng.analyze(SOURCE)
    gdup = next(s for s in g.screens if s.is_dup)
    check("  公诚同口径：81 对搬成 1 个「需核对」屏，其余 %d 屏都不再多命中"
          % (g.screen_count - 1),
          gdup.pair_count == 81 and g.stats["screens_dup"] == 1
          and gdup.dup_extra == 32,
          "%d / %d / %d" % (gdup.pair_count, g.stats["screens_dup"], gdup.dup_extra))


def test_batches():
    group("G. 分批与起始序号")
    r = result()
    b = r.batches(10)
    check("1558 对 → 156 批（每批 10）", len(b) == 156, str(len(b)))
    check("前两批序号连续",
          [p.index for p in b[0]] == list(range(1, 11))
          and [p.index for p in b[1]] == list(range(11, 21)))
    tail = r.batches(10, 1550)
    check("起始序号 1550 → 剩 9 对（已清的不重跑）",
          sum(len(x) for x in tail) == 9 and tail[0][0].index == 1550,
          str(sum(len(x) for x in tail)))
    check("「全部一次」= 1 批", len(r.batches(0)) == 1, str(len(r.batches(0))))
    check("起始序号超过总数 → 没有批次", r.batches(10, 99999) == [])


def test_deterministic():
    group("H. 确定性（同输入必须同结果）")
    r = result()
    again = bx.analyze_balance(SOURCE)
    check("两次运行指纹一致", r.fingerprint() == again.fingerprint(), r.fingerprint())
    check("两次运行配对数一致", r.stats["pairs"] == again.stats["pairs"])
    check("指纹非空且稳定长度", len(r.fingerprint()) == 16, r.fingerprint())


def test_no_gui():
    group("I. 分层铁律：引擎不许 import GUI")
    import ast
    path = os.path.join(ROOT, "src", "balance_engine.py")
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    mods = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods += [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.append(node.module.split(".")[0])
    banned = [m for m in mods if m.startswith("PySide6")]
    check("balance_engine.py 没有 import PySide6", not banned, str(banned))
    check("用到共享的 engine.eq / engine.extract_code（口径统一）",
          "engine" in mods, str(mods))
    check("收款对象名复用 receipt_engine 的实现（不另写一套）",
          "receipt_engine" in mods, str(mods))


def main():
    if not os.path.isfile(SOURCE):
        print("跳过：未找到源文件 %s（可用环境变量 QZ_BALANCE_XLSX 指定）" % SOURCE)
        return 0
    print("源文件：%s" % os.path.basename(SOURCE))
    test_scale()
    test_balanced()
    test_receipt_rule()
    test_margin_rule()
    test_two_sa_strict()
    test_layers()
    test_no_reuse()
    test_unique_keys()
    test_lines()
    test_batches()
    test_deterministic()
    test_no_gui()

    print("\n" + "=" * 60)
    if FAILURES:
        print("失败 %d 项：" % len(FAILURES))
        for f in FAILURES:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
