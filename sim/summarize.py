"""Summary tables for the sensitivity and ablation experiments (test seeds 11-20).

Run after analyze.py (needs operating_points_main.csv).
Output: results/python/summary_sensitivity.csv, results/python/summary_ablation.csv
"""
from pathlib import Path

import pandas as pd
from scipy.stats import wilcoxon

RES = Path(__file__).resolve().parent.parent / "results" / "python"


def sensitivity():
    d = pd.read_csv(RES / "sensitivity.csv")
    d = d[d.seed >= 11].copy()
    d["fam"] = d.policy.str.replace(r"\(lam=.*\)", "", regex=True)
    out = []
    for (st, c), x in d.groupby(["setting", "cls"], sort=False):
        a = x[x.fam == "proposed-forecast"].sort_values("seed")
        b = x[x.fam == "immediate+mcast"].sort_values("seed")
        i = x[x.fam == "immediate"].sort_values("seed")
        dc = (a.carbon_g.mean() / b.carbon_g.mean() - 1) * 100
        de = (a.exposure.mean() / b.exposure.mean() - 1) * 100
        p = wilcoxon(a.carbon_g.values, b.carbon_g.values).pvalue
        out.append([st, c, round(dc, 1), round(de, 1), round(p, 4),
                    round((a.carbon_g.mean() / i.carbon_g.mean() - 1) * 100, 1), round(a.dev_j_mean.mean(), 1)])
    o = pd.DataFrame(out, columns=["setting", "cls", "dC_vs_imm+mc%", "dE_vs_imm+mc%", "p_carbon", "dC_vs_imm%", "dev_J"])
    o.to_csv(RES / "summary_sensitivity.csv", index=False)
    print(o.to_string(index=False))


def ablation():
    a = pd.read_csv(RES / "ablation.csv")
    m = pd.read_csv(RES / "main.csv")
    op = pd.read_csv(RES / "operating_points_main.csv")
    a, m = a[a.seed >= 11], m[m.seed >= 11]
    rows = []
    for c in ["kev", "high", "other"]:
        lam = op[(op.cls == c) & (op.family == "proposed-forecast")].lam.iloc[0]

        def g(df, name):
            x = df[(df.cls == c) & (df.policy == name)]
            return x.carbon_g.mean(), x.exposure.mean()

        for lab, df, name in [("immediate", m, "immediate"), ("immediate+mcast", m, "immediate+mcast"),
                              ("proposed-forecast", m, f"proposed-forecast(lam={lam:g})"),
                              ("forecast, no mcast", a, f"proposed-forecast-nomcast(lam={lam:g})")]:
            cg, e = g(df, name)
            rows.append([c, lab, lam, round(cg), round(e, 2)])
    o = pd.DataFrame(rows, columns=["cls", "policy", "lam", "carbon_g", "exposure"])
    o.to_csv(RES / "summary_ablation.csv", index=False)
    print(o.to_string(index=False))


if __name__ == "__main__":
    sensitivity()
    ablation()
