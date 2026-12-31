# -*- coding: utf-8 -*-
"""元素描述符：把「用户点过的那个控件」记成一个能跨进程、跨启动复用的描述，
以及回放时怎么把它重新找回来。

**记元素，不记坐标** —— 坐标会随窗口移动/缩放/页面滚动全废；描述符只在
「页面布局改了」时才失效，而那种情况本来就该重新对准。

描述符里同时存两样东西，回放时互为校验：
1. **结构**：控件类型 + ClassName + 序号（在窗口内同类元素里的位置）
2. **位置**：记录时的绝对矩形 + 记录时的窗口矩形 → 相对偏移

回放时先按结构取候选，再用相对偏移核对；对不上就报错要求重新对准，
**绝不硬点坐标**。
"""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field

from . import uia

PAGE_TOP_MARGIN = 120          # 窗口顶部往下这么多像素内算浏览器工具栏，不算网页
POS_TOLERANCE = 80             # 相对偏移的允许偏差（像素）

FILENAME = "webauto_targets.json"


def _base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def path():
    return os.path.join(_base_dir(), FILENAME)


@dataclass
class Target:
    role: str                                  # 人类可读，如 "凭证编号"
    label: str = ""                            # 页面上对应的标签文字（自动对准时记下）
    control_type: int = 0
    class_name: str = ""
    automation_id: str = ""
    name: str = ""
    ordinal: int = -1                          # 在「窗口内 + 网页区域内 + 同类型」里的序号
    rect: list = field(default_factory=list)   # 记录时的绝对矩形 [x, y, w, h]
    window_rect: list = field(default_factory=list)
    recorded_at: str = ""

    # ------------------------------------------------------------------ 记录
    @classmethod
    def capture(cls, role, element, win_rect, ordinal, label=""):
        r = element.rect or (0, 0, 0, 0)
        return cls(role=role,
                   label=label,
                   control_type=element.control_type or 0,
                   class_name=element.class_name,
                   automation_id=element.automation_id,
                   name=element.name,
                   ordinal=ordinal,
                   rect=[round(v) for v in r],
                   window_rect=[round(v) for v in win_rect],
                   recorded_at=time.strftime("%Y-%m-%d %H:%M:%S"))

    @property
    def rel_center(self):
        """记录时，元素中心相对窗口左上角的偏移。"""
        if len(self.rect) < 4 or len(self.window_rect) < 4:
            return None
        return (self.rect[0] + self.rect[2] / 2 - self.window_rect[0],
                self.rect[1] + self.rect[3] / 2 - self.window_rect[1])

    def expected_rect(self, win_rect):
        if len(self.rect) < 4 or len(self.window_rect) < 4:
            return None
        dx = win_rect[0] - self.window_rect[0]
        dy = win_rect[1] - self.window_rect[1]
        return (self.rect[0] + dx, self.rect[1] + dy, self.rect[2], self.rect[3])


def page_elements(window_el, control_type, win_rect):
    """窗口内、网页区域里的某类元素，按屏幕位置从上到下、从左到右排序。

    排序很关键：序号必须**确定性**，否则下次启动的序号可能对不上。
    """
    top = win_rect[1] + PAGE_TOP_MARGIN
    out = []
    for e in window_el.find_all(control_type):
        r = e.rect
        if not r or r[3] <= 0 or r[2] <= 0:
            continue
        if r[1] < top:
            continue
        if e.class_name == "OmniboxViewViews":          # 地址栏
            continue
        out.append((r, e))
    out.sort(key=lambda t: (round(t[0][1]), round(t[0][0])))
    return out


def find_ordinal(window_el, win_rect, element):
    """给定元素，算出它在同类元素里的序号。"""
    r = element.rect or (0, 0, 0, 0)
    for i, (cr, ce) in enumerate(page_elements(window_el, element.control_type or 0, win_rect)):
        if abs(cr[0] - r[0]) < 2 and abs(cr[1] - r[1]) < 2:
            return i
    return -1


# ---------------------------------------------------------------------- 找窗口
# ⚠️ 指纹要用**这个页面独有**的按钮。只用「查询」是不行的 ——
# 实测：同一套系统里别的页面（「派单池」）也有「查询」按钮，会被误选中。
DISTINCTIVE_BUTTONS = ("清账", "部分清账", "自动清账")
PROBE_BUTTON = "查询"
PROBE_CLASS = "el-input__inner"


