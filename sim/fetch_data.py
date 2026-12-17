"""Downloads the public inputs into data/. Safe to re-run (skips files already present).

- UK carbon intensity, half-hourly, 2025: national (actual + forecast) and 14 regions
  (forecast). Source: National Energy System Operator API, api.carbonintensity.org.uk
- EPSS scores (exploitation probability within 30 days), daily snapshot. Source: FIRST.
- CISA Known Exploited Vulnerabilities catalogue.
"""
import gzip, io, json, sys, time, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "data"
UA = {"User-Agent": "research-sim/1.0"}


def get(url, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def carbon(year=2025):
    nat, reg = DATA / f"uk_carbon_national_{year}.csv", DATA / f"uk_carbon_regional_{year}.csv"
    if nat.exists() and reg.exists():
        return
    start, end = datetime(year, 1, 1, tzinfo=timezone.utc), datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    n_rows, r_rows = [], []
    t = start
    while t < end:
        u = min(t + timedelta(days=14), end)
        a, b = t.strftime("%Y-%m-%dT%H:%MZ"), u.strftime("%Y-%m-%dT%H:%MZ")
        for d in json.loads(get(f"https://api.carbonintensity.org.uk/intensity/{a}/{b}"))["data"]:
            n_rows.append((d["from"], d["intensity"].get("forecast"), d["intensity"].get("actual")))
        # The regional endpoint accepts at most 7 days per request.
        h = min(t + timedelta(days=7), u)
        for x, y in ((t, h), (h, u)):
            if x >= y:
                continue
            xa, ya = x.strftime("%Y-%m-%dT%H:%MZ"), y.strftime("%Y-%m-%dT%H:%MZ")
            for d in json.loads(get(f"https://api.carbonintensity.org.uk/regional/intensity/{xa}/{ya}"))["data"]:
                for rg in d["regions"]:
                    r_rows.append((d["from"], rg["regionid"], rg["shortname"], rg["intensity"].get("forecast")))
        print("carbon", a, file=sys.stderr)
        t = u
    pd.DataFrame(n_rows, columns=["from_utc", "forecast_g", "actual_g"]).drop_duplicates("from_utc").to_csv(nat, index=False)
    pd.DataFrame(r_rows, columns=["from_utc", "region_id", "region", "forecast_g"]).drop_duplicates(["from_utc", "region_id"]).to_csv(reg, index=False)


def epss(date="2025-12-01"):
    out = DATA / f"epss_{date}.csv"
    if out.exists():
        return
    raw = gzip.decompress(get(f"https://epss.cyentia.com/epss_scores-{date}.csv.gz"))
    df = pd.read_csv(io.BytesIO(raw), comment="#")
    df.to_csv(out, index=False)


def kev():
    out = DATA / "cisa_kev.json"
    if out.exists():
        return
    out.write_bytes(get("https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"))


if __name__ == "__main__":
    DATA.mkdir(exist_ok=True)
    kev(); epss(); carbon()
    print("done")
