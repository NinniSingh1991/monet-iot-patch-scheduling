"""Scheduling policies. Each returns, for one hour, a list of (cell, mode, devices).

mode "uni": devices are served one by one in the given order until the cell's airtime
for the hour runs out. mode "mcast": one SC-PTM session per (cell, coverage level).

lam (g CO2 per unit of exposure) sets how much carbon a policy will trade for one
unit of exposure; sweeping it traces each lambda-policy's trade-off curve.
"""
import numpy as np


def _by_cell(devs, ctx, order_key=None, mcast=False):
    f = ctx.f
    if order_key is not None:
        devs = devs[np.argsort(-order_key[devs], kind="stable")]
    plan = []
    for cell in np.unique(f.cell[devs]):
        d = devs[f.cell[devs] == cell]
        if not mcast:
            plan.append((int(cell), "uni", d))
            continue
        for ce in (0, 1, 2):
            g = d[f.ce[d] == ce]
            if g.size >= 2:
                plan.append((int(cell), "mcast", g))
            elif g.size == 1:
                plan.append((int(cell), "uni", g))
    return plan


def _wake_table(ctx, ci):
    """For every device: its wake hours up to its last wake before the deadline, and the
    carbon intensity (from `ci`) in each. Returns list of (device idx, hours, ci) per period."""
    f = ctx.f
    out = []
    for W in np.unique(f.period):
        idx = np.flatnonzero(f.period == W)
        K = int(((ctx.last_wake[idx] - f.phase[idx]) // W).max()) + 1
        hours = f.phase[idx, None] + W * np.arange(K)[None, :]
        valid = hours <= ctx.last_wake[idx, None]
        hours_c = np.minimum(hours, ci.shape[1] - 1)
        c = ci[f.cell[idx, None], hours_c]
        c = np.where(valid, c, np.inf)
        out.append((idx, hours, c))
    return out


class Policy:
    name = "base"
    mcast = False

    def prepare(self, ctx, rng):
        self.order = rng.permutation(ctx.p.n_devices).astype(float)  # random FIFO order

    def decide(self, t, idx, ctx):
        raise NotImplementedError


class Immediate(Policy):
    def __init__(self, mcast=False):
        self.mcast = mcast
        self.name = "immediate" + ("+mcast" if mcast else "")

    def decide(self, t, idx, ctx):
        return _by_cell(idx, ctx, self.order, self.mcast)


class Nightly(Policy):
    """Update only in a 01:00-05:00 maintenance window (UTC), unless it is the device's
    last chance before the deadline."""
    name = "nightly"

    def prepare(self, ctx, rng):
        super().prepare(ctx, rng)
        self.h0 = ctx.c.start_hour

    def decide(self, t, idx, ctx):
        hod = (self.h0 + t) % 24
        sel = idx if 1 <= hod < 5 else idx[ctx.last_wake[idx] <= t]
        return _by_cell(sel, ctx, self.order)


class BatteryThreshold(Policy):
    """Industry rule: update only when the battery is above a threshold, except at the
    last chance before the deadline."""

    def __init__(self, threshold=0.5):
        self.th = threshold
        self.name = f"battery>{int(threshold * 100)}%"

    def decide(self, t, idx, ctx):
        sel = idx[(ctx.f.soc[idx] >= self.th) | (ctx.last_wake[idx] <= t)]
        return _by_cell(sel, ctx, self.order)


class RiskRanked(Policy):
    """Serve every awake device, highest risk first (risk-duration style); no energy."""
    name = "risk-ranked"

    def decide(self, t, idx, ctx):
        return _by_cell(idx, ctx, ctx.risk_rate)


class CarbonGreedy(Policy):
    """Each device waits for its wake-up with the lowest FORECAST carbon intensity before
    its deadline; ignores exposure. With mcast=True the devices served in the same cell
    and hour are grouped into SC-PTM sessions as in the proposed policy."""

    def __init__(self, mcast=False):
        self.mcast = mcast
        self.name = "carbon-greedy" + ("+mcast" if mcast else "")

    def prepare(self, ctx, rng):
        super().prepare(ctx, rng)
        self.target = np.zeros(ctx.p.n_devices, int)
        for idx, hours, c in _wake_table(ctx, ctx.ci_forecast):
            self.target[idx] = hours[np.arange(idx.size), np.argmin(c, axis=1)]

    def decide(self, t, idx, ctx):
        return _by_cell(idx[self.target[idx] <= t], ctx, self.order, self.mcast)


class OnlineThreshold(Policy):
    """Proposed, no forecast (drift-plus-penalty form). Each unpatched device carries a
    virtual queue of accumulated exposure Z_i(t) = r_i * t. It is updated at a wake-up
    when the carbon of doing it now is at most lam * Z_i(t), and always at its last
    wake-up before the deadline. Devices selected together are grouped into multicast."""

    def __init__(self, lam, mcast=True):
        self.lam, self.mcast = lam, mcast
        self.name = f"proposed-online{'' if mcast else '-nomcast'}(lam={lam:g})"

    def decide(self, t, idx, ctx):
        f = ctx.f
        now = ctx.ci_actual[f.cell[idx], t] * ctx.uni_grid_kwh[idx]
        z = ctx.risk_rate[idx] * (t + 1)
        sel = idx[(now <= self.lam * z) | (ctx.last_wake[idx] <= t)]
        return _by_cell(sel, ctx, ctx.risk_rate, self.mcast)


class ForecastLookahead(Policy):
    """Proposed, with the day-ahead forecast. At a wake-up, the device compares the cost
    of updating now (current carbon) with each later wake-up before its deadline
    (forecast carbon + lam x extra exposure while waiting) and updates now if now is
    cheapest. Selected devices are grouped into multicast."""

    def __init__(self, lam, mcast=True, horizon_h=48):
        self.lam, self.mcast, self.h = lam, mcast, horizon_h
        self.name = f"proposed-forecast{'' if mcast else '-nomcast'}(lam={lam:g})"

    def carbon_view(self, ctx):
        return ctx.ci_forecast

    def decide(self, t, idx, ctx):
        f = ctx.f
        view = self.carbon_view(ctx)
        T = view.shape[1]
        e = ctx.uni_grid_kwh[idx]
        now = ctx.ci_actual[f.cell[idx], t] * e
        best_later = np.full(idx.size, np.inf)
        # later wake-ups within the forecast horizon and before the last wake
        k = 1
        while True:
            th = t + k * f.period[idx]
            valid = (th <= ctx.last_wake[idx]) & (th - t <= self.h) & (th < T)
            if not valid.any():
                break
            c = view[f.cell[idx], np.minimum(th, T - 1)] * e \
                + self.lam * ctx.risk_rate[idx] * (th - t)
            best_later = np.where(valid, np.minimum(best_later, c), best_later)
            k += 1
        sel = idx[(now <= best_later) | (ctx.last_wake[idx] <= t)]
        return _by_cell(sel, ctx, ctx.risk_rate, self.mcast)


class Oracle(ForecastLookahead):
    """Reference only: the forecast policy given the ACTUAL future carbon intensity of
    every hour up to the deadline (no horizon limit), with multicast grouping. It bounds
    what better carbon forecasts could add to the proposed policy."""

    def __init__(self, lam):
        super().__init__(lam, mcast=True, horizon_h=10 ** 9)
        self.name = f"oracle(lam={lam:g})"

    def carbon_view(self, ctx):
        return ctx.ci_actual
