"""Final radio parameters for the Python simulator, fitted on ALL frozen ns-3 runs
(25 and 50 KB). validate_ns3.py holds out the 50 KB runs to check the model form;
this script refits the same form on everything. Output: results/ns3/radio_model.json

Per cell type (urban = 2.5 km cell, rural = 5 km cell):
  ce_mix        share of devices at CE0/CE1/CE2 that ns-3 produced
  j_per_kb      [alpha, beta] per CE: device energy per KB = alpha + beta * k, where
                k = unicast downloads in the same cell and hour, clamped to 20..50
  capacity_eq   CE0-equivalent bytes a cell delivers per hour when overloaded
Shared:
  air_weight    airtime per byte relative to CE0 (CE1 fitted; CE2 = CE1^2, extrapolated)
CE2 energy is extrapolated as CE1 x (CE1 / CE0) of the same cell type: ns-3 produced
too few CE2 devices (1% of the rural cell, none completed) to fit it.
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from validate_ns3 import RUN_END_S, per_run

ROOT = Path(__file__).resolve().parent.parent / "results" / "ns3"
TYPES = {2500: "urban", 5000: "rural"}


def main():
    d = pd.read_csv(ROOT / "calibration_devices.csv")
    runs = per_run(d)

    # Airtime weight of CE1 relative to CE0: saturated runs, h = s0*rx0 + s1*(rx1+rx2).
    sat = runs[runs.done < 0.95]
    A = np.c_[sat.rx0, sat.rx1 + sat.rx2]
    (s0, s1), *_ = np.linalg.lstsq(A, sat.h_s.to_numpy(), rcond=None)
    w = [1.0, float(s1 / s0), float((s1 / s0) ** 2)]

    out = {"air_weight": w, "types": {}, "source": "ns-3.32 LENA-NB, results/ns3/calibration_devices.csv"}
    for cell, name in TYPES.items():
        x = d[d.cell_m == cell].drop_duplicates(["n", "seed", "imsi"])
        mix = [float((x.ce == c).mean()) for c in (0, 1, 2)]
        r = runs[runs.cell_m == cell]
        coef = []
        for c in (0, 1):
            y = r.dropna(subset=[f"jkb{c}"])
            beta, alpha = np.polyfit(y.n.to_numpy(float), y[f"jkb{c}"].to_numpy(), 1)
            coef.append([float(alpha), float(beta)])
        ratio = (coef[1][0] + coef[1][1] * 35) / (coef[0][0] + coef[0][1] * 35)
        coef.append([coef[1][0] * ratio, coef[1][1] * ratio])
        top = r[r.n == r.n.max()]
        eq = top.rx0 * w[0] + top.rx1 * w[1] + top.rx2 * w[2]
        cap = float((eq / top.h_s * 3600).mean())
        out["types"][name] = {"cell_m": cell, "ce_mix": mix, "j_per_kb": coef, "capacity_eq": cap}

    json.dump(out, open(ROOT / "radio_model.json", "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
