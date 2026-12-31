"""表格读取（xlsx / xlsm / xls / csv）：自动定位表头行，输出统一的表头 + 数据行。

沿用「课酬支付信息核对」项目里已验证的两个关键点：
1. **表头自动定位**——导出表往往第 1 行是大标题、第 2 行才是表头，不能写死行号；
2. **`_cell_to_text` 把整值 float 转 int 字符串**——否则 19 位账号/10 位凭证号会被
   表格软件存成数字，读出来变成 `1.0079E+09`、末尾补零，配对直接失效。
"""
import csv
import io
import os

import openpyxl

SUPPORTED_EXTS = (".xlsx", ".xlsm", ".xls", ".csv")

# 表头识别关键词：命中越多越像表头行。取「清账导出表」里稳定出现的列名。
HEADER_KEYWORDS = (
    "清账状态", "凭证编号", "凭证类型", "记账日期", "金额", "文本", "摘要", "凭证来源",
)

# 字段 → 列名的匹配顺序（先具体后笼统），用于把列名映射到语义字段
COLUMN_RULES = (
    ("vtype", ("凭证类型", "凭证类别", "类型")),
    ("vno", ("凭证编号", "凭证号", "编号")),
    ("amount", ("金额", "发生额")),
    ("text", ("文本", "摘要说明", "用途")),
    ("abstract", ("摘要",)),
    ("status", ("清账状态", "状态")),
    ("date", ("记账日期", "日期")),
    ("account", ("银行子账户", "子账户")),
)

_CSV_ENCODINGS = ("utf-8-sig", "gbk", "utf-8")


def _cell_to_text(value):
    """单元格 → 文本。整值 float 走 int，避免 `100005.0` / 科学计数法。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    return str(value).strip()


def _header_score(cells_text):
    """某行像「表头行」的程度：命中列名关键词的单元格数。"""
    score = 0
    for text in cells_text:
        if not text or len(text) > 15:
            continue
        if any(kw in text for kw in HEADER_KEYWORDS):
            score += 1
    return score


def _matrix_to_sheets(named_matrices, path):
    sheets = []
    for title, matrix in named_matrices:
        if not matrix:
            continue
        header_idx = None
        for i, cells in enumerate(matrix[:20]):
            if _header_score(cells) >= 3:
                header_idx = i
                break
        if header_idx is None:
            continue

        headers = matrix[header_idx]
        last = max((j for j, h in enumerate(headers) if h), default=-1)
        if last < 0:
            continue
        headers = headers[: last + 1]

        rows = []
        for i in range(header_idx + 1, len(matrix)):
            values = matrix[i][: len(headers)]
            while len(values) < len(headers):
                values.append("")
            if not any(values):
                continue
            rows.append({"row": i + 1, "values": values})
        sheets.append({"name": title, "headers": headers, "rows": rows,
                       "header_row": header_idx + 1})

    if not sheets:
        raise ValueError(
            f"{os.path.basename(path)} 中未找到有效表头（需包含 凭证类型 / 凭证编号 / 金额 等列）")
    return sheets


def _read_xlsx(path):
    wb = openpyxl.load_workbook(path, data_only=True)
    try:
        out = []
        for ws in wb.worksheets:
            matrix = [[_cell_to_text(c.value) for c in row] for row in ws.iter_rows()]
            out.append((ws.title, matrix))
        return out
    finally:
        wb.close()


def _read_xls(path):
    """老格式 .xls（BIFF），openpyxl 不支持，用 xlrd 只读。"""
    import xlrd

    book = xlrd.open_workbook(path)
    out = []
    for ws in book.sheets():
        matrix = [[_cell_to_text(ws.cell_value(r, c)) for c in range(ws.ncols)]
                  for r in range(ws.nrows)]
        out.append((ws.name, matrix))
    return out


def _read_csv(path):
    text = None
    for enc in _CSV_ENCODINGS:
        try:
            with open(path, encoding=enc) as f:
                text = f.read()
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("CSV 文件编码无法识别（已尝试 " + " / ".join(_CSV_ENCODINGS) + "）")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel
    matrix = [[_cell_to_text(c) for c in r]
              for r in csv.reader(io.StringIO(text), dialect)]
    return [(os.path.splitext(os.path.basename(path))[0], matrix)]


def read_table(path):
    """读取表格，返回 [ {"name","headers","rows":[{"row","values"}],"header_row"} ]。"""
    ext = os.path.splitext(str(path))[1].lower()
    if ext in (".xlsx", ".xlsm"):
        named = _read_xlsx(path)
    elif ext == ".xls":
        named = _read_xls(path)
    elif ext == ".csv":
        named = _read_csv(path)
    else:
        raise ValueError(f"不支持的表格格式：{ext or path}"
                         "（仅支持 .xlsx / .xlsm / .xls / .csv）")
    return _matrix_to_sheets(named, path)


def pick_columns(headers):
    """按列名把语义字段映射到列下标；找不到为 None。

    一列只归一个字段：先到先得，避免「摘要」被 text 与 abstract 同时抢走。
    """
    picked, claimed = {}, set()
    for field_name, kws in COLUMN_RULES:
        best_idx, best_len = None, -1
        for idx, header in enumerate(headers):
            if idx in claimed or not header:
                continue
            for kw in kws:
                if kw in header and len(kw) > best_len:
                    best_idx, best_len = idx, len(kw)
        picked[field_name] = best_idx
        if best_idx is not None:
            claimed.add(best_idx)
    return picked


def choose_sheet(sheets):
    """多 sheet 时选「数据行最多、且表头命中关键词最多」的那张。

    导出文件里常有「说明 / 封面 / 字典」这类小表，行数多且列名对的那张才是数据表。
    """
    def key(sh):
        return (_header_score(sh["headers"]), len(sh["rows"]))

    return max(sheets, key=key)
