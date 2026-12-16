"""Join one or more analyzed groups by source sample, with optional checked HABD tables."""

import argparse
import csv
import json
import math
from pathlib import Path
from habd import load_fits

LABELS = ["NH2", "N_CONH", "NH3plus", "O_CONH", "COOH"]
NAMES = ["NH₂", "N–CONH", "NH₃⁺", "O–CONH", "COOH"]
IDS = ["批次", "来源目录", "测点", "组内编号"]


def read(f):
    with f.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def protect(s):
    if not isinstance(s, str):
        return s
    return "'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s


def gather(batches):
    data = {
        "分峰对比": [IDS + [s + " (%)" for s in NAMES] + ["校准量 (eV)", "复核提示"]],
        "峰参数": [
            IDS
            + [
                "谱区",
                "组分",
                "峰位 (eV)",
                "峰宽参数 (eV)",
                "实际 FWHM (eV)",
                "峰高 (CPS)",
                "面积 (CPS·eV)",
                "占比 (%)",
                "模型极差 (百分点)",
                "触界",
            ]
        ],
        "官能团与HABD": [
            IDS
            + ["C (at.%)", "N (at.%)", "O (at.%)"]
            + [s + " (at.%)" for s in NAMES]
            + ["HTML 主值 (mmol/g)", "独立对照 (mmol/g)", "元素定量对照 (mmol/g)", "备注"]
        ],
    }
    if len(set(batch[0] for batch in batches)) != len(batches):
        raise ValueError("请用不同名称标识各联合拟合组")
    for group, source, extra in batches:
        d = Path(source)
        meta = json.loads((d / "manifest.json").read_text(encoding="utf-8-sig"))
        if meta["status"] != "verified":
            raise ValueError("请先完成拟合核验")
        shares = load_fits(d / "summary.csv")
        main = {(r["spectrum"], r["label"]): r for r in read(d / "summary.csv") if r["model"] == "main"}
        qa = {r["spectrum"]: r["review"] for r in read(d / "diagnostics.csv")}
        values = {}
        if extra != "-":
            for row in read(Path(extra) / "HABD.csv"):
                j = int(row["Sample"])
                if "HABD_elemental_mmol_g" not in row:
                    row["HABD_elemental_mmol_g"] = row["HABD_main_mmol_g"]
                    row["HABD_main_mmol_g"] = row["HABD_html_MPD_TMC_mmol_g"]
                if j in values or row["model"] != "main":
                    raise ValueError(f"{group} HABD 记录重复或非主模型")
                values[j] = row
            if set(values) != {s["id"] for s in meta["samples"]}:
                raise ValueError(f"{group} 样品编号不匹配")
        for item in meta["samples"]:
            j = item["id"]
            ids = [group, Path(item["dir"]).name, item["point"], f"S{j}"]
            peaks = shares[j, "main"]
            msg = " / ".join(sp + " " + qa[f"S{j}_{sp}"] for sp in ("N1s", "O1s") if qa[f"S{j}_{sp}"])
            data["分峰对比"].append(ids + [peaks[k] for k in LABELS] + [item["shift_eV"], msg])
            for i, lab in enumerate(LABELS):
                sp = "N1s" if i < 3 else "O1s"
                row = main[f"S{j}_{sp}", lab]
                trial = [p[lab] for (idx, kind), p in shares.items() if idx == j]
                span = max(trial) - min(trial) if len(trial) > 1 else None
                nums = [
                    float(row[k])
                    for k in (
                        "BE_N400_eV",
                        "fit_param_eV",
                        "FWHM_eV",
                        "height_CPS",
                        "area_CPS_eV",
                        "share_pct",
                    )
                ]
                data["峰参数"].append(
                    ids + [sp, NAMES[i]] + nums + [span, "是" if int(row["at_limit"]) else "否"]
                )
            if j in values:
                r = values[j]
                if not all(
                    math.isclose(float(r[k + "_share_pct"]), peaks[k], abs_tol=1e-7) for k in LABELS
                ):
                    raise ValueError(f"{group} S{j} 的 HABD 与拟合数据不匹配")
                keys = [k + "_at_pct" for k in ["C", "N", "O"] + LABELS] + [
                    "HABD_main_mmol_g",
                    "HABD_independent_mmol_g",
                    "HABD_elemental_mmol_g",
                ]
                data["官能团与HABD"].append(
                    ids + [float(r[k]) if r[k] else None for k in keys] + [r["note"]]
                )
    return {
        k: [[protect(v) for v in row] for row in table] for k, table in data.items() if len(table) > 1
    }


def excel(dst, tables):
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import PatternFill, Font, Alignment
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    for title, table in tables.items():
        ws = wb.create_sheet(title)
        ws.sheet_view.showGridLines = False
        ws.freeze_panes = "E2"
        for row in table:
            ws.append(row)
        ws.auto_filter.ref = ws.dimensions
        for col, head in enumerate(table[0], 1):
            ws.column_dimensions[get_column_letter(col)].width = max(
                16,
                min(
                    48,
                    max(
                        sum(2 if ord(c) > 255 else 1 for c in str(r[col - 1]))
                        if isinstance(r[col - 1], str)
                        else 10
                        for r in table
                    )
                    + 4,
                ),
            )
        for i, row in enumerate(ws.iter_rows(), 1):
            ws.row_dimensions[i].height = 30 if i == 1 else 34
            for c in row:
                c.font = Font(
                    name="Microsoft YaHei", size=10, bold=i == 1, color="FFFFFF" if i == 1 else "193849"
                )
                fill = "174361" if i == 1 else ("EFF6F9" if i % 2 == 0 else "FFFFFF")
                col = table[0][c.column - 1]
                if i > 1 and ("复核" in col and c.value or col == "触界" and c.value == "是"):
                    fill = "FFE9C9"
                c.fill = PatternFill("solid", fgColor=fill)
                c.alignment = Alignment(vertical="center", horizontal="center", wrap_text=True)
                if isinstance(c.value, float):
                    c.number_format = "#,##0.0000" if "eV" in col or "mmol/g" in col else "#,##0.00"
    wb.save(dst)
    check = load_workbook(dst, read_only=True)
    for title, t in tables.items():
        assert check[title].max_row == len(t) and check[title].max_column == len(t[0])
    check.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--batch", action="append", nargs=3, required=True, metavar=("LABEL", "FIT", "HABD_OR_DASH")
    )
    parser.add_argument("--xlsx", action="store_true")
    args = parser.parse_args()
    tables = gather(args.batch)
    args.out.mkdir(parents=True)
    for key, table in tables.items():
        with (args.out / (key + ".csv")).open("x", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(table)
    if args.xlsx:
        excel(args.out / "XPS_comparison.xlsx", tables)
    print(args.out)
