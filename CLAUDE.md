# kcalAI-model - Knowledge Base

> 이 문서는 Claude가 프로젝트 작업 시 실수를 방지하기 위한 엄격한 기준을 제공합니다.

## 프로젝트 개요

**kcalAI-model**은 헬스케어 앱의 식단 분석 기능을 지원하는 **FastAPI 기반 AI 추론 서버**입니다. 음식 이미지 인식(Gemini 비전), 칼로리·영양 추정(식약처 DB 조회), 카카오·Apple·이메일 로그인 인증, 요금제·쿼터를 담당하며 `k-calAI-RN` 앱이 주 소비자입니다. (2026-07-12에 `/api/s3/*`(NCP Object Storage 중단)와 레거시 `/api/gpt-predict`(HF LLM 서술 생성 — 앱 미사용)를 제거했습니다. `meals.photo_s3_key` 컬럼만 선반영 상태로 남아 있습니다.)

메인 제품이 아니라 상위 앱의 기능 서버라는 위치를 유지합니다. 제품 맥락은 `docs/SERVICE_POSITIONING.md`를 참조하세요.

### 핵심 기술 스택

| 항목 | 기술 |
|------|------|
| 프레임워크 | FastAPI 0.159.1 · starlette 1.9.0 (2026-10-22 — 0.118·0.48 에서, 운영 3.12 이전 뒤) |
| 언어 | Python (로컬 확인: 3.13.5) |
| ASGI 서버 | uvicorn 0.37.0 |
| ORM | SQLAlchemy 2.0.36 (`DeclarativeBase`, `Mapped`) |
| 데이터베이스 | PostgreSQL 16 (docker-compose) |
| 인증 | 카카오 로그인 (REST, 서버 주도 OAuth) — `services/kakao_client.py` · **Sign in with Apple** (iOS, identity token 검증 — PyJWT) — `services/apple_client.py` · **이메일+비밀번호** (6자리 코드 메일 확인, scrypt — stdlib) — `services/mail_client.py`(SMTP) |
| 이미지 인식 | Google Gemini 비전 (`google-genai`, 단일 백엔드) — `services/gemini_vision_service.py` |
| 영양 추정 | 식약처 DB 조회가 원칙. **미등록 라벨만** Gemini로 1회 추정 후 DB 동결 — `services/gemini_nutrition_service.py` (19장) |
| Gemini 공용 어댑터 | 클라이언트·재시도·structured JSON 파싱 — `services/gemini_client.py` (비전·영양 추정이 공유) |
| 유료 구독 | **App Store 인앱 구독(플러스)** — App Store Server API 조회(ES256 JWT, PyJWT·requests) `services/appstore_client.py` (32장) · **Google Play 구독(플러스)** — Play Developer API `subscriptionsv2.get`·`acknowledge`(서비스 계정, google-auth·requests) `services/play_client.py` (33장). 결제 1건마다의 이력은 스토어 원장 `store_transactions`(Apple 거래 이력·Google `orders.get`, 35장). 토스 자동결제는 신규 판매를 닫고 원장·환불만 유지 (24·29장) |
| 설정 로딩 | `python-dotenv`의 `load_dotenv()` |
| 배포 | AWS Lightsail (Ubuntu, systemd + Caddy) — `deploy/DEPLOY.md` |
| 테스트 | pytest (`venv/bin/python -m pytest`) |

> **2026-07-12: YOLO/torch 완전 제거.** Lightsail 경량 배포를 위해 `services/predict_service.py`(ultralytics/torch/transformers)와 `runs/` 가중치(70MB)를 삭제하고, 이미지 인식을 **Gemini 단일 백엔드**로 전환했습니다. venv 1.3GB→~200MB. estimate/추천은 식약처 DB·정적 데이터라 이 제거에 무영향입니다.

---

## 빌드 및 실행 명령어

```bash
# 1. DB 기동 (필수 - startup 시 init_db 가 연결을 시도함)
docker compose up -d postgres

# 2. 가상환경 + 의존성
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

# 3. 환경변수 (모두 선택값 — 기본값 폴백이 있어 .env 없이도 로컬 기동됩니다)
cp .env.example .env

# 4. 서버 실행 (반드시 저장소 루트에서)
uvicorn main:app --reload --port 8000

# 5. API 문서
open http://127.0.0.1:8000/docs
```

**워크스페이스 원클릭 실행기**: `../dev.sh` (Postgres + 서버 + Expo 앱). `../dev.sh server`로 서버만 띄울 수 있습니다.

**로컬 로그인** (카카오 우회 — 알려진 문제 12): **`../dev.sh`(ios·android·web·start)가 자동으로 합니다** (2026-09-13). 개발 계정 `local-dev:demo`의 세션을 `task-logs/dev-session-<label>.json`(권한 600)에 저장해 두고 기동마다 재사용하며, 서버가 거부할 때(만료·로그아웃 폐기·DB 초기화)만 다시 받습니다. 앱은 `EXPO_PUBLIC_DEV_AUTH_SESSION`을 `__DEV__`에서만 읽습니다. 끄기 `DEV_LOGIN=0`, 다른 계정 `DEV_LOGIN_LABEL=ckd`. 수동으로는 `venv/bin/python scripts/dev_login.py --conditions ckd` — 실제 가입·로그인 경로를 그대로 태워 세션을 발급하고, 온보딩 가드를 통과하도록 프로필·목표·민감정보 동의까지 채웁니다. **이미 있는 계정은 프로필·목표·질병을 덮지 않습니다**(없는 것만 채우고, 질병은 `--conditions`를 줬을 때만 교체). 출력된 `localStorage.setItem(...)` 한 줄을 앱 오리진(기본 `http://localhost:8081`) 브라우저 콘솔에 붙여넣으면 로그인 상태가 됩니다(`--json`은 세션 JSON만 출력). 계정은 `local-dev:<label>`로 구분되며 **`APP_ENV=production`이면 실행을 거부**합니다.

**식약처 음식 DB 적재** (칼로리 측정 `/api/nutrition/estimate`과 식단 추천의 데이터 원천 — 둘 다 LLM 없이 이 DB만 씁니다, `docs/DATA_MODEL.md` 12·13장): `venv/bin/python scripts/import_mfds_food.py <식약처 음식 CSV 경로>` — 저장소 루트에서 실행, idempotent upsert(재실행 안전). 원본 CSV(`../data/`)는 커밋하지 않습니다.

> **동명 다중 행 규칙 (2026-07-25)**: 원본은 같은 식품명이 여러 행이고(고유 15,568건 중 **1,717건**, 식품중량 최대 19.7배 차이), 예전엔 "먼저 나온 행"을 골라 **CSV 순서가 값을 정했다** — 라면이 226.6 ml 행으로 들어와 나트륨 290 mg 이 되면서 고나트륨 경고가 침묵한 사고의 원인이다. 지금은 **완전 중복을 걷어낸 뒤 1인분 kcal 중앙 순위 행을 통째로** 고른다(짝수면 큰 쪽 — 과소평가가 더 위험하다). 값을 영양소별 중앙값으로 섞지 않는 이유는 **존재하지 않는 조합**이 만들어지기 때문이다.
>
> ⚠️ **재임포트 후에는 반드시 이 순서로 후속 스크립트를 다시 돌립니다** (임포트가 mfds 행을 덮어씁니다): `import_mfds_food.py` → `normalize_serving_size.py` → `correct_common_foods.py` → `backfill_curated_nutrients.py`
>
> ⚠️ **운영 서버에서는 4번(backfill)을 직접 돌릴 수 없습니다** — 원본 공공 CSV 를 서버에 두지 않기 때문입니다. 반드시 **로컬에서 `--emit-sql <경로>`로 SQL 을 뽑아 운영에 적용**하세요. 2026-07-25에 이 단계를 빠뜨려 운영 curated 100행의 나트륨·칼륨이 전부 비었고, 국·탕·찌개·과일에서 CKD·고혈압 경고가 침묵했습니다(2026-07-22 사건의 재발). 지금은 원본을 못 찾으면 스크립트가 **중단**하지만, 절차 자체를 기억하는 편이 낫습니다.

**식약처 가공식품 DB 선별 적재** (음료·주류·과자·조미료 보강, estimate 전용 — 추천 후보에는 안 들어갑니다, `docs/DATA_MODEL.md` 14장): `venv/bin/python scripts/import_mfds_processed.py <가공식품 xlsx 경로>` — 대표식품명 단위 중앙값 집계(249행), 기존 mfds(요리)·curated 행은 덮지 않습니다.

**원재료성식품 DB 적재** (원물 과일·채소·견과·수산물 보강, estimate 전용, `docs/DATA_MODEL.md` 14장): `venv/bin/python scripts/import_mfds_raw.py <농진청 CSV> <해수부 CSV>` — 일반명 중앙값 집계(1,384행), '생것' 우선·차류는 추출만. 요리·가공식품 행은 덮지 않습니다.

**curated 시드 적재** (식약처 범위 밖 라벨 — 외국 요리·생선/일반명 한식·간식·음료 보강, estimate 전용, `docs/DATA_MODEL.md` 14장): `venv/bin/python scripts/seed_curated_foods.py` — 데이터는 스크립트에 인라인으로 커밋(외부 파일 불필요), `source='curated'` 멱등 upsert, `WHERE source='curated'`라 mfds 행은 안 건드립니다. 항목은 스크립트의 `CURATED_FOODS`에 추가하면 됩니다.

