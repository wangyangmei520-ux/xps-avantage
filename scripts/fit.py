"""MPD–TMC XPS fit. NumPy, CPS, eV. No filesystem access outside out."""

import csv
import math
import re
import warnings
from pathlib import Path

import numpy as np

LABELS = {"N1s": ("NH2", "N_CONH", "NH3plus"), "O1s": ("O_CONH", "COOH")}
HEADER = (
    "spectrum,model,label,BE_N400_eV,fit_param_eV,FWHM_eV,height_CPS,"
    "area_CPS_eV,share_pct,nRMSE_pct,R2,at_limit,start_hits,starts"
).split(",")
TRIALS = {
    "main": {},
    "equal": {"common": True, "penalty": 0},
    "p080": {"penalty": 0.8},
    "linear": {"linear": True},
    "end3": {"edge": 3},
    "end7": {"edge": 7},
    "extend05": {"span": 0.5},
    "narrow05": {"span": -0.5},
}

# Product profile, with t = 2 * (BE - centre) / width parameter.
MIX = 0.30
K = math.log(2) * (1 - MIX)
A = math.sqrt(K / MIX)
AREA_FACTOR = math.pi * math.exp(A * A) * math.erfc(A) / (2 * math.sqrt(MIX))


def _half_height_ratio():
    lo, hi = 0.0, 1.2
    for _ in range(55):
        z = (lo + hi) / 2
        if math.exp(-K * z * z) / (1 + MIX * z * z) > 0.5:
            lo = z
        else:
            hi = z
    return (lo + hi) / 2


WIDTH_FACTOR = _half_height_ratio()


def _validate(data, aligned):
    ids = sorted(
        {int(m.group(1)) for key in data if (m := re.fullmatch(r"S([1-9]\d*)_(?:N1s|O1s)", key))}
    )
    if not ids:
        raise ValueError("Expected matched S1_N1s / S1_O1s scans")
    aligned_ids = set(ids) if aligned is True else set() if aligned is False else set(aligned)
    if not aligned_ids.issubset(ids):
        raise ValueError("Unknown sample numbers in aligned")
    scans, seeds = {}, {}
    for j in ids:
        for sp in LABELS:
            key = f"S{j}_{sp}"
            if key not in data:
                raise ValueError(f"Missing {key}")
            x, y = (np.asarray(a, dtype=float) for a in data[key])
            if (
                x.ndim != 1
                or x.shape != y.shape
                or x.size < 20
                or not np.isfinite(x).all()
                or not np.isfinite(y).all()
                or not np.all(np.diff(x) < 0)
                or not np.allclose(np.diff(x), x[1] - x[0], rtol=1e-4, atol=1e-7)
            ):
                raise ValueError(f"{key}: need finite, evenly spaced, descending BE and CPS")
            if np.ptp(y) <= 0:
                raise ValueError(f"{key}: constant spectrum")
            if sp == "N1s":
                seeds[j] = 0.0 if j in aligned_ids else 400.0 - x[y.argmax()]
            scans[key] = (x, y)
    return ids, scans, seeds


def _region(key, scan, seed, lo, hi, linear, edge):
    x, y = scan
    # Keep the raw grid precision and suppress roundoff at inclusive window edges.
    u = np.round(x + seed, 9)
    step = u[0] - u[1]
    if u[0] < hi - step or u[-1] > lo + step:
        raise ValueError(f"{key}: scan does not cover [{lo}, {hi}] eV")
    mask = (u >= lo) & (u <= hi)
    x, y = u[mask], y[mask]
    if len(x) < max(20, 2 * edge + 3):
        raise ValueError(f"{key}: insufficient points in fitting window")
    left, right = y[:edge].mean(), y[-edge:].mean()
    b = np.linspace(left, right, len(y))
    if not linear:
        for _ in range(100):
            r = y - b
            acc = np.r_[0.0, np.cumsum(0.5 * (r[:-1] + r[1:]))]
            if acc[-1] <= np.finfo(float).eps * np.sum(abs(y)):
                raise ValueError(f"{key}: non-positive Shirley integral")
            candidate = left + (right - left) * acc / acc[-1]
            delta = np.max(abs(candidate - b))
            b = candidate
            if delta < 1e-8:
                break
        if not np.isfinite(b).all() or delta >= 1e-6:
            raise ValueError(f"{key}: Shirley background did not converge")
    scale = np.max(y - b)
    if scale <= 0 or np.ptp(y) <= 0:
        raise ValueError(f"{key}: no positive peak in fitting window")
    return x, y, b, scale


