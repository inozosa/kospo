# 올림픽공원 주차 운영

한국체육산업개발 공공데이터 활용 경진대회 프로젝트. 출입구별 수요를 예측하고 인력과 차량 유도 운영안을 비교한다.

## 실행

저장소 루트에서 실행한다. API와 대시보드를 같은 주소에서 제공한다.

```powershell
python -m pip install -r requirements.txt
npm.cmd --prefix web ci
npm.cmd --prefix web run build
python -m uvicorn parking.api:app --host 127.0.0.1 --port 8000
```

[대시보드](http://127.0.0.1:8000) · [API 명세](http://127.0.0.1:8000/docs). 프론트엔드 개발 시 API를 실행한 상태로 `npm.cmd --prefix web run dev`를 사용한다. 입출차 원본이 없는 새 환경에서는 시연용 합성 데이터로 시작한다. 데이터 파일을 교체한 뒤 API를 재시작하면 원본을 읽고 모델을 다시 학습한다.

## 공개데이터 제출판

공개 일괄 CSV를 내려받을 수 있는 상태에서 아래 세 명령을 실행하고 API를 시작한다. 이미 `parking_2025.csv`가 있으면 첫 명령은 생략한다. 세 명령에는 API 키가 필요 없다.

```powershell
python -m parking.sources parking
python -m parking.sources evidence
python -m parking.sources events
```

제출 시연은 **운영 현황 → 예측 요인 → 운영 시뮬레이션 → 보고서** 순서로 진행한다.

1. **운영 현황**에서 동2·남2·북2 실시간 합계와 15분 단위 출입구 수요를 확인한다. 기본 예측은 항목마다 평가 오류가 낮았던 방식을 사용한다. 공식 공연 일정은 운영 참고로 표시한다.
2. **예측 요인**에서 2025-12-05와 2025-12-06의 관측선과 그 날짜를 제외하고 계산한 예측선을 비교한다. 공개 표본 100,000건에서 확인된 8일 중 6일로 후보를 학습하고, 뒤의 2일로 비교한 후 8일로 최종 모델을 다시 맞췄다. 이 비교는 작은 표본에서 모델을 선택하기 위한 평가다.
3. **운영 시뮬레이션**에서 기본 인원을 입력해 차량 유도 및 인력 배치 시나리오를 비교한다. 예시 수용 대수와 처리 조건은 가정으로 표시한다. 공식 주차 면수는 별도 참고 표에 있다.
4. **보고서**에서 관측이 없는 날짜, 공식 월별 주차대수 36개월, 2024년 7월의 통합 입출차 215,528건, 주차장별 혼잡 등급 기록을 확인한다. 각 데이터의 집계 단위가 달라 월별 통계와 통합 자료를 게이트별 학습 자료에 합치지 않는다.

제출판은 게이트별 입출차 수요와 입차 게이트 기준 잔류량 추정에 초점을 둔다. 주차면의 실제 점유율과 출차 대기시간은 이 자료만으로 검증할 수 없으므로 운영안의 조건과 결과로 표시한다. 공연 캘린더의 자연어 시간표는 화면에서 읽을 수 있게 보존하며 학습용으로 임의 변환하지 않는다.

## 2025년 전체 재학습 옵션

1. [올림픽공원 차량 이용현황](https://www.bigdata-culture.kr/bigdata/user/data_market/detail.do?id=a2d6393d-246e-439b-8bfb-c25204e808fb)에서 202501부터 202512까지 월별 CSV를 받는다. 배포처에서 로그인과 다운로드 약관 동의가 필요하다.
2. 월별 CSV 또는 CSV를 포함한 ZIP을 `data/raw/parking_2025_full/`에 넣는다. 같은 달의 CSV와 ZIP을 함께 넣거나 기존 일괄 표본을 섞으면 입차 날짜 중복이 감지되어 중단된다. 차량 식별 해시 열은 학습에서 사용하지 않는다.
3. 아래 명령으로 연간 관측 범위를 확인하고 학습한다. 시간이 뒤인 구간에서 평가한 뒤, 평가에 사용한 날짜까지 포함한 전체 이용 가능 날짜로 서비스 모델을 다시 학습한다. 첫 학습일의 과거 패턴은 결측으로 처리한다.

```powershell
python -m parking.train --year 2025 --require-full-year --forecast-date 2026-12-01
```

입차 기록이 확인되는 날이 365일에 못 미치면 이 명령은 누락을 알리고 중단한다. 별도의 데이터 제공 기록이 있으면 `coverage.csv`로 검증한 날짜를 지정할 수 있다. 날짜별 입차 기록의 존재를 확인하므로 날짜 내부의 누락을 판정하는 데는 제공기관의 건수 또는 수집 로그가 필요하다. API에서도 같은 조건을 강제하려면 `.env`에 `PARKING_REQUIRE_FULL_YEAR=1`을 지정한다.

## 확보한 자료와 필요한 자료

주차 모델의 원천 자료는 한국체육산업개발 공개데이터를 쓴다. 계획서에서 지정한 기상청·한국천문연구원 자료는 선택 입력이며, 기상 예보는 발표 시각이 있는 기록을 사용한다. 원본 파일과 인증키는 Git에서 제외한다.

| 우선순위 | 자료 | 용도 및 확보 상태 |
|---|---|---|
| 연간 학습 확장 | 2025년 입출차 전체본 또는 누락 없는 장기 구간 | 공식 API는 2,411,225건을 보고한다. 일괄 CSV의 100,000행은 불연속 12일에 걸쳐 있으며, 경계일을 제외한 8일을 제출판에 사용한다. [공공데이터포털](https://www.data.go.kr/data/15159093/openapi.do) · [공식 일괄 CSV](https://www.culture.go.kr/data/filedat/filedatDtl.do?fileDataNo=00000000000000000479&category=H&dataType=BATCH) |
| 점유율 검증 확장 | 주차구역 ID, 게이트↔구역 대응, 운영 가능 주차면 수 | 게이트가 다른 입차·출차 사례와 여러 게이트가 공유하는 주차구역이 있어 실제 구역 점유율에는 별도 매핑이나 구역 ID가 필요하다. [공식 주차 안내](https://www.ksponco.or.kr/olympicpark/parkingInfo?mid=a20111000000) |
| 공연 영향 모델 확장 | 회차별 공연 일정 | 공연명, 공연장, 시작·종료, 일정 공개 시각. 예상 관람객이나 공연장 정원이 있으면 추가 특징으로 활용할 수 있다. [공연 API](https://www.culture.go.kr/data/openapi/openapiView.do?id=96&category=A&gubun=A) · [공식 일정](https://www.ksponco.or.kr/olympicpark/eventInfo/eventInfoList?mid=a20301010100) |
| 권장 | 과거 단기예보 보관본, 최신 단기예보, 공휴일 | 과거 ASOS의 기온·습도·풍속은 학습에 사용한다. 평가와 운영 예측에는 예측 발행 전 발표된 단기예보만 입력한다. 과거 예보 보관본에는 발표와 대상 시각이 모두 필요하다. [단기예보](https://www.data.go.kr/data/15084084/openapi.do) · [ASOS](https://www.data.go.kr/data/15057210/openapi.do) · [공휴일](https://www.data.go.kr/data/15012690/openapi.do) |
| 권장 | 구역별 실시간 주차 대수 | 공개 API는 동2·남2·북2 합계만 제공한다. 구역별 단기 예측 보정에는 주차장 ID별 관측 시각과 주차 대수가 필요하다. [공식 API 안내](https://www.ksponco.or.kr/pubData/64?mid=a10106020000) |
| 권장 | 혼잡도 등급과 연계 데이터 | 첨부 등급 699행은 기간이 드문 P구역 기록이다. 매핑이 확인되면 등급 검증에 쓸 수 있다. 주차·공연·기상 연계 7,803행은 집계 기준과 누락을 검증한 뒤 분석에 사용한다. [혼잡도](https://www.data.go.kr/data/15164156/fileData.do) · [연계 데이터](https://www.data.go.kr/data/15164822/openapi.do) |
| 운영 고도화 | 교대별 가용 인원, 출차로 처리량, 대기열, 공연장 도보 거리 | 현재는 인원·최소 배치·처리량을 시뮬레이션에 직접 입력한다. 측정된 대기열이나 통과 시간이 있으면 실제 대기 예측과 검증을 할 수 있다. |

첨부 강좌 파일은 장기 수요 모델의 선택 자료다. 시간대별 방문 수요에는 반복된 수강신청 행보다 강습 회차와 실제 참석 인원 집계가 유용하다.

### 추가 자료를 확보하는 순서

1. **입출차 기록** · [문화빅데이터 플랫폼 차량 이용현황](https://www.bigdata-culture.kr/bigdata/user/data_market/detail.do?id=a2d6393d-246e-439b-8bfb-c25204e808fb)에서 로그인 후 `202501`~`202512`를 월별 CSV로 내려받는다. 여섯 달씩 내려받아 `data/raw/parking_2025_full/`에 넣는다. 2026년 이력은 같은 목록이나 [기관 개방목록](https://www.ksponco.or.kr/pubData?mid=a10106020000)에서 공개 상태를 확인한다.
2. **실제 구역 점유율과 출차 검증** · [공식 주차 안내](https://www.ksponco.or.kr/olympicpark/parkingInfo?mid=a20111000000)의 공개 면수를 먼저 확인한다. [기관 공공데이터 제공 안내](https://www.ksponco.or.kr/olympicpark/menu.es?mid=a10106010000)를 통해 주차구역 ID, 유효 기간별 운영 면수, 게이트 대응표, 15분별 구역 재차 대수, 차로별 통과 대수와 대기열을 요청한다. 차량번호 없이 구역·차로 단위 집계면 된다. 공개 실시간 API는 세 게이트 합계만 제공한다.
3. **공연 변수와 기상 예보 평가** · [공식 공연 일정](https://www.ksponco.or.kr/olympicpark/eventInfo/eventInfoList?mid=a20301010100)에서 공연장, 날짜, 회차별 시작·종료를 확인하고 공개 시각을 보존한다. 과거 일괄 자료가 필요하면 기관에 회차별 CSV를 요청한다. 기상청 [API허브의 과거 단기예보 조회](https://apihub.kma.go.kr/apiList.do?seqApi=10)에서 학습·평가일의 올림픽공원 예보 자료를 조회해 발표 시각과 유효 시각을 함께 보존한다.
4. **운영 배치 검증** · 시간대별 가용 인원·최소 배치·개방 차로는 공원 운영 담당자에게 익명 집계로 요청한다. 차량 유도 운영 전후를 평가할 때는 적용 시각과 이동 대수, 차로별 처리량을 함께 기록한다. 신청 자료를 기다리는 동안 동일 조건의 시뮬레이션으로 시연할 수 있다.

## 수집과 입력 형식

```powershell
python -m parking.sources parking
python -m parking.sources evidence
python -m parking.sources events
python -m parking.sources holiday --years 2025 2026 2027
python -m parking.sources weather --start 2025-01-01 --end 2025-12-31 --output weather_observed_2025.csv
python -m parking.sources forecast
```

첫 명령은 인증키 없이 공개 일괄 파일을 `data/raw/parking_2025.csv`로 받는다. 동일 경로에 원본이 있으면 덮어쓰지 않는다. `evidence`는 공개 CSV를, `events`는 공식 홈페이지에 게시된 향후 공연 일정을 받는다. 기상과 공휴일 명령은 환경 변수 또는 루트 `.env`의 `DATA_GO_KR_KEY`를 사용한다. 발급 키가 다르면 `HOLIDAY_API_KEY`, `ASOS_API_KEY`, `KMA_FORECAST_API_KEY`를 설정한다. `forecast`는 실행할 때마다 기존 발표 기록을 보존한다.

| 파일 | 필수 열 |
|---|---|
| `parking_2025_full/` 또는 `parking_2025.csv` (`PARKING_CSV`로 CSV·ZIP·폴더 지정 가능) | 문화데이터광장 CSV, 문화빅데이터 플랫폼 월별 CSV의 `ENTVHCL_DT,LVVHCL_DT,ENTVHCL_DOOR_NM,LVVHCL_DOOR_NM`, 또는 `entry_at,exit_at,entry_gate,exit_gate`. 기관 CSV의 `입차일시,출차일시,주차구역`만 있으면 구역 값을 두 방향에 공통 적용한다. |
| `coverage.csv` (선택) | `date` 한 열에 연속 관측을 확인한 날짜. 파일이 없으면 관측일 사이의 공백과 각 연속 구간의 첫날·마지막 날을 제외한다. |
| `congestion.csv` (선택) | `등록일,주차구역,혼잡도`를 포함한 공식 CSV. 데이터 상태에 표시한다. |
| `events.csv` (선택) | `name,venue,start_at,end_at,known_at`. 반복 공연은 회차별 행. `known_at`는 일정이 실제로 공개된 시각. |
| `events_public.csv` (선택) | `events` 명령으로 만든 공개 캘린더 스냅샷. 원문 시간표를 유지하고 화면 참고용으로 사용한다. |
| `monthly_parking.csv`, `parking_july_2024.csv` (선택) | `evidence` 명령으로 만든 공개 비교 자료. 보고서에서 별도 통계로 제공한다. |
| `holidays.csv` (선택) | `date,name`. |
| `weather_forecasts.csv` (선택) | `valid_at,issued_at,temperature,rain_probability,humidity,wind`. 관측 시각은 ISO 8601 형식, 시간대 생략 시 한국 표준시. |
| `weather_observed_2025.csv` 또는 `weather_observed.csv` (선택) | ASOS 관측 `timestamp,temperature,humidity,wind`. 학습에 사용하며 성능을 평가할 때는 관측 기상을 미래 입력에 넣지 않는다. |

## 예측과 운영안의 해석

- 15분 자료를 학습하고 30분·60분 단위에서는 입출차를 더하고 잔류량은 구간 말 값을 표시한다. 잔류량은 입출차 시각이 모두 유효한 차량을 입차 게이트에 귀속한 추정치다.
- 학습보다 뒤에 있는 날짜를 평가하고, 시간대 회귀 모델 XGBoost·LightGBM을 전일·전주 기준과 비교한다. 기본 예측은 대상별 검증 MAE가 가장 낮은 방식을 사용하며, 가장 좋은 트리 모델을 따로 확인할 수 있다. 동일 날짜 기록이 없으면 최근 또는 같은 요일 패턴을 사용한다. SARIMAX는 연속 데이터로 시간별 전체 게이트 합계만 별도 평가한다.
- 예정 공연과 기상 예보는 예측 발행 시각 이전에 알려진 기록만 모델 후보 입력이 된다. 학습 기간에 변동이 없는 변수는 제외한다. SHAP은 트리 모델의 값에 기여한 정도를 차량 대수로 보여준다.
- 차량 분산은 신규 유입 차량을 대상으로 한다. 구역별 수용 대수와 시작 차량 대수는 운영자가 설정할 수 있다. 배치 추천은 전체 인력과 최소 인원을 지키는 규칙에 따른다. 초과 차량과 미처리 출차 수요는 운영안 비교값이다.
- 발표에는 평가 구간, 제한된 표본, 예측과 실제 기록의 구분을 함께 명시한다. 기간별 CSV에는 관측이 없는 날짜를 빈 값으로 남긴다.

한국체육산업개발 데이터 전체 목록은 [데이터 카탈로그](data/kspo_dataset_catalog.txt)에 있다.
