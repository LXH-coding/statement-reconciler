# -*- coding: utf-8 -*-
"""金额配平「主体名一致 + SA+↔ZR- 单条同额」规则回归（2026-12-28）。

用法：
    D:/python.exe tests/test_balance_subject.py

口径（用户 2026-12-28 拍板）：
> 单条保证金不止是「本金 + 利息」组合，还有「SA 正额 ↔ ZR 负额」单条同额、
> 主体名一致的单保证金 —— 纳入匹配范围（kind=保证金，进「配对结果」第一页）。
> 引擎层剔除版（SA 凭证号 / ZR 文本重复整对剔除）保持不变。
"""
import os
import sys
from decimal import Decimal as D

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.environ.setdefault("QZ_SETTINGS_DIR", os.path.join(ROOT, "tests", "_settings_test"))

from models import Voucher                    # noqa: E402
import engine as eng                          # noqa: E402
import balance_engine as ba                   # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    print(("  [OK] " if cond else "  [!!] ") + name
          + (f"  → {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(name)


def sa(row, no, amt, text):
    return Voucher(excel_row=row, kind="SA", voucher_no=no, vtype="SA",
                   date="2026-12-28", amount=D(amt), text=text)


def zr(row, no, amt, text):
    return Voucher(excel_row=row, kind="ZR", voucher_no=no, vtype="ZR",
                   date="2026-12-28", amount=D(amt), text=text)


def main():
    print("A. 主体名提取")
    s1 = "招标业务部收中通服建设有限公司招标保证金"
    s2 = "第七分公司收海南通信建设有限公司招标保证金"
    s3 = "收中国电信股份有限公司广东分公司款项"
    check("SA「招标业务部收…招标保证金」→ 公司名",
          ba.sa_subject(s1) == "中通服建设有限公司", ba.sa_subject(s1))
    check("SA「第七分公司收…招标保证金」→ 公司名",
          ba.sa_subject(s2) == "海南通信建设有限公司", ba.sa_subject(s2))
    check("SA「收…款项」→ 收款对象",
          ba.sa_subject(s3) == "中国电信股份有限公司广东分公司", ba.sa_subject(s3))
    z1 = "__保证金04-17-04A-2026_中通信息服务有限公司_6202000000000000007"
    z2 = "261200210TX010016851___中通服建设有限公司_6202000000000000004"
    check("ZR「__保证金…_公司_账号」→ 公司名",
          ba.zr_subject(z1) == "中通信息服务有限公司", ba.zr_subject(z1))
    check("ZR「流水___公司_账号」→ 公司名",
          ba.zr_subject(z2) == "中通服建设有限公司", ba.zr_subject(z2))
    check("无公司名的文本 → 空串", ba.zr_subject("__结息0元_xyz_123") == "")

    # -------------------------------------------------------------- 主体一致
    print("\nB. SA+ ↔ ZR- 单条同额 + 主体一致 → kind=保证金（进第一页）")
    r = ba.build_balance_result(
        [sa(2, "0101034751", "35000.00", "招标业务部收中通服建设有限公司招标保证金"),
         sa(3, "0101067222", "35000.00", "招标业务部收中通信息服务有限公司招标保证金")],
        [zr(4, "4810000375", "-35000.00",
            "__保证金04-17-04A-2026_中通信息服务有限公司_6202000000000000007"),
         zr(5, "4810000368", "-35000.00",
            "261200210TX010016851___中通服建设有限公司_6202000000000000004")])
    check("配出 2 对（不是 0 对）", len(r.pairs) == 2, str(len(r.pairs)))
    check("两对 kind 都是「保证金」→ 进第一页",
          all(p.kind == "保证金" for p in r.pairs),
          str([(p.kind, p.note) for p in r.pairs]))
    check("主体名逐一对应（中通服建设↔中通服建设、中通信息↔中通信息）",
          all(ba.sa_subject(p.sa.text) == ba.zr_subject(p.zr.text)
              for p in r.pairs),
          str([(ba.sa_subject(p.sa.text), ba.zr_subject(p.zr.text))
               for p in r.pairs]))
    check("每对 SA 正额、ZR 负额、金额相等",
          all(p.sa.amount > 0 and p.zr.amount < 0
              and abs(abs(p.sa.amount) - abs(p.zr.amount)) < eng.TOL
              for p in r.pairs))
    check("自检 mixed_receipt / bad_two_sa 仍为 0",
          r.stats["mixed_receipt"] == 0 and r.stats["bad_two_sa"] == 0,
          "%s / %s" % (r.stats["mixed_receipt"], r.stats["bad_two_sa"]))

    # -------------------------------------------------------------- 主体不一致
    print("\nC. 主体不一致 → 本层不配（不进第一页）")
    r2 = ba.build_balance_result(
        [sa(2, "A1", "35000.00", "招标业务部收中通服建设有限公司招标保证金")],
        [zr(3, "Z1", "-35000.00",
            "__保证金04-17-04A-2026_中通信息服务有限公司_6202000000000000007")])
    check("本层不配（主体名不同）",
          not any("单条保证金" in p.note for p in r2.pairs),
          str([(p.kind, p.note) for p in r2.pairs]))
    check("兜底层仍可按金额配出（kind=配平 → 第二页，原口径不变）",
          len(r2.pairs) == 1 and r2.pairs[0].kind == "配平",
          str([(p.kind, p.note) for p in r2.pairs]))

    # -------------------------------------------------------------- 剔除版仍生效
    print("\nD. 剔除版唯一性口径仍然生效")
    r3 = ba.build_balance_result(
        [sa(2, "A1", "35000.00", "招标业务部收中通服建设有限公司招标保证金"),
         sa(3, "A1", "35000.00", "招标业务部收中通服建设有限公司招标保证金")],
        [zr(4, "Z1", "-35000.00",
            "261200210TX010016851___中通服建设有限公司_6202000000000000004"),
         zr(5, "Z2", "-35000.00",
            "261200210TX010016851___中通服建设有限公司_6202000000000000004")])
    check("SA 重复编号 / ZR 重复文本 → 0 对", not r3.pairs, str(len(r3.pairs)))
    check("剔除统计 dup_sa_skipped=2 / dup_zr_skipped=2",
          r3.stats.get("dup_sa_skipped") == 2
          and r3.stats.get("dup_zr_skipped") == 2,
          "%s / %s" % (r3.stats.get("dup_sa_skipped"),
                       r3.stats.get("dup_zr_skipped")))

    # -------------------------------------------------------------- 优先级
    print("\nE. 新层优先于兜底层（主体一致的不被纯金额乱配抢走）")
    r4 = ba.build_balance_result(
        [sa(2, "A1", "1000.00", "招标业务部收甲公司招标保证金"),
         sa(3, "A2", "1000.00", "招标业务部收乙公司招标保证金")],
        [zr(4, "Z1", "-1000.00", "__保证金_乙公司_111"),
         zr(5, "Z2", "-1000.00", "__保证金_甲公司_222")])
    check("配出 2 对且全部主体一致",
          len(r4.pairs) == 2
          and all(ba.sa_subject(p.sa.text) == ba.zr_subject(p.zr.text)
                  for p in r4.pairs),
          str([(ba.sa_subject(p.sa.text), ba.zr_subject(p.zr.text))
               for p in r4.pairs]))
    check("都进「保证金」第一页",
          all(p.kind == "保证金" for p in r4.pairs),
          str([p.kind for p in r4.pairs]))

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