def _profile(x, q):
    c, w, h = q.reshape(3, -1)
    t = 2 * (x[:, None] - c) / w
    t2 = t * t
    g = np.exp(-K * t2) / (1.0 + MIX * t2)
    v = h * g
    d = v * (K + MIX / (1.0 + MIX * t2)) / w
    return v, np.hstack((4 * t * d, 2 * t2 * d, g))


def _solve(objective, lower, upper, n, ns, initial_center, initial_height, width, starts):
    """Bounded damped Gauss–Newton with one nominal and several random starts."""
    rng = np.random.default_rng(38356)
    best, solution, losses = np.inf, None, []
    for idx in range(starts):
        q = rng.uniform(lower, upper)
        q[ns * n : 2 * ns * n] = np.tile(initial_height, ns) * rng.uniform(0.4, 1.4, ns * n)
        if idx == 0:
            q[: ns * n] = np.tile(initial_center, ns)
            q[ns * n : 2 * ns * n] = np.tile(initial_height, ns)
            q[2 * ns * n :] = width
        q = np.clip(q, lower, upper)
        damp = 1e-3
        for _ in range(300):
            r, jac = objective(q)
            grad = jac.T @ r
            loss = r @ r
            free = ~(
                ((q <= lower + 1e-11) & (grad < 0))
                | ((q >= upper - 1e-11) & (grad > 0))
                | (lower == upper)
            )
            if not free.any():
                break
            hess = jac[:, free].T @ jac[:, free]
            dq = np.zeros_like(q)
            reg = damp * np.diag(np.maximum(hess.diagonal(), 1e-13))
            try:
                dq[free] = np.linalg.solve(hess + reg, grad[free])
            except np.linalg.LinAlgError:
                damp *= 5
                continue
            trial = np.clip(q + dq, lower, upper)
            tr = objective(trial, False)
            new = tr @ tr
            if new < loss:
                q = trial
                damp = max(1e-12, damp / 3)
                if loss - new < 1e-15 * max(1, loss):
                    break
            else:
                damp *= 5
                if damp > 1e12:
                    break
        r = objective(q, False)
        score = r @ r
        losses.append(score)
        if score < best:
            best, solution = score, q.copy()
    if solution is None:
        raise ValueError("No finite solution")
    hits = int(sum(np.isclose(losses, best, rtol=1e-6, atol=1e-12)))
    return solution, hits


