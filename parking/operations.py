"""운영 의사결정: 차량 분산과 인력 배치.

* 규칙 기반: 15분마다 목표 점유율을 넘는 게이트의 신규 유입을 여유 게이트로 옮기고, 업무량 비율로 인력을 나눈다.
* 최적화: 차량 분산은 선형계획(GLOP)으로 최대 점유율을 먼저 최소화한 뒤 이동 거리를 최소화하고,
  인력 배치는 정수계획(CP-SAT)으로 교대 근무(고정 길이)를 정해 필요 인원 부족분과 근무 시간을 줄인다.

입력 수요는 예측값이고, 수용 대수·처리량·인당 처리 대수·운전자 유도 응답률은 운영자가 정하는 가정이다.
"""
from collections import defaultdict
from datetime import datetime
from math import floor

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field, model_validator

from .data import MAIN_GATES

STEP = pd.Timedelta(minutes=15)
# 출입구 간 상대 이동 부담 (인접 1, 반대편 2) — 공식 주차 안내의 출입구 배치 기준
DISTANCE = {("동2문", "남2문"): 1, ("동2문", "북2문"): 1, ("남2문", "북2문"): 2}


def distance(a, b):
    return 0 if a == b else DISTANCE.get((a, b), DISTANCE.get((b, a), 2))


class GatePlan(BaseModel):
    name: str
    capacity: int = Field(ge=0, le=10000)
    closed_spaces: int = Field(default=0, ge=0, le=10000)
    minimum_staff: int = Field(default=1, ge=0, le=50)
    exit_lanes: int = Field(default=2, ge=0, le=10)
    extra_exit_lanes: int = Field(default=0, ge=0, le=10)
    lane_throughput: int | None = Field(default=None, ge=1, le=1000)
    gate_exit_capacity: int | None = Field(default=None, ge=1, le=5000)
    entry_capacity: int | None = Field(default=None, ge=1, le=5000)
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
    method: str = Field(default="optimized", pattern="^(optimized|rule)$")
    divert_share: int = Field(default=40, ge=0, le=100)
    shift_hours: int = Field(default=4, ge=1, le=12)
    vehicles_per_staff: int = Field(default=60, ge=1, le=1000)
    exit_limit_per_staff: int | None = Field(default=None, ge=1, le=1000)
    surge_gate: str | None = None
    venue_gate: str | None = None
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
        if self.venue_gate is not None and self.venue_gate not in MAIN_GATES:
            raise ValueError("공연 인접 출입구를 선택하세요.")
        return self


# ----- 규칙 기반 -----
def allocate(workload, minimum, total):
    staff = minimum.copy()
    for _ in range(total - sum(staff.values())):
        active = [gate for gate in staff if workload[gate] > 0]
        if not active:
            break
        gate = max(active, key=lambda name: workload[name] / (staff[name] + 1))
        staff[gate] += 1
    return staff


def transfer_arrivals(arrivals, projected, capacities, target_percent, share=1.0, entry_limit=None, venue_gate=None,
                      busy_destinations=()):
    assigned = arrivals.copy()
    threshold = {gate: floor(capacity * target_percent / 100) for gate, capacity in capacities.items()}
    moved = []
    for source in sorted(projected, key=lambda gate: projected[gate] - threshold[gate], reverse=True):
        excess = min(floor(arrivals[source] * share), max(0, projected[source] - threshold[source]))
        for dest in sorted(projected, key=lambda gate: (
            threshold[gate] - projected[gate], -distance(venue_gate or source, gate), -distance(source, gate)
        ), reverse=True):
            if source == dest or dest in busy_destinations or not excess:
                continue
            count = min(excess, max(0, threshold[dest] - projected[dest]))
            if entry_limit and entry_limit.get(dest):
                count = min(count, max(0, max(entry_limit[dest], arrivals[dest]) - assigned[dest]))
            if count:
                assigned[source] -= count
                assigned[dest] += count
                projected[source] -= count
                projected[dest] += count
                excess -= count
                moved.append({"from": source, "to": dest, "vehicles": count})
    return assigned, moved


