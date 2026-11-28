import csv
import io
import logging
from subprocess import SubprocessError
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Literal

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .data import DEFAULT_YEAR, MAIN_GATES, RAW, ROOT, TARGETS, congestion_summary, default_parking_path, demo_history, kst, read_history
from .evidence import evidence
from .model import MODEL_NAMES, WEATHER, Context, Engine
from .operations import Plan, simulate
from .sources import SEOUL, live_count, setting

DIST = ROOT / "web" / "dist"
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    raw = Path(setting("PARKING_CSV") or default_parking_path())
    year = int(setting("PARKING_YEAR") or DEFAULT_YEAR)
    if not raw.exists() and setting("PARKING_CSV"):
        raise FileNotFoundError(raw)
    data_root = Path(setting("PARKING_CONTEXT_DIR") or RAW)
    history = read_history(raw, year) if raw.exists() else demo_history()
    if setting("PARKING_REQUIRE_FULL_YEAR") == "1" and not history.counts.get("full_year"):
        raise ValueError(f"{year}년 전체 날짜가 확인된 입출차 원본이 필요합니다.")
    app.state.engine = Engine(history, Context(data_root))
    app.state.congestion = congestion_summary(data_root)
    app.state.evidence = evidence(data_root)
    yield


app = FastAPI(title="올림픽공원 주차운영", lifespan=lifespan)


def today():
    return datetime.now(SEOUL).date()


def issued_at(day):
    now = kst(datetime.now(SEOUL))
    return kst(day) if day < now.date() else now.floor("15min")


def check_gate(engine, gate):
    if gate != "all" and gate not in engine.gates:
        raise HTTPException(400, "학습 데이터에 없는 게이트입니다.")


def choose_rows(frame, gate):
    if gate == "all":
        return frame.groupby(level="time")[list(TARGETS)].sum()
    return frame[frame["gate"] == gate][list(TARGETS)]


def summarize(frame):
    peak = frame["remaining"].idxmax()
    return {"entry_total": int(frame["entries"].sum()), "exit_total": int(frame["exits"].sum()),
            "peak_remaining": int(frame.at[peak, "remaining"]), "peak_time": peak.isoformat(),
            "peak_entry_time": frame["entries"].idxmax().isoformat(),
            "peak_exit_time": frame["exits"].idxmax().isoformat()}


@app.get("/api/status")
def status():
    engine = app.state.engine
    history = engine.history
    return {"today": today().isoformat(), "demo": history.demo, "gates": engine.gates,
            "main_gates": [gate for gate in MAIN_GATES if gate in engine.gates],
            "history": history.counts,
            "training_days": engine.evaluation_train_days,
            "final_training_days": engine.final_train_days,
            "final_training_start": history.dates[0].isoformat(),
            "final_training_end": history.dates[-1].isoformat(),
            "observed_dates": [day.isoformat() for day in history.dates],
            "validation_dates": [day.isoformat() for day in engine.validation_days],
            "congestion": app.state.congestion,
            "context": {"holidays": len(engine.context.holidays), "events": len(engine.context.events),
                        "forecast_snapshots": int(engine.context.weather["issued_at"].nunique()),
                        "weather_observed": engine.context.observed,
                        "observed_weather_hours": len(engine.context.observed_weather),
                        "events_used": "near_start" in engine.features or "ongoing" in engine.features or "near_end" in engine.features,
                        "weather_used": any(field in engine.features for field in WEATHER)},
            "selected": {target: MODEL_NAMES[method] for target, method in engine.selected.items()},
            "recommended": {target: MODEL_NAMES[method] for target, method in engine.recommended.items()},
            "public_events": len(engine.context.public_schedule)}


@lru_cache(maxsize=2)
def cached_live(minute):
    try:
        count = live_count()
    except (OSError, ValueError, KeyError, TypeError, IndexError, SubprocessError) as exc:
        log.info("Live parking unavailable: %s", type(exc).__name__)
        return {"available": False, "total": None}
    return {"available": True, "total": count, "fetched_at": datetime.now(SEOUL).isoformat()}


@app.get("/api/live")
def live():
    return cached_live(datetime.now(SEOUL).replace(second=0, microsecond=0))


@app.get("/api/forecast")
def forecast(day: date | None = None, days: int = Query(1, ge=1, le=7),
             interval: Literal["15", "30", "60"] = "30", gate: str = "all",
             method: Literal["recommended", "ai", "previous_day", "previous_week"] = "recommended"):
    engine = app.state.engine
    day = day or today()
    check_gate(engine, gate)
    issued = issued_at(day)
    full = engine.forecast(day, days, issued, method=method)
    rows = choose_rows(full, gate)
    timeline = rows.resample(f"{interval}min").agg({"entries": "sum", "exits": "sum", "remaining": "last"})
    timeline = [{"time": stamp.isoformat(), **{target: int(row[target]) for target in TARGETS}}
                for stamp, row in timeline.iterrows()]
    selected = engine.gates if gate == "all" else [gate]
    by_gate = [{"gate": name, **summarize(choose_rows(full, name))} for name in selected]
    start, end = kst(day), kst(day + timedelta(days=days))
    events = engine.context.event_list(start, end, issued)
    public_events = engine.context.public_events(day, day + timedelta(days=days - 1))
    weather = engine.context.features(pd.date_range(start, end, freq="h", inclusive="left"), issued)
    weather_hours = int(weather["temperature"].count())
    weather_context = None
    if weather_hours:
        weather_context = {"hours": weather_hours, "min": float(weather["temperature"].min()),
                           "max": float(weather["temperature"].max()),
                           "max_rain": None if weather["rain_probability"].isna().all() else float(weather["rain_probability"].max())}
    return {"date": day.isoformat(), "days": days, "gate": gate, "interval": int(interval),
            "issued_at": issued.isoformat(), "retrospective": day < today(), "summary": summarize(rows),
            "rows": timeline, "by_gate": by_gate, "events": events, "public_events": public_events, "method": method,
            "holiday": engine.context.holidays.get(day.isoformat()), "weather": weather_context}


