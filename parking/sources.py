import argparse
import csv
import html
import json
import os
import re
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from .data import DESCRIPTION, RAW, ROOT

SEOUL = timezone(timedelta(hours=9))
BULK_PAGE = "https://www.culture.go.kr/data/filedat/filedatDtl.do?fileDataNo=00000000000000000479&category=H&dataType=BATCH"
LIVE_URL = "https://www.ksponco.or.kr/online/main/parkingorsApi.do?apiKey=PARKING21803504"
PUBLIC_PORTAL = "https://www.data.go.kr"
EVENTS_ROOT = "https://www.ksponco.or.kr/olympicpark/eventInfo"
EVENTS_LIST = f"{EVENTS_ROOT}/eventInfoList?mid=a20301010100"
EVENT_COLUMNS = ("event_id", "name", "venue", "first_day", "last_day", "time_text", "url")
# 문화공공데이터광장(KCISA)에 한국체육산업개발이 개방한 API. 호출 한도는 5초당 1회.
KCISA = "https://api.kcisa.kr/openapi"
KCISA_INOUT = "API_CPM_008"     # 올림픽공원 2025 입출차정보 (공공데이터포털 15159093)
KCISA_LINKED = "API_CPM_009"    # 2025 차량입출차·공연·날씨 연계 데이터 (15164822)
KCISA_GAP = 5.4
INOUT_PAGES = RAW / "kcisa_inout_pages"
INOUT_COLUMNS = ("local_id", "entry_gate", "entry_at", "exit_gate", "exit_at")
LINKED_COLUMNS = ("timestamp", "performances", "performance_count", "audience")
_last_call = [0.0]
_call_lock = threading.Lock()


def setting(name):
    if value := os.getenv(name):
        return value
    dotenv = ROOT / ".env"
    if dotenv.exists():
        for line in dotenv.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name:
                return value.strip().strip("'").strip('"')
    return None


def request(url, timeout=15):
    return urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=timeout)