def _joint(sp, scans, ids, seeds, starts, *, common=False, penalty=0.4, linear=False, edge=5, span=0.0):
    is_n = sp == "N1s"
    bounds = (396.0, 404.0) if is_n else (527.0, 537.0)
    box = (1.25, 1.95) if is_n else (1.10, 2.60)
    low = np.array([397.90, 399.55, 401.0] if is_n else [530.30, 532.10])
    high = np.array([399.10, 400.35, 402.10] if is_n else [532.0, 534.50])
    n, ns = low.size, len(ids)
    nw = 1 if common else n
    regs = []
    for j in ids:
        key = f"S{j}_{sp}"
        regs.append(_region(key, scans[key], seeds[j], bounds[0] - span, bounds[1] + span, linear, edge))
    # q holds all centres, all normalized heights and the shared width parameter(s).
    qlen = 2 * ns * n + nw
    lower = np.r_[np.tile(low, ns), np.zeros(n * ns), np.full(nw, box[0])]
    upper = np.r_[np.tile(high, ns), np.full(n * ns, 1.5), np.full(nw, box[1])]
    maps = []
    total = sum(len(x) for x, *_ in regs)
    eye = np.eye(qlen)
    for i in range(ns):
        ix = np.arange(i * n, (i + 1) * n)
        widths = np.zeros(n, dtype=int) if common else np.arange(n)
        maps.append(eye[np.r_[ix, 2 * ns * n + widths, ix + ns * n]])
    # Penalize spread around the mean, not the absolute width.
    prior = np.zeros((nw, qlen))
    prior[:, -nw:] = math.sqrt(penalty) * (np.eye(nw) - np.ones((nw, nw)) / nw)

    def objective(q, jac=True):
        residuals, js = [], []
        for (x, y, bg, scale), mapping in zip(regs, maps):
            peaks, local_j = _profile(x, mapping @ q)
            mult = math.sqrt(total / ns / len(x))
            residuals.append(mult * ((y - bg) / scale - peaks.sum(1)))
            if jac:
                js.append((mult * local_j) @ mapping)
        if penalty and nw > 1:
            residuals.append(-prior @ q)
            if jac:
                js.append(prior)
        return (np.concatenate(residuals), np.vstack(js)) if jac else np.concatenate(residuals)

    sol, hits = _solve(
        objective,
        lower,
        upper,
        n,
        ns,
        [398.62, 399.94, 401.55] if is_n else [531.39, 533.11],
        [0.1, 0.97, 0.2] if is_n else [0.92, 0.32],
        1.55 if is_n else 1.85,
        starts,
    )
    results = {}
    for j, (x, y, bg, scale), mapping in zip(ids, regs, maps):
        q = mapping @ sol
        q[2 * n :] *= scale
        c, w, h = q.reshape(3, n)
        v = _profile(x, q)[0]
        pred = v.sum(1) + bg
        res = y - pred
        area = w * h * AREA_FACTOR
        if not np.isfinite(area).all() or sum(area) <= 0:
            raise ValueError(f"S{j}_{sp}: no fitted area")
        pct = area / sum(area) * 100
        bound = (
            np.isclose(c, low)
            | np.isclose(c, high)
            | np.isclose(w, box[0])
            | np.isclose(w, box[1])
            | np.isclose(h / scale, 0.0)
            | np.isclose(h / scale, 1.5)
        )
        results[j] = dict(
            x=x,
            y=y,
            bg=bg,
            pred=pred,
            res=res,
            v=v,
            c=c,
            w=w,
            fw=w * WIDTH_FACTOR,
            h=h,
            area=area,
            pct=pct,
            limit=bound,
            nrmse=100 * np.sqrt(np.mean(res * res)) / scale,
            r2=1 - res @ res / np.sum((y - y.mean()) ** 2),
            hits=hits,
            starts=starts,
        )
    return results