**자주 먹는 음식 1인분 보정** (식약처 식품중량이 비현실적으로 작아 과소평가되던 요리·원물의 1인분을 현실화 — "칼로리가 너무 작게 나온다" 해소, `docs/DATA_MODEL.md` 14장): `venv/bin/python scripts/correct_common_foods.py` — 데이터 인라인, **source 제한 없이 덮어써** mfds/raw 행도 보정하고 `source='curated'`로 바꿔 재적재에도 유지합니다. 계산 **모델(1인분×serving_ratio)은 불변**이고 값만 보정합니다(제육볶음 202→430·떡볶이 193→360·사과 52→95 등 31건). 항목·값은 `CORRECTIONS`에서 조정합니다. **`NUTRIENT_OVERRIDES`**(2026-07-23)는 backfill 로도 못 고치는 영양소의 수동 교정입니다 — 원본 CSV 의 동명 행 자체가 그 음식을 대표하지 못할 때 **같은 CSV 안의 다른 행**에서 값을 가져옵니다(라면: 226.6ml 행이 임포트돼 383kcal·Na 290mg 이던 것을 550g 행 기준 451kcal·Na 1,557mg 으로 교정). **넣으면 영양소 7종을 전부 넣습니다** — backfill 은 `sodium_mg IS NULL` 행만 채우므로 나트륨만 넣으면 칼륨·인이 영영 빕니다(라면이 07-25~10-17 그 상태였고, 지금은 스크립트가 일부만 넣으면 중단합니다). 2026-10-17: 짬뽕(637ml 행 → 같은 CSV 1000ml 행, 860kcal·Na 1,950mg)·육개장(대표식품명 변형 13행이 섞인 중앙값 → 정확히 '육개장'인 440g 행, Na 684→804mg) 추가.

**다인분 제품의 1인분 정상화** (홀케이크·피자 한 판이 "1인분"으로 들어온 행을 「식품등의 표시기준」[별표 3] 1회 섭취참고량으로 되돌린다 — 빵류 70 g·피자 150 g): `venv/bin/python scripts/normalize_serving_size.py` (`--dry-run` 먼저). 멱등이며 `source='curated'`는 제외합니다. ⚠️ **식품군 단위로 캡을 씌우지 마세요** — 같은 '빵 및 과자류' 안에 햄버거(1인분이 맞다)와 홀케이크(다인분)가 함께 있고, 음료 473 ml는 카페 그란데 한 잔입니다. 제품명이 스스로 다인분임을 밝히는 것만 고칩니다 (`docs/CHRONIC_NUTRITION_SOURCES.md` §2-5).

**curated 결측 영양소 되채우기** (`correct_common_foods.py` 실행 후 **반드시 이어서** 실행 — `docs/PRODUCT_STRATEGY.md` §5-2): `venv/bin/python scripts/backfill_curated_nutrients.py` (`--dry-run` 으로 먼저 확인, `--emit-sql <경로>` 로 운영 적용용 SQL 생성). 보정 스크립트가 비운 나트륨·칼륨·인을 원본 공공 CSV에서 **무게 비율로** 되채운다(칼로리 비율이 아니다). 정확 일치만 쓰고 '생것' 행을 우선한다 — 이 규칙이 없으면 바나나에 말린것이 섞여 칼륨이 2배로 부풀려진다. 멱등.

**결제 환불** (약관의 환불 규정을 **이행하는 수단** — `docs/LEGAL_COMPLIANCE.md` §2): `venv/bin/python scripts/refund_payment.py` (인자 없이 실행하면 환불 가능한 결제 목록, `--payment-id`·`--reason` 지정 후 `--yes` 로 실행). **실행하면 실제로 돈이 나갑니다.** 상점관리자에서 직접 취소해도 이제 웹훅이 원장에 반영하지만(29장), 그건 **토스 상점관리자에 웹훅 URL을 등록한 뒤**의 이야기입니다. 등록 전에는 이 스크립트가 원장을 맞추는 유일한 경로입니다.

**메일로 받은 탈퇴 요청 처리** (Google Play 계정 삭제 요건 — 고객 지원 페이지가 "앱 없이도 메일로 요청하면 늦어도 10일 안에 처리"를 약속한다, 앱 `docs/PLAY_STORE_SUBMISSION.md` §1-②): `venv/bin/python scripts/delete_member.py --find "닉네임 또는 가입 이메일"` → `--user-id N`(확인) → `--user-id N --yes`(실행). 운영은 `sudo -u kcalai`. 앱의 회원 탈퇴와 **같은 함수**(`account_service.delete_account` — 파기·원장 처리·카카오 unlink·Apple 토큰 폐기)를 부른다. 본인 확인(요청 메일 주소·로그인 방법·닉네임 대조)은 사람이 한다. **되돌릴 수 없다.**

**자동결제 갱신 배치** (청구 예정일이 지난 구독을 청구 — `docs/DATA_MODEL.md` 24장): `venv/bin/python scripts/charge_due_subscriptions.py` — 저장소 루트에서 실행, **멱등**(성공 건은 `next_billing_at`이 한 달 뒤로 밀려 재실행 시 대상에서 빠짐). 한 건의 실패가 배치를 멈추지 않으며 실패 건은 `past_due`로 다음날 재시도합니다. `TOSS_SECRET_KEY` 미설정 시 실행을 거부합니다(exit 1). **실행하면 실제 결제가 일어납니다.** 운영에는 **cron으로 등록되어 있습니다**(매일 UTC 19:00 = KST 04:00) — 정의는 `deploy/kcalai.cron`이고 `provision.sh`가 `/etc/cron.d/kcalai`로 설치합니다. ⚠️ **`crontab -e`로 손으로 넣지 마세요** — 재구축과 함께 사라집니다(2026-07-26 이전이 그 상태였고, 등록 0건인 채 유료 구독이 청구 예정을 달고 있었습니다).

**만료 인증 데이터 정리 배치** (`kakao_link_codes`·`email_verification_codes`·`auth_sessions` 무한 누적 방지, cron 등록됨 — `deploy/kcalai.cron`): `venv/bin/python scripts/purge_expired_auth.py` — 만료 코드(연동·이메일 코드 모두 발급 1일 뒤)·만료·폐기 세션(7일 뒤)을 물리 삭제, 멱등. **탈퇴로 삭제 처리된 결제 기록(`store_transactions`)도 결제일로부터 5년이 지나면 여기서 물리 삭제한다**(처리방침 1.6 8항 — DATA_MODEL 35-4). 정기 실행(cron/systemd)을 권장. 보존창은 `services/auth_service.py`의 `CODE_RETENTION_DAYS`·`SESSION_RETENTION_DAYS`.

### 반드시 저장소 루트에서 실행할 것

`load_dotenv()`가 **cwd 기준**으로 `.env`를 찾습니다(`database.py`·`crypto.py`). 저장소 루트가 아닌 곳에서 실행하면 `.env`를 못 찾아 설정이 기본값으로 떨어집니다.

다른 cwd에서 uvicorn을 띄우면 import 단계에서 실패합니다.

### 검증 명령어

| 목적 | 명령어 |
|------|--------|
| 테스트 | `venv/bin/python -m pytest` (의존성: `venv/bin/pip install -r requirements-dev.txt`) |
| 운영 파이썬(3.12) 호환 | `uv run --no-project --python 3.12 --with-requirements requirements.txt --with-requirements requirements-dev.txt python -m pytest -q -p no:cacheprovider` — **배포 전 필수.** 로컬 venv 는 3.13 이라 운영에 없는 문법을 못 잡는다(2026-09-15 운영이 3.10 일 때 `StrEnum` 으로 502 — 2026-10-22 Ubuntu 24.04·3.12 로 이전) |
| 린트 | 없음 |
| 포맷 | 없음 |

테스트는 Postgres에 붙습니다 (인증 로직의 tz-aware datetime 충실도). 각 테스트는 외부 트랜잭션 + SAVEPOINT 롤백으로 격리되어 대상 DB를 오염시키지 않습니다. 공유 DB의 기존 데이터와 번호가 겹칠 수 있으니, 깔끔한 격리가 필요하면 `TEST_DATABASE_URL`로 전용 DB를 지정하세요. 현재 **719건**(2026-12-20 — 한 끼 양을 모르는 행을 추천하지 않는다 `test_recommendation_pool_order.py` · 2026-12-13 — 보안 점검 수정: 화소 폭탄 400·인증 동시 요청 잠금 `test_auth_race.py`·`/api/auth/*` IP 속도 제한·LLM 추정 하루 상한 `test_nutrition_estimate_quota.py`·멤버 제거 시 초대 코드 교체 `test_group_service.py`·unlink 로그 회원번호 가림 `test_kakao_client.py`)이며 커버리지는 `test_citations.py`(**출처 링크 — 화면에 나가는 근거 문장마다 원문 링크가 걸린다**, 34장), `test_play_purchase.py`(**Google Play 구독 — 남의 토큰·다른 회원의 obfuscatedAccountId·남의 linkedPurchaseToken 은 409·PENDING 400·플러스 아닌 상품 400·acknowledge 는 서버가·알림 본문은 믿지 않고 재조회로만 갱신·원장에 없는 토큰은 Google 미호출·갱신 배치가 Play 를 청구하지 않음·토큰은 앞 8자만 로그·**주문 조회는 acknowledge 전**·스토어 원장은 탈퇴 회원 행을 새 회원에게 잇지 않음**, 33·35장), `test_appstore_purchase.py`(**App Store 구독 — 남의 구독은 409·알림 본문은 믿지 않고 재조회로만 갱신·모르는 거래는 Apple 미호출·갱신 배치가 IAP 를 청구하지 않음·샌드박스 폴백(운영 4040010·출시 전 401)·토큰 미유출**, 32장), `test_report_range.py`(리포트 기간 — 무료 14·플러스 365 자르기·기본 기간·구간 비교 402, 32-5), `test_email_auth.py`(**이메일 가입 — 코드 5회 대입 차단·닉네임 중복확인은 코드가 있어야 하고 시도 횟수를 쓴다·가입 여부가 응답으로 새지 않는다·로그인 잠금·재설정 시 세션 폐기·평문 SMTP 거부**, 21장), `test_diabetes_food_rules.py`(당뇨 — 첨가당 이름 축·등급 부재·단위, 16장), `test_meal_ordering.py`(하루 끼니 목록 순서 — 같은 시각이면 만든 순, 4장), `test_auth_service.py`·`test_auth_api.py`(카카오 로그인, 21장), `test_apple_auth.py`(**Apple 로그인 — 만료·aud·iss·서명 위조·alg none 이 전부 400**, 탈퇴 시 토큰 폐기, 21장), `test_subscription_service.py`(요금제·쿼터, 20장), `test_billing_service.py`(자동결제, 24장), `test_billing_webhook.py`(**웹훅 본문으로는 원장을 바꿀 수 없다**, 29장), `test_toss_client.py`(**토스 어댑터의 비밀값 미유출**, 2026-07-16), `test_payment_service.py`(결제 내역, 23장), `test_crypto.py`, `test_upload_validation.py`, `test_strip_metadata.py`(**Gemini 로 보내는 사진에서 EXIF·GPS 가 빠진다** — App Store 5.1.2(i)), `test_web_spa.py`, `test_day_nutrition.py`(하루 질환 축 — 병기별 기준선, 28장)입니다.
| 카카오 설정 진단 | `venv/bin/python scripts/check_kakao_config.py` (읽기 전용. 로그인 실패 시 **원인 판정** — 허용 IP 미등록/키 종류 혼동) |
| 수동 검증 | `uvicorn main:app` 기동 + `/docs` 200 + `curl` 요청 |

