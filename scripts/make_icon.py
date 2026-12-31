"""生成应用图标 assets/app.ico（唯一美术来源）。

为什么要脚本而不是手放一张图：同一个 .ico 要用于 **exe 嵌入图标**（PyInstaller
`--icon` 只吃真实 .ico）、**任务栏/窗口图标**（运行时 `QIcon`）。两处必须一致，
所以由同一段绘图代码生成一个多尺寸 .ico——改图标只改这里。

小尺寸（16px）是硬约束：任务栏和窗口标题栏实际就按 16px 显示，图形必须
**一眼可辨、笔画粗**。这里按 1024 画再逐尺寸 LANCZOS 降采样
（一次性从 1024 缩到 16 会丢笔画）。

用法：
    D:/python.exe scripts/make_icon.py            # 生成 assets/app.ico
    D:/python.exe scripts/make_icon.py --preview  # 输出各尺寸放大对照图，肉眼验收
"""
import os
import sys

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
ICON = os.path.join(ASSETS, "app.ico")

N = 1024                              # 工作画布（超采样）
BRAND = (0, 82, 217, 255)             # theme.BRAND #0052D9
WHITE = (255, 255, 255, 255)
GREEN = (43, 164, 113, 255)           # theme.SUCCESS #2BA471
SIZES = (16, 24, 32, 48, 64, 128, 256)
SIMPLE_UPTO = 24                      # 该尺寸及以下用简化图形


def _rounded(size=N, radius=210, fill=BRAND):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=fill)
    return img


def _check(d, x0, y0, x1, y1, x2, y2, width, fill):
    """粗对勾：折线 + 两端补圆点（line 的 joint 在小尺寸下会缺角）。"""
    d.line([(x0, y0), (x1, y1), (x2, y2)], fill=fill, width=width, joint="curve")
    r = width / 2
    for (cx, cy) in ((x0, y0), (x2, y2)):
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill)


def design(simple=False):
    """品牌蓝圆角底 + 白色粗对勾（配对成功）+ 右下角绿点（与「课酬核对工具」区分开）。

    simple=True 时去掉绿点：16/24px 下它缩成一个不足 3px 的点，只会让对勾的
    轮廓变脏。小尺寸用简化图形是图标设计的常规做法——轮廓比细节重要。
    """
    img = _rounded()
    d = ImageDraw.Draw(img)
    if not simple:
        cx, cy, r = 782, 782, 196
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=GREEN)
    _check(d, 232, 530, 424, 730, 800, 296, 132, WHITE)
    return img


def _down(img, size):
    return img.resize((size, size), Image.LANCZOS)


def make_ico(design_fn, path):
    """合成多尺寸 .ico。

    ⚠️ Pillow 存 ICO 有两处必须配合的规则（踩过一次：只写出 1 帧 16×16）：
    1. **基准图必须是最大的那一张**——它遍历 `sizes` 时会跳过 `size > 基准` 的项；
    2. `append_images` 里每张图的尺寸必须与声明完全相等，否则它会去缩放「上一张」。
    所以这里各尺寸先单独降采样，再用最大尺寸当基准保存，完全不依赖 Pillow 缩放。
    """
    base = design_fn()
    small = design_fn(simple=True) if design_fn is design else base
    frames = {s: _down(small if s <= SIMPLE_UPTO else base, s) for s in SIZES}
    biggest = max(SIZES)
    frames[biggest].save(
        path, format="ICO", sizes=[(s, s) for s in SIZES],
        append_images=[frames[s] for s in SIZES if s != biggest])
    return path


def preview(out):
    """把各尺寸放大到同一视觉大小拼一张对照图，用于判断可读性。"""
    base = design()
    small_src = design(simple=True)
    cell, pad = 170, 18
    sheet = Image.new("RGBA", (cell * len(SIZES) + pad * 2, cell + 56),
                      (255, 255, 255, 255))
    d = ImageDraw.Draw(sheet)
    for i, s in enumerate(SIZES):
        small = _down(small_src if s <= SIMPLE_UPTO else base, s)
        # 小尺寸用 NEAREST 放大，才能看出真实的糊/缺笔画（LANCZOS 会美化它）
        big = small.resize((cell - pad, cell - pad),
                           Image.NEAREST if s <= 48 else Image.LANCZOS)
        x = pad + i * cell
        sheet.paste(big, (x, 26), big)
        d.text((x, 6), f"{s}px", fill=(90, 90, 90, 255))
    sheet.save(out)
    print(f"预览已写入 {out}")
    return out


if __name__ == "__main__":
    os.makedirs(ASSETS, exist_ok=True)
    if "--preview" in sys.argv:
        preview(os.path.join(os.environ.get("TEMP", "."), "icon_preview.png"))
    else:
        make_ico(design, ICON)
        print(f"已生成 {ICON}")
        for s in SIZES:
            print(f"  含 {s}×{s}")
