import argparse
import calendar
import csv
import html
import json
import os
import re
import shutil
import ssl
import subprocess
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from .data import RAW, ROOT

SEOUL = timezone(timedelta(hours=9))
BULK_PAGE = "https://www.culture.go.kr/data/filedat/filedatDtl.do?fileDataNo=00000000000000000479&category=H&dataType=BATCH"
LIVE_URL = "https://www.ksponco.or.kr/online/main/parkingorsApi.do?apiKey=PARKING21803504"
GOV_API = "https://apis.data.go.kr"
PUBLIC_PORTAL = "https://www.data.go.kr"
EVENTS_ROOT = "https://www.ksponco.or.kr/olympicpark/eventInfo"
EVENTS_LIST = f"{EVENTS_ROOT}/eventInfoList?mid=a20301010100"
EVENT_COLUMNS = ("event_id", "name", "venue", "first_day", "last_day", "time_text", "url")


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


def gov(service, args, key):
    from urllib.parse import unquote

    query = urlencode({**args, "serviceKey": unquote(key)})
    try:
        with request(f"{GOV_API}/{service}?{query}") as response:
            return response.read()
    except OSError:
        raise ValueError("공공데이터포털에서 응답을 받지 못했습니다.") from None


def holiday_rows(years, key):
    for year in years:
        raw = gov("B090041/openapi/service/SpcdeInfoService/getRestDeInfo",
                  {"solYear": year, "pageNo": 1, "numOfRows": 100}, key)
        root = ElementTree.fromstring(raw)
        if root.findtext(".//resultCode") != "00":
            raise ValueError("공휴일 API의 접근 권한이나 호출 한도를 확인하세요.")
        for row in root.findall(".//item"):
            if row.findtext("isHoliday") == "Y":
                day = datetime.strptime(row.findtext("locdate"), "%Y%m%d").date()
                yield {"date": day.isoformat(), "name": row.findtext("dateName")}


def weather_rows(start, end, key):
    day = start
    while day <= end:
        finish = min(end, day.replace(day=calendar.monthrange(day.year, day.month)[1]))
        raw = gov("1360000/AsosHourlyInfoService/getWthrDataList", {
            "pageNo": 1, "numOfRows": 999, "dataType": "JSON", "dataCd": "ASOS",
            "dateCd": "HR", "stnIds": 108, "startDt": day.strftime("%Y%m%d"),
            "startHh": "00", "endDt": finish.strftime("%Y%m%d"), "endHh": "23",
        }, key)
        result = json.loads(raw)["response"]
        if result["header"]["resultCode"] != "00":
            raise ValueError("ASOS API의 접근 권한이나 호출 한도를 확인하세요.")
        for item in result["body"]["items"]["item"]:
            yield {"timestamp": item["tm"], "temperature": item.get("ta"), "rain_mm": item.get("rn"),
                   "humidity": item.get("hm"), "wind": item.get("ws")}
        day = finish + timedelta(days=1)


def forecast_rows(key):
    base = datetime.now(SEOUL).replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    while base.hour not in (2, 5, 8, 11, 14, 17, 20, 23):
        base -= timedelta(hours=1)
    args = {"numOfRows": 1000, "pageNo": 1, "dataType": "JSON",
            "base_date": base.strftime("%Y%m%d"), "base_time": base.strftime("%H%M"), "nx": 62, "ny": 126}
    service = "1360000/VilageFcstInfoService_2.0/getVilageFcst"
    records = {}
    while True:
        result = json.loads(gov(service, args, key))["response"]
        if result["header"]["resultCode"] != "00":
            raise ValueError("단기예보 API의 접근 권한이나 호출 한도를 확인하세요.")
        body = result["body"]
        for item in body["items"]["item"]:
            field = {"TMP": "temperature", "POP": "rain_probability", "REH": "humidity", "WSD": "wind"}.get(item["category"])
            if field:
                stamp = datetime.strptime(item["fcstDate"] + item["fcstTime"], "%Y%m%d%H%M")
                row = records.setdefault(stamp, {"valid_at": stamp.isoformat(), "issued_at": base.isoformat()})
                row[field] = item["fcstValue"]
        if args["pageNo"] * args["numOfRows"] >= body["totalCount"]:
            break
        args["pageNo"] += 1
    return list(records.values())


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


def download_public_events(destination):
    today = datetime.now(SEOUL).date()
    current = today.replace(day=1)
    following = (current + timedelta(days=32)).replace(day=1)
    tail = (following + timedelta(days=32)).replace(day=1)
    rows = {row["event_id"]: row for month in (current, following, tail) for row in public_event_month(month)
            if row["last_day"] >= today}
    write_csv(destination, EVENT_COLUMNS, sorted(rows.values(), key=lambda row: row["first_day"]))


def main():
    parser = argparse.ArgumentParser(description="주차·기상·공휴일 공개데이터 수집")
    parser.add_argument("source", choices=("parking", "holiday", "weather", "forecast", "evidence", "events"))
    parser.add_argument("--output", type=lambda value: RAW / value)
    parser.add_argument("--years", type=int, nargs="+", default=[2025, date.today().year])
    parser.add_argument("--start", type=date.fromisoformat, default=date(2025, 1, 1))
    parser.add_argument("--end", type=date.fromisoformat, default=date(2025, 12, 31))
    args = parser.parse_args()
    key_names = {"holiday": "HOLIDAY_API_KEY", "weather": "ASOS_API_KEY", "forecast": "KMA_FORECAST_API_KEY"}
    try:
        if args.source == "parking":
            download_bulk(args.output or RAW / "parking_2025.csv")
        elif args.source == "evidence":
            download_evidence()
        elif args.source == "events":
            download_public_events(args.output or RAW / "events_public.csv")
        else:
            key = setting(key_names[args.source]) or setting("DATA_GO_KR_KEY")
            if not key:
                raise ValueError(f"{key_names[args.source]} 또는 DATA_GO_KR_KEY를 설정하세요.")
            if args.source == "holiday":
                write_csv(args.output or RAW / "holidays.csv", ["date", "name"], list(holiday_rows(sorted(set(args.years)), key)))
            elif args.source == "weather":
                if args.start > args.end:
                    raise ValueError("--start가 --end보다 늦습니다.")
                write_csv(args.output or RAW / "weather_observed.csv", ["timestamp", "temperature", "rain_mm", "humidity", "wind"],
                          list(weather_rows(args.start, args.end, key)))
            else:
                path = args.output or RAW / "weather_forecasts.csv"
                previous = []
                if path.exists():
                    with path.open(encoding="utf-8-sig", newline="") as stream:
                        previous = list(csv.DictReader(stream))
                forecasts = {(row["valid_at"], row["issued_at"]): row for row in [*previous, *forecast_rows(key)]}
                write_csv(path, ["valid_at", "issued_at", "temperature", "rain_probability", "humidity", "wind"], forecasts.values())
    except (ValueError, OSError, KeyError, ElementTree.ParseError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"수집 실패: {type(exc).__name__}" + (f" ({exc})\n" if type(exc) is ValueError else "\n"))
    print(f"{args.source} 수집 완료")


if __name__ == "__main__":
    main()