---

## 환경변수

`load_dotenv()`는 `database.py`와 `crypto.py`에서 호출됩니다(둘 다 설정을 읽는 최하위 모듈, 멱등). cwd 기준으로 `.env`를 찾으므로 저장소 루트에서 실행합니다.

| 변수 | 필수 | 기본값 | 읽는 곳 |
|------|:----:|--------|---------|
| `DATABASE_URL` | 아니오 | `postgresql+psycopg2://kcal:kcal@localhost:5432/kcal` | `database.py:8` |
| `AUTH_SESSION_TTL_DAYS` | 아니오 | `30` | `services/auth_service.py:14` |
| `AUTH_CODE_PEPPER` | 아니오 | `development-only-pepper` | 세션·연동코드 해시와 **OAuth state 서명**에 쓰인다. 운영에서 **반드시 교체** — 기본값이면 기동 실패 |
| `APP_ENV` | 아니오 | `development` | `main.py` — `production`이면 인증 설정 fail-fast + CORS localhost 정규식 비활성 (2026-07-12) |
| `CORS_ALLOW_ORIGINS` | 아니오 | localhost:3000,5173 | `main.py` — production에서는 이 명시 목록만 허용 |
| `PREDICT_MAX_UPLOAD_MB` | 아니오 | `10` | `api/predict_api.py` — 업로드 상한(초과 시 413). 리버스 프록시 `client_max_body_size`와 함께 방어 |
| `HEALTH_ENCRYPTION_KEY` | 아니오 | 개발 기본키 | `crypto.py` — 민감정보(혈액형·질병·알러지) AES-256-GCM 키(base64 32B). `APP_ENV=production`이면 기본키일 때 기동 실패 |
| `GEMINI_API_KEY` | 사실상 예 | 없음 | `services/gemini_client.py` — 이미지 인식(단일 백엔드)에 필요. `APP_ENV=production`이면 없을 때 기동 실패. **로그·응답에 미노출** |
| `GEMINI_MODEL` | 아니오 | `gemini-flash-latest` | 〃 — 재현성 필요 시 핀 버전(예: `gemini-3.5-flash`) |
| `GEMINI_TIMEOUT_MS` | 아니오 | `15000` | 〃 — Gemini 호출 타임아웃(ms) |
| `TOSS_SECRET_KEY` | 아니오 | 없음 | `services/toss_client.py` — 자동결제. **비밀값.** 이 값만으로 임의 청구가 가능하다. Basic `base64("{키}:")` 인증. **2026-09-29부터 운영 기동이 요구하지 않는다** — 유료화는 인앱 결제로 하고 웹 결제는 닫았다. 비우면 `/api/billing/*` 가 503. **로그·응답에 미노출** |
| `TOSS_CLIENT_KEY` | production 예 | 없음 | 〃 — **공개값.** 결제창 SDK 초기화용으로 `/api/billing/checkout` 응답에 실려 앱에 내려간다 |
| `TOSS_TIMEOUT_SECONDS` | 아니오 | `10` | 〃 — 토스 호출 타임아웃(초) |
| `KAKAO_REST_API_KEY` | 예 | 없음 | `services/kakao_client.py` — 인가 URL에 실려 나가는 **공개값** |
| `KAKAO_CLIENT_SECRET` | 예 | 없음 | 〃 — **비밀값.** 신규 REST 키는 기본 활성이라 없으면 토큰 교환 실패 |
| `KAKAO_ADMIN_KEY` | 예 | 없음 | 〃 — **비밀값.** 회원 탈퇴 시 카카오 연결 끊기(unlink) |
| `KAKAO_REDIRECT_URI` | 예 | localhost | 〃 — 카카오 콘솔 등록값과 **문자 단위로 동일**해야 한다(다르면 KOE006). 운영은 https 강제 |
| `APP_DEEPLINK_SCHEME` | 아니오 | `kcalairn` | `api/auth_api.py` — 콜백이 앱으로 되돌아가는 딥링크 스킴 |
| `APPLE_BUNDLE_ID` | 아니오 | `com.kcalai.kcalairn` | `services/apple_client.py` — identity token 의 `aud` 이자 토큰 교환·폐기의 `client_id`. 앱 `app.json`의 `bundleIdentifier`와 같아야 한다 |
| `APPLE_TEAM_ID` | 아니오 | 없음 | 〃 — client secret(ES256 JWT)의 `iss` |
| `APPLE_SIWA_KEY_ID` | 아니오 | 없음 | 〃 — Sign in with Apple 키 ID (client secret 헤더 `kid`) |
| `APPLE_SIWA_PRIVATE_KEY_B64` | 아니오 | 없음 | 〃 — **비밀값.** `.p8` 내용을 base64 한 줄로(`base64 -i AuthKey_XXXX.p8 \| tr -d '\n'`). 키 **파일**로 두지 않는다 — 배포가 작업 트리를 `rsync --delete` 해서 지워진다(`.env`는 보존). **위 셋이 비면 Apple 로그인(토큰 검증)은 되지만 Apple 가입은 503** — 가입 때 받아 둔 refresh token 이 있어야 탈퇴 때 폐기할 수 있다. 운영 기동 검사에는 넣지 않았다. **운영 `.env`에 2026-10-05 넣음** |
| `APPLE_IAP_KEY_ID`·`APPLE_IAP_ISSUER_ID` | 아니오 | 없음 | `services/appstore_client.py` — App Store Server API 인증 JWT(ES256)의 `kid`·`iss`. **인앱 결제 키**라 SIWA 키와 다르다 (32-3) |
| `APPLE_IAP_PRIVATE_KEY_B64` | 아니오 | 없음 | 〃 — **비밀값.** 인앱 결제 `.p8` 을 base64 한 줄로. **셋이 비면 `/api/billing/appstore/verify`·알림 재조회가 503**(구매 확인 불가). 운영 기동 검사에는 넣지 않았다. **로그·응답에 미노출** |
| `GOOGLE_PLAY_SERVICE_ACCOUNT_B64` | 아니오 | 없음 | `services/play_client.py` — **비밀값.** Play Developer API 를 부를 서비스 계정 JSON 을 base64 한 줄로(`base64 -i play-service-account.json \| tr -d '\n'`). 서비스 계정에 Play Console '재무 데이터 보기'·'주문 및 구독 관리' 권한이 있어야 한다. **비면 `/api/billing/play/verify`·RTDN 재조회가 503**. 운영 기동 검사에는 넣지 않았다. **로그·응답에 미노출**(구매 토큰도 앞 8자만) (33-5) |
| `GOOGLE_PLAY_PACKAGE_NAME` | 아니오 | `com.kcalai.kcalairn` | 〃 — 조회 URL 의 패키지 이름. RTDN 의 `packageName` 이 이 값이 아니면 버린다 |
| `SMTP_HOST`·`SMTP_PORT`(465)·`SMTP_USERNAME`·`SMTP_PASSWORD`·`MAIL_FROM` | 아니오 | 없음 | `services/mail_client.py` — 이메일 가입·재설정 인증 메일. **`SMTP_PASSWORD`는 비밀값.** 운영은 네이버 메일 SMTP(`smtp.naver.com:465`, 네이버 메일 설정에서 POP3/SMTP 사용 켜기, 2단계 인증 계정은 애플리케이션 비밀번호). 465 외 포트는 **STARTTLS 필수**(평문은 localhost 만). 비면 이메일 가입·재설정만 **503** — 카카오·Apple 은 그대로라 운영 기동 검사에는 넣지 않았다. ⚠️ SMTP 제공자를 바꾸면 처리방침 5장(위탁)·6장(국외 이전)을 함께 고친다 |
| `MAIL_DAILY_LIMIT` | 아니오 | `300` | `services/auth_service.py` — 발송 계정 전체의 지난 24시간 인증 메일 한도(넘으면 503). 제공자의 하루 발송 한도보다 낮게 |
| `AIHUB_API_KEY` | — | — | `.env`에만 있고 **코드에서 미사용** |

(`ACCESS_KEY` 등 S3 자격증명 5종은 S3 제거로 더 이상 읽지 않습니다 — `.env`에 남아 있어도 무해합니다.)

---

## API 목록 (openapi.json 실측, 2026-10-20 기준 경로 **72개** · 오퍼레이션 95개)

