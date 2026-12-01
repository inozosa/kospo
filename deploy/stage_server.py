"""온라인 서버(Cloud Run 등 컨테이너)에 올릴 파일을 한 폴더에 모은다.

python deploy/stage_server.py <출력 폴더> [--engine data/processed/engine-xxxx.pkl]
미리 `python -m parking.train`, `python -m parking.aggregate --reuse`를 실행해 둔다. 화면은 이 스크립트가 다시 빌드한다.
배포: gcloud run deploy kospo-parking --source <출력 폴더> (README의 온라인 서버 절 참고)
"""
import argparse
import os
import pickle
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
RAW_FILES = ("congestion.csv", "events_public.csv", "holidays.csv", "linked_2025.csv", "live_three_gate_archive.csv",
             "monthly_parking.csv", "parking_july_2024.csv", "rental.csv", "weather_hourly_forecasts.csv",
             "weather_issued_2025.csv", "weather_observed_2025.csv")
PROCESSED_FILES = ("three_gate_short_term.pkl", "three_gate_short_term_evaluation.json")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--engine", type=Path)
    args = parser.parse_args()
    engine = args.engine or max((ROOT / "data" / "processed").glob("engine-*.pkl"), key=lambda path: path.stat().st_mtime)
    npm = "npm.cmd" if os.name == "nt" else "npm"
    subprocess.run([npm, "--prefix", str(ROOT / "web"), "run", "build"], check=True)  # 서버용(정적 모드 아님) 화면
    out = args.output
    if out.exists():
        shutil.rmtree(out)
    (out / "data" / "raw").mkdir(parents=True)
    (out / "data" / "processed").mkdir(parents=True)
    shutil.copy2(ROOT / "deploy" / "server" / "Dockerfile", out / "Dockerfile")
    shutil.copy2(ROOT / "requirements.txt", out / "requirements.txt")
    shutil.copytree(ROOT / "parking", out / "parking", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "web" / "dist", out / "web" / "dist")
    for name in RAW_FILES:
        shutil.copy2(ROOT / "data" / "raw" / name, out / "data" / "raw" / name)
    # 담당자가 입출차 기록을 추가하면 원본으로 다시 학습하므로 정리본도 넣는다.
    shutil.copytree(ROOT / "data" / "raw" / "parking_2025_full", out / "data" / "raw" / "parking_2025_full")
    for name in PROCESSED_FILES:
        shutil.copy2(ROOT / "data" / "processed" / name, out / "data" / "processed" / name)
    # 엔진을 다시 저장해 이 PC의 폴더 경로(context)를 빼 둔다. 그대로 복사하면 리눅스 서버에서 열리지 않는다.
    with engine.open("rb") as stream:
        loaded = pickle.load(stream)
    # 전역 SHAP 중요도를 미리 계산해 넣는다 (서버에서 처음 계산하면 화면의 60초 응답 한도를 넘는다).
    loaded.precompute_importance()
    target = out / "data" / "processed" / "engine.pkl"
    with target.open("wb") as stream:
        pickle.dump(loaded, stream, protocol=pickle.HIGHEST_PROTOCOL)
    if b"WindowsPath" in target.read_bytes() or b"PosixPath" in target.read_bytes():
        raise ValueError("엔진 파일에 운영체제별 경로가 남아 있습니다.")
    size = sum(path.stat().st_size for path in out.rglob("*") if path.is_file())
    print(f"{out} · 엔진 {engine.name} · {size / 1e6:.0f}MB")


if __name__ == "__main__":
    main()
