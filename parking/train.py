import argparse
import json
from datetime import date
from pathlib import Path

from .data import DEFAULT_YEAR, RAW, TARGETS, default_parking_path, history_cache_key, load_history
from .model import HORIZONS, MODEL_NAMES, Context, load_engine


def main():
    parser = argparse.ArgumentParser(description="연도별 주차 예측 모델 평가 및 전체 재학습")
    parser.add_argument("--input", type=Path, default=default_parking_path())
    parser.add_argument("--context", type=Path, default=RAW)
    parser.add_argument("--year", type=int, default=DEFAULT_YEAR)
    parser.add_argument("--require-full-year", action="store_true")
    parser.add_argument("--forecast-date", type=date.fromisoformat)
    args = parser.parse_args()
    try:
        history = load_history(args.input, args.year)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"입출차 데이터를 읽을 수 없습니다. {exc}\n")
    if args.require_full_year and not history.counts["full_year"]:
        current = history.counts["usable_days"]
        total = history.counts["calendar_days"]
        parser.exit(2, f"{args.year}년 전체 학습 보류: {current}/{total}일 확인. 누락된 월별 원본이 필요합니다.\n")
    if args.forecast_date and args.forecast_date <= history.dates[-1]:
        parser.error("--forecast-date는 마지막 학습일 이후여야 합니다.")
    engine = load_engine(history, history_cache_key(args.input, args.year), Context(args.context))
    summary = {
        "coverage": {key: value for key, value in history.counts.items() if key not in ("lanes", "missing_days")},
        "evaluation_train_days": engine.evaluation_train_days,
        "validation": [engine.validation_days[0].isoformat(), engine.validation_days[-1].isoformat()],
        "final_train_days": engine.final_train_days, "capacity": engine.capacity,
        "selected": {target: MODEL_NAMES[method] for target, method in engine.selected.items()},
        "recommended": {target: MODEL_NAMES[method] for target, method in engine.recommended.items()},
        "horizons": {str(h): engine.validation_by_horizon[h] for h in HORIZONS},
        "total_hourly": engine.total_hourly, "sarimax": engine.sarimax, "cumulative": engine.cumulative,
        "congestion": engine.congestion_accuracy, "features": engine.features,
        "plan_validation": {str(h): engine.plan_validation[h] for h in HORIZONS},
    }
    if args.forecast_date:
        rows = engine.forecast(args.forecast_date).groupby(level="time")[list(TARGETS)].sum()
        summary["forecast"] = {"date": args.forecast_date.isoformat(), "entries": int(rows["entries"].sum()),
                               "exits": int(rows["exits"].sum()), "peak_remaining": int(rows["remaining"].max())}
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
