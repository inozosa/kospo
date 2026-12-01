"""공연 변수.

* 학습 기간(2025): 한국체육산업개발 연계 데이터(API_CPM_009)의 시간별 공연명·관람객 수.
* 예측 기간: 한국체육산업개발 공식 공연 캘린더의 공연장·회차 시각. 관람객 수는 같은 공연 또는
  같은 공연장의 2025년 연계 데이터 실적으로 추정한다.

연계 데이터는 공연 시작 1시간 전부터 약 5시간을 공연 시간대로 표시한다. 캘린더 회차도 같은
규칙으로 시간대를 만들고, 오프셋과 길이는 두 자료를 맞춰 본 결과로 다시 추정한다.
"""
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

import numpy as np
import pandas as pd

from .data import KST, MAIN_GATES, RAW, encoding, kst

WEEKDAYS = "월화수목금토일"
# 공식 주차 안내의 '가장 가까운 입구' 첫 번째 항목.
# 티켓링크 라이브 아레나는 공식 주차구역 P6(남2문)이고, 2025년 실적에서도 관람객 천 명당 일 최대 잔류가
# 남2문 +18.6대 · 동2문 +13.7대로 남2문이 더 크게 늘었다.
VENUE_GATE = {
    "KSPO DOME": "북2문", "티켓링크 라이브 아레나": "남2문", "올림픽홀": "동2문",
    "우리금융아트홀": "남2문", "K-아트홀": "남2문", "88잔디마당": "남2문", "뮤즈라이브": "동2문",
    "88호수수변무대": "남2문", "공원 일대": None,
}
# 공원 전체에서 열리는 행사(축제 등)는 특정 출입구가 없다. 2025년 실적에서 세 주요 출입구 모두
# 관람객 천 명당 +18~23대 늘었으므로 세 출입구의 인근 관람객에 모두 넣는다.
PARK_WIDE = {"공원 일대"}


def near_gates(venue):
    """공연장 관람객을 '인근 공연장 관람객' 변수로 받을 출입구."""
    if venue in PARK_WIDE:
        return MAIN_GATES
    gate = VENUE_GATE.get(venue)
    return (gate,) if gate else ()
VENUE_KEYS = (
    ("KSPO DOME", ("DOME", "체조")), ("티켓링크 라이브 아레나", ("핸드볼", "티켓링크")),
    ("올림픽홀", ("올림픽홀",)), ("우리금융아트홀", ("우리금융",)), ("K-아트홀", ("K-아트홀", "태권도")),
    ("88잔디마당", ("잔디",)), ("뮤즈라이브", ("뮤즈라이브",)), ("88호수수변무대", ("수변",)),
)
TOKEN = re.compile(
    r"(?P<date>(?:(?P<year>\d{4})\s*년\s*)?(?P<month>\d{1,2})\s*월\s*(?P<day>\d{1,2})\s*일(?:\s*\(\s*[월화수목금토일]\s*\))?)"
    r"|(?P<tail>[~/]\s*(?P<tailday>\d{1,2})\s*일(?:\s*\(\s*[월화수목금토일]\s*\))?)"
    r"|(?P<time>(?P<h1>\d{1,2})\s*:\s*(?P<m1>\d{2})\s*(?P<ap1>AM|PM|am|pm)?"
    r"|(?P<h2>\d{1,2})\s*(?P<ap2>AM|PM|am|pm)"
    r"|(?P<h3>\d{1,2})\s*시(?:\s*(?P<m3>\d{1,2})\s*분|\s*(?P<half>반))?)"
    r"|(?P<meridiem>오전|오후|낮|저녁|밤)"
    r"|(?P<weekday>(?<![가-힣\d])(?:평일|주말|[월화수목금토일](?:요일)?(?:\s*[,·~\-]\s*[월화수목금토일](?:요일)?)*)(?![가-힣]))"
)
LINKED_OFFSET_HOURS = -1
LINKED_BLOCK_HOURS = 5
FALLBACK_START = {False: (19, 30), True: (17, 0)}


def venue_name(text):
    text = str(text or "")
    found = [name for name, keys in VENUE_KEYS if any(key in text for key in keys)]
    if len(found) > 1:
        return "공원 일대"
    return found[0] if found else ("공원 일대" if "올림픽공원" in text else text.strip())


def norm(text):
    return re.sub(r"[\s\W_]+", "", str(text or "")).lower()


