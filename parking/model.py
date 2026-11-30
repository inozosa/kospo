"""게이트별 15분 입차·출차·잔류 차량 예측 엔진.

* 평가: 학습 기간 뒤의 날짜를 따로 떼어 두고, 각 날짜를 하루 전(1일 전 발행)과 일주일 전(7일 전 발행)에
  예측했을 때의 오차를 잰다. 예측 시점 이후의 실측은 입력에 들어가지 않는다.
* 비교: 전일 기준, 전주 기준, XGBoost, LightGBM, SARIMAX(시간별 전체 합계).
* 서비스: 평가 후 전체 날짜로 다시 학습한다. 데이터 이후 날짜는 1년 전 같은 요일 패턴을 기준 패턴으로 쓴다.
* 계획용 예측: 인력·차량 배치와 출차 관리는 수요의 상위 분위(PLAN_QUANTILE) 예측으로 계산한다.
  평균적인 값을 맞추는 예측은 공연일 피크를 낮게 잡아 배치 인원이 모자라기 쉽기 때문이다.
"""
import hashlib
import pickle
import warnings
from datetime import timedelta

import numpy as np
import pandas as pd
import xgboost as xgb
from lightgbm import LGBMRegressor

from .calendar import holidays as load_holidays
from .data import GATES, KST, PROCESSED, RAW, TARGETS, kst, optional_csv
from .events import EventBook
from .weather import ARCHIVE, FEATURES as WEATHER_FEATURES, WeatherBook

MODEL_NAMES = {"xgb": "XGBoost", "lgb": "LightGBM", "previous_day": "전일 기준",
               "previous_week": "전주 기준", "sarimax": "SARIMAX", "plan": "LightGBM 상위 분위 (배치용)"}
TARGET_NAMES = {"entries": "입차", "exits": "출차", "remaining": "잔류 차량"}
HORIZONS = (1, 7)
GROUPS = {
    "slot": "하루 중 시간", "dow": "요일", "weekend": "주말·공휴일", "holiday": "주말·공휴일", "day_off": "주말·공휴일",
    "next_off": "다음 날 휴일", "year_sin": "계절", "year_cos": "계절", "gate_id": "출입구",
    "event_audience": "공연 관람객 규모", "event_day_audience": "공연 관람객 규모",
    "event_gate_audience": "인근 공연장 관람객", "event_count": "동시 개최 공연 수",
    "event_in_hours": "공연 시작까지 남은 시간", "event_ended_hours": "공연 종료 후 경과 시간",
    "lead_days": "예측 발행 간격", "carry_remaining": "최근 주차 패턴 (전일)",
    "month": "계절", "day_of_month": "달력 날짜", "capacity": "출입구 수용 대수",
    "last_15m_remaining": "최근 15분 재차량", "last_hour_remaining": "최근 1시간 재차량",
    "last_hour_entries": "최근 1시간 입출차", "last_hour_exits": "최근 1시간 입출차",
    "recent_remaining_change": "최근 재차량 변화",
    **dict(zip(WEATHER_FEATURES, ("기온 예보", "강수 예보", "습도 예보", "풍속 예보"))),
    **{f"lag_day_{target}": "최근 주차 패턴 (전일)" for target in TARGETS},
    **{f"lag_week_{target}": "지난주 같은 요일 패턴" for target in TARGETS},
}
# 계절 좌표(year_sin, year_cos)는 넣지 않는다. 1년치 자료에서는 계절이 아니라 2025년의 날짜별 사건을 외우게 되어
# 월별 롤링 검증에서 처음 보는 달(예: 1~5월로 학습한 뒤 6월)의 잔류 차량을 크게 과대 예측했다.
FEATURES = ["slot", "dow", "weekend", "holiday", "day_off", "next_off", "gate_id",
            "event_audience", "event_day_audience", "event_gate_audience", "event_count",
            "event_in_hours", "event_ended_hours", "lead_days", "carry_remaining",
            "month", "day_of_month", "capacity", "last_15m_remaining", "last_hour_remaining",
            "last_hour_entries", "last_hour_exits", "recent_remaining_change", *WEATHER_FEATURES,
            *[f"lag_day_{target}" for target in TARGETS], *[f"lag_week_{target}" for target in TARGETS]]
ENGINE_VERSION = 15
# 트리 모델의 학습 대상: "none"은 값 자체, 나머지는 기준 패턴 대비 변화량(잔차)을 학습한다.
RESIDUAL = "lag_day"
# True면 1일 전·7일 전 발행 조건별로 모델을 따로 학습한다.
SPLIT_HORIZON = False
# 인력·차량 배치용 예측의 분위. 0.8이면 실제 수요가 예측 이하일 확률이 80%가 되도록 학습한다.
PLAN_QUANTILE = 0.8
PLAN = "plan"


