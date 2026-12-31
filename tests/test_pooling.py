# -*- coding: utf-8 -*-
"""资金归集模式引擎回归测试：范围收窄、正负相反配对、方向自洽、同额多解、
分批、确定性。

用法：
    D:/python.exe tests/test_pooling.py

需要真实源文件（默认工作区根目录的「清账管理全部导出 (4).xlsx」，
可用环境变量 `QZ_POOLING_XLSX` 指定）。文件缺失时整组跳过并提示，不算失败。

口径（用户 2026-10-13 定）：
    ① 范围：SA 文本含「资金归集」；ZR 文本含「归集」或「下拨」
    ② 配对：金额**正负相反、绝对值相等**（SA -X ↔ ZR +X，或 SA +X ↔ ZR -X）
    ③ 方向：SA 为负 = 归集、为正 = 下拨（同额多解时用它再筛一刀）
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
    "QZ_POOLING_XLSX", os.path.join(WORKSPACE, "清账管理全部导出 (4).xlsx"))

import models               # noqa: E402
import pooling_engine as px  # noqa: E402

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
        _result = px.analyze_pooling(SOURCE)
    return _result


# --------------------------------------------------------------------------- #

def test_scope():
    group("A. 范围收窄（只认资金归集业务）")
    r = result()
    s = r.stats
    check("SA 共 293 条", s["sa_total"] == 293, str(s["sa_total"]))
    check("ZR 共 293 条", s["zr_total"] == 293, str(s["zr_total"]))
    check("SA 全部命中「资金归集」（这份导出是纯资金归集）",
          s["sa_scope"] == s["sa_total"] == 293,
          "scope=%s total=%s" % (s["sa_scope"], s["sa_total"]))
    check("ZR 全部命中「归集/下拨」", s["zr_scope"] == s["zr_total"] == 293,
          "scope=%s total=%s" % (s["zr_scope"], s["zr_total"]))
    check("没有范围外的行", s["sa_out_scope"] + s["zr_out_scope"] == 0,
          "%s/%s" % (s["sa_out_scope"], s["zr_out_scope"]))

    # 关键词识别的纯函数（不依赖文件，直接喂文本）
    check("「中信银行资金归集」算资金归集 SA",
          px.is_pooling_sa(_v("中信银行资金归集")))
    check("「收中国电信股份有限公司广东分公司款项」不算资金归集 SA",
          not px.is_pooling_sa(_v("收中国电信股份有限公司广东分公司款项")))
    zr1 = ("1000000143830_归集NO:GZ0002,GZ5235_1000000143830_"
           "广东省通信产业服务有限公司_6202000000000000005")
    zr2 = ("1000000143280_下拨NO:GZ0002,GZ5235_1000000143280_"
           "广东省通信产业服务有限公司_6202000000000000005")
    check("长串归集文本 → 方向「归集」", px.direction_of(zr1) == "归集", px.direction_of(zr1))
    check("长串下拨文本 → 方向「下拨」", px.direction_of(zr2) == "下拨", px.direction_of(zr2))
    check("普通收款文本不带方向（会被排除出范围）",
          px.direction_of("261000110TX2500339085#结算收款业务") == "")
    check("SA 为负 → 应有方向「归集」", px.expected_direction(models.Decimal("-50")) == "归集")
    check("SA 为正 → 应有方向「下拨」", px.expected_direction(models.Decimal("50")) == "下拨")


def _v(text, amount="0"):
    """造一个只带文本/金额的 Voucher（纯函数测试用）。"""
    return models.Voucher(excel_row=1, kind="SA", voucher_no="x", vtype="SA",
                          date="", amount=models.Decimal(amount), text=text,
                          abstract="", source="", raw=None)


def test_pairs():
    group("B. 配对不变量：同额、正负相反、不重不漏")
    r = result()
    pairs = r.pairs
    s = r.stats
    check("配对 293 对（SA 范围内全部配上）", s["pairs"] == 293, str(s["pairs"]))
    check("未匹配 SA / ZR 都是 0",
          s["unmatched_sa"] == 0 and s["unmatched_zr"] == 0,
          "%s / %s" % (s["unmatched_sa"], s["unmatched_zr"]))

    bad_sign, bad_amt = [], []
    for p in pairs:
        a, b = p.sa.amount, p.zr.amount
        if a is None or b is None or a * b >= 0:
            bad_sign.append(p.index)
        elif abs(abs(a) - abs(b)) > models.TOL:
            bad_amt.append(p.index)
    check("每一对都是「一正一负」", not bad_sign, str(bad_sign[:5]))
    check("每一对绝对值相等（容差 0.005）", not bad_amt, str(bad_amt[:5]))

    sa_rows = [p.sa.excel_row for p in pairs]
    zr_rows = [p.zr.excel_row for p in pairs]
    check("一条 SA 只出现在一对里", len(sa_rows) == len(set(sa_rows)), str(len(sa_rows)))
    check("一条 ZR 只出现在一对里", len(zr_rows) == len(set(zr_rows)), str(len(zr_rows)))
    check("序号 = 1..N 连续", [p.index for p in pairs] == list(range(1, len(pairs) + 1)))
    check("配对按 SA 行号升序（顺序只来自输入原序）", sa_rows == sorted(sa_rows))


def test_direction():
    group("C. 方向自洽：SA 负 = 归集，SA 正 = 下拨")
    r = result()
    neg = [p for p in r.pairs if p.sa.amount < 0]
    pos = [p for p in r.pairs if p.sa.amount > 0]
    check("为负的对 236 条（归集）", len(neg) == 236, str(len(neg)))
    check("为正的对 57 条（下拨）", len(pos) == 57, str(len(pos)))
    check("SA 为负 → ZR 方向全是「归集」",
          all(p.direction == "归集" for p in neg),
          str([p.index for p in neg if p.direction != "归集"][:5]))
    check("SA 为正 → ZR 方向全是「下拨」",
          all(p.direction == "下拨" for p in pos),
          str([p.index for p in pos if p.direction != "下拨"][:5]))
    check("stats 里的归集/下拨计数与配对一致",
          r.stats["collect"] == len(neg) and r.stats["disburse"] == len(pos),
          "%s/%s" % (r.stats["collect"], r.stats["disburse"]))
    check("金额合计 = 各对绝对值之和",
          r.stats["amount_total"] == sum((abs(p.sa.amount) for p in r.pairs),
                                         models.Decimal("0")))


def test_multi():
    group("D. 同额多解：按顺序配 + 标注提醒")
    r = result()
    multi = [p for p in r.pairs if p.is_multi]
    check("存在同额多解的对（金额能撞车）", len(multi) > 0, str(len(multi)))
    check("多解对都带 note（提醒人工核对）",
          all(p.note and "顺序" in p.note for p in multi))
    check("多解对的方向仍然自洽",
          all(p.direction in ("归集", "下拨") for p in multi))
    check("非多解对没有 note",
          all(not p.note for p in r.pairs if not p.is_multi))
    # 同额组：组里的每一对都被标注（不能只标到组里最后剩单候选的那几条）
    from collections import Counter
    sizes = Counter((p.sa.abs_amount, p.sa.amount > 0) for p in r.pairs)
    dup = [k for k, n in sizes.items() if n > 1]
    in_dup = {p.index for p in r.pairs if (p.sa.abs_amount, p.sa.amount > 0) in dup}
    check("同额组里的每一对都被标了 note（不是只标一部分）",
          in_dup <= {p.index for p in multi},
          "组里有 %d 对但只标了 %d 对" % (len(in_dup), len(in_dup & {p.index for p in multi})))


def test_texts():
    group("E. 送网文本：左凭证号、右 ZR 全串文本")
    r = result()
    check("sa_texts / zr_texts 条数 = 配对数",
          len(r.sa_texts()) == len(r.pairs) and len(r.zr_texts()) == len(r.pairs))
    check("左栏文本就是「中信银行资金归集」",
          all(t == "中信银行资金归集" for t in r.sa_texts()),
          str(r.sa_texts()[:1]))
    check("右栏文本带「归集」或「下拨」",
          all(("归集" in t) or ("下拨" in t) for t in r.zr_texts()))
    check("文本里绝不能有换行（批量粘贴按行拆分）",
          all(("\n" not in t) and ("\r" not in t)
              for t in r.sa_texts() + r.zr_texts()))

    # 与网页层同源：pair_payload 左凭证号 / 右文本
    from webauto import screen
    pl = dict((p, t) for p, _s, _l, t in screen.pair_payload(r.pairs[:3]))
    left = [x for x in pl["left"].split("\n") if x]
    right = [x for x in pl["right"].split("\n") if x]
    check("网页左侧填的是 SA 凭证号",
          left == [p.sa.voucher_no for p in r.pairs[:3]], str(left))
    check("网页右侧填的是 ZR 文本",
          right == [p.zr_text for p in r.pairs[:3]], str(right)[:60])


def test_batches():
    group("F. 分批与起始序号")
    r = result()
    b10 = r.batches(10)
    check("293 对按 10 批 → 30 批（29×10 + 3）",
          len(b10) == 30 and len(b10[-1]) == 3, "%s/%s" % (len(b10), len(b10[-1])))
    check("批内序号连续", [p.index for p in b10[0]] == list(range(1, 11)))
    check("全部档位（0）→ 1 批", len(r.batches(0)) == 1)
    check("起始序号 291 → 只剩 3 对、1 批",
          sum(len(b) for b in r.batches(10, 291)) == 3
          and len(r.batches(10, 291)) == 1,
          str([[p.index for p in b] for b in r.batches(10, 291)]))
    check("起始序号超界 → 空列表", r.batches(10, 999) == [])
    check("空结果分批返回空列表", px.PoolingResult().batches(10) == [])


def test_deterministic():
    group("G. 确定性（同输入跑两次结果必须一致）")
    a = result()
    b = px.analyze_pooling(SOURCE)
    check("指纹一致", a.fingerprint() == b.fingerprint(),
          "%s vs %s" % (a.fingerprint(), b.fingerprint()))
    check("配对数量一致", len(a.pairs) == len(b.pairs))
    check("逐对的 SA/ZR 行号一致",
          [(p.sa.excel_row, p.zr.excel_row) for p in a.pairs]
          == [(p.sa.excel_row, p.zr.excel_row) for p in b.pairs])
    check("指纹非空且是 16 位", len(a.fingerprint()) == 16, a.fingerprint())


def test_no_gui():
    group("H. 引擎不许碰界面（AST 检查 import 语句）")
    import ast

    path = os.path.join(ROOT, "src", "pooling_engine.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    mods = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods += [al.name.split(".")[0] for al in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.append(node.module.split(".")[0])
    banned = [m for m in mods if m.startswith("PySide6")]
    check("pooling_engine.py 没有 import PySide6", not banned, str(banned))
    check("用到共享的 engine.eq / models（口径统一）",
          "engine" in mods and "models" in mods, str(mods))


def main():
    if not os.path.isfile(SOURCE):
        print("跳过：未找到源文件 %s（可用环境变量 QZ_POOLING_XLSX 指定）" % SOURCE)
        return 0
    print("源文件：%s" % os.path.basename(SOURCE))
    test_scope()
    test_pairs()
    test_direction()
    test_multi()
    test_texts()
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
