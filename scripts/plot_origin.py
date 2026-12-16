"""Plot the XPS N400 tables as editable Origin graphs, or prepare CSVs alone."""

import argparse
import csv
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

PALETTE = [("#417FAE", "#AACEE9"), ("#248468", "#95D6B7"), ("#BA752C", "#FFC48D")]
ORDER = {"N1s": ("NH2", "N_CONH", "NH3plus"), "O1s": ("O_CONH", "COOH")}
EDGE_HEADER = [
    "Spectrum",
    "Side",
    "Original endpoint (eV)",
    "Display edge (eV)",
    "Measured points",
    "Shirley endpoint (CPS)",
    "Slope (CPS/eV)",
    "Tail RMSE (CPS)",
    "Method outside original range",
]


def csv_table(path, header, values):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(values)


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_spectrum(path, fields):
    table = records(path)
    if table and len(fields) == 2:
        y_field = next((name for name in ("raw_CPS", "Intensity_CPS", "CPS") if name in table[0]), None)
        if y_field is None:
            raise ValueError(f"{path} 缺少 CPS 强度列")
        fields = [fields[0], y_field]
    rows = [[float(row[k]) for k in fields] for row in table]
    if len(rows) < 2 or not all(math.isfinite(v) for row in rows for v in row):
        raise ValueError(f"{path} 需要至少两行有限数值")
    if not all(a[0] > b[0] for a, b in zip(rows, rows[1:])):
        raise ValueError(f"{path} 的结合能必须严格递减")
    return rows


def results_at(data):
    peaks = {}
    for row in records(data / "summary.csv"):
        if row["model"] != "main":
            continue
        key = row["spectrum"]
        if not re.fullmatch(r"S[1-9]\d*_(N1s|O1s)", key):
            raise ValueError("无法识别谱区 " + key)
        group = peaks.setdefault(key, {})
        if row["label"] in group:
            raise ValueError(key + " 主拟合含有重复峰")
        group[row["label"]] = row
    numbers = sorted({int(k.split("_")[0][1:]) for k in peaks})
    if not numbers:
        raise ValueError("summary.csv 缺少主拟合")
    for n in numbers:
        for sp, labels in ORDER.items():
            key = f"S{n}_{sp}"
            if set(peaks.get(key, {})) != set(labels):
                raise ValueError(f"{key} 缺少完整的 {labels} 分峰")
    return numbers, peaks


