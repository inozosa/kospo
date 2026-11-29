"""Prepare the Culture Big Data Platform vehicle CSVs using their actual entry dates."""
import argparse
import calendar
import csv
import hashlib
import json
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from .data import DEFAULT_YEAR, MARKET_FIELDS, RAW, encoding, load_history, local_datetime, row_parser


def inspect_months(files, year):
    chosen, fingerprints, report = {}, {}, []
    for path in files:
        counts, digests = Counter(), defaultdict(int)
        with path.open(encoding=encoding(path), newline="") as stream:
            for row in csv.DictReader(stream):
                day = local_datetime(row["ENTVHCL_DT"]).date()
                if day.isoformat() != row["DAY_ORD_VALUE"]:
                    raise ValueError(f"{path.name}: {day} 입차일이 원본 일자와 다릅니다.")
                counts[day] += 1
                if day.year == year:
                    raw = "\0".join(row.values()).encode("utf-8")
                    digests[day] += int.from_bytes(hashlib.blake2b(raw, digest_size=16).digest(), "big")
        duplicate_days = 0
        for day, digest in digests.items():
            signature = counts[day], digest
            if day in chosen:
                if fingerprints[day] != signature:
                    raise ValueError(f"{day}: {chosen[day].name}과 {path.name}의 중복 날짜 내용이 다릅니다.")
                duplicate_days += 1
            else:
                chosen[day], fingerprints[day] = path, signature
        month_counts = Counter()
        for day, count in counts.items():
            month_counts[day.strftime("%Y-%m")] += count
        report.append({"file": path.name, "record_months": dict(sorted(month_counts.items())),
                       "duplicate_days": duplicate_days})
    return chosen, {day: signature[0] for day, signature in fingerprints.items()}, report


def sample_days(path, year, market_counts):
    history = load_history(path, year)
    observed_days = set(history.dates)
    with path.open(encoding=encoding(path), newline="") as stream:
        reader = csv.DictReader(stream)
        parse = row_parser(set(reader.fieldnames), path.name)
        records = defaultdict(list)
        for row in reader:
            values = parse(row)
            if values is not None:
                day = local_datetime(values[1]).date()
                if day in observed_days:
                    records[day].append(values)
    common_days = records.keys() & market_counts.keys()
    if not common_days or any(abs(len(records[day]) / market_counts[day] - 1) > 0.05 for day in common_days):
        raise ValueError("일괄 표본과 월별 CSV의 공통 관측일 입차 건수가 일치하지 않아 합치지 않았습니다.")
    return {day: rows for day, rows in records.items() if day not in market_counts}


def prepare(source, destination, year=DEFAULT_YEAR, sample=None):
    files = sorted(source.glob("KS_OLPARK_VHCLE_USE_STTUS_*.csv"))
    if not files:
        raise ValueError("문화빅데이터 플랫폼 입출차 CSV가 없습니다.")
    if destination.exists() and any(destination.iterdir()):
        raise ValueError(f"{destination}에 파일이 있습니다. 새 경로를 지정하세요.")
    chosen, market_counts, source_report = inspect_months(files, year)
    supplemental = sample_days(sample, year, market_counts) if sample else {}
    counts = {**market_counts, **{day: len(rows) for day, rows in supplemental.items()}}
    if not counts:
        raise ValueError(f"{year}년 입차일이 없습니다.")

    monthly = []
    supplemental_months = {day.month for day in supplemental}
    with TemporaryDirectory(dir=destination.parent) as staging, ExitStack() as stack:
        stage = Path(staging)
        writers = {}
        for month in range(1, 13):
            days = [day for day in counts if day.month == month]
            total_days = calendar.monthrange(year, month)[1]
            month_name = f"{year}-{month:02}"
            if days:
                stream = stack.enter_context((stage / f"{month_name}.csv").open("w", encoding="utf-8-sig", newline=""))
                writers[month] = csv.writer(stream)
                writers[month].writerow(("entry_gate", "entry_at", "exit_gate", "exit_at"))
            basis = "일괄 표본의 연속 관측일 보완" if month in supplemental_months else "월별 CSV 실제 입차일"
            monthly.append({"month": month_name, "records": sum(counts[day] for day in days),
                            "observed_days": len(days), "complete_days": len(days), "calendar_days": total_days,
                            "reason": f"{basis} · {total_days - len(days)}일 누락" if days else "관측 없음"})
        for path in sorted(set(chosen.values())):
            with path.open(encoding=encoding(path), newline="") as stream:
                for row in csv.DictReader(stream):
                    day = date.fromisoformat(row["DAY_ORD_VALUE"])
                    if chosen.get(day) == path:
                        writers[day.month].writerow([row[field] for field in MARKET_FIELDS])
        for day, records in sorted(supplemental.items()):
            writers[day.month].writerows(records)
        stack.close()
        with (stage / "coverage.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["date"])
            writer.writerows([day.isoformat()] for day in sorted(counts))
        quality = {"source": "market", "records": sum(counts.values()), "complete_days": len(counts),
                   "market_records": sum(market_counts.values()), "market_days": len(market_counts),
                   "sample_days": sorted(day.isoformat() for day in supplemental), "months": monthly,
                   "files": source_report}
        (stage / "quality.json").write_text(json.dumps(quality, ensure_ascii=False, indent=2), encoding="utf-8")
        destination.mkdir(exist_ok=True)
        for output in stage.iterdir():
            output.replace(destination / output.name)
    return quality


def main():
    parser = argparse.ArgumentParser(description="월별 입출차 CSV를 실제 입차일로 정리하고 중복 검증")
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, default=RAW / "parking_2025_full")
    parser.add_argument("--sample", type=Path)
    parser.add_argument("--year", type=int, default=DEFAULT_YEAR)
    args = parser.parse_args()
    try:
        quality = prepare(args.source, args.output, args.year, args.sample)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"월별 원본 정리 보류: {exc}\n")
    print(f"{quality['records']:,}행 · 관측일 {quality['complete_days']}일 · 일괄 표본 {len(quality['sample_days'])}일 보완")


if __name__ == "__main__":
    main()
