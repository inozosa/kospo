"""Build an isolated, reproducible whole-dashboard exercise."""
import argparse
import os
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
from pathlib import Path
from shutil import copyfile

import numpy as np
import pandas as pd

from .aggregate import CAPACITY, train
from .data import MAIN_GATES, ROOT, STANDARD_FIELDS, kst, load_history
from .events import VENUE_GATE
from .practice import PRACTICE_FILE
from .sources import write_csv
from .storage import ParkingStore
from .weather import ARCHIVE, COLUMNS, LATEST, OBSERVED

DEFAULT_FOLDER = ROOT / "data" / "full_site_simulation"
MANIFEST = "exercise.json"
CLOCK = kst("2026-11-29 16:20")
FIRST = date(2026, 10, 1)
LAST = date(2026, 12, 14)
EVENT_TYPES = (
    ("올림픽 겨울 콘서트", "KSPO DOME", "18:00", 11200),
    ("올림픽홀 라이브", "올림픽홀", "18:30", 3500),
    ("가족 음악극", "우리금융아트홀", "15:00", 1000),
)
BASE_DAILY = {"동2문": 860, "남2문": 670, "북2문": 1000, "서2문": 310}


def schedule(days):
    for day in days:
        weekday = day.weekday()
        which = ([0, 1, 2] if weekday in (5, 6) else [0] if weekday == 4 else [2] if weekday in (1, 3) else [])
        if day == CLOCK.date() + timedelta(days=7):
            which = [1, 2]
        for index in which:
            name, venue, clock, audience = EVENT_TYPES[index]
            start = kst(f"{day} {clock}")
            yield {
                "event_id": f"exercise-{day}-{index}", "name": name, "venue": venue,
                "first_day": str(day), "last_day": str(day), "time_text": clock,
                "published_at": f"{day - timedelta(days=25)} 09:00:00", "url": "",
                "start": start, "end": start + pd.Timedelta(hours=3),
                "audience": audience,
            }


def vehicles(days, events, rng):
    gates = tuple(BASE_DAILY)
    for day in days:
        start = kst(day)
        weekend = day.weekday() >= 5
        for gate, expected in BASE_DAILY.items():
            count = max(1, int(rng.normal(expected * (1.11 if weekend else 0.94), expected * 0.09)))
            peaks = rng.choice((480, 745, 1040), count, p=(0.23, 0.50, 0.27))
            entrances = np.clip(rng.normal(peaks, 105), 255, 1345).astype(int)
            stays = np.clip(rng.lognormal(4.63, 0.55, count), 20, 425).astype(int)
            for entered, stay in zip(entrances, stays):
                destination = rng.choice(gates) if rng.random() < 0.09 else gate
                yield gate, start + pd.Timedelta(minutes=int(entered)), destination, start + pd.Timedelta(minutes=int(entered + stay))
        for event in events.get(day, ()):
            gate = VENUE_GATE[event["venue"]]
            count = int(event["audience"] * rng.uniform(0.095, 0.13))
            target_minute = int((event["start"] - start) / pd.Timedelta(minutes=1))
            gate_mix = rng.random(count)
            entrances = np.clip(rng.normal(target_minute - 63, 42, count), target_minute - 160, target_minute + 30)
            release = np.clip(rng.normal(32, 27, count), 5, 145).astype(int)
            for index, entered in enumerate(entrances.astype(int)):
                entry_gate = gate if gate_mix[index] < 0.78 else ("동2문" if gate != "동2문" else "남2문")
                yield entry_gate, start + pd.Timedelta(minutes=int(entered)), entry_gate, event["end"] + pd.Timedelta(minutes=int(release[index]))


def weather_files(raw, days, rng):
    forecasts, observed, recent = [], [], []
    for day in days:
        wet = day.day % 7 in (2, 3)
        base = 17 - (day - FIRST).days * 0.15
        for hour in range(24):
            stamp = kst(day) + pd.Timedelta(hours=hour)
            values = {"temperature": round(base + 4.5 * np.cos((hour - 14) / 24 * 2 * np.pi) + rng.normal(0, 0.8), 1),
                      "rain_mm": round(float(rng.uniform(0.1, 2.4)), 1) if wet and 12 <= hour < 19 else 0,
                      "humidity": int(rng.integers(67, 92) if wet else rng.integers(42, 72)),
                      "wind": round(float(rng.uniform(0.5, 4.8)), 1)}
            if stamp < CLOCK.normalize():
                observed.append({"timestamp": stamp.isoformat(), **values})
            for lead in (1, 7):
                forecasts.append({"valid_at": stamp.isoformat(), "issued_at": (stamp - pd.Timedelta(days=lead)).isoformat(), **values})
            if stamp >= CLOCK:
                recent.append({"valid_at": stamp.isoformat(), "issued_at": CLOCK.floor("15min").isoformat(), **values})
    write_csv(raw / OBSERVED, ("timestamp", *COLUMNS[2:]), observed)
    write_csv(raw / ARCHIVE, COLUMNS, forecasts)
    write_csv(raw / LATEST, COLUMNS, recent)


