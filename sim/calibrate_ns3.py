"""Turns ns-3 (LENA-NB) grid outputs into the values the Python model uses.

Input: results/ns3/<batch>_dl/<artifact>/g_n{N}_c{cell}_p{bytes}_s{seed}_{patch.csv,Energy.log}
Per device, download energy = energy used in the patch run - energy used in the
baseline run (patchBytes=0) with the same N, cell size and seed (same devices, same
positions, same start times).

Output: results/ns3/calibration_devices.csv (one row per device and run) and
        results/ns3/calibration_summary.csv (per CE level, N, cell, patch size).
"""
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent / "results" / "ns3"
TAG = re.compile(r"s_n(\d+)_c(\d+)_p(\d+)_s(\d+)_patch\.csv$")


def load_run(folder: Path, tag: str) -> pd.DataFrame | None:
    p, e = folder / f"{tag}_patch.csv", folder / f"{tag}_Energy.log"
    if not (p.exists() and e.exists()):
        return None
    patch = pd.read_csv(p)
    energy = pd.read_csv(e, header=None, names=["imsi", "ce", "rem_j", "frac"])
    energy["used_j"] = 18000.0 - energy.rem_j          # LENA-NB battery starts at 18 kJ
    return patch.merge(energy[["imsi", "ce", "used_j"]], on="imsi")


def collect() -> pd.DataFrame:
    rows = []
    for f in ROOT.glob("*_dl/*/s_n*_patch.csv"):   # stable-range batch
        m = TAG.search(f.name)
        n, cell, pb, seed = map(int, m.groups())
        if pb == 0:
            continue
        run = load_run(f.parent, f.name[:-len("_patch.csv")])
        base = load_run(f.parent, f"s_n{n}_c{cell}_p0_s{seed}")
        if run is None or base is None:
            print("missing pair for", f.name, file=sys.stderr)
            continue
        d = run.merge(base[["imsi", "used_j", "ce"]], on="imsi", suffixes=("", "_base"))
        d["dl_j"] = d.used_j - d.used_j_base
        d["n"], d["cell_m"], d["seed"] = n, cell, seed
        rows.append(d)
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def main():
    d = collect()
    if d.empty:
        print("no paired runs yet")
        return
    # Devices still downloading when the run ends report duration -1: their rate uses the
    # time elapsed up to the end of the run (window 600 s + drain 3000 s = 3600 s).
    elapsed = np.where(d.duration_s > 0, d.duration_s, 3600.0 - d.start_s)
    d["goodput_bps"] = np.where(d.received_bytes > 0, d.received_bytes * 8 / elapsed, np.nan)
    d.to_csv(ROOT / "calibration_devices.csv", index=False)
    if (d.ce != d.ce_base).any():
        print("WARNING: CE level differs between patch and baseline run for",
              int((d.ce != d.ce_base).sum()), "devices")
    g = d.groupby(["cell_m", "n", "patch_bytes", "ce"])
    s = g.agg(devices=("imsi", "size"), done=("done", "mean"),
              dur_med_s=("duration_s", "median"),
              goodput_med_bps=("goodput_bps", "median"),
              dl_j_med=("dl_j", "median"), dl_j_mean=("dl_j", "mean"),
              base_j_med=("used_j_base", "median")).reset_index()
    s.to_csv(ROOT / "calibration_summary.csv", index=False)
    pd.set_option("display.width", 200)
    print(s.round(2).to_string(index=False))
    # Coverage mix actually produced by ns-3, per cell size
    mix = d.drop_duplicates(["cell_m", "n", "seed", "imsi"]).groupby("cell_m").ce.value_counts(normalize=True)
    print("\nCE mix per cell size:\n", mix.round(3).to_string())
    # Linear energy model per CE level: dl_j = a + b * bytes actually received
    print("\nEnergy fit dl_j = a + b*received_bytes (devices that received data):")
    for ce, x in d[d.received_bytes > 0].groupby("ce"):
        if x.received_bytes.nunique() < 2:
            continue
        b, a = np.polyfit(x.received_bytes, x.dl_j, 1)
        pred = a + b * x.received_bytes
        mape = float((abs(pred - x.dl_j) / x.dl_j).mean() * 100)
        print(f"  CE{ce}: a={a:.2f} J, b={b * 1024:.4f} J/KB, n={len(x)}, MAPE={mape:.1f}%")


if __name__ == "__main__":
    main()
