import csv
import codecs
import hashlib
import io
import pickle
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from itertools import chain
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
KST = "Asia/Seoul"
GATES = ("동2문", "남2문", "북2문", "남3문", "남4문", "서1문", "서2문", "기타")
MAIN_GATES = GATES[:3]
TARGETS = ("entries", "exits", "remaining")
GATE = re.compile(r"[동남북서]\s*\d\s*문")
DESCRIPTION = re.compile(r"입구:\s*(.*?),\s*입차시간:\s*(.*?),\s*출구:\s*(.*?),\s*출차시간:\s*(.*)")
MARKET_FIELDS = ("ENTVHCL_DOOR_NM", "ENTVHCL_DT", "LVVHCL_DOOR_NM", "LVVHCL_DT")
STANDARD_FIELDS = ("entry_gate", "entry_at", "exit_gate", "exit_at")
SEOUL_OFFSET = timezone(timedelta(hours=9))
DEFAULT_YEAR = 2025


def encoding(path):
    with path.open("rb") as stream:
        return stream_encoding(stream)


def stream_encoding(stream):
    try:
        codecs.getincrementaldecoder("utf-8-sig")().decode(stream.read(65536), final=False)
        return "utf-8-sig"
    except UnicodeDecodeError:
        return "cp949"
    finally:
        stream.seek(0)


def kst(value):
    moment = pd.Timestamp(value)
    if pd.isna(moment):
        raise ValueError("날짜가 비었습니다.")
    return moment.tz_localize(KST) if moment.tz is None else moment.tz_convert(KST)


def gate(value):
    text = str(value).strip()
    match = GATE.search(text)
    label = re.sub(r"\s+", "", match[0] if match else f"{text}문")
    return label if label in GATES else "기타"


def local_datetime(value):
    text = (value or "").strip()
    if len(text) < 13:
        raise ValueError("시각 누락")
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is not None:
        return moment.astimezone(SEOUL_OFFSET).replace(tzinfo=None)
    return moment


def quarter(moment):
    return moment.replace(minute=moment.minute // 15 * 15, second=0, microsecond=0)


def default_parking_path(root=RAW):
    month_dir = root / "parking_2025_full"
    if month_dir.is_dir() and any(p.suffix.lower() in (".csv", ".zip") for p in month_dir.iterdir()
                                   if p.is_file() and p.name.lower() != "coverage.csv"):
        return month_dir
    return root / "parking_2025.csv"


def source_files(path):
    if path.is_dir():
        files = sorted(item for item in path.iterdir() if item.is_file() and item.name.lower() != "coverage.csv")
    else:
        files = [path]
    for item in files:
        match item.suffix.lower():
            case ".csv":
                with item.open(encoding=encoding(item), newline="") as stream:
                    yield item.name, stream
            case ".zip":
                with ZipFile(item) as archive:
                    for member in archive.infolist():
                        name = Path(member.filename).name
                        if (not member.is_dir() and name.lower().endswith(".csv")
                                and name.lower() != "coverage.csv" and not member.filename.startswith("__MACOSX/")):
                            with archive.open(member) as raw:
                                with io.TextIOWrapper(raw, encoding=stream_encoding(raw), newline="") as stream:
                                    yield f"{item.name}/{name}", stream


def row_parser(headers, name):
    if {"ISSUED_DATE", "DESCRIPTION"} <= headers:
        def parse(row):
            match = DESCRIPTION.search(row.get("DESCRIPTION") or "")
            return match.groups() if match else None
        return parse
    for fields in (STANDARD_FIELDS, MARKET_FIELDS):
        if set(fields) <= headers:
            return lambda row: tuple(row.get(key) for key in fields)
    if {"입차일시", "출차일시", "주차구역"} <= headers:
        return lambda row: (row["주차구역"], row["입차일시"], row["주차구역"], row["출차일시"])
    raise ValueError(f"{name}: 입출차 CSV의 열을 인식할 수 없습니다.")


@dataclass
class History:
    frame: pd.DataFrame
    dates: list[date]
    counts: dict
    demo: bool = False


LANE = re.compile(r"(입구|출구)\s*#?\s*(\d+)|CMB")


def lane_name(value):
    match = LANE.search(str(value))
    if not match:
        return None
    return "정산(CMB)" if match[0] == "CMB" else f"{match[1]} #{match[2]}"


def throughput(values):
    values = np.sort(np.array(values))
    return {"p95": int(np.percentile(values, 95)), "p99": int(np.percentile(values, 99)),
            "peak": int(round(values[-10:].mean())), "max": int(values[-1]), "active_quarters": int(len(values))}


def lane_summary(counter, gates):
    """차로별 15분 처리 대수 분포. 관측 최대값은 처리 능력의 하한으로 본다."""
    by_lane = defaultdict(list)
    for (_, gate_label, lane), value in counter.items():
        if lane is not None:
            by_lane[gate_label, lane].append(value)
    result = {}
    for gate_label in gates:
        lanes = []
        for (owner, lane), values in sorted(by_lane.items()):
            if owner != gate_label:
                continue
            lanes.append({"lane": lane, **throughput(values)})
        result[gate_label] = lanes
    return result


def gate_throughput(counter, dates):
    values = defaultdict(list)
    for (stamp, gate_label), count in counter.items():
        if stamp.date() in dates:
            values[gate_label].append(count)
    return {name: throughput(counts) for name, counts in sorted(values.items())}


CACHE_VERSION = 5


def history_cache_key(path, year, additions=()):
    path = Path(path)
    files = sorted(path.iterdir()) if path.is_dir() else [path]
    parts = [f"{CACHE_VERSION}:{year}"] + [f"{item.name}:{item.stat().st_size}:{item.stat().st_mtime_ns}"
                                          for item in [*files, *additions] if item.is_file()]
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def load_history(path, year=DEFAULT_YEAR, cache_dir=PROCESSED, additions=()):
    """입출차 원본을 읽고, 같은 원본이면 data/processed의 캐시를 쓴다."""
    target = cache_dir / f"history-{history_cache_key(path, year, additions)}.pkl"
    if target.is_file():
        with target.open("rb") as stream:
            return pickle.load(stream)
    history = read_history(path, year, additions)
    cache_dir.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".part")
    with temporary.open("wb") as stream:
        pickle.dump(history, stream, protocol=pickle.HIGHEST_PROTOCOL)
    temporary.replace(target)
    return history