def comparison_file(raw, live):
    rows = []
    for day in pd.date_range(CLOCK.normalize() - pd.Timedelta(days=7), CLOCK.normalize() - pd.Timedelta(days=1), freq="D"):
        for hour in range(13, 21):
            target = day + pd.Timedelta(hours=hour)
            observed = int(live.at[target])
            reference = int(live.at[target - pd.Timedelta(days=7)])
            for lead in (30, 60, 120):
                issued = target - pd.Timedelta(minutes=lead)
                previous = int(live.at[issued])
                delta = np.median([live.at[target - pd.Timedelta(days=ago)] - live.at[issued - pd.Timedelta(days=ago)]
                                   for ago in (1, 2, 7)])
                rows.append({"captured_at": issued.isoformat(), "target_at": target.isoformat(),
                             "observed_at": target.isoformat(), "observed": observed, "persistence": previous,
                             "our_total": max(0, round(previous + delta)), "official_total": reference,
                             "official_percent": round(reference / CAPACITY * 100, 1), "official_capacity": CAPACITY})
    write_csv(raw / "comparison.csv", tuple(rows[0]), rows)


def prepare(folder):
    if (folder / MANIFEST).exists():
        support_files(folder)
        return
    raw, processed = folder / "raw", folder / "models"
    parking = raw / "parking"
    processed.mkdir(parents=True, exist_ok=True)
    days = list(pd.date_range(FIRST, LAST).date)
    calendar = list(schedule(days))
    by_day, by_hour = defaultdict(list), defaultdict(list)
    for event in calendar:
        by_day[event["start"].date()].append(event)
        for offset in range(-1, 4):
            by_hour[event["start"].floor("h") + pd.Timedelta(hours=offset)].append(event)
    calendar_columns = ("event_id", "name", "venue", "first_day", "last_day", "time_text", "published_at", "url")
    write_csv(raw / "events_public.csv", calendar_columns, ({field: event[field] for field in calendar_columns} for event in calendar))
    write_csv(raw / "linked_2025.csv", ("timestamp", "performances", "performance_count", "audience"),
              ({"timestamp": at.tz_localize(None).isoformat(), "performances": " | ".join(event["name"] for event in items),
                "performance_count": len(items), "audience": sum(event["audience"] for event in items)}
               for at, items in sorted(by_hour.items()) if at < CLOCK.normalize()))
    rng = np.random.default_rng(161)
    weather_files(raw, days, rng)
    records, live_in, live_out, monthly = [], [], [], Counter()
    for source, entered, target, departed in vehicles([day for day in days if day <= CLOCK.date()], by_day, rng):
        if entered < CLOCK.normalize():
            records.append(dict(zip(STANDARD_FIELDS, (source, entered.isoformat(), target, departed.isoformat()))))
            monthly[entered.month] += 1
        if source in MAIN_GATES:
            live_in.append(entered.value)
            live_out.append(departed.value)
    print(f"Preparing {len(records):,} synthetic parking visits", flush=True)
    write_csv(parking / "visits.csv", STANDARD_FIELDS, records)
    write_csv(parking / "coverage.csv", ("date",), ({"date": day.isoformat()} for day in days if day < CLOCK.date()))
    positions = pd.date_range(kst(FIRST), CLOCK, freq="5min").as_unit("ns")
    live = pd.Series(np.searchsorted(sorted(live_in), positions.asi8, side="right") -
                     np.searchsorted(sorted(live_out), positions.asi8, side="right"), index=positions)
    write_csv(raw / "live.csv", ("observed_at", "total"),
              ({"observed_at": stamp.isoformat(), "total": int(count)} for stamp, count in live.items()))
    training_archive = raw / "live_training.csv"
    write_csv(training_archive, ("observed_at", "total"),
              ({"observed_at": stamp.isoformat(), "total": int(count)} for stamp, count in live.items() if stamp < CLOCK.normalize()))
    comparison_file(raw, live)
    write_csv(raw / "monthly_parking.csv", ("연도", "월", "주차장소", "주차대수"),
              ({"연도": CLOCK.year, "월": month, "주차장소": "올림픽공원", "주차대수": count} for month, count in sorted(monthly.items())))
    grade_days = [day for day in days if day < CLOCK.date()]
    write_csv(raw / "congestion.csv", ("등록일", "주차구역", "혼잡도"),
              ({"등록일": f"{day} {hour}:00", "주차구역": zone,
                "혼잡도": "만차" if day.weekday() >= 4 and hour == 19 and zone == "P5" else "혼잡" if day.weekday() >= 4 and hour >= 17 else "원활"}
               for day in grade_days for zone in ("P2", "P5", "P7") for hour in (11, 17, 19)))
    write_csv(raw / "rental.csv", ("FCLTY_NM", "RENTLSPCE_BEGIN_DE", "REQST_EVENT_NMPR_CO", "EXCCLC_EVENT_NMPR_CO"),
              ({"FCLTY_NM": event["venue"], "RENTLSPCE_BEGIN_DE": event["start"].strftime("%Y%m%d"),
                "REQST_EVENT_NMPR_CO": event["audience"], "EXCCLC_EVENT_NMPR_CO": round(event["audience"] * 0.91)}
               for event in calendar if event["start"] < CLOCK.normalize()))
    history = load_history(parking, CLOCK.year, cache_dir=processed)
    train(training_archive, processed / "aggregate.pkl", processed / "aggregate-evaluation.json",
          history=history, source="전체 연습 모드의 가상 실시간 기록")
    support_files(folder)
    info = {"name": "주말 공연 운영 연습", "now": CLOCK.isoformat(),
            "facilities": [{"zone": zone, "venue": venue, "capacity": count, "gate": gate} for zone, venue, count, gate in
                           (("P5","KSPO DOME",880,"북2문"),("P2","올림픽홀",970,"동2문"),("P7","우리금융아트홀",720,"남2문"))]}
    (folder / MANIFEST).write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Exercise ready: {folder}", flush=True)