def prepare_one(data, key, peaks):
    sp = key.split("_")[1]
    isn = sp == "N1s"
    order = ORDER[sp]

    def numbers(name):
        vs = [float(peaks[k][name]) for k in order]
        if not all(math.isfinite(v) for v in vs):
            raise ValueError(f"{key} 无效的 {name}")
        return vs

    r = {
        k: numbers(field)
        for k, field in (
            ("c", "BE_N400_eV"),
            ("w", "fit_param_eV"),
            ("h", "height_CPS"),
            ("pct", "share_pct"),
        )
    }
    if min(r["w"]) <= 0 or min(r["h"]) < 0 or min(r["pct"]) < 0 or abs(sum(r["pct"]) - 100) > 0.02:
        raise ValueError(key + " 峰宽、峰高或比例有误")
    rawfields = ["BE_N400_eV", "raw_CPS"]
    cols = rawfields + ["Shirley_CPS", "fit_CPS", "residual_CPS"] + [x + "_net_CPS" for x in order]
    a = read_spectrum(data / (key + "_main.csv"), cols)
    raw = read_spectrum(data / (key + "_N400.csv"), rawfields)
    by_energy = {round(x, 6): y for x, y in raw}
    for row in a:
        if abs(row[1] - by_energy.get(round(row[0], 6), math.inf)) > 1e-5:
            raise ValueError(key + " 原谱和主拟合表未对齐")
    # Keep the complete fit, clip any optional display extension to acquired data.
    target_hi, target_lo = (406.0, 394.0) if isn else (538.0, 526.0)
    xhi = min(raw[0][0], max(target_hi, a[0][0]))
    xlo = max(raw[-1][0], min(target_lo, a[-1][0]))
    rev = [1, 0, 2] if isn else [0, 1]
    edges = []

    def net(x):
        vals = []
        for k in rev:
            q = (2 * (x - r["c"][k]) / r["w"][k]) ** 2
            vals.append(r["h"][k] * math.exp(-math.log(2) * 0.70 * q) / (1 + 0.30 * q))
        return vals

    def point(x, b):
        vals = net(x)
        return [x, b + sum(vals), b] + [z for v in vals for z in (b + v, b)]

    core = []
    for i in range((len(a) - 1) * 10 + 1):
        j, frac = divmod(i, 10)
        z = frac / 10
        left, right = a[j], a[min(j + 1, len(a) - 1)]
        p = point((1 - z) * left[0] + z * right[0], (1 - z) * left[2] + z * right[2])
        if frac == 0 and (
            abs(p[1] - left[3]) > 1e-5
            or any(abs(p[3 + 2 * m] - left[2] - left[5 + k]) > 1e-5 for m, k in enumerate(rev))
        ):
            raise ValueError(key + " 参数与已有 GL(30) 曲线不一致，停止绘图")
        core.append(p)

    def tail(j, bound):
        x0, b0 = a[j][0], a[j][2]
        side = "High BE" if j == 0 else "Low BE"
        if abs(x0 - bound) < 1.0e-7:
            pts = []
        else:
            pts = [
                (x - x0, y - b0 - sum(net(x)))
                for x, y in raw
                if 1.0e-7 < (x - x0) / (bound - x0) <= 1.00000001
            ]
        if len(pts) < 6:
            note = "Fit boundary" if abs(x0 - bound) < 1.0e-7 else "Clipped to fit (<6 points)"
            edges.append([key, side, x0, x0, len(pts), b0, "", "", note])
            return []
        slope = sum(u * v for u, v in pts) / sum(u * u for u, v in pts)
        rms = math.sqrt(sum((v - slope * u) ** 2 for u, v in pts) / len(pts))
        edges.append(
            [key, side, x0, bound, len(pts), b0, slope, rms, "Fixed peaks, local linear baseline"]
        )
        steps = math.ceil(abs(bound - x0) * 100)
        values = [
            point(x0 + (bound - x0) * (i / steps), b0 + slope * (bound - x0) * (i / steps))
            for i in range(1, steps + 1)
        ]
        return values[::-1] if j == 0 else values

    left, right = tail(0, xhi), tail(-1, xlo)
    fine = left + core + right
    if not all(v[0] > w[0] for v, w in zip(fine, fine[1:])):
        raise ValueError(key + " 曲线横坐标不连续")
    samples = [v for v in raw if fine[-1][0] - 0.000001 <= v[0] <= fine[0][0] + 0.000001]
    return dict(
        key=key,
        a=a,
        samples=samples,
        fine=fine,
        r=r,
        rev=rev,
        edges=edges,
        first=len(left),
        last=len(left) + len(core),
    )


def prepare(data, dest):
    ids, groups = results_at(data)
    curves = dest / "Curves"
    curves.mkdir(parents=True)
    edges = []
    for n in ids:
        for sp in ORDER:
            key = f"S{n}_{sp}"
            m = prepare_one(data, key, groups[key])
            cols = ["BE_eV", "Total_CPS", "Background_CPS"] + [
                ORDER[sp][k] + "_net_CPS" for k in m["rev"]
            ]
            vals = (
                t[:3]
                + [t[k] - t[2] for k in range(3, len(t), 2)]
                + ["Original fit" if m["first"] <= i < m["last"] else "Display tail"]
                for i, t in enumerate(m["fine"])
            )
            csv_table(curves / (key + "_curve.csv"), cols + ["Region"], vals)
            edges.extend(m["edges"])
    csv_table(dest / "Tail_parameters.csv", EDGE_HEADER, edges)
    return len(ids)


