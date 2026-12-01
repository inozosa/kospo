"""Vercel 배포판(읽기 전용) 생성.

실제 API를 프로세스 안에서 띄우고, 화면이 요청하는 결과를 정해 둔 날짜·조건으로 미리 받아 정적 파일로 저장한다.
python deploy/build_static.py [--engine data/processed/engine-xxxx.pkl] [--out deploy/site] [--api https://서버주소]
--api를 주면 Vercel이 /api 요청을 그 온라인 서버로 넘기고, 서버가 응답하지 않을 때만 미리 계산한 결과를 쓴다.
결과 폴더를 그대로 Vercel에 올린다: npx vercel deploy deploy/site --prod
요청 → 파일 이름 규칙은 web/src/main.jsx의 staticTarget과 같다.
"""
import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SHOWCASE = ("2025-11-22",)  # 기획서 사례일
# 배포판은 접속한 날을 "오늘"로 보여준다. 심사 기간을 덮도록 생성일부터 이만큼의 날짜를 미리 계산한다.
DAYS_AHEAD = 75
IGNORED = {"revision", "reload"}
BUNDLES = {"/api/explain": ("slot",), "/api/backtest": ("gate", "target", "horizon")}
TARGETS = ("entries", "exits", "remaining")
METHODS = ("recommended", "ai", "previous_day", "previous_week")


def encode(key):
    return base64.urlsafe_b64encode(key.encode("utf-8")).decode().rstrip("=")


def pairs(items):
    return "&".join(f"{key}={value}" for key, value in sorted(items))


def split_key(path, params):
    items = [(key, str(value)) for key, value in params.items() if key not in IGNORED]
    split = BUNDLES.get(path, ())
    main = [item for item in items if item[0] not in split]
    key = path + ("?" + pairs(main) if main else "")
    return key, (pairs([item for item in items if item[0] in split]) if split else None)