def weekday_set(token):
    if token == "평일":
        return set(range(5))
    if token == "주말":
        return {5, 6}
    chars = [WEEKDAYS.index(char) for char in re.sub("요일", "", token) if char in WEEKDAYS]
    if "~" in token or "-" in token:
        if len(chars) == 2:
            start, end = chars
            return {i % 7 for i in range(start, start + (end - start) % 7 + 1)}
    return set(chars)


def to_clock(match, meridiem):
    if match["h1"] is not None:
        hour, minute, ampm = int(match["h1"]), int(match["m1"]), match["ap1"]
    elif match["h2"] is not None:
        hour, minute, ampm = int(match["h2"]), 0, match["ap2"]
    else:
        hour = int(match["h3"])
        minute = 30 if match["half"] else int(match["m3"] or 0)
        ampm = None
    if ampm:
        ampm = ampm.upper()
        if ampm == "PM" and hour < 12:
            hour += 12
        if ampm == "AM" and hour == 12:
            hour = 0
    elif meridiem in ("오후", "저녁", "밤") and hour < 12:
        hour += 12
    elif meridiem is None and 1 <= hour <= 9:
        hour += 12   # 공연이 오전 1~9시에 시작하는 경우는 드물다.
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def sessions(text, first_day, last_day):
    """캘린더 시간 문구를 날짜별 시작 시각으로 바꾼다. 해석하지 못하면 빈 dict."""
    text = str(text or "").replace("：", ":").replace("∼", "~").replace("～", "~")
    explicit, weekly, general = defaultdict(list), defaultdict(list), []
    context, meridiem, last_date = None, None, None
    for match in TOKEN.finditer(text):
        if match["date"]:
            year = int(match["year"]) if match["year"] else first_day.year
            try:
                day = date(year, int(match["month"]), int(match["day"]))
            except ValueError:
                continue
            if not match["year"] and day < first_day - timedelta(days=60):
                day = day.replace(year=year + 1)
            context, meridiem, last_date = ("date", day), None, day
        elif match["tail"]:
            if last_date:
                try:
                    context, meridiem = ("date", last_date.replace(day=int(match["tailday"]))), None
                except ValueError:
                    pass
        elif match["weekday"]:
            context, meridiem = ("weekday", frozenset(weekday_set(match["weekday"]))), None
        elif match["meridiem"]:
            meridiem = match["meridiem"]
        elif match["time"]:
            clock = to_clock(match, meridiem)
            if clock is None:
                continue
            if context and context[0] == "date":
                explicit[context[1]].append(clock)
            elif context and context[0] == "weekday":
                for weekday in context[1]:
                    weekly[weekday].append(clock)
            else:
                general.append(clock)
    result = {}
    day = first_day
    while day <= last_day:
        clocks = explicit.get(day) or weekly.get(day.weekday())
        if not clocks and not weekly and not explicit:
            clocks = general
        if clocks:
            result[day] = sorted(set(clocks))
        day += timedelta(days=1)
    return result


def blocks(hours):
    """시간별 공연 표시(True)의 연속 구간을 (시작, 종료) 목록으로 돌려준다."""
    spans, start, previous = [], None, None
    for stamp in hours:
        if start is None:
            start = stamp
        elif stamp - previous != pd.Timedelta(hours=1):
            spans.append((start, previous + pd.Timedelta(hours=1)))
            start = stamp
        previous = stamp
    if start is not None:
        spans.append((start, previous + pd.Timedelta(hours=1)))
    return spans


