# -*- coding: utf-8 -*-
"""应用模式：同一份程序、多套业务口径，顶栏可切。

- 公诚咨询对账清账（`gongcheng`）：按项目编号分屏，SA 凭证号 ↔ ZR 金额
- 收款对账清账一对一（`receipt`）
- 收款对账清账多对一（`receipt_m2o`）：多条 SA 正额合计 ↔ 一条 ZR 负额：SA 正额 ↔ ZR 同额负数 + 收款对象名
- 资金归集对账清账（`pooling`）：同额**正负相反**（SA 负↔归集、SA 正↔下拨）

后三个（含金额配平）合称「配对模式」：界面同一份（`pair_page.PairPage`）、
网页流程同一份（`webauto.session.fill_receipt_batch`），**只有引擎不同**。

2026-10-19 用户要求**暂时隐藏公诚咨询模式**（代码保留，随时可恢复）：
把 `MODE_GONGCHENG` 从 `HIDDEN_MODES` 里拿掉即可重新出现在顶栏下拉框中。

模式只影响三件事：读表后跑哪个引擎、显示哪个页面、两侧往网页里填什么。
"""

MODE_GONGCHENG = "gongcheng"
MODE_RECEIPT = "receipt"
MODE_RECEIPT_M2O = "receipt_m2o"
MODE_POOLING = "pooling"
MODE_BALANCE = "balance"
MODE_TAX = "tax"
MODE_MARGIN = "margin"          # 保证金匹配模式（2026-12-28 用户要求）
MODE_MONTHEND = "monthend"      # 月底金额配平模式（2026-12-30 用户要求：纯金额配平）

# (键, 顶栏下拉框文字)；顺序即下拉顺序
MODES = (
    (MODE_GONGCHENG, "公诚咨询对账清账"),
    (MODE_RECEIPT, "收款对账清账一对一"),
    (MODE_RECEIPT_M2O, "收款对账清账多对一"),
    (MODE_POOLING, "资金归集对账清账"),
    (MODE_BALANCE, "金额配平快捷模式"),
    (MODE_TAX, "税金对账清账"),
    (MODE_MARGIN, "保证金匹配模式"),
    (MODE_MONTHEND, "月底金额配平模式"),
)

LABELS = dict(MODES)

# 2026-10-19 用户要求：公诚咨询模式暂时从顶栏隐藏，等需要时再打开。
# 代码、页面、引擎、测试全部保留；恢复时把这一行改成 `HIDDEN_MODES = ()` 即可。
HIDDEN_MODES = (MODE_GONGCHENG,)


def combo_modes():
    """顶栏下拉框里真正显示的模式（`MODES` 去掉隐藏项）。"""
    return tuple(item for item in MODES if item[0] not in HIDDEN_MODES)


# 默认模式 = 下拉框第一项（公诚隐藏后是收款）；落盘里若是隐藏模式也会回退到这里。
DEFAULT = combo_modes()[0][0]

# 「配对模式」：左右对照 + 自动填单清账的那几个（共用页面与执行线程）
PAIR_MODES = (MODE_RECEIPT, MODE_RECEIPT_M2O, MODE_POOLING,
              MODE_BALANCE, MODE_TAX, MODE_MARGIN, MODE_MONTHEND)


def is_monthend(key) -> bool:
    """月底金额配平模式（2026-12-30）：纯按金额配平，两页「配对结果 / 未配对差异」。"""
    return key == MODE_MONTHEND


def label(key) -> str:
    return LABELS.get(key, LABELS[DEFAULT])


def is_margin(key) -> bool:
    """保证金匹配模式（2026-12-28）：三页按方向分 + 共用筛选。"""
    return key == MODE_MARGIN


def is_receipt(key) -> bool:
    return key == MODE_RECEIPT


def is_receipt_m2o(key) -> bool:
    """收款对账清账多对一（2026-10-30 加，`receipt_m2o_engine.py`）。"""
    return key == MODE_RECEIPT_M2O


def is_pooling(key) -> bool:
    return key == MODE_POOLING


def is_balance(key) -> bool:
    """金额配平快捷模式（2026-10-15 加，`balance_engine.py`）。"""
    return key == MODE_BALANCE


def is_tax(key) -> bool:
    """税金对账清账（2026-10-19 加，`tax_engine.py`，两个源文件）。"""
    return key == MODE_TAX


def is_pair_mode(key) -> bool:
    """收款 / 资金归集 / 金额配平：共用页面与执行流程，只是引擎不同。"""
    return key in PAIR_MODES


def is_visible(key) -> bool:
    """这个模式当前是否显示在顶栏下拉框里。"""
    return key in [k for k, _t in combo_modes()]