계약 상세는 `docs/DATA_MODEL.md`가 정본입니다 (4장 CRUD, 7장 사용자 층, 9장 그룹·반려동물, 10장 메타, 11장 식단 추천, 15장 추이 집계, 16장 기록 경고 판정, 17장 그룹 라이프사이클, 18장 회원 탈퇴·펫 권장 칼로리, 23장 결제 내역, **24장 자동결제**, **29장 결제 웹훅**, 31장 진료 일정, **32장 플러스 — App Store 구독·리포트 기간·진료 이력**, **33장 플러스 — Google Play 구독**, **35장 스토어 결제 원장**).

| 도메인 | 라우트 | 정의 파일 |
|--------|--------|-----------|
| Auth | `GET /api/auth/kakao/start` · `GET /api/auth/kakao/callback` · `POST /api/auth/kakao/login` · `POST /api/auth/kakao/signup` · `POST /api/auth/apple/login` (미가입 **404** · 토큰 무효 400 · Apple 공개키 조회 실패 503) · `POST /api/auth/apple/signup` (SIWA 설정 없으면 503) · `POST /api/auth/email/signup/code`·`signup/verify`·`signup/nickname`(닉네임 중복확인 — 확인된 가입 코드 필요)·`signup`·`login`·`password-reset/code`·`password-reset` (이메일 — 코드 요청 **429**·오늘 전체 발송 한도 **503**, 나머지 실패 400. **메일은 응답 뒤에 보낸다**(2026-10-17) — 응답이 SMTP 를 기다리면 회원 ~600ms·비회원 재설정 ~10ms 로 가입 여부가 시간으로 새서다. 그래서 SMTP 장애는 503 이 아니라 200 + 에러 로그다. 21장 '이메일 가입') · `POST /api/auth/logout` · **이 라우터 전체에 IP 당 분당 10회 → 429**(2026-12-13 — `api/dependencies.limit_auth_rate`, 메모리 고정 창, 21장) | `api/auth_api.py` |
| Subscription | `GET /api/plans` (**무인증** — 가입 화면이 로그인 전에 그린다. 2026-10-06부터 lite·plus 둘) · `GET·PUT /api/me/subscription` (**PUT은 무료(lite) 다운그레이드만** — 유료 전환은 400, 결제를 거쳐야 한다. 24장. **GET 응답에 `provider`·`store_product_id`·`is_trial`·`app_account_token` 추가** — 32-3. `provider` 는 toss·appstore·**play**(33장)·review·null) | `api/subscription_api.py` |
| Payments | `GET /api/payments` (내 결제 내역, 최신순) · `GET /api/payments/{id}` (본인 것만, 없거나 남의 것이면 **404** 존재 은닉) — **읽기 전용 조회**. 원장은 빌링 흐름(24장)이 쓴다 (DATA_MODEL 23장) | `api/payment_api.py` |
| Billing | `POST /api/billing/checkout` (결제창 값 발급) · `POST /api/billing/confirm` (카드 등록 + 최초 청구 → 구독 활성화) · `POST /api/billing/cancel` (자동갱신 해지, 기간까지는 유료) — 셋 다 Bearer. **금액은 서버가 `plans.price_krw`에서 정한다**(요청에 금액 필드 없음). 실패: 400 · **502**(결제사 오류) · 503(키 미설정) (DATA_MODEL 24장) · `POST /api/billing/webhook` (**무인증** — 토스가 부른다. 본문에서 `orderId`만 읽고 상태는 서버가 토스에 다시 조회해 확인한다. 200=처리·재전송 불필요 / 502·503=판단 못 함·재전송 유도. DATA_MODEL **29장**) · `POST /api/billing/appstore/verify` (Bearer, `{transaction_id}` 숫자 → `MySubscriptionResponse`. 서버가 Apple 에 다시 조회해 플러스를 붙인다 — 400 플러스 상품 아님·번들 불일치·거래 없음 / **409 다른 회원의 구독** / 503 인앱 결제 키 미설정·Apple 조회 실패. 32-3) · `POST /api/billing/appstore/notifications` (**무인증** — Apple 이 부른다. `{signedPayload}` 에서 거래 번호만 꺼내 원장에 있을 때만 재조회 → 200 `{}` / 503. 32-4) · `POST /api/billing/play/verify` (Bearer, `{product_id, purchase_token}` — 토큰은 `[A-Za-z0-9._:-]` 1~512자, 밖은 422 → `MySubscriptionResponse`. 서버가 Google 에 다시 조회하고 **acknowledge 도 서버가** 한다 — 400 플러스 상품 아님·구매 없음·결제 대기(PENDING) / **409 다른 회원의 구독** / 503 서비스 계정 미설정·Google 조회 실패. 33-3) · `POST /api/billing/play/notifications` (**무인증** — Pub/Sub push. `message.data` 에서 우리 패키지의 구매 토큰만 꺼내 원장에 있을 때만 재조회 → 200 `{}` / 503. 33-4) | `api/billing_api.py` |
| Predict | `POST /api/predict` (Bearer 필수, `sensitive_health` 동의 불필요, 업로드 검증 413/415/400. 사진 1장에서 **서로 다른 음식들**을 각각 인식해 `foods`(label·score·portion_g, 최대 10)로 반환 — 한 음식의 후보 나열이 아니다, 22장. **요금제 일일 쿼터 선차감 → 초과 시 402**(쿼터는 사진당 1건, 음식 개수 무관), 인식 실패 시 환불. **Gemini 로는 EXIF(촬영 위치 등)를 지운 JPEG 만 보낸다** — `strip_metadata`, LEGAL_COMPLIANCE §6-7. 응답 후 **백그라운드로 인식된 전 음식 라벨을 영양 DB에 적재** — `prewarm_labels`, 19장) | `api/predict_api.py` |
| Nutrition | `POST /api/nutrition/estimate` (Bearer만 — 질병·알러지 미사용이라 동의 불필요. 미등록 라벨은 LLM 1회 추정 후 `source='llm'`로 동결 적재, 실패 404 / 추정 백엔드 장애 503 — `docs/DATA_MODEL.md` 19장. **LLM 추정은 회원별 하루 20건**(넘으면 같은 404 — 리비전 0034 `vision_usage_daily.estimate_count`, 2026-12-13). **응답에 `serving_size_g: float\|None`**(1인분이 몇 g, ml은 밀도≈1로 g 취급, 미상 NULL)이 있어 앱이 사용자 입력 g으로 kcal을 재환산한다 — 리비전 0019, 앱 계약 변경) · `POST /api/nutrition/warnings` (Bearer + `sensitive_health` 동의 필수. **2026-07-22: 응답에 `notice: string|null` 추가**(`warnings` 배열 불변) + **고혈압 나트륨 등급** — 나트륨 `tier`는 고혈압·당뇨에만 매긴다(CKD는 병기별로 상한이 갈려 등급 없음). 1인분 경계는 지침 컷오프가 아닌 정책값이라 `notice` 고지가 필수다 — `docs/CHRONIC_NUTRITION_SOURCES.md` §6) | `api/nutrition_api.py` |
| Health | `GET·PUT /api/me/profile` · `GET·PUT /api/me/goal` · `GET /api/me/summary` (**2026-07-23: `nutrients` 추가** — 질환 축 하루 누적. 나트륨만 `limit_mg`(상한 대비 게이지), 칼륨·인은 수치와 투석 참고치만. 해당 질환 없으면 null. `docs/DATA_MODEL.md` 28장) · `GET /api/me/trends`(**2026-07-25: `nutrients` 추가** — 질환 축 기간 추이) · `GET /api/me/report`(**진료 지참용 기간 리포트** — 질환·병기·축 요약·끼니 상세, 웹에서 인쇄/PDF. **2026-10-06: `start_date`·`end_date` 생략 가능, 요금제 상한(무료 14 · 약관 1.4 이전 가입 30 · 플러스 365일)을 넘으면 시작일을 당겨 자르고 응답 `range` 에 근거를 싣는다** — 32-5) · `GET /api/me/report/compare`(지난 진료 구간과 이번 구간, **플러스 전용 — 무료 402 `resource=report_compare`**) · `POST·GET /api/meals` · `PUT·DELETE /api/meals/{meal_id}` · `POST·GET /api/weights` | `api/health_api.py` |
| Consent | `GET·POST /api/me/consents` (**2026-09-13: 각 항목에 `is_current` 추가** — 버전이 낡은 민감정보 동의는 재동의 전까지 무효, 403 문구가 "동의 내용이 바뀌었어요"로 갈린다. DATA_MODEL 7장) · `POST /api/me/consents/revoke` · `GET·PUT /api/me/health-profile` (**2026-07-23: `ckd_stage` 추가** — 신장병 병기, 비암호화 기능 키. ⚠️ 이 PUT은 **전체 교체**라 병기만 바꿀 때도 혈액형·Rh를 함께 보낸다) · `GET·PUT /api/me/conditions` · `GET·PUT /api/me/allergies` | `api/consent_api.py` |
| Groups | `POST·GET /api/groups` · `POST /api/groups/join` · `GET·DELETE /api/groups/{group_id}` · `DELETE /api/groups/{group_id}/members/me` · `DELETE /api/groups/{group_id}/members/{user_id}` · `POST /api/groups/{group_id}/pets` · `DELETE /api/groups/{group_id}/pets/{pet_id}` | `api/group_api.py` |
| Pets | `POST·GET /api/pets` · `PUT·DELETE /api/pets/{pet_id}` · `POST·GET /api/pets/{pet_id}/feedings` | `api/pet_api.py` |
| Meta | `GET /api/meta/options` (**2026-07-23: `ckd_stages` 추가** — 병기 3종. 지침에서 온 고정값이지만 라벨은 서버가 정한다) · `GET /api/health` (**무인증**, 외부 가동 확인 — DB까지 닿으면 200, 아니면 503. 요청 로그에 남기지 않는다. `deploy/DEPLOY.md` 6장) | `api/meta_api.py` |
| Account | `DELETE /api/me` (회원 탈퇴 — 개인 데이터 전부 물리 삭제, 소유 그룹은 그룹째 삭제. `docs/DATA_MODEL.md` 18장) | `api/account_api.py` |
| Exercises | `GET /api/exercise-types` · `POST·GET /api/exercises` · `PUT·DELETE /api/exercises/{id}` · `GET /api/me/exercise-summary` · `GET·PUT /api/me/exercise-goal` (운동 기록·주간 목표 — 식단과 같은 규약: UTC 자정 경계·soft delete·404 존재 은닉. **플랫폼 중립** — 앱·웹 동일, 기기 연동은 `source`가 느는 입력 경로일 뿐. DATA_MODEL 25장, `docs/ACTIVITY_GUIDANCE.md`) | `api/exercise_api.py` |
| Challenges | `POST·GET /api/groups/{id}/challenges` · `GET·DELETE /api/groups/{id}/challenges/{cid}` (그룹 운동 챌린지. ⚠️ **순위는 제3자 노출**이라 `group_activity_share` 동의자만 담긴다 — DATA_MODEL 26장) | `api/challenge_api.py` |
| Citations | `GET /api/citations` (서버가 쓰는 근거 문헌 전체 — 앱 '근거와 출처' 화면. Bearer, 동의 불필요. 2026-10-20 App Store 1.4.1 반려 대응으로 가이드·검사·영양 축·리포트·경고·추천 응답에도 `citations`(원문 링크)가 붙었다 — **근거 문장에 새 문헌을 쓰면 `services/citations.py` 에도 넣는다**, DATA_MODEL 34장) | `api/citation_api.py` |
| Labs | `GET /api/me/lab-panels` (입력 가능한 검사 항목·단위·정상범위 — **앱이 의학 용어와 수치를 갖지 않는다**) · `POST·GET /api/me/labs` · `DELETE /api/me/labs/{id}` (검사 수치. Bearer + **`sensitive_health` 동의 필수**. 같은 날 같은 항목은 **덮어쓴다**. 항목 정의는 `services/lab_panels.py`가 단일 진실 — 대한신장학회 e북 1권 I-20 p47–49 인용. ⚠️ **정상/비정상을 판정하지 않는다** — 범위를 나란히 놓을 뿐이다. `docs/CARE_LOOP.md` §4, 리비전 0027) |
| Visits | `GET·PUT·DELETE /api/me/next-visit` (다음 진료 1건 — 31장. **예정일이 지난 행에 더 늦은 날짜가 오면 닫고 새 행**, 32-6) · `GET /api/me/visits` (지난 진료 목록 최신순 `{visits:[{visited_on, questions, outcome}]}` — 메모는 민감정보 동의가 없으면 null) | `api/visit_api.py` |
| Coaching | `GET /api/me/coaching` (주간 조언 — **규칙 기반, LLM 없음**. Bearer + `sensitive_health` 동의 필수. DATA_MODEL 27장) | `api/coaching_api.py` |
| Recommendations | `GET /api/recommendations` (Bearer + `sensitive_health` 동의 필수, 캐시 우선) | `api/recommendation_api.py` |

