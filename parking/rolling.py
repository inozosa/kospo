"""월별 롤링 검증: 각 달을 그 이전 날짜만으로 학습한 모델로 예측해 기준 방식과 비교한다.

평가 구간 하나만 보면 그 기간의 자료 사정(예: 앞 달 자료가 빠져 기준 방식이 불리한 경우)에 결과가 좌우된다.
python -m parking.rolling
"""
import argparse
import json
from pathlib import Path

import numpy as np

from .data import DEFAULT_YEAR, RAW, TARGETS, default_parking_path, history_cache_key, load_history
from .model import Context, load_engine

FIRST_MONTH = 4  # 1~3월은 첫 학습 자료로만 쓴다.


def blocks(days):
    months = sorted({day.month for day in days if day.month >= FIRST_MONTH})
    if len(months) > 1 and sum(day.month == months[-1] for day in days) < 14:
        months = months[:-1]  # 짧은 마지막 달은 앞 달과 합친다.
    result = []
    for month in months:
        last = month == months[-1]
        test = [day for day in days if day.month == month or (last and day.month > month)]
        result.append((f"{month:02d}" + ("~" if last and test[-1].month > month else ""), test))
    return result


def evaluate(engine, method="lgb", horizon=1):
    days = sorted(engine.days)
    rows = []
    for label, test in blocks(days):
        train = [day for day in days if day < test[0]]
        train_x, train_y = engine._dataset(train, set(train), (1, 7))
        test_x, test_y, _ = engine._dataset(test, engine.day_set, (horizon,), meta=True)
        row = {"month": label, "train_days": len(train), "test_days": len(test)}
        for target in TARGETS:
            fitted = engine._fit(method, train_x, train_y[target], target)
            actual = test_y[target].to_numpy(float)
            model = np.abs(actual - engine._predict(fitted, test_x, target, horizon)).mean()
            baseline = min(np.abs(actual - test_x[f"lag_{kind}_{target}"].to_numpy(float)).mean() for kind in ("day", "week"))
            row[target] = {"model": round(float(model), 2), "baseline": round(float(baseline), 2)}
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    summary = {}
    total = sum(row["test_days"] for row in rows)
    for target in TARGETS:
        model = sum(row[target]["model"] * row["test_days"] for row in rows) / total
        baseline = sum(row[target]["baseline"] * row["test_days"] for row in rows) / total
        summary[target] = {"model": round(model, 2), "baseline": round(baseline, 2),
                           "better_months": sum(row[target]["model"] < row[target]["baseline"] for row in rows),
                           "months": len(rows)}
    return {"method": method, "horizon": horizon, "months": rows, "summary": summary}


def main():
    parser = argparse.ArgumentParser(description="월별 롤링 검증")
    parser.add_argument("--input", default=None)
    parser.add_argument("--horizon", type=int, choices=(1, 7), default=1)
    args = parser.parse_args()
    path = default_parking_path() if args.input is None else Path(args.input)
    history = load_history(path, DEFAULT_YEAR)
    engine = load_engine(history, history_cache_key(path, DEFAULT_YEAR), Context(RAW))
    result = evaluate(engine, horizon=args.horizon)
    print(json.dumps(result["summary"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
