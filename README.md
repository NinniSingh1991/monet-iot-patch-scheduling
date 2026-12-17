# Carbon- and exposure-aware firmware patch scheduling for NB-IoT fleets

Code and data for the article "Carbon-efficient and exposure-bounded firmware security patching for NB-IoT device fleets using forecast-driven multicast scheduling" (N. Singh, V. K. Gunjan, A. Khare, K. Kaushik, T. Choudhury; submitted to *Mobile Networks and Applications*).

This repository holds only the scripts that produce the results reported in the article, together with the modules they import: the Python fleet simulator, the scheduling policies, the ns-3 LENA-NB scenario used to calibrate the radio model, and the result files. Figure and plotting scripts are not included.

## Layout

| Path | Content |
|---|---|
| `sim/fetch_data.py` | Downloads the 2025 carbon-intensity series (NESO Carbon Intensity API), the EPSS snapshot and the CISA KEV catalogue into `data/` |
| `sim/params.py`, `sim/traces.py`, `sim/engine.py` | Fleet, radio, energy and exposure model; hourly simulation of one campaign |
| `sim/policies.py` | Proposed forecast-driven multicast policy, online (drift-plus-penalty) variant, oracle and seven baselines |
| `sim/run_experiments.py` | Experiments `main`, `ablation`, `sensitivity` (20 seeds each) |
| `sim/analyze.py` | Operating points (chosen on seeds 1–10), test-seed summaries, Wilcoxon/Holm tests and the paired per-campaign comparison (`paired.csv`) |
| `sim/summarize.py` | Sensitivity and ablation summary tables |
| `sim/calibrate_ns3.py`, `sim/fit_radio.py`, `sim/validate_ns3.py` | ns-3 calibration, radio-model fit and 25 KB → 50 KB hold-out check |
| `ns3/` | ns-3.32 + LENA-NB build script, patch-download scenario and five LENA-NB corrections (`ns3/patches/`) |
| `.github/workflows/ns3.yml` | GitHub Actions job that builds ns-3 and runs the calibration scenarios |
| `results/ns3/`, `results/python/` | Frozen result files used in the article |

## Reproducing the results

Python 3.11 or later with `numpy`, `pandas` and `scipy`.

```bash
python sim/fetch_data.py            # optional: data/ already holds the inputs used
python sim/run_experiments.py main
python sim/run_experiments.py ablation
python sim/run_experiments.py sensitivity
python sim/analyze.py
python sim/summarize.py
```

`sensitivity` writes one checkpoint per setting to `results/python/sensitivity_parts/` and resumes from them if interrupted. All reported numbers use the test seeds 11–20.

The ns-3 runs need Linux; `ns3/build.sh` builds ns-3.32 with LENA-NB (commit 709a330) and applies the patches, and `ns3/run.sh <tag> [arguments]` runs one scenario. The workflow in `.github/workflows/ns3.yml` does both on a GitHub runner.

## Data sources

- Carbon intensity: National Energy System Operator, Carbon Intensity API (https://carbonintensity.org.uk/), CC BY 4.0.
- EPSS scores: FIRST, Exploit Prediction Scoring System (https://www.first.org/epss/), snapshot of 1 December 2025.
- Known Exploited Vulnerabilities catalogue: CISA (https://www.cisa.gov/known-exploited-vulnerabilities-catalog).

## Licence

Code in `sim/`: MIT licence (see `LICENSE`). The files in `ns3/patches/` and `ns3/patch-download.cc` modify or extend ns-3 and LENA-NB and are distributed under GPL-2.0, like ns-3.
