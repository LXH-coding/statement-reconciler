# -*- coding: utf-8 -*-
"""把「一屏」整理成要填进网页的两个多行文本。

⚠️ 取值的唯一来源是 `Screen.sa_copy_text()` / `zr_copy_text()` ——
与界面上那两个「复制」按钮**完全同源**。别在这里另写一套取值逻辑，
否则"界面复制到的"和"自动填进去的"会不一致，排查起来非常痛苦。
"""
from __future__ import annotations

# 网页上那两个输入框的**标签文字**（自动对准时按标签找），以及取第几个同标签的输入框。
#
# ⚠️ 实测：这个页面是**左右两套对称的查询表单** ——
#    左半边查「企业账」（放 SA 凭证号），右半边查「银行账」（放 ZR 金额）。
#    所以「凭证编号」「金额(元)」各出现两次，必须靠 left / right 区分。
FIELD_CREDENTIAL = "凭证编号"       # 左边那个 → SA 凭证号
FIELD_TEXT = "文本"                 # 右边那个 → ZR 文本（公诚 / 收款 / 资金归集都一样）
# 旧的「金额(元)」右侧字段已弃用（2026-10-14 用户要求：公诚模式也改成填文本）
# —— 网页上「金额(元)」那个框还留着，只是本程序不再用它。
FIELD_AMOUNT = "金额(元)"
QUERY_BUTTON = "查询"

FIELDS = (FIELD_CREDENTIAL, FIELD_TEXT)

AUTO_SPEC = {
    FIELD_CREDENTIAL: ("凭证编号", "left"),
    FIELD_TEXT: (FIELD_TEXT, "right"),
}

# ⚠️ 多值的录入方式（2026-09-29 实测定稿）：走输入框旁 ▼ 的**批量录入弹窗**，
# 「批量粘贴」按**行**拆分剪贴板生成 —— 所以 payload 必须是「一条一行」。
# （曾用英文分号 `;` 连成一行塞进单行框，实测单行框不吃多值：`a;b` 只留一条。）
SEPARATOR = "\n"


def payload_of(screen):
    """返回 {角色: 要填的文本}。一条一行（set_clipboard 会统一转成 \\r\\n）。"""
    return {
        FIELD_CREDENTIAL: SEPARATOR.join(
            x for x in screen.sa_copy_text().splitlines() if x),
        FIELD_TEXT: SEPARATOR.join(
            x for x in screen.zr_text_copy_text().splitlines() if x),
    }


# --------------------------------------------------------------- 收款模式取值
# ⚠️ 收款模式的**两侧字段不一样**（2026-10-12 用户指明）：
#     左侧 企业账 → 填「凭证编号」（SA 凭证号）
#     右侧 银行账 → 填「文本」（ZR 文本）
#   这两个字段才能唯一定位到本批的那几行。
#
# 为什么左侧不能用「文本」（那天真清错一批的根因）：
#   「文本」筛选是**值集合匹配** —— 一批 10 条文本去重后只有 3 个值，
#   命中 44（快照）/34（实时）条；网页又按自己的顺序排，点表头「全选」
#   勾到的是结果页首 = 第 11、13~21 对，而不是本批的第 1-10 对。
RECEIPT_SPEC = (("left", "企业账", FIELD_CREDENTIAL),
                ("right", "银行账", FIELD_TEXT))


def pair_payload(pairs):
    """两个配对模式要填的两串文本：左侧 SA 凭证号、右侧 ZR 文本。一条一行。

    收款与资金归集**共用这一份** —— 两个模式的网页流程与字段完全一样
    （左侧「凭证编号」、右侧「文本」），只是配对规则不同，而这里只认
    `Pair.sa.voucher_no` / `.zr_text` 两个属性。

    取值只有一个来源 —— `.sa_lines()` / `.zr_lines()`
    （**与界面上两个「复制」按钮同源**，别在这里另写一套）。用「行列表」而不是
    直接取属性，是因为金额配平模式一对可能占两行（本金条 + 利息条）。
    """
    out = []
    for pick, side, label in RECEIPT_SPEC:
        if pick == "left":
            lines = [x for p in pairs for x in p.sa_lines()]
        else:
            lines = [x for p in pairs for x in p.zr_lines()]
        out.append((pick, side, label,
                    SEPARATOR.join(x for x in lines if x)))
    return out


# 旧名（收款模式时起的）：保留别名，别让调用方逐个改
receipt_payload = pair_payload


def preview(payload, limit=3):
    """给控制台看的一行摘要，避免刷屏。"""
    out = []
    for role, text in payload.items():
        lines = [x for x in text.splitlines() if x]
        head = " / ".join(lines[:limit])
        tail = " …（共 %d 条）" % len(lines) if len(lines) > limit else ""
        out.append("   %s：%s%s" % (role, head, tail))
    return "\n".join(out)