Auth의 카카오 4종(`kakao/start`, `kakao/callback`, `kakao/login`, `kakao/signup`)·Apple 2종(`apple/login`, `apple/signup`)·이메일 7종(`email/**`)과 `GET /api/plans`·`POST /api/billing/webhook`·`POST /api/billing/appstore/notifications`·`POST /api/billing/play/notifications`를 제외한 **전 라우트**가 Bearer 인증(`api/dependencies.py`의 `get_current_user`)을 요구합니다 (`/api/auth/logout`도 Bearer 필요). `/api/predict`는 2026-07-12에 Bearer 필수로 전환했습니다. 같은 날 `/api/s3/*` 8개 라우트(NCP Object Storage 중단)와 레거시 `/api/gpt-predict`(HF LLM 서술 생성 — 앱 미사용, HF_TOKEN 하드의존)를 제거했습니다.

### 인증 = 카카오 로그인 + Apple 로그인(iOS) + 이메일 (2026-07-14 카카오, 2026-10-05 Apple, 2026-10-06 이메일 — 21장)

휴대폰 OTP(SMS)를 **제거**했습니다 — `phone_verification_codes` 테이블, `services/sms_service.py`(Solapi), 가입·로그인 4라우트가 전부 사라졌습니다. 로그인 식별자는 **카카오 회원번호**(`users.kakao_id`)입니다.

- **카카오는 Redirect URI에 커스텀 스킴을 등록할 수 없고** `client_secret`이 사실상 필수라, **토큰 교환은 서버가** 합니다. 앱은 `expo-web-browser`로 `/api/auth/kakao/start`만 열고, 서버가 딥링크(`kcalairn://auth?code=...&is_new=...`)로 되돌려줍니다.
- 카카오 인가 코드는 1회용이라, 신규 회원의 약관 동의·요금제 선택을 위해 **1회용 연동 코드**(`kakao_link_codes`, TTL 10분)를 거칩니다.
- 그룹 멤버 표시가 `phone_number_masked` → **`nickname`**(카카오 닉네임)으로 바뀌었습니다.
- **회원 탈퇴 시 카카오 연결 끊기(unlink) 호출은 의무**입니다 (어드민 키 방식, `services/kakao_client.py`).
- ⚠️ **무료 티어 어뷰징 방어가 없습니다.** 카카오계정은 이메일만으로 만들 수 있어 Lite 3건/일은 계정 갈아타기로 우회됩니다. 감수한 트레이드오프이며, 방어가 필요해지면 서버 측 레이트리밋으로 해결합니다 (21장).
- **Sign in with Apple** (2026-10-05) — App Store 심사 4.8(소셜 로그인만 있으면 대안 로그인 필수, `docs/LEGAL_COMPLIANCE.md` §6-6) 때문에 붙였다. 카카오와 달리 **iOS 가 기기에서 identity token(JWT)을 받아 앱이 보낸다** — 서버는 Apple 공개키(JWKS)로 서명·`aud`(번들 ID)·`iss`·`exp`를 검증하고(`alg`는 RS256만), `sub`가 식별자(`users.apple_sub`)다. 그래서 연동 코드 테이블이 없다. 가입 때 `authorization_code`를 **refresh token 으로 교환해 암호화 저장**하고(`users.apple_refresh_token`, 리비전 0029), **탈퇴 시 Apple 에 폐기(revoke)한다 — 의무**. 이메일은 요청·저장하지 않는다. **카카오 회원과 병합하지 않는다**(같은 사람이라도 별개 회원).
- **이메일 가입** (2026-10-06, 리비전 0030) — 카카오·Apple 계정이 없는 사람과 **심사용 데모 계정**(아이디·비밀번호, 심사 2.1(a)) 때문에 붙였다. 이메일은 6자리 코드 메일로 확인하고(SMTP — 무료, SMS 는 건당 비용이라 걷어냈다), 비밀번호는 scrypt 해시만 저장한다(`users.email`·`password_hash`). ⚠️ **코드 요청·로그인 실패 응답이 이메일의 가입 여부를 드러내면 안 된다** — 만성질환 앱 가입 사실이 건강 정보다. 이미 회원이면 코드 대신 안내 메일을 보내고 응답은 같다. 코드 5회·로그인 10회 실패 제한, 재설정은 모든 세션 폐기. 규칙 표는 DATA_MODEL 21장 '이메일 가입'.

### 요금제 한도 — 402 Payment Required (2026-07-14, 20장)

회원은 요금제 하나를 1:1로 갖습니다 (`user_subscriptions`, 기본 **Lite = 무료**). 한도 초과는 어느 라우트에서든 **402 + 동일 본문**(`{"detail", "code":"plan_limit_exceeded", "resource", "plan", "limit"}`)입니다 — `main.py`의 전역 예외 핸들러가 `PlanLimitError`를 변환합니다. `429`(레이트리밋, 기다리면 풀림)와 구분됩니다.

| code | 가격 | 비전 LLM/일 | 그룹 추가 인원(본인 제외) | 반려동물 | 소유 그룹 |
|---|---:|---:|---:|---:|---:|
| `lite` | 무료 | 5 | 1 | 1 | 1 |
| `plus` | 4,900원(월 표시값 — 청구는 Apple) | 30 | 5 | 5 | 3 |
| ~~`pro`~~ | 5,000원 | 30 | 5 | 5 | 3 |
| ~~`premium`~~ | 10,000원 | 100 | 10 | 10 | 5 |

`pro`·`premium` 은 리비전 0031(2026-10-06)에 **판매 중단**(`is_active=false` — 지우지 않았다, 기존 구독 해석 `get_plan` 은 그대로). 지금 파는 유료는 **플러스 하나**이고 App Store 인앱 구독으로만 판다 (32장).

Lite 비전 쿼터는 2026-07-16에 3 → **5**로 상향(리비전 0016, 22장). 쿼터는 **KST 자정** 리셋(`timeutil.today_kst()`)이며, 그룹 자원의 한도는 **그룹 소유자의 요금제**로 판정합니다. 가입(`signup/verify`)은 이제 `agreed_terms`·`agreed_privacy`가 **필수**입니다.

---

## 알려진 문제 (작업 전 반드시 인지)

