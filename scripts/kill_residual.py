"""清理本程序遗留的 Windows 进程实例。

单文件 exe 点 × 收托盘或测试/冒烟中断时，经常留下没有可见窗口的后台进程，
导致覆盖 `dist/*.exe` 报 `Device or resource busy`，并让 `error.log` 保留旧内容。

用法：
    D:/python.exe scripts/kill_residual.py              # 杀掉无窗口的残留，列出可见窗口并询问
    D:/python.exe scripts/kill_residual.py --dry-run    # 只列出不杀
    D:/python.exe scripts/kill_residual.py --force      # 全部杀掉（含可见窗口），用于自动化

匹配依据：窗口标题包含程序名 `BASE_NAME`（`src/version.py` 里的 `APP_NAME`）。
"""
import argparse
import ctypes
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from version import APP_NAME as BASE_NAME  # noqa: E402

USER32 = ctypes.windll.user32


def _iter_windows():
    """产出 (hwnd, title, pid, visible)。"""
    results = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def enum_cb(hwnd, _):
        if not USER32.IsWindow(hwnd):
            return True
        # 只关心有标题的顶层窗口
        title_buf = ctypes.create_unicode_buffer(512)
        length = USER32.GetWindowTextW(hwnd, title_buf, 512)
        if length <= 0:
            return True
        pid = ctypes.c_ulong(0)
        USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        visible = bool(USER32.IsWindowVisible(hwnd))
        results.append((hwnd, title_buf.value, pid.value, visible))
        return True

    USER32.EnumWindows(enum_cb, 0)
    return results


def find_residual(pattern=None, skip_self=True):
    """返回去重后的 [(pid, title, visible), ...]。"""
    if pattern is None:
        pattern = BASE_NAME
    self_pid = os.getpid() if skip_self else -1
    seen = set()
    out = []
    for _hwnd, title, pid, visible in _iter_windows():
        if pid == self_pid:
            continue
        if pattern not in title:
            continue
        if pid in seen:
            continue
        seen.add(pid)
        out.append((pid, title, visible))
    return out


def kill_pid(pid, force=False):
    """先用 taskkill /T  gracefully，失败再 /F。"""
    flags = "/T" + (" /F" if force else "")
    cmd = f"taskkill /PID {pid} {flags}"
    try:
        subprocess.run(cmd, shell=True, check=True,
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return True, ""
    except subprocess.CalledProcessError as e:
        return False, e.stderr.decode("gbk", errors="ignore") if e.stderr else str(e)


def cleanup(pattern=None, interactive=True, force=False):
    """
    执行清理。返回统计 dict：hidden_killed, visible_killed, visible_skipped, errors。
    - interactive=True + force=False：无窗口的立即杀；可见窗口列出来问用户。
    - force=True：不管是否可见都杀。
    """
    residuals = find_residual(pattern)
    stats = {"hidden_killed": 0, "visible_killed": 0, "visible_skipped": 0, "errors": []}
    if not residuals:
        print("没有发现残留进程")
        return stats

    hidden = [(pid, title) for pid, title, visible in residuals if not visible]
    visible = [(pid, title) for pid, title, visible in residuals if visible]

    print(f"发现 {len(residuals)} 个标题含「{pattern or BASE_NAME}」的进程：")
    print(f"  无窗口（将清理）: {len(hidden)}")
    for pid, title in hidden:
        print(f"    PID {pid:6}  {title}")
    if visible:
        print(f"  可见窗口（需谨慎）: {len(visible)}")
        for pid, title in visible:
            print(f"    PID {pid:6}  {title}")

    # 先杀无窗口的（onefile exe 对 graceful 终止不敏感，默认强制结束）
    for pid, title in hidden:
        ok, err = kill_pid(pid, force=True)
        if ok:
            stats["hidden_killed"] += 1
            print(f"  已结束 PID {pid}（{title}）")
        else:
            stats["errors"].append((pid, err))
            print(f"  ❌ 结束 PID {pid} 失败：{err}")

    # 可见窗口
    if visible and not force:
        if interactive:
            try:
                ans = input(f"\n是否要结束上述 {len(visible)} 个可见窗口？[y/N] ").strip().lower()
            except EOFError:
                ans = "n"
        else:
            ans = "n"
        if ans in ("y", "yes"):
            for pid, title in visible:
                ok, err = kill_pid(pid, force=True)
                if ok:
                    stats["visible_killed"] += 1
                    print(f"  已结束 PID {pid}（{title}）")
                else:
                    stats["errors"].append((pid, err))
                    print(f"  ❌ 结束 PID {pid} 失败：{err}")
        else:
            stats["visible_skipped"] = len(visible)
            print(f"  已保留 {len(visible)} 个可见窗口，请手动关闭后重试")

    elif visible and force:
        for pid, title in visible:
            ok, err = kill_pid(pid, force=True)
            if ok:
                stats["visible_killed"] += 1
                print(f"  已结束 PID {pid}（{title}）")
            else:
                stats["errors"].append((pid, err))
                print(f"  ❌ 结束 PID {pid} 失败：{err}")

    return stats


def main():
    ap = argparse.ArgumentParser(description="清理对账单清账匹配的残留进程")
    ap.add_argument("--dry-run", action="store_true",
                    help="只列出残留进程，不结束")
    ap.add_argument("--force", action="store_true",
                    help="强制结束所有匹配进程（包括可见窗口），用于自动化脚本")
    ap.add_argument("--non-interactive", action="store_true",
                    help="非交互模式：无窗口的杀，可见窗口保留并计数")
    args = ap.parse_args()

    if args.dry_run:
        residuals = find_residual()
        if not residuals:
            print("没有发现残留进程")
            return 0
        print(f"发现 {len(residuals)} 个标题含「{BASE_NAME}」的进程（ dry-run，未结束）：")
        for pid, title, visible in residuals:
            flag = "可见" if visible else "无窗口"
            print(f"  PID {pid:6}  [{flag}]  {title}")
        return 0

    stats = cleanup(interactive=not args.non_interactive, force=args.force)
    if stats["errors"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
