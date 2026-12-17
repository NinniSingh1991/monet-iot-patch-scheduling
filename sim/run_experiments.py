"""Main Python experiments. Writes one row per (experiment, class, seed, policy) to
results/python/<experiment>.csv. Usage: python run_experiments.py <experiment> [seeds]

Experiments
  main         all policies, lambda sweep for the proposed and oracle policies
  sensitivity  proposed vs baselines with one setting changed at a time
  ablation     proposed without multicast / without carbon / without wake alignment

A seed fixes the fleet, the campaign start hour in 2025 and the vulnerability drawn
from the EPSS pool of the class; the same seed is used for every policy (paired).
"""
import re
import sys
import time
from dataclasses import replace
from pathlib import Path

import pandas as pd

from engine import simulate
from params import Params
from policies import (BatteryThreshold, CarbonGreedy, ForecastLookahead, Immediate,
                      Nightly, OnlineThreshold, Oracle, RiskRanked)

OUT = Path(__file__).resolve().parent.parent / "results" / "python"
CLASSES = ("kev", "high", "other")
LAMBDAS = (0.01, 0.03, 0.1, 0.3, 1, 3, 10, 30, 100, 300, 1000, 3000, 10000, 30000, 100000)


def baselines():
    return [Immediate(), Immediate(mcast=True), Nightly(), BatteryThreshold(),
            RiskRanked(), CarbonGreedy(), CarbonGreedy(mcast=True)]


def lam_policies(lams=LAMBDAS):
    out = []
    for lam in lams:
        out += [OnlineThreshold(lam), ForecastLookahead(lam), Oracle(lam)]
    return out


def sensitivity_settings(p):
    return {
        "base": p,
        "capacity x0.5": replace(p, capacity_scale=0.5),
        "capacity x1.5": replace(p, capacity_scale=1.5),
        "mcast factor 0.4": replace(p, mcast_rate_factor=0.4),
        "mcast factor 1.0": replace(p, mcast_rate_factor=1.0),
        "rural share 0.2": replace(p, rural_share=0.2),
        "rural share 0.8": replace(p, rural_share=0.8),
        "patch 150 KB": replace(p, patch_bytes=150 * 1024),
        "background 0.6": replace(p, background_load=0.6),
        "devices/cell 100": replace(p, devices_per_cell=100),
        "devices/cell 400": replace(p, devices_per_cell=400),
        "RAN 7.5 W (in-band)": replace(p, ran_active_w=7.5),
    }


def run(exp: str, seeds):
    OUT.mkdir(parents=True, exist_ok=True)
    p = Params()
    rows = []
    t0 = time.time()
    if exp == "main":
        jobs = [("base", p, baselines() + lam_policies())]
    elif exp == "sensitivity":
        # each lambda policy runs at the operating point chosen on the tuning seeds of
        # the main experiment (operating_points.csv from analyze.py), per class
        op = pd.read_csv(OUT / "operating_points.csv")
        make = {"proposed-online": OnlineThreshold, "proposed-forecast": ForecastLookahead,
                "oracle": Oracle}
        fixed = {(r.cls, r.family): r.lam for r in op.itertuples()}
        jobs = [(k, v, None) for k, v in sensitivity_settings(p).items()]
    elif exp == "ablation":
        jobs = [("base", p, [OnlineThreshold(l, mcast=False) for l in LAMBDAS]
                 + [ForecastLookahead(l, mcast=False) for l in LAMBDAS])]
    else:
        raise SystemExit(f"unknown experiment {exp}")
    parts = OUT / f"{exp}_parts"      # one file per setting, so an interrupted run resumes
    parts.mkdir(exist_ok=True)
    frames = []
    for setting, prm, pols in jobs:
        part = parts / (re.sub(r"[^\w.]+", "_", setting) + ".csv")
        if part.exists():
            frames.append(pd.read_csv(part))
            print(f"{setting}: kept {part.name}", flush=True)
            continue
        rows = []
        for cls in CLASSES:
            if exp == "sensitivity":
                pols = baselines() + [make[fam](fixed[(cls, fam)]) for fam in make]
            for seed in seeds:
                for pol in pols:
                    r = simulate(pol, prm, seed=seed, cls=cls)
                    r["setting"] = setting
                    rows.append(r)
        pd.DataFrame(rows).to_csv(part, index=False)
        frames.append(pd.DataFrame(rows))
        print(f"{setting}: {len(rows)} rows, {time.time() - t0:.0f} s", flush=True)
    df = pd.concat(frames, ignore_index=True)
    df.to_csv(OUT / f"{exp}.csv", index=False)
    return df


if __name__ == "__main__":
    exp = sys.argv[1]
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    run(exp, range(1, n + 1))
