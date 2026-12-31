"""文本规整与金额解析工具。"""
import re
import unicodedata
from decimal import Decimal, InvalidOperation

_SPACE_RE = re.compile(r"[\s\u3000]+")


def full_to_half(text):
    """全角字符转半角（NFKC 同时处理全角数字、字母、空格）。"""
    return unicodedata.normalize("NFKC", text or "")


def clean_text(text):
    """表格文本清洗：全角转半角、去所有空白（单元格里的空格都是噪声）。"""
    return _SPACE_RE.sub("", full_to_half(text or ""))


def one_line(text) -> str:
    """清洗成单行：网页「批量粘贴」按行拆分，文本里绝不能有换行。

    ⚠️ **唯一来源**：`receipt_engine.one_line`（配对模式的显示与取值）、
    `models.Screen.zr_text_copy_text`（公诚整屏复制）、以及各引擎里判断
    「同一文本在表里出现几次」都必须走它 —— 三处口径不一致就会出现
    "界面看到的份数"和"网页实际命中行数"对不上的怪事。
    """
    t = "" if text is None else str(text)
    for ch in ("\r", "\n", "\t"):
        t = t.replace(ch, "")
    return t.strip()


def parse_amount(text):
    """解析金额文本为 Decimal，失败返回 None。容忍千分位、货币符号、单位。

    ⚠️ 金额一律走 Decimal，不用 float：`68000.10 - 68000.00` 在 float 下
    不等于 `0.10`，配对判等会莫名其妙地失败。
    """
    cleaned = clean_text(text)
    cleaned = re.sub(r"[¥￥元,，]", "", cleaned)
    cleaned = re.sub(r"[^0-9.\-]", "", cleaned)
    if not cleaned or cleaned in {"-", ".", "-."}:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None
