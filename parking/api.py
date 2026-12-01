import asyncio
import csv
import io
import json
import logging
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from subprocess import SubprocessError
from typing import Literal

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .aggregate import AggregateForecast, CAPACITY, read_public_day
from .benchmark import OFFICIAL_URL, capture, official_outlook, paired_scores
from .data import (DEFAULT_YEAR, MAIN_GATES, PROCESSED, RAW, ROOT, TARGETS, congestion_summary, default_parking_path,
                   history_cache_key, kst, load_history)
from .evidence import evidence
from .egress import ExitSettings, compare_exit_guidance
from .model import GROUPS, HORIZONS, MODEL_NAMES, PLAN, Context, classification, load_engine, load_engine_file
from .nowcast import short_term
from .operations import Plan, lane_defaults, recommend, simulate
from .sources import SEOUL, live_count, setting
from .staff_data import MAX_UPLOAD, DailyStaff, StaffData, StaffEvent, with_staff_events
from .storage import ParkingStore
from .weather import LATEST, WeatherBook, collect

DIST = ROOT / "web" / "dist"
BUSY, FULL = 85, 100
# '혼잡 가능': 상위 80% 예측이 수용 대수의 이 비율을 넘는 시간대. 2025년 4~12월 월별 롤링 검증에서 85%로 두면
# 남2문 가을(9~12월) 혼잡일 8일 중 1일만 잡혀, 세 출입구 모두 재현율이 오르는 80%로 정했다.
RISK_BUSY = 80
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    raw = Path(setting("PARKING_CSV") or default_parking_path())
    year = int(setting("PARKING_YEAR") or DEFAULT_YEAR)
    data_root = Path(setting("PARKING_CONTEXT_DIR") or RAW)
    cache_dir = PROCESSED
    staff = StaffData(Path(setting("PARKING_STAFF_DATA_DIR") or data_root / "staff_updates"))
    # 배포 서버는 미리 학습한 엔진 파일을 쓴다. 담당자가 입출차 기록을 추가한 뒤에는 원본으로 다시 학습한다.
    engine_file = setting("PARKING_ENGINE_FILE") if not staff.paths else None
    if not engine_file and not raw.exists() and (setting("PARKING_CSV") or not staff.paths):
        raise FileNotFoundError(f"실제 입출차 원본이 필요합니다: {raw}")
    app.state.staff = staff
    app.state.staff_lock = asyncio.Lock()
    app.state.training_task = None
    app.state.history_path = raw
    app.state.history_year = year
    app.state.cache_dir = cache_dir
    context = Context(data_root)
    if engine_file:
        engine = load_engine_file(Path(engine_file), context)
        source = f"engine:{Path(engine_file).name}"
    else:
        history = load_history(raw, year, cache_dir=cache_dir, additions=staff.paths)
        if setting("PARKING_REQUIRE_FULL_YEAR") == "1" and not history.counts.get("full_year"):
            raise ValueError(f"{year}년 전체 날짜가 확인된 입출차 원본이 필요합니다.")
        source = history_cache_key(raw, year, staff.paths)
        engine = load_engine(history, source, context, cache_dir=cache_dir, log=log.info)
    app.state.engine = with_staff_events(engine, staff.state["events"])
    app.state.store = ParkingStore(setting("PARKING_DATABASE_URL"))
    app.state.store.initialize(engine.history, source)
    app.state.aggregate = AggregateForecast()
    quality = (raw if raw.is_dir() else raw.parent) / "quality.json"
    app.state.quality = json.loads(quality.read_text(encoding="utf-8")) if quality.is_file() else None
    market = app.state.quality and app.state.quality.get("source") == "market"
    app.state.gate_totals = engine.history.counts.get("gate_throughput", {}) if market else {}
    app.state.congestion = congestion_summary(data_root)
    app.state.evidence = evidence(data_root, year)
    app.state.factors = factor_tables(engine)
    app.state.exit_offset = exit_offset(engine)
    refresh = asyncio.create_task(refresh_sources(app, data_root))
    pending = staff.state["job"]
    if pending and pending["state"] == "training":
        app.state.training_task = asyncio.create_task(refresh_staff_history(app, pending))
    try:
        yield
    finally:
        refresh.cancel()
        with suppress(asyncio.CancelledError):
            await refresh
        if app.state.training_task:
            app.state.training_task.cancel()
            with suppress(asyncio.CancelledError):
                await app.state.training_task


app = FastAPI(title="올림픽공원 주차운영", lifespan=lifespan)


def current_time():
    return datetime.now(SEOUL)


def today():
    return current_time().date()


def issued_at(day):
    now = kst(current_time())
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


