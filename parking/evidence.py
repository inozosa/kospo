import pandas as pd

from .data import RAW, optional_csv
from .events import venue_name

FACILITIES_URL = "https://www.ksponco.or.kr/olympicpark/parkingInfo?mid=a20111000000"
FACILITIES = (
    ("P4", "올림픽 수영장", 117, "북2문"),
    ("P5", "KSPO DOME", 176, "북2문"),
    ("P6", "티켓링크 라이브 아레나", 167, "남2문"),
    ("P7", "우리금융아트홀", 137, "남2문"),
    ("P2·올림픽홀 지하", "올림픽홀", 320, "동2문"),
    ("P11", "올림픽테니스경기장", 190, "동2문"),
    ("P1", "K-아트홀", 562, "동2문·남2문 (P1B·P1A)"),
)


def evidence(root=RAW, year=2025):
    monthly = optional_csv("monthly_parking.csv", ["연도", "월", "주차장소", "주차대수"], root)
    monthly = monthly[monthly["주차장소"].str.strip() == "올림픽공원"] if not monthly.empty else monthly
    monthly_rows = []
    for record_year, month, _, volume in monthly[["연도", "월", "주차장소", "주차대수"]].itertuples(index=False, name=None):
        number = int(str(month).strip().removesuffix("월"))
        if 1 <= number <= 12:
            monthly_rows.append({"year": int(record_year), "month": number, "vehicles": int(str(volume).replace(",", ""))})
    monthly_rows.sort(key=lambda item: (item["year"], item["month"]))

    july = optional_csv("parking_july_2024.csv", ["입차일시", "출차일시"], root)
    july_summary = None
    if not july.empty:
        entry = pd.to_datetime(july["입차일시"], format="mixed", errors="coerce")
        days = entry.dt.normalize().value_counts().sort_index()
        by_group = days.groupby(days.index.dayofweek >= 5).mean()
        july_summary = {"records": int(len(july)), "date_count": int(len(days)),
                        "weekday_average": round(float(by_group[False]), 1) if False in by_group.index else None,
                        "weekend_average": round(float(by_group[True]), 1) if True in by_group.index else None,
                        "days": [{"date": str(day.date()), "entries": int(count)} for day, count in days.items()]}

    grades = optional_csv("congestion.csv", ["등록일", "주차구역", "혼잡도"], root)
    zone_counts = []
    for zone, rows in grades.groupby("주차구역"):
        counts = rows["혼잡도"].value_counts()
        zone_counts.append({"zone": zone, "clear": int(counts.get("원활", 0)),
                            "busy": int(counts.get("혼잡", 0)), "full": int(counts.get("만차", 0))})
    rental = optional_csv("rental.csv", ["FCLTY_NM", "RENTLSPCE_BEGIN_DE", "REQST_EVENT_NMPR_CO", "EXCCLC_EVENT_NMPR_CO"], root)
    rental_rows = []
    if not rental.empty:
        starts = pd.to_datetime(rental["RENTLSPCE_BEGIN_DE"], format="%Y%m%d", errors="coerce")
        rental = rental.loc[starts.dt.year == year].copy()
        rental["venue"] = rental["FCLTY_NM"].map(venue_name)
        for venue, rows in rental.groupby("venue"):
            audience = {}
            for field, column in (("requested", "REQST_EVENT_NMPR_CO"), ("settled", "EXCCLC_EVENT_NMPR_CO")):
                values = pd.to_numeric(rows[column], errors="coerce")
                values = values[values > 0]
                audience[field] = int(round(values.median())) if len(values) else None
                audience[f"{field}_count"] = len(values)
            rental_rows.append({"venue": venue, "records": len(rows), **audience})
        rental_rows.sort(key=lambda row: (-row["records"], row["venue"]))
    return {"monthly": monthly_rows, "july": july_summary, "congestion_zones": zone_counts, "rental": rental_rows,
            "facilities": [{"zone": zone, "venue": venue, "capacity": capacity, "gate": gate}
                           for zone, venue, capacity, gate in FACILITIES],
            "facility_source": FACILITIES_URL}
