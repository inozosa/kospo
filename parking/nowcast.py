"""Short-horizon correction anchored to the public three-gate total."""
from math import exp

import pandas as pd

from .data import MAIN_GATES, kst


def short_term(frame, snapshots, now):
    if not snapshots:
        return None
    latest, actual = snapshots[-1]
    if (now - latest).total_seconds() > 600:
        return None
    total = frame[frame["gate"].isin(MAIN_GATES)]["remaining"].groupby(level=0).sum()
    anchor = kst(latest).floor("15min")
    if anchor not in total.index:
        return None
    residual = actual - int(total.at[anchor])
    recent = {}
    shifts = []
    for minutes in (15, 60):
        target = latest - pd.Timedelta(minutes=minutes)
        eligible = [(at, count) for at, count in snapshots if at <= target and (target - at).total_seconds() <= 240]
        if eligible:
            at, count = eligible[-1]
            stamp = kst(at).floor("15min")
            if stamp in total.index:
                recent[str(minutes)] = count
                shifts.append((residual - (count - int(total.at[stamp]))) * 15 / minutes)
    slope = sum(shifts) / len(shifts) if shifts else 0
    rows = []
    for step in range(9):
        slot = anchor + pd.Timedelta(minutes=15 * step)
        if slot in total.index:
            baseline = int(total.at[slot])
            correction = exp(-step / 4) * (residual + slope * min(step, 2))
            rows.append({"time": slot.isoformat(), "baseline": baseline, "remaining": max(0, round(baseline + correction))})
    return {"observed_at": latest.isoformat(), "observed": actual, "recent": recent, "rows": rows}