def metrics(actual, estimate):
    actual = np.asarray(actual, dtype=float)
    error = actual - np.asarray(estimate, dtype=float)
    variance = ((actual - actual.mean()) ** 2).sum()
    return {"mae": round(float(np.abs(error).mean()), 2), "rmse": round(float(np.sqrt(np.mean(error ** 2))), 2),
            "r2": round(float(1 - (error ** 2).sum() / variance), 3) if variance else None}


def classification(actual, predicted):
    actual, predicted = np.asarray(actual, bool), np.asarray(predicted, bool)
    hit = int((actual & predicted).sum())
    precision = hit / predicted.sum() if predicted.sum() else None
    recall = hit / actual.sum() if actual.sum() else None
    positives = actual.sum() + predicted.sum()
    f1 = 2 * hit / positives if positives else None
    return {"actual_slots": int(actual.sum()), "predicted_slots": int(predicted.sum()),
            "precision": None if precision is None else round(precision, 3),
            "recall": None if recall is None else round(recall, 3), "f1": None if f1 is None else round(f1, 3),
            "accuracy": round(float((actual == predicted).mean()), 4)}


class Context:
    """학습·예측에 쓰는 달력과 공연 정보 (한국체육산업개발 공개자료)."""

    def __init__(self, root=RAW):
        self.root = root
        self.holidays = load_holidays(root)
        self.events = EventBook(root, self.holidays)
        self.weather = WeatherBook(root)
        self.public_schedule = optional_csv(
            "events_public.csv", ["name", "venue", "first_day", "last_day", "time_text", "url"], root,
        )

    def public_events(self, first_day, last_day):
        days = self.public_schedule
        if days.empty:
            return []
        shown = days[(days["first_day"] <= last_day.isoformat()) & (days["last_day"] >= first_day.isoformat())]
        return shown.fillna("").sort_values(["first_day", "venue"]).to_dict(orient="records")

    def calendar(self, index):
        days = pd.Index(index.date)
        off = np.array([day.weekday() >= 5 or day.isoformat() in self.holidays for day in days])
        next_off = np.array([(day + timedelta(days=1)).weekday() >= 5
                             or (day + timedelta(days=1)).isoformat() in self.holidays for day in days])
        return pd.DataFrame({
            "slot": index.hour * 4 + index.minute // 15, "dow": index.dayofweek,
            "month": index.month, "day_of_month": index.day,
            "weekend": (index.dayofweek >= 5).astype(int),
            "holiday": [int(day.isoformat() in self.holidays) for day in days],
            "day_off": off.astype(int), "next_off": next_off.astype(int),
            "year_sin": np.sin(2 * np.pi * index.dayofyear / 365.25),
            "year_cos": np.cos(2 * np.pi * index.dayofyear / 365.25),
        }, index=index)

    def fingerprint(self):
        parts = [f"{name}:{(self.root / name).stat().st_mtime_ns}" for name in
                 ("linked_2025.csv", "events_public.csv", "holidays.csv", ARCHIVE) if (self.root / name).exists()]
        return "|".join(parts)


