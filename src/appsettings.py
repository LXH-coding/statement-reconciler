"""应用级设置：钉住状态 / 最小化与关闭是否收进托盘 / 全局唤醒快捷键。

**为什么不并进 `进度.json`**：那份文件按「文件 + 指纹」记住处理进度，排查问题时会直接删掉；
把用户偏好放进去，一次排查就把偏好一起清了。应用级偏好单独一份 `settings.json`。

**存储位置**：程序目录优先（便携版跟着 exe 走最直观）；目录不可写时（例如装到
Program Files、或放在只读共享盘上）退到 `%APPDATA%/<程序名>/`。读取按「先程序目录、
后 APPDATA」的顺序，任一可读即可——这样用户从只读环境换到便携环境时不会觉得设置"丢了一半"。

**不做目录可写性探测**：写失败就直接试下一个候选路径，并把成功的那条缓存下来。
（对照 `progress_store` 当初每分钟探测一次、单次 200ms 的坑——写盘是**用户点击才发生**的
低频动作，一次失败的开销可以忍受，不值得为它引入探测缓存。）
"""
import json
import os
import sys

FILENAME = "settings.json"
APP_DIR_NAME = "对账单清账匹配"

# 唤醒快捷键默认值。用户指定 Alt+Space（与「课酬支付信息核对」保持一致）：
# 代价是**本程序运行期间会接管其它程序的 Alt+Space**（系统窗口菜单键打不开），
# 而 `RegisterHotKey` 对此不报错 → 必须用 hotkey.SYSTEM_KEY_NOTE 主动说明一次。
DEFAULT_HOTKEY = "Alt+Space"

# 默认值即「装好就能用」的组合（用户 2026-09-28 要求：最小化到托盘 + Alt+Space 唤醒）。
# ⚠️ `close_to_tray` 默认开的后果是**点 × 不再退出程序**，退出只剩托盘菜单一条路。
# 「点 × 就是退出」是全局直觉，被打破后用户会以为程序没退干净——所以 gui.closeEvent
# 里的首次提示必须把"怎么退出"说清楚，不能只报一句"已收进托盘"。
# 两个兜底也要保住：托盘起不来时**绝不隐藏窗口**（否则程序变成关不掉也打不开）。
DEFAULTS = {
    "pinned": False,             # 窗口是否钉住（始终在最前）；上次的选择会被记住
    "minimize_to_tray": True,
    "close_to_tray": True,
    "hotkey_enabled": True,
    "hotkey": DEFAULT_HOTKEY,
    # 上次用的业务模式（modes.py 的键）。切模式要重选文件，所以记住它省得每次重切。
    "mode": "gongcheng",
    # 内部状态位（不在界面上出现，`load()` 会补齐、`save()` 会保留）：
    # 「首次提示只弹一次」全靠它们记住，否则每次启动都弹就是噪音。
    "hotkey_notice_shown": False,   # Alt+Space 会抢系统键，说明过一次就够了
    "tray_notice_shown": False,     # 点 × 收进托盘的解释同样只说一次
}

# 上一次写成功的路径（写盘是低频动作，失败一次的开销可接受，但要避免每次都撞同一个坑）
_ACTIVE = []


def _candidates():
    # 测试用独立目录：`QZ_SETTINGS_DIR` 存在时只用它 —— 测试会切模式/改钉住状态，
    # 写进用户真实的 settings.json 会污染开发机，也容易让测试之间互相干扰。
    # ⚠️ 返回值是**文件路径**列表（不是目录），所以要拼上 FILENAME。
    override = os.environ.get("QZ_SETTINGS_DIR")
    if override:
        return [os.path.join(override, FILENAME)]
    if getattr(sys, "frozen", False):
        portable = os.path.join(os.path.dirname(sys.executable), FILENAME)
    else:
        portable = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), FILENAME)
    out = [_ACTIVE[0]] if _ACTIVE else []
    if portable not in out:
        out.append(portable)
    appdata = os.environ.get("APPDATA")
    if appdata:
        fallback = os.path.join(appdata, APP_DIR_NAME, FILENAME)
        if fallback not in out:
            out.append(fallback)
    return out


def path():
    """当前生效的设置文件路径（文件尚未建立时返回首选路径，用于给用户看）."""
    candidates = _candidates()
    for p in candidates:
        if os.path.isfile(p):
            return p
    return candidates[0]


def load():
    """读取设置；缺键用默认值补齐，文件不存在或损坏都返回默认值。"""
    data = dict(DEFAULTS)
    for p in _candidates():
        try:
            with open(p, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        for key in DEFAULTS:
            if key in raw:
                data[key] = raw[key]
        break
    return data


def save(data):
    """写入设置；返回实际写入的路径，全部失败返回空串。"""
    merged = dict(DEFAULTS)
    merged.update(data or {})
    for p in _candidates():
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(merged, f, ensure_ascii=False, indent=2)
            _ACTIVE[:] = [p]
            return p
        except OSError:
            continue
    return ""