# ----- 안내한 차량의 출차 -----
# 다른 출입구로 안내한 차량은 받은 출입구에 주차했다가 그곳으로 나간다. 나가는 시점은 원래 출입구 차량
# (예: 같은 공연 관람객)과 같은 속도를 따른다고 본다. 15분 집계라 차량별 기록 대신 출입구별 출차 비율을 쓴다.
def leave_rates(start, arrivals, departures):
    """rates[i, t]: 조치 없음일 때 출입구 i에 있던 차량(그 구간 입차 포함) 중 t 구간에 나가는 비율."""
    present = start[:, None] + np.cumsum(arrivals - departures, axis=1) + departures
    return np.where(present > 0, np.minimum(1, departures / np.maximum(present, 1)), 0.0)


def staying(rates):
    """stay[i, s, t]: 출입구 i 차량 중 s 구간에 들어와 t 구간이 끝날 때까지 남아 있는 비율 (t >= s)."""
    gates, slots = rates.shape
    stay = np.zeros((gates, slots, slots))
    for s in range(slots):
        stay[:, s, s:] = np.cumprod(1 - rates[:, s:], axis=1)
    return stay


def moved_departures(departures, rates, moves, gates):
    """안내 결과를 반영한 출입구별 출차: 안내한 차량의 출차를 원래 출입구에서 받은 출입구로 옮긴다."""
    stock = np.zeros((len(gates), len(gates)))
    by_slot = defaultdict(list)
    for move in moves:
        by_slot[move["slot"]].append(move)
    result = departures.astype(float).copy()
    for t in range(departures.shape[1]):
        for move in by_slot[t]:
            stock[gates.index(move["from"]), gates.index(move["to"])] += move["vehicles"]
        leaving = stock * rates[:, t][:, None]
        stock -= leaving
        result[:, t] += leaving.sum(axis=0) - leaving.sum(axis=1)
    return np.maximum(result, 0)


# ----- 최적화 -----
def optimize_reroute(gates, start, arrivals, departures, capacity, target_percent, share, entry_limit=None, venue_gate=None):
    """차량 분산 선형계획 (GLOP).

    목표: ① 목표 점유율을 넘는 양(수용 대수 대비 비율 × 15분)의 합 ② 목표를 넘는 최대 점유율 ③ 이동 거리 순으로 작게.
    제약: 신규 유입의 share 이내만 유도, 수용 대수, 입구 처리 능력(entry_limit)."""
    from ortools.linear_solver import pywraplp

    slots = arrivals.shape[1]
    target = target_percent / 100
    # 안내 대수를 정수로 내린 뒤에도 기준(이상이면 혼잡) 아래에 머물도록 0.5%p 낮춰 맞춘다.
    aim = target - 0.005
    pairs = [(i, j) for i in range(len(gates)) for j in range(len(gates)) if i != j and capacity[j] > 0]
    solver = pywraplp.Solver.CreateSolver("GLOP")
    move = {(i, j, t): solver.NumVar(0, solver.infinity(), "") for i, j in pairs for t in range(slots)}
    peak = solver.NumVar(0, solver.infinity(), "peak")
    peak_over = solver.NumVar(0, solver.infinity(), "peak_over")
    solver.Add(peak_over >= peak - aim)
    excess = []
    highs = [solver.NumVar(0, solver.infinity(), "") for _ in range(slots)]
    lows = [solver.NumVar(0, solver.infinity(), "") for _ in range(slots)]
    baseline = start[:, None] + np.cumsum(arrivals - departures, axis=1)
    if not pairs or not any((baseline[i] > target * capacity[i]).any() for i in range(len(gates))):
        return arrivals.copy(), [], None
    stay = staying(leave_rates(start, arrivals, departures))
    for i in range(len(gates)):
        for t in range(slots):
            outgoing = [move[i, j, t] for a, j in pairs if a == i]
            incoming = [move[a, i, t] for a, j in pairs if j == i]
            if outgoing:
                solver.Add(sum(outgoing) <= share * arrivals[i, t])
            if incoming and baseline[i, t] >= target * capacity[i]:
                solver.Add(sum(incoming) == 0)
            if entry_limit is not None and entry_limit[i] and incoming:
                solver.Add(arrivals[i, t] - sum(outgoing) + sum(incoming) <= max(entry_limit[i], arrivals[i, t]))
            # 지금까지 안내한 차량 중 t 구간 끝에 남아 있는 대수만큼 원래 출입구는 줄고 받은 출입구는 는다.
            level = baseline[i, t] + sum(move[a, b, s] * stay[a, s, t] * (1 if b == i else -1)
                                         for a, b in pairs if i in (a, b) for s in range(t + 1))
            if capacity[i] > 0:
                over = solver.NumVar(0, solver.infinity(), "")
                solver.Add(over * capacity[i] >= level - aim * capacity[i])
                solver.Add(level <= peak * capacity[i])
                solver.Add(level <= max(capacity[i], baseline[i, t]))
                solver.Add(highs[t] * capacity[i] >= level)
                solver.Add(lows[t] * capacity[i] <= level + max(0, -baseline[i, t]))
                excess.append(over)
    cost = sum((distance(gates[i], gates[j]) + distance(venue_gate or gates[j], gates[j])) * var
               for (i, j, _), var in move.items())
    solver.Minimize(sum(excess) + peak_over + 0.02 / slots * sum(high - low for high, low in zip(highs, lows)) + 1e-5 * cost)
    if solver.Solve() != pywraplp.Solver.OPTIMAL:
        return arrivals.copy(), [], None
    assigned = arrivals.astype(float).copy()
    moves = []
    for (i, j, t), var in move.items():
        value = floor(var.solution_value() + 1e-6)
        if value > 0:
            assigned[i, t] -= value
            assigned[j, t] += value
            moves.append({"from": gates[i], "to": gates[j], "vehicles": value, "slot": t})
    return assigned.round().astype(int), moves, peak.solution_value()