def find_page_window(uia_api, needle=None, distinctive=DISTINCTIVE_BUTTONS,
                     probe_button=PROBE_BUTTON, probe_class=PROBE_CLASS):
    """**按页面内容**认出目标浏览器窗口，而不是按标题。

    标题会跟着用户当前页签变（实测踩过：用户切了页签后标题里就搜不到目标站点了，
    脚本当场失效）。但页面内容不会变。

    指纹分两级，缺一不可：
      必需 `distinctive` 里的按钮 —— 这是本页独有的，别的页面冒充不了
      加分 `probe_button`（查询）与 `probe_class`（前端框架的输入框 class）

    返回 (hwnd, window_element, notes)；找不到返回 (None, None, notes)。
    """
    notes = []
    best = None
    for hwnd, _cls, title in uia.top_level_windows(uia.CHROMIUM_CLASS_PREFIX):
        el = uia_api.window_from_hwnd(hwnd)
        if el is None:
            continue
        wr = uia.window_rect(hwnd)
        try:
            names = {e.name.strip() for _r, e in page_elements(el, uia.CT_BUTTON, wr)
                     if e.name.strip()}
            classes = {e.class_name for _r, e in page_elements(el, uia.CT_EDIT, wr)}
        except Exception as exc:                              # noqa: BLE001
            notes.append("  %s → 读内容失败：%s" % (title[:40], exc))
            continue
        hits = [b for b in distinctive if b in names]
        score = 0
        if hits:
            score += 3 + len(hits)
        if probe_button in names:
            score += 2
        if probe_class in classes:
            score += 1
        notes.append("  %s → 按钮%d个，输入框%d个；独有按钮 %s%s"
                     % (title[:38], len(names), len(classes),
                        hits or "无",
                        "，得分%d" % score if score else ""))
        if hits and (best is None or score > best[0]):
            best = (score, hwnd, el, title)

    if best:
        return best[1], best[2], notes

    # 兜底：退回按标题找
    if needle:
        for hwnd, _cls, title in uia.top_level_windows(uia.CHROMIUM_CLASS_PREFIX):
            if needle in title:
                notes.append("  改按标题命中：%s" % title[:40])
                return hwnd, uia_api.window_from_hwnd(hwnd), notes
    return None, None, notes


def element_at_point(window_el, control_type, point, win_rect):
    """枚举 + 取「矩形包含该点」的那个元素（多个包含时取最小的）。

    ⚠️ 校准**不能**用 `ElementFromPoint`：它返回的是**最上面那个节点**，
    常常是输入框内部的子节点（实测到过位置对得上、但 class 与源元素不一致）。
    枚举 + 包含判断由我们完全控制，且复用与回放**同一套**枚举顺序，
    校准与回放必然自洽。
    """
    x, y = point
    best = None
    for r, e in page_elements(window_el, control_type, win_rect):
        if r[0] <= x <= r[0] + r[2] and r[1] <= y <= r[1] + r[3]:
            area = r[2] * r[3]
            if best is None or area < best[0]:
                best = (area, r, e)
    return (best[1], best[2]) if best else (None, None)


# ---------------------------------------------------------------- 自动对准
def _norm(text):
    """比较标签时统一全/半角括号与空白（页面写「金额(元)」，别处可能写「金额（元）」）。"""
    return (text or "").strip().replace("（", "(").replace("）", ")").replace(" ", "")


def label_pairs(window_el, win_rect, vertical_tol=16, max_gap=200):
    """把页面上的**表单标签**与它右边那个输入框配成对。

    返回值 `[(标签文字, 标签矩形, 输入框矩形, 输入框元素)]`。

    依据是实测出来的排版规律：标签紧贴输入框左侧（实测间距稳定在 12~13px），
    且两者垂直中心对齐。所以判定用「在标签右侧 + 垂直中心对齐 + 取最近的」。

    ⚠️ 比让用户点两下更稳：用户点偏了会记错，而这个是从页面结构推出来的，
    并且**同一次枚举**里算出来的东西拿去做回放，顺序必然自洽。
    """
    def cy(r):
        return r[1] + r[3] / 2.0

    edits = page_elements(window_el, uia.CT_EDIT, win_rect)
    out = []
    for lr, le in page_elements(window_el, uia.CT_TEXT, win_rect):
        name = (le.name or "").strip()
        if not (2 <= len(name) <= 10) or "\n" in name:
            continue
        cands = []
        for ir, ie in edits:
            if ir[0] < lr[0] + lr[2] - 4:            # 必须在标签右侧
                continue
            if abs(cy(ir) - cy(lr)) > vertical_tol:  # 必须垂直居中对齐
                continue
            gap = ir[0] - (lr[0] + lr[2])
            if gap <= max_gap:
                cands.append((gap, ir, ie))
        if not cands:
            continue
        cands.sort(key=lambda t: t[0])
        out.append((name, lr, cands[0][1], cands[0][2]))
    return out


