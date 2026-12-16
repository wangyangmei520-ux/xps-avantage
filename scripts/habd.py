"""Compute MPD–TMC group contributions and HABD from an XPS fit directory."""

import argparse
import csv
import math
import re
from pathlib import Path

# g/mol, in alpha (carboxyl), beta (amide), gamma (amine) order.
UNIT_MASS = (70.047, 106.104, 54.072)
HTML_ALPHA = 265.48 / 3 - 35.5 + 17
HTML_GAMMA = 108.14 / 2
HTML_MASS = (HTML_ALPHA, HTML_ALPHA + HTML_GAMMA - 18, HTML_GAMMA)
PEAKS = {"N1s": ("N_CONH", "NH2", "NH3plus"), "O1s": ("O_CONH", "COOH")}
# Sensitivity variants in the original workbook, excluding alternate data sources.
VARIANTS = ("main", "equal", "p080", "linear", "end3", "end7", "extend05", "narrow05")


def read_rows(path, required):
    with path.open(encoding="utf-8-sig", newline="") as f:
        source = csv.DictReader(f)
        fields = source.fieldnames or []
        missing = set(required) - set(fields)
        if missing or len(fields) != len(set(fields)):
            raise ValueError(f"{path} 列名重复或缺少 {sorted(missing)}")
        for line, row in enumerate(source, 2):
            if None in row or any(row[key] is None for key in required):
                raise ValueError(f"{path} 第 {line} 行列数异常")
            yield row


def percent(text, field):
    v = float(text)
    if not math.isfinite(v) or not 0 <= v <= 100:
        raise ValueError(f"{field} 需在 0–100 之间")
    return v


def load_fits(path):
    fits = {}
    for row in read_rows(path, ["spectrum", "model", "label", "share_pct"]):
        kind = row["model"].strip()
        if kind not in VARIANTS:
            continue
        match = re.fullmatch(r"S([1-9][0-9]*)_(N1s|O1s)", row["spectrum"].strip())
        if not match:
            if row["spectrum"].endswith(("_N1s", "_O1s")):
                raise ValueError(f"无法识别谱名 {row['spectrum']}")
            continue
        key = int(match[1]), kind
        label = row["label"].strip()
        parts = fits.setdefault(key, {})
        if label not in PEAKS[match[2]] or label in parts:
            raise ValueError(f"{key} 峰归属错误或重复 {label}")
        parts[label] = percent(row["share_pct"], label)
    for key, parts in fits.items():
        for region, peaks in PEAKS.items():
            if any(label not in parts for label in peaks):
                raise ValueError(f"{key} 缺少 {region} 分峰")
            if abs(sum(parts[label] for label in peaks) - 100) > 0.05:
                raise ValueError(f"{key} 的 {region} 分峰之和偏离 100%，请检查是否使用了小数比例")
        if (key[0], "main") not in fits:
            raise ValueError(f"S{key[0]} 缺少主拟合")
    if not fits:
        raise ValueError("未找到 S1_N1s / S1_O1s 形式的主拟合")
    return fits


def load_atomic(path):
    values = {}
    for row in read_rows(path, ["Sample", "N", "O"]):
        sample = int(row["Sample"])
        if sample <= 0 or sample in values:
            raise ValueError(f"样品编号错误或重复 {sample}")
        c = percent(row["C"], "C") if (row.get("C") or "").strip() else None
        n, o = (percent(row[k], k) for k in ("N", "O"))
        if n <= 0 or o <= 0 or (c or 0) + n + o > 100.05:
            raise ValueError(f"S{sample} 请核对元素 at.% 和样品编号")
        if (c or 0) + n + o <= 1.001:
            raise ValueError(f"S{sample} 请用 0–100 的 at.% 表示元素含量")
        values[sample] = (c, n, o)
    return values


def estimate(sample, model, peaks, atomic):
    n2, n1, n3, o2, o1 = [peaks[k] for k in (*PEAKS["N1s"], *PEAKS["O1s"])]
    c, n, o = atomic if atomic else (None, None, None)
    flags = []
    at = {
        k: peaks[k] * value / 100 if value is not None else None
        for region, value in [("N1s", n), ("O1s", o)]
        for k in PEAKS[region]
    }
    alpha = beta = gamma = mass = gap = elemental = None
    if atomic:
        beta = at["N_CONH"]
        gamma = at["NH2"] + at["NH3plus"]
        gap = at["O_CONH"] - beta
        alpha = (o - beta) / 2
        if alpha < 0:
            flags.append("O 小于酰胺 N，元素定量对照不成立")
        else:
            mass = sum(a * b for a, b in zip((alpha, beta, gamma), UNIT_MASS))
            if mass > 0:
                elemental = 1000 * beta / mass
    else:
        flags.append("缺少同测点元素定量，元素定量对照与原子贡献留空")
    rn = (n1 + n3) / n2 if n2 else None
    ro = o1 / o2 if o2 else None
    control = html = None
    if rn is None or ro is None:
        flags.append("酰胺峰为零，无法计算独立对照和 HTML 主值")
    else:

        def ratio_value(ma, mb, mg):
            return 1000 / (ma * ro / 2 + mb + mg * rn)

        control = ratio_value(*UNIT_MASS)
        html = ratio_value(*HTML_MASS)
    return {
        "Sample": sample,
        "model": model,
        "HABD_main_mmol_g": html,
        "HABD_elemental_mmol_g": elemental,
        "HABD_independent_mmol_g": control,
        "HABD_html_MPD_TMC_mmol_g": html,
        "C_at_pct": c,
        "N_at_pct": n,
        "O_at_pct": o,
        **{f"{k}_share_pct": v for k, v in peaks.items()},
        **{f"{k}_at_pct": v for k, v in at.items()},
        "O_CONH_minus_N_CONH_pp": gap,
        "alpha": alpha,
        "beta": beta,
        "gamma": gamma,
        "mass_sum_g": mass,
        "O_ratio": ro,
        "N_ratio": rn,
        "note": "；".join(flags),
    }


def save(path, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def calculate(source, output, atomic_path=None):
    fits = load_fits(source / "summary.csv")
    path = atomic_path if atomic_path is not None else source / "atomic.csv"
    atomic = load_atomic(path) if atomic_path is not None or path.exists() else {}
    ids = sorted({key[0] for key in fits})
    if set(atomic) - set(ids):
        raise ValueError("定量表包含无对应分峰的编号，请核对批次及样品映射")
    all_rows = [
        estimate(j, k, fits[j, k], atomic.get(j)) for j in ids for k in VARIANTS if (j, k) in fits
    ]
    main = [r for r in all_rows if r["model"] == "main"]
    output.mkdir(exist_ok=False, parents=True)
    save(output / "HABD.csv", main)
    if len(all_rows) > len(main):
        save(output / "HABD_sensitivity.csv", all_rows)
    for row in main:
        if row["note"]:
            print(f"S{row['Sample']}  {row['note']}")
    print(f"{len(main)} 个样品，{sum(r['HABD_main_mmol_g'] is not None for r in main)} 个有效主值")


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="包含 summary.csv 的拟合目录")
    parser.add_argument("output", type=Path, help="尚未创建的结果目录")
    parser.add_argument("--monomer", required=True, choices=["MPD-TMC"])
    parser.add_argument("--atomic", type=Path, help="定量 CSV，默认使用拟合目录下的 atomic.csv")
    args = parser.parse_args()
    try:
        calculate(args.source, args.output, args.atomic)
    except (ValueError, OSError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    cli()
