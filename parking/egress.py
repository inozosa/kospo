"""Simulate advisory exit diversions using predicted demand at each exit."""
from datetime import time

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field, model_validator

from .data import MAIN_GATES
from .operations import STEP, distance, group_moves

ROUTES = tuple((a, b) for a in MAIN_GATES for b in MAIN_GATES if a != b)
OPEN_AT, CLOSE_AT = time(6), time(22, 30)


class ExitSettings(BaseModel):
    routes: list[tuple[str, str]] = Field(default_factory=lambda: list(ROUTES), max_length=6)
    share_percent: int = Field(default=40, ge=0, le=100)
    road_limits: dict[str, int] = Field(default_factory=dict, max_length=3)
    shared_road_limit: int | None = Field(default=None, ge=1, le=5000)

    @model_validator(mode="after")
    def validate_limits(self):
        if not set(self.routes) <= set(ROUTES):
            raise ValueError("다른 동2·남2·북2문으로 이어지는 동선을 선택하세요.")
        if any(gate not in MAIN_GATES or not 1 <= limit <= 5000 for gate, limit in self.road_limits.items()):
            raise ValueError("도로별 15분 처리량은 1~5,000대로 입력하세요.")
        return self


def exit_caps(stamp, gates, limits, road_limits):
    clock = stamp.time()
    result = []
    for gate in gates:
        values = [limit for limit in (limits.get(gate), road_limits.get(gate)) if limit is not None]
        if gate != "동2문" and not OPEN_AT <= clock < CLOSE_AT:
            result.append(0)
        else:
            result.append(min(values) if values else None)
    return result


def serve_local(queued, caps, shared):
    fit = np.minimum(queued, [count if count is not None else queued[i] for i, count in enumerate(caps)])
    if shared is None or fit.sum() <= shared:
        return fit
    quota = fit / fit.sum() * shared
    served = np.floor(quota).astype(int)
    missing = shared - served.sum()
    served[np.argsort(-(quota - served), kind="stable")[:missing]] += 1
    return served


def run_exit_flow(demand, stamps, gates, limits, settings, divert):
    queued = np.zeros(len(gates), dtype=int)
    moves, periods = [], []
    for slot, stamp in enumerate(stamps):
        queued += demand[slot]
        caps = exit_caps(stamp, gates, limits, settings.road_limits)
        served = serve_local(queued, caps, settings.shared_road_limit)
        remaining_road = None if settings.shared_road_limit is None else settings.shared_road_limit - served.sum()
        queued -= served
        spare = [0 if count is None else count - served[i] for i, count in enumerate(caps)]
        redirected = np.zeros(len(gates), dtype=int)
        if divert and settings.share_percent:
            for source in np.argsort(-queued, kind="stable"):
                eligible = queued[source] if caps[source] == 0 else queued[source] * settings.share_percent // 100
                receivers = [dest for dest, gate in enumerate(gates) if (gates[source], gate) in settings.routes]
                for dest in sorted(receivers, key=lambda i: (distance(gates[source], gates[i]), -spare[i])):
                    count = min(eligible, spare[dest], remaining_road if remaining_road is not None else eligible)
                    if count <= 0:
                        continue
                    queued[source] -= count
                    eligible -= count
                    spare[dest] -= count
                    redirected[dest] += count
                    if remaining_road is not None:
                        remaining_road -= count
                    moves.append({"from": gates[source], "to": gates[dest], "slot": slot, "vehicles": int(count)})
        periods.append({"time": stamp.isoformat(), "end": (stamp + STEP).isoformat(),
                        "demand": int(demand[slot].sum()), "served": int((served + redirected).sum()),
                        "waiting": int(queued.sum()),
                        "by_gate": {gate: {"waiting": int(queued[i]), "served": int(served[i] + redirected[i]), "capacity": caps[i]}
                                    for i, gate in enumerate(gates)}})
    return {
        "periods": periods, "moves": group_moves(moves, stamps),
        "total_exited": sum(row["served"] for row in periods),
        "peak_waiting": max((row["waiting"] for row in periods), default=0),
        "remaining_waiting": int(queued.sum()),
    }


def compare_exit_guidance(frame, limits, settings=None):
    settings = settings or ExitSettings()
    flow = frame.pivot(columns="gate", values="exits").sort_index()
    gates = [gate for gate in MAIN_GATES if gate in flow]
    flow = flow[gates].fillna(0).clip(lower=0).round().astype(int)
    stamps = list(pd.DatetimeIndex(flow.index).tz_convert("Asia/Seoul"))
    demand = flow.to_numpy()
    baseline = run_exit_flow(demand, stamps, gates, limits, settings, False)
    plan = run_exit_flow(demand, stamps, gates, limits, settings, True)
    return {
        "start": stamps[0].isoformat(), "end": (stamps[-1] + STEP).isoformat(), "gates": gates,
        "settings": settings.model_dump(), "default_gate_limits": limits,
        "baseline": baseline, "plan": plan, "demand": int(demand.sum()),
        "diverted": sum(move["vehicles"] for move in plan["moves"]),
        "peak": max(plan["periods"], key=lambda row: row["demand"]),
    }
