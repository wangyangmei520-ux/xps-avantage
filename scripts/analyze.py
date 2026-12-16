"""One joint fit per invocation. Input directories retain their command-line order."""

import argparse, csv, hashlib, json, sys, struct
from pathlib import Path
import numpy as np
from vgd import readspec, exposure, atomic_percent


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def writecsv(path, header, data):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(data)


def load_data(folders, chosen):
    spectra, meta, quant, warnings = {}, [], [], []
    seen = set()
    for j, src in enumerate(folders, 1):
        suffix = "_0" if j in chosen else ""
        item = {"id": j, "dir": str(src), "suffix": suffix, "files": {}, "point": ""}
        if not src.is_dir():
            raise ValueError(f"找不到样品文件夹 {src}")
        pts = set()
        for sp in ("N1s", "O1s", "C1s", "Survey"):
            stem = "XPS Survey" if sp == "Survey" else f"{sp} Scan"
            f = src / (stem + suffix + ".VGD")
            if not f.is_file():
                if sp in ("N1s", "O1s"):
                    raise FileNotFoundError(f"找不到选定版本 {f}，未自动替换")
                continue
            x, y, md = readspec(f)
            t = exposure(md)
            point = md.get("Parent Experiment Object Name", "")
            if point:
                pts.add(point)
            item["files"][sp] = {
                "filename": f.name,
                "sha256": digest(f),
                "seconds": t,
                "pass_eV": md.get("PassEnergy"),
                "points": len(y),
                "step_eV": round(float(x[0] - x[1]), 6),
            }
            if sp in ("N1s", "O1s"):
                spectra[f"S{j}_{sp}"] = (x, y / t)
                center = 400 if sp == "N1s" else 532
                if abs(float(x[y.argmax()]) - center) > 4 or np.ptp(y) <= 0:
                    raise ValueError(f"{f} 强峰不在预期位置或信号无起伏，请先确认谱区")
        if len(pts) > 1:
            raise ValueError(f"{src} 内各谱测点不一致 {pts}")
        item["point"] = next(iter(pts), "")
        signature = tuple(item["files"][s]["sha256"] for s in ("N1s", "O1s"))
        if signature in seen:
            raise ValueError(f"{src} N、O 谱与前面样品完全重复")
        seen.add(signature)
        sheet = src.with_suffix(".xls")
        if sheet.is_file():
            try:
                q, matched = atomic_percent(sheet, item["point"], src, suffix)
                quant.append([j] + q)
                item["atomic_source"] = {
                    "name": sheet.name,
                    "sha256": digest(sheet),
                    "CPS_verified_against": matched,
                }
            except (
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                RuntimeError,
                OverflowError,
                UnicodeError,
                AssertionError,
                struct.error,
                OSError,
                StopIteration,
            ) as exc:
                warnings.append(f"{sheet} 无法自动取得 C/N/O 定量，需人工核实。{exc}")
        else:
            warnings.append(f"S{j} 没有同名 Avantage .xls 峰表，未推算原子百分比")
        meta.append(item)
    for sp in ("N1s", "O1s"):
        params = {(s["files"][sp]["pass_eV"], s["files"][sp]["step_eV"]) for s in meta}
        if len(params) != 1:
            raise ValueError(f"{sp} 通能或步长不同，先按仪器设置分组再做联合拟合 {params}")
    return spectra, meta, quant, warnings