def draw(op, m, out):
    key = m["key"]
    no, sp = key[1:].split("_")
    a, samples, fine, r, rev = [m[k] for k in ("a", "samples", "fine", "r", "rev")]
    xhi, xlo = fine[0][0], fine[-1][0]
    width = xhi - xlo
    isn = sp == "N1s"
    names = [r"-CONH", r"-NH\-(2)", r"-NH\=(3,+)"] if isn else [r"-CONH", r"-COOH"]
    styles = PALETTE if isn else [PALETTE[0], PALETTE[2]]
    lt = op.lt_exec
    wks = op.new_sheet(lname=key + " Curves")
    book = wks.get_book()
    book.name = key.replace("_", "") + "Data"
    wks.name = "Curves"
    heads = ["Binding Energy", "Experiment", "Model BE", "Fitted line", "Baseline"]
    for k in rev:
        heads.extend(
            [(["NH2", "N-CONH", "NH3+"] if isn else ["O-CONH", "COOH"])[k], "Base " + str(k + 1)]
        )
    heads.append("CONH outline")
    wks.cols = len(heads)
    allcols = list(zip(*[v[:2] for v in samples])) + list(zip(*fine)) + [[row[3] for row in fine]]
    for ci, (title, col) in enumerate(zip(heads, allcols)):
        wks.from_list(ci, list(col), lname=title, units="eV" if ci in (0, 2) else "CPS")
    wks.cols_axis("XYX" + "Y" * (len(heads) - 3))
    sampled = book.add_sheet("RawFit")
    rawcols = ["Binding Energy", "Experiment", "Shirley", "Total fit", "Residual"] + (
        ["NH2 net", "CONH net", "NH3+ net"] if isn else ["CONH net", "COOH net"]
    )
    sampled.cols = len(rawcols)
    for ci, col in enumerate(zip(*a)):
        sampled.from_list(ci, list(col), lname=rawcols[ci], units="eV" if not ci else "CPS")
    sampled.cols_axis("X" + "Y" * (len(rawcols) - 1))
    wks.activate()
    gp = op.new_graph(template="line", lname=key + " N400")
    gp.name = sp[0] + str(no) + "Fit"
    gl = gp[0]

    def line(y, col, size=2.0):
        p = gl.add_plot(wks, y, 2, type="l")
        p.color = col
        p.set_cmd("-wp " + str(size))
        return p

    for k, (col, fill) in enumerate(styles):
        p = line(5 + 2 * k, col, 2.1)
        line(6 + 2 * k, "#a1a1a1", 0.7)
        p.set_fill_area(op.ocolor(fill), 8)
        p.set_cmd("-pfm 1")
    line(len(heads) - 1, styles[0][0], 1.65)
    line(4, "#53565a", 1.7)
    exp = gl.add_plot(wks, 1, 0, type="s")
    exp.set_cmd("-k 2", "-kf 0", "-z 3.1")
    exp.color = "#888888"
    line(3, "#e01c21", 2.6)
    if len(gl.plot_list()) != (10 if isn else 8):
        raise RuntimeError(key + " 绘图对象数量不符")
    gl.rescale()
    lt("page.width=5000;page.height=4440;layer.left=12.0;layer.top=4.1;layer.width=81.5;layer.height=79;")
    base = min(v[2] for v in fine)
    amp = max(v[1] for v in fine) - base
    if amp <= 0:
        raise ValueError(key + " 强度范围无效")
    ymin = base - 0.148 * amp
    ymax = base + 1.15 * amp
    gl.set_xlim(xhi, xlo, 2)
    gl.set_ylim(ymin, ymax, amp / 4)
    lt(
        "layer.x.showaxes=3;layer.y.showaxes=3;layer.x.showlabels=1;layer.y.showlabels=0;layer.x.showgrids=0;layer.y.showgrids=0;"
    )
    for ax in ["x", "x2", "y", "y2"]:
        lt(
            "layer."
            + ax
            + ".thickness=3;layer."
            + ax
            + ".ticks="
            + ("1" if ax == "x" else "0")
            + ";layer."
            + ax
            + ".minorticks=0;"
        )
    lt(
        "layer.x.ticklength=8;layer.x.tickthickness=2.4;layer.x.label.font=font(Arial);layer.x.label.bold=1;layer.x.label.pt=19;layer.x.label.decplaces="
        + ("0" if xhi == round(xhi) else "2")
        + ";"
    )
    lt(
        r'label -xb "\b(Binding Energy (eV))";label -yl "\b(Intensity (a.u.))";xb.font=font(Arial);yl.font=font(Arial);xb.fsize=23;yl.fsize=23;'
    )
    lg = gl.label("Legend")
    if lg:
        gl.remove_label(lg)

    def xx(t):
        return xhi - width * t / 100

    def yy(t):
        return ymax - (ymax - ymin) * t / 100

    def textlab(x, y, text, sz):
        ob = gl.add_label(text, xx(x), yy(y))
        ob.set_float("fsize", sz)
        ob.set_int("font", int(op.lt_float("font(Arial)")))
        ob.set_float("x1", xx(x))
        ob.set_float("y1", yy(y))
        return ob

    def lead(x, y, u, v):
        o = gl.add_line(xx(x), yy(y), xx(u), yy(v))
        o.width = 1.8
        return o

    count = len(styles) * 2 + 1
    texts = (
        [(count + 2, "Experiment"), (count + 1, "Baseline")]
        + [(k * 2 + 1, na) for k, na in enumerate(names)]
        + [(count + 3, "Fitted line")]
    )
    legend = "\n".join([r"\l(" + str(idx) + r") \b(" + t + ")" for idx, t in texts])
    textlab(2.4, 2.4, legend, 15.6)
    textlab(83.0, 2.9, r"\b(" + sp[0] + " 1s)", 32)

    def pct(k, tx, ty):
        textlab(tx, ty, r"\b(" + names[k] + ")\n" + r"\b(" + "%.2f" % r["pct"][rev[k]] + "%)", 16)

    def place(k):
        pindex = rev[k]
        position = r["c"][pindex]
        xc = 100 * (xhi - position) / width
        yc = (
            100
            * (ymax - (min(a, key=lambda v: abs(v[0] - position))[2] + r["h"][pindex] * 0.47))
            / (ymax - ymin)
        )
        return xc, yc

    if isn:
        pct(0, 70, 38)
        lead(68.5, 46.5, 53, 62)
        pct(1, 77, 69)
        lead(75.8, 77, *place(1))
        pct(2, 11, 59)
        lead(24, 68, *place(2))
    else:
        pct(0, 73, 34)
        lead(72, 42, 56, 59)
        pct(1, 12, 54)
        lead(26, 62, *place(1))
    op.wait("r")
    if not all(
        abs(op.lt_float("layer." + axis + ".thickness") - 3) < 1e-6 for axis in ("x", "x2", "y", "y2")
    ):
        raise RuntimeError(key + " 四条边框未全部达到 3")
    if not all(abs(q - z) < 1e-6 for q, z in zip(gl.xlim[:2], (xhi, xlo))):
        raise RuntimeError(key + " 横轴范围偏离展示窗口")
    export(gp, out / (key + ".png"), width=2400)
    export(gp, out / (key + ".pdf"))
    return gp


