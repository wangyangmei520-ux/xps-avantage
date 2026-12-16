"""Read single-trace Avantage OLE spectra and compatible Peak Table XLS exports."""

import struct as st
from pathlib import Path
import numpy as np


def cfb(file):
    raw = Path(file).read_bytes()
    if not (raw[:8] == bytes.fromhex("d0cf11e0a1b11ae1") and st.unpack_from("<H", raw, 30)[0] == 9):
        raise ValueError(f"Unsupported compound file: {file}")

    def u32(data, i):
        return st.unpack_from("<I", data, i)[0]

    def ints(data):
        return st.unpack("<%dI" % (len(data) // 4), data)

    def sector(n):
        return raw[512 * (n + 1) : 512 * (n + 2)]

    fat = ints(b"".join(sector(i) for i in ints(raw[76:512])[: u32(raw, 44)]))

    def readchain(idx, table, get):
        s, seen = [], set()
        while idx < 0xFFFFFFFA:
            if idx in seen or idx >= len(table):
                raise ValueError("Invalid compound-file chain")
            seen.add(idx)
            s.append(get(idx))
            idx = table[idx]
        return b"".join(s)

    directory = readchain(u32(raw, 48), fat, sector)
    minist = ints(readchain(u32(raw, 60), fat, sector))
    results = {}
    for off in range(0, len(directory), 128):
        entry = directory[off : off + 128]
        if entry[66] not in (2, 5):
            continue
        key = entry[: entry[64] - 2].decode("utf-16le")
        first, size = st.unpack_from("<II", entry, 116)
        if entry[66] == 5:
            mini = readchain(first, fat, sector)[:size]
            continue
        if size < 4096:
            buf = readchain(first, minist, lambda j: mini[64 * j : 64 * (j + 1)])[:size]
        else:
            buf = readchain(first, fat, sector)[:size]
        if len(buf) != size:
            raise ValueError(f"Truncated stream {key}")
        results[key] = buf
    return results


def props(f):
    prop = next(b for k, b in f.items() if k.startswith("\x05Q5nw"))
    section = prop[st.unpack_from("<I", prop, 44)[0] :]
    num = st.unpack_from("<I", section, 4)[0]
    offs = dict(st.unpack_from("<II", section, 8 + i * 8) for i in range(num))
    p = offs[0]
    nn = st.unpack_from("<I", section, p)[0]
    p += 4
    result = {}
    for i in range(nn):
        id_, length = st.unpack_from("<2I", section, p)
        p += 8
        name = section[p : p + 2 * length].decode("utf-16le").strip(chr(0))
        p = (p + 2 * length + 3) // 4 * 4
        if id_ not in offs:
            continue
        t = offs[id_]
        ty = st.unpack_from("<I", section, t)[0]
        if ty in {2, 3, 4, 5, 11, 19}:
            val = st.unpack_from(
                "<" + {2: "h", 3: "i", 4: "f", 5: "d", 11: "h", 19: "I"}[ty], section, t + 4
            )[0]
        elif ty == 31:
            size = st.unpack_from("<I", section, t + 4)[0]
            val = section[t + 8 : t + 8 + size * 2].decode("utf-16le").strip(chr(0))
        else:
            val = "type" + str(ty)
        result[name] = val
    return result


def records(b, i=0):
    while i + 4 <= len(b):
        t, n = st.unpack_from("<HH", b, i)
        dat = b[i + 4 : i + 4 + n]
        i += n + 4
        yield t, dat
        if t == 10:
            break


def rk(k):
    if k & 2:
        v = (k - 2**32 if k >= 2**31 else k) >> 2
    else:
        v = st.unpack("<d", st.pack("<II", 0, k & 0xFFFFFFFC))[0]
    return v / 100 if k & 1 else v


def sst(buf):
    i = 8
    ss = []
    for _ in range(st.unpack_from("<I", buf, 4)[0]):
        if i + 3 > len(buf):
            break
        l, flags = st.unpack_from("<HB", buf, i)
        i += 3
        nr = ne = 0
        if flags & 8:
            nr = st.unpack_from("<H", buf, i)[0]
            i += 2
        if flags & 4:
            ne = st.unpack_from("<I", buf, i)[0]
            i += 4
        n = l * (1 + (flags & 1))
        ss.append(buf[i : i + n].decode("utf-16le" if flags & 1 else "latin1", "replace"))
        i += n + 4 * nr + ne
    return ss


def xls(p):
    f = cfb(p)
    b = f["Workbook"]
    sheets = {}
    ss = []
    for t, d in records(b):
        if t == 0x85:
            sheets[d[8 : 8 + d[6] * (1 + (d[7] & 1))].decode("utf-16le" if d[7] & 1 else "latin1")] = (
                st.unpack_from("<I", d, 0)[0]
            )
        if t == 0xFC:
            ss = sst(d)
    data = {}
    for sh, off in sheets.items():
        rows = {}
        for t, d in records(b, off):
            if t not in (0x203, 0x27E, 0xFD, 6, 0xBD, 0x204):
                continue
            r, c = st.unpack_from("<HH", d)
            row = rows.setdefault(r, {})
            if t in (0x203, 6):
                row[c] = st.unpack_from("<d", d, 6)[0]
            elif t == 0xFD:
                k = st.unpack_from("<I", d, 6)[0]
                row[c] = ss[k] if k < len(ss) else "sst" + str(k)
            elif t == 0x27E:
                row[c] = rk(st.unpack_from("<I", d, 6)[0])
            elif t == 0xBD:
                for j in range(4, len(d) - 2, 6):
                    row[c] = rk(st.unpack_from("<I", d, j + 2)[0])
                    c += 1
            elif t == 0x204:
                row[c] = str(d[6:100])
        data[sh] = rows
    return data


def readspec(path):
    f = cfb(path)
    md = props(f)
    ax = f["VGSpaceAxes"]
    if len(ax) != 51 or st.unpack_from("<I", ax, 4)[0] != 1:
        raise ValueError(f"{path} 只支持单轴能谱")
    n, k0, dke = st.unpack_from("<Idd", ax, 26)
    y = np.frombuffer(f["VGData"], dtype="<d")
    hv = round(float(md["SourceEnergy"]), 2)
    if n != len(y) or n < 8 or dke <= 0 or not np.isfinite(y).all() or abs(hv - 1486.68) > 0.005:
        raise ValueError(f"{path} 检查能量轴、辐射源和有效点数，仅支持本流程的 Al Kα (1486.68 eV)")
    if md.get("EnergyScale", 1) != 1:
        raise ValueError(f"{path} 未知能量类型")
    x = np.round(hv - k0 - dke * np.arange(len(y)), 6)
    return x, y, md


def exposure(md):
    dt = round(float(md["DwellTime"]) * float(md["Scans"]), 6)
    if not np.isfinite(dt) or dt <= 0 or md.get("Current Scan", md["Scans"]) != md["Scans"]:
        raise ValueError("采集时间无效或扫描尚未完成")
    return dt


def atomic_percent(tablefile, point, sample_dir, preferred):
    """Accept only a matching XLS. Verify the intensity trace even for repeated point numbers."""
    import re

    sheets = xls(tablefile)
    matches = set()
    pattern = r"\bPoint\s*#\s*(\d+(?:-\d+)*)"
    for sh in sheets.values():
        for row in sh.values():
            for val in row.values():
                if isinstance(val, str):
                    matches.update(re.findall(pattern, val, re.I))
    detected = set(re.findall(pattern, point, re.I))
    if matches and matches != detected:
        raise ValueError(f"定量表中测点 {matches} 与 VGD 测点 {point} 不一致")
    paired = []
    for sp in ("N1s", "O1s"):
        sheet = sheets.get(sp + " Scan", {})
        exported = [
            r[2]
            for _, r in sorted(sheet.items())
            if isinstance(r.get(0), (int, float)) and isinstance(r.get(2), (int, float))
        ]
        if not exported:
            continue
        for suffix in dict.fromkeys([preferred, "_0", ""]):
            file = sample_dir / (sp + " Scan" + suffix + ".VGD")
            if not file.is_file():
                continue
            _, y, md = readspec(file)
            if point and md.get("Parent Experiment Object Name", "") != point:
                continue
            # Avantage's BIFF export rounds CPS to one decimal place.
            if len(y) == len(exported) and np.allclose(y / exposure(md), exported, rtol=0, atol=0.051):
                paired.append(file.name)
                break
        else:
            raise ValueError(f"{sp} 定量表与本样品两种版本的 CPS 均不符，暂不引入该元素表")
    if not paired and not (matches and detected):
        raise ValueError("无测点或谱线可核对，需确认定量表来源")
    table = sheets["Peak Table"]
    target = [
        (i, row) for i, row in table.items() if "Atomic %" in [str(v).strip() for v in row.values()]
    ]
    if len(target) != 1:
        raise ValueError("找不到唯一 Atomic % 标题")
    index, head = target[0]
    cols = {str(v).strip(): k for k, v in head.items()}
    result = {}
    for n, row in sorted(table.items()):
        if n <= index:
            continue
        elem = str(row.get(cols["Name"], "")).replace(" ", "")
        amount = row.get(cols["Atomic %"])
        if amount is None or not elem:
            continue
        if elem not in ["C1s", "N1s", "O1s"] or elem in result:
            raise ValueError("含其他元素或多条同名峰，请先核对定量口径")
        result[elem] = float(amount)
    q = [result[s] for s in ("C1s", "N1s", "O1s")]
    if not all(0 < v < 100 for v in q) or abs(sum(q) - 100) > 0.06:
        raise ValueError("C、N、O 定量值不符合三元素合计 100% 的条件")
    return q, paired