def _write(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(columns)
        writer.writerows(rows)


def fit_batch(data, out, starts=48, sensitivity=False, *, aligned=False):
    """Fit matched N/O spectra as one batch. Return {sample_int: BE_shift_eV}.

    A true aligned flag skips preliminary N-maximum alignment only. A set of
    sample IDs with pre-aligned spectra is also accepted for mixed input.
    """
    if not isinstance(starts, int) or starts < 1:
        raise ValueError("starts must be a positive integer")
    out = Path(out)
    ids, scans, seeds = _validate(data, aligned)
    models = {}
    for name, options in TRIALS.items():
        if not sensitivity and name != "main":
            continue
        k = starts if name == "main" else min(starts, 12)
        models[name] = {sp: _joint(sp, scans, ids, seeds, k, **options) for sp in LABELS}
    # Apply exactly one energy correction per sample, also to the O spectrum.
    shifts = {j: float(400.0 - (models["main"]["N1s"][j]["c"][1] - seeds[j])) for j in ids}
    rows, diagnostics, ranges = [], [], []
    for j in ids:
        offset = shifts[j] - seeds[j]
        for sp, labels in LABELS.items():
            key = f"S{j}_{sp}"
            x, y = scans[key]
            z = models["main"][sp][j]
            be = z["x"] + offset
            if sp == "N1s" and abs(z["c"][1] + offset - 400.0) > 1e-8:
                raise ValueError(f"{key}: N400 calibration failed")
            if not np.allclose(z["v"].sum(1) + z["bg"] + z["res"], z["y"], atol=1e-7, rtol=1e-12):
                raise ValueError(f"{key}: reconstruction failed")
            grid = np.searchsorted(-(x + shifts[j]), -be - 1e-7)
            if (
                np.any(grid >= len(x))
                or np.max(abs(x[grid] + shifts[j] - be)) > 1e-7
                or not np.array_equal(y[grid], z["y"])
            ):
                raise ValueError(f"{key}: original grid mismatch")
            _write(
                out / f"{key}_N400.csv",
                ["BE_N400_eV", "raw_CPS", "BE_original_eV"],
                zip(x + shifts[j], y, x),
            )
            _write(
                out / f"{key}_main.csv",
                ["BE_N400_eV", "raw_CPS", "Shirley_CPS", "fit_CPS", "residual_CPS"]
                + [label + "_net_CPS" for label in labels],
                np.column_stack([be, z["y"], z["bg"], z["pred"], z["res"], z["v"]]),
            )
            flags = []
            spread = np.ptp(z["w"])
            if spread >= 0.10:
                flags.append("width_spread_ge_0.10_eV")
            if np.any(z["limit"]):
                flags.append("at_limit")
            if min(z["pct"]) < 1e-5:
                flags.append("near_zero_component")
            if z["hits"] != z["starts"]:
                flags.append("multiple_start_losses")
            if starts < 2:
                flags.append("single_start")
            if flags:
                warnings.warn(f"{key}: check {', '.join(flags)}", stacklevel=2)
            diagnostics.append(
                [
                    key,
                    seeds[j],
                    shifts[j],
                    be[0],
                    be[-1],
                    spread,
                    z["nrmse"],
                    z["r2"],
                    z["hits"],
                    starts,
                    "|".join(flags),
                ]
            )
            for name, group in models.items():
                r = group[sp][j]
                if abs(sum(r["pct"]) - 100) > 1e-8:
                    raise ValueError(f"{key}: area ratio check failed")
                for i, label in enumerate(labels):
                    rows.append(
                        [
                            key,
                            name,
                            label,
                            r["c"][i] + offset,
                            r["w"][i],
                            r["fw"][i],
                            r["h"][i],
                            r["area"][i],
                            r["pct"][i],
                            r["nrmse"],
                            r["r2"],
                            int(r["limit"][i]),
                            r["hits"],
                            r["starts"],
                        ]
                    )
            if sensitivity:
                for i, label in enumerate(labels):
                    shares = [m[sp][j]["pct"][i] for m in models.values()]
                    ranges.append(
                        [j, sp, label, *shares, min(shares), max(shares), max(shares) - min(shares)]
                    )
    _write(out / "summary.csv", HEADER, rows)
    _write(out / "shifts.csv", ["Sample", "Shift_eV"], shifts.items())
    _write(
        out / "diagnostics.csv",
        [
            "spectrum",
            "seed_eV",
            "shift_eV",
            "high_eV",
            "low_eV",
            "width_spread_eV",
            "nRMSE_pct",
            "R2",
            "start_hits",
            "starts",
            "review",
        ],
        diagnostics,
    )
    if sensitivity:
        _write(
            out / "sensitivity.csv",
            ["Sample", "Spectrum", "Peak", *models, "min_pct", "max_pct", "range_pp"],
            ranges,
        )
    return shifts
