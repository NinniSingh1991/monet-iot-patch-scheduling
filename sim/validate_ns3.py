"""Hold-out check of the Python radio model against ns-3 (LENA-NB).

Radio model used by the Python simulator, per cell type (urban 2.5 km, rural 5 km) and
coverage level c, with k = devices downloading in the same cell and hour:
  1. device energy per KB: J_per_KB = alpha + beta * k (k clamped to the measured 20-50);
  2. cell capacity: bytes a cell delivers in one hour when overloaded, C_type; devices
     beyond the capacity are not served in that hour.
All of it is fitted on the 25 KB ns-3 runs only. The model then predicts the 50 KB runs
(energy per KB of completed downloads, share completed within the hour) and the error
is reported. Output: results/ns3/validation.csv and results/ns3/radio_fit.json.
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent / "results" / "ns3"
RUN_END_S = 3600.0          # window 600 s + drain 3000 s
FIT_BYTES, TEST_BYTES = 25600, 51200


def per_run(d: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (cell, n, pb, seed), x in d.groupby(["cell_m", "n", "patch_bytes", "seed"]):
        r = {"cell_m": cell, "n": n, "patch_bytes": pb, "seed": seed,
             "h_s": float((RUN_END_S - x.start_s).mean()),
             "done": float(x.done.mean())}
        for c in (0, 1, 2):
            xc = x[x.ce == c]
            r[f"n{c}"] = len(xc)
            r[f"rx{c}"] = float(xc.received_bytes.sum())
            ok = xc[xc.done == 1]
            r[f"jkb{c}"] = float((ok.dl_j / (ok.patch_bytes / 1024)).median()) if len(ok) else np.nan
        rows.append(r)
    return pd.DataFrame(rows)


def main():
    d = pd.read_csv(ROOT / "calibration_devices.csv")
    runs = per_run(d)
    fit = runs[runs.patch_bytes == FIT_BYTES]
    test = runs[runs.patch_bytes == TEST_BYTES]

    energy, capacity = {}, {}
    for cell, f in fit.groupby("cell_m"):
        for c in (0, 1):
            x = f.dropna(subset=[f"jkb{c}"])
            beta, alpha = np.polyfit(x.n.to_numpy(float), x[f"jkb{c}"].to_numpy(), 1)
            energy[(cell, c)] = (float(alpha), float(beta))
        # Capacity: bytes delivered per hour of available time in the most loaded runs.
        top = f[f.n == f.n.max()]
        capacity[cell] = float(((top.rx0 + top.rx1 + top.rx2) / top.h_s * 3600).mean())

    out = []
    for _, r in test.iterrows():
        k = float(np.clip(r.n, 20, 50))
        demand = r.n * TEST_BYTES * r.h_s / 3600
        row = {"cell_m": r.cell_m, "n": r.n, "seed": r.seed,
               "done_ns3": r.done, "done_py": min(1.0, capacity[r.cell_m] * r.h_s / 3600 / demand)}
        for c in (0, 1):
            a, b = energy[(r.cell_m, c)]
            row[f"jkb{c}_ns3"] = r[f"jkb{c}"]
            row[f"jkb{c}_py"] = a + b * k
        out.append(row)
    v = pd.DataFrame(out)
    v.to_csv(ROOT / "validation.csv", index=False)

    g = v.groupby(["cell_m", "n"]).mean(numeric_only=True).drop(columns="seed")
    pd.set_option("display.width", 200)
    for (cell, c), (a, b) in energy.items():
        print(f"cell {cell:.0f} m CE{c}: J/KB = {a:.3f} + {b:.4f} * k")
    for cell, cap in capacity.items():
        print(f"cell {cell:.0f} m: capacity {cap / 1024:.0f} KB per hour")
    print("\n50 KB hold-out (mean over 3 seeds):")
    print(g.round(3).to_string())
    for col in ("done", "jkb0", "jkb1"):
        e = (g[f"{col}_py"] - g[f"{col}_ns3"]).abs() / g[f"{col}_ns3"]
        print(f"{col}: mean abs error {100 * e.mean():.1f}% (max {100 * e.max():.1f}%)")
    json.dump({"energy_j_per_kb": {f"{cl:.0f}_ce{c}": v_ for (cl, c), v_ in energy.items()},
               "capacity_bytes_per_hour": {f"{cl:.0f}": v_ for cl, v_ in capacity.items()},
               "fitted_on_bytes": FIT_BYTES}, open(ROOT / "radio_fit.json", "w"), indent=1)


if __name__ == "__main__":
    main()
