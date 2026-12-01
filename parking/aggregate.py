"""Forecast the same three-gate total reported by the public parking API."""
import argparse
import io
import json
import pickle
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from urllib.error import HTTPError

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .calendar import day_off, holidays
from .data import DEFAULT_YEAR, KST, MAIN_GATES, PROCESSED, RAW, default_parking_path, kst, load_history
from .sources import request, setting, write_csv

HORIZONS = (30, 60, 120)
CAPACITY = 2200
STEP = "5min"
SLOTS_PER_DAY = 288
LAGS = (15, 30, 60)
MIN_DENSE_DAYS = 4
MIN_DENSE_SLOTS = 144
MIN_SELECTION_TRAIN = 5  # 이동 검증에서 첫 예측일 전에 확보할 최소 학습일
EARLY_PROFILE = "historical_gate_pattern"
LIVE_PROFILE = "live_pattern"
ARCHIVE = RAW / "live_three_gate_archive.csv"
MODEL = PROCESSED / "three_gate_short_term.pkl"
REPORT = PROCESSED / "three_gate_short_term_evaluation.json"
MODEL_NAMES = {"persistence": "직전 실측 유지", "profile": "시간대 패턴 보정", "ridge": "Ridge 보정", "lgb": "LightGBM 보정"}
SOURCE = "https://raw.githubusercontent.com/wkqhd5095/kspo-parking-logger/parking-data/data/parking"
FEATURE_COLUMNS = ("current", "level_gap", "profile_change", "clock_sin", "clock_cos", "day_off", "target_day_off",
                   "change_15", "change_30", "change_60", "available_15", "available_30", "available_60")


def read_public_day(day, timeout=15):
    try:
        with request(f"{SOURCE}/{day}.csv", timeout=timeout) as response:
            frame = pd.read_csv(io.BytesIO(response.read()))
    except HTTPError as exc:
        if exc.code == 404:
            return []
        raise
    observed = pd.to_datetime(frame["fetched_at_utc"], format="mixed", utc=True, errors="coerce").dt.tz_convert(KST)
    total = pd.to_numeric(frame["parking_sum"], errors="coerce")
    return [(at, int(count)) for at, count in zip(observed, total) if pd.notna(at) and pd.notna(count) and count >= 0]


def archive(start, end, destination=ARCHIVE):
    days = pd.date_range(start, end).date
    with ThreadPoolExecutor(max_workers=5) as pool:
        rows = {at: total for daily in pool.map(read_public_day, days) for at, total in daily}
    if not rows:
        raise ValueError("수신한 실시간 주차 합계가 없습니다.")
    write_csv(destination, ("observed_at", "total"), ({"observed_at": at.isoformat(), "total": count}
              for at, count in sorted(rows.items())))
    return len(rows)


def on_grid(snapshots, index):
    left = pd.DatetimeIndex(index)
    if not snapshots:
        return pd.Series(np.nan, index=left, dtype=float)
    values = pd.Series([count for _, count in snapshots], index=pd.to_datetime([at for at, _ in snapshots], utc=True).tz_convert(KST))
    values = values[~values.index.duplicated(keep="last")].sort_index()
    return values.reindex(left, method="ffill", tolerance=pd.Timedelta(minutes=8)).astype(float)


def profile(series, calendar):
    data = series.dropna()
    slots = data.index.hour * 12 + data.index.minute // 5
    kinds = [day_off(day, calendar) for day in data.index.date]
    return data.groupby([kinds, slots]).median().to_dict(), data.groupby(slots).median().to_dict()


def dense_days(series):
    available = series.dropna()
    counts = available.groupby(available.index.date).size()
    return sorted(counts[counts >= MIN_DENSE_SLOTS].index)


def historical_gate_profile(history, calendar):
    frame = history.frame
    selected = frame[frame["gate"].isin(MAIN_GATES)]["remaining"]
    totals = selected.groupby(level=0).sum().sort_index()
    # Each input row stores occupancy at the end of its labeled 15-minute interval.
    totals.index += pd.Timedelta(minutes=15)
    grid = totals.resample(STEP).asfreq().interpolate(method="time", limit=2, limit_area="inside")
    return profile(grid, calendar)


def profiles_by_day(series, days, calendar, historical=None):
    complete = dense_days(series)
    by_day = {}
    for day in days:
        if historical is not None and sum(prior < day for prior in complete) < MIN_DENSE_DAYS:
            by_day[day] = (historical, EARLY_PROFILE)
        else:
            by_day[day] = (profile(series.loc[series.index.date < day], calendar), LIVE_PROFILE)
    return by_day


def expected(day, slot, profiles, calendar, fallback):
    common, overall = profiles
    return common.get((day_off(day, calendar), slot), overall.get(slot, fallback))