class Snapshot:
    def __init__(self, client, out):
        self.client, self.out = client, out / "static-api"
        self.out.mkdir(parents=True, exist_ok=True)
        self.bundles = defaultdict(dict)
        self.count = self.missing = 0

    def get(self, path, **params):
        key, part = split_key(path, params)
        response = self.client.get(path, params=params)
        if response.status_code != 200:
            self.missing += 1
            return None
        if params.get("download"):
            (self.out / f"{encode(key)}.csv").write_bytes(response.content)
            self.count += 1
            return None
        data = response.json()
        if part is None:
            (self.out / f"{encode(key)}.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        else:
            self.bundles[key][part] = data
        self.count += 1
        return data

    def report(self, **params):
        """보고서 화면의 표와 CSV 저장을 함께 받는다."""
        self.get("/api/history", **params)
        self.get("/api/history", **params, download="true")

    def flush(self):
        for key, parts in self.bundles.items():
            (self.out / f"{encode(key)}.json").write_text(json.dumps(parts, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "deploy" / "site")
    parser.add_argument("--api", help="온라인 서버 주소 (예: Cloud Run 서비스 URL)")
    args = parser.parse_args()
    engine = args.engine or max((ROOT / "data" / "processed").glob("engine-*.pkl"), key=lambda path: path.stat().st_mtime)
    os.environ["PARKING_ENGINE_FILE"] = str(engine)
    from fastapi.testclient import TestClient
    import parking.api as api

    # 생성하는 동안 발행 시각이 바뀌지 않도록 서버의 현재 시각을 한 시점으로 고정한다.
    now = datetime.now(ZoneInfo("Asia/Seoul")).replace(second=0, microsecond=0)
    api.current_time = lambda: now
    app = api.app

    out = args.out
    if out.exists():
        shutil.rmtree(out)
    started = time.time()
    with TestClient(app) as client:
        snap = Snapshot(client, out)
        status = snap.get("/api/status")
        today = date.fromisoformat(status["today"])
        gates, main_gates = status["gates"], status["main_gates"]
        all_dates = [(today + timedelta(days=offset)).isoformat() for offset in range(DAYS_AHEAD)] + list(SHOWCASE)
        detail_dates = [today.isoformat(), *SHOWCASE]

        for path in ("/api/staff-data/revision", "/api/staff-data", "/api/evaluation", "/api/factors", "/api/evidence",
                     "/api/parking-benchmark"):
            snap.get(path)
        for target in TARGETS:
            snap.get("/api/importance", target=target)
        print("공통", snap.count, flush=True)

        for day in all_dates:
            detail = day in detail_dates
            if day not in SHOWCASE:
                snap.get("/api/outlook", start=day, days=14)  # 접속한 날의 '다가오는 7일'·'14일 비교'
            snap.get("/api/forecast", day=day, interval=60)
            for days in (1, 2, 7):
                snap.get("/api/forecast", day=day, days=days, interval=30, gate="all", method="recommended")
            snap.get("/api/recommendation", day=day)
            snap.get("/api/egress", day=day)
            for gate in ("all", *(gates if detail else main_gates)):
                snap.get("/api/departure", day=day, gate=gate)
            # 요인 분석: 사례일은 모든 출입구·지표, 나머지 날은 화면 기본값(첫 주요 출입구·잔류 차량)
            explain_gates = gates if detail else main_gates[:1]
            explain_targets = TARGETS if detail else ("remaining",)
            for gate in explain_gates:
                for target in explain_targets:
                    for slot in range(96):
                        snap.get("/api/explain", day=day, gate=gate, slot=slot, target=target)
            if detail:
                for interval in (15, 30, 60):
                    for gate in ("all", *gates):
                        for method in METHODS:
                            snap.get("/api/forecast", day=day, days=1, interval=interval, gate=gate, method=method)
            for days in (1, 7, 31):  # 예측 보고서
                snap.report(start=day, days=days, gate="all", mode="forecast", period="daily")
            print(day, snap.count, round(time.time() - started), "s", flush=True)

        evaluation = client.get("/api/evaluation").json()
        backtest_days = sorted(set(evaluation["days"][-14:]) | {day for day in SHOWCASE if day in evaluation["days"]})
        for day in backtest_days:
            for gate in ("all", *gates):
                for target in TARGETS:
                    for horizon in ("1", "7"):
                        snap.get("/api/backtest", day=day, gate=gate, target=target, horizon=horizon)

        latest_week = (date.fromisoformat(status["final_training_end"]) - timedelta(days=6)).isoformat()
        report_dates = sorted({latest_week, *SHOWCASE})
        for gate in ("all", *gates):  # 관측 보고서
            for start in report_dates:
                for days in (1, 7, 31):
                    snap.report(start=start, days=days, gate=gate, mode="actual", period="daily")
            snap.report(start=status["final_training_start"], days=365, gate=gate, mode="actual", period="monthly")
        snap.flush()

    env = {"VITE_STATIC": "1", "VITE_STATIC_NOW": now.isoformat(), "VITE_STATIC_DATES": ",".join(all_dates),
           "VITE_STATIC_BACKTEST": ",".join(backtest_days), "VITE_STATIC_REPORT_DATES": ",".join(report_dates),
           "VITE_LIVE_API": "1" if args.api else ""}
    build_env = {**os.environ, **env}
    staged = out.with_name(out.name + "-build")
    npm = "npm.cmd" if os.name == "nt" else "npm"
    subprocess.run([npm, "--prefix", str(ROOT / "web"), "run", "build", "--", "--outDir", str(staged), "--emptyOutDir"],
                   check=True, env=build_env)
    shutil.copytree(staged, out, dirs_exist_ok=True)
    shutil.rmtree(staged)
    config = {"headers": [{"source": "/static-api/(.*)", "headers": [{"key": "Cache-Control", "value": "public, max-age=3600"}]}]}
    if args.api:
        config["rewrites"] = [{"source": "/api/:path*", "destination": args.api.rstrip("/") + "/api/:path*"}]
    (out / "vercel.json").write_text(json.dumps(config, indent=1), encoding="utf-8")
    files = [path for path in out.rglob("*") if path.is_file()]
    size = sum(path.stat().st_size for path in files)
    print(f"{out} · 응답 {snap.count}개 (없는 조합 {snap.missing}) · 파일 {len(files)}개 · {size / 1e6:.1f}MB · "
          f"기준 {now.isoformat()} · {round(time.time() - started)}초")


if __name__ == "__main__":
    main()
