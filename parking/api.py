import csv
import io
import json
import logging
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from subprocess import SubprocessError
from typing import Literal

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .data import (DEFAULT_YEAR, MAIN_GATES, RAW, ROOT, TARGETS, congestion_summary, default_parking_path,
                   demo_history, history_cache_key, kst, load_history)
from .evidence import evidence
from .model import GROUPS, HORIZONS, MODEL_NAMES, TARGET_NAMES, Context, Engine, load_engine
from .operations import Plan, recommend, simulate
from .sources import SEOUL, live_count, setting

DIST = ROOT / "web" / "dist"
BUSY, FULL = 85, 100
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    raw = Path(setting("PARKING_CSV") or default_parking_path())
    year = int(setting("PARKING_YEAR") or DEFAULT_YEAR)
    if not raw.exists() and setting("PARKING_CSV"):
        raise FileNotFoundError(raw)
    data_root = Path(setting("PARKING_CONTEXT_DIR") or RAW)
    context = Context(data_root)
    if raw.exists():
        history = load_history(raw, year)
        if setting("PARKING_REQUIRE_FULL_YEAR") == "1" and not history.counts.get("full_year"):
            raise ValueError(f"{year}년 전체 날짜가 확인된 입출차 원본이 필요합니다.")
        engine = load_engine(history, history_cache_key(raw, year), context, log=log.info)
    else:
        engine = Engine(demo_history(), context, log=log.info)
    app.state.engine = engine
    quality = (raw if raw.is_dir() else raw.parent) / "quality.json"
    app.state.quality = json.loads(quality.read_text(encoding="utf-8")) if quality.is_file() else None
    app.state.congestion = congestion_summary(data_root)
    app.state.evidence = evidence(data_root)
    app.state.factors = factor_tables(engine)
    app.state.exit_offset = exit_offset(engine)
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


def capacity_of(engine, gate):
    if gate == "all":
        return sum(engine.capacity.values())
    return engine.capacity.get(gate)


def spans(series, threshold):
    """임계값 이상인 구간의 시작·해소 시각."""
    result, start = [], None
    for stamp, value in series.items():
        if value >= threshold and start is None:
            start = stamp
        elif value < threshold and start is not None:
            result.append({"start": start.isoformat(), "end": stamp.isoformat()})
            start = None
    if start is not None:
        result.append({"start": start.isoformat(), "end": None})
    return result


def summarize(frame, capacity=None):
    peak = frame["remaining"].idxmax()
    result = {"entry_total": int(frame["entries"].sum()), "exit_total": int(frame["exits"].sum()),
              "peak_remaining": int(frame.at[peak, "remaining"]), "peak_time": peak.isoformat(),
              "peak_entry_time": frame["entries"].idxmax().isoformat(),
              "peak_exit_time": frame["exits"].idxmax().isoformat(),
              "peak_entries": int(frame["entries"].max()), "peak_exits": int(frame["exits"].max())}
    if capacity:
        percent = frame["remaining"] / capacity * 100
        busy = spans(percent, BUSY)
        full = spans(percent, FULL)
        result.update({"capacity": capacity, "peak_percent": round(float(percent.max()), 1),
                       "busy_windows": busy, "full_at": full[0]["start"] if full else None})
    return result


