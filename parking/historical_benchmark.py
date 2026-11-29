"""Replay dated official tables against 2026 live counts and 2025 gate records."""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .aggregate import (EARLY_PROFILE, HORIZONS, LAGS, LIVE_PROFILE, MIN_DENSE_DAYS, MIN_DENSE_SLOTS,
                        STEP, archive, features, historical_gate_profile, on_grid, profiles_by_day, score)
from .benchmark import OFFICIAL_URL, official_outlook
from .calendar import holidays
from .data import DEFAULT_YEAR, MAIN_GATES, PROCESSED, RAW, default_parking_path, history_cache_key, kst, load_history
from .model import Context, load_engine
from .nowcast import short_term
from .sources import SEOUL, setting

START = date(2026, 11, 11)
END = date(2026, 11, 28)
PREFIX = "historical_official_parking"


def load_project_engine():
    raw = Path(setting("PARKING_CSV") or default_parking_path())
    root = Path(setting("PARKING_CONTEXT_DIR") or RAW)
    year = int(setting("PARKING_YEAR") or DEFAULT_YEAR)
    return load_engine(load_history(raw, year), history_cache_key(raw, year), Context(root))


def retrieve(day):
    try:
        outlook = official_outlook(day)
    except OSError:
        outlook = official_outlook(day)
    fetched = datetime.now(SEOUL).isoformat()
    return [(target, percent, capacity, total, fetched)
            for target, (percent, capacity, total) in outlook.items()]


def official_tables(days):
    with ThreadPoolExecutor(max_workers=4) as workers:
        rows = [row for day_rows in workers.map(retrieve, days) for row in day_rows]
    return pd.DataFrame(rows, columns=["target", "official_percent", "official_capacity", "official", "official_retrieved_at"])


def read_live(path):
    data = pd.read_csv(path, encoding="utf-8-sig")
    data["observed_at"] = pd.to_datetime(data["observed_at"], format="mixed", utc=True).dt.tz_convert(SEOUL)
    data = data.sort_values("observed_at").drop_duplicates("observed_at", keep="last")
    index = pd.date_range(kst(START), kst(END + timedelta(days=1)), freq=STEP, inclusive="left")
    readings = data.set_index("observed_at")["total"]
    recent = on_grid(list(readings.items()), index)
    actual = data.set_index("observed_at", drop=False).reindex(index, method="nearest", tolerance=pd.Timedelta(minutes=2))
    return readings, recent, actual


def live_replay(readings, recent, actual, site, engine):
    calendar = holidays()
    if engine.history.dates[-1] >= START:
        raise ValueError("초기 시간대 패턴으로 쓸 입출차 기록은 재현 평가 기간보다 이전이어야 합니다.")
    historical = historical_gate_profile(engine.history, calendar)
    profiles = profiles_by_day(recent, sorted(set(recent.index.date)), calendar, historical)
    forecast_rows = []
    for target, observed in actual.dropna(subset=["total"]).iterrows():
        for minutes in HORIZONS:
            issued = target - pd.Timedelta(minutes=minutes)
            current = recent.get(issued, np.nan)
            if pd.isna(current):
                continue
            pattern, source = profiles[issued.date()]
            lags = [recent.get(issued - pd.Timedelta(minutes=lag), np.nan) for lag in LAGS]
            vector = features(issued, current, lags, minutes, pattern, calendar)
            new = max(0, round(current + vector[2]))
            forecast_rows.append({"target": target, "issued_at": issued, "horizon_minutes": minutes,
                                  "observed_at": observed["observed_at"], "observed": int(observed["total"]),
                                  "persistence": int(current), "new_profile": new, "new_profile_source": source})
    all_replay = pd.DataFrame(forecast_rows)
    matched = all_replay.merge(site, on="target", validate="many_to_one")
    old = [legacy(engine, readings, row.issued_at, row.target) for row in matched.itertuples()]
    legacy_columns = ["legacy_base", "legacy_corrected", "legacy_corrected_after_grid"]
    matched[legacy_columns] = pd.DataFrame(old, index=matched.index, columns=legacy_columns)
    matched["legacy_after_grid_issued_at"] = matched["issued_at"] + pd.Timedelta(minutes=2)
    return all_replay, matched


def legacy(engine, readings, issued, target):
    first = (issued - timedelta(hours=1)).date()
    last = (issued + timedelta(hours=2)).date()
    base = engine.forecast(first, (last - first).days + 1, issued.floor("15min"))
    gates = base[base["gate"].isin(MAIN_GATES)]
    exact = gates.loc[gates.index == target, "remaining"]
    return (int(exact.sum()) if len(exact) else None,
            legacy_at(base, readings, issued, target),
            legacy_at(base, readings, issued + timedelta(minutes=2), target))


def legacy_at(base, readings, issued, target):
    observation_slice = readings.loc[issued - timedelta(minutes=90):issued]
    corrected = short_term(base, list(observation_slice.items()), issued)
    if corrected:
        return next((row["remaining"] for row in corrected["rows"] if row["time"] == target.isoformat()), None)
    return None


def score_set(frame, methods):
    common = frame.dropna(subset=["observed", *methods])
    days = common["target"].dt.date
    counts = {"samples": len(common), "days": int(days.nunique()),
              "dates": sorted({day.isoformat() for day in days})}
    scores = {name: score(common[name].to_numpy(), common["observed"].to_numpy())
              for name in methods} if len(common) else {}
    return {**counts, "scores": scores}


def score_leads(frame, methods):
    return {str(minutes): score_set(frame[frame["horizon_minutes"] == minutes], methods) for minutes in HORIZONS}


