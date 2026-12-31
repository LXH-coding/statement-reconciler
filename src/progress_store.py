"""处理进度记忆：记住「哪些对已处理」和「看到第几对」，关掉重开可续。

落盘位置：程序目录优先（便携版跟着 exe 走），不可写时退到 %APPDATA%。

**防串文件**：命中键 = 源文件绝对路径 + mtime + 结果指纹，三者全等才恢复。
换了文件、或同一文件改了内容，都不会套用旧进度——这比只看文件名安全得多。
"""
import json
import os
import sys

FILENAME = "进度.json"

# 进度文件的结构版本。
# 1 = 早期版本，`index` 存的是「第几对」（配对序号）
# 2 = 改为「按编号分屏」之后，`index` 存的是「第几屏」（屏序）
# 3 = 「银行账文本覆盖不全的对单独成屏」之后（2026-10-16，`engine.split_text_risky`）：
#     屏数变了、屏序可能整体前移，所以 schema 2 的屏序**不能再用来跳屏**
#     `processed` 一直是 pair.index 集合，含义未变，所以已处理标记不会丢。
SCHEMA = 3

# 上一次写成功的目录。**不做可写性探测**：探测要新建再删除一个临时文件
# —— 既慢（Windows 带杀软时单次约 200ms，而每标记一条就存一次盘），
# 又会撞上运行环境的删除守卫（实测直接把整个回归测试拦掉）。
# 改成「写失败就退到下一个候选目录」，与 appsettings 的做法一致。
_ACTIVE = []


def _candidates():
    if getattr(sys, "frozen", False):
        portable = os.path.dirname(sys.executable)
    else:
        portable = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = [_ACTIVE[0]] if _ACTIVE else []
    if portable not in out:
        out.append(portable)
    appdata = os.environ.get("APPDATA")
    if appdata:
        fallback = os.path.join(appdata, "对账单清账匹配")
        if fallback not in out:
            out.append(fallback)
    return out


def _write_all(data):
    """写进度。程序目录不可写时退到 %APPDATA%。返回落盘路径，全失败返回空串。"""
    payload = json.dumps(data, ensure_ascii=False, indent=1)
    for directory in _candidates():
        try:
            os.makedirs(directory, exist_ok=True)
            target = os.path.join(directory, FILENAME)
            with open(target, "w", encoding="utf-8") as f:
                f.write(payload)
        except OSError:
            continue                      # 这个目录不行，试下一个
        if not _ACTIVE or _ACTIVE[0] != directory:
            _ACTIVE[:] = [directory]
        return target
    return ""


def path():
    """读路径：已确定落盘目录就用它；否则按候选顺序取第一个**已存在**的文件。"""
    if _ACTIVE:
        return os.path.join(_ACTIVE[0], FILENAME)
    for directory in _candidates():
        candidate = os.path.join(directory, FILENAME)
        if os.path.isfile(candidate):
            return candidate
    return os.path.join(_candidates()[0], FILENAME)


def _extract(result):
    """从 MatchResult 抠出用于比对的三个键。"""
    return (os.path.abspath(result.source_path), round(result.source_mtime, 3),
            result.fingerprint())


def _read_all():
    try:
        with open(path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load(result):
    """取该源文件的历史进度。

    返回 {"processed": set[int], "index": int, "schema": int} 或 None。
    `index` 的含义取决于 `schema`（1 = 配对序号，2 = 屏序），调用方要判。
    """
    key = "|".join(str(x) for x in _extract(result))
    entry = _read_all().get(key)
    if not isinstance(entry, dict):
        return None
    try:
        return {
            "processed": {int(i) for i in entry.get("processed", [])},
            "index": int(entry.get("index", 1)),
            "schema": int(entry.get("schema", 1)),
        }
    except (TypeError, ValueError):
        return None


def save(result, processed, index):
    """写入/覆盖该源文件的进度。失败静默——记不住进度不该让程序出错。"""
    key = "|".join(str(x) for x in _extract(result))
    data = _read_all()
    data[key] = {"processed": sorted(int(i) for i in processed),
                 "index": int(index),
                 "schema": SCHEMA,
                 "source": os.path.basename(result.source_path)}
    # 只保留最近 20 个文件的进度，别让这个文件无限增长
    if len(data) > 20:
        for stale in list(data)[:-20]:
            data.pop(stale, None)
    _write_all(data)                       # 写失败静默：记不住进度不该让程序出错


def clear(result):
    key = "|".join(str(x) for x in _extract(result))
    data = _read_all()
    if key in data:
        data.pop(key)
        _write_all(data)