class EventBook:
    def __init__(self, root=RAW, holidays=None):
        self.holidays = holidays or {}
        self.staff_events = ()
        self.calendar = self._calendar(root)
        self.linked = self._linked(root)
        self.linked_hours = set(self.linked.index)
        self._match_shows()
        self.hourly = self._hourly()

    # ----- 원천 자료 -----
    @staticmethod
    def _calendar(root):
        path = root / "events_public.csv"
        if not path.exists():
            return pd.DataFrame(columns=["event_id", "name", "venue", "raw_venue", "first_day", "last_day", "time_text", "url",
                                         "published_at"])
        frame = pd.read_csv(path, encoding=encoding(path), dtype=str).fillna("")
        frame["raw_venue"] = frame["venue"]
        frame["venue"] = frame["venue"].map(venue_name)
        frame["first_day"] = pd.to_datetime(frame["first_day"]).dt.date
        frame["last_day"] = pd.to_datetime(frame["last_day"]).dt.date
        published = frame.get("published_at", pd.Series("", index=frame.index))
        fallback = pd.Timestamp(path.stat().st_mtime, unit="s", tz="UTC").tz_convert(KST)
        frame["published_at"] = pd.to_datetime(published, format="mixed", errors="coerce").dt.tz_localize(KST).fillna(fallback)
        return frame

    @staticmethod
    def _linked(root):
        path = root / "linked_2025.csv"
        if not path.exists():
            return pd.DataFrame(columns=["performances", "performance_count", "audience", "names"])
        frame = pd.read_csv(path, encoding=encoding(path), dtype={"performances": str}).fillna({"performances": ""})
        frame.index = pd.DatetimeIndex(pd.to_datetime(frame.pop("timestamp"))).tz_localize(KST)
        frame = frame[~frame.index.duplicated(keep="last")].sort_index()
        frame["names"] = [[name for name in value.split(" | ") if name] for value in frame["performances"]]
        return frame

    # ----- 연계 데이터 공연명 ↔ 캘린더 공연장 -----
    def _match_shows(self):
        self.show_venue, self.show_event, audience = {}, {}, defaultdict(list)
        calendar = self.calendar
        observations = {}
        for stamp, row in self.linked[self.linked["performance_count"] > 0].iterrows():
            day = stamp.date()
            active = calendar[(calendar["first_day"] <= day) & (calendar["last_day"] >= day)]
            for name in row["names"]:
                key = norm(name)
                if row["performance_count"] == 1:
                    audience[key].append(int(row["audience"]))
                if key not in self.show_venue and not active.empty:
                    scores = [(SequenceMatcher(None, key, norm(other)).ratio(), index)
                              for index, other in zip(active.index, active["name"])]
                    score, index = max(scores)
                    if score >= 0.45 or norm(active.at[index, "name"]).startswith(key[:8]):
                        self.show_venue[key] = active.at[index, "venue"]
                        self.show_event[key] = active.at[index, "event_id"]
                if row["audience"] > 0:
                    estimate = int(row["audience"]) / row["performance_count"]
                    observations.setdefault((day, key), (self.show_venue.get(key), estimate))
        self.audience_history = tuple((day, key, venue, count) for (day, key), (venue, count) in observations.items())
        self.show_audience = {key: float(np.median(values)) for key, values in audience.items()}
        for key in {norm(name) for names in self.linked["names"] for name in names} - set(self.show_audience):
            rows = self.linked[[key in map(norm, names) for names in self.linked["names"]]]
            if not rows.empty:
                self.show_audience[key] = float((rows["audience"] / rows["performance_count"]).median())
        by_venue = defaultdict(list)
        for key, venue in self.show_venue.items():
            if key in self.show_audience:
                by_venue[venue].append(self.show_audience[key])
        self.venue_audience = {venue: float(np.median(values)) for venue, values in by_venue.items()}
        self.default_audience = float(np.median(list(self.show_audience.values()))) if self.show_audience else 0.0
        self._calibrate()

    def _calibrate(self):
        offsets, lengths = Counter(), Counter()
        for key, event_id in self.show_event.items():
            row = self.calendar[self.calendar["event_id"] == event_id].iloc[0]
            plan = sessions(row["time_text"], row["first_day"], row["last_day"])
            for day, clocks in plan.items():
                hours = [stamp for stamp in self.linked.index[self.linked.index.date == day]
                         if key in map(norm, self.linked.at[stamp, "names"])]
                if hours and len(clocks) == 1:
                    first = hours[0].hour - clocks[0][0]
                    offsets[first] += 1
                    lengths[len(hours)] += 1
        self.offset_hours = offsets.most_common(1)[0][0] if offsets else LINKED_OFFSET_HOURS
        self.block_hours = lengths.most_common(1)[0][0] if lengths else LINKED_BLOCK_HOURS
        self.calibration = {"matched_show_days": int(sum(offsets.values())), "offset_hours": int(self.offset_hours),
                            "block_hours": int(self.block_hours)}

    # ----- 캘린더 회차 -----
    def calendar_sessions(self, first_day, last_day, issued=None):
        rows = []
        calendar = self.calendar[(self.calendar["first_day"] <= last_day) & (self.calendar["last_day"] >= first_day)]
        show_audience, venue_audience, default_audience = self.show_audience, self.venue_audience, self.default_audience
        if issued is not None and not calendar.empty:
            calendar = calendar[calendar["published_at"] <= issued]
            previous_shows, previous_venues, counts = defaultdict(list), defaultdict(list), []
            for day, key, venue, count in self.audience_history:
                if day < issued.date():
                    previous_shows[key].append(count)
                    if venue:
                        previous_venues[venue].append(count)
                    counts.append(count)
            show_audience = {key: np.median(values) for key, values in previous_shows.items()}
            venue_audience = {key: np.median(values) for key, values in previous_venues.items()}
            default_audience = np.median(counts) if counts else 0
        for event in calendar.itertuples(index=False):
            plan = sessions(event.time_text, event.first_day, event.last_day)
            parsed = bool(plan)
            if not plan and (event.last_day - event.first_day).days <= 7:
                plan = {}
                day = event.first_day
                while day <= event.last_day:
                    plan[day] = [FALLBACK_START[day.weekday() >= 5 or day.isoformat() in self.holidays]]
                    day += timedelta(days=1)
            key = norm(event.name)
            audience = show_audience.get(key) or venue_audience.get(event.venue) or default_audience
            for day, clocks in plan.items():
                if not (first_day <= day <= last_day):
                    continue
                for hour, minute in clocks:
                    start = pd.Timestamp(datetime(day.year, day.month, day.day, hour, minute)).tz_localize(KST)
                    rows.append({"event_id": event.event_id, "name": event.name, "venue": event.venue,
                                 "gate": VENUE_GATE.get(event.venue), "start": start, "audience": round(audience),
                                 "end": start + pd.Timedelta(hours=3), "end_estimated": True,
                                 "staff_audience": False, "time_parsed": parsed, "url": event.url})
        staff_rows = []
        for item in getattr(self, "staff_events", ()):
            start = kst(item["start"])
            if not first_day <= start.date() <= last_day or (issued is not None and kst(item["published_at"]) > issued):
                continue
            supplied = item["audience"] is not None
            audience = item["audience"] if supplied else round(show_audience.get(norm(item["name"]))
                                                              or venue_audience.get(item["venue"]) or default_audience)
            staff_rows.append({"event_id": item["id"], "name": item["name"], "venue": item["venue"],
                               "gate": VENUE_GATE.get(item["venue"]), "start": start, "end": kst(item["end"]),
                               "end_estimated": False, "audience": audience, "staff_audience": supplied,
                               "time_parsed": True, "url": None})
        replaced = {(item["venue"], item["start"]) for item in staff_rows}
        rows = [item for item in rows if (item["venue"], item["start"]) not in replaced]
        return pd.DataFrame(rows + staff_rows, columns=["event_id", "name", "venue", "gate", "start",
                            "end", "end_estimated", "audience", "staff_audience", "time_parsed", "url"])

    # ----- 시간별 공연 표 -----
    def _hourly(self):
        records = {}
        for stamp, row in self.linked.iterrows():
            entry = {"count": int(row["performance_count"]), "audience": float(row["audience"]), "source": "linked",
                     "names": list(row["names"]), "gates": defaultdict(float)}
            for name in row["names"]:
                share = self.show_audience.get(norm(name), row["audience"] / max(row["performance_count"], 1))
                for gate in near_gates(self.show_venue.get(norm(name))):
                    entry["gates"][gate] += share
            records[stamp] = entry
        if not self.calendar.empty:
            first = min(self.calendar["first_day"])
            last = max(self.calendar["last_day"])
            for item in self.calendar_sessions(first, last).itertuples(index=False):
                for offset in range(self.block_hours):
                    stamp = item.start.floor("h") + pd.Timedelta(hours=self.offset_hours + offset)
                    if stamp in self.linked_hours:
                        continue
                    entry = records.setdefault(stamp, {"count": 0, "audience": 0.0, "source": "calendar",
                                                       "names": [], "gates": defaultdict(float)})
                    if entry["source"] != "calendar" or item.name in entry["names"]:
                        continue
                    entry["count"] += 1
                    entry["audience"] += item.audience
                    entry["names"].append(item.name)
                    for gate in near_gates(item.venue):
                        entry["gates"][gate] += item.audience
        if not records:
            return pd.DataFrame(columns=["count", "audience", "source", "names", "gates"])
        frame = pd.DataFrame.from_dict(records, orient="index").sort_index()
        frame.index = pd.DatetimeIndex(frame.index)
        return frame

    # ----- 모델 입력 -----
    def features(self, index, gates, issued=None):
        hours = index.floor("h")
        first, last = index.min().floor("D"), index.max().ceil("D") + pd.Timedelta(days=1)
        hourly = self.hourly
        spans = None
        if issued is not None:
            planned = self.calendar_sessions((first - pd.Timedelta(days=1)).date(), last.date(), issued)
            hourly = pd.DataFrame(columns=["count", "audience", "gates"])
            if not planned.empty:
                span_hours = defaultdict(lambda: {"count": 0, "audience": 0.0, "gates": defaultdict(float)})
                spans = []
                for item in planned.itertuples(index=False):
                    spans.append((item.start, item.end))
                    first_hour = item.start.floor("h") + pd.Timedelta(hours=self.offset_hours)
                    stop_hour = (first_hour + pd.Timedelta(hours=self.block_hours) if item.end_estimated
                                 else item.end.ceil("h") + pd.Timedelta(hours=1))
                    for hour in pd.date_range(first_hour, stop_hour, freq="h", inclusive="left"):
                        row = span_hours[hour]
                        row["count"] += 1
                        row["audience"] += item.audience
                        for gate in near_gates(item.venue):
                            row["gates"][gate] += item.audience
                hourly = pd.DataFrame.from_dict(span_hours, orient="index")
        table = hourly.reindex(hours)
        count = table["count"].fillna(0).to_numpy(dtype=float)
        audience = table["audience"].fillna(0).to_numpy(dtype=float)
        frame = pd.DataFrame({"event_count": count, "event_audience": audience}, index=index)
        days = pd.Index(index.date)
        frame["event_day_audience"] = pd.Series(audience, index=index).groupby(days).transform("max").to_numpy()
        if spans is None:
            active = hourly.index[hourly["count"] > 0] if not hourly.empty else pd.DatetimeIndex([], tz=KST)
            spans = blocks(active[(active >= first - pd.Timedelta(hours=12)) & (active < last)])
        times = index.as_unit("ns").asi8
        until_next, since_last = np.full(len(index), 12.0), np.full(len(index), 12.0)
        for start, end in spans:
            until = (start.as_unit("ns").value - times) / 3.6e12
            since = (times - end.as_unit("ns").value) / 3.6e12
            take = (until >= 0) & (until < until_next)
            until_next[take] = until[take]
            take = (since >= 0) & (since < since_last)
            since_last[take] = since[take]
        frame["event_in_hours"] = until_next
        frame["event_ended_hours"] = since_last
        near = {}
        gate_table = table["gates"]
        for gate in gates:
            near[gate] = np.array([value.get(gate, 0.0) if isinstance(value, dict) else 0.0 for value in gate_table])
        return frame, near

    def day_events(self, first_day, last_day, issued=None):
        """화면 표시용 공연 목록. 연계 데이터 기간은 실적, 이후는 캘린더 회차와 추정 관람객."""
        shown = []
        sessions_frame = self.calendar_sessions(first_day, last_day, issued)
        for item in sessions_frame.itertuples(index=False):
            stamp = item.start.floor("h") + pd.Timedelta(hours=self.offset_hours)
            observed = stamp in self.linked_hours
            shown.append({"name": item.name, "venue": item.venue, "gate": item.gate if pd.notna(item.gate) else None,
                          "start": item.start.isoformat(),
                          "end": item.end.isoformat(), "end_estimated": bool(item.end_estimated),
                          "audience": int(item.audience) if item.audience or item.staff_audience else None,
                          "audience_source": "담당자 입력" if item.staff_audience else "2025 실적 기반 추정" if item.audience else "관람객 자료 없음",
                          "time_parsed": bool(item.time_parsed), "url": item.url if pd.notna(item.url) else None,
                          "observed_period": observed})
        if issued is None and not shown and not self.linked.empty:
            day = first_day
            while day <= last_day:
                rows = self.linked[(self.linked.index.date == day) & (self.linked["performance_count"] > 0)]
                for start, end in blocks(rows.index):
                    names = sorted({name for names in rows.loc[start:end - pd.Timedelta(minutes=1), "names"] for name in names})
                    shown.append({"name": ", ".join(names), "venue": "연계 데이터", "gate": None,
                                  "start": (start - pd.Timedelta(hours=self.offset_hours)).isoformat(),
                                  "audience": int(rows.loc[start:end - pd.Timedelta(minutes=1), "audience"].max()),
                                  "audience_source": "연계 데이터 실적", "time_parsed": False, "url": None,
                                  "observed_period": True})
                day += timedelta(days=1)
        return sorted(shown, key=lambda item: item["start"])

    def summary(self):
        linked = self.linked
        return {"linked_hours": int(len(linked)),
                "linked_days": int(len(set(linked.index.date))) if not linked.empty else 0,
                "linked_event_days": int(len(set(linked.index[linked["performance_count"] > 0].date))) if not linked.empty else 0,
                "calendar_events": int(len(self.calendar)), "matched_shows": len(self.show_venue),
                "venue_audience": {venue: round(value) for venue, value in sorted(self.venue_audience.items())},
                "calibration": self.calibration}