def gate_replay(engine, site, validation, test):
    columns = ["remaining", "lgb_remaining", "xgb_remaining", "previous_week_remaining"]
    rows = engine.holdout[engine.holdout["gate"].isin(MAIN_GATES)]
    counts = rows.groupby("time")[columns].sum().rename(columns={"remaining": "observed"})
    # The project labels end-of-quarter occupancy with the interval start.
    counts.index += pd.Timedelta(minutes=15)
    counts.index.name = "target"
    validation_rows = counts[np.isin(counts.index.date, validation)]
    candidate_columns = ["lgb_remaining", "xgb_remaining"]
    choice = min(candidate_columns, key=lambda name: (validation_rows[name] - validation_rows["observed"]).abs().mean())
    test_rows = counts[np.isin(counts.index.date, test)].rename(
        columns={choice: "legacy_d1", "previous_week_remaining": "previous_week"})
    merged = site.merge(test_rows.reset_index(), on="target", validate="one_to_one")
    return merged[["target", "official_retrieved_at", "official_percent", "official_capacity", "official",
                   "observed", "legacy_d1", "previous_week"]], choice


def run(out, reuse):
    out.mkdir(parents=True, exist_ok=True)
    live_path = out / f"{PREFIX}_live_source.csv"
    if not reuse:
        archive(START, END, live_path)
    readings, recent, actual = read_live(live_path)
    engine = load_project_engine()
    validation = engine.validation_days[:42]
    test = [day for day in engine.validation_days[42:] if (day.month, day.day) != (11, 29)]
    days2026 = list(pd.date_range(START, END).date)
    site = official_tables([*test, *days2026])
    site.to_csv(out / f"{PREFIX}_site_source.csv", index=False, encoding="utf-8-sig")
    print(f"Official table retrieval complete: {len(site)} dated targets.", flush=True)

    site2026 = site[site["target"].dt.year == 2026]
    broad, paired = live_replay(readings, recent, actual, site2026, engine)
    paired.to_csv(out / f"{PREFIX}_2026_matched.csv", index=False, encoding="utf-8-sig")
    broad.to_csv(out / f"{PREFIX}_2026_rolling.csv", index=False, encoding="utf-8-sig")
    by_day = {day.isoformat(): score_leads(group, ["official", "new_profile", "persistence"])
              for day, group in paired.groupby(paired["target"].dt.date)}

    old_year, model = gate_replay(engine, site[site["target"].dt.year == 2025], validation, test)
    old_year.to_csv(out / f"{PREFIX}_2025_matched.csv", index=False, encoding="utf-8-sig")
    matched_targets = int(paired["target"].nunique())
    actual_targets = site2026["target"].isin(actual.dropna(subset=["total"]).index).sum()
    report = {
        "official_source": OFFICIAL_URL,
        "official_vintage": "Retrospectively retrieved dated tables. Original publication times are unverified.",
        "live_observation_source": "https://github.com/wkqhd5095/kspo-parking-logger",
        "live_observation_count": len(readings), "live_requested_days": len(days2026),
        "live_range": [START.isoformat(), END.isoformat()],
        "live_official_grid_targets": len(site2026), "live_official_targets_with_actual": int(actual_targets),
        "live_official_targets_with_at_least_one_lead": matched_targets,
        "live_actual_tolerance_minutes": 2, "max_age_input_minutes": 8,
        "rolling_min_dense_days": MIN_DENSE_DAYS, "rolling_dense_day_minimum_intervals": MIN_DENSE_SLOTS,
        "historical_gate_profile_days": len(engine.history.dates),
        "rolling_profile_vs_persistence": score_leads(broad, ["new_profile", "persistence"]),
        "rolling_initial_profile_vs_persistence": score_leads(broad[broad["new_profile_source"] == EARLY_PROFILE],
                                                              ["new_profile", "persistence"]),
        "same_official_new_persistence": score_leads(paired, ["official", "new_profile", "persistence"]),
        "same_official_initial_profile": score_leads(paired[paired["new_profile_source"] == EARLY_PROFILE],
                                                    ["official", "new_profile", "persistence"]),
        "same_official_live_profile": score_leads(paired[paired["new_profile_source"] == LIVE_PROFILE],
                                                 ["official", "new_profile", "persistence"]),
        "same_official_legacy": score_leads(paired, ["official", "legacy_base", "legacy_corrected"]),
        "same_official_all": score_leads(paired, ["official", "new_profile", "persistence", "legacy_base", "legacy_corrected"]),
        "official_legacy_after_grid_minus_two_minute_lead": score_leads(paired, ["official", "legacy_corrected_after_grid"]),
        "official_new_by_day": by_day,
        "gate_2025_test_period": [test[0].isoformat(), test[-1].isoformat()],
        "gate_2025_searched_days": len(test), "gate_2025_validation_days": len(validation),
        "gate_2025_training_days": engine.evaluation_train_days, "gate_2025_selected_model": model,
        "gate_2025_actual_scope": "Three entry-gate cohorts reconstructed from paired tickets; end-of-quarter occupancy.",
        "gate_2025_matched": score_set(old_year, ["official", "legacy_d1", "previous_week"]),
    }
    (out / f"{PREFIX}_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=PROCESSED)
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args()
    result = run(args.output, args.reuse)
    print(json.dumps({key: result[key] for key in ("live_official_targets_with_actual", "rolling_profile_vs_persistence",
                     "same_official_new_persistence", "same_official_legacy", "gate_2025_matched")}, ensure_ascii=False, indent=2))