def risk_summary(upper, capacity):
    """상위 80% 예측(배치용)으로 본 혼잡·만차 가능 구간.

    중앙값 예측은 공연 피크를 낮게 잡아 혼잡을 대부분 놓친다(월별 롤링 검증에서 혼잡 출입구·날의 29%만 탐지).
    상위 80% 예측이 수용 대수의 80%를 넘는 시간대로 판정하면 64%를 미리 잡았다(정밀도 66% → 57%)."""
    percent = upper / capacity * 100
    busy, full = spans(percent, RISK_BUSY), spans(percent, FULL)
    return {"risk_peak_percent": round(float(percent.max()), 1), "risk_busy_windows": busy, "risk_full_windows": full,
            "risk_full_at": full[0]["start"] if full else None}


def summarize(frame, capacity=None, upper=None):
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
                       "busy_windows": busy, "full_windows": full, "full_at": full[0]["start"] if full else None})
        if upper is not None:
            result.update(risk_summary(upper["remaining"], capacity))
    return result


@app.get("/api/status")
def status():
    engine = app.state.engine
    history = engine.history
    events = engine.context.events
    lanes = history.counts.get("lanes", {})
    return {"today": today().isoformat(), "gates": engine.gates,
            "main_gates": [gate for gate in MAIN_GATES if gate in engine.gates],
            "history": {key: value for key, value in history.counts.items() if key not in ("lanes", "gate_throughput")},
            "lanes": lanes, "gate_throughput": history.counts.get("gate_throughput", {}),
            "operations_defaults": {gate: lane_defaults(lanes, gate, app.state.gate_totals) for gate in MAIN_GATES},
            "capacity": engine.capacity, "thresholds": {"busy": BUSY, "full": FULL, "risk_busy": RISK_BUSY},
            "training_days": engine.evaluation_train_days,
            "final_training_days": engine.final_train_days,
            "final_training_start": history.dates[0].isoformat(),
            "final_training_end": history.dates[-1].isoformat(),
            "observed_dates": [history.dates[0].isoformat(), history.dates[-1].isoformat()],
            "validation_dates": [day.isoformat() for day in engine.validation_days],
            "congestion": app.state.congestion,
            "events": events.summary(), "holidays": len(engine.context.holidays),
            "weather": engine.context.weather.summary(),
            "database": "PostgreSQL" if app.state.store.dsn else "파일",
            "features": [{"name": name, "group": GROUPS[name]} for name in engine.features],
            "selected": {target: MODEL_NAMES[method] for target, method in engine.selected.items()},
            "recommended": {target: MODEL_NAMES[method] for target, method in engine.recommended.items()},
            "recommended_by_horizon": {str(h): {t: MODEL_NAMES[m] for t, m in methods.items()}
                                       for h, methods in engine.recommended_by_horizon.items()},
            "public_events": len(engine.context.public_schedule), "exit_offset_minutes": app.state.exit_offset,
            "quality": app.state.quality, "data_revision": app.state.staff.state["revision"]}


def prepare_staff_history(app, paths):
    raw, year = app.state.history_path, app.state.history_year
    cache_dir = app.state.cache_dir
    history = load_history(raw, year, cache_dir=cache_dir, additions=paths)
    source = history_cache_key(raw, year, paths)
    engine = load_engine(history, source, app.state.engine.context, cache_dir=cache_dir, log=log.info)
    store = app.state.store
    if store.dsn:
        store = ParkingStore(store.dsn)
        store.initialize(history, source)
    return engine, store, factor_tables(engine), exit_offset(engine)


async def refresh_staff_history(app, job):
    staff = app.state.staff
    try:
        paths = [*staff.paths, staff.folder / job["file"]]
        engine, store, factors, offset = await asyncio.to_thread(prepare_staff_history, app, paths)
        async with app.state.staff_lock:
            updated = with_staff_events(engine, staff.state["events"])
            updated.context.weather = app.state.engine.context.weather
            staff.complete(job)
            app.state.engine = updated
            app.state.store = store
            app.state.gate_totals = engine.history.counts.get("gate_throughput", {})
            app.state.factors = factors
            app.state.exit_offset = offset
    except Exception as exc:
        log.exception("Staff parking history refresh failed")
        message = str(exc) if isinstance(exc, ValueError) else "학습을 완료하지 못했습니다. 기존 예측을 사용 중입니다."
        async with app.state.staff_lock:
            staff.failed(job, message)


@app.get("/api/staff-data")
def staff_data():
    return app.state.staff.view()


@app.get("/api/staff-data/revision")
def staff_revision():
    return {"revision": app.state.staff.state["revision"]}


@app.put("/api/staff-data/staffing/{day}")
async def save_daily_staff(day: date, settings: DailyStaff):
    async with app.state.staff_lock:
        staff = app.state.staff
        staff.set_staff(day, settings.staff)
    return {"day": day.isoformat(), "staff": settings.staff, "revision": staff.state["revision"]}


