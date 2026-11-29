"""Observed weather for analysis and point-in-time forecasts for prediction."""
import argparse
import json
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

import numpy as np
import pandas as pd

from .data import RAW, SEOUL_OFFSET, optional_csv
from .sources import request, write_csv

FIELDS = {"temperature_2m": "temperature", "precipitation": "rain_mm",
          "relative_humidity_2m": "humidity", "wind_speed_10m": "wind"}
FEATURES = tuple(f"weather_{name}" for name in FIELDS.values())
ARCHIVE = "weather_issued_2025.csv"
LATEST = "weather_hourly_forecasts.csv"
OBSERVED = "weather_observed_2025.csv"
COLUMNS = ("valid_at", "issued_at", *FIELDS.values())


class WeatherBook:
    def __init__(self, root=RAW):
        inputs = [optional_csv(name, list(COLUMNS), root) for name in (ARCHIVE, LATEST)]
        frame = pd.concat(inputs, ignore_index=True)
        for label in ("valid_at", "issued_at"):
            frame[label] = pd.to_datetime(frame[label], format="mixed", errors="coerce", utc=True).dt.tz_convert("Asia/Seoul")
        for label in FIELDS.values():
            frame[label] = pd.to_numeric(frame[label], errors="coerce")
        frame = frame.dropna(subset=["valid_at", "issued_at"])
        frame = frame[frame["issued_at"] <= frame["valid_at"]].sort_values("issued_at")
        self.by_day = {day: rows for day, rows in frame.groupby(frame["valid_at"].dt.date)}
        self.archive_rows, self.latest_rows = map(len, inputs)
        self.observed = optional_csv(OBSERVED, ["timestamp", *FIELDS.values()], root)

    def features(self, index, issued):
        result = pd.DataFrame(np.nan, index=index, columns=FEATURES)
        for day, positions in pd.Series(np.arange(len(index)), index=index).groupby(index.date):
            rows = self.by_day.get(day)
            if rows is None:
                continue
            known = rows[rows["issued_at"] <= issued].drop_duplicates("valid_at", keep="last").set_index("valid_at")
            moments = index[positions.to_numpy()].floor("h")
            result.iloc[positions.to_numpy()] = known.reindex(moments)[list(FIELDS.values())].to_numpy()
        return result

    def summary(self):
        return {"historical_forecasts": self.archive_rows, "recent_forecasts": self.latest_rows,
                "observations": len(self.observed)}


def collect(mode, year=2025, root=RAW):
    archive = mode == "archive"
    host = "previous-runs-api.open-meteo.com" if archive else "api.open-meteo.com"
    options = {"latitude": 37.52, "longitude": 127.12, "timezone": "Asia/Seoul", "wind_speed_unit": "ms",
               "models": "gfs_seamless"}
    leads = (1, 7) if archive else (0,)
    suffix = lambda lead: f"_previous_day{lead}" if archive else ""
    options["hourly"] = ",".join(field + suffix(lead) for lead in leads for field in FIELDS)
    options.update({"start_date": f"{year}-01-01", "end_date": f"{year}-12-31"} if archive else {"forecast_days": 9})
    url = f"https://{host}/v1/forecast?" + urlencode(options)
    with request(url, timeout=35) as response:
        hourly = json.load(response)["hourly"]
    retrieved = datetime.now(SEOUL_OFFSET)
    rows = []
    for i, stamp in enumerate(hourly["time"]):
        valid = datetime.fromisoformat(stamp).replace(tzinfo=SEOUL_OFFSET)
        for lead in leads:
            issued = valid - timedelta(days=lead) if archive else retrieved
            if issued > valid:
                continue
            values = {name: hourly[field + suffix(lead)][i] for field, name in FIELDS.items()}
            if any(value is not None for value in values.values()):
                rows.append({"valid_at": valid.isoformat(), "issued_at": issued.isoformat(), **values})
    if not rows:
        raise ValueError("기상 제공처에 사용할 수 있는 예보가 없습니다.")
    destination = root / (ARCHIVE if archive else LATEST)
    if not archive and destination.exists():
        previous = pd.read_csv(destination, encoding="utf-8-sig", dtype=str, keep_default_na=False)
        old = [entry for entry in previous.to_dict("records") if date.fromisoformat(entry["valid_at"][:10]) >= retrieved.date()]
        rows = list({(row["valid_at"], row["issued_at"]): row for row in old + rows}.values())
    write_csv(destination, COLUMNS, rows)
    return len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="올림픽공원 시간별 기상 예보 수집")
    parser.add_argument("mode", choices=("archive", "latest"))
    parser.add_argument("--year", type=int, default=2025)
    args = parser.parse_args()
    print(f"기상 예보 {collect(args.mode, args.year):,}행")