def features(at, current, lags, minutes, profiles, calendar):
    target = at + pd.Timedelta(minutes=minutes)
    slot = at.hour * 12 + at.minute // 5
    future_slot = target.hour * 12 + target.minute // 5
    mean = expected(at.date(), slot, profiles, calendar, current)
    target_mean = expected(target.date(), future_slot, profiles, calendar, current)
    change = target_mean - mean
    phase = 2 * np.pi * slot / SLOTS_PER_DAY
    return np.array([current, current - mean, change, np.sin(phase), np.cos(phase),
                     int(day_off(at.date(), calendar)), int(day_off(target.date(), calendar)),
                     *(current - level if pd.notna(level) else 0 for level in lags),
                     *(int(pd.notna(level)) for level in lags)], dtype=float)


def cases(series, actuals, days, minutes, calendar, profiles=None, by_day=None):
    features_rows, observed_rows = [], []
    allowed = set(days)
    if profiles is None and by_day is None:
        by_day = profiles_by_day(series, days, calendar)
    for at, current in series.items():
        day = at.date()
        target = at + pd.Timedelta(minutes=minutes)
        if day not in allowed or target.date() not in allowed or pd.isna(current):
            continue
        actual = actuals.get(target, np.nan)
        if pd.isna(actual):
            continue
        current_profile = profiles if profiles is not None else by_day[day][0]
        lags = [series.get(at - pd.Timedelta(minutes=lag), np.nan) for lag in LAGS]
        features_rows.append(features(at, current, lags, minutes, current_profile, calendar))
        observed_rows.append(actual)
    return np.asarray(features_rows), np.asarray(observed_rows)


def fit_models(x, target):
    candidates = {"ridge": make_pipeline(StandardScaler(), Ridge(alpha=8)),
                  "lgb": LGBMRegressor(n_estimators=150, num_leaves=9, learning_rate=0.06,
                                     min_child_samples=26, n_jobs=2, random_state=7, verbosity=-1)}
    residual = target - x[:, 0]
    frame = pd.DataFrame(x, columns=FEATURE_COLUMNS)
    for model in candidates.values():
        model.fit(frame, residual)
    return candidates


def predictions(x, candidates):
    baseline = x[:, 0]
    values = {"persistence": baseline, "profile": baseline + x[:, 2]}
    frame = pd.DataFrame(x, columns=FEATURE_COLUMNS)
    for name, model in candidates.items():
        values[name] = baseline + model.predict(frame)
    return {name: np.maximum(0, np.rint(rows)) for name, rows in values.items()}


def score(predicted, actual):
    error = predicted - actual
    total = float(actual.sum())
    return {"samples": len(actual), "mae": round(float(np.abs(error).mean()), 2),
            "rmse": round(float(np.sqrt((error ** 2).mean())), 2), "bias": round(float(error.mean()), 2),
            "wape_accuracy_percent": round(100 * (1 - float(np.abs(error).sum()) / total), 2) if total else None}


def rolling_selection(series, actuals, days, minutes, calendar, by_day):
    """테스트 전 날짜를 하루씩 앞으로 옮기며(그 전날까지로 학습) 예측해 방식을 고른다.

    고정 검증 3일만으로 고르면 그 며칠의 특성에 좌우된다(2026-11 검증에서 고른 방식이 테스트에서 가장 부정확했다)."""
    predicted, observed = {}, []
    for i in range(MIN_SELECTION_TRAIN, len(days)):
        train_x, train_y = cases(series, actuals, days[:i], minutes, calendar, by_day=by_day)
        day_x, day_y = cases(series, actuals, days[i:i + 1], minutes, calendar, by_day=by_day)
        if not len(train_y) or not len(day_y):
            continue
        for name, values in predictions(day_x, fit_models(train_x, train_y)).items():
            predicted.setdefault(name, []).append(values)
        observed.append(day_y)
    if not observed:
        raise ValueError("방식 선택에 쓸 이동 검증 구간이 없습니다.")
    actual = np.concatenate(observed)
    return {name: score(np.concatenate(values), actual) for name, values in predicted.items()}