def write_csv(path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8-sig", newline="", dir=path.parent, delete=False) as temp:
        writer = csv.DictWriter(temp, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    try:
        path.with_name(os.path.basename(temp.name)).replace(path)
    finally:
        path.with_name(os.path.basename(temp.name)).unlink(missing_ok=True)


def download_bulk(destination):
    if destination.exists():
        raise ValueError(f"{destination.name}이 이미 있습니다. 다른 --output 경로를 지정하세요.")
    with request(BULK_PAGE) as response:
        page = response.read().decode()
    match = re.search(r"fnFileDwld\('(https://big\.kcisa\.kr/[^']+)'", page)
    if not match:
        raise ValueError("공식 페이지에서 CSV 다운로드 링크를 찾지 못했습니다.")
    target = urlsplit(html.unescape(match[1]))
    link = urlunsplit(target._replace(query=urlencode(parse_qsl(target.query))))
    temporary = destination.with_suffix(".part")
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with request(link, timeout=45) as response, temporary.open("wb") as out:
            header = response.read(512)
            if b"ISSUED_DATE,DESCRIPTION" not in header:
                raise ValueError("공식 파일이 예상한 CSV 형식과 다릅니다.")
            out.write(header)
            shutil.copyfileobj(response, out, length=1024 * 1024)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def kcisa_page(api, key, page, rows):
    url = f"{KCISA}/{api}/request?" + urlencode({"serviceKey": key, "numOfRows": rows, "pageNo": page})
    for attempt in range(20):
        # 호출 시작 간격을 프로세스 전체에서 KCISA_GAP초 이상으로 유지한다 (응답 대기는 겹칠 수 있음).
        with _call_lock:
            delay = _last_call[0] + KCISA_GAP - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            _last_call[0] = time.monotonic() + KCISA_GAP * min(attempt, 4)
        try:
            with urlopen(Request(url, headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"}),
                         timeout=300) as response:
                data = json.load(response)
        except HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504):
                continue
            raise
        except (URLError, TimeoutError, ConnectionError, json.JSONDecodeError):
            continue
        if "response" not in data:
            continue
        header = data["response"]["header"]
        if header.get("resultCode") != "0000":
            raise ValueError(f"KCISA {api} 응답 코드 {header.get('resultCode')}: {header.get('resultMsg')}")
        body = data["response"]["body"]
        items = (body.get("items") or {}).get("item") or []
        return [items] if isinstance(items, dict) else items, int(body["totalCount"])
    raise ValueError(f"KCISA {api} {page}페이지를 받지 못했습니다.")


def download_inout(key, pages=INOUT_PAGES, rows=10000, workers=3, passes=2):
    """2025 입출차 전체를 페이지별 CSV로 받는다. 중단되면 받은 페이지를 건너뛰고 이어 받는다.

    뒤쪽 페이지일수록 응답이 느려(페이지당 1분 안팎) 호출 시작 간격은 지키면서 요청을 겹쳐 보낸다.
    실패한 페이지는 다음 회차에서 다시 받는다."""
    pages.mkdir(parents=True, exist_ok=True)
    _, total = kcisa_page(KCISA_INOUT, key, 1, 1)
    count = -(-total // rows)

    def fetch(page):
        try:
            fetch_inout_page(key, pages, page, rows, count)
        except (ValueError, OSError) as exc:
            print(f"입출차 {page}페이지 재시도 예정: {exc}", flush=True)

    for _ in range(passes):
        missing = [page for page in range(1, count + 1) if not (pages / f"p{page:04}.csv").is_file()]
        if not missing:
            break
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(fetch, missing))
    missing = [page for page in range(1, count + 1) if not (pages / f"p{page:04}.csv").is_file()]
    return total, missing


def fetch_inout_page(key, pages, page, rows, count):
    target = pages / f"p{page:04}.csv"
    items, _ = kcisa_page(KCISA_INOUT, key, page, rows)
    records = []
    for item in items:
        match = DESCRIPTION.search(item.get("DESCRIPTION") or "")
        ingate, intime, outgate, outtime = match.groups() if match else ("", item.get("ISSUED_DATE") or "", "", "")
        records.append({"local_id": item.get("LOCAL_ID"), "entry_gate": ingate.strip(), "entry_at": intime.strip(),
                        "exit_gate": outgate.strip(), "exit_at": outtime.strip()})
    write_csv(target, INOUT_COLUMNS, records)
    print(f"입출차 {page}/{count}페이지 · {len(records)}행", flush=True)


def split_inout(total, pages=INOUT_PAGES, destination=RAW / "parking_2025_full"):
    """페이지 파일을 차량 기록 ID로 중복 제거해 입차 월별 CSV로 나눈다."""
    seen, writers, streams = set(), {}, {}
    skipped = 0
    destination.mkdir(parents=True, exist_ok=True)
    try:
        for page in sorted(pages.glob("p*.csv")):
            with page.open(encoding="utf-8-sig", newline="") as stream:
                for row in csv.DictReader(stream):
                    if row["local_id"] in seen:
                        continue
                    seen.add(row["local_id"])
                    month = row["entry_at"][:7]
                    if len(month) != 7 or month[4] != "-":
                        skipped += 1
                        continue
                    if month not in writers:
                        streams[month] = (destination / f"{month}.part").open("w", encoding="utf-8-sig", newline="")
                        writers[month] = csv.DictWriter(streams[month], fieldnames=INOUT_COLUMNS, extrasaction="ignore")
                        writers[month].writeheader()
                    writers[month].writerow(row)
    finally:
        for stream in streams.values():
            stream.close()
    for month in writers:
        (destination / f"{month}.part").replace(destination / f"{month}.csv")
    return {"unique": len(seen), "reported": total, "unparsed_entry": skipped, "months": sorted(writers)}


SHEET_LIMIT = 65534   # 원본 일부 월이 엑셀(.xls) 행 한도에서 잘려 정확히 이 건수로 올라와 있다.


def assess_coverage(destination=RAW / "parking_2025_full", total=None):
    """차량 기록 ID(LOCAL_ID)로 하루 단위 완전성을 판정한다.

    ID는 월별로 연속 부여되어 있다. 한 달의 ID 구간이 앞뒤 달과 맞닿고 빠진 ID가 없으면 그 달은 완전하다.
    달 안의 ID가 입차 시각 순이면 빠진 ID 구간의 앞뒤 시각으로 불완전한 날을 좁힐 수 있다.
    원본이 행 한도(65,534)에서 잘린 달은 시각 순일 때 마지막 날만, 아니면 달 전체를 제외한다.
    결과는 coverage.csv(date)와 quality.json으로 남기고, 학습은 coverage.csv의 날짜만 쓴다."""
    import numpy as np
    import pandas as pd

    frames = [pd.read_csv(item, encoding="utf-8-sig", dtype=str, usecols=["local_id", "entry_at"])
              for item in sorted(destination.glob("2025-*.csv"))]
    frame = pd.concat(frames, ignore_index=True)
    frame["num"] = pd.to_numeric(frame["local_id"].str.split("-").str[-1], errors="coerce")
    frame["time"] = pd.to_datetime(frame["entry_at"], errors="coerce")
    frame = frame.dropna(subset=["num", "time"]).sort_values("num").reset_index(drop=True)
    frame["num"] = frame["num"].astype(np.int64)
    frame["month"] = frame["time"].dt.strftime("%Y-%m")
    nums = frame["num"].to_numpy()
    total = int(total or nums.max())
    present = set(nums.tolist())
    complete, report = [], []
    for month, part in frame.groupby("month", sort=True):
        low, high, count = int(part["num"].min()), int(part["num"].max()), len(part)
        closed = (low == 1 or (low - 1) in present) and (high == total or (high + 1) in present)
        ordered = bool((part["time"].diff().dt.total_seconds().dropna() >= 0).all())
        missing = (high - low + 1) - count
        days = sorted(set(part["time"].dt.date))
        bad = set()
        if not closed:
            bad, reason = set(days), "앞뒤 달과 ID가 이어지지 않음"
        elif missing and not ordered:
            bad, reason = set(days), f"ID {missing:,}개 누락 (시각 순 아님)"
        elif missing:
            values, times = part["num"].to_numpy(), part["time"].to_numpy()
            for i in np.nonzero(np.diff(values) > 1)[0]:
                start, end = pd.Timestamp(times[i]).date(), pd.Timestamp(times[i + 1]).date()
                bad.update(day for day in days if start <= day <= end)
            reason = f"ID {missing:,}개 누락 구간의 날짜 제외"
        else:
            reason = "완전"
        if count == SHEET_LIMIT:
            if ordered:
                bad.add(days[-1])
                reason = "원본이 65,534행에서 잘림 · 마지막 날 제외"
            else:
                bad, reason = set(days), "원본이 65,534행에서 잘림 (시각 순 아님)"
        good = [day for day in days if day not in bad]
        complete.extend(good)
        calendar_days = pd.Period(month).days_in_month
        report.append({"month": month, "records": count, "id_span": [low, high], "missing_ids": missing,
                       "ordered": ordered, "observed_days": len(days), "complete_days": len(good),
                       "calendar_days": calendar_days, "reason": reason})
    write_csv(destination / "coverage.csv", ["date"], [{"date": day.isoformat()} for day in sorted(complete)])
    summary = {"reported_total": total, "records": int(len(frame)), "complete_days": len(complete), "months": report}
    (destination / "quality.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def linked_title(title):
    names, _, audience = (title or "").partition("공연관람객수:")
    names = names.strip().removeprefix("공연명:").strip().rstrip(",")
    shows = [name.strip() for name in re.split(r"\n\s*,|,\s+", names) if name.strip()]
    try:
        people = int(audience.strip().replace(",", "") or 0)
    except ValueError:
        people = 0
    return shows, people


def download_linked(key, destination=RAW / "linked_2025.csv"):
    rows, page = [], 1
    while True:
        items, total = kcisa_page(KCISA_LINKED, key, page, 1000)
        for item in items:
            shows, people = linked_title(item.get("TITLE"))
            rows.append({"timestamp": item["ISSUED_DATE"], "performances": " | ".join(shows),
                         "performance_count": len(shows), "audience": people})
        if page * 1000 >= total or not items:
            break
        page += 1
    rows = list({row["timestamp"]: row for row in rows}.values())
    write_csv(destination, LINKED_COLUMNS, sorted(rows, key=lambda row: row["timestamp"]))
    return len(rows)


def live_count():
    try:
        with request(LIVE_URL, timeout=6) as response:
            raw = response.read()
    except URLError as exc:
        if os.name != "nt" or not isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise
        raw = subprocess.check_output(
            ["curl.exe", "--fail", "--silent", "--max-time", "6", LIVE_URL], timeout=8,
        )
    value = int(json.loads(raw)[0]["parking_sum"])
    if value < 0:
        raise ValueError("주차대수가 음수입니다.")
    return value


def read_file_data(dataset_id):
    referer = f"{PUBLIC_PORTAL}/data/{dataset_id}/fileData.do"
    with request(referer) as response:
        page = response.read().decode()
    match = re.search(r"fn_fileDataDown\('([^']*)',\s*'([^']*)',\s*'([^']*)',\s*'([^']*)',\s*'([^']*)'\)", page)
    if not match or match[1] != dataset_id:
        raise ValueError(f"공공데이터포털에 {dataset_id} 원본 파일이 표시되지 않습니다.")
    query = urlencode({"publicDataPk": dataset_id, "publicDataDetailPk": match[2], "atchFileId": match[3],
                       "fileDetailSn": match[4], "publicDataTyCode": "PR0051"}).encode()
    req = Request(f"{PUBLIC_PORTAL}/tcs/dss/selectFileDataDownload.do", data=query, headers={
        "User-Agent": "Mozilla/5.0", "Referer": referer, "X-Requested-With": "XMLHttpRequest",
    })
    with urlopen(req, timeout=20) as response:
        item = json.load(response)
    if item.get("status") is not True:
        raise ValueError(f"공공데이터포털의 {dataset_id} 다운로드 응답이 없습니다.")
    params = urlencode({"atchFileId": item["atchFileId"], "fileDetailSn": item["fileDetailSn"]})
    with request(f"{PUBLIC_PORTAL}/cmm/cmm/fileDownload.do?{params}", timeout=25) as response:
        return response.read()


def download_evidence():
    for dataset_id, name, headers in (
        ("15164156", "congestion.csv", ("등록일", "혼잡도")),
        ("15138735", "parking_july_2024.csv", ("입차일시", "출차일시")),
        ("15131671", "monthly_parking.csv", ("주차장소", "주차대수")),
    ):
        destination = RAW / name
        if destination.is_file():
            continue
        raw = read_file_data(dataset_id)
        for codec in ("utf-8-sig", "cp949"):
            try:
                first = raw.splitlines()[0].decode(codec)
            except UnicodeDecodeError:
                continue
            if all(header in first for header in headers):
                break
        else:
            raise ValueError(f"{dataset_id} 원본의 CSV 열이 예상과 다릅니다.")
        with tempfile.NamedTemporaryFile(dir=RAW, delete=False) as stream:
            stream.write(raw)
        temporary = Path(stream.name)
        try:
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def public_event_month(month):
    args = json.dumps({"nowYM": month.strftime("%Y%m"), "plcCd": ""}).encode()
    url = f"{EVENTS_ROOT}/eventInfoListAjax.es"
    headers = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json;charset=UTF-8",
               "X-Requested-With": "XMLHttpRequest", "Referer": EVENTS_LIST}
    try:
        with urlopen(Request(url, data=args, headers=headers), timeout=12) as response:
            raw = response.read()
    except URLError as exc:
        if os.name != "nt" or not isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise
        raw = subprocess.check_output(
            ["curl.exe", "--fail", "--silent", "--max-time", "12", "-H", f"Content-Type: {headers['Content-Type']}",
             "-H", "X-Requested-With: XMLHttpRequest", "-H", f"Referer: {EVENTS_LIST}", "--data-binary", "@-", url],
            input=args, timeout=14,
        )
    sections = json.loads(raw)
    for section in sections:
        for item in section:
            identifier = int(item["evtSeq"])
            start = date.fromisoformat(item["beginDt"])
            end = date.fromisoformat(item["endDt"])
            if end < start:
                continue
            yield {"event_id": identifier, "name": html.unescape(item["title"]).strip(),
                   "venue": html.unescape(item["plc"]).strip(), "first_day": start, "last_day": end,
                   "time_text": html.unescape(item["tm"] or "").strip(),
                   "url": f"{EVENTS_ROOT}/eventInfoView.es?mid=a20301010100&evtSeq={identifier}"}


def download_public_events(destination, since=None):
    """공식 공연 캘린더를 월별로 받는다. since를 주면 그 달부터 받아 과거 회차(학습 기간)도 보존한다."""
    today = datetime.now(SEOUL).date()
    month = (since or today).replace(day=1)
    last = today.replace(day=1)
    for _ in range(2):
        last = (last + timedelta(days=32)).replace(day=1)
    rows = {}
    while month <= last:
        for row in public_event_month(month):
            if since or row["last_day"] >= today:
                rows[row["event_id"]] = row
        month = (month + timedelta(days=32)).replace(day=1)
    write_csv(destination, EVENT_COLUMNS, sorted(rows.values(), key=lambda row: (row["first_day"], row["event_id"])))


def main():
    parser = argparse.ArgumentParser(description="한국체육산업개발 공개데이터 수집")
    parser.add_argument("source", choices=("inout", "linked", "events", "evidence", "parking"))
    parser.add_argument("--output", type=lambda value: RAW / value)
    parser.add_argument("--since", type=lambda value: date.fromisoformat(value + "-01" if len(value) == 7 else value),
                        help="events: 이 달(YYYY-MM)부터 공식 캘린더를 받아 과거 회차도 보존")
    args = parser.parse_args()
    try:
        if args.source in ("inout", "linked"):
            name = "KSPO_INOUT_KEY" if args.source == "inout" else "KSPO_LINKED_KEY"
            key = setting(name)
            if not key:
                raise ValueError(f".env에 {name}(문화공공데이터광장 서비스키)를 설정하세요.")
            if args.source == "inout":
                total, missing = download_inout(key)
                if missing:
                    print(f"경고: 서버 응답 시간 초과로 {len(missing)}개 페이지를 받지 못했습니다. "
                          "받은 기록으로 완전한 날짜만 판정해 학습합니다.", flush=True)
                print(json.dumps(split_inout(total), ensure_ascii=False))
                quality = assess_coverage(total=total)
                print(f"완전한 날짜 {quality['complete_days']}일 · data/raw/parking_2025_full/quality.json")
            else:
                print(f"연계 데이터 {download_linked(key, args.output or RAW / 'linked_2025.csv')}시간")
        elif args.source == "parking":
            download_bulk(args.output or RAW / "parking_2025.csv")
        elif args.source == "evidence":
            download_evidence()
        elif args.source == "events":
            download_public_events(args.output or RAW / "events_public.csv", args.since)
    except (ValueError, OSError, KeyError, ElementTree.ParseError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"수집 실패: {type(exc).__name__}" + (f" ({exc})\n" if type(exc) is ValueError else "\n"))
    print(f"{args.source} 수집 완료")


if __name__ == "__main__":
    main()