@app.get("/api/status")
def status():
    engine = app.state.engine
    history = engine.history
    events = engine.context.events
    return {"today": today().isoformat(), "demo": history.demo, "gates": engine.gates,
            "main_gates": [gate for gate in MAIN_GATES if gate in engine.gates],
            "history": {key: value for key, value in history.counts.items() if key != "lanes"},
            "lanes": history.counts.get("lanes", {}),
            "capacity": engine.capacity, "thresholds": {"busy": BUSY, "full": FULL},
            "training_days": engine.evaluation_train_days,
            "final_training_days": engine.final_train_days,
            "final_training_start": history.dates[0].isoformat(),
            "final_training_end": history.dates[-1].isoformat(),
            "observed_dates": [history.dates[0].isoformat(), history.dates[-1].isoformat()],
            "validation_dates": [day.isoformat() for day in engine.validation_days],
            "congestion": app.state.congestion,
            "events": events.summary(), "holidays": len(engine.context.holidays),
            "features": [{"name": name, "group": GROUPS[name]} for name in engine.features],
            "selected": {target: MODEL_NAMES[method] for target, method in engine.selected.items()},
            "recommended": {target: MODEL_NAMES[method] for target, method in engine.recommended.items()},
            "recommended_by_horizon": {str(h): {t: MODEL_NAMES[m] for t, m in methods.items()}
                                       for h, methods in engine.recommended_by_horizon.items()},
            "public_events": len(engine.context.public_schedule), "exit_offset_minutes": app.state.exit_offset,
            "quality": app.state.quality}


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
    result = dict(cached_live(datetime.now(SEOUL).replace(second=0, microsecond=0)))
    engine = app.state.engine
    if result.get("available"):
        now = kst(datetime.now(SEOUL)).floor("15min")
        frame = engine.forecast(now.date(), 1, issued_at(now.date()))
        main = [gate for gate in MAIN_GATES if gate in engine.gates]
        predicted = int(frame[(frame.index == now) & frame["gate"].isin(main)]["remaining"].sum())
        result.update({"predicted_now": predicted, "difference": result["total"] - predicted,
                       "capacity": sum(engine.capacity[gate] for gate in main),
                       "percent": round(result["total"] / max(1, sum(engine.capacity[gate] for gate in main)) * 100, 1)})
    return result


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
    capacity = capacity_of(engine, gate)
    timeline = rows.resample(f"{interval}min").agg({"entries": "sum", "exits": "sum", "remaining": "last"})
    timeline = [{"time": stamp.isoformat(), **{target: int(row[target]) for target in TARGETS},
                 "percent": round(row["remaining"] / capacity * 100, 1) if capacity else None}
                for stamp, row in timeline.iterrows()]
    selected = engine.gates if gate == "all" else [gate]
    by_gate = [{"gate": name, **summarize(choose_rows(full, name), engine.capacity.get(name))} for name in selected]
    main = [name for name in MAIN_GATES if name in engine.gates]
    hourly = {}
    for name in main:
        series = choose_rows(full, name)["remaining"].resample("60min").max()
        hourly[name] = (series / engine.capacity[name] * 100).round(0)
    occupancy = [{"time": stamp.isoformat(), **{name: int(hourly[name][stamp]) for name in main}}
                 for stamp in hourly[main[0]].index] if main else []
    events = engine.context.events.day_events(day, day + timedelta(days=days - 1))
    reference = engine.reference_info(day, issued)
    return {"date": day.isoformat(), "days": days, "gate": gate, "interval": int(interval),
            "issued_at": issued.isoformat(), "retrospective": day < today(), "summary": summarize(rows, capacity),
            "rows": timeline, "by_gate": by_gate, "occupancy": occupancy, "events": events, "method": method,
            "holiday": engine.context.holidays.get(day.isoformat()), "reference": reference,
            "observed": day <= engine.history.dates[-1] and day >= engine.history.dates[0]}


@app.get("/api/explain")
def explain(day: date, gate: str, slot: int = Query(72, ge=0, le=95),
            target: Literal["entries", "exits", "remaining"] = "remaining"):
    engine = app.state.engine
    check_gate(engine, gate)
    if gate == "all":
        raise HTTPException(400, "설명에 사용할 게이트를 선택하세요.")
    return engine.explain(day, gate, slot, target, issued_at(day))


@app.get("/api/importance")
def importance(target: Literal["entries", "exits", "remaining"] = "remaining"):
    engine = app.state.engine
    return {"target": target, "model": MODEL_NAMES[engine.selected[target]], "factors": engine.global_importance(target)}


