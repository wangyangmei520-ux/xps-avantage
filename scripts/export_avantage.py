"""Export the verified 3N+2O layout, or independent VGD curves only. Windows."""

import argparse, csv, json, math, re, shutil, struct as st, tempfile, uuid, zipfile
from pathlib import Path
import numpy as np
from vgd import cfb, readspec, exposure
from analyze import writecsv, digest

try:
    import pythoncom as pc
    from win32com import storagecon as sc
except ImportError as exc:
    raise SystemExit("VGD 写入需 Windows 与 pywin32。请使用带 pywin32 的 Python 运行。") from exc

if not __debug__:
    raise SystemExit("请勿使用 python -O，导出必须执行全部断言。")
tm = Path(__file__).resolve().parent.parent / "assets" / "grid-v2.layout"
if digest(tm) != "d6ee79da005e4fe4df9a3c3060e9cadfa50b4e93d457d99643f54d7c2e12c931":
    raise RuntimeError("空白布局与脚本版本不配套")


def streams(f):
    d = {}
    mode = sc.STGM_READ | sc.STGM_SHARE_EXCLUSIVE

    def walk(obj, pre=""):
        for info in obj.EnumElements():
            key, kind, sz = info[:3]
            if kind == sc.STGTY_STORAGE:
                walk(obj.OpenStorage(key, None, mode), pre + key + "/")
            elif kind == sc.STGTY_STREAM:
                d[pre + key] = obj.OpenStream(key, None, mode).Read(sz) if sz else b""

    walk(pc.StgOpenStorage(str(f), None, mode))
    return d


def fill(f, vals):
    mode = sc.STGM_READWRITE | sc.STGM_SHARE_EXCLUSIVE
    fs = pc.StgOpenStorage(str(f), None, mode)
    for name, b in vals.items():
        obj = fs
        for part in name.split("/")[:-1]:
            obj = obj.OpenStorage(part, None, mode)
        t = obj.OpenStream(name.split("/")[-1], None, mode)
        t.SetSize(len(b))
        t.Write(b)
        t.Commit(0)
        t = None
        obj = None
    fs.Commit(0)
    fs = None


def splitobjs(blob):
    def offsets(tag):
        return [m.start() for m in re.finditer(re.escape(tag), blob)]

    pos = 14 + st.unpack_from("<H", blob, 12)[0]
    n = st.unpack_from("<I", blob, 4)[0]
    idx = offsets(blob[pos : pos + 16])
    assert len(idx) == n, (pos, n, idx)
    return [blob[i : (idx[m + 1] - 2 if m + 1 < n else -4)] for m, i in enumerate(idx)]


def num(s, n, fmt="d"):
    return st.unpack_from("<" + fmt, s, n)[0]


def vtxt(z):
    return z.decode("utf-16le", "ignore").strip("\0")


srcformat = streams(tm)
flist = splitobjs(srcformat["Fitted Peaks/Contents"])
plist = splitobjs(srcformat["Peaks/Contents"])[6:]
labels = ["N_CONH", "NH3plus", "NH2", "O_CONH", "COOH"]
titles = ["N1s N-CONH", "N1s NH3+", "N1s NH2", "O1s O-CONH", "O1s COOH"]


def pack(fmt, *vals):
    return st.pack("<" + fmt, *vals)


def objarray(tag, entries):
    b = srcformat[tag + "/Contents"]
    pos = 14 + num(b, 12, "H")
    return b[:4] + pack("I", len(entries)) + b[8:pos] + b"\x01\x80".join(entries) + b"\0" * 4


