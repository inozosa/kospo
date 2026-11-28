import pandas as pd

from .data import RAW, optional_csv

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


def evidence(root=RAW):
    monthly = optional_csv("monthly_parking.csv", ["연도", "월", "주차장소", "주차대수"], root)
    monthly = monthly[monthly["주차장소"].str.strip() == "올림픽공원"] if not monthly.empty else monthly
    monthly_rows = []
    for year, month, _, volume in monthly[["연도", "월", "주차장소", "주차대수"]].itertuples(index=False, name=None):
        number = int(str(month).strip().removesuffix("월"))
        if 1 <= number <= 12:
            monthly_rows.append({"year": int(year), "month": number, "vehicles": int(str(volume).replace(",", ""))})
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
    return {"monthly": monthly_rows, "july": july_summary, "congestion_zones": zone_counts,
            "facilities": [{"zone": zone, "venue": venue, "capacity": capacity, "gate": gate}
                           for zone, venue, capacity, gate in FACILITIES],
            "facility_source": FACILITIES_URL}
