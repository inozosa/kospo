from datetime import timedelta
from functools import lru_cache
import warnings

import numpy as np
import pandas as pd
import xgboost as xgb
from lightgbm import LGBMRegressor

from .data import GATES, KST, RAW, TARGETS, kst, optional_csv

LABELS = {
    "slot": "하루 중 시간", "dow": "요일", "weekend": "주말", "holiday": "공휴일",
    "year_sin": "계절", "year_cos": "계절", "gate_id": "출입구",
    "near_start": "시작 예정 공연", "ongoing": "진행 중인 공연", "near_end": "종료 직후 공연",
    "temperature": "예보 기온", "rain_probability": "강수 확률", "humidity": "예보 습도", "wind": "예보 풍속",
    **{f"prior_{target}": label for target, label in zip(TARGETS, ("교통 이력 · 입차", "교통 이력 · 출차", "교통 이력 · 재차"))},
}
WEATHER = ("temperature", "rain_probability", "humidity", "wind")
OBSERVED_WEATHER = ("temperature", "humidity", "wind")
MODEL_NAMES = {"xgb": "XGBoost", "lgb": "LightGBM", "previous_day": "전일 기준",
               "previous_week": "전주 기준", "sarimax": "SARIMAX"}


def temporal_features(index):
    minutes = index.hour * 60 + index.minute
    return pd.DataFrame({
        "slot": minutes / 15, "dow": index.dayofweek, "weekend": (index.dayofweek >= 5).astype(int),
        "year_sin": np.sin(2 * np.pi * index.dayofyear / 365.25),
        "year_cos": np.cos(2 * np.pi * index.dayofyear / 365.25),
    }, index=index)


class Context:
    def __init__(self, root=RAW):
        holidays = optional_csv("holidays.csv", ["date", "name"], root)
        self.holidays = holidays.set_index("date")["name"].to_dict()
        self.events = optional_csv("events.csv", ["name", "venue", "start_at", "end_at", "known_at"], root)
        for col in ("start_at", "end_at", "known_at"):
            self.events[col] = pd.DatetimeIndex([kst(value) for value in self.events[col]], tz=KST)
        self.events = self.events.sort_values("start_at")
        if (self.events["end_at"] <= self.events["start_at"]).any():
            raise ValueError("events.csv에서 종료 시각은 시작보다 늦어야 합니다.")
        self.weather = optional_csv("weather_forecasts.csv", ["valid_at", "issued_at", *WEATHER], root)
        for col in ("valid_at", "issued_at"):
            self.weather[col] = pd.DatetimeIndex([kst(value) for value in self.weather[col]], tz=KST)
        self.weather = self.weather.sort_values("issued_at")
        observed_file = "weather_observed_2025.csv" if (root / "weather_observed_2025.csv").is_file() else "weather_observed.csv"
        observed = optional_csv(observed_file, ["timestamp", *OBSERVED_WEATHER], root)
        self.observed_weather = observed.set_index(pd.DatetimeIndex([kst(value) for value in observed["timestamp"]], tz=KST))
        self.observed_weather = self.observed_weather[~self.observed_weather.index.duplicated(keep="last")]
        self.observed = not self.observed_weather.empty
        self.public_schedule = optional_csv(
            "events_public.csv", ["name", "venue", "first_day", "last_day", "time_text", "url"], root,
        )

    def public_events(self, first_day, last_day):
        days = self.public_schedule
        if days.empty:
            return []
        shown = days[(days["first_day"] <= last_day.isoformat()) & (days["last_day"] >= first_day.isoformat())]
        return shown.fillna("").sort_values(["first_day", "venue"]).to_dict(orient="records")

    def event_list(self, start, end, as_of):
        events = self.events[(self.events["start_at"] < end) & (self.events["end_at"] > start)
                             & (self.events["known_at"] <= as_of)]
        return [{"name": str(row.name), "venue": str(row.venue),
                 "start": row.start_at.isoformat(), "end": row.end_at.isoformat()}
                for row in events.itertuples(index=False)]

    def features(self, index, as_of, train_with_observed=False):
        base = temporal_features(index)
        base["holiday"] = [int(t.date().isoformat() in self.holidays) for t in index]
        for key in ("near_start", "ongoing", "near_end"):
            base[key] = 0
        for e in self.events[self.events["known_at"] <= as_of].itertuples(index=False):
            base["near_start"] += ((index >= e.start_at - pd.Timedelta(minutes=120)) & (index < e.start_at)).astype(int)
            base["ongoing"] += ((index >= e.start_at) & (index < e.end_at)).astype(int)
            base["near_end"] += ((index >= e.end_at) & (index < e.end_at + pd.Timedelta(minutes=120))).astype(int)
        weather = self.weather[self.weather["issued_at"] <= as_of].drop_duplicates("valid_at", keep="last")
        if weather.empty:
            for column in WEATHER:
                base[column] = np.nan
        else:
            hourly = weather.set_index("valid_at").reindex(index.floor("h"))
            for column in WEATHER:
                base[column] = pd.to_numeric(hourly[column], errors="coerce").to_numpy()
        if train_with_observed and self.observed:
            observations = self.observed_weather.reindex(index.floor("h"))
            for column in OBSERVED_WEATHER:
                recorded = pd.to_numeric(observations[column], errors="coerce").to_numpy()
                base[column] = base[column].fillna(pd.Series(recorded, index=index))
        return base