def optimize_shifts(gates, workload, minimum, total, shift_slots, per_staff, block=4):
    """인력 배치 정수계획 (CP-SAT).

    * 근무조: shift_slots 길이의 교대 시작 인원을 정한다. 같은 시각 근무 인원은 가용 인력 이내.
    * 배치: 근무 중인 인원을 block(기본 1시간) 단위로 출입구에 나눈다.
    * 목표: 최소 인원 미달 > 필요 인원 부족(합계와 최대) > 근무 인시 순으로 작게."""
    from ortools.sat.python import cp_model

    slots = workload.shape[1]
    need = np.ceil(workload / per_staff).astype(int)
    blocks = -(-slots // block)
    model = cp_model.CpModel()
    starts = [model.NewIntVar(0, total, "") for _ in range(slots)]
    on_duty = []
    for t in range(slots):
        on = sum(starts[max(0, t - shift_slots + 1): t + 1])
        model.Add(on <= total)
        on_duty.append(on)
    assign = {(g, b): model.NewIntVar(0, total, "") for g in range(len(gates)) for b in range(blocks)}
    # 인력이 모자랄 때 한 출입구에 부족분이 몰리지 않도록 가장 큰 부족 인원도 함께 줄인다.
    worst = model.NewIntVar(0, int(need.max()) + total, "worst")
    penalties = []
    for t in range(slots):
        model.Add(sum(assign[g, t // block] for g in range(len(gates))) <= on_duty[t])
        for g in range(len(gates)):
            short = model.NewIntVar(0, int(need.max()) + total, "")
            below = model.NewIntVar(0, minimum[g], "")
            model.Add(short >= int(need[g, t]) - assign[g, t // block])
            model.Add(below >= minimum[g] - assign[g, t // block])
            model.Add(worst >= short)
            penalties.append(1000 * below + 100 * short)
    model.Minimize(sum(penalties) + 300 * worst + sum(on_duty))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 8
    solver.parameters.num_workers = 8
    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    staff = np.array([[solver.Value(assign[g, t // block]) for t in range(slots)] for g in range(len(gates))])
    crews = [{"start_slot": s, "end_slot": min(slots, s + shift_slots), "staff": solver.Value(var)}
             for s, var in enumerate(starts) if solver.Value(var)]
    shortfall = int(np.maximum(0, need - staff).sum())
    return {"staff": staff, "crews": crews, "need": need, "shortfall": shortfall,
            "status": "optimal" if status == cp_model.OPTIMAL else "feasible"}


# ----- 시뮬레이션 -----
def scenario_arrays(frame, starting, gates):
    stamps = sorted(set(frame.index))
    rows = frame.set_index("gate", append=True)
    get = lambda gate, column: np.array([int(rows.at[(stamp, gate), column]) for stamp in stamps])
    arrivals = np.array([get(gate, "entries") for gate in gates])
    remaining = np.array([get(gate, "remaining") for gate in gates])
    previous = np.column_stack([np.array([starting[gate] for gate in gates]), remaining[:, :-1]])
    departures = np.maximum(0, previous + arrivals - remaining)
    return stamps, arrivals, departures


def run_plan(plan, gates, stamps, arrivals, departures, exit_flow, start, kind):
    settings = {gate.name: gate for gate in plan.gates}
    effective = np.array([settings[g].capacity - settings[g].closed_spaces for g in gates], dtype=float)
    slots = len(stamps)
    moves, peak_bound = [], None
    assigned = arrivals.copy()
    if kind != "none" and plan.reroute:
        if kind == "optimized":
            limits = [settings[g].entry_capacity for g in gates]
            assigned, moves, peak_bound = optimize_reroute(gates, start, arrivals, departures, effective,
                                                           plan.target_percent, plan.divert_share / 100,
                                                           limits if any(limits) else None, plan.venue_gate)
        else:
            level = start.astype(float).copy()
            original = start[:, None] + np.cumsum(arrivals - departures, axis=1)
            rates = leave_rates(start, arrivals, departures)
            stock = np.zeros((len(gates), len(gates)))  # stock[i, j]: i로 오던 차량 중 j로 안내해 남아 있는 대수
            for t in range(slots):
                leaving = stock * rates[:, t][:, None]
                stock -= leaving
                outflow = departures[:, t] + leaving.sum(axis=0) - leaving.sum(axis=1)
                projected = {g: int(level[i] + arrivals[i, t] - outflow[i]) for i, g in enumerate(gates)}
                incoming = {g: int(arrivals[i, t]) for i, g in enumerate(gates)}
                result, moved = transfer_arrivals(incoming, projected, dict(zip(gates, effective)),
                                                  plan.target_percent, plan.divert_share / 100,
                                                  {g: settings[g].entry_capacity for g in gates}, plan.venue_gate,
                                                  {g for i, g in enumerate(gates) if original[i, t] >= effective[i] * plan.target_percent / 100})
                for i, g in enumerate(gates):
                    assigned[i, t] = result[g]
                for item in moved:
                    stock[gates.index(item["from"]), gates.index(item["to"])] += item["vehicles"]
                moves.extend({**item, "slot": t} for item in moved)
                level = level + assigned[:, t] - outflow

    # 안내한 차량은 받은 출입구에서 나가므로 출차 흐름과 출차 처리 업무도 그쪽으로 옮긴다.
    outflows = moved_departures(departures, leave_rates(start, arrivals, departures), moves, gates) if moves else departures
    exit_flow = np.maximum(exit_flow + outflows - departures, 0)
    surge = np.zeros_like(arrivals)
    if plan.surge_out and plan.surge_gate in gates:
        surge[gates.index(plan.surge_gate), 0] = plan.surge_out
    demand_work = assigned + exit_flow + surge
    minimum = [settings[g].minimum_staff for g in gates]
    crews, shortfall, solver_status = [], None, None
    if kind == "optimized":
        result = optimize_shifts(gates, demand_work, minimum, plan.staff, plan.shift_hours * 4, plan.vehicles_per_staff)
        if result:
            staff, crews, shortfall, solver_status = result["staff"], result["crews"], result["shortfall"], result["status"]
        else:
            kind = "rule"
    if kind != "optimized":
        staff = np.zeros_like(arrivals)
        for t in range(slots):
            alloc = allocate({g: int(demand_work[i, t]) for i, g in enumerate(gates)},
                             {g: settings[g].minimum_staff for g in gates}, plan.staff)
            staff[:, t] = [alloc[g] for g in gates]
        need = np.ceil(demand_work / plan.vehicles_per_staff)
        shortfall = int(np.maximum(0, need - staff).sum())

    level = start.astype(float).copy()
    queued = np.zeros(len(gates))
    backlog_series, level_series = [], []
    for t in range(slots):
        demand = np.minimum(level + assigned[:, t], outflows[:, t] + queued + surge[:, t])
        limit = np.full(len(gates), np.inf)
        for i, g in enumerate(gates):
            lanes = settings[g].exit_lanes + (settings[g].extra_exit_lanes if kind != "none" else 0)
            if settings[g].lane_throughput:
                limit[i] = lanes * settings[g].lane_throughput
            elif settings[g].gate_exit_capacity:
                limit[i] = settings[g].gate_exit_capacity
            if plan.exit_limit_per_staff:
                limit[i] = min(limit[i], staff[i, t] * plan.exit_limit_per_staff)
        out = np.minimum(demand, limit)
        queued = demand - out
        level = level + assigned[:, t] - out
        level_series.append(level.copy())
        backlog_series.append(queued.copy())
    levels, backlogs = np.array(level_series).T, np.array(backlog_series).T
    percent = np.where(effective[:, None] > 0, levels / np.maximum(effective[:, None], 1) * 100, np.nan)
    need = np.ceil(demand_work / plan.vehicles_per_staff)
    return {"kind": kind, "work": demand_work, "levels": levels, "backlogs": backlogs, "percent": percent, "staff": staff,
            "moves": group_moves(moves, stamps), "crews": crews, "shortfall": shortfall, "need": need, "assigned": assigned,
            "peak_bound": peak_bound, "solver": solver_status, "effective": effective}


def group_moves(moves, stamps):
    routes = defaultdict(list)
    for move in moves:
        routes[move["from"], move["to"]].append((move["slot"], move["vehicles"]))
    result = []
    for (source, target), slots in routes.items():
        periods = []
        for slot, count in sorted(slots):
            start, end = stamps[slot], stamps[slot] + STEP
            if periods and periods[-1]["end"] == start.isoformat():
                periods[-1]["end"] = end.isoformat()
                periods[-1]["vehicles"] += count
            else:
                periods.append({"start": start.isoformat(), "end": end.isoformat(), "vehicles": count})
        result.append({"from": source, "to": target, "vehicles": sum(period["vehicles"] for period in periods),
                       "windows": periods})
    return result


def summary_metrics(result, plan, gates):
    percent = result["percent"]
    open_percent = percent[result["effective"] > 0]
    busy = (open_percent >= plan.target_percent).any(axis=0)
    spread = float(np.ptp(open_percent, axis=0).mean()) if len(open_percent) > 1 else 0
    load = result["work"] / np.maximum(result["staff"], 1)
    return {"max_percent": round(float(open_percent.max()), 1) if open_percent.size else None, "busy_minutes": int(busy.sum() * 15),
            "imbalance": round(spread, 1),
            "max_overflow": int(np.maximum(0, result["levels"] - result["effective"][:, None]).max()),
            "max_backlog": int(result["backlogs"].max()), "staff_shortfall": int(result["shortfall"] or 0),
            "peak_load_per_staff": round(float(load.max()), 1),
            "staff_hours": round(float(result["staff"].sum()) / 4, 1),
            "moved": int(sum(item["vehicles"] for item in result["moves"]))}


def simulate(frame, starting, plan):
    gates = [gate.name for gate in plan.gates]
    settings = {gate.name: gate for gate in plan.gates}
    stamps, arrivals, departures = scenario_arrays(frame, starting, gates)
    flow = frame.pivot(columns="gate", values="exits").reindex(index=stamps, columns=gates).to_numpy().T
    start = np.array([starting[g] if settings[g].starting_vehicles is None else settings[g].starting_vehicles for g in gates])
    baseline_start = np.array([starting[g] for g in gates])
    none = run_plan(plan, gates, stamps, arrivals, departures, flow, baseline_start, "none")
    rule = run_plan(plan, gates, stamps, arrivals, departures, flow, start, "rule")
    chosen = run_plan(plan, gates, stamps, arrivals, departures, flow, start, plan.method) if plan.method == "optimized" else rule
    nominal = np.array([settings[g].capacity for g in gates], dtype=float)
    records = []
    for t, stamp in enumerate(stamps):
        for i, gate in enumerate(gates):
            records.append({
                "time": stamp.isoformat(), "gate": gate, "staff": int(chosen["staff"][i, t]),
                "need": int(chosen["need"][i, t]),
                "baseline": int(round(none["levels"][i, t])), "scenario": int(round(chosen["levels"][i, t])),
                "exit_backlog": int(round(chosen["backlogs"][i, t])),
                "arrivals": int(arrivals[i, t]), "assigned": int(chosen["assigned"][i, t]),
                "baseline_percent": round(100 * none["levels"][i, t] / nominal[i], 1) if nominal[i] else None,
                "scenario_percent": None if np.isnan(chosen["percent"][i, t]) else round(float(chosen["percent"][i, t]), 1),
                "overflow": int(max(0, round(chosen["levels"][i, t] - chosen["effective"][i]))),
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
            "busy_windows": windows(rows, lambda row: row["scenario_percent"] is not None and row["scenario_percent"] >= plan.target_percent),
            "full_windows": windows(rows, lambda row: row["scenario_percent"] is not None and row["scenario_percent"] >= 100),
        })
    shifts = staff_blocks(chosen["staff"], gates, stamps)
    crews = [{"staff": item["staff"], "start": stamps[item["start_slot"]].isoformat(),
              "end": (stamps[item["end_slot"] - 1] + STEP).isoformat()} for item in chosen["crews"]]
    comparison = [{"plan": label, **summary_metrics(result, plan, gates)}
                  for label, result in (("조치 없음", none), ("규칙 기반", rule), ("최적화 (OR-Tools)", chosen))
                  if not (label.startswith("최적화") and plan.method != "optimized")]
    return {"gates": final, "rows": records, "moves": chosen["moves"], "shifts": shifts, "crews": crews, "comparison": comparison,
            "method": chosen["kind"], "solver": chosen["solver"],
            "peak_bound": None if chosen["peak_bound"] is None else round(chosen["peak_bound"] * 100, 1)}


def staff_blocks(staff, gates, stamps):
    """15분별 배치표를 같은 인원이 이어지는 구간으로 묶는다 (규칙 기반 표시용)."""
    blocks = []
    for i, gate in enumerate(gates):
        start, current = 0, staff[i, 0]
        for t in range(1, len(stamps) + 1):
            if t == len(stamps) or staff[i, t] != current:
                if current:
                    end = stamps[t - 1] + STEP
                    blocks.append({"gate": gate, "staff": int(current), "start": stamps[start].isoformat(), "end": end.isoformat()})
                if t < len(stamps):
                    start, current = t, staff[i, t]
    return blocks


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


def lane_defaults(lanes, gate, gate_totals=None):
    """같은 출입구의 관측 처리량으로 운영 기본값을 구성한다."""
    if gate_totals:
        return {"exit_lanes": 0, "lane_throughput": None,
                "gate_exit_capacity": gate_totals.get("exit", {}).get(gate, {}).get("peak"),
                "entry_capacity": gate_totals.get("entry", {}).get(gate, {}).get("peak")}
    exits = [lane for lane in lanes.get("exit", {}).get(gate, []) if not lane["lane"].startswith("정산")]
    entries = [lane for lane in lanes.get("entry", {}).get(gate, []) if not lane["lane"].startswith("정산")]
    return {"exit_lanes": len(exits) or 2,
            "lane_throughput": round(sum(lane["peak"] for lane in exits) / len(exits)) if exits else None,
            "entry_capacity": sum(lane["peak"] for lane in entries) or None}


def recommend(frame, starting, gates, capacity, lanes, staff=12, gate_totals=None, venue_gate=None):
    """메인 화면용 기본 운영안: 기본 가정으로 최적화를 한 번 돌린다."""
    plan = Plan(gates=[GatePlan(name=gate, capacity=capacity[gate], minimum_staff=1, **lane_defaults(lanes, gate, gate_totals))
                       for gate in gates], staff=max(staff, len(gates)), vehicles_per_staff=40, venue_gate=venue_gate)
    return simulate(frame, starting, plan)