def read_history(path, year=DEFAULT_YEAR, additions=()):
    path = Path(path)
    counts = Counter()
    arrivals, exits, arrivals_by_cohort, exits_by_cohort = (Counter() for _ in range(4))
    exit_lanes, entry_lanes = Counter(), Counter()
    durations = []
    seen_days = set()
    added_days = set()
    observed_gates = set()
    first = date(year, 1, 1)
    total_days = (date(year + 1, 1, 1) - first).days
    calendar = {first + timedelta(days=i) for i in range(total_days)}
    base = ((name, stream, False) for name, stream in source_files(path)) if path.exists() else ()
    uploads = ((name, stream, True) for addition in additions for name, stream in source_files(addition))
    for name, stream, uploaded in chain(base, uploads):
        reader = csv.DictReader(stream)
        parse = row_parser(set(reader.fieldnames or []), name)
        source_days = set()
        counts["files"] += 1
        for row in reader:
            counts["raw_rows"] += 1
            values = parse(row)
            if values is None:
                counts["bad_entry"] += 1
                continue
            ingate, intime, outgate, outtime = values
            try:
                entry = local_datetime(intime)
            except ValueError:
                counts["bad_entry"] += 1
                continue
            if not uploaded and entry.year != year:
                counts["out_of_year"] += 1
                continue
            day = entry.date()
            if day in seen_days:
                raise ValueError(f"{day}: 입력 파일의 입차 날짜가 겹칩니다. 월별 원본과 일괄 표본을 분리하세요.")
            source_days.add(day)
            counts["year_rows"] += 1
            if uploaded:
                counts["additional_rows"] += 1
            entry_gate = gate(ingate)
            observed_gates.add(entry_gate)
            starts = quarter(entry)
            arrivals[starts, entry_gate] += 1
            entry_lanes[starts, entry_gate, lane_name(ingate)] += 1
            try:
                departure = local_datetime(outtime)
                if departure < entry:
                    raise ValueError
            except ValueError:
                counts["missing_or_invalid_exit"] += 1
                continue
            counts["paired"] += 1
            exit_gate = gate(outgate)
            if entry_gate != exit_gate:
                counts["different_gates"] += 1
            observed_gates.add(exit_gate)
            ends = quarter(departure)
            exits[ends, exit_gate] += 1
            exit_lanes[ends, exit_gate, lane_name(outgate)] += 1
            if len(durations) < 400000 or counts["paired"] % 5 == 0:
                durations.append((departure - entry).total_seconds() / 60)
            arrivals_by_cohort[starts, entry_gate] += 1
            exits_by_cohort[ends, entry_gate] += 1
        seen_days.update(source_days)
        if uploaded:
            added_days.update(source_days)
    if not seen_days:
        raise ValueError("올바른 입차 기록이 없습니다.")
    gates = [label for label in GATES if label in observed_gates]
    dates = sorted(seen_days)
    confirmed = (path if path.is_dir() else path.parent) / "coverage.csv"
    if confirmed.exists():
        frame = pd.read_csv(confirmed, encoding=encoding(confirmed), dtype=str)
        verified = {date.fromisoformat(day) for day in frame["date"]}
        dates = [day for day in dates if day in verified or day in added_days]
        coverage = "declared"
    elif calendar <= seen_days:
        coverage = "calendar"
    else:
        day_delta = timedelta(days=1)
        dates = [day for day in dates if day in added_days or (day - day_delta in seen_days and day + day_delta in seen_days)]
        coverage = "interior_only"
    if len(dates) < 4:
        raise ValueError("학습에 쓸 날짜가 4일 미만입니다. 연속 원본이나 검증된 coverage.csv가 필요합니다.")
    frames = []
    start, stop = min(seen_days), max(seen_days) + timedelta(days=1)
    grid = pd.date_range(kst(start), kst(stop), freq="15min", inclusive="left")
    local_grid = list(grid.tz_localize(None).to_pydatetime())
    for label in gates:
        counts_for_gate = pd.DataFrame(
            {key: [counter[t, label] for t in local_grid] for key, counter in (
                ("entries", arrivals), ("exits", exits),
                ("paired_entries", arrivals_by_cohort), ("cohort_exits", exits_by_cohort),
            )}, index=grid,
        )
        counts_for_gate["remaining"] = (
            counts_for_gate.pop("paired_entries") - counts_for_gate.pop("cohort_exits")
        ).cumsum().clip(lower=0)
        counts_for_gate["gate"] = label
        frames.append(counts_for_gate)
    series = pd.concat(frames).sort_index()
    series.index.name = "time"
    counts.update({"observed_days": len(seen_days), "usable_days": len(dates)})
    used_days = set(dates)
    minutes = np.array(durations) if durations else np.array([0.0])
    return History(
        series[pd.Index(series.index.date).isin(dates)],
        dates,
        {**counts, "start": min(seen_days).isoformat(), "end": max(seen_days).isoformat(),
         "lanes": {"exit": lane_summary(exit_lanes, gates), "entry": lane_summary(entry_lanes, gates)},
         "gate_throughput": {"exit": gate_throughput(exits, used_days), "entry": gate_throughput(arrivals, used_days)},
         "stay_minutes": {"median": round(float(np.median(minutes)), 1), "p90": round(float(np.percentile(minutes, 90)), 1)},
         "coverage": coverage, "year": year, "calendar_days": total_days,
         "full_year": calendar <= set(dates),
         "monthly_days": dict(sorted(Counter(day.strftime("%Y-%m") for day in dates).items())),
         "missing_days": [day.isoformat() for day in sorted(calendar - set(dates))]},
    )


