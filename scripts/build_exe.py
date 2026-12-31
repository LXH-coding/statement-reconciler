"""PyInstaller 一键打包：产出**单文件 exe**（没有附带文件）。

两个产物（同一份代码，两个入口）：
1. 老程序（默认）   入口 src/main.py      → 对账单清账匹配_v1.0.0.exe
2. 自动填单版       入口 src/main_auto.py → 对账单清账匹配_自动填单_v<版本>.exe
   （版本只由 src/version.py 决定，这里不写死）
   （多出「自动填写查询」「对准网页」两个按钮；`--auto` 选择）

流程：
1. PyInstaller `--onefile` + `--windowed`
2. 把 System32 的新版 VC 运行库显式打进包（`--add-binary`）
   —— onefile 下所有依赖都压进 exe 内部，构建后没有落盘目录可覆盖，
   所以只能在构建期把 CRT 塞进去。开发机上 python.exe 同目录可能被别的软件
   塞入旧版运行库，PyInstaller 收集依赖时会把它带进包，导致目标机 WinError 1114。
3. 把单个 exe 复制到 results/

程序名与版本号取自 `src/version.py`（唯一来源）。

用法：D:/python.exe scripts/build_exe.py [--auto]
"""
import argparse
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
ICON = os.path.join(ROOT, "assets", "app.ico")
# 输出目录可覆盖：agent 沙箱对「单轮删除 >50 个文件」会拦截，
# PyInstaller 清理已存在的 dist/ 或 workpath 时会触发，指向全新空目录即可完全避免。
DIST = os.environ.get("QZ_DISTPATH") or os.path.join(ROOT, "dist")
BUILD = os.environ.get("QZ_WORKPATH") or os.path.join(ROOT, "build")
RESULTS = os.path.join(ROOT, "results")

sys.path.insert(0, SRC)
from version import APP_NAME as BASE_NAME             # noqa: E402
from version import DISPLAY_NAME, FULL_NAME, VERSION  # noqa: E402

# 同目录辅助脚本（打包/冒烟前后清理残留实例）
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import kill_residual  # noqa: E402

CRT_DLLS = ("msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll",
            "vcruntime140.dll", "vcruntime140_1.dll", "concrt140.dll")

# 本工具只需要 PySide6 + openpyxl。**显式排除**「课酬支付信息核对」项目带进来的
# OCR/PDF 全家桶——那些包体积大、启动慢，本程序一行都用不到。
EXCLUDES = ("onnxruntime", "rapidocr_onnxruntime", "cv2", "numpy",
            "pymupdf", "fitz", "pdfplumber", "pandas", "scipy", "matplotlib")


def run_pyinstaller(product_name, entry):
    # 图标缺失直接报错，不静默跳过：悄悄产出一个没图标的 exe 等于把问题还回去
    if not os.path.isfile(ICON) or os.path.getsize(ICON) == 0:
        raise RuntimeError(f"缺少应用图标 {ICON}\n先运行：D:/python.exe scripts/make_icon.py")

    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--onefile", "--windowed", "--name", product_name,
        "--icon", ICON,
        # 运行时 QIcon 要读它；onefile 下会被解包到 sys._MEIPASS/assets/
        "--add-data", f"{ICON}{os.pathsep}assets",
        "--distpath", DIST, "--workpath", BUILD, "--specpath", BUILD,
    ]
    for mod in EXCLUDES:
        cmd += ["--exclude-module", mod]

    # CRT 成套打进包（替代 onedir 时代的「构建后覆盖 dist 内的 DLL」）
    sys32 = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32")
    packed = 0
    for name in CRT_DLLS:
        src = os.path.join(sys32, name)
        if os.path.isfile(src):
            cmd += ["--add-binary", f"{src}{os.pathsep}."]
            packed += 1
        else:
            print(f"  ⚠ 缺少 {src}，跳过该运行库")
    print(f"CRT：将把 System32 的 {packed} 个运行库打进包")

    cmd.append(entry)
    print(">>", " ".join(cmd))
    subprocess.check_call(cmd)


def cleanup_residual():
    """打包前清掉残留实例，避免覆盖 exe 时 Device or resource busy。"""
    print("\n[清理残留实例]")
    stats = kill_residual.cleanup(pattern=BASE_NAME, interactive=False, force=False)
    if stats["visible_skipped"]:
        raise RuntimeError(
            f"发现 {stats['visible_skipped']} 个可见的本程序窗口，请先手动关闭后再打包。"
        )
    if stats["errors"]:
        raise RuntimeError("结束残留进程时出错，见上文")
    if stats["hidden_killed"]:
        print(f"已结束 {stats['hidden_killed']} 个无窗口残留进程")
    else:
        print("无残留进程")


def copy_to_results(product_name):
    """onefile 的产物就是一个 exe，直接复制到 results/。"""
    built = os.path.join(DIST, f"{product_name}.exe")
    if not os.path.isfile(built):
        raise RuntimeError(f"打包脚本没有产出预期的单文件：{built}\n"
                           f"（dist 下实际有：{os.listdir(DIST) if os.path.isdir(DIST) else '目录不存在'}）")
    os.makedirs(RESULTS, exist_ok=True)
    out = os.path.join(RESULTS, f"{product_name}.exe")
    shutil.copy2(built, out)
    print(f"单文件产物：{out}  ({os.path.getsize(out) / 1048576:.0f} MB)")
    print("提示：单文件版每次启动会先把自己解压到 %TEMP%，首启需等几秒（正常现象）")
    return out


def main():
    ap = argparse.ArgumentParser(description="打包单文件 exe")
    ap.add_argument("--auto", action="store_true",
                    help="打自动填单版（对账单清账匹配_自动填单_v<版本>.exe，版本见 src/version.py）；"
                         "默认打老程序（对账单清账匹配_v1.0.0.exe）")
    args = ap.parse_args()

    if args.auto:
        from version import AUTO_DISPLAY_NAME, AUTO_FULL_NAME, AUTO_VERSION
        product, display = AUTO_FULL_NAME, AUTO_DISPLAY_NAME
        entry = os.path.join(SRC, "main_auto.py")
    else:
        product, display = FULL_NAME, DISPLAY_NAME
        entry = os.path.join(SRC, "main.py")

    print(f"打包 {display}（产物名 {product}，程序名 {BASE_NAME}，入口 {os.path.basename(entry)}）")
    cleanup_residual()
    run_pyinstaller(product, entry)
    copy_to_results(product)
    print("打包完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