@app.get("/api/evaluation")
def evaluation():
    engine = app.state.engine
    return {"days": [day.isoformat() for day in engine.validation_days],
            "training_days": engine.evaluation_train_days, "refit_days": engine.final_train_days,
            "train_range": [engine.train_days[0].isoformat(), engine.train_days[-1].isoformat()],
            "models": [{"key": key, "name": name} for key, name in MODEL_NAMES.items() if key != "sarimax"],
            "scores": engine.validation, "horizons": {str(h): engine.validation_by_horizon[h] for h in HORIZONS},
            "total_hourly": engine.total_hourly, "selected": engine.selected, "recommended": engine.recommended,
            "recommended_by_horizon": {str(h): methods for h, methods in engine.recommended_by_horizon.items()},
            "sarimax": engine.sarimax, "cumulative": engine.cumulative, "congestion": engine.congestion_accuracy,
            "capacity": engine.capacity, "thresholds": {"busy": BUSY}}


@app.get("/api/backtest")
def backtest(day: date, gate: str = "all", target: Literal["entries", "exits", "remaining"] = "entries",
             horizon: Literal["1", "7"] = "1"):
    engine = app.state.engine
    check_gate(engine, gate)
    if day not in engine.validation_days:
        raise HTTPException(400, "학습에서 제외해 평가한 날짜만 비교할 수 있습니다.")
    method = engine.recommended_by_horizon[int(horizon)][target]
    ai = engine.selected[target]
    rows = engine.holdout if horizon == "1" else engine.holdout_7
    rows = rows[pd.DatetimeIndex(rows["time"]).date == day]
    if gate != "all":
        rows = rows[rows["gate"] == gate]
    series = rows.groupby("time").sum(numeric_only=True)
    return {"day": day.isoformat(), "gate": gate, "target": target, "horizon": int(horizon),
            "recommended": MODEL_NAMES[method], "ai": MODEL_NAMES[ai],
            "rows": [{"time": stamp.isoformat(), "actual": int(row[target]),
                      "recommended": int(row[f"{method}_{target}"]), "ai": int(row[f"{ai}_{target}"])}
                     for stamp, row in series.iterrows()]}


def daily_table(engine):
    frame = engine.history.frame
    main = [gate for gate in MAIN_GATES if gate in engine.gates]
    total = frame.groupby(level="time")[list(TARGETS)].sum()
    days = pd.Index(total.index.date)
    table = pd.DataFrame({"entries": total["entries"].groupby(days).sum(),
                          "peak_remaining": total["remaining"].groupby(days).max()})
    for gate in main:
        part = frame[frame["gate"] == gate]["remaining"]
        table[f"peak_{gate}"] = part.groupby(part.index.date).max() / engine.capacity[gate] * 100
    table["peak_percent"] = table[[f"peak_{gate}" for gate in main]].max(axis=1) if main else np.nan
    index = pd.date_range(kst(table.index[0]), kst(table.index[-1] + timedelta(days=1)), freq="h", inclusive="left")
    events, _ = engine.context.events.features(index, [])
    by_day = events.groupby(pd.Index(index.date))
    table["audience"] = by_day["event_audience"].max().reindex(table.index).fillna(0)
    table["shows"] = by_day["event_count"].max().reindex(table.index).fillna(0)
    table["day_off"] = [day.weekday() >= 5 or day.isoformat() in engine.context.holidays for day in table.index]
    table["holiday"] = [day.isoformat() in engine.context.holidays for day in table.index]
    table["weekday"] = [day.weekday() for day in table.index]
    table["month"] = [day.month for day in table.index]
    return table