def auto_locate(window_el, win_rect, label, pick="left"):
    """按标签文字自动定位输入框，不需要用户点击。

    `pick`：`left` 取最靠左的那个（左半边表单），`right` 取最靠右的（右半边表单）。
    实测这个页面是**左右两套对称的查询表单**（左=企业账 SA，右=银行账 ZR），
    所以同一个标签会出现两次，必须靠"第几个"来区分。
    """
    want = _norm(label)
    hit = [(lr, ir, e) for name, lr, ir, e in label_pairs(window_el, win_rect)
           if _norm(name) == want]
    if not hit:
        return None, "", "页面上没找到标签「%s」" % label
    hit.sort(key=lambda t: t[1][0])
    lr, ir, e = hit[0] if pick == "left" else hit[-1]
    side = "最靠左" if pick == "left" else "最靠右"
    return e, ("标签「%s」→ 输入框 %s（共 %d 个同标签，取%s那个）"
               % (label, tuple(round(v) for v in ir), len(hit), side)), ""


# ---------------------------------------------------------------------- 找回
def resolve(uia_api, window_el, target, win_rect):
    """把描述符还原成元素。返回 (element, note)；失败返回 (None, 原因)。"""
    cands = page_elements(window_el, target.control_type, win_rect)
    if not cands:
        return None, "这个窗口里找不到「%s」类型的元素（页面变了？窗口选错了？）" % target.role

    # 按钮之类有可读名字的，优先按名字找 —— 抗改版能力比序号强得多
    if target.name and target.control_type == uia.CT_BUTTON:
        named = [(r, e) for r, e in cands if e.name.strip() == target.name.strip()]
        if len(named) == 1:
            return named[0][1], "按名字命中「%s」" % target.name
        if len(named) > 1:
            cands = named                                # 多个同名，退回位置判断

    want = target.expected_rect(win_rect)

    if 0 <= target.ordinal < len(cands):
        r, e = cands[target.ordinal]
        if want is None or _near(r, want, POS_TOLERANCE):
            return e, "序号 %d 命中且位置吻合" % target.ordinal

    if want is not None:
        r, e = min(cands, key=lambda t: _dist(t[0], want))
        if _near(r, want, POS_TOLERANCE):
            return e, "序号对不上，但按位置找到最近的一个（偏差 %d px）" % round(_dist(r, want))
        return None, ("位置偏了 %d px（页面布局可能变了）。"
                      "请重新对准。" % round(_dist(r, want)))

    return None, "序号 %d 越界（现在只有 %d 个候选），需要重新对准" % (target.ordinal, len(cands))


def _center(r):
    return (r[0] + r[2] / 2, r[1] + r[3] / 2)


def _dist(a, b):
    ca, cb = _center(a), _center(b)
    return ((ca[0] - cb[0]) ** 2 + (ca[1] - cb[1]) ** 2) ** 0.5


def _near(a, b, tol):
    return _dist(a, b) <= tol


# ---------------------------------------------------------------------- 存储
def load_all():
    p = path()
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    for role, item in (raw.get("targets") or {}).items():
        if isinstance(item, dict):
            known = {k: v for k, v in item.items() if k in Target.__dataclass_fields__}
            out[role] = Target(**known)
    return out


def save_all(targets, window_title=""):
    payload = {
        "note": "网页元素描述。页面改版后请删掉本文件或加 --recalibrate 重新对准。",
        "window_title": window_title,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "targets": {role: asdict(t) for role, t in targets.items()},
    }
    with open(path(), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return path()