class Engine:
    def __init__(self, history, context, log=print, residual=None, split_horizon=None):
        self.history, self.context = history, context
        self.residual = residual or RESIDUAL
        self.split_horizon = SPLIT_HORIZON if split_horizon is None else split_horizon
        frame = history.frame
        self.gates = [name for name in GATES if name in set(frame["gate"])]
        self.days = list(history.dates)
        self.day_set = set(self.days)
        self.cube = self._cube(frame)
        self._cache = {}
        cutoff = max(2, int(len(self.days) * 0.75))
        self.train_days, self.validation_days = self.days[:cutoff], self.days[cutoff:]
        self.evaluation_train_days, self.final_train_days = len(self.train_days), len(self.days)
        self.capacity = self._capacity(frame[pd.Index(frame.index.date).isin(self.train_days)])
        self.features = list(FEATURES)

        log(f"학습 자료 구성: 평가 학습 {len(self.train_days)}일 · 평가 {len(self.validation_days)}일")
        train_x, train_y = self._dataset(self.train_days, set(self.train_days), HORIZONS)
        holdout = {}
        for horizon in HORIZONS:
            holdout[horizon] = self._dataset(self.validation_days, self.day_set, (horizon,), meta=True)
        self.validation, self.selected, self.recommended, self.models = {}, {}, {}, {}
        self.validation_by_horizon, self.recommended_by_horizon, self.selected_by_horizon = {}, {}, {}
        predictions = {horizon: {} for horizon in HORIZONS}
        for target in TARGETS:
            candidates = self._candidates()
            for method in candidates:
                log(f"평가 학습 {TARGET_NAMES[target]} · {MODEL_NAMES[method]}")
                fitted = self._fit(method, train_x, train_y[target], target)
                for horizon in HORIZONS:
                    x, _, _ = holdout[horizon]
                    predictions[horizon][method, target] = self._predict(fitted, x, target, horizon)
            for horizon in HORIZONS:
                x, y, meta = holdout[horizon]
                for method in ("previous_day", "previous_week"):
                    predictions[horizon][method, target] = meta[f"{method}_{target}"].to_numpy()
                scores = {method: metrics(y[target], predictions[horizon][method, target])
                          for method in ("previous_day", "previous_week", "xgb", "lgb")}
                self.validation_by_horizon.setdefault(horizon, {})[target] = scores
            scores = self.validation_by_horizon[1][target]
            self.validation[target] = scores
            self.selected[target] = min(("xgb", "lgb"), key=lambda key: scores[key]["mae"])
            self.recommended[target] = min(scores, key=lambda key: scores[key]["mae"])
            for horizon in HORIZONS:
                ranked = self.validation_by_horizon[horizon][target]
                self.recommended_by_horizon.setdefault(horizon, {})[target] = min(ranked, key=lambda key: ranked[key]["mae"])
                self.selected_by_horizon.setdefault(horizon, {})[target] = min(("xgb", "lgb"), key=lambda key: ranked[key]["mae"])

        # 배치용 상위 분위 예측: 같은 평가 기간에서 실제값이 예측 이하인 비율(포함률)과 오차를 남긴다.
        self.plan_validation = {horizon: {} for horizon in HORIZONS}
        for target in TARGETS:
            log(f"평가 학습 {TARGET_NAMES[target]} · {MODEL_NAMES[PLAN]}")
            fitted = self._fit(PLAN, train_x, train_y[target], target)
            for horizon in HORIZONS:
                x, y, _ = holdout[horizon]
                estimate = self._predict(fitted, x, target, horizon)
                predictions[horizon][PLAN, target] = estimate
                self.plan_validation[horizon][target] = {
                    **metrics(y[target], estimate), "coverage": round(float((y[target].to_numpy() <= estimate).mean()), 3)}

        x, y, meta = holdout[1]
        self.holdout = pd.DataFrame({"time": meta["time"].to_numpy(), "gate": meta["gate"].to_numpy()})
        for target in TARGETS:
            self.holdout[target] = y[target].astype(int).to_numpy()
            for method in ("previous_day", "previous_week", "xgb", "lgb", PLAN):
                self.holdout[f"{method}_{target}"] = np.round(predictions[1][method, target]).astype(int)
        self.holdout_7 = pd.DataFrame({"time": holdout[7][2]["time"].to_numpy(), "gate": holdout[7][2]["gate"].to_numpy()})
        for target in TARGETS:
            self.holdout_7[target] = holdout[7][1][target].astype(int).to_numpy()
            for method in ("previous_day", "previous_week", "xgb", "lgb", PLAN):
                self.holdout_7[f"{method}_{target}"] = np.round(predictions[7][method, target]).astype(int)
        self.total_hourly = self._total_hourly()
        self.congestion_accuracy = self._congestion_accuracy()
        self.cumulative = self._cumulative_check()
        log("SARIMAX 비교 (시간별 전체 합계, 일별 롤링)")
        self.sarimax = self._benchmark_sarimax()
        self.importance = self._importance(holdout[1][0])

        log("전체 날짜로 최종 학습")
        self.capacity = self._capacity(frame)
        full_x, full_y = self._dataset(self.days, self.day_set, HORIZONS)
        self.plan_models = {}
        for target in TARGETS:
            methods = {h: self.selected_by_horizon[h][target] for h in HORIZONS}
            fitted = {method: self._fit(method, full_x, full_y[target], target) for method in set(methods.values())}
            self.models[target] = {h: fitted[method][h] for h, method in methods.items()}
            self.plan_models[target] = self._fit(PLAN, full_x, full_y[target], target)

    def _fit(self, method, x, y, target):
        """발행 조건별(또는 공통) 모델. 반환값은 {발행 간격: 모델}."""
        groups = {h: (x["lead_days"] <= 1) if h == 1 else (x["lead_days"] > 1) for h in HORIZONS}             if self.split_horizon else {h: slice(None) for h in HORIZONS}
        fitted = {}
        for horizon, rows in groups.items():
            if not self.split_horizon and fitted:
                fitted[horizon] = next(iter(fitted.values()))
                continue
            part_x, part_y = x.loc[rows], y.loc[rows]
            model = self._planner() if method == PLAN else self._candidates()[method]
            fitted[horizon] = model.fit(part_x[self.features], part_y - self.anchor(part_x, target))
        return fitted

    def _predict(self, fitted, x, target, horizon):
        model = fitted[1 if horizon <= 1 else 7]
        return np.maximum(model.predict(x[self.features]) + self.anchor(x, target), 0)

    def anchor(self, x, target):
        """잔차 학습의 기준값: 전일·전주 같은 시각 실측의 평균 (residual 설정에 따름)."""
        if self.residual == "none":
            return np.zeros(len(x))
        day, week = x[f"lag_day_{target}"].to_numpy(float), x[f"lag_week_{target}"].to_numpy(float)
        return {"lag_day": day, "lag_week": week}.get(self.residual, (day + week) / 2)

    # ----- 자료 -----
    def _cube(self, frame):
        cube = {}
        gate_position = {gate: i for i, gate in enumerate(self.gates)}
        values = frame[list(TARGETS)].to_numpy(dtype=float)
        days = frame.index.date
        slots = frame.index.hour * 4 + frame.index.minute // 15
        positions = frame["gate"].map(gate_position).to_numpy()
        for day in self.days:
            cube[day] = np.zeros((96, len(self.gates), len(TARGETS)))
        for (day, slot, position), row in zip(zip(days, slots, positions), values):
            if day in cube:
                cube[day][slot, position] = row
        return cube

    def _capacity(self, frame):
        """게이트별 기준 수용 대수: 일별 최대 잔류 차량의 99 백분위 (10대 단위 올림)."""
        result = {}
        for gate in self.gates:
            peaks = frame[frame["gate"] == gate]["remaining"].groupby(frame[frame["gate"] == gate].index.date).max()
            value = float(np.percentile(peaks, 99)) if len(peaks) else 0
            result[gate] = int(max(10, np.ceil(value / 10) * 10))
        return result

    def references(self, day, known):
        """전일·전주 기준 날짜.

        * 전일(D-1)이 있으면 1일 전 발행 구조, 없으면 전일 자리에도 같은 요일 기준을 넣어 7일 전 발행 구조로 맞춘다.
        * 같은 요일은 1~4주 전 → 1년 전 같은 요일 → 가장 최근 같은 요일 순으로 찾는다.
        * stale: 최근 4주 안에 같은 요일 관측이 없음 (데이터 범위 밖 예측)."""
        one = timedelta(days=1)
        previous = day - one if day - one in known else None
        week = next((day - timedelta(days=k) for k in (7, 14, 21, 28) if day - timedelta(days=k) in known), None)
        stale, analog = week is None, False
        if week is None:
            week = next((day - timedelta(days=k) for k in (364, 357, 371, 350, 378, 343, 385)
                         if day - timedelta(days=k) in known), None)
            analog = week is not None
        earlier = [item for item in known if item < day]
        if week is None:
            same = [item for item in earlier if item.weekday() == day.weekday()]
            week = max(same) if same else (max(earlier) if earlier else None)
        if previous is None:
            previous = week
        return previous, week, analog, stale

    def _day_features(self, day, known, issued, horizon=None):
        index = pd.date_range(kst(day), periods=96, freq="15min")
        base = self.context.calendar(index)
        events, near = self.context.events.features(index, self.gates, issued)
        base = pd.concat([base, events, self.context.weather.features(index, issued)], axis=1)
        previous, week, analog, stale = self.references(day, known)
        latest = max((item for item in known if item < day), default=None)
        lead = min(7, (day - latest).days) if latest else 7
        base["lead_days"] = lead if horizon is None else horizon
        lag_day = self.cube[previous] if previous in self.cube else np.zeros((96, len(self.gates), len(TARGETS)))
        lag_week = self.cube[week] if week in self.cube else lag_day
        # 기준일 자정 직전 재차량 (장기 주차 수준). 1일 전 예측에서는 예측 전날 23:45 실측이다.
        carry = lag_day[-1, :, TARGETS.index("remaining")]
        recent = self.cube.get(latest, lag_day)
        blocks = []
        for position, gate in enumerate(self.gates):
            block = base.copy()
            block["gate_id"] = GATES.index(gate)
            block["event_gate_audience"] = near[gate]
            block["carry_remaining"] = carry[position]
            block["capacity"] = self.capacity[gate]
            block["last_15m_remaining"] = recent[-1, position, 2]
            block["last_hour_remaining"] = recent[-4, position, 2]
            block["last_hour_entries"] = recent[-4:, position, 0].mean()
            block["last_hour_exits"] = recent[-4:, position, 1].mean()
            block["recent_remaining_change"] = recent[-1, position, 2] - recent[-4, position, 2]
            for t, target in enumerate(TARGETS):
                block[f"lag_day_{target}"] = lag_day[:, position, t]
                block[f"lag_week_{target}"] = lag_week[:, position, t]
            block["gate"] = gate
            blocks.append(block)
        features = pd.concat(blocks)
        info = {"previous": previous, "week": week, "analog": analog, "stale": stale, "lead": lead}
        return features, info

    def _dataset(self, days, available, horizons, meta=False):
        xs, ys, metas = [], [], []
        for day in days:
            for horizon in horizons:
                known = {item for item in available if item <= day - timedelta(days=horizon)}
                if not known:
                    continue
                issued = kst(day - timedelta(days=horizon - 1)) - pd.Timedelta(seconds=1)
                features, _ = self._day_features(day, known, issued, horizon)
                actual = self.cube[day]
                xs.append(features.drop(columns="gate"))
                ys.append(pd.DataFrame({target: actual[:, :, t].T.reshape(-1) for t, target in enumerate(TARGETS)}))
                if meta:
                    item = pd.DataFrame({"time": features.index, "gate": features["gate"].to_numpy()})
                    for t, target in enumerate(TARGETS):
                        item[f"previous_day_{target}"] = features[f"lag_day_{target}"].to_numpy()
                        item[f"previous_week_{target}"] = features[f"lag_week_{target}"].to_numpy()
                    metas.append(item)
        x = pd.concat(xs, ignore_index=True)
        y = pd.concat(ys, ignore_index=True)
        return (x, y, pd.concat(metas, ignore_index=True)) if meta else (x, y)

    @staticmethod
    def _candidates():
        # 평가 지표(MAE)와 같은 절대오차로 학습한다. 제곱오차보다 월별 롤링 검증 오차가 작았다.
        return {
            "xgb": xgb.XGBRegressor(n_estimators=360, max_depth=7, learning_rate=0.06, subsample=0.85,
                                    colsample_bytree=0.85, tree_method="hist", n_jobs=8, random_state=7,
                                    objective="reg:absoluteerror"),
            "lgb": LGBMRegressor(n_estimators=360, num_leaves=63, learning_rate=0.06, subsample=0.85, subsample_freq=1,
                                 colsample_bytree=0.85, n_jobs=8, verbosity=-1, random_state=7, objective="l1"),
        }

    @staticmethod
    def _planner():
        return LGBMRegressor(n_estimators=360, num_leaves=63, learning_rate=0.06, subsample=0.85, subsample_freq=1,
                             colsample_bytree=0.85, n_jobs=8, verbosity=-1, random_state=7,
                             objective="quantile", alpha=PLAN_QUANTILE)

    # ----- 평가 보조 -----
    def _total_hourly(self):
        rows = self.holdout.copy()
        rows["hour"] = pd.DatetimeIndex(rows["time"]).floor("h")
        result = {}
        for target in TARGETS:
            columns = [target] + [f"{method}_{target}" for method in ("previous_day", "previous_week", "xgb", "lgb")]
            total = rows.groupby("time")[columns].sum()
            total["hour"] = total.index.floor("h")
            how = "last" if target == "remaining" else "sum"
            hourly = total.groupby("hour")[columns].agg(how)
            result[target] = {method: metrics(hourly[target], hourly[f"{method}_{target}"])
                              for method in ("previous_day", "previous_week", "xgb", "lgb")}
        return result

    def _congestion_accuracy(self, busy=0.85):
        result = {}
        rows = self.holdout
        method = self.selected["remaining"]
        for gate in self.gates[:3]:
            part = rows[rows["gate"] == gate]
            limit = self.capacity[gate] * busy
            peaks = part.assign(day=pd.DatetimeIndex(part["time"]).date).groupby("day")
            actual_peak = peaks.apply(lambda g: g.loc[g["remaining"].idxmax(), "time"], include_groups=False)
            predicted_peak = peaks.apply(lambda g: g.loc[g[f"{method}_remaining"].idxmax(), "time"], include_groups=False)
            gap = (pd.DatetimeIndex(predicted_peak) - pd.DatetimeIndex(actual_peak)).total_seconds() / 60
            result[gate] = {**classification(part["remaining"] >= limit, part[f"{method}_remaining"] >= limit),
                            "threshold": round(limit), "peak_time_error_median_minutes": round(float(np.median(np.abs(gap))), 1),
                            "full": classification(part["remaining"] >= self.capacity[gate],
                                                   part[f"{method}_remaining"] >= self.capacity[gate])}
        return result

    def _cumulative_check(self):
        """잔류 차량을 직접 예측한 값과, 입차·출차 예측을 누적해 계산한 값을 전체 합계에서 비교한다."""
        rows = self.holdout
        direct, stacked, actual = [], [], []
        entries_method, exits_method = self.selected["entries"], self.selected["exits"]
        remaining_method = self.selected["remaining"]
        total = rows.groupby("time")[["remaining", "entries", "exits", f"{remaining_method}_remaining",
                                      f"{entries_method}_entries", f"{exits_method}_exits"]].sum()
        for day in self.validation_days:
            previous = day - timedelta(days=1)
            if previous not in self.cube:
                continue
            start = self.cube[previous][-1, :, TARGETS.index("remaining")].sum()
            part = total[pd.DatetimeIndex(total.index).date == day]
            flow = (part[f"{entries_method}_entries"] - part[f"{exits_method}_exits"]).cumsum()
            stacked.append(np.maximum(start + flow.to_numpy(), 0))
            direct.append(part[f"{remaining_method}_remaining"].to_numpy())
            actual.append(part["remaining"].to_numpy())
        if not actual:
            return None
        actual, direct, stacked = map(np.concatenate, (actual, direct, stacked))
        return {"direct": metrics(actual, direct), "cumulative": metrics(actual, stacked),
                "direct_model": MODEL_NAMES[remaining_method],
                "flow_models": f"{MODEL_NAMES[entries_method]} 입차 · {MODEL_NAMES[exits_method]} 출차"}

    def _sarimax_window(self, max_gap=1):
        """SARIMAX는 이어진 시계열이 필요하다. 원본에 매달 말일이 없으므로 max_gap일 이하의 빈 날은 결측으로 두고
        잇는다(상태공간 칼만 필터가 결측 관측을 건너뛴다). 평가 첫날을 포함하는 구간에서 앞쪽을 학습,
        평가 기간과 겹치는 날을 검증한다. 반환: 구간의 관측일, 마지막 학습일."""
        runs, current = [], [self.days[0]]
        for previous, day in zip(self.days, self.days[1:]):
            if (day - previous).days <= max_gap + 1:
                current.append(day)
            else:
                runs.append(current)
                current = [day]
        runs.append(current)
        validation = set(self.validation_days)
        for run in runs:
            train = [day for day in run if day not in validation]
            test = [day for day in run if day in validation]
            if len(train) >= 21 and test and all(day < test[0] for day in train):
                return run, train[-1]
        return None, None

    def _benchmark_sarimax(self):
        days, last_train = self._sarimax_window()
        if not days:
            return {"status": "insufficient_contiguous_days", "scope": "시간별 전체 출입구 합계"}
        from statsmodels.tsa.statespace.sarimax import SARIMAX

        observed = set(days)
        span = [moment.date() for moment in pd.date_range(days[0], days[-1], freq="D")]
        index = pd.date_range(kst(days[0]), kst(days[-1] + timedelta(days=1)), freq="h", inclusive="left")
        blank = np.full(24, np.nan)
        totals = {target: np.concatenate([
            blank if day not in observed else
            (self.cube[day][:, :, t].sum(axis=1).reshape(24, 4).sum(axis=1) if target != "remaining"
             else self.cube[day][:, :, t].sum(axis=1).reshape(24, 4)[:, -1]) for day in span])
            for t, target in enumerate(TARGETS)}
        calendar = self.context.calendar(index)
        fitted_context = []
        for _, batch in pd.Series(index, index=index).groupby(index.date):
            hours = pd.DatetimeIndex(batch.array)
            issued = hours[0] - pd.Timedelta(seconds=1)
            events, _ = self.context.events.features(hours, [], issued)
            fitted_context.append(pd.concat([events, self.context.weather.features(hours, issued)], axis=1))
        inputs = pd.concat(fitted_context)
        exog = pd.get_dummies(index.hour, prefix="h", drop_first=True, dtype=float)
        exog.index = index
        exog["day_off"] = calendar["day_off"].to_numpy(dtype=float)
        exog["audience"] = inputs["event_audience"].to_numpy() / 10000
        split = (span.index(last_train) + 1) * 24
        for label in WEATHER_FEATURES:
            values = inputs[label]
            center = values.iloc[:split].median() if values.iloc[:split].notna().any() else 0
            exog[label] = (values.fillna(center) - center) / max(values.iloc[:split].std() or 0, 1) if values.iloc[:split].notna().sum() > 1 else 0
        result = {}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for target in TARGETS:
                series = pd.Series(totals[target], index=index)
                scale = max(float(series.iloc[:split].std()), 1.0)
                try:
                    fitted = SARIMAX(series.iloc[:split] / scale, exog=exog.iloc[:split], order=(2, 0, 0),
                                     trend="c").fit(disp=False, maxiter=60)
                except (np.linalg.LinAlgError, ValueError):
                    continue
                forecasts = []
                for start in range(split, len(series), 24):
                    stop = start + 24
                    future = fitted.forecast(24, exog=exog.iloc[start:stop])
                    forecasts.append(np.maximum(future.to_numpy() * scale, 0))
                    fitted = fitted.extend(series.iloc[start:stop] / scale, exog=exog.iloc[start:stop])
                actual = series.iloc[split:].to_numpy()
                seen = ~np.isnan(actual)
                result[target] = metrics(actual[seen], np.concatenate(forecasts)[seen])
        test_days = [day for day in days if day > last_train]
        same_days = {}
        rows = self.holdout[pd.Index(pd.DatetimeIndex(self.holdout["time"]).date).isin(test_days)]
        for target in TARGETS:
            columns = [target] + [f"{method}_{target}" for method in ("previous_day", "previous_week", "xgb", "lgb")]
            total = rows.groupby("time")[columns].sum()
            hourly = total.groupby(total.index.floor("h"))[columns].agg("last" if target == "remaining" else "sum")
            same_days[target] = {method: metrics(hourly[target], hourly[f"{method}_{target}"])
                                 for method in ("previous_day", "previous_week", "xgb", "lgb")}
        return {"status": "evaluated" if result else "did_not_converge", "scope": "시간별 전체 출입구 합계 · 1일 전 롤링",
                "metrics": result, "order": "SARIMAX(2,0,0) + 시간대·휴일·공연 관람객 추정·기상 예보",
                "train": [days[0].isoformat(), last_train.isoformat()],
                "test": [test_days[0].isoformat(), test_days[-1].isoformat()],
                "gap_days": len(span) - len(days), "same_days": same_days}

    def _importance(self, frame):
        """평가 기간 입력 표본. 전역 SHAP 중요도는 최종 모델로 처음 요청될 때 계산한다."""
        sample = frame[self.features]
        self._importance_sample = sample.sample(20000, random_state=7) if len(sample) > 20000 else sample
        return dict.fromkeys(TARGETS)

    def global_importance(self, target):
        if self.importance.get(target) is None:
            contributions = self._contributions(target, self._importance_sample)
            grouped = {}
            for feature, values in zip(self.features, np.abs(contributions[:, :-1]).mean(axis=0)):
                grouped[GROUPS[feature]] = grouped.get(GROUPS[feature], 0.0) + float(values)
            self.importance[target] = [{"label": label, "value": round(value, 3)}
                                       for label, value in sorted(grouped.items(), key=lambda pair: -pair[1])]
        return self.importance[target]

    def _contributions(self, target, frame, lead=1):
        horizon = 1 if lead <= 1 else 7
        model, method = self.models[target][horizon], self.selected_by_horizon[horizon][target]
        if method == "xgb":
            return model.get_booster().predict(xgb.DMatrix(frame[self.features]), pred_contribs=True)
        return model.booster_.predict(frame[self.features], pred_contrib=True)

    # ----- 서비스 예측 -----
    def known_for(self, day, issued):
        cutoff = min(issued.date(), day)
        return {item for item in self.days if item < cutoff}

    def forecast_day(self, day, issued):
        known = self.known_for(day, issued)
        key = (day, issued)
        result = self._cache.get(key)
        if result is None:
            features, info = self._day_features(day, known, issued)
            x = features.drop(columns="gate")[self.features]
            predictions = pd.DataFrame(
                {target: self._predict(self.models[target], x, target, info["lead"]).round().astype(int)
                 for target in TARGETS}, index=x.index)
            predictions["gate"] = features["gate"].to_numpy()
            predictions.index.name = "time"
            baselines = {}
            for method, prefix in (("previous_day", "lag_day"), ("previous_week", "lag_week")):
                baselines[method] = pd.DataFrame({target: features[f"{prefix}_{target}"].to_numpy() for target in TARGETS},
                                                 index=x.index)
            # 배치용 상위 분위 예측도 같은 형식으로 둔다: forecast(method=PLAN)
            baselines[PLAN] = pd.DataFrame(
                {target: self._predict(self.plan_models[target], x, target, info["lead"]).round().astype(int)
                 for target in TARGETS}, index=x.index)
            if len(self._cache) > 256:
                self._cache.clear()
            result = predictions, x, baselines, info
            self._cache[key] = result
        return result

    def forecast(self, day, days=1, issued=None, method="recommended"):
        """method: recommended(평가로 고른 방식) · ai · previous_day · previous_week · plan(배치용 상위 분위)."""
        cutoff = issued or kst(day)
        results = []
        for offset in range(days):
            prediction, _, baselines, info = self.forecast_day(day + timedelta(days=offset), cutoff)
            prediction = prediction.copy()
            for target in TARGETS:
                selection = self.method_for(info["lead"], info["stale"])[target] if method == "recommended" else method
                if selection in baselines:
                    prediction[target] = baselines[selection][target].round().astype(int).to_numpy()
            results.append(prediction)
        return pd.concat(results)

    def method_for(self, lead, stale=False):
        """예측 발행 간격이 하루면 1일 전 평가, 7일 이내면 7일 전 평가에서 가장 정확했던 방식.

        최근 4주 안에 같은 요일 관측이 없는 날(데이터 범위 밖)은 전일·전주 기준이 평가된 조건이 아니므로
        달력·계절·공연 일정을 함께 쓰는 AI 모델을 쓴다."""
        if stale:
            return self.selected_by_horizon[1 if lead <= 1 else 7]
        return self.recommended_by_horizon[1 if lead <= 1 else 7]

    def reference_info(self, day, issued):
        _, _, _, info = self.forecast_day(day, issued)
        return {"previous": info["previous"].isoformat() if info["previous"] else None,
                "week": info["week"].isoformat() if info["week"] else None,
                "analog": info["analog"], "stale": info["stale"], "lead_days": info["lead"],
                "ai_methods": {target: MODEL_NAMES[name] for target, name in self.selected_by_horizon[1 if info["lead"] <= 1 else 7].items()},
                "methods": {target: MODEL_NAMES[name] for target, name in self.method_for(info["lead"], info["stale"]).items()}}

    def explain(self, day, gate, slot, target, issued):
        predictions, x, _, info = self.forecast_day(day, issued)
        index = self.gates.index(gate) * 96 + slot
        observation = x.iloc[[index]]
        contribution = self._contributions(target, observation, info["lead"])[0]
        combined = {}
        for feature, value in zip(self.features, contribution[:-1]):
            label = GROUPS[feature]
            combined[label] = combined.get(label, 0.0) + float(value)
        capacity = self.capacity.get(gate) or None
        anchor = float(self.anchor(observation, target)[0])
        return {
            "model": MODEL_NAMES[self.selected_by_horizon[1 if info["lead"] <= 1 else 7][target]], "anchor": round(anchor, 2),
            "anchor_label": {"none": None, "lag_day": "전일 같은 시각", "lag_week": "지난주 같은 요일·시각"}.get(self.residual, "전일·전주 같은 시각 평균"),
            "base": round(anchor + float(contribution[-1]), 2),
            "raw": round(anchor + float(sum(contribution)), 2), "capacity": capacity,
            "prediction": int(predictions.iloc[index][target]),
            "time": predictions.index[index].isoformat(),
            "inputs": {"event_audience": float(observation["event_audience"].iloc[0]),
                       "event_count": float(observation["event_count"].iloc[0]),
                       "weather": {name: float(observation[name].iloc[0]) if pd.notna(observation[name].iloc[0]) else None
                                   for name in WEATHER_FEATURES},
                       "day_off": int(observation["day_off"].iloc[0])},
            "factors": [{"label": name, "value": round(value, 2),
                         "percent": round(value / capacity * 100, 1) if capacity and target == "remaining" else None}
                        for name, value in sorted(combined.items(), key=lambda pair: abs(pair[1]), reverse=True)],
        }

    def __getstate__(self):
        state = self.__dict__.copy()
        state["_cache"] = {}
        return state


def engine_cache_key(history_key, context):
    text = f"{ENGINE_VERSION}|{history_key}|{context.fingerprint()}"
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def load_engine_file(path, context):
    """배포용: 미리 학습한 엔진 파일을 그대로 쓴다.

    캐시 키에는 원본 파일의 수정 시각이 들어가므로, 컨테이너로 옮기면 키가 바뀌어 처음부터 다시 학습하게 된다."""
    with open(path, "rb") as stream:
        engine = pickle.load(stream)
    if not hasattr(engine, "plan_models"):
        raise ValueError(f"배치용 예측이 없는 이전 버전 엔진입니다. 다시 학습하세요: {path}")
    engine.context = context
    return engine


def load_engine(history, history_key, context, cache_dir=PROCESSED, log=print):
    target = cache_dir / f"engine-{engine_cache_key(history_key, context)}.pkl"
    if target.is_file():
        with target.open("rb") as stream:
            engine = pickle.load(stream)
        engine.context = context
        return engine
    engine = Engine(history, context, log=log)
    cache_dir.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".part")
    with temporary.open("wb") as stream:
        pickle.dump(engine, stream, protocol=pickle.HIGHEST_PROTOCOL)
    temporary.replace(target)
    return engine