def demo_history():
    dates = pd.date_range("2025-10-06", periods=42, freq="D", tz=KST)
    grid = pd.date_range(dates[0], dates[-1] + pd.Timedelta(days=1), freq="15min", inclusive="left")
    hours = grid.hour + grid.minute / 60
    weekend = 1 + 0.28 * (grid.dayofweek >= 5)
    rng = np.random.default_rng(7)
    frames = []
    for label, factor in zip(MAIN_GATES, (1, 0.68, 0.84)):
        avg_entry = factor * weekend * (35 * np.exp(-((hours - 11) / 2.7) ** 2)
                                       + 65 * np.exp(-((hours - 16.7) / 2.1) ** 2))
        entries = rng.poisson(avg_entry)
        exits = np.roll(entries, 12)
        remaining = pd.Series(entries).rolling(12, min_periods=1).sum()
        frames.append(pd.DataFrame(
            {"entries": entries, "exits": exits, "remaining": remaining.values, "gate": label},
            index=grid,
        ))
    frame = pd.concat(frames).sort_index()
    frame.index.name = "time"
    return History(frame, list(dates.date), {"raw_rows": 0, "observed_days": 42, "usable_days": 42}, True)


def optional_csv(name, columns, root=RAW):
    path = root / name
    if not path.exists():
        return pd.DataFrame(columns=columns)
    frame = pd.read_csv(path, encoding=encoding(path))
    missing = set(columns) - set(frame.columns)
    if missing:
        raise ValueError(f"{name} 필수 열 누락: {', '.join(sorted(missing))}")
    return frame


def congestion_summary(root=RAW):
    path = root / "congestion.csv"
    if not path.exists():
        return None
    rows = pd.read_csv(path, encoding=encoding(path))
    return {"records": int(len(rows)), "days": int(rows["등록일"].nunique()),
            "zones": int(rows["주차구역"].nunique()),
            "grades": rows["혼잡도"].value_counts().to_dict()}