def crossref(b, fit=False):
    ns = list(st.unpack("<%di" % (len(b) // 4), b))
    if fit:
        assert ns.pop(0) == 2
    pairs = []
    while len(ns) > 1:
        if not fit:
            assert ns.pop(0) == 0
        m = ns.pop(0)
        pairs.append([(ns.pop(0), ns.pop(0)) for i in range(m)])
    assert ns == [0]
    return pairs


native_titles = ["N1s", "N1s Scan A", "N1s Scan B", "O1s", "O1s Scan A"]


def dslist(a):
    return [vtxt(v[1 : 1 + v[0] * 2]) for v in a["Data Spaces/Contents"].split(b"\xff\xfe\xff")[1:]]


def recname(r):
    return vtxt(r[52 : 52 + num(r, 48, "I")])


def titleinfo(b, new):
    section = num(b, 44, "I")
    n = num(b, section + 4, "I")
    rel = next(
        num(b, section + 12 + 8 * j, "I") for j in range(n) if num(b, section + 8 + 8 * j, "I") == 2
    )
    i = section + rel
    # Preserve non-terminal or non-Unicode titles without truncating subsequent properties.
    if num(b, i, "I") != 31 or len(b) - (i + 8 + num(b, i + 4, "I") * 2) not in range(4):
        return b
    v = (new + "\0").encode("utf-16le")
    end = b[: i + 4] + pack("I", len(v) // 2) + v
    end += b"\x00" * (-len(end) % 4)
    return end[:section] + pack("I", len(end) - section) + end[section + 4 :]


def withid(a, old):
    new = uuid.uuid4()
    k = next(k for k in a if k.startswith("\x05Q5nw"))
    g = uuid.UUID(old).bytes_le
    # A source GUID may also occur in other properties. Only edit the GUID field.
    pos = fileguid(a, offset=True)
    assert a[k][pos : pos + 16] == g
    updated = a[k][:pos] + new.bytes_le + a[k][pos + 16 :]
    return "{" + str(new).upper() + "}", {k: updated}


def fileguid(a, *, offset=False):
    prop = next(v for k, v in a.items() if k.startswith("\x05Q5nw"))
    s = prop[num(prop, 44, "I") :]
    refs = dict(st.unpack_from("<II", s, 8 + 8 * i) for i in range(num(s, 4, "I")))
    pos = refs[0] + 4
    for _ in range(num(s, pos - 4, "I")):
        idx, n = st.unpack_from("<II", s, pos)
        pos += 8
        name = vtxt(s[pos : pos + 2 * n])
        pos = (pos + 2 * n + 3) // 4 * 4
        if name == "GUID" and idx in refs:
            k = refs[idx]
            assert num(s, k, "I") == 72
            if offset:
                return len(prop) - len(s) + k + 4
            return "{" + str(uuid.UUID(bytes_le=s[k + 4 : k + 20])).upper() + "}"
    raise ValueError("没有找到数据文件 GUID")


def calibrate(f, target, shift):
    shutil.copyfile(f, target)
    a = streams(target)
    g, update = withid(a, fileguid(a))
    axis = bytearray(a["VGSpaceAxes"])
    st.pack_into("<d", axis, 30, num(axis, 30) - shift)
    update["VGSpaceAxes"] = bytes(axis)
    fill(target, update)
    assert cfb(target)["VGData"] == a["VGData"]
    assert fileguid(cfb(target)) == g
    return g


def curves(dest, docname, sp, calpath, d, j, pars):
    x, y, pr = readspec(calpath)
    tsec = exposure(pr)
    g = fileguid(cfb(calpath))
    mat = np.loadtxt(d / f"S{j}_{sp}_main.csv", delimiter=",", skiprows=1)
    ids = np.argmin(abs(x[:, None] - mat[:, 0]), axis=0)
    assert np.max(abs(x[ids] - mat[:, 0])) < 1e-6 and np.max(abs(y[ids] / tsec - mat[:, 1])) < 1e-6
    assert np.all(np.diff(ids) == 1)

    labs = ["NH2", "N_CONH", "NH3plus"] if sp == "N1s" else ["O_CONH", "COOH"]
    labsums = np.zeros(len(ids))
    for li, lab in enumerate(labs):
        r = pars[lab]
        xc, w, h = map(float, [r["BE_N400_eV"], r["fit_param_eV"], r["height_CPS"]])
        t = (2 * (mat[:, 0] - xc) / w) ** 2
        pred = h * np.exp(-math.log(2) * 0.7 * t) / (1 + 0.3 * t)
        delta = np.max(abs(pred - mat[:, 5 + li]))
        assert delta < 1e-4, (lab, delta)
        labsums += mat[:, 5 + li]
    assert max(abs(labsums + mat[:, 2] - mat[:, 3])) < 1e-5
    calc = dest / "Curves" / docname / sp
    calc.mkdir(parents=True, exist_ok=True)
    orig = streams(calpath)
    n = len(ids)
    for nm, idx in [("Fit_total", 3), ("Shirley", 2)] + [
        (lab + "_net", 5 + i) for i, lab in enumerate(labs)
    ]:
        target = calc / (sp + "_" + nm + ".VGD")
        shutil.copyfile(calpath, target)
        newguid, up = withid(orig, g)
        sax = bytearray(orig["VGSpaceAxes"])
        st.pack_into("<Id", sax, 26, n, 1486.68 - mat[0, 0])
        dax = bytearray(orig["VGDataAxes"])
        st.pack_into("<I", dax, 12, n - 1)
        back = bytearray(orig["VGDataBackMarker"])
        for pos in [8, 12, 20, 28]:
            st.pack_into("<I", back, pos, n - 1)
        ksum = "\x05SummaryInformation"
        up.update(
            {
                "VGSpaceAxes": bytes(sax),
                "VGDataAxes": bytes(dax),
                "VGDataBackMarker": bytes(back),
                "VGData": np.array(mat[:, idx] * tsec, dtype="<d").tobytes(),
                ksum: titleinfo(orig[ksum], "CALC " + sp + " " + nm),
            }
        )
        fill(target, up)
        xx, yy, _ = readspec(target)
        assert np.max(abs(xx - mat[:, 0])) < 1e-6 and np.max(abs(yy / tsec - mat[:, idx])) < 1e-7


def survey_layout(path):
    """Populate both survey slots from this sample. These markers are not a quantification."""
    x, y, md = readspec(path)
    if not np.allclose(np.diff(x), -1.0):
        raise ValueError("全谱定位需 1 eV 步长，请检查能量轴")
    windows = {"C1s": (277, 295), "O1s": (526, 541), "N1s": (393, 407)}
    rows = splitobjs(srcformat["Peaks/Contents"])
    backgrounds = bytearray(srcformat["Backgrounds/Contents"])
    for i in range(6):
        name = recname(rows[i])
        low, high = windows[name]
        use = (x >= low) & (x <= high)
        xx, yy = x[use], y[use]
        if len(xx) < high - low:
            raise ValueError(f"{name} 定位窗口未被全谱覆盖")
        net = yy - np.linspace(yy[:2].mean(), yy[-2:].mean(), len(xx))
        peak = int(net.argmax())
        height = net[peak]
        area = net.sum() / exposure(md)
        if height <= 0 or area <= 0 or not 0 < peak < len(xx) - 1:
            raise ValueError(f"{name} 无法在全谱窗口内部定位，请核对谱轴或用 --curves-only")
        half = np.flatnonzero(net >= height / 2)
        width = float(half[-1] - half[0] + 1)
        marker = pack("4d", 1486.68 - xx[peak], height, width, area)
        rows[i] = rows[i][:-48] + marker + rows[i][-16:]
        st.pack_into("<dd", backgrounds, 29 + 38 * i, 1486.68 - xx[0], 1486.68 - xx[-1])
    return {
        "Peaks/Contents": objarray("Peaks", rows),
        "Peaks/XRefs": srcformat["Peaks/XRefs"],
        "Backgrounds/Contents": bytes(backgrounds),
    }


def make_project(src, dst, nm, d, j, shift, suffix, pars, times, rebuild=False):
    out = dst / (nm + ".vgp")
    stems = ["C1s Scan", "N1s Scan", "O1s Scan", "XPS Survey"]
    expected = [name + tail + ".VGD" for tail in ["", "_0"] for name in stems]
    if rebuild:
        if suffix:
            raise ValueError("--rebuild 仅适用于无后缀原测谱，不自动更换已选择的版本")
        raw = survey_layout(src / "XPS Survey.VGD")
    else:
        source = src.with_suffix(".vgp")
        if not source.is_file():
            raise FileNotFoundError(f"找不到 {source}，四条原测谱可用 --rebuild，独立曲线用 --curves-only")
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "input.vgp"
            shutil.copyfile(source, local)
            raw = streams(local)
        paths0 = dslist(raw)
        if [Path(s).name for s in paths0[::2]] != expected:
            raise ValueError("数据空间顺序不兼容，四条原测谱可用 --rebuild，独立曲线用 --curves-only")
    ds = srcformat["Data Spaces/Contents"]
    assert len(nm) == 12
    ds = ds.replace("Data Grid 10".encode("utf-16le"), nm.encode("utf-16le"))
    paths = dslist({"Data Spaces/Contents": ds})
    assert paths[::2] == [".\\" + nm + ".DATA\\" + fname for fname in expected]
    for i, (path, g0) in enumerate(zip(paths[::2], paths[1::2])):
        target = dst / path
        target.parent.mkdir(exist_ok=True)
        index = i % 4 + (4 if i >= 4 and suffix else 0)
        inp = src / expected[index]
        if not rebuild and fileguid(cfb(inp)) != paths0[2 * index + 1]:
            raise ValueError(f"{inp} 与原工程的 GUID 不匹配")
        if i < 4:
            shutil.copyfile(inp, target)
            gid = fileguid(cfb(target))
        else:
            gid = calibrate(inp, target, shift)
            if i in (5, 6):
                sp = "N1s" if i == 5 else "O1s"
                curves(dst, nm, sp, target, d, j, pars)
        assert ds.count(g0.encode("utf-16le")) == 1
        ds = ds.replace(g0.encode("utf-16le"), gid.encode("utf-16le"))
    paths = dslist({"Data Spaces/Contents": ds})
    for path, g in zip(paths[::2], paths[1::2]):
        assert fileguid(cfb(dst / path)) == g
    bg = bytearray(srcformat["Backgrounds/Contents"])
    pf, pd, pb = crossref(raw["Peaks/XRefs"])
    rpeaks = splitobjs(raw["Peaks/Contents"])
    pks = splitobjs(srcformat["Peaks/Contents"])
    fits = splitobjs(srcformat["Fitted Peaks/Contents"])
    for k in range(6):
        frame = 3 if k < 3 or not suffix else 7
        delta = 0 if k < 3 else shift
        nmpeak = recname(pks[k])
        (ix,) = [i for i, s in pd if s == frame and recname(rpeaks[i]) == nmpeak]
        row = bytearray(rpeaks[ix])
        st.pack_into("<d", row, len(row) - 48, num(row, -48) - delta)
        assert len(row) == len(pks[k])
        pks[k] = bytes(row)
        pos = 29 + 38 * dict(pb)[ix]
        rb = bytearray(raw["Backgrounds/Contents"][pos : pos + 36])
        lo = num(rb, 0) - delta
        hi = num(rb, 8) - delta
        assert lo < num(row, -48) < hi
        st.pack_into("<dd", rb, 0, lo, hi)
        bg[29 + 38 * k : 65 + 38 * k] = rb
    for k, sp in enumerate(["N1s", "O1s"]):
        m = np.loadtxt(d / f"S{j}_{sp}_main.csv", delimiter=",", skiprows=1)
        ax = cfb(dst / paths[(5 + k) * 2])["VGSpaceAxes"]
        x0 = num(ax, 30)
        step = num(ax, 38)
        lo, hi = [x0 + round((1486.68 - b - x0) / step) * step for b in [m[0, 0], m[-1, 0]]]
        assert abs(hi - 1486.68 + m[-1, 0]) < 1e-8
        st.pack_into("<dd", bg, 29 + 38 * (6 + k), lo, hi)
    for k, lab in enumerate(labels):
        r = pars[lab]
        fp = bytearray(fits[k])
        pk = bytearray(pks[6 + k])
        val = [
            float(r[x]) for x in ["height_CPS", "area_CPS_eV", "fit_param_eV", "FWHM_eV", "BE_N400_eV"]
        ]
        h = val[0] * times["N1s" if k < 3 else "O1s"]
        ar, w, fw = val[1:4]
        c = 1486.68 - val[4]
        off = 60 + num(fp, 56, "I")
        assert recname(pk) == vtxt(fp[60:off]) == native_titles[k]
        st.pack_into("<4d", pk, len(pk) - 48, c, h, fw, ar)
        if k < 3:
            assert num(fp, off + 108) == 1.5
            st.pack_into("<d", fp, off + 108, w)
        st.pack_into("<4d", fp, off, ar, c, h, w)
        fits[k] = bytes(fp)
        pks[k + 6] = bytes(pk)
    vals = {
        "Data Spaces/Contents": ds,
        "Peaks/Contents": objarray("Peaks", pks),
        "Fitted Peaks/Contents": objarray("Fitted Peaks", fits),
        "Backgrounds/Contents": bytes(bg),
    }
    assert all(len(v) == len(srcformat[k]) for k, v in vals.items())
    assert all(
        objarray(k, splitobjs(srcformat[k + "/Contents"])) == srcformat[k + "/Contents"]
        for k in ["Peaks", "Fitted Peaks"]
    )
    shutil.copyfile(tm, out)
    fill(out, vals)
    after = streams(out)
    assert all(v == vals.get(k, srcformat[k]) for k, v in after.items())
    assert all(after[key] == v for key, v in srcformat.items() if key.endswith("/XRefs"))
    return out


def records(table):
    with table.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def export(d, out, tag="N400", first=1, only=False, rebuild=False):
    if only and rebuild:
        raise ValueError("请选择工程重建或独立曲线模式之一")
    doc = json.loads((d / "manifest.json").read_text(encoding="utf-8-sig"))
    if doc.get("status") != "verified" or doc.get("schema") != 2:
        raise ValueError("请先运行 analyze.py 完成数值核验")
    if not re.fullmatch("[A-Za-z0-9]{4}", tag) or first < 1 or first + len(doc["samples"]) > 100:
        raise ValueError("tag 需要 4 个英文字符或数字，编号范围 1 到 99")
    target = out.parent / (out.name + ".zip")
    if out.exists() or target.exists():
        raise FileExistsError("需要新目录和未使用的压缩包文件名")
    table = records(d / "summary.csv")
    names = []
    provenance = []
    for item in doc["samples"]:
        src = Path(item["dir"]).resolve()
        if out.is_relative_to(src) or out.is_relative_to(d):
            raise ValueError("交付目录与分析、采集目录应分开")
    out.mkdir(parents=True)
    for i, item in enumerate(doc["samples"]):
        j = item["id"]
        assert type(j) is int and j == i + 1
        src = Path(item["dir"]).resolve()
        suffix = item["suffix"]
        assert suffix in ("", "_0")
        shift = float(item["shift_eV"])
        nm = f"XPS_{tag}_S{first + i:02d}"
        pars = {
            r["label"]: r
            for r in table
            if r["model"] == "main" and r["spectrum"] in (f"S{j}_N1s", f"S{j}_O1s")
        }
        assert set(pars) == set(labels)
        assert abs(float(pars["N_CONH"]["BE_N400_eV"]) - 400.0) < 1e-6
        times = {}
        for sp, meta in item["files"].items():
            assert sp in ("C1s", "N1s", "O1s", "Survey")
            fname = ("XPS Survey" if sp == "Survey" else sp + " Scan") + suffix + ".VGD"
            inp = src / fname
            if digest(inp) != meta["sha256"]:
                raise ValueError(f"{inp} 自拟合以来已改变，请先复核来源")
            x, y, props = readspec(inp)
            times[sp] = exposure(props)
            if not only:
                expected = {"C1s": 191, "N1s": 181, "O1s": 201, "Survey": 1361}[sp]
                sizes = (191, 231) if rebuild and sp == "C1s" else (expected,)
                if len(y) not in sizes or (sp != "Survey" and not np.allclose(np.diff(x), -0.1)):
                    raise ValueError(f"{inp} 与当前原生模板采集网格不同，可改用 --curves-only")
            provenance.append([nm, j, item["point"], sp, fname, meta["sha256"], shift])
        if only:
            for sp in ["N1s", "O1s"]:
                calibrated = out / "Calibrated" / nm / (sp + "_N400.VGD")
                calibrated.parent.mkdir(exist_ok=True, parents=True)
                calibrate(src / (sp + " Scan" + suffix + ".VGD"), calibrated, shift)
                curves(out, nm, sp, calibrated, d, j, pars)
        else:
            if set(times) != {"C1s", "N1s", "O1s", "Survey"}:
                raise ValueError(f"{src} 缺少完整工程用谱，请使用 --curves-only")
            project = make_project(src, out, nm, d, j, shift, suffix, pars, times, rebuild=rebuild)
            streams2 = streams(project)
            assert all(len(streams2[k]) == len(v) for k, v in srcformat.items())
            peaks = splitobjs(streams2["Peaks/Contents"])
            fits = splitobjs(streams2["Fitted Peaks/Contents"])
            for k, lab in enumerate(labels):
                fp = fits[k]
                pk = peaks[6 + k]
                pos = 60 + num(fp, 56, "I")
                r = pars[lab]
                assert abs(1486.68 - num(fp, pos + 8) - float(r["BE_N400_eV"])) < 1e-8
                assert num(fp, pos) == num(pk, -24) == float(r["area_CPS_eV"])
                assert num(fp, pos + 24) == float(r["fit_param_eV"]) and num(pk, -32) == float(
                    r["FWHM_eV"]
                )
                assert num(fp, pos + 16) == num(pk, -40)
        for k, lab in enumerate(labels):
            r = pars[lab]
            names.append(
                [nm, j, item["point"], native_titles[k], titles[k], shift]
                + [
                    r[s]
                    for s in (
                        "BE_N400_eV",
                        "fit_param_eV",
                        "FWHM_eV",
                        "height_CPS",
                        "area_CPS_eV",
                        "share_pct",
                    )
                ]
            )
        print(nm, item["point"], "VGD" if only else "VGP + VGD")
    writecsv(
        out / "Peak_parameters.csv",
        [
            "Project",
            "Sample",
            "Point",
            "Avantage name",
            "Assignment",
            "Shift_eV",
            "BE_eV",
            "FWHM_fit_param_eV",
            "FWHM_eV",
            "Height_CPS",
            "Area_CPS_eV",
            "Share_pct",
        ],
        names,
    )
    writecsv(
        out / "Sources.csv",
        ["Project", "Sample", "Point", "Spectrum", "Input", "SHA256", "Shift_eV"],
        provenance,
    )
    shutil.copyfile(d / "checks.csv", out / "Checks.csv")
    note = (
        "本包仅包含校准谱和计算曲线。"
        if only
        else "完整解压后，在 Avantage 打开 .vgp 查看 Peak Fit。请保留同名 .DATA 文件夹。_0 文件是校准后的显示谱。\\n"
        + "N1s、N1s Scan A、N1s Scan B 依次为酰胺氮、NH3+、NH2。O1s、O1s Scan A 依次为酰胺氧、COOH。\\n"
        + "N 各峰宽参数固定到主拟合值，O 峰宽可调。重算背景或重新拟合可能改变结果。\\n"
    )
    if rebuild:
        note += "本工程由四条实测谱重建。全谱 C、O、N 记录仅供定位，不用于元素定量或 HABD 计算。\n"
    note += "Curves 内为计算曲线，仅覆盖拟合窗口。部分文件保留采集标题，请按文件名辨认。Fit_total 含背景，Shirley 是背景，net 是净峰。请勿作为独立实测数据使用。\\n数据来源及峰表见 Sources.csv 和 Peak_parameters.csv。"
    (out / "使用说明.txt").write_text(note.replace("\\n", "\n"), encoding="utf-8-sig")
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(out.parent))
    with zipfile.ZipFile(target) as z:
        assert z.testzip() is None
        assert len([p for p in z.namelist() if p.endswith(".VGD")]) == len(doc["samples"]) * (
            11 if only else 17
        )
        assert len([p for p in z.namelist() if p.endswith(".vgp")]) == (
            0 if only else len(doc["samples"])
        )
        for f in out.rglob("*.vgp"):
            for path in dslist(streams(f))[::2]:
                assert (out / path).relative_to(out.parent).as_posix() in z.namelist()
    print(target)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("analysis", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--tag", default="N400")
    ap.add_argument("--first-id", type=int, default=1)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--curves-only", action="store_true")
    mode.add_argument("--rebuild", action="store_true", help="从四条无后缀 VGD 重建工程，无需原始 VGP")
    args = ap.parse_args()
    export(args.analysis.resolve(), args.output.resolve(), args.tag, args.first_id, args.curves_only, args.rebuild)