@app.post("/api/staff-data/events", status_code=201)
async def add_staff_event(event: StaffEvent):
    async with app.state.staff_lock:
        staff = app.state.staff
        try:
            row = staff.add_event(event, current_time())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        app.state.engine = with_staff_events(app.state.engine, staff.state["events"])
    return {"event": row, "revision": staff.state["revision"]}


@app.post("/api/staff-data/history", status_code=202)
async def add_staff_history(request: Request):
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != "text/csv":
        raise HTTPException(415, "입출차 기록을 CSV 파일로 올려 주세요.")
    content = bytearray()
    async for block in request.stream():
        if len(content) + len(block) > MAX_UPLOAD:
            raise HTTPException(413, "한 파일은 32MB까지 올릴 수 있습니다. 날짜별로 나눠 주세요.")
        content.extend(block)
    async with app.state.staff_lock:
        task = app.state.training_task
        if task and not task.done():
            raise HTTPException(409, "자료를 학습 중입니다. 완료 뒤 다음 파일을 올려 주세요.")
        staff = app.state.staff
        engine = app.state.engine
        try:
            job = await asyncio.to_thread(staff.stage_history, bytes(content), engine.day_set, current_time())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        app.state.training_task = asyncio.create_task(refresh_staff_history(app, job))
    return {"job": job}


@lru_cache(maxsize=2)
def cached_live(minute):
    try:
        count = live_count()
    except (OSError, ValueError, KeyError, TypeError, IndexError, SubprocessError) as exc:
        log.info("Live parking unavailable: %s", type(exc).__name__)
        return {"available": False, "total": None}
    return {"available": True, "total": count, "fetched_at": datetime.now(SEOUL).isoformat()}


@lru_cache(maxsize=2)
def cached_public_log(bucket):
    """공개 실시간 로그(5분 간격)의 오늘·어제 기록. 2분 단위로 한 번만 받는다."""
    rows = []
    for day in (bucket.date() - timedelta(days=1), bucket.date()):
        try:
            rows.extend(read_public_day(day, timeout=4))
        except (OSError, ValueError, KeyError) as exc:
            log.info("Public parking log unavailable: %s", type(exc).__name__)
    return tuple(rows)


def recent_snapshots(store, now):
    """서버가 모은 실측에 공개 로그를 더한다. Cloud Run은 요청이 없으면 CPU가 멈춰 직전 15~60분 실측이 비기 쉽다."""
    oldest = now - timedelta(minutes=90)
    bucket = now.replace(minute=now.minute - now.minute % 2, second=0, microsecond=0)
    public = [(at.to_pydatetime(), total) for at, total in cached_public_log(bucket) if oldest <= at <= now]
    return sorted([*public, *store.recent_live(now)], key=lambda row: row[0])


def collect_live(store, minute):
    result = dict(cached_live(minute))
    if result["available"]:
        store.record_live(minute, datetime.fromisoformat(result["fetched_at"]), result["total"])
    return result


async def refresh_sources(app, root):
    attempts = 0
    captured_slot = None
    while True:
        try:
            now = datetime.now(SEOUL)
            await asyncio.to_thread(collect_live, app.state.store, now.replace(second=0, microsecond=0))
            slot = kst(now).floor("5min")
            if slot != captured_slot and app.state.store.dsn and app.state.aggregate.bundle:
                try:
                    official = await asyncio.to_thread(official_outlook)
                except (OSError, ValueError) as exc:
                    log.info("Official parking forecast unavailable: %s", type(exc).__name__)
                    official = {}
                saved_at = datetime.now(SEOUL)
                if await asyncio.to_thread(capture, app.state.aggregate, app.state.store, saved_at, official):
                    captured_slot = kst(saved_at).floor("5min")
            path = root / LATEST
            if attempts % 30 == 0 and (not path.exists() or now.timestamp() - path.stat().st_mtime > 4 * 3600):
                await asyncio.to_thread(collect, "latest", root=root)
                engine = app.state.engine
                engine.context.weather = WeatherBook(root)
                engine._cache.clear()
        except Exception as exc:
            log.info("Public data refresh unavailable: %s", type(exc).__name__)
        attempts += 1
        await asyncio.sleep(60)


