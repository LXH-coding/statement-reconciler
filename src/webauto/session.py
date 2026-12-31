# -*- coding: utf-8 -*-
"""把「找窗口 → 对准 → 填两个框 → 点查询」串成一次可调用的动作。

GUI 与脚本**共用这一个入口**，避免两套逻辑各写各的、结果不一致。

两种填值方式：
- **后台模式（默认）**：`ValuePattern.SetValue` + `InvokePattern.Invoke`，
  **不抢焦点** —— 你在别的窗口打字也不受影响。实测：前后台窗口句柄完全不变。
- **粘贴模式（`paste=True`）**：聚焦 + 剪贴板粘贴 + 元素中心单击。
  兜底用：万一某个组件只认 paste 事件、不认 SetValue 时再退到这条路。
  前提是浏览器必须在最前（程序会自己拉，失败就拒绝操作，绝不盲点）。

结果用 `FillResult` 返回：每一步的 ok + 可读原因（给用户看的，不是给日志看的）。
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import NamedTuple

from . import grid
from . import screen as screen_mod
from . import targets, uia, wincap, wininput
from .screen import (FIELDS, FIELD_CREDENTIAL, FIELD_TEXT,  # noqa: F401
                     QUERY_BUTTON, RECEIPT_SPEC)

WINDOW_NEEDLE = "司库管理平台"


@dataclass
class Step:
    ok: bool
    text: str


@dataclass
class FillResult:
    ok: bool
    steps: list = field(default_factory=list)
    screenshot: str = ""
    hwnd: int = 0

    def lines(self):
        return ["%s %s" % ("✅" if s.ok else "✗", s.text) for s in self.steps]


def _union(a, b):
    x0 = min(a[0], b[0]); y0 = min(a[1], b[1])
    x1 = max(a[0] + a[2], b[0] + b[2]); y1 = max(a[1] + a[3], b[1] + b[3])
    return (x0, y0, x1 - x0, y1 - y0)


# --------------------------------------------------------------------- 找窗口
def find_page(api=None):
    """按页面内容认出清账页面。返回 (api, hwnd, window_element, notes)。"""
    if api is None:
        api = uia.Uia()
    hwnd, win_el, notes = targets.find_page_window(api, needle=WINDOW_NEEDLE)
    return api, hwnd, win_el, notes


# --------------------------------------------------------------------- 对准
def ensure_targets(api, win_el, hwnd, force=False):
    """载入对准信息；缺了就**自动**对准（按页面标签，用户不用点任何东西）。

    返回 (targets, steps)。手点兜底不放这里 —— CLI 和 GUI 的交互方式不同，
    由调用方自己实现（CLI 见 scripts/webauto_step1.py 的 manual_calibrate）。
    """
    steps = []
    tg = targets.load_all()
    need = force or any(r not in tg for r in FIELDS)
    if not need:
        return tg, steps
    wr = uia.window_rect(hwnd)

    for role in FIELDS:
        if role in tg and not force:
            continue
        label, pick = screen_mod.AUTO_SPEC[role]
        el, note, err = targets.auto_locate(win_el, wr, label, pick)
        if el is None:
            steps.append(Step(False, "自动对准「%s」失败：%s（可改手工点选）" % (role, err)))
            continue
        tg[role] = targets.Target.capture(
            role, el, wr, targets.find_ordinal(win_el, wr, el), label=label)
        steps.append(Step(True, "对准「%s」：%s" % (role, note)))

    cands = targets.page_elements(win_el, uia.CT_BUTTON, wr)
    named = [(r, e) for r, e in cands if e.name.strip() == QUERY_BUTTON]
    if len(named) == 1:
        r, e = named[0]
        tg[QUERY_BUTTON] = targets.Target.capture(
            QUERY_BUTTON, e, wr, targets.find_ordinal(win_el, wr, e))
        steps.append(Step(True, "「%s」按钮按名字唯一命中，位置 %s"
                          % (QUERY_BUTTON, tuple(round(v) for v in r))))
    else:
        steps.append(Step(False, "名字为「%s」的按钮有 %d 个，请重新对准"
                          % (QUERY_BUTTON, len(named))))

    if tg:
        targets.save_all(tg, uia.window_title(hwnd))
    return tg, steps


def recalibrate():
    """重新对准（网页改版后用）。返回 Step 列表，供界面弹窗展示。"""
    api, hwnd, win_el, notes = find_page()
    if not hwnd:
        return [Step(False, "没找到清账页面 —— 请在浏览器里切到清账页签后重试")]
    _tg, steps = ensure_targets(api, win_el, hwnd, force=True)
    return steps or [Step(True, "对准信息没有变化")]


def manual_calibrate(api, win_el, hwnd, tg):
    """手点兜底：让用户在网页上点两下。自动对准失效时用（页面改版后）。"""
    wr = uia.window_rect(hwnd)
    for role in FIELDS:
        for _attempt in range(3):
            print("【%s】请在网页上点「%s」那个框…" % (role, screen_mod.AUTO_SPEC[role][0]))
            pt = wininput.wait_for_click(timeout=180)
            if not pt:
                break
            hit, el = targets.element_at_point(win_el, uia.CT_EDIT, pt, wr)
            if el is None or hit[2] * hit[3] < 200:
                print("  没点中，请往框中间再点一次")
                continue
            tg[role] = targets.Target.capture(
                role, el, wr, targets.find_ordinal(win_el, wr, el),
                label=screen_mod.AUTO_SPEC[role][0])
            print("  ✅ 记住了「%s」" % role)
            break
    targets.save_all(tg, uia.window_title(hwnd))
    return tg


# --------------------------------------------------------------------- 主动作
MORE_NAME = "更多"          # 筛选区的折叠开关（展开后名字不变，只有箭头变）
BULK_BTN = "批量粘贴"        # 批量录入弹窗里的按钮（UIA 按名字定位，实测可读）
# ⚠️ 刻意**没有**「重置」：点它会清掉用户手工设的筛选条件（用户 2026-09-29 明确
# 禁止）。清旧值一律走每个字段自己的 ❌（见 _clear_via_x）。


def _cx(rect):
    return rect[0] + rect[2] / 2.0


def _expand_panel(win_el, hwnd, wr, el, log, role, label=None, pick="left"):
    """目标字段被「更多」折叠收起时，点「更多」展开它。

    ⚠️ 别用「离目标框水平最近」来选开关（2026-09-29 踩过）：缩放/重排后面板
    宽度变化，右面板的框可能离左面板的「更多」更近，点错面板等于白点。
    改成**逐个尝试**所有可见的「更多」：每点一个就重新定位目标框，
    `is_offscreen` 解除即成功；没解除再点下一个。

    `role` 只是日志用的名字；`label` / `pick` 是重新定位用的（缺省走公诚模式的
    AUTO_SPEC，收款模式传「文本」+ 左右）。
    """
    toggles = [(r, e) for r, e in targets.page_elements(win_el, uia.CT_TEXT, wr)
               if (e.name or "").strip() == MORE_NAME and not e.is_offscreen]
    if not toggles:
        log.append(Step(False, "「%s」的筛选区被折叠了，但页面上没找到「更多」开关 —— "
                             "请手工展开筛选区后重试" % MORE_NAME))
        return False

    if label is None:
        label, pick = screen_mod.AUTO_SPEC[role]
    last_why = "没有可点的开关"
    for _r, e in sorted(toggles, key=lambda t: abs(_cx(t[0]) - _cx(el.rect))):
        c = e.center
        ok, why = wininput.click_at(c[0], c[1], expect_fg=hwnd, settle=1.0)
        last_why = why
        if not ok:
            continue
        time.sleep(0.5)                # 展开有动画，且展开后整页布局都会下移
        el2, _note, _err = targets.auto_locate(win_el, wr, label, pick)
        if el2 is not None:
            try:
                if not el2.is_offscreen:
                    return True        # 目标框可见了 —— 这个开关就是它所在面板的
            except Exception:          # noqa: BLE001
                return True            # 可见性读不到就赌一把
        # 没解除：点的是别的面板的开关（把它展开/收起了），试下一个
    log.append(Step(False, "点「更多」展开没让「%s」的输入框可见（最后一步：%s）—— "
                         "请手工展开筛选区后重试" % (role, last_why)))
    return False


def _find_btn(win_el, wr, name, timeout=6.0):
    """按名字找按钮，轮询等待（弹窗打开有动画）。找到返回元素，超时返回 None。

    ⚠️ 「批量粘贴」会触发弹窗 DOM 重渲染，重渲染窗口期里 UIA 元素短暂 stale，
    `is_offscreen` 可能误报 True —— 所以先找可见的，找不到就放宽接受
    （确认按钮就算真在折叠区，点了也起码比卡死强；点了没效果下轮会重试）。
    """
    deadline = time.monotonic() + timeout
    fallback = None
    while time.monotonic() < deadline:
        for _r, e in targets.page_elements(win_el, uia.CT_BUTTON, wr):
            if (e.name or "").strip() != name:
                continue
            try:
                if not e.is_offscreen:
                    return e
            except Exception:                              # noqa: BLE001
                pass                                       # 属性读不到就当可见
            if fallback is None:
                fallback = e
        time.sleep(0.3)
    return fallback


def _click_el(hwnd, el, settle=1.0):
    """真实点击元素中心（必须先 force_foreground）。"""
    c = el.center
    return wininput.click_at(c[0], c[1], expect_fg=hwnd, settle=settle)


def _ensure_fg(hwnd, log, what):
    """点之前把浏览器**重新**唤到前台。

    ⚠️ 批量粘贴一次要好几秒（45 行时十几秒），这期间用户一碰鼠标、或别的窗口弹出来
    抢了焦点，后面那几次点击就会被 `expect_fg` 安全拦下（实测报「前台窗口不是目标窗口」
    —— 拦下是对的，但整批就白跑了）。所以关键点击前重新唤一次。
    """
    if wininput.force_foreground(hwnd):
        return True
    log.append(Step(False, "%s：浏览器唤不到前台 —— 请在操作期间别动鼠标键盘，然后重试" % what))
    return False


def _wheel_at(x, y, notches, settle=0.4):
    """把鼠标挪到 (x,y) 再滚轮（正=向上、负=向下）。"""
    wininput.move_to(int(x), int(y))
    wininput.wheel(notches, settle=settle)


def _visible_buttons_named(win_el, name):
    """按名字原生快查按钮（47ms 级），过滤掉明显不在窗口内的节点，不做全量按钮遍历。

    490 行批量粘贴弹窗里主页面+弹窗按钮超过 1500 个，旧写法逐个读属性要好几秒，
    每次找「确认」都扫一遍是「粘贴后滑动找按钮很慢」的真正瓶颈。
    """
    try:
        nodes = win_el.find_buttons_by_name(name)
    except Exception:                                 # noqa: BLE001
        return None
    out = []
    for e in nodes:
        try:
            r = e.rect
            if r and r[2] > 0 and r[3] > 0:
                out.append(e)
        except Exception:                             # noqa: BLE001
            continue
    return out


def _focus_dialog_safe_spot(win_el, hwnd, wr):
    """把焦点放到「请输入文本」弹窗顶部标题文字上（点标题不选行、不聚焦输入框、不碰任何按钮）。

    找不到标题文字时退回弹窗顶部「批量复制」按钮旁边的标题栏区域（同样空白安全）。
    """
    if not _ensure_fg(hwnd, [], "定位弹窗安全焦点"):
        return False
    title_y = None
    try:
        for t in win_el.find_all(uia.CT_TEXT):
            if (t.name or "").strip() == "请输入文本":
                r = t.rect
                if r and grid.in_view(r, wr):
                    wininput.click_at(int(r[0] + r[2] / 2), int(r[1] + r[3] / 2),
                                      expect_fg=hwnd, settle=0.1)
                    return True
    except Exception:                                 # noqa: BLE001
        pass
    # 标题找不到时：用「批量复制」按钮左上方 20px 的弹窗标题栏空白
    for b in (_visible_buttons_named(win_el, "批量复制") or []):
        r = b.rect
        if r and r[1] > 20:
            x, y = int(r[0] - 120), int(r[1] - 20)
            wininput.click_at(x, y, expect_fg=hwnd, settle=0.1)
            return True
    return False


def _scroll_dialog_end(win_el, hwnd, wr, log, role, to_top=False):
    """按键盘 End 直接跳到最底（回顶部按 Home），快且不占鼠标逐格滚动。"""
    _focus_dialog_safe_spot(win_el, hwnd, wr)
    vk = wininput.VK_HOME if to_top else wininput.VK_END
    wininput.press(vk, settle=0.3)
    return True


def _find_confirm(win_el, wr, hwnd, log, role, tries=4):
    """找弹窗里的「确认」按钮；被挤到屏幕外时**直接按键盘 End 到底**找出来。

    返回 `(按钮 or None, 是否按过 End)`；按过则在 `_fill_via_bulk_dialog` 的 finally
    里用 `_scroll_to_top`（Home）回顶部，避免后面的筛选字段被滚出屏幕。
    """
    moved = False
    for i in range(max(1, tries)):
        btns = _visible_buttons_named(win_el, "确认")
        btn = None
        for b in btns or []:
            try:
                if grid.in_view(b.rect, wr) and not b.is_offscreen:
                    btn = b
                    break
            except Exception:                         # noqa: BLE001
                continue
        if btn is not None:
            return btn, moved
        log.append(Step(True, "「%s」的「确认」不在可视区内（粘贴行多把页面撑长了）"
                             "—— 按 End 键直接跳到底部（第 %d 次）" % (role, i + 1)))
        _scroll_dialog_end(win_el, hwnd, wr, log, role, to_top=False)
        moved = True
        time.sleep(0.3)
    return None, moved


def _scroll_back(wr, times):
    """保留兼容：Home 键回顶部（旧滚轮写法已不再用于主流程）。"""
    wininput.press(wininput.VK_HOME, settle=0.2)


def _scroll_to_top(win_el, hwnd, wr, log, role):
    """弹窗关掉后回主页面顶部：点一下主界面空白区拿到焦点（避开输入框），按 Home + Ctrl+Home。"""
    if not _ensure_fg(hwnd, log, "回页面顶部"):
        return
    # 主页面顶部「查询」按钮旁边的空白（安全，不改条件）
    for b in (_visible_buttons_named(win_el, "查询") or []):
        r = b.rect
        if r and grid.in_view(r, wr):
            wininput.click_at(int(r[0] + r[2] + 40), int(r[1] + r[3] / 2),
                              expect_fg=hwnd, settle=0.1)
            break
    wininput.press(wininput.VK_HOME, settle=0.15)
    wininput.press_combo("ctrl", wininput.VK_HOME, settle=0.2)


def _fill_via_bulk_dialog(win_el, hwnd, wr, el, text, log, role):
    """对**一个字段**走「▼ → 批量粘贴 → 确认」的批量录入弹窗。

    ⚠️ 单行查询框**不吃多值**（实测：粘 `a;b` 只留一条；粘多行也只留一行）——
    这个页面的多值录入必须走输入框旁的 ▼ 弹窗：剪贴板多行 → 「批量粘贴」按行
    生成 → 「确认」回填。确认时系统会**校验凭证号是否存在**，只保留有效的
    （实测 4 条里只有系统里有的 0100790505 被回填）。

    剪贴板必须是 **\\r\\n** 行尾（与程序「复制」按钮在 Windows 剪贴板上的形态
    一致；裸 \\n 前端按行拆不开，会提示「无剪贴板数据」—— wininput.set_clipboard
    已统一做这个转换）。
    """
    if not wininput.set_clipboard(text):
        log.append(Step(False, "「%s」写剪贴板失败" % role))
        return False

    # ▼ 在主输入框右侧紧贴处（若右外侧点空（例如金额框右侧紧贴下拉框），再试输入框右内侧 ▼）
    r = el.rect
    cy = int(r[1] + r[3] / 2)
    candidates = [(int(r[0] + r[2] + 18), cy), (int(r[0] + r[2] - 10), cy),
                  (int(r[0] + r[2] - 18), cy)]
    bulk = None
    for idx, (tx, ty) in enumerate(candidates):
        ok, why = wininput.click_at(tx, ty, expect_fg=hwnd, settle=1.2)
        if not ok:
            log.append(Step(False, "「%s」点开批量录入弹窗失败：%s" % (role, why)))
            return False
        bulk = _find_btn(win_el, wr, BULK_BTN, timeout=1.5)
        if bulk is not None:
            break
        # 没弹出弹窗 → 先 Esc 收掉可能误开的下拉选择框，再试下一个坐标
        wininput.press(wininput.VK_ESCAPE, settle=0.2)
        log.append(Step(True, "「%s」第 %d 个 ▼ 位置没弹出批量录入弹窗，换下一个位置重试"
                        % (role, idx + 1)))

    if bulk is None:
        log.append(Step(False, "「%s」的批量录入弹窗没弹出来（找不到「%s」按钮）——"
                             "请确认页面停在清账查询界面" % (role, BULK_BTN)))
        wininput.press(wininput.VK_ESCAPE)     # 防止半开状态影响下一步
        return False

    ok, why = _click_el(hwnd, bulk, settle=2.0)   # 批量粘贴后前端要拆行重渲染，多等一会
    if not ok:
        log.append(Step(False, "「%s」点「%s」失败：%s" % (role, BULK_BTN, why)))
        return False

    conf, moved = _find_confirm(win_el, wr, hwnd, log, role)
    try:
        if conf is None:
            log.append(Step(False, "「%s」弹窗里找不到（或按 End 到底也找不到）「确认」按钮 —— "
                                 "请手动关掉弹窗后重试" % role))
            wininput.press(wininput.VK_ESCAPE)
            return False
        if not _ensure_fg(hwnd, log, "「%s」点「确认」" % role):
            return False
        ok, why = _click_el(hwnd, conf, settle=1.5)
        if not ok:
            log.append(Step(False, "「%s」点「确认」失败：%s" % (role, why)))
            return False

        # ⚠️ 点「确认」返回成功 **不等于** 弹窗真的关了：批量粘贴刚做完时弹窗在重渲染，
        # 点击可能落空。这里用**按名字原生快查**「批量粘贴」按钮轮询弹窗是否消失，
        # 不再每 0.5 秒全量扫 1500 个按钮（490 行时全量扫一次就要好几秒）。
        lines_n = len([x for x in text.splitlines() if x])
        limit = min(8.0, 1.5 + 0.15 * lines_n)
        for attempt in range(3):
            waited, gone = 0.0, False
            while waited < limit:
                time.sleep(0.3)
                waited += 0.3
                bbtns = _visible_buttons_named(win_el, BULK_BTN)
                still_open = False
                for b in bbtns or []:
                    try:
                        if grid.in_view(b.rect, wr) and not b.is_offscreen:
                            still_open = True
                            break
                    except Exception:                 # noqa: BLE001
                        continue
                if bbtns is None:
                    # 原生快查异常时退回旧的按名搜索兜底一次
                    still_open = _find_btn(win_el, wr, BULK_BTN, timeout=0.5) is not None
                if not still_open:
                    gone = True
                    break
            if gone:
                break
            if attempt == 2:
                log.append(Step(False, "「%s」的批量录入弹窗关不掉（等了 %.1f 秒）—— "
                                     "请手动关掉后重试" % (role, waited)))
                wininput.press(wininput.VK_ESCAPE)
                return False
            log.append(Step(True, "「%s」弹窗还没关（已等 %.1f 秒），再点一次「确认」"
                            % (role, waited)))
            conf2, moved2 = _find_confirm(win_el, wr, hwnd, log, role, tries=3)
            moved = moved or moved2
            if conf2 is not None and _ensure_fg(hwnd, log, "「%s」补点「确认」" % role):
                _click_el(hwnd, conf2, settle=1.0)

        log.append(Step(True, "「%s」批量粘贴 %d 行并确认（位置 %s）"
                        % (role, lines_n, tuple(round(v) for v in el.rect))))
        return True
    finally:
        # 拖下去过就要滑回顶部，否则**下一个字段会被滚出屏幕**（定位/展开都会跟着错）
        if moved:
            _scroll_to_top(win_el, hwnd, wr, log, role)


def _clear_via_x(hwnd, el, log, role):
    """hover 输入框**右内侧**触发 Element UI 的 ❌（clearable），点击全清。

    用户指明的方式（2026-09-29）：鼠标悬浮在填写栏里偏右边会出现 ❌，
    点击就清空 —— 且**只清这一个框**。
    ⚠️ 绝不点页面上的「重置」：那会把用户手工设的筛选条件一起清掉。

    框为空时 Element UI 不渲染 ❌，此时这次点击只是聚焦，无害。
    """
    r = el.rect
    x = int(r[0] + r[2] - 16)          # 右内侧：clear icon 的位置
    y = int(r[1] + r[3] / 2)
    wininput.move_to(x, y)             # 先 hover，等 ❌ 淡入
    time.sleep(0.45)
    ok, why = wininput.click_at(x, y, expect_fg=hwnd, settle=0.4)
    log.append(Step(ok, "「%s」hover 右内侧点 ❌ 清除旧值：%s" % (role, why)))
    return ok


def _locate_field(api, win_el, wr, role, tg, hwnd, log):
    """定位一个字段的主输入框。**实时按标签定位优先，描述符只做兜底**。

    用户 2026-09-29 的质疑成立：靠保存的「序号+位置」在缩放切换/页面重排后会
    漂移（序号全变 → 找回错误的框 → 点 ▼ 落空）。而**标签→右侧输入框**的相对
    关系是排版性的：缩放只改绝对坐标，不改"标签在框左边"这个结构 ——
    所以每次都实时 `auto_locate`，一次枚举 ~几百 ms，买的是全场景稳定。

    返回 (element, ok)。
    """
    label, pick = screen_mod.AUTO_SPEC[role]
    el, note, err = targets.auto_locate(win_el, wr, label, pick)
    if el is not None:
        log.append(Step(True, "「%s」实时按标签定位：%s" % (role, note)))
        return el, True

    # 实时定位失败（标签找不到/被折叠）→ 兜底：旧描述符找回（隐藏元素仍在
    # UIA 树里，折叠时正好能用它判断要不要展开）
    target = tg.get(role)
    if target is not None:
        el, note = targets.resolve(api, win_el, target, wr)
        if el is not None:
            log.append(Step(True, "「%s」实时定位失败（%s），用已保存的对准信息找回"
                            % (role, err)))
            return el, True

    log.append(Step(False, "「%s」定位失败：%s。请确认页面停在清账查询界面；"
                         "若网页改版，点顶栏「对准网页」重新对准" % (role, err)))
    return None, False


def fill_screen(screen, do_query=True, shot_dir=None, shot_tag="screen"):
    """对一屏执行「❌ 清旧值 → 两个 ▼ 弹窗批量粘贴 → 点查询」。返回 `FillResult`。

    流程与用户手工操作**完全一致**（2026-09-29 按用户口述实现）：
        程序复制内容 → 网页点 ▼ 开弹窗 → 点「批量粘贴」→ 点「确认」→ 点「查询」

    ⚠️ 三个实测结论决定了这个实现：
    1. 单行查询框不吃多值（`a;b` 只留一条）→ 多值必须走 ▼ 弹窗的「批量粘贴」，
       且剪贴板行尾必须是 \\r\\n；
    2. Vue 组件（el-select）不认 UIA `SetValue` —— 值会被重渲染冲掉，
       所以全程用**真实鼠标点击**，需要先把浏览器带到最前（force_foreground）；
    3. **不许点「重置」**（会清掉用户手工设的筛选条件）—— 清旧值用
       hover 输入框右内侧点 ❌，只清这一个框。

    ⚠️ 定位**每次实时按标签**（见 _locate_field），不靠保存的序号/位置 ——
    缩放切换、窗口挪动、页面重排都不影响"标签在框左边"这个结构关系。
    """
    log = []

    api, hwnd, win_el, notes = find_page()
    if not hwnd:
        log.append(Step(False, "没找到清账页面 —— 请在浏览器里切到清账页签"
                             "（网址结尾 clearing-bills-international），重试"))
        return FillResult(False, log)
    log.append(Step(True, "锁定窗口：%s" % uia.window_title(hwnd)[:44]))

    tg = targets.load_all()
    wr = uia.window_rect(hwnd)

    if not wininput.force_foreground(hwnd):
        log.append(Step(False, "浏览器唤不到前台 —— 批量录入要用真实鼠标点击，"
                             "必须在前台窗口进行。请解锁屏幕 / 点一下浏览器窗口，再重试"))
        return FillResult(False, log, hwnd=hwnd)

    payload = screen_mod.payload_of(screen)
    ok_all = True

    for role in FIELDS:
        el, ok = _locate_field(api, win_el, wr, role, tg, hwnd, log)
        if not ok:
            ok_all = False
            continue
        if not el.is_enabled:
            log.append(Step(False, "「%s」当前不可输入（页面还没加载完？）" % role))
            ok_all = False
            continue

        if el.is_offscreen:
            # 筛选区被「更多」收起来了 —— 看不见的框，点了也白点
            log.append(Step(True, "「%s」的筛选区被折叠，先点「更多」展开" % role))
            if not _expand_panel(win_el, hwnd, wr, el, log, role):
                ok_all = False
                continue
            el, ok = _locate_field(api, win_el, wr, role, tg, hwnd, log)
            if not ok or el.is_offscreen:
                log.append(Step(False, "「%s」展开后仍不可见 —— 请手工展开筛选区后重试" % role))
                ok_all = False
                continue
            log.append(Step(True, "「%s」已展开可见，位置 %s"
                            % (role, tuple(round(v) for v in el.rect))))

        # 清掉上一次填的值（hover 右内侧点 ❌；框是空的就没 ❌，点了无害）
        if not _clear_via_x(hwnd, el, log, role):
            ok_all = False
            continue

        if not _fill_via_bulk_dialog(win_el, hwnd, wr, el,
                                     payload[role], log, role):
            ok_all = False

    if do_query and ok_all:
        qel = _find_btn(win_el, wr, QUERY_BUTTON, timeout=4.0)
        if qel is None:
            saved = tg.get(QUERY_BUTTON)
            if saved is not None:
                qel, _note = targets.resolve(api, win_el, saved, wr)
        if qel is None:
            log.append(Step(False, "找不到「查询」按钮"))
            ok_all = False
        else:
            ok, why = _click_el(hwnd, qel, settle=2.0)
            log.append(Step(ok, "点击「查询」：%s" % why))
            ok_all = ok_all and ok

    shot = ""
    if shot_dir:
        path = os.path.join(shot_dir, "网页填单_%s_%s.png"
                            % (shot_tag, time.strftime("%H%M%S")))
        img, note = wincap.capture_window(hwnd, path=path)
        if img:
            shot = path
            log.append(Step(True, "截图留证：%s（%s）"
                            % (os.path.relpath(path, shot_dir), note)))
        else:
            # ⚠️ 截图抓不到**不是业务失败**：锁屏 / 窗口被完全遮挡 / 最小化时，
            # PrintWindow、BitBlt、ImageGrab 三条路都会拿到纯色画面。
            # 打成 ✗ 会让人误以为这一步也影响了流程（实测用户就这么问过），
            # 所以标成 ⚠ 并说清"只是没留证"。
            log.append(Step(True, "⚠ 截图没抓到（%s）—— 不影响业务流程，只是这次没留证；"
                                 "想留证请让浏览器窗口保持可见、别锁屏" % note))

    return FillResult(ok_all, log, shot, hwnd)


# --------------------------------------------------------------- 收款模式流程
RECEIPT_FIELD = screen_mod.FIELD_TEXT   # 兼容旧引用：收款模式右侧那个字段
CLEAR_BUTTON = "清账"        # ⚠️ 精确匹配：另有「部分清账」「自动清账」，不能包含匹配
_CONFIRM_NAMES = ("确定", "确认", "是", "知道", "OK")


def _locate_receipt_field(win_el, wr, pick, label, log, side):
    """定位某一侧的收款查询框（实时按标签）。找到返回 element，否则 None。

    ⚠️ 两侧的字段名**不一样**（2026-10-12 用户指明）：左侧「凭证编号」、右侧「文本」。
    两个名字在左右面板里都存在，所以必须靠 `pick` 区分最左/最右那一个。
    """
    name = "%s(%s)" % (label, side)
    el, note, err = targets.auto_locate(win_el, wr, label, pick)
    if el is None:
        log.append(Step(False, "「%s」定位失败：%s。" % (name, err)
                        + "请确认页面停在清账查询界面"))
        return None
    log.append(Step(True, "「%s」实时按标签定位：%s" % (name, note)))
    return el


def _page_cells(win_el, wr):
    """页面上所有「像单元格」的元素：DataItem + Text，按**近似矩形**去重。

    两种都收的理由：表格单元格在 Chromium 里通常暴露成 DataItem，但
    Element UI 的某些列会只剩内部的 Text 节点；只取一种就可能读不到凭证号/金额。

    ⚠️ 去重必须用**近似**比较（±2px），不能拿 round() 后的整数矩形做精确去重：
    实测同一个格子的 DataItem 与内部 Text 的宽度会差 0.5~1px，四舍五入后
    得到两个不同的键 → 整张表每个格子都被数两遍（探针里一眼就能看出来的"重影"）。
    """
    out = []
    for ct in (uia.CT_DATAITEM, uia.CT_TEXT):
        for r, e in targets.page_elements(win_el, ct, wr):
            if any(abs(r[0] - o.rect[0]) <= 2 and abs(r[1] - o.rect[1]) <= 2
                   and abs(r[2] - o.rect[2]) <= 2 and abs(r[3] - o.rect[3]) <= 2
                   for o in out):
                continue                       # 同一个格子的另一个节点
            out.append(grid.Cell(r, e.name or "", e))
    return out


def _status_heads(cells):
    """左右两张表的「状态」表头（矩形），按 x 从小到大。

    ⚠️ 复选框本身 UIA 枚举不到（Chromium 把 Element UI 的 span 复选框暴露成内部
    视图类，没有 CheckBox 元素）；但**「状态」表头是可读 name 的 DataItem**，
    「状态」列在两张表里各出现一次，取最左/最右就能分开左右表（实测坐标：
    左表 x≈336、右表 x≈1446，勾选格恰好在它左边 28px 处）。
    """
    heads, seen = [], set()
    for c in cells:
        if grid.norm(c.name) != "状态":
            continue
        key = (round(c.rect[0]), round(c.rect[1]), round(c.rect[2]), round(c.rect[3]))
        if key in seen:
            continue
        seen.add(key)
        heads.append(c.rect)
    heads.sort(key=lambda r: r[0])
    return heads


def _table_rows(cells, side, heads):
    """某一侧结果表的**数据行**（行内有金额格才算数据行，分页条/标签行会被滤掉）。"""
    if not heads:
        return []
    parts = grid.split_tables(cells, heads)
    head = heads[0] if side == "left" else heads[-1]
    return grid.data_rows(grid.body_rows(parts[side], head))


def _page_totals(win_el, wr):
    """左右两侧结果表的「共 N 条」（从分页条读；按 x 从左到右 = 企业账 / 银行账）。

    ⚠️ **只是给人看的线索，不再作为中止依据**（2026-10-13 用户定的判据是
    「表尾数字能正负匹配、对应本批、配平」）。它受分页影响，也可能因为
    "某个凭证号带多行明细""这批里有已清账的行"而与本批条数不等 ——
    这些都不代表结果集有问题。唯一硬闸门见 `_amount_gate`。
    """
    hits = []
    for r, e in targets.page_elements(win_el, uia.CT_TEXT, wr):
        m = grid.TOTAL_RE.search(grid.norm(e.name))
        if m:
            hits.append((r[0], int(m.group(1).replace(",", ""))))
    hits.sort()
    return [n for _x, n in hits]


def _inspect_results(win_el, wr, pairs, log):
    """点「全选」**之前**的**只读诊断**：把两侧结果集规模与本批定位情况打进日志。

    ⚠️ **只提示、不中止**（2026-10-13 用户明确判据）：
    「只要点查询+全选后，网页底部的数字能正负匹配、对应本批、配平就可以」——
    唯一的硬判据是表尾「计算结果」（见 `_amount_gate`）。这里的条数/定位只用来
    **帮人看懂为什么**，本身不拦流程（曾经它会中止，把能正常清账的批次挡住）。

    下面这些差异都是**正常现象**，不代表结果集有问题：
      · 分页：每页 10 条时，36 条结果只渲染当前页 10 行 → 后面 26 条定位不到；
      · 一个凭证号带多行明细（实测 0100048719 一个号 → 3 行）；
      · 这批里有已清账的行 → 它们已不在「待清账」里，当然查不出来。

    结果集真跑偏（混进本批以外的行）时，金额一定对不上 → `_amount_gate` 拦下。

    返回 False **只在连「状态」表头都找不到时** —— 那样根本没法点「全选」。
    """
    cells = _page_cells(win_el, wr)
    heads = _status_heads(cells)
    totals = _page_totals(win_el, wr)
    if len(heads) < 2:
        log.append(Step(False, "结果表里只找到 %d 个「状态」表头（左右两张表应各有一个）——"
                             "请确认页面已点过「查询」且停在清账查询界面" % len(heads)))
        return False

    want = len(pairs)
    keys_of = {
        "left": [(p.sa.voucher_no, p.sa.abs_amount, p.sa_text) for p in pairs],
        "right": [(p.zr.voucher_no, p.zr.abs_amount, p.zr_text) for p in pairs],
    }
    for idx, (side, side_name) in enumerate((("left", "企业账"), ("right", "银行账"))):
        rows = _table_rows(cells, side, heads)
        total = totals[idx] if idx < len(totals) else None
        matched, missing = grid.match_rows(rows, keys_of[side])
        log.append(Step(True, "%s：结果集 共 %s 条（本批 %d 条）｜当前页 %d 行，本批定位到 %d"
                        % (side_name, "读不到" if total is None else total,
                           want, len(rows), len(matched))))
        if total is not None and total != want:
            log.append(Step(True, "⚠ %s：查出 %d 条 ≠ 本批 %d 条 —— 不拦，交金额对账判。"
                                 "常见原因：分页只渲染当前页 / 某个凭证号带多行明细 / "
                                 "这批里有已清账的行" % (side_name, total, want)))
        if missing:
            log.append(Step(True, "⚠ %s：本批有 %d 条没在当前页定位到（正常：分页时后几页"
                                 "的行本来就不在这一页）" % (side_name, len(missing))))
            for ki in missing[:3]:
                voucher, amount, _t = keys_of[side][ki]
                log.append(Step(True, "    例：本批第 %d 条（凭证号 %s / 金额 %s）不在当前页"
                                % (ki + 1, voucher, grid.fmt(amount))))
            for ri, row in enumerate(rows[:6]):
                log.append(Step(True, "    %s 当前页第 %d 行：%s"
                                % (side_name, ri + 1, grid.describe_row(row, 6)
                                   or "（读不到内容）")))
            log.append(Step(True, "    ↑ 想核对整批就把网页「每页条数」调大（如 100 条/页）"))
    log.append(Step(True, "结果集诊断完毕（只看不拦）—— 下一步是两边「全选」；"
                         "能不能清账由表尾金额对账说了算"))
    return True


def _select_all_rows(win_el, wr, hwnd, pick, log, side):
    """点结果表格表头的**全选框**（勾选列紧邻「状态」表头格的左侧）。

    ⚠️ 复选框本身 UIA 枚举不到（Chromium 把 Element UI 的 span 复选框暴露成内部
    视图类，没有 CheckBox 元素）；但**表头「状态」是一个可读 name 的 DataItem**，
    勾选列就是它左边紧邻的同一行格子 —— 左右两张表各有自己的「状态」表头，
    取 x 最小 / 最大的那个来区分，与字段定位的 left/right 语义一致
    （实测：左表「状态」x≈337、右表 x≈1446，勾选格恰好在左边 28px 处）。

    ⚠️ 调用前会先过 `_inspect_results`：那一步**只读、只看不拦**，负责把
    "结果集几条 / 本批定位到几条"打进日志帮人核对。"结果集对不对"最终由
    `_amount_gate`（表尾金额对账）判定 —— 用户 2026-10-13 定的判据：
    「只要点查询+全选后，网页底部的数字能正负匹配、对应本批、配平就可以」。
    """
    heads = [r for r, e in targets.page_elements(win_el, uia.CT_DATAITEM, wr)
             if (e.name or "").strip() == "状态"]
    if not heads:
        log.append(Step(False, "%s表格找不到「状态」表头，无法勾选全选" % side))
        return False
    heads.sort(key=lambda r: r[0])
    r = heads[0] if pick == "left" else heads[-1]

    cands = [rr for rr, _e in targets.page_elements(win_el, uia.CT_DATAITEM, wr)
             if abs(rr[1] - r[1]) <= 4                          # 同一行（表头行）
             and rr[0] < r[0]                                   # 在状态格左侧
             and r[0] - (rr[0] + rr[2]) <= grid.CHECK_MAX_GAP    # 紧邻
             and grid.CHECK_MIN_W <= rr[2] <= grid.CHECK_MAX_W]
    if cands:
        rr = max(cands, key=lambda x: x[0])         # 最贴近状态格的那一格
        cx, cy = int(rr[0] + rr[2] / 2), int(rr[1] + rr[3] / 2)
    else:
        cx = int(r[0] - grid.CHECK_FALLBACK_DX)     # 退路：按状态格左缘推算
        cy = int(r[1] + r[3] / 2)
    if not _ensure_fg(hwnd, log, "%s表格勾选「全选」" % side):
        return False
    ok, why = wininput.click_at(cx, cy, expect_fg=hwnd, settle=0.8)
    log.append(Step(ok, "%s表格勾选「全选」：点 (%d,%d) %s" % (side, cx, cy, why)))
    return ok


def _footer_cells(win_el, wr):
    """表尾那一带的元素 `[(rect, name)]`：页面底部
    「计算结果：未分配的 [0.00] 已分配的 [0.00] 企业账 [0.00] 银行账 [0]」。

    ⚠️ 返回**带坐标**的元素、不要只返回文字：这四个数与四个标签在页面上是
    各自独立的元素（实测），枚举顺序里数字还排在标签之前，只有按位置配对才读得对。
    """
    top = wr[1] + wr[3] * 0.85          # 窗口底部 15% 那一带
    out = []
    for ct in (uia.CT_TEXT, uia.CT_DATAITEM):
        for r, e in targets.page_elements(win_el, ct, wr):
            if r[1] + r[3] / 2.0 >= top and (e.name or "").strip():
                out.append((r, e.name))
    return out


def _amount_gate(win_el, wr, pairs, log, expect=None):
    """点「清账」之前的**金额闸门** —— **唯一的硬判据**。

    用户 2026-10-13 定的口径：「只要点查询+全选后，网页底部的数字能正负匹配、
    对应本批、配平就可以」。所以这里只认表尾「计算结果」：

        企业账 == 本批 SA 合计　·　银行账 == 本批 ZR 合计
        　·　企业账 ↔ 银行账 正负匹配　·　未分配 == 已分配

    读数不全或对不上 → 返回 False，调用方绝不点清账。

    为什么它够用（2026-10-12）：上一次「全选」勾错了行，而表尾那两列是
    "当前勾选"的合计 —— 企业账 2,100,639.16 与本批 SA 合计 7,835,097.36
    一对就当场拦下了。多勾、少勾、勾到别的行，都会在这两个数上露出来。
    """
    footer = grid.parse_footer(_footer_cells(win_el, wr))
    if expect is not None:
        # 公诚：期望值按**整屏**算好传进来（一对里 SA 可能是本金+利息两条明细，
        # 按适配行累加会重复计 ZR）
        sa_total, zr_total = expect
    else:
        sa_total = sum((abs(p.sa.abs_amount) for p in pairs), Decimal("0"))
        zr_total = sum((abs(p.zr.abs_amount) for p in pairs), Decimal("0"))
    ok, lines = grid.verify_amounts(footer, sa_total, zr_total)
    for line in lines:
        log.append(Step(ok, line))
    if not ok:
        log.append(Step(False, "❌ 金额对账不通过 —— 已中止，**没有点清账**。"
                             "请核对表格里勾中的是不是本批那几行；表尾读数不对时"
                             "把网页「每页条数」调大（如 100 条/页）重新查询再试。"))
    return ok


def _dismiss_dialogs(win_el, wr, hwnd, log, timeout=3.0):
    """把清账前后可能弹的确认框/成功提示点掉（Element UI 的 MessageBox）。

    找不到「确定」时不报错 —— 有些操作本来就不弹框，不该因此判失败。
    """
    clicked = 0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        hit = None
        for name in _CONFIRM_NAMES:
            btn = _find_btn(win_el, wr, name, timeout=0.35)
            if btn is not None:
                hit = (name, btn)
                break
        if hit is None:
            if clicked:
                break
            time.sleep(0.3)
            continue
        _click_el(hwnd, hit[1], settle=0.8)
        log.append(Step(True, "点掉弹窗按钮「%s」" % hit[0]))
        clicked += 1
        time.sleep(0.4)
    return clicked


def fill_receipt_batch(pairs, do_query=True, clear_fields=True, click_clear=True,
                       shot_dir=None, shot_tag="", settle_after_query=2.0,
                       settle_after_clear=2.5, verify=True,
                       payload=None, expect=None):
    """收款模式的一批：填两侧查询条件 → 查询 → 结果集只读诊断 → 两边全选 → 金额对账 → 清账。

    逐步复刻用户手工操作（2026-10-13 确认）：
        清空左侧「凭证编号」/ 右侧「文本」→ 点 ▼ 批量粘贴 → 确认 → 点「查询」
        → 两边点表头「全选」 → 金额对账 → 点「清账」

    ⚠️ 两侧填的字段**不一样**（用户 2026-10-12 指明 —— 这两个才能唯一定位本批的行）：
        左侧 企业账 → 「凭证编号」= 本批 SA 凭证号
        右侧 银行账 → 「文本」    = 本批 ZR 文本

    ⚠️ **判据（用户 2026-10-13 明确）**：「只要点查询+全选后，网页底部的数字能
    正负匹配、对应本批、配平就可以」——
      · `_inspect_results` 只是**只读诊断**，把"结果集几条 / 本批定位到几条"打进日志，
        **不再中止流程**（分页只渲染当前页、一个凭证号带多行明细、这批里有已清账的行
        都会让它"对不上"，但那些都不影响全选的正确性）；
      · `_amount_gate` 是**唯一硬闸门**：表尾「企业账 == 本批 SA 合计、
        银行账 == 本批 ZR 合计、正负匹配、未分配 == 已分配」，对不上就不点清账。
        结果集真跑偏时（多勾/少勾/勾到别的行），这两个数一定露出来。

    三个**各自独立**的开关（曾把它们合成一个 `do_clear`，结果"不清旧值"和
    "不点清账"被绑在一起 —— 第二次粘贴会叠加上一次的内容）：

    - `clear_fields`：填之前先用 ❌ 清空两个框的旧值。**必须保持 True**，
      否则批量弹窗会把新旧行叠在一起（实测 10 行 → 20 行）。
    - `verify`：点清账前做「两边全选 + 金额对账」。
      **click_clear=True 时必须是 True** —— 不做校验就点清账，正是 2026-10-12
      那次事故的直接原因（当时是"结果集跑偏 + 全选无校验"）。
    - `click_clear`：是否点「清账」按钮（**不可逆**）。正式界面**只做清账**，
      只有 `scripts/receipt_step1.py`（验证跑）会传 False。

    ⚠️ 每批都要**重新定位**所有元素（清账后表格内容与分页都变了），
    绝不复用上一批拿到的元素指针。
    """
    if click_clear and not verify:
        raise ValueError("click_clear=True 必须同时 verify=True —— "
                         "不校验就点清账是不可逆的误操作（2026-10-12 事故根因）")
    log = []
    if not pairs:
        log.append(Step(False, "这一批是空的"))
        return FillResult(False, log)

    api, hwnd, win_el, _notes = find_page()
    if not hwnd:
        log.append(Step(False, "没找到清账页面 —— 请在浏览器里切到清账页签"
                             "（网址结尾 clearing-bills-international）"))
        return FillResult(False, log)
    log.append(Step(True, "锁定窗口：%s" % uia.window_title(hwnd)[:44]))

    wr = uia.window_rect(hwnd)
    if not wininput.force_foreground(hwnd):
        log.append(Step(False, "浏览器唤不到前台 —— 批量录入与清账都要真实鼠标点击，"
                             "请解锁屏幕 / 点一下浏览器窗口后重试"))
        return FillResult(False, log, hwnd=hwnd)

    # 两侧填的字段不同：左「凭证编号」= SA 凭证号，右「文本」= ZR 文本
    # `payload` / `expect` 可外传：公诚模式（一屏 = 多条 SA 明细 + 一条 ZR）
    # 的两串文本与金额期望值都按「屏」算，不能按逐对推（见 fill_screen_clear）
    if payload is None:
        payload = screen_mod.pair_payload(pairs)
    ok_all = True

    # 上次中断可能留下没关掉的批量弹窗 —— 它会挡住后面所有点击，
    # 表现为"点什么都没反应"。开工前先收拾干净。
    if _find_btn(win_el, wr, BULK_BTN, timeout=0.8) is not None:
        log.append(Step(True, "发现上次残留的批量录入弹窗，先按 Esc 关掉"))
        wininput.press(wininput.VK_ESCAPE)
        time.sleep(0.6)

    for pick, side, label, text in payload:
        role = "%s(%s)" % (label, side)
        el = _locate_receipt_field(win_el, wr, pick, label, log, side)
        if el is None:
            ok_all = False
            continue
        if not el.is_enabled:
            log.append(Step(False, "「%s」当前不可输入（页面还没加载完？）" % role))
            ok_all = False
            continue
        if el.is_offscreen:
            log.append(Step(True, "「%s」的筛选区被折叠，先点「更多」展开" % role))
            if not _expand_panel(win_el, hwnd, wr, el, log, role, label=label, pick=pick):
                ok_all = False
                continue
            el = _locate_receipt_field(win_el, wr, pick, label, log, side)
            if el is None or el.is_offscreen:
                log.append(Step(False, "「%s」展开后仍不可见 —— "
                                     "请手工展开筛选区后重试" % role))
                ok_all = False
                continue
        if clear_fields and not _clear_via_x(hwnd, el, log, role):
            ok_all = False
            continue
        if not _fill_via_bulk_dialog(win_el, hwnd, wr, el, text, log, role):
            ok_all = False

    if do_query and ok_all:
        qel = _find_btn(win_el, wr, QUERY_BUTTON, timeout=4.0)
        if qel is None:
            log.append(Step(False, "找不到「查询」按钮"))
            ok_all = False
        else:
            ok, why = _click_el(hwnd, qel, settle=1.0)
            log.append(Step(ok, "点击「查询」：%s" % why))
            ok_all = ok_all and ok
            if ok:
                time.sleep(settle_after_query)      # 等结果表格刷新

    if ok_all and verify:
        # 只读诊断（**只看不拦**）：把结果集规模与本批定位情况打进日志，方便人工核对
        ok_all = _inspect_results(win_el, wr, pairs, log)
    if ok_all and verify:
        # 两边点表头「全选」（2026-10-13 用户要求改回全选）
        for pick, side_name in (("left", "企业账"), ("right", "银行账")):
            if not _select_all_rows(win_el, wr, hwnd, pick, log, side_name):
                ok_all = False
        if shot_dir:      # 勾选态单独留一张：这是"清账前最后一次能反悔的机会"的证据
            p = os.path.join(shot_dir, "收款清账_%s_勾选后_%s.png"
                             % (shot_tag or "批", time.strftime("%H%M%S")))
            img, note = wincap.capture_window(hwnd, path=p)
            if img:
                log.append(Step(True, "勾选后截图：%s（%s）" % (os.path.basename(p), note)))
    if ok_all and verify:
        ok_all = _amount_gate(win_el, wr, pairs, log, expect=expect)
    elif ok_all:
        log.append(Step(True, "verify=False：只填条件+查询，**不勾选也不点清账**"))

    # ⚠️ 清账段必须由 click_clear 单独控制：曾把它和「清空文本」合成一个开关，
    # 结果脚本想「只填单不清账」时连「清空旧值」也被关掉 → 两次填的值叠在一起。
    if ok_all and click_clear:
        log.append(Step(True, "金额对账通过（企业账 ↔ 银行账 正负匹配、对应本批、配平）"
                             "—— 现在点「清账」"))
        cel = _find_btn(win_el, wr, CLEAR_BUTTON, timeout=4.0)
        if cel is None:
            log.append(Step(False, "找不到「%s」按钮" % CLEAR_BUTTON))
            ok_all = False
        else:
            ok, why = _click_el(hwnd, cel, settle=1.0)
            log.append(Step(ok, "点击「%s」：%s" % (CLEAR_BUTTON, why)))
            ok_all = ok_all and ok
            if ok:
                _dismiss_dialogs(win_el, wr, hwnd, log)          # 二次确认
                time.sleep(settle_after_clear)                   # 等清账执行完
                _dismiss_dialogs(win_el, wr, hwnd, log, timeout=1.5)   # 成功提示
    elif ok_all:
        log.append(Step(True, "按要求**只填条件、查询、勾选、对账，没有点清账**"
                             "（click_clear=False，脚本验证跑用）"))

    shot = ""
    if shot_dir:
        path = os.path.join(shot_dir, "收款清账_%s_%s.png"
                            % (shot_tag or "批", time.strftime("%H%M%S")))
        img, note = wincap.capture_window(hwnd, path=path)
        if img:
            shot = path
            log.append(Step(True, "截图留证：%s（%s）"
                            % (os.path.relpath(path, shot_dir), note)))
        else:
            # ⚠️ 截图抓不到**不是业务失败**：锁屏 / 窗口被完全遮挡 / 最小化时，
            # PrintWindow、BitBlt、ImageGrab 三条路都会拿到纯色画面。
            # 打成 ✗ 会让人误以为这一步也影响了流程（实测用户就这么问过），
            # 所以标成 ⚠ 并说清"只是没留证"。
            log.append(Step(True, "⚠ 截图没抓到（%s）—— 不影响业务流程，只是这次没留证；"
                                 "想留证请让浏览器窗口保持可见、别锁屏" % note))

    return FillResult(ok_all, log, shot, hwnd)


class _ScreenRow(NamedTuple):
    """给 `fill_receipt_batch` 用的适配行：**一条 SA 明细**配它对上的那条 ZR。

    公诚的一对里 SA 可能是两条明细（本金 + 利息），而网页左侧要粘的是**每条 SA 的凭证号**，
    所以左侧按 SA 明细算行数，右侧 ZR 文本会跟着重复 —— 网页「文本」是值集合筛选，
    重复值无害；金额对账用显式传入的 `expect`（按整屏算），不受这份重复影响。
    """

    sa: object
    zr: object

    @property
    def sa_text(self):
        return "" if self.sa is None else str(getattr(self.sa, "text", "") or "")

    @property
    def zr_text(self):
        return "" if self.zr is None else str(getattr(self.zr, "text", "") or "")


def screen_clear_totals(screen):
    """公诚一屏的 `(企业账合计, 银行账合计)` —— 金额对账的期望值。

    抽成单独一处，是因为**确认框里也要显示同一组数**：两边各算一次迟早会不一致，
    而"确认框说的"和"闸门算的"必须是同一个数（否则用户按确认框核对页面，程序却按另一组判）。
    """
    sa_total = Decimal("0")
    zr_total = Decimal("0")
    for _n, d in screen.sa_rows_with_ordinal():
        if d.voucher.amount is not None:
            sa_total += abs(d.voucher.amount)
    for _n, _p, v in screen.zr_rows_with_ordinal():
        if v.amount is not None:
            zr_total += abs(v.amount)
    return sa_total, zr_total


def fill_screen_clear(screen, do_query=True, clear_fields=True, click_clear=True,
                      shot_dir=None, shot_tag="", verify=True):
    """公诚模式的一屏：填单 → 查询 → **两边全选** → 表尾金额对账 → **清账**。

    与配对模式共用 `fill_receipt_batch` 这条管线，差别只在两侧内容与期望值来自「屏」：
        左侧 企业账「凭证编号」= 本屏全部 SA 凭证号（含本金与利息，去重）
        右侧 银行账「文本」    = 本屏全部 ZR 文本（去重、单行化）

    ⚠️ 2026-10-14 用户要求：右侧由「金额(元)」改成「文本」，并补上最后两步
    （两边全选 + 清账）—— 原来只做到"填单 + 查询"。

    金额对账的期望值按**整屏**算：`企业账 == Σ|本屏 SA 明细|`、`银行账 == Σ|本屏 ZR|`。
    实测《清账管理全部导出 (7).xlsx》310 屏**屏屏两侧合计相等**，所以这套判据对公诚的
    三种屏（编号双证 / 保证金同额 / 仅本金）都成立，不会误拦。
    """
    rows = []
    sa_total, zr_total = screen_clear_totals(screen)
    for p in screen.pairs:
        zr = p.zr_vouchers[0] if p.zr_vouchers else None
        if zr is None:
            continue
        for d in p.sa_details:
            rows.append(_ScreenRow(sa=d.voucher, zr=zr))

    payload = [("left", "企业账", FIELD_CREDENTIAL, screen.sa_copy_text()),
               ("right", "银行账", FIELD_TEXT, screen.zr_text_copy_text())]
    return fill_receipt_batch(rows, do_query=do_query, clear_fields=clear_fields,
                              click_clear=click_clear, shot_dir=shot_dir,
                              shot_tag=shot_tag, verify=verify,
                              payload=payload, expect=(sa_total, zr_total))


def run_receipt_batches(batches, shot_dir=None, on_batch=None, should_stop=None,
                        click_clear=True, verify=True, gate=None, expect_fn=None,
                        payload_fn=None):
    """逐批执行收款填单清账；每批完成回调 `on_batch(批号, 总批数, ok, 已清账序号, 文本行)`。

    ⚠️ **一批失败就停**：清账不可逆，前一批没确认成功时绝不盲目往下跑。
    `should_stop` 由界面提供（用户点「停止」时返回 True）。

    `click_clear=False` 是**验证跑**（只给脚本用）：走完填条件、查询、结果集校验、
    两边全选、金额对账，只是不点「清账」。此时回调里的「已清账序号」**必须是空的**
    —— 没清就是没清，标成已清账会让界面骗人。

    `gate(刚完成的批号, 总批数)`：**每批做完之后、下一批开工之前**调用，返回
    True 才继续。界面用它在「手动档」里挂起线程、等用户点「开始下一批」
    （全程自动档就不传它）。⚠️ 第一批之前**不调** —— 那一次还有本窗口的确认框。

    `expect_fn(batch) -> (企业账合计, 银行账合计)`：**每批**的表尾期望值。
    金额配平模式一对可能有两条 SA（本金 + 利息），按 `pair.sa` 逐对累加会漏掉利息条的
    金额、表尾必然对不上 —— 所以由页面自己算（见 `PairPage.batch_expect`）。
    """
    total = len(batches)
    done = []
    for i, batch in enumerate(batches, start=1):
        if should_stop and should_stop():
            if on_batch:
                on_batch(i, total, False, [], ["已停止：用户点了「停止」"])
            break
        if i > 1 and gate is not None and not gate(i - 1, total):
            if on_batch:
                on_batch(i - 1, total, True, [],
                         ["已停下：等待期间没有继续（点了「停止」或选了不继续）"])
            break
        tag = "第%d批_%d-%d" % (i, batch[0].index, batch[-1].index)
        res = fill_receipt_batch(batch, shot_dir=shot_dir, shot_tag=tag,
                                 click_clear=click_clear, verify=verify,
                                 payload=payload_fn(batch) if payload_fn else None,
                                 expect=expect_fn(batch) if expect_fn else None)
        indexes = [p.index for p in batch] if (res.ok and click_clear) else []
        if on_batch:
            on_batch(i, total, res.ok, indexes, res.lines())
        done.append((i, res))
        if not res.ok:
            break
    return done


def screenshot(hwnd, path, focus_rect=None):
    """截图（整窗 + 目标区域放大图），返回 (整图路径, 放大图路径)。"""
    img, note = wincap.capture_window(hwnd, path=path)
    if not img:
        return "", ""
    zoom = ""
    if focus_rect:
        wr = uia.window_rect(hwnd)
        box = (int(focus_rect[0] - wr[0]) - 80, int(focus_rect[1] - wr[1]) - 120,
               int(focus_rect[0] + focus_rect[2] - wr[0]) + 80,
               int(focus_rect[1] + focus_rect[3] - wr[1]) + 120)
        box = (max(0, box[0]), max(0, box[1]),
               min(img.width, box[2]), min(img.height, box[3]))
        if box[2] > box[0] and box[3] > box[1]:
            zoom = path.replace(".png", "_局部.png")
            img.crop(box).save(zoom)
    return path, zoom