| # | 내용 | 근거 |
|---|------|------|
| 1 | ~~`HF_TOKEN`이 없으면 서버가 import 시점 `KeyError`로 안 뜬다.~~ **해소** (2026-07-12): 유일 소비처 `gpt_oss_service.py`(`/api/gpt-predict`)를 제거해 HF_TOKEN 하드의존이 사라졌습니다. `load_dotenv()`는 이제 `database.py`·`crypto.py`가 호출하며 **cwd 기준**이라 저장소 루트에서 실행해야 `.env`를 찾습니다. | `database.py`, `crypto.py` |
| 2 | `AUTH_INCLUDE_DEV_CODE` 기본값이 `true`라 미설정 시 인증번호가 API 응답에 노출됩니다. **완화됨** (2026-07-12): `APP_ENV=production`이면 `true`일 때 기동 자체가 실패합니다 (`ensure_production_auth_config`). | `services/auth_service.py` |
| 3 | `AUTH_CODE_PEPPER` 기본값이 `development-only-pepper`입니다. **완화됨** (2026-07-12): `APP_ENV=production`이면 기본값·플레이스홀더일 때 기동 실패. | `services/auth_service.py` |
| 4 | ~~세션 토큰을 발급만 하고 검증·폐기하는 코드가 없습니다.~~ **해결됨** (2026-07-09). `get_current_user`(`api/dependencies.py`) + `get_user_by_session_token`/`revoke_session_token`(`services/auth_service.py`) + `POST /api/auth/logout`. ~~단 `/api/predict`, `/api/gpt-predict`는 무인증 공개~~ → **해결됨** (2026-07-12, 둘 다 Bearer 필수). | `api/dependencies.py`, `api/predict_api.py` |
| 5 | ~~`/api/s3/*`가 `str(e)`로 boto3 내부 예외를 노출 (13곳).~~ **소멸** (2026-07-12). S3 라우트 제거로 `api/file_upload_api.py` 자체가 삭제됐습니다. | — |
| 6 | ~~`api/file_upload_api.py`가 `os.getenv`로 자격증명을 직접 읽음.~~ **소멸** (2026-07-12, 파일 삭제). | — |
| 7 | ~~`DELETE /api/s3/delete-prefix/{prefix}` prefix 미검증.~~ **소멸** (2026-07-12, 라우트 제거). | — |
| 8 | ~~`@app.on_event("startup")` deprecated~~ **해소** (2026-07-12): `lifespan` 컨텍스트 매니저로 이전. | `main.py` |
| 9 | ~~DB 마이그레이션 도구가 없습니다.~~ **해결됨** (2026-07-09). Alembic 도입 — `alembic/versions/0001_initial_auth.py`, `0002_health_tables.py`. 스키마 변경은 이제 `alembic revision`으로 합니다. `create_all`은 남아 있으나 신규 테이블 생성용입니다. | `alembic.ini`, `database.py:32` |
| 10 | ~~`runs/`에 학습 산출물 74개(약 70MB)가 커밋되어 있습니다.~~ **해소** (2026-07-12): YOLO 제거와 함께 `runs/`를 삭제했습니다. | — |
| 11 | ~~`.env.example`에 `CORS_ALLOW_ORIGINS`가 누락되어 있습니다.~~ **해결됨** (2026-07-12). `APP_ENV`·`CORS_ALLOW_ORIGINS` 추가. (S3 자격증명 5종은 S3 제거로 더 이상 필요 없습니다) | `.env.example` |
| 12 | **카카오 앱에 허용 IP 제한이 걸려 있어 로컬에서 로그인이 안 됩니다** (2026-07-21 확인). 콘솔에 등록된 IP(운영 서버)가 아닌 곳에서 호출하면 `kapi.kakao.com`이 `-401 "ip mismatched"`를 줍니다. **토큰 교환은 `kauth`라 성공**하고 `/v2/user/me`만 실패해 로그인 직전에 `kakao_unavailable`로 끝나므로 원인을 오해하기 쉽습니다. 공인 IP는 재할당으로 바뀌어 등록해도 또 막히므로, **로컬은 카카오 로그인을 쓰지 않고 `scripts/dev_login.py`로 우회**하기로 했습니다 (2026-07-21 결정). 운영은 서버 IP가 고정이라 정상 동작합니다. 진단: `scripts/check_kakao_config.py` | `services/kakao_client.py` |

---

## 절대 하지 말아야 할 것

