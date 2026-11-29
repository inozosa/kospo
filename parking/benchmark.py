"""Capture the published official outlook alongside our forecasts before scoring."""
import re
from datetime import datetime
from urllib.parse import urlencode

import numpy as np
from bs4 import BeautifulSoup

from .aggregate import CAPACITY, HORIZONS, STEP
from .data import kst
from .sources import request

OFFICIAL_URL = "https://www.ksponco.or.kr/online/main/parking.do"


def official_outlook(day=None):
    url = OFFICIAL_URL + ("?" + urlencode({"selectdate": day}) if day else "")
    with request(url, timeout=10) as response:
        page = BeautifulSoup(response.read(), "html.parser", from_encoding="utf-8")
    heading = page.select_one("form#frm") or page
    capacity_match = re.search(r"/\s*([\d,]+)\s*대\s*가능", heading.get_text(" ", strip=True))
    capacity = int(capacity_match[1].replace(",", "")) if capacity_match else None
    result = {}
    if not capacity:
        return result
    for row in heading.select("table tr"):
        cells = [cell.get_text(" ", strip=True) for cell in row.select("th,td")]
        if len(cells) != 2 or not re.fullmatch(r"\d+(\.\d+)?\s*%", cells[1]):
            continue
        label = " ".join(cells[0].split())
        try:
            timestamp = kst(datetime.fromisoformat(label))
        except ValueError:
            continue
        if day is not None and timestamp.date() != day:
            continue
        share = float(cells[1].rstrip("%"))
        result[timestamp] = (share, capacity, round(share * capacity / 100))
    return result


def capture(model, store, now, official):
    estimate = model.forecast(store.recent_live(now), now)
    if estimate is None:
        return 0
    anchor = kst(estimate["anchor"])
    points = {kst(row["at"]): row["total"] for row in estimate["rows"]}
    distances = [0, *HORIZONS]
    series = [estimate["starting_total"], *(row["total"] for row in estimate["rows"])]
    rows = []
    for target in sorted(official.keys() | points.keys()):
        interval = (target - anchor).total_seconds() / 60
        if not target > now or interval < 15 or interval > max(HORIZONS):
            continue
        share, capacity, official_total = official.get(target, (None, CAPACITY, None))
        own = points.get(target)
        if own is None:
            own = round(float(np.interp(interval, distances, series)))
        rows.append((kst(now).floor(STEP), now, anchor, target, int(own), estimate["starting_total"],
                     share, capacity, official_total))
    store.record_comparison(rows)
    return len(rows)


def paired_scores(rows):
    """Use common actuals, taking at most one capture per target for each lead."""
    scores = []
    for horizon in HORIZONS:
        matched = {}
        for row in rows:
            if row["observed"] is None or row["official_total"] is None:
                continue
            distance = abs((row["target_at"] - row["captured_at"]).total_seconds() / 60 - horizon)
            if distance > 8:
                continue
            current = matched.get(row["target_at"])
            if current is None or distance < current[0]:
                matched[row["target_at"]] = (distance, row)
        samples = [row for _, row in matched.values()]
        item = {"horizon_minutes": horizon, "samples": len(samples)}
        for column in ("our_total", "official_total", "persistence"):
            errors = [abs(row[column] - row["observed"]) for row in samples]
            item[column] = round(sum(errors) / len(errors), 1) if errors else None
        scores.append(item)
    return scores