def factor_tables(engine):
    if engine.history.demo:
        return None
    table = daily_table(engine)

    def group(mask_or_key, labels):
        rows = []
        for label, part in table.groupby(mask_or_key, sort=True):
            rows.append({"label": labels(label) if callable(labels) else labels[label], "days": int(len(part)),
                         "entries": round(float(part["entries"].mean())), "peak_remaining": round(float(part["peak_remaining"].mean())),
                         "peak_percent": round(float(part["peak_percent"].mean()), 1),
                         "busy_days": int((part["peak_percent"] >= BUSY).sum())})
        return rows

    kind = np.where(table["holiday"], "공휴일", np.where(table["weekday"] >= 5, "주말", "평일"))
    audience_labels = ["공연 없음", "3천 명 미만", "3천~1만 명", "1만 명 이상"]
    audience = pd.cut(table["audience"], [-1, 0, 3000, 10000, 1e9], labels=False)
    shows = table["shows"].clip(upper=3).astype(int)
    days_label = {0: "공연 없음", 1: "1개", 2: "2개", 3: "3개 이상"}
    return {
        "day_type": group(kind, lambda key: key),
        "event": group(np.where(table["audience"] > 0, "공연 있음", "공연 없음"), lambda key: key),
        "audience": group(audience.astype(int), lambda key: audience_labels[key]),
        "shows": group(shows, days_label),
        "month": group(table["month"], lambda key: f"{key}월"),
        "weekday": group(table["weekday"], lambda key: "월화수목금토일"[key] + "요일"),
        "top_days": [{"date": day.isoformat(), "entries": int(row.entries), "peak_remaining": int(row.peak_remaining),
                      "peak_percent": round(float(row.peak_percent), 1), "audience": int(row.audience), "shows": int(row.shows),
                      "day_off": bool(row.day_off)}
                     for day, row in table.sort_values("peak_percent", ascending=False).head(10).iterrows()],
        "weather": "연계 데이터의 기상 항목은 API에 없고 일괄 CSV에도 2025년 11~12월 476시간만 있어 날씨 영향은 학습하지 않았습니다.",
    }


def exit_offset(engine):
    """2025년 대형 공연(관람객 3천 명 이상) 회차에서 시작 시각부터 출차가 가장 많은 15분까지의 중앙값."""
    if engine.history.demo:
        return 180
    first, last = engine.history.dates[0], engine.history.dates[-1]
    sessions = engine.context.events.calendar_sessions(first, last)
    if sessions.empty:
        return 180
    total = engine.history.frame.groupby(level="time")["exits"].sum()
    offsets = []
    for item in sessions[sessions["audience"] >= 3000].itertuples(index=False):
        window = total[(total.index >= item.start + pd.Timedelta(hours=1)) & (total.index < item.start + pd.Timedelta(hours=5))]
        if len(window) >= 8:
            offsets.append((window.idxmax() - item.start).total_seconds() / 60)
    return int(np.median(offsets)) if offsets else 180


@app.get("/api/factors")
def factors():
    if app.state.factors is None:
        raise HTTPException(409, "시연용 데이터에서는 요인 비교를 제공하지 않습니다.")
    return app.state.factors


@app.get("/api/evidence")
def public_evidence():
    return app.state.evidence