def train(path=ARCHIVE, output=MODEL, report=REPORT, history=None,
          source="https://github.com/wkqhd5095/kspo-parking-logger"):
    raw = pd.read_csv(path, encoding="utf-8-sig")
    timestamps = pd.to_datetime(raw["observed_at"], format="mixed", utc=True).dt.tz_convert(KST)
    grid = pd.date_range(timestamps.min().ceil(STEP), timestamps.max().floor(STEP), freq=STEP)
    series = on_grid(list(zip(timestamps, raw["total"])), grid)
    observed = pd.Series(raw["total"].to_numpy(), index=timestamps)
    observed = observed[~observed.index.duplicated(keep="last")].sort_index()
    actuals = observed.reindex(grid, method="nearest", tolerance=pd.Timedelta(minutes=2))
    days = dense_days(series)
    if len(days) < 12:
        raise ValueError("시간순 학습·검증·테스트에 5분 관측 구간을 144개 이상 확보한 날짜가 최소 12일 필요합니다.")
    cut = int(len(days) * 0.625)
    end = cut + max(2, int(len(days) * 0.1875))
    training, validation, test = days[:cut], days[cut:end], days[end:]
    dates = {"train": training, "validation": validation, "test": test}
    calendar = holidays()
    historical = historical_gate_profile(history, calendar) if history is not None and history.dates[-1] < days[0] else None
    by_day = profiles_by_day(series, days, calendar, historical)
    test_profile = profile(series.loc[series.index.date < test[0]], calendar)
    serving_profile = profile(series, calendar)
    selection_days = training + validation
    details, final_models = {}, {}
    for h in HORIZONS:
        val_scores = rolling_selection(series, actuals, selection_days, h, calendar, by_day)
        selected = min(val_scores, key=lambda name: val_scores[name]["mae"])
        final_x, final_y = cases(series, actuals, training + validation, h, calendar, by_day=by_day)
        refit = fit_models(final_x, final_y)
        test_x, test_y = cases(series, actuals, test, h, calendar, test_profile)
        test_scores = {name: score(p, test_y) for name, p in predictions(test_x, refit).items()}
        details[str(h)] = {"selected": selected, "validation": val_scores, "test": test_scores}
        all_x, all_y = cases(series, actuals, days, h, calendar, by_day=by_day)
        final_models[h] = fit_models(all_x, all_y)
        details[str(h)]["serving_training_pairs"] = len(all_y)
    results = {"source": source, "raw_observations": len(raw),
               "grid_minutes": 5, "max_observation_age_minutes": 8, "target_tolerance_minutes": 2,
               "serving_fit": {"raw_start": timestamps.min().date().isoformat(), "raw_end": timestamps.max().date().isoformat(),
                               "dense_days": len(days), "historical_profile_days": len(history.dates) if historical is not None else 0},
               "partition": {key: {"count": len(values), "start": str(values[0]), "end": str(values[-1])} for key, values in dates.items()},
               "selection": {"method": "expanding_window", "min_training_days": MIN_SELECTION_TRAIN,
                             "count": len(selection_days) - MIN_SELECTION_TRAIN,
                             "start": str(selection_days[MIN_SELECTION_TRAIN]), "end": str(selection_days[-1])},
               "horizons": details}
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".part")
    with temporary.open("wb") as stream:
        pickle.dump({"profile": serving_profile, "models": final_models, "report": results}, stream)
    temporary.replace(output)
    report.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return results


class AggregateForecast:
    def __init__(self, path=MODEL):
        self.calendar = holidays()
        self.bundle = None
        if path.exists():
            with path.open("rb") as stream:
                self.bundle = pickle.load(stream)

    def forecast(self, snapshots, now):
        if not self.bundle:
            return None
        anchor = kst(now).floor(STEP)
        lag_index = [anchor, *(anchor - pd.Timedelta(minutes=lag) for lag in LAGS)]
        recent = on_grid(snapshots, lag_index)
        current, *past = recent.to_numpy()
        if pd.isna(current):
            # 막 켜진 서버는 첫 실측이 5분 기준 시각 뒤에 들어온다. 기준 시각 뒤 5분 안의 가장 새 실측을 쓴다.
            after = [count for at, count in snapshots if anchor < kst(at) <= min(kst(now), anchor + pd.Timedelta(STEP))]
            if not after:
                return None
            current = float(after[-1])
        rows = []
        for h in HORIZONS:
            x = features(anchor, current, past, h, self.bundle["profile"], self.calendar).reshape(1, -1)
            choice = self.bundle["report"]["horizons"][str(h)]["selected"]
            total = int(predictions(x, self.bundle["models"][h])[choice][0])
            rows.append({"at": (anchor + pd.Timedelta(minutes=h)).isoformat(), "horizon_minutes": h,
                         "total": total, "percent": round(100 * total / CAPACITY, 1), "model": MODEL_NAMES[choice]})
        return {"anchor": anchor.isoformat(), "starting_total": int(current), "capacity": CAPACITY, "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="실시간 3개 출입구 합계 예측 학습")
    parser.add_argument("--from", dest="start", type=date.fromisoformat, default=date(2026, 11, 11))
    parser.add_argument("--to", dest="end", type=date.fromisoformat, default=date(2026, 11, 28))
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args()
    if not args.reuse:
        print(f"공개 로그 {archive(args.start, args.end):,}건 수집", flush=True)
    raw = Path(setting("PARKING_CSV") or default_parking_path())
    year = int(setting("PARKING_YEAR") or DEFAULT_YEAR)
    base_history = load_history(raw, year) if raw.exists() else None
    print(json.dumps(train(history=base_history), ensure_ascii=False, indent=2))