def check_tables(out, items, data):
    with (out / "summary.csv").open(encoding="utf-8-sig") as f:
        summary = [r for r in csv.DictReader(f) if r["model"] == "main"]
    with (out / "shifts.csv").open(encoding="utf-8-sig") as f:
        shifts = {int(r["Sample"]): float(r["Shift_eV"]) for r in csv.DictReader(f)}
    audit = []
    for item in items:
        j = item["id"]
        item["shift_eV"] = shifts[j]
        for sp, labels in [("N1s", ["NH2", "N_CONH", "NH3plus"]), ("O1s", ["O_CONH", "COOH"])]:
            key = f"S{j}_{sp}"
            rr = [r for r in summary if r["spectrum"] == key]
            pk = {r["label"]: r for r in rr}
            if len(rr) != len(labels) or set(pk) != set(labels):
                raise ValueError(f"{key} 峰种类或数量错误")
            if sp == "N1s" and abs(float(pk["N_CONH"]["BE_N400_eV"]) - 400) > 1e-6:
                raise ValueError(key + " 主峰校准失败")
            if abs(sum(float(r["share_pct"]) for r in rr) - 100) > 1e-5:
                raise ValueError(key + " 占比不闭合")
            m = np.loadtxt(out / f"{key}_main.csv", delimiter=",", skiprows=1, encoding="utf-8-sig")
            x, y = data[key]
            ix = np.argmin(abs((x + shifts[j])[:, None] - m[:, 0]), axis=0)
            if not (
                np.isfinite(m).all()
                and np.all(np.diff(ix) == 1)
                and np.allclose(x[ix] + shifts[j], m[:, 0], atol=1e-6, rtol=0)
                and np.allclose(y[ix], m[:, 1], atol=1e-6, rtol=0)
            ):
                raise ValueError(key + " 与输入实测谱不符")
            err = float(np.max(abs(m[:, 3] - m[:, 2] - m[:, 5:].sum(axis=1))))
            if err > 1e-5 or np.max(abs(m[:, 1] - m[:, 3] - m[:, 4])) > 1e-5:
                raise ValueError(key + " 拟合曲线或残差未闭合")
            flags = any(str(r.get("at_limit", "0")).lower() not in ("0", "false", "0.0", "") for r in rr)
            audit.append([key, len(m), err, shifts[j], int(flags), item["point"]])
    writecsv(
        out / "checks.csv", ["spectrum", "n", "max_error_CPS", "shift_eV", "at_limit", "point"], audit
    )
    return [r[0] for r in audit if r[4]]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("output", type=Path)
    ap.add_argument("folders", nargs="+", type=Path, help="按顺序列出 .DATA 目录，不自动递归")
    ap.add_argument(
        "--use-0",
        nargs="+",
        type=int,
        default=[],
        metavar="ID",
        help="按输入次序从 1 起选择使用 _0 文件的样品",
    )
    ap.add_argument(
        "--aligned",
        nargs="+",
        type=int,
        default=[],
        metavar="ID",
        help="拟合前已经粗对齐的谱，仍执行最终 N 400 校准",
    )
    ap.add_argument("--starts", type=int, default=48)
    ap.add_argument("--sensitivity", action="store_true")
    ap.add_argument("--inspect-only", action="store_true")
    args = ap.parse_args()
    dirs = [f.expanduser().resolve() for f in args.folders]
    out = args.output.expanduser().resolve()
    if not set(args.use_0 + args.aligned) <= set(range(1, len(dirs) + 1)) or args.starts < 1:
        ap.error("无效的样品序号或拟合起点数")
    if out.exists() or any(out.is_relative_to(d) for d in dirs):
        ap.error("请指定原始数据目录以外尚不存在的输出目录")
    data, items, q, warnings = load_data(dirs, set(args.use_0))
    meta = {
        "schema": 2,
        "samples": items,
        "controls": {
            "aligned": args.aligned,
            "starts": args.starts,
            "sensitivity": args.sensitivity,
            "reference_eV": 400.0,
        },
        "warnings": warnings,
    }
    for s in items:
        print(f"S{s['id']}  {s['dir']}  {s['point']}  {s['files']['N1s']['filename']}")
    for w in warnings:
        print(w, file=sys.stderr)
    out.mkdir(parents=True)
    if q:
        writecsv(out / "atomic.csv", ["Sample", "C", "N", "O"], q)

    def save(status):
        meta["status"] = status
        (out / "manifest.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    save("inspected")
    if args.inspect_only:
        return
    from fit import fit_batch

    fit_batch(data, out, starts=args.starts, sensitivity=args.sensitivity, aligned=set(args.aligned))
    flagged = check_tables(out, items, data)
    if flagged:
        print("检查约束触界 " + ", ".join(flagged), file=sys.stderr)
    meta["at_limit"] = flagged
    save("verified")
    print(out / "summary.csv")


if __name__ == "__main__":
    main()
