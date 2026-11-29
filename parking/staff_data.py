"""Persist staff-supplied schedules and validated supplemental parking records."""
import csv
import io
import json
from copy import copy
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, Field

from .data import STANDARD_FIELDS, gate, kst, local_datetime, row_parser
from .events import VENUE_GATE
from .sources import SEOUL, write_csv

MAX_UPLOAD = 32 * 1024 * 1024


class StaffEvent(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    venue: str
    start: datetime
    end: datetime
    audience: int | None = Field(None, ge=0, le=100_000)


class DailyStaff(BaseModel):
    staff: int = Field(ge=3, le=100)


def with_staff_events(engine, events):
    updated = copy(engine)
    updated.context = copy(engine.context)
    updated.context.events = copy(engine.context.events)
    updated.context.events.staff_events = tuple(events)
    updated._cache = {}
    return updated


class StaffData:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.file = self.folder / "records.json"
        self.state = (json.loads(self.file.read_text(encoding="utf-8")) if self.file.is_file()
                      else {"events": [], "history": [], "job": None, "revision": 0})

    @property
    def paths(self):
        return [self.folder / row["file"] for row in self.state["history"]]

    def save(self, **changes):
        self.folder.mkdir(parents=True, exist_ok=True)
        new = {**self.state, **changes}
        temp = self.file.with_suffix(".part")
        temp.write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(self.file)
        self.state = new

    def view(self):
        return {**self.state, "venues": list(VENUE_GATE), "max_upload_mb": MAX_UPLOAD // (1024 * 1024)}

    def set_staff(self, day, count):
        schedule = self.state.get("staffing", {})
        key = day.isoformat()
        if schedule.get(key) != count:
            self.save(staffing={**schedule, key: count}, revision=self.state["revision"] + 1)

    def add_event(self, event, now):
        name = event.name.strip()
        start, end = kst(event.start), kst(event.end)
        if not name or event.venue not in VENUE_GATE:
            raise ValueError("행사명과 올림픽공원 내 공연장을 확인하세요.")
        if start <= now or end <= start:
            raise ValueError("시작은 현재보다 이후로, 종료는 시작보다 늦게 입력하세요.")
        if end - start > timedelta(days=1):
            raise ValueError("한 회차가 24시간을 넘을 수 없습니다. 여러 날 공연은 회차별로 등록하세요.")
        events = self.state["events"]
        previous = next((row for row in events if row["venue"] == event.venue and kst(row["start"]) == start), None)
        row = {"id": previous["id"] if previous else "staff-" + uuid4().hex, "name": name, "venue": event.venue,
               "start": start.isoformat(), "end": end.isoformat(), "audience": event.audience,
               "published_at": kst(now).floor("15min").isoformat(), "updated_at": now.isoformat()}
        self.save(events=[item for item in events if item is not previous] + [row], revision=self.state["revision"] + 1)
        return row

    def stage_history(self, content, known_days, now):
        if not content:
            raise ValueError("CSV 파일을 선택하세요.")
        try:
            raw = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                raw = content.decode("cp949")
            except UnicodeDecodeError as exc:
                raise ValueError("UTF-8 또는 한글 Excel CSV 파일을 사용하세요.") from exc
        reader = csv.DictReader(io.StringIO(raw, newline=""))
        columns = set(reader.fieldnames or [])
        parse = row_parser(columns, "입출차 파일")
        rows, days = [], set()
        for position, row in enumerate(reader, start=2):
            values = parse(row)
            try:
                ingate, intime, outgate, outtime = values
                entry = local_datetime(intime)
                exit_at = local_datetime(outtime) if outtime else None
                if ingate is None or not ingate.strip() or (exit_at is not None and (not outgate or exit_at < entry)):
                    raise ValueError
                if entry.date() >= now.date() or (exit_at is not None and kst(exit_at) > now):
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{position}행 입출차 시각 또는 출입구를 확인하세요. 입차는 어제까지의 완료된 날짜여야 합니다.") from exc
            days.add(entry.date())
            rows.append(dict(zip(STANDARD_FIELDS, (gate(ingate), entry.isoformat(sep=" "), gate(outgate) if outgate else "",
                                                   exit_at.isoformat(sep=" ") if exit_at else ""))))
        if not rows:
            raise ValueError("파일에 입출차 기록이 없습니다.")
        if overlap := sorted(days & known_days):
            sample = ", ".join(day.isoformat() for day in overlap[:4])
            raise ValueError(f"이미 반영된 날짜가 있습니다 ({sample}). 기존 자료와 겹치지 않는 날짜만 올려 주세요.")
        name = f"parking-{uuid4().hex}.csv"
        write_csv(self.folder / name, STANDARD_FIELDS, rows)
        job = {"file": name, "rows": len(rows), "days": len(days), "start": min(days).isoformat(),
               "end": max(days).isoformat(), "state": "training", "uploaded_at": now.isoformat()}
        self.save(job=job)
        return job

    def complete(self, job):
        applied = {**job, "state": "applied", "finished_at": datetime.now(SEOUL).isoformat()}
        self.save(history=[*self.state["history"], applied], job=applied, revision=self.state["revision"] + 1)

    def failed(self, job, message):
        self.save(job={**job, "state": "failed", "error": message, "finished_at": datetime.now(SEOUL).isoformat()})