@app.get("/api/live")
def live():
    current = current_time()
    result = collect_live(app.state.store, current.replace(second=0, microsecond=0))
    engine = app.state.engine
    snapshots = recent_snapshots(app.state.store, current)
    if result.get("available"):
        now = kst(current).floor("15min")
        frame = engine.forecast(now.date(), 1, issued_at(now.date()))
        main = [gate for gate in MAIN_GATES if gate in engine.gates]
        current_gates = frame[(frame.index == now) & frame["gate"].isin(main)]
        predicted = int(current_gates["remaining"].sum())
        result.update({"predicted_now": predicted, "difference": result["total"] - predicted,
                       "capacity": CAPACITY, "percent": round(result["total"] / CAPACITY * 100, 1),
                       "gate_estimates": [{"gate": row.gate, "remaining": int(row.remaining),
                           "percent": round(100 * row.remaining / engine.capacity[row.gate], 1)}
                           for row in current_gates.itertuples()]})
    if snapshots and set(MAIN_GATES) <= set(engine.gates):
        first = (current - timedelta(hours=1)).date()
        last = (current + timedelta(hours=2)).date()
        baseline = engine.forecast(first, (last - first).days + 1, kst(current).floor("15min"))
        result["nowcast"] = short_term(baseline, snapshots, current)
    result["aggregate_forecast"] = app.state.aggregate.forecast(snapshots, current)
    return result