@app.get("/api/explain")
def explain(day: date, gate: str, slot: int = Query(64, ge=0, le=95),
            target: Literal["entries", "exits", "remaining"] = "remaining"):
    engine = app.state.engine
    check_gate(engine, gate)
    if gate == "all":
        raise HTTPException(400, "설명에 사용할 게이트를 선택하세요.")
    return engine.explain(day, gate, slot, target, issued_at(day))


@app.get("/api/evaluation")
def evaluation():
    engine = app.state.engine
    return {"days": [day.isoformat() for day in engine.validation_days],
            "training_days": engine.evaluation_train_days, "refit_days": engine.final_train_days,
            "models": [{"key": key, "name": name} for key, name in MODEL_NAMES.items() if key != "sarimax"],
            "scores": engine.validation, "selected": engine.selected, "recommended": engine.recommended,
            "sarimax": engine.sarimax}


@app.get("/api/backtest")
def backtest(day: date, gate: str = "all", target: Literal["entries", "exits", "remaining"] = "entries"):
    engine = app.state.engine
    check_gate(engine, gate)
    if day not in engine.validation_days:
        raise HTTPException(400, "학습에서 제외해 평가한 날짜만 비교할 수 있습니다.")
    method = engine.recommended[target]
    ai = engine.selected[target]
    rows = engine.holdout
    rows = rows[rows["time"].dt.date == day]
    if gate != "all":
        rows = rows[rows["gate"] == gate]
    series = rows.groupby("time").sum(numeric_only=True)
    return {"day": day.isoformat(), "gate": gate, "target": target,
            "recommended": MODEL_NAMES[method], "ai": MODEL_NAMES[ai],
            "rows": [{"time": stamp.isoformat(), "actual": int(row[target]),
                      "recommended": int(row[f"{method}_{target}"]), "ai": int(row[f"{ai}_{target}"])}
                     for stamp, row in series.iterrows()]}


@app.get("/api/evidence")
def public_evidence():
    return app.state.evidence


@app.get("/api/history")
def history(start: date, days: int = Query(7, ge=1, le=31), gate: str = "all",
            mode: Literal["actual", "forecast"] = "actual", download: bool = False):
    engine = app.state.engine
    check_gate(engine, gate)
    if mode == "actual" and engine.history.demo:
        raise HTTPException(409, "시연용 데이터에서는 실측 보고서를 제공하지 않습니다.")
    if mode == "actual":
        values = engine.history.frame
        values = values[(values.index >= kst(start)) & (values.index < kst(start + timedelta(days=days)))]
    else:
        values = engine.forecast(start, days, issued_at(start))
    values = choose_rows(values, gate)
    days_available = {day.date(): summarize(group) for day, group in values.groupby(values.index.normalize())}
    rows = [{"date": day.isoformat(), **days_available.get(day, {})}
            for day in (start + timedelta(days=i) for i in range(days))]
    if download:
        buffer = io.StringIO()
        fields = ("date", "entry_total", "exit_total", "peak_remaining", "peak_time", "peak_entry_time", "peak_exit_time")
        writer = csv.DictWriter(buffer, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
        return Response("\ufeff" + buffer.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="parking-{mode}-{start}.csv"'})
    return {"gate": gate, "mode": mode, "rows": rows, "available_days": len(days_available)}


@app.post("/api/simulate")
def simulation(plan: Plan, day: date, slot: int = Query(64, ge=0, le=95),
               slots: int = Query(12, ge=1, le=32)):
    engine = app.state.engine
    names = [item.name for item in plan.gates]
    for name in names:
        check_gate(engine, name)
    start = kst(day) + pd.Timedelta(minutes=15 * slot)
    end = start + pd.Timedelta(minutes=15 * slots)
    previous_slot = start - pd.Timedelta(minutes=15)
    first = previous_slot.date()
    last = (end - pd.Timedelta(minutes=15)).date()
    frame = engine.forecast(first, (last - first).days + 1, issued_at(day))
    subset = frame[frame["gate"].isin(names)]
    starting = subset[subset.index == previous_slot].set_index("gate")["remaining"].astype(int).to_dict()
    result = simulate(subset[(subset.index >= start) & (subset.index < end)], starting, plan)
    result["start"] = start.isoformat()
    result["end"] = end.isoformat()
    return result


@app.get("/api/departure")
def departure(day: date, slot: int = Query(84, ge=0, le=95), gate: str = "all"):
    engine = app.state.engine
    check_gate(engine, gate)
    start = kst(day) + pd.Timedelta(minutes=15 * slot)
    end = start + pd.Timedelta(hours=4)
    frame = choose_rows(engine.forecast(day, 2, issued_at(day)), gate)
    window = frame[(frame.index >= start) & (frame.index < end)]
    first = int(window.iloc[0]["remaining"])
    within_threshold = window["remaining"] <= first * .1
    sustained = within_threshold & within_threshold.shift(-1, fill_value=False)
    released = window[sustained].index
    return {"start": start.isoformat(), "initial": first, "below_ten_percent_at": released[0].isoformat() if first and len(released) else None,
            "rows": [{"time": stamp.isoformat(), "remaining": int(row["remaining"]), "exits": int(row["exits"])}
                     for stamp, row in window.iterrows()]}


if (DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def frontend():
    entry = DIST / "index.html"
    if not entry.is_file():
        return JSONResponse({"detail": "web 폴더에서 npm run build를 실행하세요.", "api": "/docs"})
    return FileResponse(entry)
