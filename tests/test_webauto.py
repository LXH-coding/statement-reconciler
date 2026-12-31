# -*- coding: utf-8 -*-
"""webauto 的回归测试（**不依赖浏览器**：用假元素离线验证全部纯逻辑）。

真实页面的端到端验证在 scripts/webauto_step1.py（需要人看着确认），
这里守住的是「改了定位/找回逻辑不悄悄变坏」。

跑法：D:/python.exe tests/test_webauto.py
"""
import json
import os
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from webauto import targets                                       # noqa: E402
from webauto import screen as screen_mod                          # noqa: E402

FAILURES = []
_PASSED = 0


def group(name):
    print("\n" + name)


def check(desc, cond, detail=""):
    global _PASSED
    if cond:
        _PASSED += 1
        print(f"  [OK] {desc}" + (f"　（{detail}）" if detail else ""))
    else:
        FAILURES.append(f"{desc}　（{detail}）")
        print(f"  [!!] {desc}　（{detail}）")


# --------------------------------------------------------------------------- #
# 假元素：接口只要 targets 用到的那几个属性
class FakeEl:
    def __init__(self, rect, cls="el-input__inner", ct=50004, name="", aid=""):
        self.rect = tuple(rect)
        self.class_name = cls
        self.control_type = ct
        self.name = name
        self.automation_id = aid


class FakeWindow:
    """find_all(类型) 返回该类型的全部假元素（顺序随意，page_elements 会排序）。"""

    def __init__(self, elements):
        self._els = list(elements)

    def find_all(self, control_type, scope=4):
        return [e for e in self._els if e.control_type == control_type]


def make_page(offset=(0, 0), drop=()):
    """按真实页面（2026-09-28 实测坐标）造一套左右两栏的表单。

    `offset`：整页平移（模拟窗口被挪动 —— 真实窗口里子元素会跟着走）。
    `drop`：要剔除的元素矩形集合（模拟「元素没了」）。
    """
    dx, dy = offset
    wr = (dx, dy, 2500, 1400)
    spec = [
        # 标签（Text）
        (976, 428, 54, 16, "", 50020, "凭证编号"),
        (2085, 428, 53, 16, "", 50020, "凭证编号"),
        (791, 372, 49, 16, "", 50020, "金额(元)"),
        (1900, 372, 49, 16, "", 50020, "金额(元)"),
        (1029, 305, 67, 16, "", 50020, "清账凭证号"),
        # 输入框（Edit）
        (1042, 419, 133, 37, "el-input__inner", 50004, ""),   # 左·凭证编号
        (2151, 419, 133, 37, "el-input__inner", 50004, ""),   # 右·凭证编号
        (853, 363, 111, 37, "el-input__inner", 50004, ""),    # 左·金额(元)
        (1962, 363, 110, 37, "el-input__inner", 50004, ""),   # 右·金额(元)
        (1108, 296, 199, 37, "el-input__inner", 50004, "请输入"),  # 清账凭证号
        # 按钮（Button）
        (2027, 297, 62, 36, "", 50000, "查询"),
        (2099, 297, 62, 36, "", 50000, "重置"),
        (1559, 297, 62, 36, "", 50000, "清账"),
    ]
    els = []
    for (x, y, w, h, cls, ct, name) in spec:
        rect = (x + dx, y + dy, w, h)
        if rect[:2] in {(rx, ry) for rx, ry in drop}:
            continue
        els.append(FakeEl(rect, cls=cls, ct=ct, name=name))
    return FakeWindow(els), wr


CRED_RECT = (1042, 419, 133, 37)


