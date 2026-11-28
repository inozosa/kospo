from collections import defaultdict
from datetime import datetime
from math import floor

from pydantic import BaseModel, Field, model_validator

from .data import MAIN_GATES


class GatePlan(BaseModel):
    name: str
    capacity: int = Field(ge=0, le=10000)
    closed_spaces: int = Field(default=0, ge=0, le=10000)
    minimum_staff: int = Field(default=1, ge=0, le=50)
    extra_exit_lanes: int = Field(default=0, ge=0, le=10)
    starting_vehicles: int | None = Field(default=None, ge=0, le=10000)

    @model_validator(mode="after")
    def check_capacity(self):
        if self.closed_spaces > self.capacity:
            raise ValueError("폐쇄 면수가 전체 수용 대수를 초과합니다.")
        return self


class Plan(BaseModel):
    gates: list[GatePlan] = Field(min_length=1, max_length=3)
    staff: int = Field(default=12, ge=0, le=100)
    target_percent: int = Field(default=85, ge=50, le=100)
    reroute: bool = True
    exit_limit_per_staff: int | None = Field(default=None, ge=1, le=1000)
    exit_limit_per_extra_lane: int = Field(default=0, ge=0, le=1000)
    surge_gate: str | None = None
    surge_out: int = Field(default=0, ge=0, le=3000)

    @model_validator(mode="after")
    def check_gate_plan(self):
        names = [gate.name for gate in self.gates]
        if len(set(names)) != len(names) or not set(names) <= set(MAIN_GATES):
            raise ValueError("서로 다른 동2문·남2문·북2문을 입력하세요.")
        if sum(gate.minimum_staff for gate in self.gates) > self.staff:
            raise ValueError("최소 배치 인원 합계가 가용 인력을 초과합니다.")
        if self.surge_out and self.surge_gate not in names:
            raise ValueError("추가 출차 수요를 적용할 게이트를 입력하세요.")
        return self


def allocate(workload, minimum, total):
    staff = minimum.copy()
    for _ in range(total - sum(staff.values())):
        active = [gate for gate in staff if workload[gate] > 0]
        if not active:
            break
        gate = max(active, key=lambda name: workload[name] / (staff[name] + 1))
        staff[gate] += 1
    return staff


def transfer_arrivals(arrivals, projected, capacities, target_percent):
    assigned = arrivals.copy()
    threshold = {gate: floor(capacity * target_percent / 100) for gate, capacity in capacities.items()}
    moved = []
    for source in sorted(projected, key=lambda gate: projected[gate] - threshold[gate], reverse=True):
        excess = min(arrivals[source], max(0, projected[source] - threshold[source]))
        for dest in sorted(projected, key=lambda gate: threshold[gate] - projected[gate], reverse=True):
            if source == dest or not excess:
                continue
            count = min(excess, max(0, threshold[dest] - projected[dest]))
            if count:
                assigned[source] -= count
                assigned[dest] += count
                projected[source] -= count
                projected[dest] += count
                excess -= count
                moved.append({"from": source, "to": dest, "vehicles": count})
    return assigned, moved


def simulate(frame, starting, plan):
    gates = [gate.name for gate in plan.gates]
    nominal = {gate.name: gate.capacity for gate in plan.gates}
    effective = {gate.name: gate.capacity - gate.closed_spaces for gate in plan.gates}
    minimum = {gate.name: gate.minimum_staff for gate in plan.gates}
    previous_target = starting.copy()
    baseline = starting.copy()
    scenario = {
        gate.name: starting[gate.name] if gate.starting_vehicles is None else gate.starting_vehicles
        for gate in plan.gates
    }
    queued = dict.fromkeys(gates, 0)
    records = []
    totals = defaultdict(int)

    for slot, (stamp, group) in enumerate(frame.groupby(level="time")):
        group = group.set_index("gate")
        arrivals = {gate: int(group.at[gate, "entries"]) for gate in gates}
        workloads = {gate: arrivals[gate] + int(group.at[gate, "exits"]) + queued[gate] for gate in gates}
        if slot == 0 and plan.surge_out:
            workloads[plan.surge_gate] += plan.surge_out
        staff = allocate(workloads, minimum, plan.staff)
        departures, base_departures = {}, {}
        for gate in gates:
            target = int(group.at[gate, "remaining"])
            cohort_out = max(0, previous_target[gate] + arrivals[gate] - target)
            previous_target[gate] = target
            base_departures[gate] = min(baseline[gate], cohort_out)
            surge = plan.surge_out if slot == 0 and plan.surge_gate == gate else 0
            demand = min(scenario[gate], cohort_out + queued[gate] + surge)
            if plan.exit_limit_per_staff is not None:
                settings = next(row for row in plan.gates if row.name == gate)
                limit = staff[gate] * plan.exit_limit_per_staff + settings.extra_exit_lanes * plan.exit_limit_per_extra_lane
            else:
                limit = demand
            departures[gate] = min(limit, demand)
            queued[gate] = demand - departures[gate]
        projected = {gate: scenario[gate] + arrivals[gate] - departures[gate] for gate in gates}
        assigned, moves = transfer_arrivals(arrivals, projected, effective, plan.target_percent) if plan.reroute else (arrivals, [])
        for move in moves:
            totals[move["from"], move["to"]] += move["vehicles"]
        for gate in gates:
            baseline[gate] += arrivals[gate] - base_departures[gate]
            scenario[gate] += assigned[gate] - departures[gate]
            records.append({
                "time": stamp.isoformat(), "gate": gate, "staff": staff[gate],
                "baseline": baseline[gate], "scenario": scenario[gate], "exit_backlog": queued[gate],
                "baseline_percent": round(100 * baseline[gate] / nominal[gate], 1) if nominal[gate] else None,
                "scenario_percent": round(100 * scenario[gate] / effective[gate], 1) if effective[gate] else None,
                "overflow": max(0, scenario[gate] - effective[gate]),
            })
    final = []
    for gate in gates:
        rows = [row for row in records if row["gate"] == gate]
        final.append({
            "gate": gate, "max_staff": max(row["staff"] for row in rows),
            "baseline_peak": max((row["baseline_percent"] for row in rows if row["baseline_percent"] is not None), default=None),
            "scenario_peak": max((row["scenario_percent"] for row in rows if row["scenario_percent"] is not None), default=None),
            "max_overflow": max(row["overflow"] for row in rows),
            "max_backlog": max(row["exit_backlog"] for row in rows),
            "busy_windows": windows(rows, lambda row: (
                row["scenario_percent"] is not None and row["scenario_percent"] >= plan.target_percent
            )),
            "full_windows": windows(rows, lambda row: (
                row["scenario"] >= effective[gate] if effective[gate] else row["scenario"] > 0
            )),
        })
    return {"gates": final, "rows": records, "moves": [
        {"from": source, "to": dest, "vehicles": vehicles} for (source, dest), vehicles in totals.items()
    ]}


def windows(rows, qualifies):
    ranges = []
    start = None
    for row in rows:
        stamp = datetime.fromisoformat(row["time"])
        if qualifies(row):
            if start is None:
                start = stamp
        elif start is not None:
            ranges.append({"start": start.isoformat(), "end": stamp.isoformat()})
            start = None
    if start is not None:
        ranges.append({"start": start.isoformat(), "end": None})
    return ranges
