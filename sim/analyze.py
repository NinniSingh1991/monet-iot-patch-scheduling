"""Summaries and tests for the Python experiments (results/python/*.csv).

Operating point of a lambda policy, chosen without looking at the test seeds: on the
tuning seeds (1-10), per class, the lambda with the lowest mean carbon among those
whose mean exposure is at most EXPOSURE_BUDGET (1.10) times that of the best-exposure
baseline (lowest mean exposure of the non-lambda baselines). Reported numbers and tests use seeds 11-20 only.
Tests: two-sided Wilcoxon signed-rank, paired by seed, Holm-corrected per class.
Paired view of the proposed policy against immediate patching with and without multicast:
per-campaign reductions, campaigns won, a paired bootstrap 95% interval of the reduction of the
mean (10,000 resamples of the ten seeds) and the Spearman correlation of the per-campaign
reduction with the campaign's EPSS value.
Output: results/python/summary_*.csv, operating_points.csv, tests.csv, paired.csv
"""
import re
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr, t as t_dist, wilcoxon

ROOT = Path(__file__).resolve().parent.parent / "results" / "python"
TUNE, TEST = range(1, 11), range(11, 21)
EXPOSURE_BUDGET = 1.10   # exposure may exceed the best baseline by at most 10%
METRICS = ["carbon_g", "exposure", "dev_j_mean", "deadline_miss", "battery_blocked", "peak_cell_util"]


def family(name: str) -> str:
    return re.sub(r"\(lam=.*\)", "", name)


def lam_of(name: str) -> float:
    m = re.search(r"lam=([\d.e+-]+)", name)
    return float(m.group(1)) if m else np.nan


def ci95(x):
    """Half-width of the 95% t-interval of the mean."""
    x = np.asarray(x, float)
    return t_dist.ppf(0.975, len(x) - 1) * x.std(ddof=1) / np.sqrt(len(x)) if len(x) > 1 else np.nan


def holm(p):
    p = np.asarray(p, float)
    order = np.argsort(p)
    adj = np.empty_like(p)
    run = 0.0
    for i, k in enumerate(order):
        run = max(run, min(1.0, (len(p) - i) * p[k]))
        adj[k] = run
    return adj


def operating_points(df):
    df = df.assign(family=df.policy.map(family), lam=df.policy.map(lam_of))
    tune = df[df.seed.isin(TUNE)]
    rows = []
    for cls, x in tune.groupby("cls"):
        base = x[x.lam.isna()].groupby("policy").exposure.mean()
        cap, ref = EXPOSURE_BUDGET * float(base.min()), base.idxmin()
        for fam, y in x[x.lam.notna()].groupby("family"):
            m = y.groupby("lam")[["carbon_g", "exposure"]].mean()
            ok = m[m.exposure <= cap]
            lam = float(ok.carbon_g.idxmin()) if len(ok) else float(m.exposure.idxmin())
            rows.append({"cls": cls, "family": fam, "lam": lam, "exposure_ref": ref,
                         "meets_cap": bool(len(ok))})
    return pd.DataFrame(rows)


def paired(sel, n_boot=10_000):
    rows = []
    for cls, x in sel.groupby("cls"):
        prop = x[x.label == "proposed-forecast"].set_index("seed").sort_index()
        for other in ("immediate", "immediate+mcast"):
            ref = x[x.label == other].set_index("seed").loc[prop.index]
            a, b = prop.carbon_g.to_numpy(), ref.carbon_g.to_numpy()
            cut = 100 * (1 - a / b)
            rng = np.random.default_rng(0)
            i = rng.integers(0, a.size, size=(n_boot, a.size))
            boot = 100 * (1 - a[i].mean(axis=1) / b[i].mean(axis=1))
            rows.append({"cls": cls, "vs": other, "carbon_cut_pct": 100 * (1 - a.mean() / b.mean()),
                         "boot_lo": np.percentile(boot, 2.5), "boot_hi": np.percentile(boot, 97.5),
                         "campaigns": a.size, "carbon_lower": int((a < b).sum()),
                         "cut_min": cut.min(), "cut_max": cut.max(),
                         "exposure_higher": int((prop.exposure.to_numpy() > ref.exposure.to_numpy()).sum()),
                         "spearman_cut_epss": spearmanr(cut, prop.epss.to_numpy())[0]})
    return pd.DataFrame(rows)


def main():
    df = pd.read_csv(ROOT / "main.csv")
    ops = operating_points(df)
    ops.to_csv(ROOT / "operating_points.csv", index=False)
    df = df.assign(family=df.policy.map(family), lam=df.policy.map(lam_of))
    keep = df.lam.isna()
    for _, o in ops.iterrows():
        keep |= (df.cls == o.cls) & (df.family == o.family) & np.isclose(df.lam, o.lam)
    sel = df[keep & df.seed.isin(TEST)].copy()
    sel["label"] = np.where(sel.lam.isna(), sel.policy, sel.family)

    s = sel.groupby(["cls", "label"])[METRICS].agg(["mean", ci95])
    s.columns = [f"{a}_{b}" for a, b in s.columns]
    s.to_csv(ROOT / "summary_main.csv")

    tests = []
    for cls, x in sel.groupby("cls"):
        piv = {m: x.pivot(index="seed", columns="label", values=m) for m in ("carbon_g", "exposure", "dev_j_mean")}
        for prop in ("proposed-forecast", "proposed-online"):
            for other in piv["carbon_g"].columns:
                if other.startswith(("proposed", "oracle")):
                    continue
                for m, pv in piv.items():
                    a, b = pv[prop], pv[other]
                    try:
                        p = wilcoxon(a, b).pvalue
                    except ValueError:
                        p = 1.0
                    tests.append({"cls": cls, "proposed": prop, "vs": other, "metric": m,
                                  "mean_prop": a.mean(), "mean_other": b.mean(),
                                  "change_pct": 100 * (a.mean() - b.mean()) / b.mean() if b.mean() else np.nan,
                                  "p": p})
    t = pd.DataFrame(tests)
    t["p_holm"] = np.nan
    for (cls, m), idx in t.groupby(["cls", "metric"]).groups.items():
        t.loc[idx, "p_holm"] = holm(t.loc[idx, "p"])
    t.to_csv(ROOT / "tests.csv", index=False)
    pr = paired(sel)
    pr.to_csv(ROOT / "paired.csv", index=False)

    pd.set_option("display.width", 250)
    print(ops.to_string(index=False))
    cols = ["carbon_g_mean", "carbon_g_ci95", "exposure_mean", "dev_j_mean_mean", "deadline_miss_mean", "battery_blocked_mean"]
    print(s[cols].round(3).to_string())
    print(t[t.proposed == "proposed-forecast"].round(4).to_string(index=False))
    print(pr.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
