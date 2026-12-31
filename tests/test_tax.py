# -*- coding: utf-8 -*-
"""税金对账引擎回归：两个真实文件 + 一批不变量。

用法：
    D:/python.exe tests/test_tax.py

源文件缺失时跳过（不算失败）。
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

TAX_SOURCE = os.environ.get("QZ_TAX_XLSX", os.path.join(WORKSPACE, "税金1019.XLSX"))
TRE_SOURCE = os.environ.get(
    "QZ_TREASURY_XLSX", os.path.join(WORKSPACE, "清账管理全部导出 (9).xlsx"))

import tax_engine  # noqa: E402
from webauto import screen as web_screen  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    print(("  [OK] " if cond else "  [!!] ") + name
          + (f"  → {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(name)


def main():
    if not (os.path.isfile(TAX_SOURCE) and os.path.isfile(TRE_SOURCE)):
        print("跳过：未找到税金明细账或司库待清账文件")
        return 0

    r = tax_engine.analyze_tax(TAX_SOURCE, TRE_SOURCE)
    s = r.stats

    print("\nA. 规模与三段产出")
    check("税金明细账 3780 行", s["tax_rows"] == 3780, str(s["tax_rows"]))
    check("透视出 1080 个凭证", s["tax_groups"] == 1080, str(s["tax_groups"]))
    check("司库 SA 15 条 / ZR 246 条", s["sa_rows"] == 15 and s["zr_rows"] == 246,
          f"{s['sa_rows']} / {s['zr_rows']}")
    check("配对 11 对", s["pairs"] == 11, str(s["pairs"]))
    check("65 张税单 → 65 条 ZR", s["tickets"] == 65 and s["zr_pairs"] == 65,
          f"{s['tickets']} / {s['zr_pairs']}")
    check("未匹配 SA 4 条 / ZR 181 条",
          s["unmatched_sa"] == 4 and s["unmatched_zr"] == 181,
          f"{s['unmatched_sa']} / {s['unmatched_zr']}")
    check("未匹配 ZR 拆分：164 条税单无 SA + 17 条非税/无税单号",
          s["unmatched_zr_tax"] == 164 and s["unmatched_zr_other"] == 17,
          f"{s['unmatched_zr_tax']} / {s['unmatched_zr_other']}")
    check("总金额 12,748.56", str(s["amount_total"]) == "12748.56",
          str(s["amount_total"]))

    print("\nB. 一对多的不变量")
    check("每对：|SA| == 税金凭证合计 == ZR 合计",
          all(p.diff() == 0 and abs(p.sa.amount) == p.group.total == p.zr_amount
              for p in r.pairs))
    check("每对：税单数 == ZR 条数",
          all(len(p.zr_vouchers) == p.group.ticket_count for p in r.pairs))
    check("每对：SA 去首位 0 后 == 税金凭证号",
          all(p.sa.voucher_no.startswith("0")
              and p.sa.voucher_no[1:] == p.group.voucher_no for p in r.pairs))
    check("每条 ZR 文本都带自己那张税单的税单号",
          all(any(t.ticket in z.text for z in p.zr_vouchers)
              for p in r.pairs for t in p.group.tickets))
    check("一对多的规模：9 / 2 / 6 / 5 / 8 …（首对 9 条 ZR）",
          len(r.pairs[0].zr_vouchers) == 9,
          str(len(r.pairs[0].zr_vouchers)))

    print("\nC. 借贷符号：借正贷负")
    g = r.tax_groups["100057129"]
    check("全贷方凭证的合计为负（100057129 = -5074.36）",
          str(g.total) == "-5074.36", str(g.total))
    check("该凭证 4 行全部 signed_amount < 0（贷方）",
          all(x.signed_amount < 0 for x in g.lines))
    g2 = r.tax_groups["100058349"]
    check("借/贷混合凭证（100058349）净额 = +475.67",
          str(g2.total) == "475.67", str(g2.total))
    check("该凭证有借有贷（不是全正或全负）",
          any(x.signed_amount > 0 for x in g2.lines)
          and any(x.signed_amount < 0 for x in g2.lines))

    print("\nD. 税单号与 ZR 的映射")
    p0 = r.pairs[0]
    tickets = {t.ticket for t in p0.group.tickets}
    ztickets = {tax_engine.extract_ticket(z.text, strict_tips=True)
                for z in p0.zr_vouchers}
    check("首对的 9 张税单与 9 条 ZR 一一对应",
          len(tickets) == 9 and tickets == ztickets, str(tickets ^ ztickets))
    check("首对 9 条 ZR 金额合计 = 475.67", str(p0.zr_amount) == "475.67",
          str(p0.zr_amount))

    payload = {pick: text for pick, _side, _label, text in web_screen.pair_payload(r.pairs)}
    left_lines = [x for x in payload["left"].split("\n") if x]
    right_lines = [x for x in payload["right"].split("\n") if x]
    check("自动填单载荷：左 11 条 SA / 右 65 条 ZR",
          len(left_lines) == 11 and len(right_lines) == 65,
          f"{len(left_lines)} / {len(right_lines)}")
    check("自动填单载荷与复制按钮同源（左=各对 sa_lines，右=各对 zr_lines）",
          left_lines == [x for p in r.pairs for x in p.sa_lines()]
          and right_lines == [x for p in r.pairs for x in p.zr_lines()])

    print("\nE. 摘要 ≠ ZR 原文：真正的公共键是 18 位税单号")
    summaries = {x.summary for x in r.tax_lines if x.summary}
    ztexts = [z.text for z in r.zr if z.text]
    same = [z for z in ztexts if z in summaries]
    check("整批 ZR 文本与任何摘要原文精确相等 = 0 条（不是字符串比对）",
          len(same) == 0, f"{len(same)} 条相等")
    check("两侧提取出的税单号都是 18 位",
          all(len(x.ticket) == 18 for x in r.tax_lines if x.ticket)
          and all(len(tax_engine.extract_ticket(z.text, strict_tips=True)) == 18
                  for p in r.pairs for z in p.zr_vouchers))
    same_ticket = []
    for p in r.pairs:
        for t in p.group.tickets:
            for s in t.summaries:
                same_ticket.append(tax_engine.extract_ticket(
                    s, prefer_last=True) == t.ticket)
    check("每条摘要末尾的号 == 它所属税单的号", same_ticket and all(same_ticket),
          str(same_ticket.count(False)))
    check("ZR 严格模式只认「税单号为…」，不会把 13 位流水号/19 位账号当税单号",
          tax_engine.extract_ticket(
              "1000000194516_TIPS扣国地税，税单号为6202000000000000002_x_6202000000000000006",
              strict_tips=True) == "6202000000000000002"
          and tax_engine.extract_ticket(
              "1000000194516_转账_x_6202000000000000006", strict_tips=True) == "")

    print("\nF. 未匹配原因与确定性")
    check("4 条未匹配 SA 都是税金明细账没有对应凭证号",
          all("没有凭证号" in u.reason for u in r.unmatched_sa))
    check("未匹配 ZR 都写了原因", all(u.reason for u in r.unmatched_zr))
    r2 = tax_engine.analyze_tax(TAX_SOURCE, TRE_SOURCE)
    check("两次运行指纹一致", tax_engine.fingerprint(r) == tax_engine.fingerprint(r2),
          tax_engine.fingerprint(r))
    check("两次运行配对序列一致",
          [(p.sa.voucher_no, p.zr_rows) for p in r.pairs]
          == [(p.sa.voucher_no, p.zr_rows) for p in r2.pairs])

    print("\nG. 引擎不许碰界面")
    src = open(os.path.join(ROOT, "src", "tax_engine.py"), encoding="utf-8").read()
    check("tax_engine.py 没有 import PySide6", "PySide6" not in src)

    print("\n" + "=" * 60)
    if FAILURES:
        print(f"失败 {len(FAILURES)} 项：")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
