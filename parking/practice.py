"""Run the operator exercise using its own synthetic input file."""
import json

import pandas as pd

from .data import ROOT, kst
from .egress import ExitSettings, compare_exit_guidance
from .operations import GatePlan, Plan, STEP, simulate

PRACTICE_FILE = ROOT / "data" / "scenarios" / "combined-concert.json"


def run_practice(path, staff=None):
    exercise = json.loads(path.read_text(encoding="utf-8"))
    staff = exercise["default_staff"] if staff is None else staff
    start = kst(exercise["start"])
    closure = exercise["closed"]
    rows, plans, starting = [], [], {}
    for gate, spec in exercise["gates"].items():
        current = starting[gate] = spec["starting"]
        available = spec["capacity"] - (closure["spaces"] if closure["gate"] == gate else 0)
        plans.append(GatePlan(name=gate, capacity=available, minimum_staff=1,
                              entry_capacity=spec["entry_per_quarter"], gate_exit_capacity=spec["exit_per_quarter"]))
        for block, (arrivals, exits) in enumerate(spec["flow"]):
            for half in (0, 1):
                entered = (arrivals + half) // 2
                departed = min(current + entered, (exits + half) // 2)
                current += entered - departed
                rows.append({"time": start + (block * 2 + half) * STEP, "gate": gate,
                             "entries": entered, "exits": departed, "remaining": current})
    frame = pd.DataFrame(rows).set_index("time").sort_index()
    plan = Plan(gates=plans, staff=staff, vehicles_per_staff=40, venue_gate=closure["gate"])
    result = simulate(frame, starting, plan)
    end = frame.index[-1] + STEP
    egress = compare_exit_guidance(frame, {gate: spec["exit_per_quarter"] for gate, spec in exercise["gates"].items()},
                                   ExitSettings(**exercise.get("exit_guidance", {})))
    return {"name": exercise["name"], "date": exercise["date"], "events": exercise["events"], "closed": closure,
            "staff": staff, "default_staff": exercise["default_staff"], "starting": starting,
            "entries": int(frame["entries"].sum()), "start": start.isoformat(), "end": end.isoformat(),
            "exit_guidance": {**egress, "simulated": True, "basis": "가상 공연 두 건이 동시에 끝나는 날"}, **result}
