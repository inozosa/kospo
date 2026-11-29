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
EVENT_COLUMNS = ("event_id", "name", "venue", "first_day", "last_day", "time_text", "published_at", "url")
# 문화공공데이터광장(KCISA)에 한국체육산업개발이 개방한 API. 호출 한도는 5초당 1회.
KCISA = "https://api.kcisa.kr/openapi"
KCISA_INOUT = "API_CPM_008"     # 올림픽공원 2025 입출차정보 (공공데이터포털 15159093)
KCISA_LINKED = "API_CPM_009"    # 2025 차량입출차·공연·날씨 연계 데이터 (15164822)
KCISA_GAP = 5.4
INOUT_PAGES = RAW / "kcisa_inout_pages"
INOUT_COLUMNS = ("local_id", "entry_gate", "entry_at", "exit_gate", "exit_at")
# 뒤쪽 페이지는 한 번에 조회하면 게이트웨이 한도(60초)를 넘는다. 시간 초과된 구간은 이 크기 순서로 나눠 다시 받는다.
# 각 크기가 앞 크기를 나누어떨어지게 해야 조각의 시작 위치가 pageNo로 표현된다.
CHUNK_SIZES = (10000, 1000, 500, 250, 125, 25)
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


class SlowPage(Exception):
    """게이트웨이 시간 초과(504). 더 작은 단위로 나눠 받아야 한다."""


def kcisa_page(api, key, page, rows, split=False):
    """split이면 504를 재시도하지 않고 SlowPage로 알려 호출한 쪽이 나눠 받게 한다."""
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
            if exc.code == 504 and split:
                raise SlowPage(f"{rows}행 {page}페이지") from None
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


def download_inout(key, pages=INOUT_PAGES, rows=CHUNK_SIZES[0], workers=8, passes=3):
    """2025 입출차 전체를 페이지별 CSV(p0001.csv …, 10,000행)로 받는다. 중단되면 받은 부분부터 이어 받는다.

    뒤쪽 페이지는 한 번에 조회하면 게이트웨이 한도(60초)를 넘는다. 시간 초과된 구간은 CHUNK_SIZES 순서로
    나눠 chunks/에 받고, 한 페이지가 다 모이면 페이지 파일로 합친다. 호출 시작 간격은 지키면서 요청을 겹쳐 보낸다.
    끝내 받지 못한 조각은 다음 회차에서 다시 받는다."""
    pages.mkdir(parents=True, exist_ok=True)
    chunks = pages / "chunks"
    _, total = kcisa_page(KCISA_INOUT, key, 1, 1)
    count = -(-total // rows)
    for _ in range(passes):
        missing = [page for page in range(1, count + 1) if not (pages / f"p{page:04}.csv").is_file()]
        if not missing:
            break
        saved = saved_chunks(chunks)
        tasks = [task for page in missing
                 for task in pending_chunks(saved, (page - 1) * rows, rows, min(page * rows, total))]
        while tasks:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                rounds = pool.map(lambda task: fetch_inout_chunk(key, chunks, *task, total), tasks)
                tasks = [part for parts in rounds for part in parts]
        saved = saved_chunks(chunks)
        for page in missing:
            assemble_page(pages, chunks, saved, page, rows, total)
    missing = [page for page in range(1, count + 1) if not (pages / f"p{page:04}.csv").is_file()]
    return total, missing


def saved_chunks(chunks):
    """받아 둔 조각 {시작 위치: 가장 큰 크기}. 파일 이름은 '시작위치+크기.csv'."""
    saved = {}
    for part in chunks.glob("*+*.csv"):
        start, size = map(int, part.stem.split("+"))
        saved[start] = max(size, saved.get(start, 0))
    return saved


def chunk_tiling(saved, start, end):
    """[start, end)를 이어 덮는 받은 조각 목록. 하나라도 비면 None.

    조각 크기가 서로 나누어떨어지고 시작 위치가 크기의 배수라 같은 위치의 가장 큰 조각을 고르면 된다."""
    parts, position = [], start
    while position < end:
        if position not in saved:
            return None
        parts.append((position, saved[position]))
        position += saved[position]
    return parts


def pending_chunks(saved, start, size, end):
    """[start, min(start + size, end)) 중 아직 받지 않은 조각. 일부를 받아 둔 구간은 다음 크기로 나눠 살핀다."""
    stop = min(start + size, end)
    if chunk_tiling(saved, start, stop) is not None:
        return []
    smaller = next((value for value in CHUNK_SIZES if value < size), None)
    if smaller is None or not any(start <= offset < stop for offset in saved):
        return [(start, size)]
    return [task for offset in range(start, stop, smaller) for task in pending_chunks(saved, offset, smaller, end)]


def inout_record(item):
    match = DESCRIPTION.search(item.get("DESCRIPTION") or "")
    ingate, intime, outgate, outtime = match.groups() if match else ("", item.get("ISSUED_DATE") or "", "", "")
    return {"local_id": item.get("LOCAL_ID"), "entry_gate": ingate.strip(), "entry_at": intime.strip(),
            "exit_gate": outgate.strip(), "exit_at": outtime.strip()}


def fetch_inout_chunk(key, chunks, start, size, total):
    """start번째 기록부터 size행을 받아 chunks/에 저장한다. 시간 초과면 더 작은 조각들을 돌려준다."""
    smaller = next((value for value in CHUNK_SIZES if value < size), None)
    began = time.monotonic()
    try:
        items, _ = kcisa_page(KCISA_INOUT, key, start // size + 1, size, split=smaller is not None)
    except SlowPage:
        print(f"입출차 {start:,}~ {size:,}행 시간 초과 → {smaller:,}행씩 나눔", flush=True)
        return [(offset, smaller) for offset in range(start, min(start + size, total), smaller)]
    except (ValueError, OSError) as exc:
        print(f"입출차 {start:,}~ {size:,}행 다음 회차에 재시도: {exc}", flush=True)
        return []
    if len(items) != min(size, total - start):
        print(f"입출차 {start:,}~ {size:,}행 중 {len(items):,}행만 와서 다음 회차에 재시도", flush=True)
        return []
    write_csv(chunks / f"{start:07}+{size}.csv", INOUT_COLUMNS, [inout_record(item) for item in items])
    print(f"입출차 {start:,}~ {len(items):,}행 · {time.monotonic() - began:.0f}초", flush=True)
    return []


def assemble_page(pages, chunks, saved, page, rows, total):
    """한 페이지 구간을 덮는 조각이 다 모였으면 페이지 파일로 합치고 조각을 지운다."""
    start, end = (page - 1) * rows, min(page * rows, total)
    parts = chunk_tiling(saved, start, end)
    if parts is None:
        return
    records = []
    for offset, size in parts:
        with (chunks / f"{offset:07}+{size}.csv").open(encoding="utf-8-sig", newline="") as stream:
            records.extend(csv.DictReader(stream))
    write_csv(pages / f"p{page:04}.csv", INOUT_COLUMNS, records)
    for part in chunks.glob("*+*.csv"):
        if start <= int(part.stem.split("+")[0]) < end:
            part.unlink()
    print(f"입출차 {page}페이지 완성 · {len(records):,}행", flush=True)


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
                   "time_text": html.unescape(item["tm"] or "").strip(), "published_at": item.get("regDate") or "",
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