def support_files(folder):
    practice_copy = folder / "raw" / "practice.json"
    if PRACTICE_FILE.is_file() and not practice_copy.exists():
        copyfile(PRACTICE_FILE, practice_copy)
    sample = folder / "raw" / "sample-upload.csv"
    if not sample.exists():
        rows = vehicles([FIRST - timedelta(days=1)], {}, np.random.default_rng(22))
        write_csv(sample, STANDARD_FIELDS,
                  (dict(zip(STANDARD_FIELDS, (source, entered.isoformat(), target, departed.isoformat())))
                   for source, entered, target, departed in rows))
    staff_state = folder / "staff" / "records.json"
    if not staff_state.exists():
        staff_state.parent.mkdir(parents=True, exist_ok=True)
        settings = {"events": [], "history": [], "job": None, "revision": 0,
                    "staffing": {"2026-11-29": 14, "2026-12-04": 10, "2026-12-05": 16}}
        staff_state.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


class Exercise(ParkingStore):
    def __init__(self, folder):
        super().__init__()
        self.folder = folder
        self.raw = folder / "raw"
        self.models = folder / "models"
        self.info = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        self.now = kst(self.info["now"])
        live = pd.read_csv(self.raw / "live.csv", encoding="utf-8-sig")
        live["observed_at"] = pd.to_datetime(live["observed_at"], utc=True).dt.tz_convert(self.now.tz)
        self.live = list(live.loc[live["observed_at"] >= self.now - timedelta(minutes=100)]
                         .itertuples(index=False, name=None))
        pairs = pd.read_csv(self.raw / "comparison.csv", encoding="utf-8-sig")
        for column in ("captured_at", "target_at", "observed_at"):
            pairs[column] = pairs[column].map(kst)
        self.pairs = pairs.sort_values("captured_at", ascending=False).to_dict("records")

    def recent_live(self, now):
        return [(at, count) for at, count in self.live if now - timedelta(minutes=90) <= at <= now]

    def forecast_comparisons(self, since, now):
        return [row for row in self.pairs if since <= row["captured_at"] < now]

    def record_scenario(self, day, inputs, results):
        row = {"date": day.isoformat(), "inputs": inputs, "comparison": results}
        with self.lock, (self.folder / "scenario_runs.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="전체 대시보드용 가상 운영 자료 만들기")
    parser.add_argument("--folder", type=Path, default=DEFAULT_FOLDER)
    parser.add_argument("--serve", action="store_true", help="전용 연습 서버를 127.0.0.1:8003에서 실행")
    args = parser.parse_args()
    prepare(args.folder)
    if args.serve:
        import uvicorn

        os.environ["PARKING_EXERCISE_DIR"] = str(args.folder.resolve())
        uvicorn.run("parking.api:app", host="127.0.0.1", port=8003)
