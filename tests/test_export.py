"""导出回归测试：把导出的 xlsx 读回来，逐项校验表结构、填色、冻结、筛选、格式。

用法：
    D:/python.exe tests/test_export.py

只用真实源文件跑，导出到临时目录，跑完自动清理。
"""
import hashlib
import os
import shutil
import sys
import tempfile
from decimal import Decimal

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

WORKSPACE = os.path.dirname(ROOT)
SOURCE = os.environ.get("QZ_XLSX", os.path.join(WORKSPACE, "清账管理全部导出.xlsx"))

from openpyxl import load_workbook  # noqa: E402

import engine  # noqa: E402
import report_export as rx  # noqa: E402

SHEETS = ["汇总", "配对总览", "分组总览", "原始数据_带配对标记", "未匹配清单", "全部凭证_矩阵视图"]
PROCESSED = set(range(1, 12))

FAILURES = []
_result = None
_exported = None
_workdir = None


def result():
    global _result
    if _result is None:
        _result = engine.analyze(SOURCE)
    return _result


def exported():
    global _exported, _workdir
    if _exported is None:
        _workdir = tempfile.mkdtemp(prefix="qz_export_")
        path = os.path.join(_workdir, "out.xlsx")
        rx.export(result(), path, processed=PROCESSED)
        _exported = path
    return _exported


