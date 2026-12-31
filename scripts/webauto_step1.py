# -*- coding: utf-8 -*-
"""第 1 步：把「填两个框 + 点查询」这条链路跑通一次，由你亲眼验收。

**独立脚本，绝不碰匹配程序**。真正干活的是 `src/webauto/session.py`
（GUI 以后也用它），本脚本只是命令行外壳。

填值走**批量录入弹窗**（与手工操作完全一致）：
    点「重置」清旧条件 → 剪贴板放多行内容 → 点 ▼ 开弹窗 →
    点「批量粘贴」按行生成 → 点「确认」→ 点「查询」。

⚠️ 为什么不直接往框里塞：单行查询框**不吃多值**（`a;b` 只留一条），
Vue 组件也不认 UIA 的 `SetValue`（值会被重渲染冲掉）—— 只有批量弹窗
+ 真实鼠标点击才可靠。全程需要浏览器在最前，那几秒别动鼠标键盘。

用法：
    D:/python.exe scripts/webauto_step1.py --fill-only   # 只填，不点查询
    D:/python.exe scripts/webauto_step1.py --screen 5    # 换一屏试
    D:/python.exe scripts/webauto_step1.py --recalibrate # 重新对准
    D:/python.exe scripts/webauto_step1.py --no-ask      # 不问 y/n

⚠️ 结束时会截图存到 results/，既是证据也是给你看的。
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from webauto import session, uia                                           # noqa: E402
from webauto.screen import preview                                          # noqa: E402

DEFAULT_SOURCE = os.path.join(os.path.dirname(ROOT), "清账管理全部导出.xlsx")
SHOT_DIR = os.path.join(ROOT, "results")


def say(*args):
    print(*args, flush=True)


def main():
    ap = argparse.ArgumentParser(description="第 1 步：试填并点查询（独立脚本）")
    ap.add_argument("--screen", type=int, default=1, help="用第几屏的数据（从 1 开始）")
    ap.add_argument("--source", default="", help="源表路径")
    ap.add_argument("--recalibrate", action="store_true", help="重新对准")
    ap.add_argument("--manual", action="store_true", help="对准改用手工点选")
    ap.add_argument("--fill-only", action="store_true", help="只填值，不点查询")
    ap.add_argument("--no-ask", action="store_true", help="不问 y/n")
    ap.add_argument("--no-shot", action="store_true", help="不截图")
    args = ap.parse_args()

    say("DPI 感知：%s" % uia.make_dpi_aware())

    api, hwnd, win_el, notes = session.find_page()
    if not hwnd:
        for line in notes:
            say(line)
        say("✗ 没找到清账页面。请先在浏览器里切到清账页签"
            "（网址结尾 clearing-bills-international），重跑。")
        return 2
    say("✅ 锁定窗口：%s" % uia.window_title(hwnd))
    say("   窗口矩形：%s" % (uia.window_rect(hwnd),))

    tg, csteps = session.ensure_targets(api, win_el, hwnd, force=args.recalibrate)
    for s in csteps:
        say("%s %s" % ("✅" if s.ok else "✗", s.text))
    if any(not s.ok for s in csteps) and args.manual:
        say("")
        say("改用手工对准（请在网页上点那两个框）…")
        tg = session.manual_calibrate(api, win_el, hwnd, tg)

    source = args.source or DEFAULT_SOURCE
    if not os.path.isfile(source):
        say("✗ 找不到源表：%s（可用 --source 指定）" % source)
        return 2

    say("")
    say("读源表并取第 %d 屏…" % args.screen)
    import engine
    result = engine.analyze(source)
    if not (1 <= args.screen <= len(result.screens)):
        say("✗ 屏号越界：共 %d 屏" % len(result.screens))
        return 2
    screen = result.screens[args.screen - 1]
    say("第 %d 屏：%s（%d 对）" % (screen.order, screen.label, screen.pair_count))
    say(preview(session.screen_mod.payload_of(screen)))

    say("")
    say("=" * 68)
    say("开始填单（批量弹窗流程：会短暂把浏览器带到最前，那几秒别动鼠标键盘）")
    say("=" * 68)
    res = session.fill_screen(screen,
                              do_query=not args.fill_only,
                              shot_dir=None if args.no_shot else SHOT_DIR,
                              shot_tag="已填")
    for line in res.lines():
        say(line)

    say("")
    if not res.ok:
        say("⚠️ 有步骤没走通，上面每行都有原因。")
    say("请看一眼网页，确认两件事：")
    say("  ① 左边「凭证编号」和右边「文本」里，是不是填进了上面那两段内容？")
    say("  ② 「查询」是不是真的被触发了（结果区有没有刷新）？")
    if args.no_ask:
        return 0
    try:
        ans = input("填对了吗？(y=对，其他=有问题) > ").strip().lower()
    except EOFError:
        ans = ""
    if ans == "y":
        say("\n✅ 第 1 步通过。可以进入接界面 + 打包。")
        return 0
    say("\n❌ 没通过。请把上面的输出整段贴给助手，并说清楚哪里不对。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
