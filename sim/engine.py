"""Hour-by-hour simulation of one patch campaign over a cellular IoT fleet.

A device can be updated only in an hour in which it wakes (PSM). In each hour and cell
the policy picks which awake, unpatched devices to update and how (unicast, or one
SC-PTM multicast session per coverage level). Cell airtime limits how many fit.

Grid side (timing-dependent carbon): base-station airtime x extra RAN power, plus
core/backhaul/server energy per byte, times the hourly carbon intensity of the cell's
region. Device side (battery): energy per download, tracked separately.

Radio values come from the ns-3 (LENA-NB) fit in results/ns3/radio_model.json: per cell
type (urban/rural) the coverage mix, the cell capacity per hour, and the device energy
per KB, which grows with k = unicast downloads in the same cell and hour.
"""
import functools
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from params import Params, deadline_class
from traces import carbon, hourly_hazard, vulnerability_pools


REPO = Path(__file__).resolve().parent.parent


@functools.lru_cache(maxsize=None)
def radio(path: str) -> dict:
    m = json.load(open(REPO / path, encoding="utf-8"))
    t = [m["types"]["urban"], m["types"]["rural"]]          # type 0 = urban, 1 = rural
    return {"w": np.asarray(m["air_weight"]),                 # airtime per byte vs CE0
            "mix": np.asarray([x["ce_mix"] for x in t]),       # [type, ce]
            "jkb": np.asarray([x["j_per_kb"] for x in t]),     # [type, ce, (alpha, beta)]
            "cap": np.asarray([x["capacity_eq"] for x in t])}  # CE0-equivalent bytes/hour


@dataclass
class Fleet:
    cell: np.ndarray      # cell index
    cell_type: np.ndarray # per cell: 0 urban, 1 rural
    ce: np.ndarray        # coverage level 0/1/2
    period: np.ndarray    # wake period (h)
    phase: np.ndarray     # first wake hour, in [0, period)
    soc: np.ndarray       # state of charge at campaign start
    weight: np.ndarray    # exposure weight (1 or critical_weight)
    cell_region: np.ndarray


