"""Loads the public traces in data/ into hourly arrays."""
import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "data"
IOT_PATTERN = "router|camera|iot|embedded|firmware|dvr|nvr|modem|gateway|plc|scada"


@lru_cache(maxsize=None)
def carbon(year: int = 2025):
    """Hourly grid carbon intensity (g CO2/kWh) for each UK region over one year.

    Returns (regions, actual[r, h], forecast[r, h]).

    The regional series published by NESO are model estimates; they are used as the
    realised value. A matching forecast is built by applying, hour by hour, the error of
    the official national day-ahead forecast (forecast / actual) to each region, so the
    forecast variant faces errors with the real timing and size (national MAPE ~8.5 %).
    """
    reg = pd.read_csv(DATA / f"uk_carbon_regional_{year}.csv", parse_dates=["from_utc"])
    nat = pd.read_csv(DATA / f"uk_carbon_national_{year}.csv", parse_dates=["from_utc"])
    reg = reg[reg.from_utc.dt.year == year]
    nat = nat[nat.from_utc.dt.year == year]
    # Keep the 14 DNO regions; drop the aggregates (GB, England, Scotland, Wales).
    reg = reg[reg.region_id <= 14]
    reg["hour"] = reg.from_utc.dt.floor("h")
    nat["hour"] = nat.from_utc.dt.floor("h")
    actual = reg.pivot_table(index="hour", columns="region", values="forecast_g", aggfunc="mean")
    actual = actual.interpolate(limit_direction="both")
    n = nat.groupby("hour")[["forecast_g", "actual_g"]].mean().interpolate(limit_direction="both")
    ratio = (n.forecast_g / n.actual_g).reindex(actual.index).fillna(1.0).clip(0.5, 2.0)
    forecast = actual.mul(ratio, axis=0)
    regions = list(actual.columns)
    return regions, actual.to_numpy().T.copy(), forecast.to_numpy().T.copy(), actual.index


@lru_cache(maxsize=None)
def vulnerability_pools():
    """EPSS scores (Dec 2025 snapshot) for the three deadline classes.

    kev:   IoT/embedded-like entries of the CISA KEV catalogue (keyword filter)
    high:  non-KEV CVEs with EPSS >= 0.1
    other: non-KEV CVEs with EPSS <  0.1
    """
    kev = pd.DataFrame(json.load(open(DATA / "cisa_kev.json", encoding="utf-8"))["vulnerabilities"])
    text = (kev["product"].fillna("") + " " + kev["shortDescription"].fillna("")).str.lower()
    kev_iot = set(kev.loc[text.str.contains(IOT_PATTERN), "cveID"])
    kev_all = set(kev["cveID"])
    e = pd.read_csv(DATA / "epss_2025-12-01.csv")
    pools = {
        "kev": e.loc[e.cve.isin(kev_iot), "epss"].to_numpy(),
        "high": e.loc[~e.cve.isin(kev_all) & (e.epss >= 0.1), "epss"].to_numpy(),
        "other": e.loc[~e.cve.isin(kev_all) & (e.epss < 0.1), "epss"].to_numpy(),
    }
    return pools


def hourly_hazard(epss: float) -> float:
    """EPSS is the probability of exploitation activity within the next 30 days.
    Constant hazard over 720 h gives that probability."""
    return -np.log(max(1e-12, 1.0 - min(epss, 0.999999))) / 720.0