def check(name, cond, detail=""):
    print(("  [OK] " if cond else "  [!!] ") + name + (f"  → {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(f"{name}: {detail}")


def color6(cell):
    rgb = cell.fill.start_color.rgb if cell.fill and cell.fill.start_color else None
    return (rgb or "")[-6:].upper()


def read_blocks(ws, headers, start_row=4):
    """把「一块占多行」的表读成块：返回 `[(块首行号, [块内每一行的值列表]), ...]`。

    认块首靠**块首行那条加粗上边框**——副行里只有 SA 凭证号，从值上分不出块的边界。
    """
    ncols = len(headers)
    blocks, cur = [], None
    for row in range(start_row, ws.max_row + 1):
        values = [ws.cell(row=row, column=c + 1).value for c in range(ncols)]
        if ws.cell(row=row, column=1).border.top.style == "medium":
            if cur is not None:
                blocks.append(cur)
            cur = [row, [values]]
        elif cur is not None:
            cur[1].append(values)
    if cur is not None:
        blocks.append(cur)
    return blocks


def col_values(block, headers, name):
    """块内某一列每一行的值（按行序）。"""
    i = headers.index(name)
    return [row[i] for row in block[1]]


def sheet_fingerprint(ws):
    """某张表的「值 + 填色」指纹（用于确定性比对，不含生成时间）。"""
    parts = []
    for row in ws.iter_rows():
        for c in row:
            parts.append(f"{c.coordinate}={c.value!r}/{color6(c)}")
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()


def main():
    if not os.path.isfile(SOURCE):
        print(f"跳过：未找到源文件 {SOURCE}")
        return 0
    r = result()
    path = exported()
    wb = load_workbook(path)

    print("A. 表结构（块 ≠ 行：只拆 SA 凭证号那一个单元格，一块占 SA 条数行）")
    check("六张表齐全且顺序正确", wb.sheetnames == SHEETS, str(wb.sheetnames))
    pairs_ws = wb["配对总览"]
    group_ws = wb["分组总览"]
    raw_ws = wb["原始数据_带配对标记"]
    unm_ws = wb["未匹配清单"]
    summary_ws = wb["汇总"]

    pair_blocks = read_blocks(pairs_ws, rx.PAIR_HEADERS)
    group_blocks = read_blocks(group_ws, rx.GROUP_HEADERS)
    # 「配对总览」按屏聚合输出（同一编号的对必须连在一起，配色才守得住「相邻编号不同色」），
    # 所以表里块的顺序 = 屏序 + 屏内配对序，**不再等于 r.pairs 的顺序**。
    ordered_pairs = [p for s in r.screens for p in s.pairs]
    exp_pairs = sum(len([x for x in p.sa_copy_text().split("\n") if x]) for p in r.pairs)
    exp_screens = sum(len([x for x in s.sa_copy_text().split("\n") if x]) for s in r.screens)

    check(f"配对总览块数 = {len(r.pairs)} 对",
          len(pair_blocks) == len(r.pairs), str(len(pair_blocks)))
    check(f"分组总览块数 = {len(r.screens)} 屏",
          len(group_blocks) == len(r.screens), str(len(group_blocks)))
    check(f"配对总览数据行 = {exp_pairs}（各对 SA 条数之和）",
          pairs_ws.max_row - 3 == exp_pairs, str(pairs_ws.max_row - 3))
    check(f"分组总览数据行 = {exp_screens}（各屏 SA 条数之和）",
          group_ws.max_row - 3 == exp_screens, str(group_ws.max_row - 3))
    check("原始数据 = 2308 行 + 标题/表头 3 行",
          raw_ws.max_row - 3 == len(r.sa) + len(r.zr), str(raw_ws.max_row - 3))
    check(f"未匹配清单 = {len(r.unmatched_sa) + len(r.unmatched_zr)} 行",
          unm_ws.max_row - 3 == len(r.unmatched_sa) + len(r.unmatched_zr),
          str(unm_ws.max_row - 3))

    print("\nB. 表头与视觉规范")
    head_cell = pairs_ws.cell(row=3, column=1)
    check("表头底色 = 品牌蓝 0052D9", color6(head_cell) == rx.BRAND, color6(head_cell))
    check("表头白字加粗",
          head_cell.font.color and head_cell.font.color.rgb[-6:].upper() == "FFFFFF"
          and head_cell.font.bold)
    for ws, name in ((pairs_ws, "配对总览"), (group_ws, "分组总览"),
                     (raw_ws, "原始数据"), (unm_ws, "未匹配清单")):
        check(f"{name} 已冻结窗格", ws.freeze_panes is not None, str(ws.freeze_panes))
        check(f"{name} 已设自动筛选", bool(ws.auto_filter.ref), str(ws.auto_filter.ref))

    print("\nC. 同一屏的行同色、不同屏不同色")
    # EXTRA_HEADERS 的第一列就是「屏号」
    idx_col = len(r.headers) + 1
    by_screen = {}
    gray_rows = 0
    for row in range(4, raw_ws.max_row + 1):
        seq = raw_ws.cell(row=row, column=idx_col).value
        cell_color = color6(raw_ws.cell(row=row, column=1))
        if seq:
            by_screen.setdefault(seq, set()).add(cell_color)
        elif cell_color == rx.UNMATCHED_BG:
            gray_rows += 1
    check("每个屏号只对应一种底纹",
          all(len(v) == 1 for v in by_screen.values()),
          str({k: v for k, v in by_screen.items() if len(v) > 1}))
    check("屏号覆盖了全部配对涉及的屏",
          len(by_screen) == len({r.screen_of(p.index).order for p in r.pairs}),
          f"{len(by_screen)}")
    used_colors = {list(v)[0] for v in by_screen.values()}
    check("不同屏之间出现多种颜色（循环 6 色）", len(used_colors) >= 3, str(sorted(used_colors)))
    check("同一编号屏的多对共用一种颜色（新语义）",
          all(len(v) == 1 for k, v in by_screen.items()))
    check("未匹配行全部为灰色底", gray_rows == len(r.unmatched_sa) + len(r.unmatched_zr),
          f"实际 {gray_rows}")

    print("\nD. 只拆 SA 凭证号一个单元格：副行只留凭证号，其余列不动")
    sa_i = rx.PAIR_HEADERS.index("SA凭证号_粘贴")
    bad_lines, dirty = [], []
    for block, pair in zip(pair_blocks, ordered_pairs):
        want = [x for x in pair.sa_copy_text().split("\n") if x]
        got = col_values(block, rx.PAIR_HEADERS, "SA凭证号_粘贴")
        if got != want:
            bad_lines.append((pair.index, want[:2], got[:2]))
        # 副行：除 SA 凭证号外，其余列必须全空（这就是「其他单元格不变」）
        for row in block[1][1:]:
            if any(row[c] not in (None, "")
                   for c in range(len(rx.PAIR_HEADERS)) if c != sa_i):
                dirty.append(pair.index)
                break
    check("每块的 SA 凭证号逐行 = 该对凭证号序列", not bad_lines, str(bad_lines[:3]))
    check("副行除 SA 凭证号外全部留空", not dirty, str(dirty[:5]))
    multi = [x for b in pair_blocks for row in b[1] if "\n" in str(row[sa_i] or "")]
    check("SA 列没有任何单元格含换行（彻底拆开）", not multi, str(multi[:3]))
    check("ZR金额 每块首行都有值",
          all(b[1][0][rx.PAIR_HEADERS.index("ZR金额")] is not None for b in pair_blocks))

    print("\nE. 金额与差异（从块首行读）")
    diff_i = rx.PAIR_HEADERS.index("差异")
    bad_diff = []
    for block, pair in zip(pair_blocks, ordered_pairs):
        got = float(block[1][0][diff_i] or 0)
        if abs(float(pair.diff()) - got) > 0.005:
            bad_diff.append((pair.index, float(pair.diff()), got))
    check("每对差异列与引擎一致", not bad_diff, str(bad_diff[:5]))

    strict_bad = [p.index for block, p in zip(pair_blocks, ordered_pairs)
                  if p.confidence.value == "strict"
                  and abs(float(block[1][0][diff_i] or 0)) > 0.005]
    check("高可信对的差异全为 0", not strict_bad, str(strict_bad[:5]))

    print("\nF. 汇总与处理进度")
    labels = [summary_ws.cell(row=i, column=1).value for i in range(3, summary_ws.max_row + 1)]
    values = [summary_ws.cell(row=i, column=2).value for i in range(3, summary_ws.max_row + 1)]
    row_map = dict(zip(labels, values))
    def num(label):
        """取值并转 float。⚠️ 不能写 `v or 默认值`——差异恰好为 0 时会被当缺失。"""
        v = row_map.get(label)
        return None if v is None else float(v)

    def conf_diff(name):
        return float(sum((p.diff() for p in r.pairs if p.confidence.value == name), Decimal("0")))

    check("汇总含配对总数", row_map.get("配对总数") == len(r.pairs), str(row_map.get("配对总数")))
    check("汇总含屏数合计 = 181", row_map.get("屏数合计") == len(r.screens),
          str(row_map.get("屏数合计")))
    check("汇总含编号屏 / 保证金屏拆分（+ 需核对屏）",
          row_map.get("　编号屏（一屏 = 一个编号）") == 151
          and row_map.get("　保证金同额屏（按银行账金额归拢）") == 26
          and row_map.get("　需核对屏（银行账文本重复，需人工核对）") == 1,
          f"{row_map.get('　编号屏（一屏 = 一个编号）')} / "
          f"{row_map.get('　保证金同额屏（按银行账金额归拢）')} / "
          f"{row_map.get('　需核对屏（银行账文本重复，需人工核对）')}")
    check("汇总含已处理（对/屏 双口径）",
          row_map.get("已处理 对") == len(PROCESSED)
          and isinstance(row_map.get("已处理 屏"), int),
          f"对 {row_map.get('已处理 对')} / 屏 {row_map.get('已处理 屏')}")
    check("汇总·高可信差异合计 = 0",
          num("高可信对 差异合计（应为 0.00）") is not None
          and abs(num("高可信对 差异合计（应为 0.00）")) < 0.005,
          str(row_map.get("高可信对 差异合计（应为 0.00）")))
    check("汇总·保证金对差异合计 = 0",
          num("保证金同额对 差异合计（应为 0.00）") is not None
          and abs(num("保证金同额对 差异合计（应为 0.00）")) < 0.005,
          str(row_map.get("保证金同额对 差异合计（应为 0.00）")))
    check("汇总·仅本金差异合计与引擎一致",
          num("低可信·仅本金 差异合计") is not None
          and abs(num("低可信·仅本金 差异合计") - conf_diff("loose")) < 0.005,
          str(row_map.get("低可信·仅本金 差异合计")))
    check("配平状态=已配平",
          "配平" in str(row_map.get("配平状态") or ""), str(row_map.get("配平状态")))
    done_i = rx.PAIR_HEADERS.index("处理状态")
    done_count = sum(1 for b in pair_blocks if pieces_str(b[1][0][done_i]))
    check("配对总览里「已处理」块数 = 11", done_count == len(PROCESSED), str(done_count))

    print("\nF2. 配色与块边界：同一编号一种底色、相邻编号必不同色（两张表都守）")

    # 「需核对」屏的对（银行账文本重复，见 engine.split_text_risky）统一用 DUP_FILL 浅橙，
    # 不参与"同编号同色"的审计 —— 它们本来就跨编号组抽出来的。
    dup_idx = {p.index for s in r.screens if s.is_dup for p in s.pairs}

    def color_audit(ws, headers, blocks, key_name, label, skip_idx=frozenset()):
        key_i = headers.index(key_name)
        idx_i = headers.index("序号") if "序号" in headers else None
        by_key, seq, last = {}, [], None
        for row in range(4, ws.max_row + 1):
            k = ws.cell(row=row, column=key_i + 1).value
            if not k:
                continue                     # 副行（只有 SA 凭证号），跳过
            if idx_i is not None and ws.cell(row=row, column=idx_i + 1).value in skip_idx:
                continue                     # 需核对的对：统一浅橙，不参与本审计
            c = color6(ws.cell(row=row, column=1))
            by_key.setdefault(k, set()).add(c)
            if k != last:
                seq.append((c, k))
                last = k
        # 「—」是低可信对没有编号时的占位符，多个不同屏共用它，不算「同一编号」
        multi = [k for k, v in by_key.items() if len(v) > 1 and k != "—"]
        adj = [seq[i][1] for i in range(len(seq) - 1) if seq[i][0] == seq[i + 1][0]]
        check(f"{label}：同一编号只有一种底色", not multi, str(multi[:3]))
        check(f"{label}：相邻编号底色必不同", not adj, str(adj[:3]))
        check(f"{label}：每块块内同色",
              all(len({color6(ws.cell(row=b[0] + k, column=1))
                       for k in range(len(b[1]))}) == 1 for b in blocks))

    color_audit(pairs_ws, rx.PAIR_HEADERS, pair_blocks, "编号", "配对总览",
                skip_idx=dup_idx)
    color_audit(group_ws, rx.GROUP_HEADERS, group_blocks, "编号/金额", "分组总览")
    check("DUP_FILL 与 6 色循环都不同（否则认不出「需核对」）",
          rx.DUP_FILL not in rx.PAIR_CYCLE, rx.DUP_FILL)
    dup_rows = [row for row in range(4, pairs_ws.max_row + 1)
                if pairs_ws.cell(row=row, column=1).value in dup_idx]
    check("配对总览：需核对的对（%d 行）统一浅橙" % len(dup_rows),
          bool(dup_rows)
          and all(color6(pairs_ws.cell(row=row, column=1)) == rx.DUP_FILL
                  for row in dup_rows))
    gi0 = {name: i for i, name in enumerate(rx.GROUP_HEADERS)}
    dup_block = next((b for b in group_blocks
                      if b[1][0][gi0["编号/金额"]] == "文本重复"), None)
    check("分组总览：需核对屏整块浅橙 + 类型列写「需核对」",
          dup_block is not None
          and color6(group_ws.cell(row=dup_block[0], column=1)) == rx.DUP_FILL
          and dup_block[1][0][gi0["类型"]] == "需核对",
          str(dup_block[1][0][:3]) if dup_block else "没有需核对块")
    check("两张表的块首行都有加粗上边框、副行都没有",
          all(ws.cell(row=b[0], column=1).border.top.style == "medium"
              and all(ws.cell(row=b[0] + k, column=1).border.top.style != "medium"
                      for k in range(1, len(b[1])))
              for ws, blocks in ((pairs_ws, pair_blocks), (group_ws, group_blocks))
              for b in blocks))
    check("分组总览表头底色 = 品牌蓝", color6(group_ws.cell(row=3, column=1)) == rx.BRAND)

    print("\nF3. 分组总览的块内容")
    gi = {name: i for i, name in enumerate(rx.GROUP_HEADERS)}
    check("块首行屏号依次为 1..181",
          [b[1][0][gi["屏号"]] for b in group_blocks] == list(range(1, len(r.screens) + 1)),
          str([b[1][0][gi["屏号"]] for b in group_blocks][:5]))
    bad_screen = []
    for block, screen in zip(group_blocks, r.screens):
        if col_values(block, rx.GROUP_HEADERS, "SA凭证号_粘贴") != \
                [x for x in screen.sa_copy_text().split("\n") if x]:
            bad_screen.append(screen.order)
        if block[1][0][gi["配对数"]] != screen.pair_count:
            bad_screen.append(screen.order)
        for row in block[1][1:]:
            if any(row[c] not in (None, "") for c in range(len(rx.GROUP_HEADERS))
                   if c != gi["SA凭证号_粘贴"]):
                bad_screen.append(screen.order)
                break
    check("每屏：SA 列逐行拆开 + 配对数正确 + 副行只留凭证号",
          not bad_screen, str(bad_screen[:5]))
    big_code = next(s for s in r.screens if s.code == "2026-D-F-A23279")
    bc = next(b for b in group_blocks if b[1][0][gi["屏号"]] == big_code.order)
    check("最大编号屏：块占 48 行（= SA 条数），首行 ZR金额_粘贴 仍是格内多行",
          len(bc[1]) == 48
          and len(col_values(bc, rx.GROUP_HEADERS, "SA凭证号_粘贴")) == 48
          and "\n" in str(bc[1][0][gi["ZR金额_粘贴"]])
          and all(row[gi["ZR金额_粘贴"]] in (None, "") for row in bc[1][1:]),
          f"块 {len(bc[1])} 行")

    print("\nG. 确定性")
    second = os.path.join(_workdir, "out2.xlsx")
    rx.export(result(), second, processed=PROCESSED)
    wb2 = load_workbook(second)
    same = all(sheet_fingerprint(wb[s]) == sheet_fingerprint(wb2[s])
               for s in SHEETS if s != "汇总")
    check("两次导出的值+填色指纹一致（汇总表除外，含时间戳）", same)

    wb.close()
    wb2.close()
    print("\n" + "=" * 60)
    if FAILURES:
        print(f"失败 {len(FAILURES)} 项：")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


def pieces_str(value):
    return bool(value and str(value).strip())


if __name__ == "__main__":
    try:
        code = main()
    finally:
        if _workdir and os.path.isdir(_workdir):
            shutil.rmtree(_workdir, ignore_errors=True)
    sys.exit(code)