def make_fleet(p: Params, rng: np.random.Generator, n_regions: int) -> Fleet:
    n = p.n_devices
    n_cells = max(1, n // p.devices_per_cell)
    period = rng.choice(p.wake_periods_h, size=n, p=p.wake_share)
    cell_type = (rng.random(n_cells) < p.rural_share).astype(int)
    cell = rng.integers(0, n_cells, n)
    cum = radio(p.radio_model)["mix"][cell_type[cell]].cumsum(axis=1)
    ce = np.minimum((rng.random(n)[:, None] > cum).sum(axis=1), 2)
    return Fleet(
        cell=cell,
        cell_type=cell_type,
        ce=ce,
        period=period,
        phase=(rng.random(n) * period).astype(int),
        soc=rng.uniform(*p.soc_range, n),
        weight=np.where(rng.random(n) < p.critical_share, p.critical_weight, 1.0),
        cell_region=rng.integers(0, n_regions, n_cells),
    )


@dataclass
class Campaign:
    cls: str
    epss: float
    hazard: float         # per hour
    deadline: int         # hours
    start_hour: int       # index into the year's hourly carbon arrays


def make_campaign(p: Params, cls: str, rng: np.random.Generator, n_hours_year: int) -> Campaign:
    pool = vulnerability_pools()[cls]
    epss = float(rng.choice(pool))
    dl = p.deadline_h[cls]
    start = int(rng.integers(0, n_hours_year - dl - p.horizon_extra_h - 1))
    return Campaign(cls, epss, hourly_hazard(epss), dl, start)


class Context:
    """What a policy may see. `ci_actual` is only for the oracle."""

    def __init__(self, p, fleet, camp, ci_actual, ci_forecast):
        self.p, self.f, self.c = p, fleet, camp
        self.ci_actual = ci_actual          # [cell, hour of campaign]
        self.ci_forecast = ci_forecast
        size = p.patch_bytes
        R = radio(p.radio_model)
        self.w = R["w"]
        # seconds of cell time per CE0-equivalent byte, per cell
        self.cell_s_per_byte = 3600.0 / (R["cap"][fleet.cell_type] * p.capacity_scale)
        typ = fleet.cell_type[fleet.cell]
        self.uni_air_s = size * R["w"][fleet.ce] * self.cell_s_per_byte[fleet.cell]
        self.uni_grid_kwh = (self.uni_air_s * p.ran_active_w / 3.6e6
                             + size / 1e9 * p.core_kwh_per_gb)
        self.jkb = R["jkb"][typ, fleet.ce]                              # [device, (a, b)]
        self.kb = size / 1024.0
        # reference: one download at the lowest measured contention
        self.uni_dev_j = self.dev_j(np.arange(p.n_devices), p.k_range[0])
        self.risk_rate = fleet.weight * camp.hazard                     # per hour unpatched
        self.mcast_dev_j = self.uni_dev_j / p.mcast_rate_factor
        # last wake hour before the deadline, per device
        k_last = (camp.deadline - 1 - fleet.phase) // fleet.period
        self.last_wake = fleet.phase + np.maximum(k_last, 0) * fleet.period


    def dev_j(self, devs, k):
        """Device energy (J) of a unicast download with k downloads in the cell-hour."""
        kc = float(np.clip(k, *self.p.k_range))
        return self.kb * (self.jkb[devs, 0] + self.jkb[devs, 1] * kc)

    def mcast_air_s(self, cell: int, ce: int) -> float:
        p = self.p
        return p.mcast_overhead_s + p.patch_bytes * self.w[ce] * self.cell_s_per_byte[cell] / p.mcast_rate_factor


def simulate(policy, p: Params, seed: int, cls: str, *, region_offset: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    regions, act, fc, _ = carbon(p.carbon_year)
    f = make_fleet(p, rng, len(regions))
    camp = make_campaign(p, cls, rng, act.shape[1])
    T = camp.deadline + p.horizon_extra_h
    reg_of_cell = (f.cell_region + region_offset) % len(regions)
    ci_a = act[reg_of_cell, camp.start_hour:camp.start_hour + T]     # [cell, t]
    ci_f = fc[reg_of_cell, camp.start_hour:camp.start_hour + T]
    ctx = Context(p, f, camp, ci_a, ci_f)
    policy.prepare(ctx, rng)

    n = p.n_devices
    n_cells = ci_a.shape[0]
    patched_at = np.full(n, -1)
    blocked = np.zeros(n, bool)                      # would break the battery reserve
    dev_j = np.zeros(n)
    grid_kwh = 0.0
    carbon_g = 0.0
    airtime_budget = 3600.0 * (1.0 - p.background_load)
    peak_util = 0.0
    sessions = 0

    for t in range(T):
        awake = ((t - f.phase) % f.period == 0) & (t >= f.phase) & (patched_at < 0) & ~blocked
        idx = np.flatnonzero(awake)
        if idx.size == 0:
            continue
        # Battery reserve check (all policies): never patch into the reserve.
        ok = f.soc[idx] - ctx.uni_dev_j[idx] / p.battery_j >= p.reserve_soc
        blocked[idx[~ok]] = True
        idx = idx[ok]
        if idx.size == 0:
            continue
        plan = policy.decide(t, idx, ctx)            # list of (cell, mode, device array)
        used = np.zeros(n_cells)
        for cell, mode, devs in plan:
            if devs.size == 0:
                continue
            if mode == "mcast":
                ce = int(f.ce[devs].max())
                air = ctx.mcast_air_s(cell, ce)
                if used[cell] + air > airtime_budget:
                    continue
                used[cell] += air
                e_grid = air * p.ran_active_w / 3.6e6 + p.patch_bytes / 1e9 * p.core_kwh_per_gb * devs.size
                dev_j[devs] += ctx.mcast_dev_j[devs]
                patched_at[devs] = t
                sessions += 1
            else:
                for d in devs:
                    air = ctx.uni_air_s[d]
                    if used[cell] + air > airtime_budget:
                        break
                    used[cell] += air
                    patched_at[d] = t
                    sessions += 1
                served = devs[patched_at[devs] == t]
                dev_j[served] += ctx.dev_j(served, served.size)
                e_grid = ctx.uni_grid_kwh[served].sum()
            grid_kwh += e_grid
            carbon_g += e_grid * ci_a[cell, t]
        peak_util = max(peak_util, used.max() / airtime_budget)

    done = patched_at >= 0
    hours_open = np.where(done, patched_at + 0.5, T)
    exposure = float((ctx.risk_rate * hours_open).sum())
    late = (~done) | (patched_at >= camp.deadline)
    return {
        "policy": policy.name, "seed": seed, "cls": cls, "epss": camp.epss,
        "start_hour": camp.start_hour, "n": n,
        "carbon_g": carbon_g, "grid_kwh": grid_kwh,
        "carbon_g_per_dev": carbon_g / max(1, done.sum()),
        "dev_j_mean": float(dev_j[done].mean()) if done.any() else 0.0,
        "exposure": exposure,
        "exposure_dev_h": float(hours_open.sum()),
        "deadline_miss": int(late.sum()), "battery_blocked": int(blocked.sum()),
        "patched": int(done.sum()), "sessions": sessions, "peak_cell_util": peak_util,
        "mean_ci_at_patch": float(np.mean([ci_a[f.cell[i], patched_at[i]] for i in np.flatnonzero(done)]))
        if done.any() else float("nan"),
    }
