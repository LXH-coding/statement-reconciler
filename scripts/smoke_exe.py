"""打包产物冒烟：启动 exe → 等到窗口真的出现 → 检查存活与日志 → 收尾清理。

为什么单独写一个脚本而不是手敲命令：
- **首启耗时**要计到「窗口标题出现」为止，而不是「进程起了」——单文件版最容易被
  误判成"卡死"的就是这一段；`tasklist` 拿到的标题可能来自 PyInstaller 自解压的
  引导进程（标题是 PyInstaller Onefile Application），不是我们真正的窗口，
  所以这里直接枚举顶层窗口按标题匹配。
- **必须收尾**：冒烟完的 exe 会滞留，后面再打一次包就会因为文件被占用而失败。

用法：
    D:/python.exe scripts/smoke_exe.py               # 默认 dist/<FULL_NAME>.exe
    D:/python.exe scripts/smoke_exe.py <exe路径>
"""
import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from version import DISPLAY_NAME, FULL_NAME          # noqa: E402

user32 = ctypes.windll.user32
EXE_NAME = f"{FULL_NAME}.exe"


def find_windows(title_sub):
    """枚举顶层窗口，返回 [(hwnd, 标题)]，只含可见且有标题的。"""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if title_sub in buf.value:
            found.append((hwnd, buf.value))
        return True

    user32.EnumWindows(callback, 0)
    return found


def _run(cmd):
    """跑一条系统命令并拿到文本输出。

    ⚠️ 中文 Windows 上 tasklist / taskkill 输出的是 GBK，必须给 `errors="replace"`，
    否则读取线程会抛 UnicodeDecodeError（而且它发生在子线程里，很容易被忽略）。
    `CREATE_NO_WINDOW` 是为了别闪一个黑框出来。
    """
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def running_pids(exe_name):
    out = _run(["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/FO", "CSV", "/NH"])
    pids = []
    for line in out.stdout.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].endswith(".exe"):
            try:
                pids.append(int(parts[1]))
            except ValueError:
                pass
    return pids


def main():
    exe = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "dist", EXE_NAME)
    if not os.path.isfile(exe):
        print(f"找不到 exe：{exe}")
        return 1
    exe_dir = os.path.dirname(os.path.abspath(exe))
    log = os.path.join(exe_dir, "error.log")

    # 进程名与期望标题都**从 exe 文件名推**：现在有两个 exe（老程序 / 自动填单版），
    # 写死哪一个都会让另一个的冒烟失败。文件名 对账单清账匹配[_自动填单]_v<版本>.exe
    # → 进程名同名，期望标题把 `_v` 换成 ` v`（与 version.py 的 DISPLAY 规则一致）。
    proc_name = os.path.basename(exe)
    title_sub = os.path.splitext(proc_name)[0].replace("_v", " v", 1)

    print(f"exe：{proc_name}  ({os.path.getsize(exe) / 1048576:.0f} MB)")
    print(f"标题期望：含「{title_sub}」")

    before = set(running_pids(proc_name))
    print("启动中…")
    t0 = time.monotonic()
    proc = subprocess.Popen([exe], cwd=exe_dir)

    title, waited = None, 0.0
    for _ in range(120):                      # 最多等 60 秒
        wins = find_windows(title_sub)
        if wins:
            title = wins[0][1]
            break
        time.sleep(0.5)
    waited = time.monotonic() - t0

    ok = True
    if title:
        print(f"✅ 窗口出现：{title!r}　首启耗时 {waited * 1000:.0f} ms")
    else:
        print(f"❌ 等了 {waited:.0f} 秒仍未出现标题含「{title_sub}」的窗口")
        # 列出同进程名相关的所有可见窗口，便于判断
        for hwnd, t in find_windows(""):
            if "PyInstaller" in t or "对账" in t:
                print(f"   候选窗口：{t!r} (hwnd={hwnd})")
        ok = False

    time.sleep(2.0)
    pids = running_pids(proc_name)
    started = sorted(set(pids) - before)      # 本次冒烟新起的进程（onefile 有两个：引导 + 应用）
    print(f"进程存活：{len(pids)} 个（{pids}），本次新增 {len(started)} 个")
    if not started:
        print("❌ 没检测到本次启动的进程")
        ok = False

    # ⚠️ 只终止**本次启动的**那些 PID，别按进程名 `taskkill /IM` 全杀：
    # 用户可能正开着同一个程序在用，按名字杀会连他的窗口一起关掉。
    print(f"收尾：终止本次启动的进程 {started} …")
    for pid in started:
        _run(["taskkill", "/F", "/PID", str(pid)])
    time.sleep(1.0)
    left = sorted(set(running_pids(proc_name)) & set(started))
    print("本次进程残留：" + ("无 ✅" if not left else f"{left} ❌"))
    ok = ok and not left

    if os.path.isfile(log):
        size = os.path.getsize(log)
        print(f"error.log：{size} 字节" + ("（空 = 无异常）✅" if size == 0 else " ⚠ 有内容，去看"))
        ok = ok and size == 0
    else:
        print("error.log：未生成（入口没跑起来？）⚠")

    mei = [d for d in os.listdir(os.environ.get("TEMP", "."))
           if d.startswith("_MEI") and os.path.isdir(os.path.join(os.environ["TEMP"], d))]
    print(f"临时解包目录残留：{len(mei)} 个（强杀时可能残留，正常退出会自动清）")

    print("\n结论：" + ("✅ 冒烟通过" if ok else "❌ 冒烟失败"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