- **저장소 루트가 아닌 곳에서 서버를 실행하지 않는다.** `load_dotenv()`가 cwd 기준으로 `.env`를 찾습니다.
- **`AUTH_CODE_PEPPER` 기본값을 그대로 배포하지 않는다.**
- **`.env`를 커밋하지 않는다.** `HF_TOKEN`과 NCP 자격증명이 들어 있습니다.
- **예외 메시지를 그대로 클라이언트에 반환하지 않는다.** 내부 예외는 로그(`logger.error`)에만 남기고, 클라이언트에는 사용자용 한국어 메시지를 줍니다. `detail=f"...: {str(e)}"` 패턴(삭제된 `api/file_upload_api.py`에 있던 안티패턴)을 복제하지 마세요.
- **`response_model`이 걸린 라우트에서 실패를 `return`하지 않는다.** 검증에 걸려 500 평문이 나갑니다. `raise HTTPException(...)`을 씁니다.
- **로거를 직접 구성하지 않는다.** 모듈마다 `logger = log_utils.get_logger(__name__)` 하나를 씁니다 — `logger.info`는 `task-logs/info_log.txt`, `logger.error`는 `task-logs/error_log.txt`로 갈립니다(콘솔에도 나감). 핸들러는 공통 상위 로거 `kcal`에 한 번만 붙습니다. `logging.getLogger(__name__)`를 그대로 쓰면 핸들러가 없어 **파일에 남지 않고**(INFO는 아예 사라진다), root에 핸들러를 달면 httpx·urllib3 로그(토스 URL에 빌링키)까지 파일로 샙니다. (2026-09-14 이전의 `setup_level_logger`·`LevelFilter`는 제거됐습니다.)
- **`api` 레이어에 비즈니스 로직이나 `os.getenv`를 넣지 않는다.** HTTP 입출력과 예외 변환만 담당합니다.
- **DB 스키마를 변경할 때 마이그레이션 없이 진행하지 않는다.**
- **모델 성능 실험과 제품 API 안정화를 같은 커밋에 섞지 않는다.**
- **API 계약을 바꾸면서 `k-calAI-RN`을 함께 확인하지 않고 끝내지 않는다.**
- **무거운 ML 의존성(torch·ultralytics·transformers)을 다시 들이지 않는다.** 이미지 인식은 Gemini API로 처리합니다(Lightsail 경량 배포).
- **네이티브 카카오 SDK를 도입하지 않는다.** 얻는 건 카톡 앱-투-앱 UX뿐인데 iOS/Android 네이티브 설정·키해시가 붙고 **웹 빌드가 깨집니다**(웹은 FastAPI가 서빙합니다). REST 방식으로 앱·웹을 통일합니다 (21장).
- **카카오 `client_secret`·어드민 키, Apple `.p8` 키를 앱에 넣지 않는다.** `EXPO_PUBLIC_*`는 번들에 평문 노출됩니다. 토큰 교환은 **서버에서만** 합니다.
- **이메일 인증 코드·비밀번호를 로그·응답에 남기지 않는다.** `mail_client`는 실패해도 받는 주소·본문 없이 예외 타입과 SMTP 코드만 남긴다. 테스트는 `mail_client.send_mail`을 대체한다 — 실제 메일을 보내지 않는다.
- **이메일 가입 경로에서 가입 여부를 갈라 답하지 않는다.** 코드 요청은 회원·비회원 모두 같은 200·같은 재요청 제한(행은 어느 쪽이든 쌓인다), 로그인 실패는 하나의 문구다(`LOGIN_FAILED_MESSAGE`). 친절하려고 "가입되지 않은 이메일이에요"를 넣는 순간 주소만으로 누가 만성질환 앱을 쓰는지 알아낼 수 있다 — 회귀는 `tests/test_email_auth.py`.
- **회원 탈퇴에서 카카오 unlink·Apple 토큰 폐기(`apple_client.revoke_token`)를 빼먹지 않는다.** 각 로그인 서비스의 의무입니다. 단 **파기를 커밋한 뒤** 호출하고, 실패가 개인정보 파기를 막지 않게 합니다.
- **Apple identity token 을 손으로 디코드하지 않는다.** 서명·`aud`·`iss`·`exp`·`alg` 검증은 `apple_client.verify_identity_token`(PyJWT + JWKS) 한 곳뿐입니다. 토큰 헤더의 `alg`를 믿는 순간 `alg: none` 위조로 남의 계정에 들어갑니다 — 회귀는 `tests/test_apple_auth.py`.
- **동의 문서를 개정하면 서버 상수(`consent_service`의 `TERMS_VERSION`·`PRIVACY_VERSION`·`SENSITIVE_HEALTH_VERSION`·`GROUP_ACTIVITY_SHARE_VERSION`)와 앱 문서(`k-calAI-RN`의 `constants/legal.ts`·`constants/consent.ts`)를 같은 작업 단위에서 올린다.** 서버만 올리면 기존 앱 사용자의 가입·동의가 전부 400이 됩니다(`ensure_current_version`). 앱이 보낸 버전을 대조해 기록하는 이유는 증빙 때문입니다 — 앱이 v1.0을 띄워 놓고 서버가 "2.0에 동의함"으로 기록하면 그 이력은 거짓입니다 (18장 아래 절). terms·privacy 를 올릴 때 심사 중이거나 아직 깔리지 않은 앱 빌드가 옛 버전을 보내면 `_ACCEPTED_PREVIOUS_VERSIONS` 에 직전 버전을 넣어 받는다(2026-10-14: 1.5 를 올리며 1.4 — 받은 버전 그대로 기록하므로 증빙은 거짓이 아니다. 새 빌드가 깔리면 뺀다, 33-6. 2026-10-23: 처리방침만 1.6, privacy 는 1.4·1.5 를 받는다 — 35-6). **`SENSITIVE_HEALTH_VERSION` 인상 = 기존 동의자 전원 재동의 필요** — 최신 동의 행의 버전이 현재 버전이 아니면 재동의 전까지 무효(403)이므로(2026-09-13, `has_active_consent`, DATA_MODEL 7장), 서버·앱을 **동시에 배포**합니다.
- **`users`를 참조하는 테이블을 추가하면 `account_service.delete_account`에 반드시 반영한다.** FK가 전부 `ON DELETE NO ACTION`이라, 빠뜨리면 그 데이터를 가진 회원은 `ForeignKeyViolation` → **500으로 영구히 탈퇴할 수 없습니다**(= 개인정보 파기 의무 위반). 2026-07-16에 `payments`·`billing_keys` 누락으로 실제 발생했습니다 — 리비전 0017이 테이블을 추가했는데 2026-07-11에 작성된 삭제 연쇄가 그대로였습니다. `tests/test_account_service.py`가 FK 전수와 삭제 목록을 대조하니, 새 테이블은 그 테스트의 `handled` 집합에도 추가하세요.
- **민감정보를 담는 테이블을 추가하면 `consent_service._destroy_sensitive_data`에도 반영한다.** 추천 캐시(`diet_recommendations` — `excluded`에 질병·알러지 라벨이 저장된다)처럼 **민감정보에서 파생된 값을 저장하는 테이블도 포함한다** (2026-09-13까지 빠져 있었다). 탈퇴 연쇄(`account_service.delete_account`)와 **서로 다른 목록**이라 한쪽만 고치면 동의를 철회해도 데이터가 남습니다 — 2026-08-19에 `lab_results`(리비전 0027)가 그 상태였습니다. 조회가 403으로 막히는 것과 파기는 다릅니다. 그리고 **앱의 철회 확인 문구**(`k-calAI-RN`의 `app/me/consents.tsx`)를 같은 작업 단위에서 고치세요 — 무엇을 잃는지 모르고 누르면 고지가 아닙니다. 규약은 `tests/test_consent_revoke_destroys.py`.
- **민감정보(질병·병기·알러지·검사 수치·진료 메모)를 읽는 새 경로는 `require_sensitive_consent`를 걸거나, 서비스에서 동의 상태(`consent_service.has_active_consent`/`get_consent_state`)를 확인한다.** "동의가 없으면 데이터도 없다"에 기대지 마세요 — 버전이 낡은 동의는 데이터를 가진 채 무효라, 2026-09-13에 `/api/me/labs`는 403인데 같은 칼륨 수치가 `/api/me/report`에 200으로 실렸습니다. 동의 없이 열려야 하는 라우트(summary·trends·report·guides)는 막지 않고 서비스가 민감정보 자리만 비웁니다(응답 형태 불변). 규약은 DATA_MODEL 7장 "읽기도 동의 상태를 따른다", 테스트는 `tests/test_sensitive_read_gating.py`.
- **결제 원장(`payments`)을 탈퇴 시 삭제하지 않는다.** 개인정보는 파기하되(제21조) 대금결제 기록은 보존해야 해서(전자상거래법 제6조), `user_id`만 NULL로 끊어 **익명화**합니다 (18장). 스토어 결제 원장 **`store_transactions`(35장)는 소프트 딜리트**합니다 — `deleted_at` 을 찍고 `user_id` 를 끊어 남기고, 결제일로부터 5년 뒤 정리 배치가 물리 삭제합니다(처리방침 1.6 8·9항). 다시 받은 거래로 upsert 할 때 `user_id`·`deleted_at` 을 덮지 않습니다(같은 Apple ID 로 새로 가입한 회원에게 탈퇴 회원의 결제 기록이 이어지거나 되살아난다). 반대로 **`billing_keys`는 반드시 파기**합니다 — 거래 기록이 아니라 카드 재청구 자격증명입니다.
- **결제 검증 없이 유료 플랜을 부여하지 않는다.** 유료 부여 경로는 **`POST /api/billing/confirm`(실제 청구 성공), Apple 이 확인해 준 App Store 구독(`subscription_service.verify_appstore_purchase`·`handle_appstore_notification` — 둘 다 우리 키로 Apple 에 다시 물은 결과만 쓴다), Google 이 확인해 준 Google Play 구독(`verify_play_purchase`·`handle_play_notification` — 둘 다 서비스 계정으로 Google 에 다시 물은 결과만 쓴다, 33장)뿐**입니다. `PUT /api/me/subscription`은 2026-07-16부터 **무료(lite)로만** 바꿀 수 있고(유료 전환은 400), 가입(`POST /api/auth/kakao/signup`)의 `plan_code`도 **유료를 고르면 무료로 시작**합니다(의사표시로만 받음 — 가입을 400으로 막으면 서비스 진입 자체가 실패하므로). 새 부여 경로를 만들 때도 이 원칙을 지키세요. **예외 하나 — 스토어 심사용 계정**(2026-10-14): Google Play 는 검토자가 구매하지 못하는데 '유료 콘텐츠까지 볼 수 있는 로그인'을 요구해서, 운영자 스크립트 `scripts/grant_review_plus.py --user-id N --days 365 --yes` 로만 붙인다(`provider='review'` + **만료일 필수**, 결제·스토어 구독이 있는 회원은 거절 — `subscription_service.grant_review_plus`). **API 로 열지 않는다.**
- **`TOSS_SECRET_KEY`·`billingKey`를 로그·응답·에러 메시지에 남기지 않는다.** 시크릿 키는 이 값만으로 임의 청구가 가능하고, 빌링키는 그 회원 카드의 재청구 자격증명입니다. 로그에는 결제사 **코드**만 남깁니다(`code=REJECT_CARD_COMPANY`). 앱에 내려가는 키는 `client_key`(공개값)뿐입니다.
- **클라이언트가 보낸 결제 금액을 신뢰하지 않는다.** 금액은 언제나 서버가 `plans.price_krw`에서 정합니다 — 요청 스키마에 금액 필드 자체를 두지 않습니다 (`BillingConfirmRequest`). 받으면 100원짜리 Premium이 팔립니다.
- **토스 API를 테스트에서 실제로 호출하지 않는다.** 테스트 키라도 결제사 트래픽입니다. `toss_client`를 monkeypatch로 대체합니다 (`tests/test_billing_service.py`).
- **웹훅 본문을 신뢰하지 않는다.** 결제 웹훅에는 서명이 없습니다(`tosspayments-webhook-signature`는 지급대행·셀러 이벤트 전용). 본문에서 읽는 것은 `orderId` 하나이고, 상태·금액은 **우리 시크릿 키로 인증한 조회**(`get_payment_by_order_id`)가 말하는 것만 씁니다. 본문의 `status`를 그대로 반영하는 순간, 누구나 남의 결제를 "취소됨"으로 만들 수 있습니다 (29장).
- **모르는 주문번호로 토스를 조회하지 않는다.** 원장에 없는 `order_id`는 조회 전에 버립니다 — 임의의 주문번호를 던지는 것만으로 우리가 결제사 API를 대신 두드리게 되면 증폭 통로가 됩니다. 웹훅 응답에 처리 결과를 싣지 않는 것도 같은 이유입니다(주문의 존재 여부를 알려 주지 않는다).
- **결제 실패 시 구독을 활성화하지 않는다.** 청구 예외가 나면 구독 행을 건드리지 않습니다 — 결제 안 된 Pro가 생기면 안 됩니다.
- **`confirm`의 중복 방어를 `order_id`·`_mark_payment_done`에 기대지 않는다.** 그 둘은 **주문번호가 같아야** 걸리는 갱신 배치의 방어선인데, `confirm`은 호출마다 새 `order_id`를 만듭니다. 중복은 **구독 상태**로 판정합니다 (`_is_duplicate_confirm` — 같은 플랜 + `active` + 기간 남음이면 청구 없이 200). 이 게이트를 지우면 새로고침·502 후 재시도·결제창 2회 완주가 그대로 이중 결제가 됩니다(방어 전 실측: 5,000원 2회 청구). 단 `past_due`·`canceled`·다른 플랜은 **통과시켜야** 합니다 — 카드를 바꿔 복구하거나 업그레이드하는 정당한 경로입니다 (24장).
- **만료 강등에서 `plan_code`를 덮어쓰지 않는다.** 만료는 **읽을 때 해석**합니다 (`get_effective_plan`). 행을 lite로 쓰면 갱신 배치가 청구 대상을 잃고 이력이 사라집니다 (24장).
- **`PlanLimitError`를 `ValueError`(`BadRequestError`)로 바꾸지 않는다.** 400 핸들러나 라우트의 `except ValueError`에 잡혀 업그레이드 유도가 일반 입력 오류로 뭉개집니다.
- **서비스의 사용자 오류는 `services/errors.py`의 `BadRequestError`(400)·`ForbiddenError`(403)·`NotFoundError`(404)로 던진다.** `main.py`의 전역 핸들러가 `{"detail": str(error)}`로 바꾸므로 라우트에 `try/except → HTTPException`을 반복하지 않습니다. 메시지는 그대로 사용자에게 보이니 한국어 사용자 문구만 담습니다. **내장 `ValueError`·`LookupError`는 매핑되지 않아 500이 됩니다**(버그를 4xx로 덮지 않기 위해서). 라우터만 올린 테스트 앱은 `main.add_service_error_handlers(app)`를 불러야 같은 응답이 나옵니다.
- **App Store 구독 상태를 앱이 보낸 값이나 알림 본문에서 읽지 않는다.** `transaction_id`·`signedPayload` 는 조회 키일 뿐이고, 상태·기간·환불은 `appstore_client` 가 **인앱 결제 키로 인증한 재조회** 결과만 씁니다(JWS 는 그 응답 안에서만 서명 검증 없이 읽는다 — 32-3). 원장에 없는 거래의 알림은 **Apple 을 부르지 않고** 버리고(증폭 차단), 다른 회원의 `appAccountToken` 이 찍힌 구독은 409 입니다 — **토큰은 앱이 보낸 거래와 그 구독의 최신 거래 둘 다에서 읽는다**(하나라도 남의 것이면 409). 최신 거래의 토큰이 이 회원이면 `originalTransactionId` 가 다른 회원 행에 있어도 **산 회원에게 옮기고**(2026-11-10, 32-10 — 같은 Apple ID 로 다른 회원 계정에서 다시 산 구독을 어느 계정도 확인하지 못하던 결함), 토큰이 없는 구매는 먼저 확인한 회원 것으로 둔다(409). **알림 경로에는 토큰 검사를 넣지 않는다** — 넣으면 pepper 를 바꾸는 순간 모든 구독자의 갱신이 끊긴다. 대신 알림은 스토어 조회 뒤 **붙어 있는 회원을 `FOR UPDATE` 로 다시 읽어** 쓴다(조회 중에 옮겨진 구독을 옛 회원 행에 되살리지 않는다 — 이 재조회를 빼지 않는다). 그리고 **갱신 배치(`charge_due_subscriptions`)에서 `provider='toss'` 조건을 빼지 않는다** — 빠지면 Apple·Google 이 갱신하는 구독을 우리가 청구하려다 빌링키가 없어 past_due 로 떨어뜨립니다(회귀 `tests/test_appstore_purchase.py`·`tests/test_play_purchase.py`). **Google Play 도 같다**(33장): `purchase_token`·RTDN 본문은 조회 키일 뿐이고 상태는 `play_client` 재조회만 쓰며, 원장에 없는 토큰의 알림은 Google 을 부르지 않고, 다른 회원의 `obfuscatedExternalAccountId`·토큰은 409(`linkedPurchaseToken` 이 다른 회원 것이어도 새 구매의 obfuscated 가 이 회원이면 옮긴다 — 32-10, 비어 있으면 409), 구매 토큰은 로그에 앞 8자만 남깁니다. `AUTH_CODE_PEPPER` 를 바꾸면 `app_account_token` 이 전부 바뀌어 기존 구독자의 복원이 409 가 된다는 점도 함께 봅니다.
- **비전 쿼터를 Gemini 호출 성공 후에 차감하지 않는다.** 동시 요청이 전부 한도를 통과합니다. 선차감 → 실패 시 환불이 규약입니다.
- **`estimate` 조회 경로에 LLM을 넣지 않는다.** LLM은 **미등록 라벨을 1회 적재할 때만** 씁니다. 조회는 항상 DB를 읽습니다 — 같은 음식이 요청마다 다른 kcal을 내면 안 됩니다 (`docs/DATA_MODEL.md` 13·19장).
- **`source='llm'` 행에 유사도(trgm) 매칭을 허용하지 않는다.** 추정값에 유사도를 얹으면 한 번의 오추정이 이름이 비슷한 다른 음식들로 번집니다. llm 행은 **정확·공백무시 일치만** 반환합니다.
- **LLM 추정값을 게이트 없이 적재하지 않는다.** 적재된 값은 동결되어 자정되지 않습니다. 범위·매크로 정합성 검증을 통과 못 하면 **버리고 404**입니다.

