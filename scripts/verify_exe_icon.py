"""校验 exe 内嵌图标是不是本程序的图标。

**为什么不能信 `QFileIconProvider`**：它走 Windows shell 的图标缓存，返回的常是系统
默认的蓝色通用应用图标（`#0078D7`），会让人误判成「打包没带上图标」。

所以这里**直接解析 PE 资源目录**，把 `RT_GROUP_ICON` / `RT_ICON` 抠出来，逐帧看主色
是不是本程序图标那套（品牌蓝 `#0052D9` 底 + 白色对勾 + 大尺寸带绿点 `#2BA471`）。

用法：
    D:/python.exe scripts/verify_exe_icon.py [exe路径]
"""
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from version import FULL_NAME                        # noqa: E402  产物名唯一来源

RT_ICON = 3
RT_GROUP_ICON = 14

BRAND = (0, 82, 217)
GREEN = (43, 164, 113)
WHITE = (255, 255, 255)


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _sections(data):
    """返回 [(VirtualAddress, VirtualSize, PointerToRawData, SizeOfRawData)]。"""
    if data[:2] != b"MZ":
        raise ValueError("不是 PE 文件（缺 MZ）")
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if data[e_lfanew:e_lfanew + 4] != b"PE\0\0":
        raise ValueError("不是 PE 文件（缺 PE 签名）")
    coff = e_lfanew + 4
    n_sections = struct.unpack_from("<H", data, coff + 2)[0]
    opt_size = struct.unpack_from("<H", data, coff + 16)[0]
    opt = coff + 20
    magic = struct.unpack_from("<H", data, opt)[0]
    # DataDirectory 相对 OptionalHeader 起点的偏移：PE32 = 96，PE32+ = 112
    dd_off = opt + (96 if magic == 0x10B else 112)
    res_rva, res_size = struct.unpack_from("<II", data, dd_off + 2 * 8)
    sec_off = opt + opt_size
    sections = []
    for i in range(n_sections):
        base = sec_off + i * 40
        vsize, vaddr, raw_size, raw_ptr = struct.unpack_from("<IIII", data, base + 8)
        sections.append((vaddr, vsize, raw_ptr, raw_size))
    return sections, res_rva, res_size


def _rva_to_off(sections, rva):
    for vaddr, vsize, raw_ptr, raw_size in sections:
        if vaddr <= rva < vaddr + max(vsize, raw_size):
            return rva - vaddr + raw_ptr
    raise ValueError(f"RVA {rva:#x} 不属于任何节")


def _walk(data, sections, base_off, dir_off):
    """递归遍历资源目录，产出 (类型ID, 名称ID, 数据RVA, 数据大小)。"""
    out = []
    header = base_off + dir_off
    n_named, n_id = struct.unpack_from("<HH", data, header + 12)
    for i in range(n_named + n_id):
        entry = header + 16 + i * 8
        name, offset = struct.unpack_from("<II", data, entry)
        is_named = bool(name & 0x80000000)
        name_id = None if is_named else name
        if offset & 0x80000000:                       # 子目录
            for sub_name, sub_off in _walk(data, sections, base_off,
                                           offset & 0x7FFFFFFF):
                out.append(((name_id, sub_name), sub_off))
        else:                                          # 数据项
            data_entry = base_off + offset
            rva, size = struct.unpack_from("<II", data, data_entry)
            out.append(((name_id,), (rva, size)))
    return out