def metrics(actual, estimate):
    actual = np.asarray(actual, dtype=float)
    error = actual - np.asarray(estimate, dtype=float)
    variance = ((actual - actual.mean()) ** 2).sum()
    return {"mae": round(float(np.abs(error).mean()), 2), "rmse": round(float(np.sqrt(np.mean(error ** 2))), 2),
            "r2": round(float(1 - (error ** 2).sum() / variance), 3) if variance else None}


def profile(frame, hours, reference, fallback):
    history = frame[frame["day"] == reference]
    if history.empty:
        history = fallback
    table = history.groupby(["gate", "slot"])[list(TARGETS)].median()
    coordinates = pd.MultiIndex.from_frame(hours[["gate", "slot"]])
    return table.reindex(coordinates).reset_index(drop=True)


class Engine:
    def __init__(self, history, context):
        self.history = history
        self.context = context
        self.gates = [name for name in GATES if name in set(history.frame["gate"])]
        frame = history.frame.copy()
        frame["slot"] = frame.index.hour * 4 + frame.index.minute // 15
        frame["day"] = frame.index.date
        self.history_rows = frame

        days = self.history.dates
        cutoff = max(2, int(len(days) * 0.75))
        self.validation_days = days[cutoff:]
        self.evaluation_train_days = len(days[:cutoff])
        self.final_train_days = len(days)
        full = [self.sample(day, True, training=True) for day in days]
        train = full[:cutoff]
        origin = kst(self.validation_days[0])
        validation = [self.sample(day, True, available=days[:cutoff], as_of=origin) for day in self.validation_days]
        train_x, train_y = (pd.concat(values, ignore_index=True) for values in zip(*[(x, y) for x, y, _ in train]))
        test_x, test_y = (pd.concat(values, ignore_index=True) for values in zip(*[(x, y) for x, y, _ in validation]))
        evaluation_features = [column for column in train_x if train_x[column].nunique() > 1]
        # Constant context values cannot affect a model trained with this history.
        train_x, test_x = train_x[evaluation_features], test_x[evaluation_features]
        full_x, full_y = (pd.concat(values, ignore_index=True) for values in zip(*[(x, y) for x, y, _ in full]))
        self.features = [column for column in full_x if full_x[column].nunique() > 1]
        self.models, self.validation, self.selected, self.recommended = {}, {}, {}, {}
        self.holdout = pd.DataFrame({
            "time": pd.Index([t for x, _, _ in validation for t in x.index]),
            "gate": [GATES[int(value)] for x, _, _ in validation for value in x["gate_id"]],
        })
        self.sarimax = self.benchmark_sarimax(frame, days[:cutoff], self.validation_days)
        for target in TARGETS:
            self.validation[target] = {}
            self.holdout[target] = test_y[target].astype(int)
            for method in ("previous_day", "previous_week"):
                by_date = [item[2][method][target] for item in validation]
                baseline = pd.concat(by_date, ignore_index=True).fillna(0).round().astype(int)
                self.validation[target][method] = metrics(test_y[target], baseline)
                self.holdout[f"{method}_{target}"] = baseline
            candidates = {
                "xgb": xgb.XGBRegressor(n_estimators=140, max_depth=5, learning_rate=0.075, n_jobs=2, random_state=7),
                "lgb": LGBMRegressor(n_estimators=140, num_leaves=24, learning_rate=0.075, n_jobs=2, verbosity=-1, random_state=7),
            }
            for method, model in candidates.items():
                model.fit(train_x, train_y[target])
                prediction = np.maximum(model.predict(test_x), 0).round().astype(int)
                self.validation[target][method] = metrics(test_y[target], prediction)
                self.holdout[f"{method}_{target}"] = prediction
            selected = min(candidates, key=lambda key: self.validation[target][key]["mae"])
            self.selected[target] = selected
            self.recommended[target] = min(self.validation[target], key=lambda key: self.validation[target][key]["mae"])
            self.models[target] = candidates[selected].fit(full_x[self.features], full_y[target])

    def sample(self, day, include_actual=False, available=None, as_of=None, training=False):
        start = kst(day)
        index = pd.date_range(start, periods=96, freq="15min")
        # Leave weather missing on some training dates so forecasts with no issued
        # weather snapshot have a learned missing-value path.
        context = self.context.features(index, as_of or start, training and day.toordinal() % 5 != 0)
        blocks = [context.assign(gate_id=GATES.index(label), gate=label) for label in self.gates]
        features = pd.concat(blocks)
        useful = self.history_rows[self.history_rows["day"] < day]
        if available is not None:
            useful = useful[useful["day"].isin(available)]
        weekday = useful[useful.index.dayofweek == day.weekday()]
        recent_dates = sorted(set(useful["day"]))[-7:]
        recent = useful[useful["day"].isin(recent_dates)]
        daily = profile(useful, features, day - timedelta(days=1), recent)
        weekly = profile(useful, features, day - timedelta(days=7), weekday if not weekday.empty else recent)
        for target in TARGETS:
            today_profile = daily[target].combine_first(weekly[target])
            week_profile = weekly[target].combine_first(daily[target])
            features[f"prior_{target}"] = (0.35 * today_profile + 0.65 * week_profile).to_numpy()
        result = None
        if include_actual:
            keys = pd.MultiIndex.from_arrays([features.index, features["gate"]], names=["time", "gate"])
            actual = self.history_rows.set_index("gate", append=True)
            result = actual.reindex(keys)[list(TARGETS)].reset_index(drop=True)
        return features.drop(columns="gate"), result, {"previous_day": daily, "previous_week": weekly}

    def benchmark_sarimax(self, frame, train_days, test_days):
        # A continuous series is a prerequisite for this benchmark.
        if len(train_days) < 21 or any(b - a != timedelta(days=1) for a, b in zip(train_days + test_days, (train_days + test_days)[1:])):
            return {"status": "insufficient_contiguous_days", "scope": "시간별 전체 출입구 합계"}
        from statsmodels.tsa.statespace.sarimax import SARIMAX

        quarter_hour = frame.groupby(level="time")[list(TARGETS)].sum()
        hourly = quarter_hour.resample("h").agg({"entries": "sum", "exits": "sum", "remaining": "last"})
        beginning, validation_start = kst(train_days[0]), kst(test_days[0])
        end = kst(test_days[-1] + timedelta(days=1))
        train = hourly[(hourly.index >= beginning) & (hourly.index < validation_start)]
        test = hourly[(hourly.index >= validation_start) & (hourly.index < end)]
        cols = ["weekend", "hour_sin", "hour_cos"]
        def exog(index):
            return pd.DataFrame({"weekend": (index.dayofweek >= 5).astype(float),
                                 "hour_sin": np.sin(2 * np.pi * index.hour / 24),
                                 "hour_cos": np.cos(2 * np.pi * index.hour / 24)}, index=index)[cols]
        result = {}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for target in TARGETS:
                scale = max(float(train[target].std()), 1)
                model = SARIMAX(train[target] / scale, exog=exog(train.index), order=(1, 0, 0), trend="c")
                try:
                    fitted = model.fit(disp=False, maxiter=75)
                except np.linalg.LinAlgError:
                    continue
                if fitted.mle_retvals.get("converged") is False:
                    continue
                future = fitted.forecast(len(test), exog=exog(test.index)) * scale
                result[target] = metrics(test[target], np.maximum(future, 0))
        return {"status": "evaluated" if result else "did_not_converge",
                "scope": "시간별 전체 출입구 합계", "metrics": result}

    @lru_cache(maxsize=64)
    def forecast_day(self, day, issued):
        fixed = tuple(d for d in self.history.dates if d < issued.date())
        # Forecast requests over the source's historical period are retrospective visualizations.
        if issued.date() <= self.history.dates[-1]:
            fixed = tuple(self.history.dates)
            profile_day = self.history.dates[-1] + timedelta(days=7 + (day.weekday() - self.history.dates[-1].weekday()) % 7)
            template, _, baselines = self.sample(profile_day, available=fixed, as_of=issued)
            features, _, _ = self.sample(day, available=fixed, as_of=issued)
            for target in TARGETS:
                features[f"prior_{target}"] = template[f"prior_{target}"].to_numpy()
        else:
            features, _, baselines = self.sample(day, available=fixed, as_of=issued)
        x = features[self.features]
        predictions = pd.DataFrame(
            {target: np.maximum(self.models[target].predict(x), 0).round().astype(int) for target in TARGETS},
            index=x.index,
        )
        predictions["gate"] = np.repeat(self.gates, 96)
        predictions.index.name = "time"
        return predictions, x, baselines

    def forecast(self, day, days=1, issued=None, method="recommended"):
        cutoff = issued or kst(day)
        results = []
        for offset in range(days):
            prediction, _, baselines = self.forecast_day(day + timedelta(days=offset), cutoff)
            prediction = prediction.copy()
            for target in TARGETS:
                selection = self.recommended[target] if method == "recommended" else method
                if selection in baselines:
                    prediction[target] = baselines[selection][target].fillna(0).round().astype(int).to_numpy()
            results.append(prediction)
        return pd.concat(results)

    def explain(self, day, gate, slot, target, issued):
        predictions, x, _ = self.forecast_day(day, issued)
        index = self.gates.index(gate) * 96 + slot
        observation = x.iloc[[index]]
        model, method = self.models[target], self.selected[target]
        if method == "xgb":
            contribution = model.get_booster().predict(xgb.DMatrix(observation), pred_contribs=True)[0]
        else:
            contribution = model.booster_.predict(observation, pred_contrib=True)[0]
        combined = {}
        for feature, value in zip(self.features, contribution[:-1]):
            label = LABELS[feature]
            combined[label] = combined.get(label, 0.0) + float(value)
        return {
            "model": MODEL_NAMES[method], "base": round(float(contribution[-1]), 2),
            "raw": round(float(sum(contribution)), 2),
            "prediction": int(predictions.iloc[index][target]),
            "time": predictions.index[index].isoformat(),
            "factors": [{"label": name, "value": round(value, 2)}
                        for name, value in sorted(combined.items(), key=lambda pair: abs(pair[1]), reverse=True)],
        }