---

## docs 인덱스

| 작업 | 먼저 읽을 문서 |
|------|----------------|
| **헬스케어 확장 · 신규 테이블/API** | **`docs/DATA_MODEL.md`** (확정 사양서) |
| 신장병(CKD) 식이 규칙·근거 | `docs/CKD_NUTRITION.md` |
| 당뇨·고혈압 규칙을 **고치거나 넓힐 때** | `services/chronic_food_rules.py` 상단 주석 → `docs/CHRONIC_NUTRITION_SOURCES.md` §5(구현 금지 목록)·§2-5(1인분 붕괴 실측). **"빠졌으니 채우자"로 임계값을 추가하지 말 것** — 근거 없이 뺀 것이다 |
| 고혈압·당뇨 식이 규칙·근거 (병존 포함) | `docs/CHRONIC_NUTRITION_SOURCES.md` (2026-07-22 조사. 구현 전 §4·§5 필독 — 쓸 수 있는 수치와 **쓰면 안 되는 항목**이 나뉘어 있다) |
| BMI·활동량·헬스 앱 연동 | `docs/ACTIVITY_GUIDANCE.md` (기획·근거. 착수 전 §0-1 결정 필요) |
| 모듈 구조·의존성 파악 | `docs/ARCHITECTURE.md` |
| 새 엔드포인트/스키마 추가 | `docs/DESIGN.md` → `docs/ARCHITECTURE.md` |
| 코드 작성 직전 | `docs/CODE_STYLE.md` |
| **출시 전 법적 요건 (연령·환불·프라이버시 매니페스트·스토어 심사·AI기본법)** | **`docs/LEGAL_COMPLIANCE.md`** (2026-07-25 조사, 07-26 §6 스토어 요건 추가, **09-13 §7 AI기본법** — 생성형 AI 사전고지는 과태료 조항이고, 무엇이 AI이고 무엇이 아닌지 표가 있다. LLM으로 조언·판정을 만들면 고영향 AI 판단이 뒤집힌다. ⚠️ 법률 자문이 아니며 출시 전 전문가 검토 필요. 만 14세 미만 차단은 **형사처벌이 걸린 항목**이라 근거를 읽고 손댈 것) |
| **인앱결제(IAP) — 스토어 출시** | **`docs/DATA_MODEL.md` 32장**(2026-10-06 확정·서버 구현 — 플러스 하나, App Store 구독, 리포트 기간, 진료 이력. 30장을 대체한다) · **33장**(2026-10-14 — Google Play 구독, 리비전 0032, 약관 1.5) · **35장**(2026-10-23 — 스토어 결제 원장 `store_transactions`, 리비전 0033, 처리방침 1.6. ⚠️ **1.6 시행일 전 배포 금지** — 35-6 배포 순서). 아래는 그 전의 경과: `docs/DATA_MODEL.md` **30장** (착수 전 설계). **2026-09-29: 첫 출시는 결제 없이 나간다** — 토스 웹 결제는 닫고(앱 `isBillingSupported()`=false, 운영 기동 가드에서 토스 제외), 약관·처리방침 1.2에서 유료 조항을 뺐다. 가입 화면의 요금제 선택과 402의 '업그레이드' 문구도 없앴다. 유료화할 때 IAP로 이 자리를 채운다 |
| 리뷰·머지 전 | `docs/REVIEW.md` |
| 서브에이전트 실행 | `docs/SUBAGENTS.md` |
| **누구를 위한 앱인가 · 방향 결정** | **`docs/PRODUCT_STRATEGY.md`** (2026-07-22 결정: 식이요법이 필요한 만성질환군. 신규 질환·기능을 붙이기 전에 읽는다) |
| **경쟁 지형 · 이 기능이 이미 있는가** | **`docs/COMPETITIVE_LANDSCAPE.md`** (2026-08-01 조사. ⚠️ **대한신장학회 공식 앱 '하이디'가 검사수치·교육자료를 이미 갖고 있다**(2020-04 업데이트 정지). 새 기능을 "우리 아이디어"라고 부르기 전에 읽는다. 빈자리는 **병존**뿐) |
| **워크플로우 · 어디서 끊겨 있나 · 병원 연계 경계** | **`docs/CARE_LOOP.md`** (2026-08-01 기획: 완결은 "예약"이 아니라 "진료와 진료 사이 한 바퀴". 검사 수치·질환 가이드·진료 탭. ⚠️ **병원 예약 중개는 하지 않는다** — 의료법 제27조 제3항·비대면진료 플랫폼 신고 의무, §3) |
| 제품 맥락·API 책임 범위 | `docs/PROJECT_PLANNING.md`, `docs/SERVICE_POSITIONING.md` |
| 세션 운영·변경 관리 규칙 | `docs/PROJECT_CONVENTIONS.md` |

---

## 브랜치 · 배포

| 브랜치 | 역할 |
|--------|------|
| `master` | 기본 브랜치(`origin/HEAD`)이자 **배포 기준**. 작업 브랜치를 여기 머지한 뒤 배포합니다 |
| `dev` | ~~배포 트리거(NCP)~~ **사문화.** `deploy.yml`이 `dev` push → NCP 배포로 남아 있으나 dev를 push하지 않으므로 아무 일도 하지 않습니다. NCP Object Storage도 중단됐습니다 |
| `release` | ~~배포 브랜치~~ **방치됨** (2026-07-12에 멈춤, master보다 22커밋 뒤). 쓰지 마세요 (서버 git pull 방식이던 `deploy/redeploy.sh`는 2026-09-14에 삭제 — 운영 서버 트리에 `.git`이 없습니다) |
| `ck-local` | 로컬 작업 브랜치 |

**배포는 `/kcal-release web` 스킬로 한다**(2026-10-05 — 사전 점검·운영과 같은 3.12 pytest·확인 스크립트 포함). 내부에서 `bash deploy/local_deploy.sh --web --migrate` (Lightsail, 운영 웹 `https://caretable.kr` — 2026-10-22, `https://api.kcalai.link`는 API 만 서빙하고 웹 경로는 caretable.kr 로 302)를 부른다. SSH 설정은 `deploy/deploy.local.env`에 있습니다. 절차·주의는 **`deploy/DEPLOY.md`가 정본**입니다.

- ⚠️ **이 스크립트는 git이 아니라 현재 작업 트리를 rsync합니다** — 브랜치도 커밋 여부도 보지 않습니다. 배포 전 `git status`로 확인하세요. 커밋하지 않은 편집도 그대로 운영에 올라갑니다.
- **`git push`는 배포를 트리거하지 않습니다.** push는 GitHub 원격만 갱신합니다.
- 마이그레이션이 있는 배포에서 `--migrate`를 빠뜨리면 새 코드가 옛 스키마를 씁니다.

## 연관 저장소

`k-calAI-RN` (Expo/React Native 앱) — 이 서버의 주 소비자입니다.
API 계약 변경은 두 저장소를 **같은 작업 단위**에서 수정합니다.