def main():
    group("A. 自动对准：标签 → 右侧输入框（免点击的根基）")
    win_el, wr = make_page()
    el_cred, note_cred, err = targets.auto_locate(win_el, wr, "凭证编号", "left")
    check("「凭证编号」取最靠左的那个", el_cred is not None and el_cred.rect == (1042, 419, 133, 37),
          err or note_cred)
    el_amt, note_amt, err2 = targets.auto_locate(win_el, wr, "金额(元)", "right")
    check("「金额(元)」取最靠右的那个", el_amt is not None and el_amt.rect == (1962, 363, 110, 37),
          err2 or note_amt)
    check("全角括号也能匹配（金额（元））",
          targets.auto_locate(win_el, wr, "金额（元）", "right")[0] is el_amt)
    missing, _n, err3 = targets.auto_locate(win_el, wr, "不存在的标签", "left")
    check("页面上没有的标签 → 明确报错而不是瞎配", missing is None and "没找到" in err3, err3)

    group("\nB. 描述符：记 → 存 → 找回")
    tg = targets.Target.capture("凭证编号", el_cred, wr,
                                targets.find_ordinal(win_el, wr, el_cred), label="凭证编号")
    check("capture 记下了标签与序号", tg.label == "凭证编号" and tg.ordinal >= 0,
          f"label={tg.label} ordinal={tg.ordinal}")
    back, why = targets.resolve(None, win_el, tg, wr)
    check("原位置找回成功", back is not None, why)
    check("找回的是同一个元素", back is el_cred, why)

    group("\nC. 窗口挪动 / 缩放后仍能找回（记元素不记坐标的意义所在）")
    # 真实窗口挪动时**子元素会跟着走**，所以整页平移 + 窗口矩形平移一起模拟
    win2, wr2 = make_page(offset=(120, 60))
    back2, why2 = targets.resolve(None, win2, tg, wr2)
    check("窗口右移120/下移60 后找回", back2 is not None, why2)
    check("找回的就是平移后的那个元素",
          back2 is not None and back2.rect == (CRED_RECT[0] + 120, CRED_RECT[1] + 60,
                                               CRED_RECT[2], CRED_RECT[3]),
          str(back2.rect) if back2 else "")
    smaller = (wr[0], wr[1], wr[2] - 100, wr[3])
    back3, why3 = targets.resolve(None, win_el, tg, smaller)
    check("窗口变窄 100px 后找回", back3 is not None, why3)

    group("\nD. 找不回时必须**报错**，绝不硬点坐标")
    # D1：序号对不上、但那个元素还在老地方 → 按位置自愈（这是预期的好行为）
    partial = FakeWindow([e for e in win_el.find_all(50004)
                          if e.rect[:2] in {(1042, 419)}])
    heal, why1 = targets.resolve(None, partial, tg, wr)
    check("序号越界但元素还在原位 → 按位置自愈",
          heal is not None and "按位置" in why1, why1)
    # D2：元素真的没了 → 报错并指引重新对准
    gone = FakeWindow([e for e in win_el.find_all(50004) if e.rect[:2] != (1042, 419)])
    none1, why4 = targets.resolve(None, gone, tg, wr)
    check("元素没了 → 报错", none1 is None, why4)
    check("报错里带「重新对准」的指引", "重新对准" in why4, why4)
    shifted = targets.Target("凭证编号", label="凭证编号", control_type=50004,
                             class_name="el-input__inner", automation_id="", name="",
                             ordinal=0, rect=[10, 10, 133, 37],
                             window_rect=[0, 0, 2500, 1400], recorded_at="t")
    none2, why5 = targets.resolve(None, win_el, shifted, wr)
    check("位置完全对不上 → 报错（可能页面改版）", none2 is None and "位置" in why5, why5)

    group("\nE. 存盘 / 读回")
    tmpdir = tempfile.mkdtemp()
    orig_path = targets.path
    try:
        targets.path = lambda: os.path.join(tmpdir, "webauto_targets.json")
        saved = targets.save_all({"凭证编号": tg, "金额(元)": tg}, "测试窗口")
        loaded = targets.load_all()
        check("两个角色都读回来了", set(loaded) == {"凭证编号", "金额(元)"},
              str(sorted(loaded)))
        check("字段逐一相等（rect/ordinal/label）",
              loaded["凭证编号"].rect == tg.rect
              and loaded["凭证编号"].ordinal == tg.ordinal
              and loaded["凭证编号"].label == tg.label)
        check("存的是合法 JSON",
              isinstance(json.load(open(saved, encoding="utf-8")), dict))
    finally:
        targets.path = orig_path

    group("\nF. 手点兜底的命中判定（element_at_point）")
    pt = (1042 + 66, 419 + 18)                       # 左·凭证编号 的中心
    hit_r, hit_e = targets.element_at_point(win_el, 50004, pt, wr)
    check("点在框中心 → 命中那个框", hit_e is el_cred, str(hit_r))
    outside_r, outside_e = targets.element_at_point(win_el, 50004, (10, 10), wr)
    check("点在页面外 → 明确返回没有", outside_e is None)

    group("\nG. 要填的文本：一条一行（批量弹窗按行拆分）、与界面复制按钮同源")
    check("AUTO_SPEC 的角色与字段一致",
          set(screen_mod.AUTO_SPEC) == set(screen_mod.FIELDS),
          str(screen_mod.AUTO_SPEC))
    check("分隔符是换行（批量弹窗按行拆分）", screen_mod.SEPARATOR == "\n",
          repr(screen_mod.SEPARATOR))
    check("查询按钮名", screen_mod.QUERY_BUTTON == "查询")

    src = os.path.join(os.path.dirname(ROOT), "清账管理全部导出.xlsx")
    if os.path.isfile(src):
        sys.path.insert(0, os.path.join(ROOT, "src"))
        import engine
        r = engine.analyze(src)
        s = r.screens[0]
        payload = screen_mod.payload_of(s)
        sa_lines = [x for x in s.sa_copy_text().splitlines() if x]
        zr_lines = [x for x in s.zr_text_copy_text().splitlines() if x]
        check("凭证编号 = SA 各条一行一条", payload["凭证编号"] == "\n".join(sa_lines),
              payload["凭证编号"][:40])
        check("文本 = ZR 各条一行一条（2026-10-14 起右侧由「金额」改成「文本」）",
              payload["文本"] == "\n".join(zr_lines), payload["文本"][:60])
        check("  已不再往网页填「金额(元)」（那个框本程序不用了）",
              "金额(元)" not in payload)
        check("与界面「复制 SA 凭证号」的内容同源（只差分隔符）",
              set(payload["凭证编号"].split("\n")) == set(sa_lines))
    else:
        print("  （跳过：未找到源表）")

    # G2. 公诚模式的一屏清账管线（2026-10-14 用户要求：右侧改文本 + 补上全选/清账）
    group("\nG2. 公诚一屏「填单 → 查询 → 全选 → 对账 → 清账」")
    # 本文件里 session 的 import 在更后面（H 节），这里先自己导一次
    from webauto import session as session_mod              # noqa: E402
    check("会话层有 fill_screen_clear（公诚走这套）",
          callable(getattr(session_mod, "fill_screen_clear", None)))
    check("有 screen_clear_totals（确认框与闸门共用同一组数）",
          callable(getattr(session_mod, "screen_clear_totals", None)))
    if os.path.isfile(src):
        import engine
        r = engine.analyze(src)
        s0 = r.screens[0]
        got = {}

        def fake_fill(rows, **kw):
            got.update(kw)
            got["rows"] = rows
            return session_mod.FillResult(True, [])

        orig_fill = session_mod.fill_receipt_batch
        session_mod.fill_receipt_batch = fake_fill
        try:
            session_mod.fill_screen_clear(s0)
        finally:
            session_mod.fill_receipt_batch = orig_fill
        # payload 的元组是 (pick, side, **label**, text)，字段名在第三个
        pl = dict((label, text) for _pick, _side, label, text in got["payload"])
        check("左侧「凭证编号」= 本屏 SA 凭证号",
              pl["凭证编号"] == s0.sa_copy_text(), pl["凭证编号"][:40])
        check("右侧「文本」= 本屏 ZR 文本（不再是金额）",
              pl["文本"] == s0.zr_text_copy_text(), pl["文本"][:50])
        check("  右侧确实没混进金额那些值",
              pl["文本"] != s0.zr_copy_text() or s0.zr_text_copy_text() == s0.zr_copy_text())
        check("金额对账期望 = 本屏两侧合计",
              got["expect"] == session_mod.screen_clear_totals(s0), str(got["expect"]))
        # 金额闸门要求「企业账 == 本屏 SA 合计、银行账 == 本屏 ZR 合计」——
        # 两侧合计必须**屏屏相等**，否则会误拦。以用户 2026-10-14 给的 (7) 那份实测。
        pool7 = os.path.join(os.path.dirname(ROOT), "清账管理全部导出 (7).xlsx")
        if os.path.isfile(pool7):
            r7 = engine.analyze(pool7)
            bad = [sc.order for sc in r7.screens
                   if session_mod.screen_clear_totals(sc)[0]
                   != session_mod.screen_clear_totals(sc)[1]]
            check("两侧合计屏屏相等（%d 屏，否则金额闸门会误拦）" % len(r7.screens),
                  not bad, str(bad[:5]))
        else:
            print("  （跳过两侧合计校验：未找到 (7) 那份导出）")
        check("默认 click_clear=True（流程含清账）", got.get("click_clear") is True,
              str(got.get("click_clear")))
        check("适配行数 = 本屏 SA 明细条数（左侧要一条一条粘凭证号）",
              len(got["rows"]) == len(s0.sa_rows_with_ordinal()),
              "%d vs %d" % (len(got["rows"]), len(s0.sa_rows_with_ordinal())))
    else:
        print("  （跳过：未找到源表）")

    group("\nH. 两个变体的按钮显隐（老程序不能多出测试期按钮）")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    import version
    app = QApplication.instance() or QApplication(sys.argv[:1])
    import theme
    theme.apply(app)
    import gui as gui_mod

    version.AUTO_VARIANT = False
    w_old = gui_mod.MainWindow(with_desktop=False)
    check("老程序：没有「自动填写查询」按钮", not hasattr(w_old.wizard, "btn_auto_fill"))
    check("老程序：没有「对准网页」按钮", not hasattr(w_old, "btn_calibrate"))
    w_old.close()

    version.AUTO_VARIANT = True
    w_new = gui_mod.MainWindow(with_desktop=False)
    check("自动填单版：有「自动填写查询」按钮", hasattr(w_new.wizard, "btn_auto_fill"))
    check("自动填单版：有「对准网页」按钮", hasattr(w_new, "btn_calibrate"))
    check("自动填单版：按钮初始禁用（还没读文件）", not w_new.wizard.btn_auto_fill.isEnabled())
    check("自动填单版：窗口标题带「自动填单」", "自动填单" in w_new.windowTitle(),
          w_new.windowTitle())
    w_new.close()
    version.AUTO_VARIANT = False

    # ------------------------------------------------------------------ #
    group("\nI. 结果表「按对勾选」+ 表尾金额闸门（2026-10-12 误清账的回归）")
    from decimal import Decimal                              # noqa: E402
    from webauto import grid as grid_mod                     # noqa: E402
    from webauto import session as session_mod               # noqa: E402

    # I1 表尾「计算结果」的解析 —— 实测标签与数字可能粘在同一个元素里，也可能分开
    f_glued = grid_mod.parse_footer(
        ["计算结果：", "未分配的2100639.16", "已分配的2100639.16",
         "企业账2100639.16", "银行账0"])
    check("表尾四个数都读出来（标签与数字粘连也能读）",
          f_glued.get("enterprise") == Decimal("2100639.16")
          and f_glued.get("bank") == Decimal("0")
          and f_glued.get("unallocated") == f_glued.get("allocated") == Decimal("2100639.16"),
          str(f_glued))
    f_split = grid_mod.parse_footer(
        ["计算结果:", "未分配的", "2,100,639.16", "已分配的", "2,100,639.16",
         "企业账", "2,100,639.16", "银行账", "0"])
    check("标签与数字是两个元素时也能读", f_split.get("enterprise") == Decimal("2100639.16"),
          str(f_split))

    # I1b **真实页面形态**（2026-10-13 探针实测坐标）：标签与数字是各自独立的元素，
    #     而且枚举顺序里四个数字排在五个标签**之前**（数字那行 y=1369、标签 y=1373）。
    #     所以"拼成一串再正则抠"是读不出来的（拼出来是 0.000.0000计算结果:未分配的…），
    #     必须按位置配对：标签右边、同一视觉行、最近的那个数。
    def _ft(ent, bank, un="0.00", al=None):
        al = ent if al is None else al
        return [((479, 1369, 35, 18), un), ((610, 1369, 35, 18), al),
                ((728, 1369, 10, 18), ent), ((821, 1369, 11, 18), bank),
                ((325, 1371, 58, 18), "计算结果:"), ((426, 1373, 54, 18), "未分配的"),
                ((557, 1373, 54, 18), "已分配的"), ((688, 1373, 41, 18), "企业账"),
                ((781, 1373, 41, 18), "银行账")]

    f_pos = grid_mod.parse_footer(_ft("0.00", "0"))
    check("真实形态（标签/数字各自独立）能按位置配对读全四个数",
          all(k in f_pos for k in grid_mod.FOOTER_KEYS), str(f_pos))
    f_case = grid_mod.parse_footer(_ft("2,100,639.16", "0"))
    check("  带千分位的金额也读对", f_case.get("enterprise") == Decimal("2100639.16"),
          str(f_case))
    ok_case, _l = grid_mod.verify_amounts(f_case, Decimal("7835097.36"), Decimal("7835097.36"))
    check("  这一组数过闸门 → 不通过（2,100,639.16 ≠ 本批 7,835,097.36）", not ok_case)
    f_swap = grid_mod.parse_footer(
        [((479, 1369, 35, 18), "1.00"), ((610, 1369, 35, 18), "1.00"),
         ((728, 1369, 10, 18), "1.00"), ((821, 1369, 11, 18), "1.00"),
         ((426, 1373, 54, 18), "未分配的"), ((557, 1373, 54, 18), "已分配的"),
         ((688, 1373, 41, 18), "企业账"), ((781, 1373, 41, 18), "银行账")])
    check("  没有「计算结果:」那一段也不影响", f_swap.get("bank") == Decimal("1.00"),
          str(f_swap))

    # I2 ***事故现场回归***：当时勾中的是第 11、13~21 对（合计 2,100,639.16），
    #    而本批（第 1-10 对）的 SA 合计是 7,835,097.36 —— 闸门必须当场拦下
    sa_batch1 = Decimal("7835097.36")
    ok_bad, lines_bad = grid_mod.verify_amounts(f_glued, sa_batch1, sa_batch1)
    check("⚠️ 回归：勾错批（2,100,639.16 ≠ 7,835,097.36）→ 闸门不通过", not ok_bad)
    check("  闸门说明里同时给出「实际」与「应为」",
          any("7,835,097.36" in x for x in lines_bad)
          and any("2,100,639.16" in x for x in lines_bad),
          " / ".join(lines_bad))
    ok_good, _l = grid_mod.verify_amounts(
        dict(f_glued, bank=Decimal("2100639.16")),
        Decimal("2100639.16"), Decimal("2100639.16"))
    check("企业账/银行账都对上 → 通过", ok_good)
    ok_bank_bad, lines_bank = grid_mod.verify_amounts(
        f_glued, Decimal("2100639.16"), Decimal("2100639.16"))
    check("银行账为 0（右侧一行没勾到）→ 不通过（不许单边清账）",
          not ok_bank_bad and any("银行账" in x and "✗" in x for x in lines_bank),
          " / ".join(lines_bank))

    # I2b ***2026-10-13 实盘回归***：两边都查对、全选也正确，但表尾「银行账」是**负数**
    #     （实测那次：企业账 2,114,376.50 / 银行账 -2,114,376.50）—— 必须判通过。
    #     踩过的坑：拿 abs(ZR合计)=+2,114,376.50 去比带负号的银行账，
    #     被判成"差 -4,228,753.00"，明明全对的批次被当场中止、没点清账。
    #     页面上这两列是借贷两方，符号天然相反，比对必须取绝对值。
    f_real = dict(f_glued, enterprise=Decimal("2114376.50"), bank=Decimal("-2114376.50"))
    ok_real, lines_real = grid_mod.verify_amounts(f_real, Decimal("2114376.50"),
                                                 Decimal("-2114376.50"))
    check("⚠️ 实盘回归：表尾「银行账」带负号 → 必须判通过", ok_real,
          " / ".join(lines_real))
    check("  日志里点明「按绝对值比对」", any("按绝对值比对" in x for x in lines_real),
          " / ".join(lines_real))
    ok_rev, _l = grid_mod.verify_amounts(
        dict(f_glued, enterprise=Decimal("-2114376.50"), bank=Decimal("2114376.50")),
        Decimal("2114376.50"), Decimal("-2114376.50"))
    check("  两侧符号互换也判通过", ok_rev)
    ok_diff, lines_diff = grid_mod.verify_amounts(
        dict(f_glued, enterprise=Decimal("2114376.50"), bank=Decimal("-9.99")),
        Decimal("2114376.50"), Decimal("-2114376.50"))
    check("  金额真差（银行账 -9.99）仍然拦下", not ok_diff,
          " / ".join(lines_diff))
    # I2c 2026-10-13 用户口径：表尾两组数要「正负匹配、对应本批、配平」
    check("  日志里有一行讲「正负匹配」（用户口径的可见证据）",
          any("正负" in x for x in lines_real), " / ".join(lines_real))
    f_face_bad = dict(f_glued, enterprise=Decimal("100.00"), bank=Decimal("-200.00"))
    ok_face, lines_face = grid_mod.verify_amounts(f_face_bad, Decimal("100.00"),
                                                  Decimal("-200.00"))
    check("  两边各自对上本批但互不配平（100 vs -200）→ 不通过",
          not ok_face and any("正负" in x and "✗" in x for x in lines_face),
          " / ".join(lines_face))
    ok_missing, lines_missing = grid_mod.verify_amounts({}, Decimal("1"), Decimal("1"))
    check("表尾读数不全 → 不通过（读不到就不许点清账）",
          not ok_missing, " / ".join(lines_missing))
    ok_unbal, _l = grid_mod.verify_amounts(
        {"unallocated": Decimal("10"), "allocated": Decimal("9"),
         "enterprise": Decimal("2100639.16"), "bank": Decimal("2100639.16")},
        Decimal("2100639.16"), Decimal("2100639.16"))
    check("未分配 ≠ 已分配 → 不通过", not ok_unbal)

    # I3 金额解析：绝不能把凭证编号/日期当金额
    check("凭证编号 0100048307 不算金额", grid_mod.to_money("0100048307") is None)
    check("日期 2026-10-09 不算金额", grid_mod.to_money("2026-10-09") is None)
    check("带千分位 / 带负号都能解析",
          grid_mod.to_money("953,788.04") == Decimal("953788.04")
          and grid_mod.to_money("-17,587.15") == Decimal("-17587.15"))

    # I4 行键必须带金额：同一凭证号有多行（实测 SA 0100048467 有 -263.50 / -172.00）
    HEAD_L = (336, 556, 60, 24)

    def _row(y, voucher, amount, status="待清账"):
        return grid_mod.group_rows([
            grid_mod.Cell((HEAD_L[0] - 28, y, 14, 24)),
            grid_mod.Cell((HEAD_L[0], y, 60, 24), status),
            grid_mod.Cell((400, y, 110, 24), voucher),
            grid_mod.Cell((520, y, 120, 24), amount)])[0]

    rows = [_row(600, "0100048467", "-263.50"),
            _row(630, "0100048467", "-172.00"),
            _row(660, "0100048474", "377,253.30")]
    matched, missing = grid_mod.match_rows(
        rows, [("0100048467", Decimal("-172.00")), ("0100048474", Decimal("377253.30"))])
    check("同一凭证号的两行靠金额区分（只认对的那一行）",
          [(ki, ri) for ki, ri, _how in matched] == [(0, 1), (1, 2)] and not missing,
          "%s / missing=%s" % (matched, missing))
    matched2, missing2 = grid_mod.match_rows(rows, [("0100048307", Decimal("1.00"))])
    check("找不到的行必须报 missing（不许猜一个）",
          not matched2 and missing2 == [0], str(missing2))
    matched3, missing3 = grid_mod.match_rows(rows, [("0100048474", None)])
    check("金额读不出来且凭证号唯一 → 退到「仅凭证号」",
          matched3 and matched3[0][2] == "仅凭证号" and matched3[0][1] == 2,
          str(matched3))
    matched4, missing4 = grid_mod.match_rows(rows, [("0100048467", None)])
    check("凭证号不唯一时宁可判「找不到」（绝不瞎勾）",
          not matched4 and missing4 == [0], str(missing4))
    rows_txt = [grid_mod.group_rows([
        grid_mod.Cell((392, 600, 300, 24), "收广州市大全机电设备有限公司款项"),
        grid_mod.Cell((520, 600, 120, 24), "377,253.30")])[0]]
    matched5, missing5 = grid_mod.match_rows(
        rows_txt, [(None, None, "收广州市大全机电设备有限公司款项")])
    check("凭证号与金额都读不出来时，靠文本样本兜底（唯一才认）",
          len(matched5) == 1 and matched5[0][2] == "仅文本" and not missing5,
          "%s / missing=%s" % (matched5, missing5))
    matched6, missing6 = grid_mod.match_rows(
        rows_txt, [(None, None, "收中国电信股份有限公司广东分公司款项")])
    check("文本样本也对不上 → 报找不到", not matched6 and missing6 == [0], str(missing6))

    # I5 左右表分界：不能拿两张表的 x 中点（左表列多，中点会切在左表内部）
    HEAD_R = (1446, 556, 60, 24)
    cells2 = [grid_mod.Cell((308, 580, 14, 24)),
              grid_mod.Cell((336, 580, 60, 24), "状态"),
              grid_mod.Cell((1300, 580, 90, 24), "0100048474"),
              grid_mod.Cell((1418, 580, 14, 24)),
              grid_mod.Cell((1446, 580, 60, 24), "状态"),
              grid_mod.Cell((1500, 580, 200, 24), "4810000383")]
    parts = grid_mod.split_tables(cells2, [HEAD_L, HEAD_R])
    check("左表最右列不会被划给右表",
          any(c.name == "0100048474" for c in parts["left"]),
          str([c.name for c in parts["left"]]))
    check("右表整列都在右堆",
          any(c.name == "4810000383" for c in parts["right"]))
    parts1 = grid_mod.split_tables(cells2, [HEAD_L])
    check("只找到一个表头时不切分（否则会把整张表切没）",
          len(parts1["left"]) == len(cells2) and not parts1["right"])

    # I6 改用表头「全选」（2026-10-13 用户要求）后的动作：
    #    ⚠️ 2026-10-13 用户定了判据 ——「只要点查询+全选后，网页底部的数字能正负匹配、
    #    对应本批、配平就可以」，所以「结果集只读校验」从**阻断**降级为**诊断**。
    check("会话层有「结果集只读诊断」/「表头全选」/「读共 N 条」三个动作",
          callable(session_mod._inspect_results) and callable(session_mod._select_all_rows)
          and callable(session_mod._page_totals))
    check("  诊断不再阻断（旧名 _precheck_rows 已撤，避免名不副实）",
          not hasattr(session_mod, "_precheck_rows"))
    check("逐行勾选那套已撤掉（不再有 _select_batch_rows / grid.check_cell）",
          not hasattr(session_mod, "_select_batch_rows")
          and not hasattr(grid_mod, "check_cell"))
    m_total = grid_mod.TOTAL_RE.match(grid_mod.norm(" 共 60 条 "))
    check("「共 N 条」解析：去空格后能读出条数",
          m_total is not None and m_total.group(1) == "60",
          str(m_total and m_total.groups()))
    check("  带千分位也读得出", grid_mod.TOTAL_RE.match("共1,234条").group(1) == "1,234")
    check("  不像「共 N 条」的文字不会被误读",
          not grid_mod.TOTAL_RE.match("共 60 笔")
          and not grid_mod.TOTAL_RE.match("合计 60 条")
          and not grid_mod.TOTAL_RE.match("10条/页"))
    m_mid = grid_mod.TOTAL_RE.search("共 36 条10条/页")
    check("  夹在别的文字里也读得出（session 用 search，Element UI 会并进同一个元素）",
          m_mid is not None and m_mid.group(1) == "36", str(m_mid and m_mid.groups()))

    # I7 分页条/标签行（没有金额格）不算数据行
    junk = grid_mod.group_rows([grid_mod.Cell((900, 700, 60, 20), "共 34 条")])
    real = grid_mod.group_rows([grid_mod.Cell((392, 700, 120, 24), "953,788.04")])
    check("没有金额格的行（分页条）不算数据行",
          grid_mod.data_rows(junk) == [] and len(grid_mod.data_rows(real)) == 1)

    # I8 送网的两串文本：左「凭证编号」= SA 凭证号、右「文本」= ZR 文本
    check("收款模式两侧字段不同：左凭证编号、右文本",
          tuple((p, lab) for p, _s, lab in screen_mod.RECEIPT_SPEC)
          == (("left", screen_mod.FIELD_CREDENTIAL), ("right", screen_mod.FIELD_TEXT)),
          str(screen_mod.RECEIPT_SPEC))
    src_receipt = os.path.join(os.path.dirname(ROOT), "清账管理全部导出收款.xlsx")
    if os.path.isfile(src_receipt):
        import receipt_engine                                # noqa: E402
        rr = receipt_engine.analyze_receipt(src_receipt)
        pl = dict((p, t) for p, _s, _l, t in screen_mod.pair_payload(rr.pairs[:5]))
        check("左侧填的是 5 个 SA 凭证号（一条一行）",
              pl["left"].split("\n") == [p.sa.voucher_no for p in rr.pairs[:5]],
              pl["left"].replace("\n", " / "))
        check("右侧填的是 5 条 ZR 文本（与右栏「文本」列同源）",
              pl["right"].split("\n") == [p.zr_text for p in rr.pairs[:5]])
        check("两侧条数都与本批一致（不多不少）",
              len(pl["left"].split("\n")) == 5 and len(pl["right"].split("\n")) == 5)
    else:
        print("  （跳过：未找到收款源表）")

    # I9 不可逆动作的硬约束：不校验就不许点清账
    try:
        session_mod.fill_receipt_batch([], click_clear=True, verify=False)
        raised = False
    except ValueError:
        raised = True
    check("click_clear=True 且 verify=False → 直接拒绝（不许裸奔点清账）", raised)

    # I10 试跑档 + I11 批间闸门（把手动档的「等用户点下一批」逻辑离线跑一遍）
    calls = []
    orig_fill = session_mod.fill_receipt_batch
    session_mod.fill_receipt_batch = lambda *a, **k: session_mod.FillResult(True, [])

    class _P:
        def __init__(self, index):
            self.index = index

    try:
        session_mod.run_receipt_batches([[_P(7)]], click_clear=False,
                                        on_batch=lambda *a: calls.append(a))
        check("试跑（click_clear=False）回调里的已清账序号必须为空",
              bool(calls) and calls[-1][3] == [], str(calls))

        # 手动档：每批做完调一次 gate；返回 False 就停在那儿
        gates, logs = [], []
        res3 = session_mod.run_receipt_batches(
            [[_P(11)], [_P(12)], [_P(13)]], click_clear=False,
            on_batch=lambda *a: logs.append(a),
            gate=lambda prev, total: (gates.append((prev, total)) or True))
        check("手动档：3 批 → 跑满 3 批，gate 调 2 次（第一批开工前不调）",
              len(res3) == 3 and gates == [(1, 3), (2, 3)], "%s / %s" % (len(res3), gates))
        check("  每批的完成回调都发了", len(logs) == 3, str(len(logs)))

        gates2, logs2 = [], []
        res4 = session_mod.run_receipt_batches(
            [[_P(11)], [_P(12)], [_P(13)]], click_clear=False,
            on_batch=lambda *a: logs2.append(a),
            gate=lambda prev, total: (gates2.append(prev) or False))
        check("手动档：用户在批间选择不继续 → 只跑第一批就停",
              len(res4) == 1 and gates2 == [1], "%s / %s" % (len(res4), gates2))
        check("  停下时给出提示行",
              bool(logs2) and any("已停下" in line for line in logs2[-1][4]),
              str(logs2[-1][4] if logs2 else None))

        res5 = session_mod.run_receipt_batches([[_P(11)], [_P(12)]], click_clear=False)
        check("全程自动档（不传 gate）→ 自己跑完", len(res5) == 2, str(len(res5)))
    finally:
        session_mod.fill_receipt_batch = orig_fill

    # ------------------------------------------------------------------ #
    group("\nJ. 弹窗被撑高时的处理：把「确认」滑出来再点（用户 2026-10-13 指出）")
    from webauto import wininput as wininput_mod             # noqa: E402

    check("滚轮常量与函数都在（滑动是唯一能把被撑高的弹窗按钮找出来的办法）",
          wininput_mod.MOUSEEVENTF_WHEEL == 0x0800 and wininput_mod.WHEEL_DELTA == 120
          and callable(wininput_mod.wheel),
          str(wininput_mod.MOUSEEVENTF_WHEEL))
    check("会话层有「滑出来再点」与「滑回原位」两个动作",
          callable(session_mod._find_confirm) and callable(session_mod._scroll_back))

    wr_test = (-8, -8, 2576, 1416)
    check("in_view：窗口中间的元素算可见",
          grid_mod.in_view((1160, 900, 90, 32), wr_test))
    check("in_view：被挤到窗口下面的元素算不可见（按它的坐标点等于点在窗口外）",
          not grid_mod.in_view((1160, 1430, 90, 32), wr_test))
    check("in_view：挤出上沿 / 左右两侧也判不可见",
          not grid_mod.in_view((1160, 0, 90, 32), wr_test)
          and not grid_mod.in_view((-400, 900, 90, 32), wr_test))
    check("in_view：空值不炸", not grid_mod.in_view(None, wr_test)
          and not grid_mod.in_view((1, 2, 3, 4), None))

    # 2026-12-30 优化：490 行弹窗下找「确认」用按名原生快查 + 键盘 End 到底、Home 回顶部
    check("wininput 有 VK_END / VK_HOME 与 press_combo",
          getattr(wininput_mod, "VK_END", None) == 0x23
          and getattr(wininput_mod, "VK_HOME", None) == 0x24
          and callable(wininput_mod.press_combo))
    from webauto import uia as uia_mod                  # noqa: E402
    check("uia 按名原生过滤方法就绪（CreateAndCondition 下标 25）",
          uia_mod.IDX_CREATE_AND_COND == 25
          and callable(uia_mod.Element.find_buttons_by_name))

    # 验证 _find_confirm 在「确认」不在可视区时按 End（而非鼠标拖动），随后 _scroll_to_top 用 Home
    orig_named = session_mod._visible_buttons_named
    orig_press = wininput_mod.press
    orig_focus = session_mod._focus_dialog_safe_spot
    keys = []

    class _Btn:
        rect = (1000, 3000, 80, 32)       # 在窗口底部可视区（wr_test 高 1416）之外
        is_offscreen = False

    class _VisibleBtn:
        rect = (1000, 1200, 80, 32)
        is_offscreen = False

    seq = iter([[], [_VisibleBtn()]])

    def fake_named(win_el, name):
        return next(seq, [_VisibleBtn()])

    session_mod._visible_buttons_named = fake_named
    session_mod._focus_dialog_safe_spot = lambda *a, **k: True
    wininput_mod.press = lambda vk, settle=0.12: keys.append(vk)
    try:
        btn, moved = session_mod._find_confirm(None, wr_test, 12345, [], "测试")
        check("_find_confirm 找不到可视确认时按 VK_END 键跳到底部",
              btn is not None and moved and keys == [wininput_mod.VK_END],
              str(keys))
        keys.clear()
        orig_press_combo = wininput_mod.press_combo
        orig_ensure = session_mod._ensure_fg
        orig_click = wininput_mod.click_at
        combos = []
        wininput_mod.press_combo = lambda mod, vk, settle=0.15: combos.append((mod, vk))
        session_mod._ensure_fg = lambda *a, **k: True
        wininput_mod.click_at = lambda *a, **k: (True, "ok")
        try:
            session_mod._scroll_to_top(None, 12345, wr_test, [], "测试")
            check("回顶部使用 VK_HOME 键与 Ctrl+Home",
                  keys == [wininput_mod.VK_HOME]
                  and combos == [("ctrl", wininput_mod.VK_HOME)],
                  "%s %s" % (keys, combos))
        finally:
            wininput_mod.press_combo = orig_press_combo
            session_mod._ensure_fg = orig_ensure
            wininput_mod.click_at = orig_click
    finally:
        session_mod._visible_buttons_named = orig_named
        wininput_mod.press = orig_press
        session_mod._focus_dialog_safe_spot = orig_focus

    print("\n" + "=" * 60)
    if FAILURES:
        print(f"失败 {len(FAILURES)} 项：")
        for f in FAILURES:
            print("  -", f)
        return 1
    print(f"全部通过（{_PASSED} 项断言）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
