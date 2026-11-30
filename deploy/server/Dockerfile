FROM python:3.12-slim

# LightGBM은 OpenMP(libgomp)가 필요하다.
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY parking ./parking
COPY web/dist ./web/dist
COPY data ./data

# 미리 학습한 엔진을 바로 쓴다 (컨테이너에서는 원본 수정 시각이 달라 캐시 키로 찾지 못한다).
ENV PYTHONUNBUFFERED=1 PARKING_ENGINE_FILE=/app/data/processed/engine.pkl
CMD exec uvicorn parking.api:app --host 0.0.0.0 --port ${PORT:-8080}
