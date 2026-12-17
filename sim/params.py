"""All model settings in one place, each with its source or status.

Radio values (coverage mix, device energy, cell capacity) come from the frozen ns-3
(LENA-NB) grid via sim/fit_radio.py -> results/ns3/radio_model.json. Nothing here is a result.
"""
from dataclasses import dataclass, field


@dataclass
class Params:
    # ---------------------------------------------------------------- fleet
    n_devices: int = 10_000
    devices_per_cell: int = 200              # typical NB-IoT cell loads in the literature
    # Cell types from the ns-3 grid: urban = 2.5 km cell, rural = 5 km cell; each has its
    # own coverage mix, device energy and capacity (radio_model.json).
    rural_share: float = 0.5                 # share of rural cells. Assumption; varied.
    # PSM wake-up period (hours) and its share: a device can only be reached when awake.
    wake_periods_h: tuple = (1, 6, 24)
    wake_share: tuple = (0.3, 0.4, 0.3)
    battery_j: float = 3.6 * 2.4 * 3600      # 3.6 V, 2,400 mAh Li-SOCl2 AA = 31,104 J
    soc_range: tuple = (0.15, 1.0)           # state of charge when the campaign starts
    reserve_soc: float = 0.10                # never drain a battery below this by patching
    critical_share: float = 0.10             # devices whose compromise costs more
    critical_weight: float = 5.0             # exposure weight of a critical device

    # ---------------------------------------------------------------- patch
    patch_bytes: int = 50 * 1024             # delta update; vendors advise <~200-300 KB on NB-IoT
    # Deadlines by class (hours): actively exploited (KEV) / EPSS >= 0.1 / others
    deadline_h: dict = field(default_factory=lambda: {"kev": 72, "high": 168, "other": 720})

    # ---------------------------------------------------------------- radio
    radio_model: str = "results/ns3/radio_model.json"   # ns-3 fit (sim/fit_radio.py)
    capacity_scale: float = 1.0              # multiplies ns-3 cell capacity; varied +-50%
    k_range: tuple = (20, 50)                # concurrent downloads measured in ns-3 (clamp)
    # SC-PTM multicast (LENA-NB has none): airtime and device energy per byte relative to
    # one uncontended unicast download at the same CE (no HARQ feedback, so more blind
    # repetitions). Assumption; varied in the sensitivity analysis.
    mcast_rate_factor: float = 0.7
    mcast_overhead_s: float = 5.0            # SC-MCCH / session start per multicast session
    background_load: float = 0.3             # share of cell airtime used by normal traffic

    # ---------------------------------------------------------------- grid side energy
    # Extra base-station power while the NB-IoT carrier is transmitting (EARTH model,
    # macro cell: delta_p = 4.7 x P_tx). Standalone 20 W carrier -> 94 W; in-band ~7.5 W.
    ran_active_w: float = 94.0
    core_kwh_per_gb: float = 0.002           # core + backhaul + server, per GB delivered

    # ---------------------------------------------------------------- data
    carbon_year: int = 2025
    horizon_extra_h: int = 24                # simulate this long past the deadline


def deadline_class(epss: float, in_kev: bool) -> str:
    if in_kev:
        return "kev"
    return "high" if epss >= 0.1 else "other"