def export(graph, path, **options):
    if path.exists():
        raise FileExistsError(path)
    graph.save_fig(str(path), replace=False, **options)
    if not path.is_file() or path.stat().st_size < 100:
        raise RuntimeError("Origin 图片导出失败 " + str(path))


def render_origin(data, dest, previous):
    if os.getpid() in previous:
        raise RuntimeError("Origin 连接到了已有实例，停止执行")
    import originpro as op

    pages = list(op.pages())
    if op.oext or (
        pages
        and not (
            len(pages) == 1
            and len(list(op.pages("w"))) == 1
            and len(pages[0]) == 1
            and not any(pages[0][0].to_list(i) for i in range(pages[0][0].cols))
        )
    ):
        raise RuntimeError("需要独立 Origin 进程中的空白工程，未改动当前工程")
    numbers, groups = results_at(data)
    figures = dest / "Figures"
    figures.mkdir()
    table = op.new_sheet(lname="N400 component areas")
    table.get_book().name = "PeakAreas"
    table.name = "N400"
    items = [row for row in records(data / "summary.csv") if row["model"] == "main"]
    keys = [
        "spectrum",
        "label",
        "BE_N400_eV",
        "fit_param_eV",
        "FWHM_eV",
        "height_CPS",
        "area_CPS_eV",
        "share_pct",
        "nRMSE_pct",
    ]
    table.cols = len(keys)
    for i, k in enumerate(keys):
        table.from_list(i, [row[k] if i < 2 else float(row[k]) for row in items], lname=k)
    notes = op.new_sheet(lname="Display extension only")
    notes.get_book().name = "TailInfo"
    notes.cols = len(EDGE_HEADER)
    rows = records(dest / "Tail_parameters.csv")
    for i, k in enumerate(EDGE_HEADER):
        notes.from_list(i, [r[k] for r in rows], lname=k)

    for idx in range(0, len(numbers), 3):
        ids = numbers[idx : idx + 3]
        graphs = []
        for n in ids:
            for sp in ORDER:
                key = f"S{n}_{sp}"
                graphs.append(draw(op, prepare_one(data, key, groups[key]), figures))
        names = "+char(10)$+".join('"' + s.name + '"' for s in graphs)
        op.lt_exec(
            f"merge_graph option:=specified graphs:={names} row:={len(ids)} col:=2 keep:=1 width:=18 height:={7.5 * len(ids)} unit:=inch scalemode:=frame xgap:=5 ygap:=4 leftmg:=4 rightmg:=2 topmg:=2 bottommg:=4;"
        )
        op.wait("r")
        merged = op.find_graph()
        if not merged or len(merged) != len(graphs):
            raise RuntimeError("Origin 拼图的图层数异常")
        merged.name = "XPSset" + str(idx // 3 + 1)
        for i in range(len(graphs)):
            layer = merged[i]
            if len(layer.plot_list()) != (10 if i % 2 == 0 else 8) or not all(
                abs(layer.get_float(ax + ".thickness") - 3) < 1e-5 for ax in ("x", "x2", "y", "y2")
            ):
                raise RuntimeError("请复核拼图中的曲线数量或边框")
        base = "XPS_" + "_".join("S" + str(n) for n in ids)
        export(merged, dest / (base + ".png"), width=4600)
        export(merged, dest / (base + ".pdf"))
    target = dest / "XPS_N400.opju"
    if target.exists():
        raise FileExistsError(target)
    op.wait("r")
    op.save(str(target))
    if not target.is_file() or target.stat().st_size < 100:
        raise RuntimeError("Origin 未写出有效工程文件")


def launch(data, dest):
    if os.name != "nt":
        raise RuntimeError("Origin 绘图需要 Windows。曲线表已保存。")
    # Execute in a new COM server, with its own embedded Python. Never attach or clear.
    with tempfile.TemporaryDirectory(prefix="xps_plot_") as folder:
        loader = Path(folder) / "plot.py"
        if any(c in str(loader) for c in '"%$;\r\n'):
            raise ValueError("请使用不含特殊字符的临时目录")
        status = Path(folder) / "result.txt"
        ids = Path(folder) / "ids.txt"
        loader.write_text(
            f"""from pathlib import Path
import os, runpy, traceback
def _xps_n400_entry():
    result=Path({str(status)!r})
    try:
        previous=set(map(int,Path({str(ids)!r}).read_text(encoding="ascii").split()))
        if os.getpid() in previous:
            raise RuntimeError("Refusing to draw in an existing process")
        module=runpy.run_path({str(Path(__file__).resolve())!r})
        module["render_origin"](Path({str(data)!r}), Path({str(dest)!r}), previous)
    except BaseException:
        result.write_text(traceback.format_exc(),encoding="utf-8")
    else:
        result.write_text("OK",encoding="utf-8")
_xps_n400_entry()
""",
            encoding="utf-8",
        )
        command = r"""
$ErrorActionPreference = 'Stop'
$existing = @(Get-Process | ForEach-Object { [string]$_.Id })
[IO.File]::WriteAllLines($env:XPS_PID_FILE,[string[]]$existing,[Text.Encoding]::ASCII)
$org = New-Object -ComObject 'Origin.Application'
try {
    $fresh = @(Get-Process -Name 'Origin*' -ErrorAction SilentlyContinue |
        Where-Object { $existing -notcontains [string]$_.Id })
    if ($fresh.Count -ne 1) { throw 'Could not identify a unique new Origin instance.' }
    $ok = $org.Execute(('run -pyf "' + $env:XPS_PY_FILE + '";'))
    for ($i=0; $i -lt 900 -and !(Test-Path -LiteralPath $env:XPS_RESULT); $i++) {
        Start-Sleep -Milliseconds 500
    }
} finally {
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($org)
}
"""
        env = dict(
            os.environ, XPS_PID_FILE=str(ids), XPS_PY_FILE=loader.as_posix(), XPS_RESULT=str(status)
        )
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            env=env,
            check=True,
            timeout=1200,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if not status.is_file():
            raise RuntimeError("未收到 Origin 的绘制结果，请核查新实例及内置 Python")
        reply = status.read_text(encoding="utf-8")
        if reply != "OK":
            raise RuntimeError(reply)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--prepare-only", action="store_true", help="只写绘图数据，不启动 Origin")
    args = parser.parse_args()
    data, dest = args.data.resolve(), args.dest.resolve()
    if not (data / "summary.csv").is_file():
        parser.error("分析目录内未找到 summary.csv")
    if dest.exists():
        parser.error("输出目录必须是未使用的新路径")
    dest.mkdir(parents=True)
    count = prepare(data, dest)
    print(f"{2 * count} spectra prepared in {dest}")
    if not args.prepare_only:
        launch(data, dest)
        print(dest / "XPS_N400.opju")


if __name__ == "__main__":
    main()