@app.get("/api/parking-benchmark")
def parking_benchmark(days: int = Query(7, ge=1, le=31)):
    now = current_time()
    store = app.state.store
    rows = store.forecast_comparisons(now - timedelta(days=days), now)
    paired = [row for row in rows if row["official_total"] is not None]
    latest_pairs = {}
    for row in paired:
        latest_pairs.setdefault(row["target_at"], row)
    displayed = sorted(latest_pairs.values(), key=lambda row: row["target_at"], reverse=True)[:20]
    formatted = [{**row, **{key: kst(row[key]).isoformat() if row[key] else None
                           for key in ("captured_at", "target_at", "observed_at")}} for row in displayed]
    bundle = app.state.aggregate.bundle
    return {"collecting": bool(store.dsn and bundle), "source": OFFICIAL_URL,
            "lookback_days": days,
            "captured_targets": len(latest_pairs),
            "observed_targets": sum(row["observed"] is not None for row in latest_pairs.values()),
            "scores": paired_scores(paired), "rows": formatted,
            "offline_evaluation": bundle["report"] if bundle else None}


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
    upper = engine.forecast(day, days, issued, method=PLAN)
    by_gate = [{"gate": name, **summarize(choose_rows(full, name), engine.capacity.get(name), choose_rows(upper, name))}
               for name in selected]
    main = [name for name in MAIN_GATES if name in engine.gates]
    hourly = {}
    for name in main:
        series = choose_rows(full, name)["remaining"].resample("60min").max()
        hourly[name] = (series / engine.capacity[name] * 100).round(0)
    occupancy = [{"time": stamp.isoformat(), **{name: int(hourly[name][stamp]) for name in main}}
                 for stamp in hourly[main[0]].index] if main else []
    events = engine.context.events.day_events(day, day + timedelta(days=days - 1), issued)
    weather_index = pd.date_range(kst(day), periods=days * 24, freq="h")
    weather = engine.context.weather.features(weather_index, issued).dropna(how="all")
    weather_rows = [{"time": at.isoformat(), **{name: round(float(value), 1) if pd.notna(value) else None
                     for name, value in values.items()}} for at, values in weather.iterrows()]
    reference = engine.reference_info(day, issued)
    return {"date": day.isoformat(), "days": days, "gate": gate, "interval": int(interval),
            "issued_at": issued.isoformat(), "retrospective": day < today(), "summary": summarize(rows, capacity),
            "rows": timeline, "by_gate": by_gate, "occupancy": occupancy, "events": events, "weather": weather_rows, "method": method,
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


def busy_detection(engine):
    """평가 기간(1일 전 발행)의 혼잡(85%) 판정: 일반 예측과 상위 80% 예측(배치용).
    15분 구간 단위와, 운영 계획에서 쓰는 출입구·날짜 단위를 함께 본다."""
    rows = engine.holdout
    methods = {"general": engine.selected["remaining"], "upper": PLAN}
    result = {}
    for gate in (name for name in MAIN_GATES if name in engine.gates):
        part = rows[rows["gate"] == gate]
        # 평가 당시 기준(학습 기간으로 정한 수용 대수의 85%). 최종 재학습의 수용 대수는 평가 기간 피크까지 포함한다.
        limit = engine.congestion_accuracy[gate]["threshold"]
        actual = part["remaining"].to_numpy() >= limit
        days = pd.Index(pd.DatetimeIndex(part["time"]).date)
        actual_days = pd.Series(actual).groupby(days).any().to_numpy()
        result[gate] = {}
        for key, method in methods.items():
            if f"{method}_remaining" not in part:
                continue
            threshold = limit if key == "general" else limit / BUSY * RISK_BUSY
            predicted = part[f"{method}_remaining"].to_numpy() >= threshold
            predicted_days = pd.Series(predicted).groupby(days).any().to_numpy()
            result[gate][key] = {"slots": classification(actual, predicted), "days": classification(actual_days, predicted_days)}
    return result


@app.get("/api/evaluation")
def evaluation():
    engine = app.state.engine
    return {"days": [day.isoformat() for day in engine.validation_days],
            "training_days": engine.evaluation_train_days, "refit_days": engine.final_train_days,
            "train_range": [engine.train_days[0].isoformat(), engine.train_days[-1].isoformat()],
            "models": [{"key": key, "name": name} for key, name in MODEL_NAMES.items() if key not in ("sarimax", PLAN)],
            "scores": engine.validation, "horizons": {str(h): engine.validation_by_horizon[h] for h in HORIZONS},
            "total_hourly": engine.total_hourly, "selected": engine.selected, "recommended": engine.recommended,
            "recommended_by_horizon": {str(h): methods for h, methods in engine.recommended_by_horizon.items()},
            "sarimax": engine.sarimax, "cumulative": engine.cumulative, "congestion": engine.congestion_accuracy,
            "capacity": engine.capacity, "thresholds": {"busy": BUSY, "risk_busy": RISK_BUSY}, "busy_detection": busy_detection(engine),
            "plan_validation": {str(h): scores for h, scores in getattr(engine, "plan_validation", {}).items()}}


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
    table["peak_gate"] = table[[f"peak_{gate}" for gate in main]].idxmax(axis=1).str.removeprefix("peak_") if main else None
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
    has_show = table["shows"] > 0
    audience_labels = ["공연 없음", "3천 명 미만", "3천~1만 명", "1만 명 이상", "관람객 자료 없음"]
    audience = pd.cut(table["audience"], [-1, 0, 3000, 10000, 1e9], labels=False)
    audience = audience.mask(has_show & (table["audience"] == 0), 4)
    shows = table["shows"].clip(upper=3).astype(int)
    days_label = {0: "공연 없음", 1: "1개", 2: "2개", 3: "3개 이상"}
    weather = engine.context.weather.observed.copy()
    weather.index = pd.to_datetime(weather["timestamp"], format="mixed", errors="coerce").dt.date
    rain = pd.to_numeric(weather["rain_mm"], errors="coerce").fillna(0).groupby(level=0).sum().reindex(table.index)
    temperature = pd.to_numeric(weather["temperature"], errors="coerce").groupby(level=0).mean().reindex(table.index)
    rain_group = rain.map(lambda value: ("강수일" if value > 0 else "무강수일") if pd.notna(value) else None)
    temperature_group = pd.cut(temperature, [-np.inf, 5, 15, 25, np.inf], labels=False)
    return {
        "day_type": group(kind, lambda key: key),
        "event": group(np.where(has_show, "공연 있음", "공연 없음"), lambda key: key),
        "audience": group(audience.astype(int), lambda key: audience_labels[key]),
        "shows": group(shows, days_label),
        "month": group(table["month"], lambda key: f"{key}월"),
        "weekday": group(table["weekday"], lambda key: "월화수목금토일"[key] + "요일"),
        "top_days": [{"date": day.isoformat(), "gate": row.peak_gate, "entries": int(row.entries), "peak_remaining": int(row.peak_remaining),
                      "peak_percent": round(float(row.peak_percent), 1),
                      "audience": None if row.shows and not row.audience else int(row.audience), "shows": int(row.shows),
                      "day_off": bool(row.day_off)}
                     for day, row in table.sort_values("peak_percent", ascending=False).head(10).iterrows()],
        "weather": {"rain": group(rain_group, str), "temperature": group(temperature_group, {0: "5°C 이하",
                    1: "5~15°C", 2: "15~25°C", 3: "25°C 초과"})},
    }


def exit_offset(engine):
    """2025년 대형 공연(관람객 3천 명 이상) 회차에서 시작 시각부터 출차가 가장 많은 15분까지의 중앙값."""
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
        raise HTTPException(409, "요인 비교에 쓸 입출차 기록이 없습니다.")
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
    if mode == "forecast" and days > 31:
        raise HTTPException(400, "예측 보고서는 31일까지 조회할 수 있습니다.")
    if mode == "actual":
        start_at, end_at = kst(start), kst(start + timedelta(days=days))
        if app.state.store.dsn:
            values = app.state.store.observations(start_at, end_at)
        else:
            values = engine.history.frame
            values = values[(values.index >= start_at) & (values.index < end_at)]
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
    upper_frame = engine.forecast(start, days, issued_at(start), method=PLAN)
    main = [gate for gate in MAIN_GATES if gate in engine.gates]
    result = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        part = frame[pd.Index(frame.index.date) == day]
        upper_part = upper_frame[pd.Index(upper_frame.index.date) == day]
        gates = []
        for gate in main:
            summary = summarize(choose_rows(part, gate), engine.capacity[gate], choose_rows(upper_part, gate))
            gates.append({"gate": gate, "peak_percent": summary["peak_percent"], "peak_time": summary["peak_time"],
                          "busy": bool(summary["busy_windows"]), "busy_windows": summary["busy_windows"],
                          "full_at": summary["full_at"], "full_windows": summary["full_windows"],
                          "risk_peak_percent": summary["risk_peak_percent"], "risk_busy": bool(summary["risk_busy_windows"]),
                          "risk_busy_windows": summary["risk_busy_windows"], "risk_full_at": summary["risk_full_at"]})
        events = engine.context.events.day_events(day, day, issued_at(start))
        worst = max(gates, key=lambda item: item["peak_percent"]) if gates else None
        if worst and worst["full_at"]:
            level = "만차"
        elif worst and worst["busy"]:
            level = "혼잡"
        else:
            # 중앙값으로는 기준 아래지만 상위 80% 예측이 넘는 날: 공연일 피크 과소 예측을 보완하는 '가능' 등급
            worst = max(gates, key=lambda item: item["risk_peak_percent"]) if gates else None
            level = "만차 가능" if worst and worst["risk_full_at"] else "혼잡 가능" if worst and worst["risk_busy"] else "보통"
            if level == "보통":
                worst = max(gates, key=lambda item: item["peak_percent"]) if gates else None
        result.append({"date": day.isoformat(), "holiday": engine.context.holidays.get(day.isoformat()),
                       "entries": int(part["entries"].sum()), "events": events, "gates": gates, "worst": worst,
                       "level": level})
    return {"start": start.isoformat(), "days": result}


def plan_frame(engine, day, slot, slots, names):
    start = kst(day) + pd.Timedelta(minutes=15 * slot)
    end = start + pd.Timedelta(minutes=15 * slots)
    previous_slot = start - pd.Timedelta(minutes=15)
    first = previous_slot.date()
    last = (end - pd.Timedelta(minutes=15)).date()
    # 운영안 계산은 배치용 상위 분위 예측을 쓴다 (공연일 피크 과소 예측으로 인원이 모자라지 않도록).
    frame = engine.forecast(first, (last - first).days + 1, issued_at(day), method=PLAN)
    subset = frame[frame["gate"].isin(names)]
    starting = subset[subset.index == previous_slot].set_index("gate")["remaining"].astype(int).to_dict()
    for name in names:
        starting.setdefault(name, 0)
    return subset[(subset.index >= start) & (subset.index < end)], starting, start, end


def planned_venue_gate(engine, day, start, end):
    events = engine.context.events.day_events(day, end.date(), issued_at(day))
    nearby = [item for item in events if item["gate"] in MAIN_GATES
              and pd.Timestamp(item["start"]) - pd.Timedelta(hours=1) < end
              and pd.Timestamp(item["end"]) + pd.Timedelta(hours=1) >= start]
    event = max(nearby, key=lambda item: item["audience"] or 0, default=None)
    return event["gate"] if event else None


@app.post("/api/simulate")
def simulation(plan: Plan, day: date, slot: int = Query(64, ge=0, le=95),
               slots: int = Query(12, ge=1, le=48)):
    engine = app.state.engine
    names = [item.name for item in plan.gates]
    for name in names:
        check_gate(engine, name)
    window, starting, start, end = plan_frame(engine, day, slot, slots, names)
    if plan.venue_gate is None:
        plan = plan.model_copy(update={"venue_gate": planned_venue_gate(engine, day, start, end)})
    result = simulate(window, starting, plan)
    result["start"] = start.isoformat()
    result["end"] = end.isoformat()
    result["venue_gate"] = plan.venue_gate
    app.state.store.record_scenario(day, plan.model_dump(mode="json"), result["comparison"])
    return result


@app.get("/api/recommendation")
def recommendation(day: date | None = None, staff: int | None = Query(None, ge=3, le=100)):
    """혼잡과 공연 시간을 반영해 자동으로 운영 구간과 배치안을 정한다."""
    engine = app.state.engine
    day = day or today()
    saved_staff = app.state.staff.state.get("staffing", {}).get(day.isoformat())
    staff_source = "override" if staff is not None else "saved" if saved_staff is not None else "default"
    staff = staff if staff is not None else saved_staff or 12
    names = [gate for gate in MAIN_GATES if gate in engine.gates]
    if not names:
        raise HTTPException(409, "주요 출입구 이력이 없습니다.")
    issued = issued_at(day)
    frame = engine.forecast(day, 1, issued, method=PLAN)
    frame = frame[frame["gate"].isin(names)]
    events = engine.context.events.day_events(day, day, issued)
    earliest = issued if day == today() else kst(day)
    start, end, basis = recommendation_window(frame, engine.capacity, events, earliest)
    slot = int((start - kst(day)) / pd.Timedelta(minutes=15))
    slots = int((end - start) / pd.Timedelta(minutes=15))
    window, starting, start, end = plan_frame(engine, day, slot, slots, names)
    venue_gate = basis["event"]["gate"] if basis["event"] else planned_venue_gate(engine, day, start, end)
    result = recommend(window, starting, names, engine.capacity, engine.history.counts.get("lanes", {}), staff,
                       gate_totals=app.state.gate_totals, venue_gate=venue_gate)
    return {**result, "start": start.isoformat(), "end": end.isoformat(), "venue_gate": venue_gate,
            "basis": basis, "staff": staff, "staff_source": staff_source}


def recommendation_window(frame, capacities, events, earliest):
    """Keep the key crowd period inside the plan, with time to prepare and clear."""
    hour = pd.Timedelta(hours=1)
    active = frame.loc[frame.index >= earliest].copy()
    active["share"] = active["remaining"] / active["gate"].map(capacities)
    peak = active.iloc[int(active["share"].argmax())]
    gate, peak_at = peak["gate"], peak.name
    known_events = [event for event in events if event["start"] and event["end"]
                    and event.get("time_parsed") is not False and pd.Timestamp(event["end"]) + hour > earliest]

    if peak["share"] >= BUSY / 100:
        rows = frame.loc[frame["gate"] == gate, "remaining"]
        crowd = next(window for window in spans(rows / capacities[gate] * 100, BUSY)
                     if pd.Timestamp(window["start"]) <= peak_at
                     and (not window["end"] or peak_at < pd.Timestamp(window["end"])))
        start = pd.Timestamp(crowd["start"])
        end = pd.Timestamp(crowd["end"]) if crowd["end"] else rows.index[-1] + pd.Timedelta(minutes=15)
        nearby = [event for event in known_events if event["gate"] == gate
                  and pd.Timestamp(event["start"]) - 2 * hour <= peak_at <= pd.Timestamp(event["end"]) + 2 * hour]
        event = min(nearby, key=lambda item: abs(pd.Timestamp(item["start"]) - peak_at), default=None)
        if event:
            start = min(start, pd.Timestamp(event["start"]))
            end = max(end, pd.Timestamp(event["end"]))
        basis = {"kind": "congestion", "gate": gate, "peak_at": peak_at.isoformat(),
                 "peak_percent": round(float(peak["share"] * 100), 1), "busy": crowd, "event": event}
    elif known_events:
        event = max(known_events, key=lambda item: item["audience"] or 0)
        start, end = pd.Timestamp(event["start"]), pd.Timestamp(event["end"])
        basis = {"kind": "event", "gate": event["gate"], "event": event}
    else:
        total = active.groupby(level="time")[["entries", "exits"]].sum().sum(axis=1)
        load = total.rolling(16).sum().shift(-15).dropna()
        start = load.idxmax() if len(load) else earliest
        return start, start + 4 * hour, {"kind": "traffic", "gate": None, "event": None}

    start = max(earliest, (start - hour).floor("15min"))
    end = min(start + 12 * hour, max(start + 2 * hour, (end + hour).ceil("15min")))
    return start, end, basis


@app.get("/api/departure")
def departure(day: date, slot: int | None = Query(None, ge=0, le=95), gate: str = "all"):
    engine = app.state.engine
    check_gate(engine, gate)
    events = engine.context.events.day_events(day, day, issued_at(day))
    big = [item for item in events if item["audience"] is not None and item["audience"] >= 1000]
    # 마지막 대형 공연 시작 뒤 출차가 몰리기 직전 시각 (2025년 공연 회차의 출차 최대 시각 중앙값 - 30분)
    guide_at = pd.Timestamp(big[-1]["start"]) + pd.Timedelta(minutes=app.state.exit_offset - 30) if big else None
    if slot is None:
        slot = min(95, max(0, int((guide_at - kst(day)).total_seconds() // 900))) if big else 84
    start = kst(day) + pd.Timedelta(minutes=15 * slot)
    end = start + pd.Timedelta(hours=4)
    frame = choose_rows(engine.forecast(day, 2, issued_at(day), method=PLAN), gate)
    window = frame[(frame.index >= start) & (frame.index < end)]
    first = int(window.iloc[0]["remaining"])
    within_threshold = window["remaining"] <= first * .1
    sustained = within_threshold & within_threshold.shift(-1, fill_value=False)
    released = window[sustained].index
    lanes = engine.history.counts.get("lanes", {}).get("exit", {})
    names = engine.gates if gate == "all" else [gate]
    capacity = sum(sum(lane["p99"] for lane in lanes.get(name, []) if not lane["lane"].startswith("정산")) for name in names)
    if app.state.gate_totals:
        exit_totals = app.state.gate_totals.get("exit", {})
        capacity = sum(exit_totals.get(name, {}).get("peak", 0) for name in names)
    peak_exits = int(window["exits"].max()) if len(window) else 0
    clear_at = released[0] if first and len(released) else None
    next_entries = int(window["entries"].sum())
    advice = []
    if clear_at is not None:
        advice.append(f"출차 관리 인력은 {clear_at.strftime('%H:%M')}까지 유지 (잔류 10% 이하 도달)")
        if clear_at >= kst(day) + pd.Timedelta(hours=22):
            advice.append("야간까지 출차가 이어질 전망입니다. 운영 종료 시각과 출구 개방 시간을 함께 검토하세요.")
    if capacity and peak_exits > capacity * 0.9:
        advice.append(f"15분 최대 출차 {peak_exits}대가 관측 처리량 {capacity}대의 90%를 넘어 추가 출차로 운영 검토")
    elif capacity:
        advice.append(f"15분 최대 출차 {peak_exits}대 · 관측 처리량 {capacity}대 이내")
    if next_entries > first * 0.3 and first:
        advice.append(f"같은 시간대 신규 입차 {next_entries}대 예상 · 입차 동선과 출차 동선 분리 필요")
    if big:
        advice.append(f"출차 유도 안내는 공연 시작 {app.state.exit_offset - 30}분 후({guide_at.strftime('%H:%M')}) 전후 시작")
    return {"start": start.isoformat(), "slot": slot, "initial": first,
            "below_ten_percent_at": clear_at.isoformat() if clear_at is not None else None,
            "clear_minutes": int((clear_at - start).total_seconds() / 60) if clear_at is not None else None,
            "peak_exits": peak_exits, "exit_capacity": capacity or None, "new_entries": next_entries,
            "events": big, "advice": advice,
            "rows": [{"time": stamp.isoformat(), "remaining": int(row["remaining"]), "exits": int(row["exits"]),
                      "entries": int(row["entries"])} for stamp, row in window.iterrows()]}


@app.get("/api/egress")
def egress(day: date | None = None):
    return egress_plan(day or today(), ExitSettings())


@app.post("/api/egress")
def recalculate_egress(settings: ExitSettings, day: date | None = None):
    return egress_plan(day or today(), settings)


def egress_plan(day, settings):
    engine = app.state.engine
    names = [gate for gate in MAIN_GATES if gate in engine.gates]
    if not names:
        raise HTTPException(409, "주요 출구 기록이 없습니다.")
    issued = issued_at(day)
    cutoff = issued if day == today() else kst(day)
    forecast = engine.forecast(day, 2, issued, method=PLAN)
    forecast = forecast[forecast["gate"].isin(names)]
    events = engine.context.events.day_events(day, day, issued)
    hour = pd.Timedelta(hours=1)
    event_ends = [kst(event["end"]) for event in events if event.get("end") and event.get("time_parsed") is not False
                  and (event["audience"] or 0) >= 1000 and kst(event["end"]) + 1.5 * hour > cutoff]
    if event_ends:
        start = max(cutoff, min(event_ends).floor("15min") - pd.Timedelta(minutes=45))
        end = min(start + 12 * hour, max(start + 4 * hour, max(event_ends).ceil("15min") + 1.5 * hour))
        basis = "공연 종료가 겹치는 시간과 이후 출차 전망"
    else:
        eligible = forecast[(forecast.index >= cutoff) & (forecast.index < kst(day + timedelta(days=1)))]
        peak = eligible.groupby(level=0)["exits"].sum().idxmax() if len(eligible) else cutoff
        start = max(cutoff, peak - pd.Timedelta(minutes=30))
        end = start + 4 * hour
        basis = "예상 출차량이 많은 시간대"
    within = forecast[(forecast.index >= start) & (forecast.index < end)]
    lanes = engine.history.counts.get("lanes", {})
    limits = {}
    for gate in names:
        spec = lane_defaults(lanes, gate, app.state.gate_totals)
        per_lane = spec.get("lane_throughput")
        limits[gate] = spec.get("gate_exit_capacity") or (spec["exit_lanes"] * per_lane if per_lane else None)
    return {**compare_exit_guidance(within, limits, settings), "basis": basis}


if (DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def frontend():
    entry = DIST / "index.html"
    if not entry.is_file():
        return JSONResponse({"detail": "web 폴더에서 npm run build를 실행하세요.", "api": "/docs"})
    return FileResponse(entry)