@app.get("/api/history")
def history(start: date, days: int = Query(7, ge=1, le=366), gate: str = "all",
            mode: Literal["actual", "forecast"] = "actual", period: Literal["daily", "monthly"] = "daily",
            download: bool = False):
    engine = app.state.engine
    check_gate(engine, gate)
    if mode == "actual" and engine.history.demo:
        raise HTTPException(409, "시연용 데이터에서는 실측 보고서를 제공하지 않습니다.")
    if mode == "forecast" and days > 31:
        raise HTTPException(400, "예측 보고서는 31일까지 조회할 수 있습니다.")
    if mode == "actual":
        values = engine.history.frame
        values = values[(values.index >= kst(start)) & (values.index < kst(start + timedelta(days=days)))]
    else:
        values = engine.forecast(start, days, issued_at(start))
    capacity = capacity_of(engine, gate)
    values = choose_rows(values, gate)
    days_available = {day.date(): summarize(group, capacity) for day, group in values.groupby(values.index.normalize())}
    rows = [{"date": day.isoformat(), **days_available.get(day, {})}
            for day in (start + timedelta(days=i) for i in range(days))]
    for row in rows:
        row.pop("busy_windows", None)
    if period == "monthly":
        months = {}
        for row in rows:
            if "entry_total" not in row:
                continue
            item = months.setdefault(row["date"][:7], {"date": row["date"][:7], "days": 0, "entry_total": 0, "exit_total": 0,
                                                       "peak_remaining": 0, "peak_time": None, "busy_days": 0})
            item["days"] += 1
            item["entry_total"] += row["entry_total"]
            item["exit_total"] += row["exit_total"]
            item["busy_days"] += int((row.get("peak_percent") or 0) >= BUSY)
            if row["peak_remaining"] > item["peak_remaining"]:
                item["peak_remaining"], item["peak_time"] = row["peak_remaining"], row["peak_time"]
        rows = list(months.values())
    if download:
        buffer = io.StringIO()
        fields = (("date", "days", "entry_total", "exit_total", "peak_remaining", "peak_time", "busy_days") if period == "monthly"
                  else ("date", "entry_total", "exit_total", "peak_remaining", "peak_percent", "peak_time", "peak_entry_time",
                        "peak_exit_time", "full_at"))
        writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        return Response("﻿" + buffer.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="parking-{mode}-{period}-{start}.csv"'})
    return {"gate": gate, "mode": mode, "period": period, "rows": rows, "available_days": len(days_available)}


@app.get("/api/outlook")
def outlook(start: date | None = None, days: int = Query(14, ge=1, le=31)):
    """향후 행사 대비 운영 계획: 날짜별 예상 피크, 공연, 혼잡 예상 게이트."""
    engine = app.state.engine
    start = start or today()
    frame = engine.forecast(start, days, issued_at(start))
    main = [gate for gate in MAIN_GATES if gate in engine.gates]
    result = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        part = frame[pd.Index(frame.index.date) == day]
        gates = []
        for gate in main:
            summary = summarize(choose_rows(part, gate), engine.capacity[gate])
            gates.append({"gate": gate, "peak_percent": summary["peak_percent"], "peak_time": summary["peak_time"],
                          "busy": bool(summary["busy_windows"]), "full_at": summary["full_at"]})
        events = engine.context.events.day_events(day, day)
        worst = max(gates, key=lambda item: item["peak_percent"]) if gates else None
        result.append({"date": day.isoformat(), "holiday": engine.context.holidays.get(day.isoformat()),
                       "entries": int(part["entries"].sum()), "events": events, "gates": gates, "worst": worst,
                       "level": "만차" if worst and worst["full_at"] else "혼잡" if worst and worst["busy"] else "보통"})
    return {"start": start.isoformat(), "days": result}


def plan_frame(engine, day, slot, slots, names):
    start = kst(day) + pd.Timedelta(minutes=15 * slot)
    end = start + pd.Timedelta(minutes=15 * slots)
    previous_slot = start - pd.Timedelta(minutes=15)
    first = previous_slot.date()
    last = (end - pd.Timedelta(minutes=15)).date()
    frame = engine.forecast(first, (last - first).days + 1, issued_at(day))
    subset = frame[frame["gate"].isin(names)]
    starting = subset[subset.index == previous_slot].set_index("gate")["remaining"].astype(int).to_dict()
    for name in names:
        starting.setdefault(name, 0)
    return subset[(subset.index >= start) & (subset.index < end)], starting, start, end


@app.post("/api/simulate")
def simulation(plan: Plan, day: date, slot: int = Query(64, ge=0, le=95),
               slots: int = Query(12, ge=1, le=48)):
    engine = app.state.engine
    names = [item.name for item in plan.gates]
    for name in names:
        check_gate(engine, name)
    window, starting, start, end = plan_frame(engine, day, slot, slots, names)
    result = simulate(window, starting, plan)
    result["start"] = start.isoformat()
    result["end"] = end.isoformat()
    return result


@app.get("/api/recommendation")
def recommendation(day: date | None = None, staff: int = Query(12, ge=3, le=100)):
    """가장 붐비는 4시간을 기본 가정으로 최적화한 추천 운영안."""
    engine = app.state.engine
    day = day or today()
    names = [gate for gate in MAIN_GATES if gate in engine.gates]
    if not names:
        raise HTTPException(409, "주요 출입구 이력이 없습니다.")
    frame = engine.forecast(day, 1, issued_at(day))
    total = frame[frame["gate"].isin(names)].groupby(level="time")[["entries", "exits"]].sum().sum(axis=1)
    load = total.rolling(16, min_periods=1).sum().shift(-15).fillna(0)
    slot = int(np.argmax(load.to_numpy()[:96 - 15]))
    window, starting, start, end = plan_frame(engine, day, slot, 16, names)
    result = recommend(window, starting, names, engine.capacity, engine.history.counts.get("lanes", {}), staff)
    return {"start": start.isoformat(), "end": end.isoformat(), "shifts": result["shifts"], "crews": result["crews"], "moves": result["moves"],
            "comparison": result["comparison"], "gates": result["gates"]}


@app.get("/api/departure")
def departure(day: date, slot: int | None = Query(None, ge=0, le=95), gate: str = "all"):
    engine = app.state.engine
    check_gate(engine, gate)
    events = engine.context.events.day_events(day, day)
    big = [item for item in events if item["audience"] >= 1000]
    if slot is None:
        if big:
            moment = pd.Timestamp(big[-1]["start"]) + pd.Timedelta(minutes=app.state.exit_offset - 30)
            slot = min(95, max(0, int((moment - kst(day)).total_seconds() // 900)))
        else:
            slot = 84
    start = kst(day) + pd.Timedelta(minutes=15 * slot)
    end = start + pd.Timedelta(hours=4)
    frame = choose_rows(engine.forecast(day, 2, issued_at(day)), gate)
    window = frame[(frame.index >= start) & (frame.index < end)]
    first = int(window.iloc[0]["remaining"])
    within_threshold = window["remaining"] <= first * .1
    sustained = within_threshold & within_threshold.shift(-1, fill_value=False)
    released = window[sustained].index
    lanes = engine.history.counts.get("lanes", {}).get("exit", {})
    names = engine.gates if gate == "all" else [gate]
    capacity = sum(sum(lane["p99"] for lane in lanes.get(name, []) if not lane["lane"].startswith("정산")) for name in names)
    peak_exits = int(window["exits"].max()) if len(window) else 0
    clear_at = released[0] if first and len(released) else None
    next_entries = int(window["entries"].sum())
    advice = []
    if clear_at is not None:
        advice.append(f"출차 관리 인력은 {clear_at.strftime('%H:%M')}까지 유지 (잔류 10% 이하 도달)")
    if capacity and peak_exits > capacity * 0.9:
        advice.append(f"15분 최대 출차 {peak_exits}대가 관측 처리량 {capacity}대의 90%를 넘어 추가 출차로 운영 검토")
    elif capacity:
        advice.append(f"15분 최대 출차 {peak_exits}대 · 관측 처리량 {capacity}대 이내")
    if next_entries > first * 0.3 and first:
        advice.append(f"같은 시간대 신규 입차 {next_entries}대 예상 · 입차 동선과 출차 동선 분리 필요")
    if big:
        advice.append(f"출차 유도 안내는 공연 시작 {app.state.exit_offset - 30}분 후({(pd.Timestamp(big[-1]['start']) + pd.Timedelta(minutes=app.state.exit_offset - 30)).strftime('%H:%M')}) 전후 시작")
    return {"start": start.isoformat(), "slot": slot, "initial": first,
            "below_ten_percent_at": clear_at.isoformat() if clear_at is not None else None,
            "clear_minutes": int((clear_at - start).total_seconds() / 60) if clear_at is not None else None,
            "peak_exits": peak_exits, "exit_capacity": capacity or None, "new_entries": next_entries,
            "events": big, "advice": advice,
            "rows": [{"time": stamp.isoformat(), "remaining": int(row["remaining"]), "exits": int(row["exits"]),
                      "entries": int(row["entries"])} for stamp, row in window.iterrows()]}


if (DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def frontend():
    entry = DIST / "index.html"
    if not entry.is_file():
        return JSONResponse({"detail": "web 폴더에서 npm run build를 실행하세요.", "api": "/docs"})
    return FileResponse(entry)