def collect_resources(exe):
    """返回 {(类型ID, 名称ID): 原始字节}。"""
    data = _read(exe)
    sections, res_rva, res_size = _sections(data)
    if not res_rva:
        return {}
    base_off = _rva_to_off(sections, res_rva)

    # 先收集 (type, name) 两层
    result = {}
    header = base_off
    n_named, n_id = struct.unpack_from("<HH", data, header + 12)
    for i in range(n_named + n_id):
        entry = header + 16 + i * 8
        type_name, offset = struct.unpack_from("<II", data, entry)
        if not (offset & 0x80000000):
            continue
        type_id = None if type_name & 0x80000000 else type_name
        # 第二层：资源名
        lvl2 = base_off + (offset & 0x7FFFFFFF)
        n2_named, n2_id = struct.unpack_from("<HH", data, lvl2 + 12)
        for j in range(n2_named + n2_id):
            e2 = lvl2 + 16 + j * 8
            name2, offset2 = struct.unpack_from("<II", data, e2)
            name_id = None if name2 & 0x80000000 else name2
            if not (offset2 & 0x80000000):
                continue
            # 第三层：语言
            lvl3 = base_off + (offset2 & 0x7FFFFFFF)
            n3_named, n3_id = struct.unpack_from("<HH", data, lvl3 + 12)
            for k in range(max(1, n3_named + n3_id)):
                e3 = lvl3 + 16 + k * 8
                if e3 + 8 > len(data):
                    break
                _lang, offset3 = struct.unpack_from("<II", data, e3)
                if offset3 & 0x80000000:
                    continue
                data_entry = base_off + offset3
                rva, size = struct.unpack_from("<II", data, data_entry)
                try:
                    file_off = _rva_to_off(sections, rva)
                except ValueError:
                    continue
                result[(type_id, name_id)] = data[file_off:file_off + size]
                break
    return result


def parse_group_icon(blob):
    """解析 RT_GROUP_ICON → [(宽, 高, 位深, 资源ID)]。"""
    count = int.from_bytes(blob[4:6], "little")
    out = []
    for i in range(count):
        off = 6 + i * 14
        w = blob[off]
        h = blob[off + 1]
        bpp = int.from_bytes(blob[off + 6:off + 8], "little")
        nid = int.from_bytes(blob[off + 12:off + 14], "little")
        out.append((w or 256, h or 256, bpp, nid))
    return out


def _rgb_stats(png_bytes):
    """把 RT_ICON 的字节当图片解码，返回 (主色列表, 尺寸)。"""
    import io

    from PIL import Image

    img = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
    counts = {}
    for px in img.getdata():
        if px[3] > 200:
            counts[px[:3]] = counts.get(px[:3], 0) + 1
    top = sorted(counts.items(), key=lambda kv: -kv[1])[:6]
    return top, img.size


def main():
    exe = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        ROOT, "dist", f"{FULL_NAME}.exe")
    if not os.path.isfile(exe):
        print(f"找不到 exe：{exe}")
        return 1

    res = collect_resources(exe)
    groups = {k: v for k, v in res.items() if k[0] == RT_GROUP_ICON}
    icons = {k: v for k, v in res.items() if k[0] == RT_ICON}
    print(f"exe：{os.path.basename(exe)}")
    print(f"资源段里 RT_GROUP_ICON {len(groups)} 组、RT_ICON {len(icons)} 张")
    if not groups:
        print("结论：⚠️ exe 里没有图标资源，打包时可能没带 --icon")
        return 1

    entries = parse_group_icon(next(iter(groups.values())))
    print(f"图标帧：{[(w, h, bpp) for w, h, bpp, _ in entries]}")

    brand_frames, white_frames, green_frames = 0, 0, 0
    for w, h, _bpp, nid in entries:
        blob = None
        for (rtype, rname), value in icons.items():
            if rtype == RT_ICON and rname == nid:
                blob = value
                break
        if blob is None:
            print(f"  {w}×{h}: 找不到对应的 RT_ICON（id={nid}）")
            continue
        try:
            top, size = _rgb_stats(blob)
        except Exception as exc:
            print(f"  {w}×{h}: 解码失败 {exc}")
            continue
        colors = [c for c, _n in top]
        has_brand = BRAND in colors
        has_white = WHITE in colors
        has_green = GREEN in colors
        brand_frames += has_brand
        white_frames += has_white
        green_frames += has_green
        print(f"  {size[0]}×{size[1]}: 主色 {colors[:4]}"
              f"{'  ← 品牌蓝底+白勾' if has_brand and has_white else ''}"
              f"{' + 绿点' if has_green else ''}")

    ok = brand_frames >= 3 and white_frames >= 3
    print("\n结论：", "✅ exe 内嵌图标确实是本程序的（品牌蓝底 + 白色对勾）" if ok
          else "⚠️ exe 内嵌图标可疑，请检查打包时是否带了 --icon")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
