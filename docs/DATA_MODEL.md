# DATA MODEL — 헬스케어 확장 (확정)

> 상태: **확정**. 2026-07-09 세션에서 열린 결정 6건을 닫고 코드 실측으로 검증했다.
> Figma 기획안: https://www.figma.com/design/3d0NExBqJoQLyw8qcEetwH

## 1. 확정한 결정

| 결정 항목 | 선택 | 근거 |
|---|---|---|
| 사진 원본 저장 | **저장하지 않음.** 단 `photo_s3_key` 컬럼은 미리 둔다 | 개인정보 최소수집. 그러나 마이그레이션 도구가 없어 컬럼 후추가가 불가능하다 |
| 목표 칼로리 산출식 | Mifflin-St Jeor + 활동계수 | 프로필 입력값(성별·생년·키·몸무게·활동량)과 정확히 일치한다 |
| 운동·물 섭취 기록 | 첫 릴리즈 제외 | 핵심 루프만 완성한다 |
| 다크모드 | 라이트 전용 | 실화면 3개가 색을 하드코딩 중이라 작업량이 두 배가 된다 |
| 웹 정식 지원 | **지원** (2026-07-09 변경) | 웹으로도 쓰고 있다. 네이티브 전용 API를 쓰지 않고, 화면은 중앙 정렬 max-width 컨테이너로 감싼다 |
| **칼로리 숫자 확보 (신규)** | `POST /api/nutrition/estimate` + `food_nutrition` 캐시 | 현재 `/api/gpt-predict`는 서술 문자열이라 진행률 링을 그릴 수 없다 |

### 마지막 결정이 왜 필요한가

`services/calorie-api.ts:83`이 서버 응답을 `typeof === 'string'`으로 검증한 뒤 그대로 화면에 뿌린다. **숫자 kcal이 어디에도 없다.** 따라서:

- 홈의 진행률 링(`오늘 1,340 / 2,100 kcal`)을 그릴 수 없다.
- `meal_items.kcal`에 넣을 값이 없다.

`POST /api/nutrition/estimate`는 LLM에 **JSON 스키마를 강제**해 구조화된 값을 받는다. 같은 `food_label` 재요청은 `food_nutrition`에서 돌려줘 **HF Inference API 토큰 소비를 막는다.**

---

## 2. 설계 제약 (코드 실측)

작업 전에 반드시 인지한다. 근거는 실제 파일:줄이다.

| # | 제약 | 근거 |
|---|------|------|
| 1 | **PK/FK는 전부 `int` 자동증가.** UUID는 관례 이탈이다 | `models/auth_model.py:12,42` |
| 2 | 모든 시간 컬럼이 `DateTime(timezone=True)` + `server_default=func.now()` | `auth_model.py` 3개 테이블 전부 |
| 3 | 코드에서 시간은 `datetime.now(UTC)`를 쓴다. `utcnow()` 금지 | `services/auth_service.py:92,108,133` |
| 4 | 삭제·폐기·소비는 **nullable 타임스탬프**로 표현한다 (`revoked_at`, `consumed_at`) | `auth_model.py:34,45` |
| 5 | **`Base.metadata.create_all`은 기존 테이블의 컬럼 추가를 반영하지 않는다** | `database.py:32` |
| 6 | 새 `models/<domain>_model.py`는 `models/__init__.py`의 import 목록에 **반드시 추가**해야 `create_all` 대상이 된다 | `models/__init__.py` |
| 7 | **세션 토큰 검증 코드가 전무하다.** `select(AuthSession)` 0건, `get_current_user`/`Authorization`/`Bearer` 0건 | `api/` 전수 grep |
| 8 | 신규 Pydantic 스키마는 `auth_schema.py` 패턴을 따른다 (`str | None`, `XxxRequest`/`XxxResponse`) | `schemas/auth_schema.py:17,26` |

> 5번 때문에 `photo_s3_key`를 지금 넣는다. 6번 때문에 `database.py`는 **순차 편집 파일**이다.
> 7번 때문에 **인증이 모든 신규 API의 선행 과제**다. 이게 없으면 "현재 사용자"를 식별할 수 없다.

---

## 3. 신규 테이블 6개

관례: `id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)`, `created_at`은 `server_default=func.now()`, 변경되는 엔티티는 `updated_at`에 `onupdate=func.now()`를 붙인다 (`users` 패턴).

### `user_profiles` — 신체 정보

| 컬럼 | 타입 | 제약 |
|---|---|---|
| `id` | `Integer` | PK |
| `user_id` | `Integer` | FK→`users.id`, **unique** (1:1) |
| `sex` | `String(10)` | `male` / `female` |
| `birth_year` | `Integer` | 나이 대신 생년 (매년 갱신 불필요) |
| `height_cm` | `Numeric(5,1)` | |
| `weight_kg` | `Numeric(5,1)` | 최신값 캐시. 단일 진실은 `weight_logs` |
| `activity_level` | `String(20)` | `sedentary`/`light`/`moderate`/`active`/`very_active` |
| `created_at` / `updated_at` | `DateTime(tz=True)` | |

### `user_goals` — 목표

| 컬럼 | 타입 | 제약 |
|---|---|---|
| `id` | `Integer` | PK |
| `user_id` | `Integer` | FK→`users.id`, index |
| `goal_type` | `String(10)` | `loss` / `maintain` / `gain` |
| `target_kcal` | `Integer` | Mifflin-St Jeor 산출값. 사용자가 덮어쓸 수 있다 |
| `target_weight_kg` | `Numeric(5,1)` | nullable |
| `started_at` | `DateTime(tz=True)` | |
| `ended_at` | `DateTime(tz=True)` | **nullable.** 목표 변경 시 이전 행을 닫는다 (이력 보존) |

### `meal_logs` — 끼니

| 컬럼 | 타입 | 제약 |
|---|---|---|
| `id` | `Integer` | PK |
| `user_id` | `Integer` | FK→`users.id`, index |
| `logged_at` | `DateTime(tz=True)` | index. 날짜별 조회 |
| `meal_type` | `String(10)` | `breakfast`/`lunch`/`dinner`/`snack` |
| `photo_s3_key` | `String(255)` | **nullable. 첫 릴리즈는 항상 NULL** (제약 5번 때문에 선반영). S3 연동 코드는 2026-07-12에 제거됐지만(자원 중단 확정) 컬럼은 향후 스토리지 재도입 대비로 유지 |
| `total_kcal` | `Integer` | `meal_items` 합계의 **캐시**. 단일 진실은 `meal_items` |
| `deleted_at` | `DateTime(tz=True)` | nullable. soft delete |
| `created_at` / `updated_at` | `DateTime(tz=True)` | |

### `meal_items` — 끼니 안의 음식

| 컬럼 | 타입 | 제약 |
|---|---|---|
| `id` | `Integer` | PK |
| `meal_log_id` | `Integer` | FK→`meal_logs.id`, index |
| `food_label` | `String(100)` | 한국어 라벨 (YOLO 출력 또는 사용자 수정) |
| `serving_ratio` | `Numeric(4,2)` | `0.5` / `1.0` / `1.5` … |
| `kcal` | `Integer` | `serving_ratio × food_nutrition.kcal_per_serving` |
| `source` | `String(10)` | `ai` / `manual`. **모델 개선의 근거가 된다** |
| `confidence` | `Numeric(5,4)` | nullable. `source='ai'`일 때 YOLO score. (4,3)이던 것을 리비전 0009에서 확장 — 0.9995 이상이 1.0으로 반올림되던 문제 |
| `created_at` | `DateTime(tz=True)` | |

### `weight_logs` — 체중 추이

| 컬럼 | 타입 | 제약 |
|---|---|---|
| `id` | `Integer` | PK |
| `user_id` | `Integer` | FK→`users.id`, index |
| `measured_at` | `DateTime(tz=True)` | index |
| `weight_kg` | `Numeric(5,1)` | |
| `created_at` | `DateTime(tz=True)` | |

### `food_nutrition` ★신규 — LLM 응답 캐시

| 컬럼 | 타입 | 제약 |
|---|---|---|
| `id` | `Integer` | PK |
| `food_label` | `String(100)` | **unique, index.** 조회 키 |
| `kcal_per_serving` | `Integer` | |
| `serving_desc` | `String(100)` | 예: `1인분 (약 210g)` |
| `serving_size_g` | `Numeric(6,1)` | nullable. 1인분이 몇 g인가(ml은 밀도≈1로 g 취급). 앱이 `사용자입력g ÷ serving_size_g`로 kcal 재환산. 원물 등 1회 제공량 미상은 NULL → 앱이 인분 모드로 폴백 (리비전 0019) |
| `carbs_g` / `protein_g` / `fat_g` | `Numeric(6,1)` | nullable |
| `source` | `String(20)` | `llm` / `curated` |
| `created_at` | `DateTime(tz=True)` | |

**이 테이블이 HF 토큰 소비를 막는다.** `/api/nutrition/estimate`는 캐시를 먼저 조회하고, 없을 때만 LLM을 태운다.

---

## 4. 신규 API 계약

기존 14개 라우트는 그대로 둔다. 아래는 신규분이며 **전부 `Authorization: Bearer <token>`을 요구한다.**

| 메서드 | 경로 | 역할 | 선행 조건 |
|---|---|---|---|
| `POST` | `/api/auth/logout` | `auth_sessions.revoked_at` 갱신 | `get_current_user` |
| `GET` `PUT` | `/api/me/profile` | 신체 정보 조회·수정 (+ **BMI·권장 활동량 파생 계산**, 아래) | `user_profiles` |
| `GET` `PUT` | `/api/me/goal` | 목표 조회·수정 (Mifflin-St Jeor 자동 산출) | `user_goals` |
| `GET` | `/api/me/summary?date=` | 홈 진행률 — 섭취/목표/끼니별 합계 | `meal_logs` 집계 |
| `POST` | `/api/nutrition/estimate` | 음식 라벨 → 구조화 kcal. **캐시 우선** | `food_nutrition` |
| `POST` `GET` | `/api/meals` | 끼니 저장 · 날짜별 조회 | `meal_logs` + `meal_items` |
| `PUT` | `/api/meals/{id}` | **전체 교체 수정** (2026-07-11 추가, 아래 참고) | **소유자 검증 필수** |
| `DELETE` | `/api/meals/{id}` | soft delete (`deleted_at`) | **소유자 검증 필수** |
| `POST` `GET` | `/api/weights` | 체중 기록·추이 | `weight_logs` |
| `PUT` | `/api/weights/{id}` | 체중 값만 수정(`weight_kg`). `measured_at`은 유지하고, 가장 최근 기록이면 프로필 `weight_kg`도 맞춘다 (2026-12-23 추가) | **소유자 검증 필수** (아니면 404) |
| `DELETE` | `/api/weights/{id}` | **물리 삭제**(204, 되돌릴 수 없음). 가장 최근 기록을 지우면 프로필 `weight_kg`를 남은 최근 값으로 맞추고, 남은 기록이 없으면 프로필은 그대로 둔다 (2026-12-26 추가) | **소유자 검증 필수** (아니면 404) |

### `PUT /api/meals/{id}` — 전체 교체 (2026-07-11 확정)

부분 수정(PATCH)이 아니라 **전체 교체**다 — 기존 `PUT /api/pets/{id}`(9장)와 같은 방식으로 통일한다. 요청 본문은 `POST /api/meals`와 동일한 `MealCreateRequest`, 응답은 `MealResponse`.

- `meal_items`는 기존 행을 지우고 다시 넣는다. `total_kcal`은 서버가 항목 합계로 **재계산**한다 (생성 로직 재사용 — 합계의 단일 진실은 `meal_items`).
- **예외 1개**: `logged_at`을 생략(null)하면 기존 기록 시각을 **유지**한다. DB not-null 컬럼이라 null 교체가 불가능하고, 앱의 주 사용처가 "항목·끼니 종류만 고치기"이기 때문이다. `photo_s3_key`는 nullable이므로 생략 시 null로 교체된다 (전체 교체 원칙).
- 남의 끼니·soft delete된 끼니·없는 끼니는 전부 **404** — `DELETE /api/meals/{id}`와 같은 존재 은닉 규칙.

### `GET /api/me/trends` — 질환 축 기간 추이 (2026-07-25 추가)

응답에 **`nutrients`**가 추가됐다(하위호환, 해당 질환이 없으면 null). 리포트가 kcal 그래프만 보여주면 **정작 이 앱의 대상 사용자에게 중요한 숫자가 어디에도 없다** — 만성질환 관리에서 하루는 흔들리고 추세가 말을 한다. 목표 지표의 "검사 수치가 나빠졌을 때 되짚을 수 있는가"(`PRODUCT_STRATEGY.md` §0-2)가 이 화면을 요구한다.

축 구조는 하루 누적(28장)과 같은 규칙이다 — 나트륨만 `limit_mg`, 칼륨·인은 `reference_mg`. 여기에 기간 전용 필드가 붙는다:

- **`average_mg`는 기록한 날만 나눈다.** 기록 없는 날을 0으로 넣으면 "적게 먹었다"로 읽히는데 실제로는 기록을 안 한 것이다. 기록이 하루도 없으면 null.
- **`days_over_limit`은 상한이 있는 축(나트륨)만** 갖고, **기록한 날만** 센다 — 기록 없는 날은 넘었는지 알 수 없다.
- 수치는 `meal_items` 스냅샷이라 **과거가 흔들리지 않는다**(리비전 0025). 이 선행 작업이 없으면 기간 집계는 볼 때마다 달라진다.
- 민감정보 동의가 ACTIVE 가 아니면 `nutrients` 는 null 이다 — 질병·병기를 읽지 않는다 (2026-09-13, 7장 "읽기도 동의 상태를 따른다").

### `GET /api/me/report` — 민감정보 항목은 동의 상태를 따른다 (2026-09-13)

진료 지참용 기간 리포트(`services/medical_report_service.py`). 동의가 ACTIVE 가 아니어도 라우트는 200 이고
칼로리·끼니는 그대로 싣되, `conditions`·`ckd_stage_label`·`labs`·`nutrients` 는 비운다. 동의가 **낡아서**
비운 경우(OUTDATED)에만 `notice` 끝에 그 사실을 한 문장으로 남긴다 — 7장 "읽기도 동의 상태를 따른다".

### `meal_items` 영양 스냅샷 — 기록이 기록으로 남게 (리비전 0025, 2026-07-25)

`meal_items`에 **`sodium_mg`·`potassium_mg`·`phosphorus_mg`·`sugar_g`**(전부 nullable)를 더했다. 값은 **먹은 양 기준**이다 — 1인분 실측 × `serving_ratio`. 실측이 없는 음식은 NULL이고, 그 사실은 하루 누적의 `measured_items`로 이미 드러난다.

**왜**: 그전까지 하루 누적(28장)과 경고(16장)는 저장된 `food_label`로 `food_nutrition`을 **매번 다시 조회**해 수치를 만들었다. 그래서 DB 값이 바뀌면 **과거 기록이 말하는 수치도 소급해 바뀐다.** 2026-07-25에 실제로 일어났다 — 1인분 기준을 4,536행 고치고(홀케이크·피자) 동명 행 선택 규칙도 바꾸자(라면 226.6 g → 550 g) 사용자의 지난 기록이 말하는 나트륨이 조용히 달라졌다. **기록이 아니라 추정이었던 것이다.**

목표(`PRODUCT_STRATEGY.md` §0-1)의 "판단에 쓸 근거를 정확하게 남긴다"에서 근거는 **기록된 시점의 것**이어야 한다. 진료에서 되짚거나 검사 수치 악화의 원인을 찾으려면 더욱 그렇다(§0-2 지표).

- 스냅샷을 쓰는 곳: `day_nutrition.get_period_nutrient_axes` (하루 누적은 그 하루짜리). 경고는 지금 먹으려는 음식을 판정하므로 현재 값을 그대로 쓴다 — 성격이 다르다.
- **`MealItemResponse`에 4필드가 실린다 (2026-08-03 추가)** — `sodium_mg`·`potassium_mg`·`phosphorus_mg`·`sugar_g`, 전부 `float|null`. 기존 필드는 불변이고 앱은 없으면 `null`로 읽는다(옛 서버 호환).

  > ⚠️ **2026-08-03까지 이 필드들이 응답에 없었다.** 컬럼은 리비전 0025부터 있었는데 스키마에 안 넣어서 **저장은 되고 조회는 안 되는** 상태였고, 그래서 과거 기록 화면은 kcal만 그렸다. 목표(§0-1)의 "나중에 다시 꺼내 볼 수 있는가"가 반쪽만 충족된 채였다 — 실사용으로 발견됐다(`CARE_LOOP.md` §0-3).
  >
  > **등급(`tier`)은 담지 않는다.** 수치는 사실이라 굳히지만 등급은 해석이라 조회 시점 규칙으로 다시 판정한다. 굳히면 규칙을 고쳐도 과거 기록만 낡은 판정을 달고 남는다.
  >
  > 회귀는 `tests/test_meal_nutrition_snapshot.py`가 건다 — **`_SNAPSHOT_COLUMNS`를 진실로 삼아 대조**하므로 축을 추가하면서 응답 필드를 빠뜨리면 먼저 깨진다. 이 실수는 에러 없이 조용히 실패하는 종류라 테스트가 유일한 방어선이다.
- 기존 행은 마이그레이션이 **현재 DB 값으로 백필**한다(기록 당시 값이 아니라는 한계는 있으나, 비워 두면 조회 경로가 영구히 폴백을 안는다). 조회 규약은 경고와 같은 **정확·공백무시 일치**다.
- 회귀는 `tests/test_day_nutrition.py::TestSnapshotIsImmutable`이 건다 — 나중에 DB를 고쳐도 과거 합계가 그대로이고, **새 기록은 고쳐진 값을 쓴다**(동결이지 무시가 아니다).

### `GET /api/meals?date=D` — 정렬은 `logged_at` → `id` (2026-07-25 확정)

시각 하나로는 순서가 정해지지 않는다. **같은 날 기록은 `logged_at`이 같은 값으로 몰리기 때문**이다 — 앱이 과거 날짜를 UTC 정오로 앵커한다(아래). 시각만으로 정렬하면 나머지 순서를 DB 물리 순서가 결정하고, 항목을 더해 UPDATE된 끼니가 목록 맨 뒤로 밀린다. 사용자에겐 **"방금 추가한 기록이 안 보인다"**로 읽힌다(2026-07-25 재현). `id`를 동점 처리 키로 두어 만든 순서를 유지한다 (`tests/test_meal_ordering.py`).

**`logged_at` 앵커 규약**: 과거 날짜에 남기는 기록만 **UTC 정오**로 앵커한다(어느 타임존에서 저장해도 UTC 날짜가 D로 고정 → 캘린더 셀 D에서 다시 보인다). **오늘 기록은 지금 시각**을 쓴다 — 앱이 오늘까지 정오로 앵커하면 아침에 먹은 것도 21:00(KST)으로 표시되고, 하루의 끼니가 전부 같은 시각이 되어 시각 정렬이 죽는다. 단 지금 시각의 UTC 날짜가 D와 어긋나는 시간대(KST 새벽)에서는 앵커로 되돌아간다 — 표시 시각의 정확도보다 **그 날짜 칸에서 사라지지 않는 것**이 우선이다 (`k-calAI-RN`의 `dayAnchorLoggedAt`).

### `/api/me/profile` — BMI·권장 활동량 (2026-07-21 추가, `docs/ACTIVITY_GUIDANCE.md`)

`GET`·`PUT` 두 응답 모두에 아래 필드가 **추가**됐다(전부 nullable·기본값 있음 → 하위호환, 앱과 같은 작업 단위 배포).

```jsonc
{
  // ... 기존 프로필 필드 ...
  "bmi": 22.9,                       // 체중 ÷ 신장(m)², 소수 1자리. 키·체중이 없거나 0 이하면 null
  "bmi_category": "normal",          // underweight|normal|pre_obese|obese_1|obese_2|obese_3
  "bmi_category_label": "정상",
  "bmi_notice": "BMI는 대한비만학회 …",  // 근육량 미반영 한계 고지. 앱은 이 문구를 그대로 쓴다
  "activity_guide": {                 // 나이를 모르면 null
    "moderate_min_minutes": 150, "moderate_max_minutes": 300,
    "vigorous_min_minutes": 75, "vigorous_max_minutes": 150,   // 65세 이상은 100
    "strength_days": 2,
    "balance_days": null,             // 65세 이상만 3, 성인은 null
    "is_senior": false,
    "tips": ["..."], "source": "보건복지부 「한국인을 위한 신체활동 지침서」(2023)",
    "notice": "… 의료기기가 아니며 질병을 진단·치료·예방하지 않습니다. …"
  }
}
```

- **저장하지 않는다.** `health_service.build_profile_response`가 응답 시 계산한다 — 키·체중이 바뀌면 즉시
  따라와야 하고, 저장하면 두 값이 어긋난다(펫 `recommended_kcal`과 같은 패턴).
- 판정 기준은 `services/fitness_rules.py` 한 곳에만 둔다. **BMI는 한국(대한비만학회) 기준**이라 WHO 기준
  (25 과체중·30 비만)과 다르다 — 23·25가 경계다.
- **질병을 읽지 않는다.** 이 라우트는 `sensitive_health` 동의 없이 접근하므로, 고지 문구를 질병 유무로
  분기하려고 질병을 조회하면 동의 요건이 바뀐다(estimate에 등급을 싣지 않은 것과 같은 판단, 19장 개정 노트).
  그래서 모든 사용자에게 같은 문구(의료진 상담 안내 포함)를 준다.
- ⚠️ 앱이 **BMI를 재계산하지 않는다.** 목표 칼로리 산식은 이미 서버·앱 양쪽에 있어(앱 `onboarding/goal.tsx`)
  갈릴 위험을 안고 있다. BMI는 서버가 단일 진실이다.

### `GET /api/me/summary` 응답 스키마 (확정)

```jsonc
{
  "date": "2026-07-09",
  "target_kcal": 2017,        // 목표 미설정 시 null. 0 이 아니다.
  "consumed_kcal": 430,
  "remaining_kcal": 1587,     // 목표 미설정 시 null
  "meals": {                  // 배열이 아니라 객체 맵. 끼니 4종은 항상 전부 존재한다
    "breakfast": 430, "lunch": 0, "dinner": 0, "snack": 0
  }
}
```

**목표 없음과 목표 0kcal은 다르다.** `target_kcal: 0`을 반환하면 앱이 "목표 설정" CTA를 띄울 수 없고 진행률이 0으로 나뉜다. 반드시 `null`이다.

`Numeric` 컬럼(`height_cm`, `weight_kg`, `serving_ratio`, `confidence`, `carbs_g`…)은 JSON에서 **float**로 직렬화된다 (실측: `70.5`, `0.91`).

### 선행 과제 — 순서를 지킨다

1. **서버**: `Depends(get_current_user)` — `auth_sessions` 조회 + `expires_at` / `revoked_at` 검사
2. **앱**: 모든 요청에 `Authorization: Bearer <access_token>` 첨부 (현재 발급만 하고 안 붙인다)
3. **앱**: `expo-secure-store`로 세션 영속화 (현재 모듈 전역 변수라 재시작하면 로그아웃)
4. **서버**: **Alembic 도입** — `create_all`로는 컬럼 추가가 반영되지 않는다

1번 없이 5~8번 엔드포인트를 만들면 **아무나 남의 신체 정보를 읽는다.**

---

## 5. 목표 칼로리 산출식 (Mifflin-St Jeor)

```
BMR(male)   = 10 × weight_kg + 6.25 × height_cm − 5 × age + 5
BMR(female) = 10 × weight_kg + 6.25 × height_cm − 5 × age − 161

TDEE = BMR × activity_factor
```

| `activity_level` | factor |
|---|---|
| `sedentary` | 1.2 |
| `light` | 1.375 |
| `moderate` | 1.55 |
| `active` | 1.725 |
| `very_active` | 1.9 |

| `goal_type` | `target_kcal` |
|---|---|
| `loss` | `TDEE − 500` (주당 약 0.45kg 감량) |
| `maintain` | `TDEE` |
| `gain` | `TDEE + 300` |

`age = 현재연도 − birth_year`. 산출값은 **기본값일 뿐이며 사용자가 수동으로 덮어쓸 수 있다.**

> 이 값은 의료적 처방이 아니다. 화면에 "AI 추정값이며 실제와 다를 수 있습니다" 고지를 유지한다.

---

## 6. v2 추가 테이블 (온보딩 · 그룹 · 연동 · 추천)

> 2026-07-09 추가. 화면 목업: `kcal/mockups/healthcare-flow.html`
> 제품 기획: `k-calAI-RN/docs/HEALTHCARE_EXPANSION.md` 9~13장
> **범위: MVP / PoC.** 의학 전문가 감수와 법률 검토는 이후 단계에서 붙는다.

Alembic이 도입됐으므로 컬럼 추가는 이제 마이그레이션으로 처리한다. `create_all`에 의존하지 않는다.

| 테이블 | 목적 | 주요 컬럼 |
|---|---|---|
| `user_consents` | **가입 시 동의 이력** | `user_id` · `kind`(`sensitive_health`/`terms`/`privacy`) · `agreed_at` · `revoked_at` · `version` |
| `user_health_profiles` | 민감정보 분리 보관 | `user_id`(FK, unique) · `blood_type` · `rh` · `deleted_at` |
| `user_conditions` | 질병 유무 (복수) | `user_id` · `condition`(`diabetes`/`pregnancy`/`ckd`/`cancer`/`hypertension`) |
| `user_allergies` | 알러지 재료 (복수) | `user_id` · `allergen` · `severity` |
| `groups` | 모임 | `owner_id` · `name` · `kind`(`family`/`couple`/`friends`/`challenge`) · `invite_code` |
| `group_members` | 사람 참여 (N:N) | `group_id` · `user_id` · `role`(`owner`/`member`) · `joined_at` |
| `pets` | **반려동물 (보호자 1 : N)** | `owner_id`(FK→`users.id`) · `name` · `species`(`dog`/`cat`/`other`) · `breed` · `birth_year` · `weight_kg` · `is_neutered` · `deleted_at` |
| `group_pets` | 그룹에 참여한 반려동물 | `group_id` · `pet_id` · `joined_at` |
| `pet_feeding_logs` | 사료 급여 기록 | `pet_id` · `fed_at` · `food_label` · `amount_g` · `kcal`(nullable) |
| `health_integrations` | 외부 헬스 앱 연결 | `user_id` · `provider`(`apple_health`/`health_connect`) · `last_synced_at` · `scopes` |
| `activity_logs` | 동기화된 활동량 | `user_id` · `date` · `steps` · `active_kcal` · `source` |
| `diet_recommendations` | 추천 이력 · 캐시 | `user_id` · `meal_type` · `items`(JSONB) · `excluded`(JSONB) · `created_at` |

### 왜 `user_profiles`에 컬럼을 더하지 않는가

혈액형·질병·알러지는 개인정보보호법상 **건강에 관한 민감정보**다. 가입 시 별도 동의(`user_consents`)를 받고, 다른 개인정보와 분리해 보관한다. 동의 이력은 **버전과 시각**을 남겨야 나중에 약관이 바뀌었을 때 누가 무엇에 동의했는지 증명할 수 있다. 파기는 `deleted_at`으로 남긴다.

#### 동의 버전은 **앱이 보낸 값**을 대조해 기록한다 (2026-07-16)

버전을 남기는 목적이 "누가 무엇에 동의했는지"의 증빙인데, 2026-07-16 이전에는 그 증빙이 성립하지 않았다. 가입 요청(`KakaoSignupRequest`)에 버전 필드가 **없어서**, 앱이 화면에 무엇을 그렸든 서버가 자기 상수(`TERMS_VERSION`)를 박았기 때문이다. 문서를 2.0으로 개정하고 구버전 앱이 남아 있으면 **사용자는 1.0 문구를 보고 동의했는데 DB에는 "2.0에 동의함"으로 기록**된다 — 증빙이 거짓이 되는 것이다. 민감정보 동의는 반대로 앱이 버전을 보내는데 서버가 검증하지 않아 임의 문자열이 그대로 저장됐다(실측: `"존재하지-않는-버전-9.9"` → 201).

이제 앱이 **화면에 실제로 그린 문서**의 버전을 보내고(`k-calAI-RN`의 `constants/legal.ts`·`constants/consent.ts`가 정본), 서버가 `ensure_current_version`으로 대조해 다르면 **400**("약관이 변경되었습니다. 앱을 최신 버전으로 업데이트한 뒤 다시 시도해주세요")으로 막는다. 기록되는 값은 앱이 보낸 그 버전이다.

- **대조는 연동 코드 소비 전**이다. 옛 문서를 띄운 앱의 요청이 1회용 코드만 태우고 400이 되면 사용자는 카카오 로그인부터 다시 해야 한다 (미동의 거절과 같은 규칙).
- `terms_version`·`privacy_version`은 **선택 필드**다 — 하위호환뿐이며, 보내지 않는 구버전 앱은 서버 상수로 폴백한다. 그건 "앱이 무엇을 보여줬는지 모른 채 기록하는 것"이라 증빙으로 약하므로, 두 필드가 앱에 자리잡으면 **필수로 좁힌다**.
- 모르는 `kind`는 통과시킨다 — 동의 종류가 늘 때 서버만 먼저 배포돼도 깨지지 않아야 한다.
- **문서를 개정하면 서버 상수와 앱 문서를 같은 작업 단위에서 올린다.** 서버만 올리면 기존 앱 사용자의 가입·동의가 전부 400이 된다.
- 버전 포맷이 `kind`마다 다르다(`terms`·`privacy`는 `1.0`, `sensitive_health`는 `v1.0`). 기존 데이터가 그렇게 쌓여 있어 통일하려면 마이그레이션이 필요하다 — 검증은 `kind`별 비교라 지장이 없고, `tests/test_consent_version.py`가 이 사실을 고정한다.
- **2026-09-13 (KCAL-22) 첫 개정**: `terms`·`privacy` `1.0`→`1.1`(생성형 AI 사전고지), `sensitive_health` `v1.0`→`v1.1`(검사 수치·진료 메모 항목, 경고·조언·리포트 목적). 포맷은 유지했다. 민감정보는 **재동의 전까지 무효**다 — 7장 "민감정보 동의는 버전이 바뀌면 재동의 전까지 무효다".
- **2026-10-05 개정**: `sensitive_health` `v1.1`→`v1.2` — 진료 메모에 **진료 때 물어볼 것**(`care_visits.questions`, 31장)을 더했다. 수집 항목이 넓어진 개정이라 `v1.1`을 `SENSITIVE_HEALTH_REVALIDATE_VERSIONS`에 넣었다(재동의 전까지 403). `terms`·`privacy`는 `1.2` 그대로다(앱 처리방침은 시행 전 초안이라 같은 버전 안에서 항목 문구만 고쳤다).

**저장 시 암호화 (2026-07-12, 리비전 0013):** `user_health_profiles.blood_type`·`rh`는 앱 레이어 AES-256-GCM으로 암호화해 저장한다(`crypto.py`의 `EncryptedString` 타입, ORM이 write 시 암호화·read 시 복호화). DB·쿼리 로그에는 암호문(base64)만 남는다. 키는 `HEALTH_ENCRYPTION_KEY`(base64 32B), 운영 기본키 사용 시 기동 실패. **범위는 혈액형·Rh 두 컬럼뿐이다.** `condition`·`allergen`은 참조 테이블(`condition_types`/`allergen_types`) FK·DB JOIN(`meta_service`)·추천/경고 필터에 쓰이는 **기능 키**라 암호화하지 않고 평문 코드로 유지한다 — 암호화하면 JOIN·유니크·필터가 깨진다. (이 코드들은 표준 범주 코드라 자유 PII보다 민감도가 낮기도 하다.)

**프로덕션 전 체크리스트** (MVP에서는 막지 않는다):
- ~~`/api/predict`와 `/api/s3/*`가 무인증 공개다.~~ **해결됨 (2026-07-12)**: `/api/s3/*`는 라우트 제거(S3 미사용 확정), `/api/predict`·`/api/gpt-predict`에 Bearer 인증.
- ~~`user_health_profiles`의 컬럼 암호화 여부를 결정해야 한다.~~ **해결됨 (2026-07-12, 리비전 0013)**: `blood_type`·`rh` 앱 레이어 AES-256-GCM.
- 동의 철회 시 민감정보 즉시 파기 경로가 필요하다.

### 반려동물 — 보호자 1 : N

**반려동물은 `groups.kind`가 아니라 독립 엔티티다.** 보호자(`users.id`) 한 명이 여러 마리를 가진다. 반려동물 자체는 로그인하지 않으며 메인 사용자 층이 아니다.

- 그룹에 참여시킬 때는 `group_pets`로 붙인다. 사람 멤버(`group_members`)와 테이블을 분리한다 — 다형성 FK를 피하기 위해서다.
- 급여 기록은 `meal_logs`가 아니라 `pet_feeding_logs`에 남긴다. `meal_logs.user_id`는 사람 FK다.
- **Mifflin-St Jeor는 적용되지 않는다.** 개는 RER = `70 × 체중(kg)^0.75`, MER = RER × 활동계수(중성화·연령·비만도에 따라 1.2~1.8)로 계산이 갈린다. MVP에서는 `pet_feeding_logs.kcal`을 nullable로 두고 **급여량(g)만 기록**한다. ~~칼로리 산출은 다음 단계다.~~ → 권장 칼로리(RER/MER) 산출은 18장에서 구현했다 (2026-07-11).

### 식단 추천 — MVP 범위

`HEALTHCARE_EXPANSION.md` 2장의 비목표(*"의료 진단·질병별 식단 처방을 제공하지 않는다"*)는 **MVP/PoC 동안 유보**한다. 의학 전문가가 합류해 감수하고, 법률 검토는 그 이후에 붙는다.

MVP 구현 기준:
- 알러지·질병에 해당하는 재료를 **제외**하고 남은 칼로리 안에서 후보를 고른다.
- 모든 추천 화면에 **"AI 추정값이며 의학적 조언이 아닙니다"**를 고지한다. 이 고지는 전문가 감수 전까지 제거하지 않는다.
- 추천 결과는 `diet_recommendations`에 캐시해 LLM 재호출을 막는다.

---

## 7. 사용자 층 API 계약 (v2 1차 구현분 — 확정)

> 2026-07-09 확정. 구현 범위: `user_consents` · `user_health_profiles` · `user_conditions` · `user_allergies` 4테이블과 아래 엔드포인트. 그룹·반려동물·추천은 다음 차수다.

전부 `Authorization: Bearer` 필수. 상태코드 규약:
- **401** — 미로그인 (기존과 동일)
- **403** — 로그인했지만 `sensitive_health` 동의가 **유효하지 않음**(없음·철회·**버전이 낡음** — 아래 절). 앱은 403을 받으면 동의 화면으로 보낸다.
- 오류 본문은 `{"detail": "<한국어>"}` 유지.

| 메서드 | 경로 | 역할 | 동의 필요 |
|---|---|---|:---:|
| `GET` | `/api/me/consents` | 내 동의 이력 (최신 우선). 각 항목에 `is_current: bool` (2026-09-13) | — |
| `POST` | `/api/me/consents` | 동의 기록. body `{kind, version}` → 201 | — |
| `POST` | `/api/me/consents/revoke` | 철회. body `{kind}` → 아래 파기 규칙 | — |
| `GET` `PUT` | `/api/me/health-profile` | 혈액형·Rh. PUT body `{blood_type?, rh?}` | ✔ |
| `GET` `PUT` | `/api/me/conditions` | 질병 목록. PUT은 **replace-all** `{conditions: string[]}` | ✔ |
| `GET` `PUT` | `/api/me/allergies` | 알러지 목록. PUT은 **replace-all** `{allergies: [{allergen, severity?}]}` | ✔ |

### 민감정보 동의는 버전이 바뀌면 재동의 전까지 무효다 (2026-09-13, KCAL-22)

**유효 = 해당 kind 의 최신 행이 철회되지 않았고 AND `version` 이 현재 버전.** 판정은
`consent_service.get_consent_state`/`has_active_consent` 한 곳이고, `require_sensitive_consent`
(`api/consent_api.py`)와 진료 메모 가림(`api/visit_api.py`)이 그대로 따른다.

**왜**: 개인정보보호법 제23조는 민감정보를 **알린 목적·항목 범위에서만** 처리하게 한다. v1.0 은
혈액형·질병·알러지를 "식단 추천에서 거르는 데"만 알렸는데, 그 뒤 검사 수치(리비전 0027)와 진료
메모(0028)를 같은 동의로 받고 경고·주간 조언·진료 리포트에도 썼다. 문구를 넓혀 v1.1 로 올려도
판정이 버전을 보지 않으면 v1.0 동의자를 옛 동의로 계속 처리하게 된다 — 2026-09-13 이전의
`has_active_consent` 가 그 상태였다.

- **`is_current`** (`GET·POST /api/me/consents` 응답): 그 행의 `version` 이 그 kind 의 현재 버전인가.
  컬럼이 아니라 응답 시 계산한다(`consent_service.serialize_consent`). 현재 버전을 모르는 kind 는 `true`.
  옛 행은 이력으로 남으므로 한 kind 에 `false` 행과 `true` 행이 함께 있을 수 있다.
- **403 문구가 둘이다.** 최신 행이 살아 있는데 버전만 낡았으면
  `"건강 정보 동의 내용이 바뀌었어요. 내 정보 → 동의 관리에서 다시 동의해 주세요."`, 동의 이력이
  없거나 철회됐으면 기존 `"건강 민감정보 이용 동의가 필요합니다. 동의 후 다시 시도해주세요."`.
  이미 동의한 사람에게 "동의가 필요합니다"라고만 하면 왜 막히는지 알 수 없다. **철회를 버전보다
  먼저 본다** — 철회한 사람에게 "바뀌었으니 다시 동의하라"고 하면 철회 의사를 무시하는 문구다.
- **재동의** = 기존 `POST /api/me/consents {kind:"sensitive_health", version:"v1.2"}`(2026-10-05부터 — 그 전엔 `v1.1`). 새 행이 쌓이고
  옛 행은 남는다. 옛 버전으로 보내면 기존대로 400.
- **철회는 낡은 동의에도 된다** — 파기(아래)도 똑같이 일어난다. 효력이 멈춘 동의라도 그 동의로 모은
  데이터는 남아 있고, 철회가 그것을 없애는 유일한 경로다.
- **재동의 전까지 데이터는 지우지 않는다.** 가리기만 한다 — 다시 동의하면 그대로 보인다(진료 메모와
  같은 규칙, 31장).
- **terms·privacy·group_activity_share 는 버전으로 무효화하지 않는다** (`has_active_consent`·`get_consent_state`는 민감정보만 판정한다).
  약관은 기능 게이트가 아니라 가입 조건이라, 버전으로 무효화하면 개정마다 전 회원이 막힌다 — 그건
  이 판정이 정할 일이 아니다. 가입 시 기록은 기존처럼 앱이 보낸 버전(없으면 서버 현재 버전)이다.
- ⚠️ **`SENSITIVE_HEALTH_VERSION` 인상 = 기존 동의자 전원 재동의 필요.** 서버·앱을 **동시에 배포**한다.
  서버만 먼저 나가면 구버전 앱 사용자는 403 을 받는데 재동의(POST)도 옛 버전이라 400 이 되어 빠져나갈
  길이 없다.
#### 읽기도 동의 상태를 따른다 — 라우트는 막지 않고 서비스가 거른다 (2026-09-13)

**민감정보(질병·병기·알러지·검사 수치·진료 메모)는 `sensitive_health` 동의가 ACTIVE 일 때만 읽는다.**
읽는 경로는 둘 중 하나여야 한다: 라우트에 `require_sensitive_consent` 를 걸거나, **읽는 서비스가**
`consent_service.has_active_consent`/`get_consent_state` 로 확인한다.

**왜 규약이 필요해졌나.** 그전에는 "동의가 없으면 데이터도 없다"(미동의는 입력 라우트가 전부 403,
철회는 파기)가 성립해, 동의 없이 열리는 라우트가 질병을 읽어도 새지 않았다. 낡은 동의는 **데이터를
가진 채 무효**라 그 전제가 깨졌다 — 실측으로 v1.0 사용자의 `/api/me/labs` 는 403 인데 같은 칼륨 수치가
`/api/me/report` 에는 200 으로 실렸다.

동의 없이도 열려 있어야 하는 라우트(칼로리 요약·끼니 리포트·가이드 목록)는 **403 으로 막지 않고
민감정보 자리만 비운다.** 응답 형태는 그대로다(앱 계약 불변).

| 라우트 | 동의가 ACTIVE 가 아닐 때 | 거르는 곳 |
|---|---|---|
| `GET /api/me/summary` · `GET /api/me/trends` | `nutrients: null` (질환 축 없음과 같은 모양) | `day_nutrition.get_day_nutrient_axes`·`get_period_nutrient_axes` |
| `GET /api/me/report` | `conditions: []` · `ckd_stage_label: null` · `labs: []` · `nutrients: null`. **OUTDATED 일 때만** `notice` 끝에 "건강 정보 동의 내용이 바뀌어 다시 동의하기 전까지 질환·병기·검사 수치는 이 기록에 싣지 않았습니다." | `medical_report_service.build_report` |
| `GET /api/guides` | `is_mine` 전부 false, 기본 순서 | `guide_service.list_guide_summaries` (라우트가 직접 읽던 것을 옮겼다) |
| `GET /api/me/next-visit` | `outcome: null` | `api/visit_api.py` (31장) |

- 리포트의 추가 문장을 **OUTDATED 에만** 붙이는 이유: 진료 문서에서 질환이 조용히 빠지면 "질환 없음"으로
  읽힌다. MISSING·REVOKED 는 실을 데이터가 애초에 없어(입력 차단·파기) 빠진 것이 없다 — 빠졌다고 쓰면
  그것도 틀린 기록이다.
- 그 밖에 질병·병기·알러지·검사를 읽는 서비스(`nutrition_service` 경고, `recommendation_service`,
  `coaching_service`, `lab_api` 의 `lab-panels`)는 전부 `require_sensitive_consent` 라우트에서만 불린다.
- 규약은 `tests/test_sensitive_read_gating.py` 가 고정한다.

### 파기 규칙 — 민감정보는 soft delete가 아니다

`sensitive_health` 철회 시 아래를 **물리 삭제**한다(파기). 동의 행 자체는 `revoked_at`을 채워 증빙으로 남긴다. 재동의하면 새 동의 행을 만들고(이력 보존) 데이터는 처음부터 다시 입력받는다.

| 대상 | 처리 | 근거 |
|---|---|---|
| `user_health_profiles` · `user_conditions` · `user_allergies` | 행 삭제 | 혈액형·질병·알러지 |
| `lab_results` (리비전 0027) | 행 삭제 | 검사 수치는 그 자체가 건강 민감정보다 |
| `care_visits.outcome` (리비전 0028) | **컬럼만 NULL** | 진료 메모는 민감할 수 있으나 `scheduled_on`(날짜)은 아니다 — 철회했다고 진료 일정까지 잃게 하는 것은 필요 이상의 파기다(31장) |
| `diet_recommendations` (리비전 0006, **2026-09-13 추가**) | 행 삭제 | **민감정보에서 파생된 값**을 저장한다 — `excluded`에 질병·알러지 코드·라벨, `items[].reason`에 질병 태그 문구. 파생 캐시라 다음 요청에 다시 계산되므로 JSONB 일부를 도려내지 않고 행째 지운다 |

> ⚠️ **2026-08-19 정정.** 그전까지 이 목록은 앞의 셋에 멈춰 있었고, 리비전 0027·0028이
> 민감정보 테이블을 추가할 때 갱신되지 않았다 — **철회해도 검사 수치가 남아 있었다.** 조회는
> 403으로 막혔지만 파기는 "접근을 막는 것"이 아니라 "없애는 것"이다. 탈퇴 연쇄
> (`account_service.delete_account`)와 **서로 다른 목록**이라 한쪽만 고치면 반복된다.
> 규약은 `tests/test_consent_revoke_destroys.py`가 고정한다.
>
> **앱의 철회 확인 문구도 같은 작업 단위에서 고친다** (`app/me/consents.tsx`) — 무엇을 잃는지
> 모르고 누르면 고지의 의미가 없다.

### 값 제약

- `consents.kind`: `sensitive_health` / `terms` / `privacy`
- `blood_type`: `A` / `B` / `O` / `AB` / `unknown`, `rh`: `+` / `-` (둘 다 nullable — 모름 허용)
- `condition`: ~~`diabetes` / `pregnancy` / `ckd` / `cancer` / `hypertension`~~ → 10장의 `condition_types` 참조 테이블로 검증한다 (2026-07-09 v3)
- `allergen`: ~~자유 문자열(100자)~~ → 10장의 `allergen_types` 표준 코드로 검증한다 (2026-07-09 v3), `severity`: `mild` / `severe` (nullable)
- replace-all PUT에 빈 배열 → 전체 삭제로 처리

### 온보딩 게이트 (앱)

로그인 후 `GET /api/me/profile`이 404면 온보딩 미완료로 보고 `/onboarding`으로 보낸다. 온보딩 순서는 `HEALTHCARE_EXPANSION.md` 9장: 동의(0) → 신체(1, 기존 `PUT /api/me/profile`) → 혈액형(2) → 질병(3) → 알러지(4) → 목표(5, 기존 `PUT /api/me/goal`). 0단계에서 동의하지 않으면 2~4를 건너뛴다.

### 인증 견고화 (2026-07-12 — 리비전 0011·0012, 앱 계약 무변)

구현은 전부 `services/auth_service.py`. 상수도 그 모듈 상단에 있다.

| 항목 | 내용 | 상수 |
|---|---|---|
| OTP 브루트포스 방어 | `phone_verification_codes.attempt_count`(0011). 검증 실패마다 증가, **5회 초과 시 코드 무효화**(consumed_at). 실패 응답은 기존 400·같은 메시지 유지 | `MAX_CODE_ATTEMPTS = 5` |
| 단일 유효 코드 | 새 코드 발급 시 같은 phone+purpose의 미소비 코드를 전부 무효화한다 | — |
| request-code rate limit | 번호당 재요청 쿨다운 60초 + 시간당 5회 (DB 발급 이력 카운트, 별도 인프라 없음). 초과 시 **429** `{"detail": "<한국어>"}` — 앱은 `readErrorMessage`로 detail을 그대로 표시하므로 안전 | `REQUEST_CODE_COOLDOWN_SECONDS = 60`, `REQUEST_CODE_HOURLY_LIMIT = 5` |
| 세션 토큰 해시 저장 | `auth_sessions.token`에 sha256 해시 저장, 조회는 해시 비교. 원문은 발급 응답에서만 나간다(앱이 받는 토큰 형식 불변). 0012가 기존 평문 토큰을 해시로 변환해 **기존 세션을 보존**했다. downgrade는 불가(해시 비가역) | — |
| 휴대폰 패턴 검증 | 정규화(82→0) 후 `01[016789]` + 7~8자리만 허용. 유선번호(02...)는 400 | `_MOBILE_PHONE_PATTERN` |
| 환경 게이트 | `APP_ENV=production`이면 기동 시 `ensure_production_auth_config()` fail-fast (pepper 기본값·dev_code 노출 차단). CORS localhost 정규식은 development 전용 | `main.py` |

SMS 발송 연동·refresh 토큰은 이 범위에 없다 (사용자 결정 대기).

---

## 8. 배포 구조 (2026-07-09 확정)

**FastAPI가 Expo 웹 빌드를 서빙하는 단일 배포 단위**로 간다.

```
kcal/build-web.sh  →  npx expo export --platform web  →  kcalAI-model/webapp/
                                                          └─ FastAPI가 정적 서빙 (/api 이외 전부)
```

- 웹 번들은 export 시점에 `EXPO_PUBLIC_*_URL`을 **상대 경로**(`/api/...`)로 받아 같은 origin을 본다. CORS가 웹에서는 사라진다. 네이티브는 기존 절대 URL 기본값 그대로다.
- `webapp/`은 빌드 산출물이므로 **커밋하지 않는다** (`.gitignore`).
- DB는 Docker Postgres 유지 (같은 VM, 추가 비용 0). 관리형 DB 이전은 실사용자 데이터가 쌓이는 시점의 결정이다.
- 스키마 변경은 계속 Alembic 리비전으로만 한다.
- **프로덕션 웹 반영은 `deploy.yml`에 export 단계가 필요하다.** 워크플로 수정은 사용자 확인 후 별도 진행.

---

## 9. 그룹·반려동물 API 계약 (v2 2차 구현분 — 확정)

> 2026-07-09 확정. 구현 범위: 6장의 `groups` · `group_members` · `pets` · `group_pets` · `pet_feeding_logs` 5테이블과 아래 엔드포인트 (리비전 0004). 연동·추천(`health_integrations` 이하)은 다음 차수다.

7장의 규약을 그대로 따른다:
- 전부 `Authorization: Bearer` 필수. **401** = 미로그인.
- **403** = 로그인했지만 권한 없음 (그룹 멤버가 아님).
- **404** = 리소스 없음. **반려동물은 남의 소유일 때도 404다** — 존재 자체를 숨긴다 (`meal_logs` 삭제와 같은 규칙).
- 오류 본문은 `{"detail": "<한국어>"}`.
- `Numeric` 컬럼(`weight_kg`, `amount_g`)은 JSON에서 **float**로 직렬화된다.
- 서비스 레이어 예외 → HTTP 매핑: `ValueError`→400, `PermissionError`→403, `LookupError`→404.

| 메서드 | 경로 | 역할 | 권한 |
|---|---|---|---|
| `POST` | `/api/groups` | 그룹 생성 → **201**. owner = 현재 사용자. `invite_code`는 **서버 생성** 8자(대문자·숫자, 혼동 문자 I/L/O/0/1 제외). 생성자는 `group_members`에 `role=owner`로 자동 참여한다 | 로그인 |
| `GET` | `/api/groups` | 내가 속한 그룹 목록 (`GroupSummary[]`) | 로그인 |
| `GET` | `/api/groups/{id}` | 상세 + 멤버 목록 + 참여 반려동물 목록 | **멤버만.** 아니면 403, 없는 그룹 404 |
| `POST` | `/api/groups/join` | body `{invite_code}`로 참여 → `GroupSummary`. 코드 불일치 404, 이미 멤버 400. 대소문자는 서버가 대문자로 정규화 | 로그인 |
| `POST` | `/api/groups/{id}/pets` | body `{pet_id}`로 그룹에 반려동물 참여 → **201** `{message}`. 이미 참여 400 | **그룹 멤버이면서 펫 소유자** (멤버 아님 403, 펫 없음/남의 펫 404) |
| `POST` | `/api/pets` | 등록 → **201** `PetResponse`. owner = 현재 사용자 | 로그인 |
| `GET` | `/api/pets` | 내 반려동물 목록 (`deleted_at IS NULL`) | 로그인 |
| `PUT` | `/api/pets/{id}` | 수정 (전체 교체). 없음/남의 소유 404 | **소유자만** |
| `DELETE` | `/api/pets/{id}` | soft delete (`deleted_at`) → `{message}` | **소유자만** |
| `POST` | `/api/pets/{id}/feedings` | 급여 기록 → **201**. `amount_g`(g)만 필수, `kcal`은 nullable 수동 입력 (권장 칼로리 산출은 18장 — 급여 kcal 을 자동 계산하지 않는다) | **소유자 또는 펫이 참여한 그룹의 멤버** (가족이 함께 급여를 기록한다) |
| `GET` | `/api/pets/{id}/feedings?date=YYYY-MM-DD` | 날짜별 조회. `date` 생략 시 오늘(UTC), 하루 경계는 UTC (기존 `/api/meals`와 동일) | 〃 |

### 응답 스키마 (확정)

`GroupSummary` — 생성·목록·참여가 같은 형태를 반환한다:

```jsonc
{
  "id": 1, "owner_id": 3, "name": "우리집", "kind": "family",
  "invite_code": "A7K2MPQ9",         // 멤버에게만 보인다 (목록·상세가 이미 멤버 전용)
  "role": "owner",                    // 현재 사용자의 역할
  "member_count": 2,
  "created_at": "2026-07-09T05:00:00Z"
}
```

`GET /api/groups/{id}` (`GroupDetailResponse`):

```jsonc
{
  "id": 1, "owner_id": 3, "name": "우리집", "kind": "family",
  "invite_code": "A7K2MPQ9", "created_at": "...",
  "members": [
    // 다른 멤버의 휴대폰 번호 원본은 노출하지 않는다 (개인정보 최소노출).
    { "user_id": 3, "phone_number_masked": "010****1111", "role": "owner", "joined_at": "..." }
  ],
  "pets": [
    { "pet_id": 1, "name": "콩이", "species": "dog", "joined_at": "..." }
  ]
}
```

`PetResponse`:

```jsonc
{
  "id": 1, "owner_id": 3, "name": "콩이", "species": "dog",
  "breed": "poodle",        // nullable
  "birth_year": 2021,       // nullable
  "weight_kg": 4.2,         // nullable, float
  "is_neutered": true,      // nullable (모름 허용)
  "recommended_kcal": 329,  // 권장 일일 칼로리(MER). 응답 시 계산, 미저장. 체중 없음·other 는 null (18장)
  "created_at": "...", "updated_at": "..."
}
```

`FeedingResponse`:

```jsonc
{
  "id": 1, "pet_id": 1, "fed_at": "2026-07-09T08:00:00Z",
  "food_label": "로얄캐닌 미니 어덜트",
  "amount_g": 60.0,         // float
  "kcal": null,             // MVP 에서는 항상 null 이어도 된다
  "created_at": "..."
}
```

### 값 제약

- `groups.kind`: `family` / `couple` / `friends` / `challenge`
- `group_members.role`: `owner` / `member`
- `pets.species`: `dog` / `cat` / `other`, `breed` 자유 문자열(50자)
- `invite_code`: 서버 생성 8자. 클라이언트가 지정할 수 없다
- `amount_g`: `> 0` 필수, `kcal`: nullable (`>= 0`)
- 중복 방지: `(group_id, user_id)` · `(group_id, pet_id)` unique
- 펫 soft delete 후에는 그룹 상세의 `pets` 목록·급여 API에서 모두 제외된다 (`deleted_at IS NULL` 필터)

---

## 10. 선택지 참조 테이블 · 메타 API (v2 3차 — 확정)

> 2026-07-09 확정. 구현 범위: `condition_types` · `allergen_types` 2테이블(리비전 0005, 시드 포함)과 `GET /api/meta/options`. 식단 추천(`diet_recommendations`)의 선행 작업이다 — 추천의 제외 재료·식이 규칙이 이 테이블을 조인한다.

### 규칙 — 어떤 선택지를 DB로 관리하는가

**선택지가 서비스 로직의 데이터와 조인되거나 릴리즈 없이 늘어나야 하면 참조 테이블, 화면 구조·계산식 자체에 붙어 있으면 코드 enum.**

| 선택지 | 판정 | 이유 |
|---|---|---|
| 질병(condition) | **참조 테이블** | 추천의 식이 규칙 태그가 붙는다 |
| 알러지(allergen) | **참조 테이블** | 추천의 제외 재료 키워드가 붙는다. 자유 문자열은 조인 불가 |
| 끼니(meal_type) | 코드 enum 유지 | summary 계약이 4종 고정 키를 반환하는 구조적 값 |
| 섭취량 비율 | 코드 enum 유지 | UI 프리셋일 뿐, 값 자체는 자유 숫자 |
| 혈액형/Rh | 코드 enum 유지 | 보편·불변, 붙는 로직 없음 |
| 그룹 kind, 펫 species | 코드 enum 유지 | 로직이 붙는 시점에 참조 테이블로 승격 |

### 테이블

| 테이블 | 컬럼 |
|---|---|
| `condition_types` | `code` `String(30)` PK · `label_ko` `String(50)` NOT NULL · `dietary_tags` JSONB(문자열 배열) · `sort_order` `Integer` · `is_active` `Boolean` default true |
| `allergen_types` | `code` `String(30)` PK · `label_ko` `String(50)` NOT NULL · `exclude_keywords` JSONB(문자열 배열) · `sort_order` `Integer` · `is_active` `Boolean` default true |

`dietary_tags` · `exclude_keywords`는 **추천 엔진 내부용**이다. 메타 API로 노출하지 않는다.

### 시드 (0005 데이터 마이그레이션에 포함)

| condition_types.code | label_ko | dietary_tags |
|---|---|---|
| `diabetes` | 당뇨 | `["low_sugar", "low_gi"]` |
| `pregnancy` | 임신 중 | `["no_alcohol", "no_raw"]` |
| `ckd` | 신장 질환 | `["low_sodium", "low_potassium", "low_phosphorus"]` |
| `cancer` | 암 치료 중 | `["high_protein", "food_safety"]` |
| `hypertension` | 고혈압 | `["low_sodium"]` |

| allergen_types.code | label_ko | exclude_keywords |
|---|---|---|
| `peanut` | 땅콩 | `["땅콩", "피넛"]` |
| `milk` | 우유 | `["우유", "유제품", "치즈", "버터", "크림"]` |
| `shellfish` | 갑각류 | `["새우", "게", "랍스터", "갑각류"]` |
| `egg` | 계란 | `["계란", "달걀", "마요네즈"]` |
| `wheat` | 밀 | `["밀", "밀가루", "빵", "면", "파스타"]` |
| `soy` | 대두 | `["대두", "콩", "두부", "간장", "된장"]` |
| `peach` | 복숭아 | `["복숭아"]` |

### 기존 데이터 마이그레이션 (0005)

- `user_conditions.condition`에 FK(`condition_types.code`) 추가. 기존 값 5종은 코드와 동일하므로 변환 불필요.
- `user_allergies.allergen`은 지금까지 **한국어 자유 문자열**이 저장됐다. 0005에서 시드의 `label_ko → code` 역매핑으로 변환한 뒤 FK(`allergen_types.code`)를 건다. 매핑 불가 행은 **삭제**한다 (로컬 dev 데이터뿐이며, 재온보딩으로 복구 가능).

### API

| 메서드 | 경로 | 역할 |
|---|---|---|
| `GET` | `/api/meta/options` | 온보딩 선택지 목록. **Bearer 필수** (7장 규약 일관), `sensitive_health` 동의는 요구하지 않는다 — 동의 화면 다음이 질병 선택이다 |

응답 (확정 — `is_active=true`만, `sort_order` 오름차순):

```jsonc
{
  "conditions": [ { "code": "diabetes", "label": "당뇨" }, ... ],
  "allergens":  [ { "code": "peanut",   "label": "땅콩" }, ... ]
}
```

### 검증 방식 변경

- `PUT /api/me/conditions` · `PUT /api/me/allergies`의 값 검증을 Pydantic `Literal`에서 **서비스 레이어의 참조 테이블 조회**로 바꾼다. 없는 코드는 400 `{"detail": "<한국어>"}`.
- `PUT /api/me/allergies` 요청의 `allergen` 값 의미가 자유 문자열 → **표준 코드**로 바뀐다. 앱도 같은 작업 단위에서 코드 전송으로 변경한다.
- `severity`는 `mild`/`severe` `Literal` 유지 (구조적 값).

### 앱 규칙

- 온보딩 질병·알러지 화면은 진입 시 `GET /api/meta/options`를 읽어 칩을 그린다. 실패 시 **번들 폴백 상수**(시드와 동일 code/label)로 그린다 — 온보딩이 네트워크 오류로 막히면 안 된다.
- '없음' 칩은 서버 값이 아니라 앱 전용 (`replace-all PUT` 빈 배열).

---

## 11. 식단 추천 API 계약 (v2 4차 — 확정)

> 2026-07-10 확정. 6장 MVP 기준(제외 → 남은 칼로리 내 후보 · 고지 · 캐시)의 구현 계약. 고지 문구는 전문가 감수 전까지 유지한다.

### 왜 LLM 생성인가 — "LLM은 제안, 코드는 검증"

"LLM 추천은 일관성이 없다"는 우려는 두 종류로 나뉘고, 각각 결정적 장치가 담당한다:

| 우려 | 담당 | 방법 |
|---|---|---|
| 알러지·질병 제외가 매번 지켜지나 (안전) | **서버 코드** | LLM 출력의 각 항목을 `allergen_types.exclude_keywords`로 **후처리 검사**해 걸리면 탈락시킨다. 프롬프트의 제외 지시는 1차 방어일 뿐, 최종 보장은 코드다 |
| 같은 요청에 답이 바뀌나 (재현성) | **캐시** | `(user_id, rec_date, meal_type)` 단위 1회 생성 후 `diet_recommendations`에 저장. 같은 날 재조회는 항상 같은 결과. 날이 바뀌면 새 추천 — 이 가변성은 결함이 아니라 다양성이다 |
| 응답 형태가 흔들리나 | **JSON 강제** | `nutrition/estimate`와 동일 패턴 (JSON-only 프롬프트, 파싱 실패 502) |
| 메뉴 콘텐츠는 누가 만드나 | **LLM** | 규칙 기반 대안은 감수된 메뉴 풀 DB 구축이 선행돼야 해 MVP 범위를 초과한다. 감수 콘텐츠가 생기면 정적 풀로 승격을 검토한다 |

캐시가 비용 통제도 겸한다 — LLM 호출은 사용자·날짜·끼니당 최대 1회(하루 최대 4회).

### 테이블 — `diet_recommendations` 구체화 (리비전 0006)

| 컬럼 | 타입 · 제약 |
|---|---|
| `id` | PK |
| `user_id` | FK→`users.id`, NOT NULL |
| `rec_date` | `Date` NOT NULL — 클라이언트가 보낸 날짜 (summary와 동일하게 서버는 시간대 해석을 하지 않는다) |
| `meal_type` | `String` NOT NULL — 4장 `MealType` 4종과 동일 문자열 |
| `items` | JSONB — `[{"name": str, "kcal": int, "reason": str}]` (kcal은 LLM 추정값, 고지 대상) |
| `excluded` | JSONB — 반영된 제외 조건: `{"type": "allergen"\|"condition", "code", "label"}` + 후처리로 실제 탈락한 항목: `{"type": "filtered", "name", "matched_keyword"}` |
| `source` | `String(20)` default `'llm'` |
| `created_at` | server_default now |

UNIQUE(`user_id`, `rec_date`, `meal_type`).

⚠️ `excluded`(질병·알러지 코드·라벨)와 `items[].reason`(질병 태그 문구)은 **민감정보에서 파생된 값**이라 `sensitive_health` 철회 시 이 테이블의 행을 삭제한다 (2026-09-13, 7장 파기 규칙).

### API

| 메서드 | 경로 | 역할 |
|---|---|---|
| `GET` | `/api/recommendations?meal_type=<4종>&date=<YYYY-MM-DD>` | 해당 날짜·끼니 추천. **Bearer + `sensitive_health` 동의 필수(403)** — 질병·알러지를 조회에 사용하므로 7장 규약을 따른다 |

동작: 캐시 조회 → 있으면 그대로 반환(`cached: true`) → 없으면 (a) 남은 칼로리 = `target_kcal - consumed`(summary와 동일 산식, 목표 미설정이면 null로 두고 일반 추천), (b) 사용자의 `condition_types.dietary_tags` · 알러지 `label_ko` 목록으로 프롬프트 구성, (c) LLM 호출(JSON 강제, 후보 3개), (d) `exclude_keywords` 후처리 필터, (e) 저장 후 반환.

응답 (확정):

```jsonc
{
  "meal_type": "lunch",
  "rec_date": "2026-07-10",
  "items": [ { "name": "...", "kcal": 520, "reason": "..." } ],
  "excluded": [ { "type": "allergen", "code": "egg", "label": "계란" } ],
  "cached": false,
  "disclaimer": "AI 추정값이며 의학적 조언이 아닙니다."
}
```

- `disclaimer`는 **서버가 내려보낸다** — 앱 하드코딩 문구가 화면마다 어긋나는 것을 막는다.
- LLM 실패·파싱 실패는 502 (estimate와 동일). 후처리 탈락으로 items가 비면 비운 채로 저장·반환한다 — 앱이 빈 상태를 그린다 (재호출로 토큰을 태우지 않는다).

> **개정 (12장):** 식약처 음식 DB 도입으로 후보 생성 방식과 폴백이 12장 기준으로 바뀐다. 응답 계약은 동일.

> **개정 (신장병 강화, `docs/CKD_NUTRITION.md`):** 위 예시에 아래 필드가 **추가**됐다 (전부 nullable·기본값 있음 → 하위호환이지만 앱과 같은 작업 단위에서 배포한다).
>
> - `items[].sodium_mg`·`potassium_mg`·`phosphorus_mg`·`protein_g` — 1인분 실측값, 미측정은 `null` (2026-07-20, CKD_NUTRITION 3-1).
> - `items[].potassium_tier`·`phosphorus_tier` — `"low"|"mid"|"high"|null`. **칼륨·인 제한 태그를 가진 사용자에게만** 채운다 (2026-07-21, CKD_NUTRITION 3-4).
> - `tips: string[]` — 질병 기반 식이 안내. 비해당은 `[]`.
> - `tier_notice: string|null` — 등급을 노출할 때만 채우는 고지.
>
> `tips`·`tier_notice`·두 `*_tier`는 **저장하지 않고 매 요청 계산**한다. 질병을 추가·삭제하면 캐시된 값이 거짓이 되기 때문이다. 그래서 `recommendation_service.get_recommendation`은 저장 행이 아니라 응답 dict를 반환하고, 그 `items`는 **등급을 얹은 응답용 복사본**이다 — 저장 원본(`DietRecommendation.items`)이 아니다.

---

## 12. 식약처 음식 DB 도입 — 추천 grounding (v2 5차 — 확정)

> 2026-07-10 확정. 원본: `kcal/data/식품의약품안전처_통합식품영양성분정보(음식)_20260429.csv` (19,495행 · 고유 식품명 15,568 · UTF-8 BOM). 가공식품 DB(29.8만 건 xlsx)는 보류. 원본 파일은 레포에 커밋하지 않는다.

### 원본의 두 가지 함정 (임포트가 반드시 처리)

1. **영양값은 100g/100ml 기준**(`영양성분함량기준량`)이고 1인분이 아니다. 1인분 값 = 원본값 × `식품중량` ÷ 기준량. 식품중량 누락 12행은 100g 기준으로 저장하고 `serving_desc`를 `"100g당"`으로 남긴다. 같은 `식품중량`의 숫자를 `serving_size_g`(1인분이 몇 g)로도 저장한다 — g/ml 구분 없이 밀도≈1로 그대로. 식품중량 누락 행은 `serving_desc="100g당"`이므로 `serving_size_g=100`(100g 기준값 → 사용자 g 입력 시 kcal × 입력g/100, 2026-07-18).
2. **식품명이 유일하지 않다** (프랜차이즈 동일 메뉴가 업체별 중복, 최대 20행). 같은 이름은 식품중량이 있는 행 우선으로 1행만 선택한다.

### `food_nutrition` 확장 (리비전 0007)

추가 컬럼 (전부 nullable): `sugar_g` · `sodium_mg` · `potassium_mg` · `phosphorus_mg` (Numeric) · `food_group` (String(30), 원본 `식품대분류명`). `source`에 `'mfds'` 값 추가. 임포트는 idempotent upsert이며, **같은 라벨의 `source='llm'` 행은 mfds가 덮어쓴다** — 실측이 추정에 우선한다.

**`serving_size_g` 확장 (리비전 0019):** 앱이 사용자가 먹은 g을 자유 입력하면 kcal을 재계산할 수 있도록, 1인분이 몇 g인지(= `serving_desc`가 가리키는 1회 제공량의 무게)를 담는 `Numeric(6,1)` nullable 컬럼. 앱은 `serving_ratio = 사용자입력g ÷ serving_size_g`로 환산하고, **ml은 밀도≈1로 g과 동일 수치 취급**(국·죽·면 국물류 — "291.90ml"이면 291.9). 값이 없으면(원물 등 1회 제공량 미상) NULL → 앱이 인분 모드로 폴백. 채우는 경로: `import_mfds_food.py`는 원본 `식품중량` 숫자를(누락 "100g당" 행은 100), `correct_common_foods.py`·`seed_curated_foods.py`는 `serving_desc`에서 g/ml 숫자를 파싱(공용 헬퍼 `services/serving_size.py`, "100g당"·"1그릇"처럼 무게 없는 표기는 None), estimate의 llm 신규 적재는 Gemini `serving_desc`를 같은 헬퍼로 파싱(19장). `import_mfds_raw.py`·`import_mfds_processed.py`도 채운다(2026-07-18) — "100g당"/"100ml당" 기준량형은 `serving_size_g=100`(100g 기준값 → 사용자 g 입력 시 kcal × 입력g/100), 가공식품 "1회 제공량 (약 Xg)"은 공용 헬퍼로 파싱. upsert `set_`에 `serving_size_g`를 넣되 `where source in (...)` 가드가 있어 재임포트가 다른 경로(mfds 요리·curated 보정)의 값을 덮지 않는다. **estimate 응답에 `serving_size_g: float | None`으로 실린다(앱 계약 변경 — `k-calAI-RN`과 함께 배포).**

임포트 스크립트는 서버 레포 안에 두고(`scripts/` 관례 확인 후 배치), 원본 CSV 경로를 인자로 받는다.

### 추천 후보 생성 개정 — "DB가 후보, LLM은 선택·설명"

11장의 "LLM은 제안, 코드는 검증"에서 검증 축을 실측 DB로 강화한다:

1. **후보 풀 추출 (코드)** — `food_nutrition`(source='mfds')에서:
   - `meal_type` 대분류 매핑 (2026-07-10 임포트 후 `SELECT DISTINCT food_group` 25종 실측으로 확정): `breakfast/lunch/dinner` → 밥류 · 죽 및 스프류 · 국 및 탕류 · 찌개 및 전골류 · 면 및 만두류 · 구이류 · 볶음류 · 찜류 · 조림류 · 튀김류 · 전·적 및 부침류 · 생채·무침류 · 나물·숙채류 · 김치류 (14종), `snack` → 빵 및 과자류 · 음료 및 차류 · 유제품류 및 빙과류 · 과일류 (4종). 나머지 7종(장류, 양념류 · 장아찌·절임류 · 젓갈류 — 양념·소량 반찬 / 수·조·어·육류 · 곡류, 서류 제품 · 두류, 견과 및 종실류 · 채소, 해조류 — 원재료성 소수 행)은 어떤 끼니에도 넣지 않는다. 코드 상수는 `services/recommendation_service.py:MEAL_FOOD_GROUPS`
   - 알러지 `exclude_keywords` 이름 매칭 행 사전 제거
   - 남은 칼로리 이하(1인분 kcal 기준, 목표 미설정이면 미적용)
   - **대표 메뉴 우선 (2026-10-05, 그룹 내 첫 정렬 키)** — 13장 "그룹 내 정렬 순서 — 대표 메뉴가 먼저" 절 참고
   - 질병 태그 수치 정렬: `low_sodium`→나트륨↑ 제외 아님 오름차순 우선, `low_sugar`/`low_gi`→당류 오름차순, `low_potassium`→칼륨, `low_phosphorus`→인. **의학 임계값을 정하지 않는다** — 처방이 아니라 상대 우선순위다 (MVP 고지 유지)
   - 정렬 상위에서 후보 30~50개를 LLM에 전달
2. **선택·설명 (LLM)** — 후보 목록(이름·kcal)을 주고 3개를 골라 끼니 구성으로 묶고 `reason`을 쓰게 한다. **items의 kcal은 LLM 출력이 아니라 DB 실측값으로 서버가 채운다.** LLM이 목록 밖 이름을 내면 그 항목은 탈락(검증은 코드).
3. **후처리 알러지 필터는 유지** (11장) — 후보 풀 사전 제거와 이중 방어.
4. **LLM 실패 시 폴백 (신규)** — 502로 끝내지 않고 후보 풀 상위 3개를 고정 `reason`(태그 기반 문구)으로 반환하며 `source='rule'`로 저장한다. 정적 데이터가 생겼으므로 추천은 HF 장애와 무관하게 항상 동작한다.

응답 계약(11장)은 변하지 않는다. `rec_date`·`meal_type` 캐시 재현성 규칙도 동일.

> **개정 (13장):** LLM 선택 단계가 제거되고 규칙 폴백이 본선으로 승격되었다. 후보 풀 추출·대분류 매핑은 13장에서도 이 장 기준 그대로다.

---

## 13. LLM 전면 배제 — 순수 데이터셋 파이프라인 (v3 — 확정)

> 2026-07-10 확정 (사용자 결정). **AI는 이미지→음식명 추출까지만 쓴다.** 음식명 이후의 모든 단계(칼로리 측정·식단 추천)는 식약처 DB만 사용한다. 12장의 "LLM 선택" 단계를 제거하고 규칙 폴백을 본선으로 승격한다.

### 결정 근거

- 일관성: 같은 입력 → 항상 같은 출력. 캐시 없이도 결정적이다.
- 비용·가용성: HF/외부 API 의존이 인식 단계 하나로 줄어든다. 추천·측정은 장애·토큰과 무관하게 항상 동작한다.
- 12장에서 구현·검증된 규칙 폴백(source='rule')이 그대로 본선이 된다.

### 파이프라인 (확정)

```
사진 → [AI] 음식명 추출 (Gemini 비전 단일 백엔드 — YOLO/torch 제거, 2026-07-12)
     → [DB] 음식명 유사도 검색 (pg_trgm) → 영양값·kcal
     → [DB] 식단 추천 (규칙 기반 후보·선정)
```

### 유사도 검색 — `/api/nutrition/estimate` 개정 (리비전 0008)

인식 라벨과 DB 식품명은 정확히 일치하지 않는다("계란찜" vs "달걀찜", "김치찌개" vs "돼지고기 김치찌개"). 조회를 3단계로:

1. 정확 일치 (기존)
2. 정규화 일치 (공백 제거 등)
3. **pg_trgm 유사도**: `CREATE EXTENSION pg_trgm` + `GIN(food_label gin_trgm_ops)` 인덱스(0008), `similarity() >= 임계값(초기 0.3, 실측으로 조정)` 최고 1건. 응답의 `food_label`은 **매칭된 DB 행의 이름**이다(요청 라벨과 다를 수 있음 — 앱이 매칭 결과를 보여준다)

**동의어 변형 (2026-07-11 추가, `services/food_synonyms.py`):** trigram은 동의어를 잡지 못한다("계란찜"→"계란빵" 오매칭 실측). 각 단계는 라벨 하나가 아니라 `expand_variants()`가 만든 **변형 후보 전체**를 조회한다 — 표기 치환 규칙(계란↔달걀, 쇠고기→소고기, 소세지↔소시지, 낚지→낙지 등)과 검증된 라벨 별칭(스시→초밥, 밥→쌀밥, 후렌치후라이→감자튀김 등). DB에 양쪽 표기가 공존하므로(계란 9행·달걀 34행) **파괴적 치환이 아니라 후보 확장**이다. 선택 규칙: 1·2단계는 앞선 변형(원 라벨 우선)이, 3단계는 최고 유사도가 이기고 동률이면 앞선 변형 — 결정성 유지. 규칙 추가 기준: **대상 표기가 DB에 실재하는지 확인한 것만** 넣는다. 원물(무·과일)이나 일반명(생선구이)을 다른 음식으로 잇는 별칭은 금지 — 오매칭보다 404(수동 입력)가 정직하다.

> **실측 (YOLO 721라벨 전수, 2026-07-11):** 매칭 505→521(70.0%→72.3%), 계란 계열 오매칭 교정(계란찜→달걀찜, 계란국→달걀국, 쇠고기구이→소고기찜). 남은 미매칭 200개의 다수는 동의어 문제가 아니라 **식약처 음식(요리) DB의 범위 밖** — 원물 과일·채소(귤·포도·파프리카), 음료·주류(주스·맥주·와인), 가공 간식(사탕·크래커·시리얼), 외국 요리(가츠동·똠양꿍·파에야). 보강은 가공식품 DB 선별 임포트나 농축산물 DB 도입이 필요하다(후속 과제).

**LLM 호출을 제거한다.** 3단계 모두 실패하면 **404** `{"detail": "<한국어>"}` — 앱의 기존 kcal 수동 입력 경로로 유도한다. 502는 이 라우트에서 사라진다. 응답 스키마는 불변(`source`가 `mfds`/`curated`).

> **개정 (19장, 2026-07-13):** 조회 실패 시의 **404가 최종이 아니게 됐다** — 미등록 라벨은 LLM으로 **1회만** 추정해 `source='llm'`으로 적재하고, 이후 같은 라벨은 그 행을 읽는다. **조회 경로에 LLM은 여전히 없다**(읽기는 항상 DB). 이 장의 결정성 원칙("같은 입력 → 항상 같은 출력")은 "LLM을 안 쓴다"가 아니라 **"추정값을 동결한다"**로 충족된다. 추정 실패·게이트 탈락 시에는 이 장 그대로 404다.

### 식단 추천 개정 — 순수 규칙

12장 후보 풀 추출(대분류 매핑·알러지 사전 제거·남은 칼로리·태그 정렬)은 그대로. 선정만 바뀐다:

- **선정**: 후보 풀에서 3개. `(user_id, rec_date, meal_type)` 시드의 **결정적 셔플**로 뽑는다 — 같은 요청은 캐시 없이도 같은 결과(재현성), 날이 바뀌면 다른 조합(다양성). 질병 태그가 있으면 정렬 상위 절반에서만 뽑아 수치 우선순위를 유지한다.
- **구성 다양성**: 3개의 `food_group`이 겹치지 않게 한다(가능한 경우) — "차 3잔" 같은 구성을 막는다. breakfast/lunch/dinner는 가능하면 밥류·죽류 계열 1개를 포함한다.
- **reason**: 태그 기반 한국어 템플릿(당뇨→"당류가 낮은 순으로 고른 메뉴입니다" 등, 무태그→남은 칼로리 기준 문구). LLM 문장 생성 없음.
- `source`는 항상 `'rule'`. LLM 경로·502 제거. 응답 계약(11장)·캐시 규칙 불변.

> **구현 노트 (2026-07-10 실측 반영):** 전역 단일 정렬 풀은 이 데이터에서 구성 다양성과 양립하지 않는다 — 무가당 음료가 396종이라 당류 정렬 시 snack 풀 40개를 음료가 독식한다(실측). 따라서 후보 풀은 **대분류별 상위 쿼터**(`ceil(40 ÷ 그룹 수)`, snack 10개/식사 3개)로 뽑고, "정렬 상위 절반" 제약도 **그룹 안에서** 적용한다. 태그 수치 우선순위는 그룹 내 순위로 유지된다. 구현: `services/recommendation_service.py:_candidate_pool`.

### 그룹 내 정렬 순서 — 대표 메뉴가 먼저 (2026-10-05)

그룹 안의 정렬 키는 **① 대표 메뉴 여부 → ② 질환 태그 수치(질병 `sort_order` 순) → ③ `id`** 다.

- **왜**: 한 그룹에 '잔치국수'·'흰죽'·'연근조림' 같은 대표 메뉴와 '닭튀김_마늘 치킨'·'감자튀김_포테이트(R)'·'쌀죽(흰죽) 새일미' 같은 변형·제조사 상품 행이 섞여 있어, 태그 정렬만 하면 수치가 조금 낮은 상품 행이 앞을 차지했다 — "이번 끼니에 뭘 먹을까"의 답이 낯선 상품명이 된다.
- **판정은 이름 모양이다**: `food_label`에 `_`도 `(`도 없으면 대표 메뉴(상수 `VARIANT_NAME_MARKERS`). **정책값**이며 새 DB 필드는 없다. 실측(로컬): 식사 그룹 후보 2,011개 중 845개, 14개 그룹 모두에 있다. 적용 후 lunch 풀 42개의 변형 행 0개(질환 태그 유무 무관).
- ⚠️ **SQL `LIKE`로 판정하지 않는다** — `_`는 LIKE의 한 글자 와일드카드라 이스케이프 없이 쓰면 모든 행이 변형으로 잡힌다. `strpos`로 판정한다(`tests/test_recommendation_pool_order.py`가 이 실수를 잡는다).
- **필터가 아니라 정렬이다.** 대표 메뉴가 쿼터보다 적은 그룹은 변형 행이 채운다(snack의 `과일류`는 대표 메뉴 0개, `유제품류 및 빙과류`는 1개). 하드 배제(알러지·칼륨/인 상한·이름 키워드)는 그대로 필터라 안전성은 변하지 않는다. 질환 태그 정렬은 대표 메뉴 **안에서** 여전히 적용되고, "정렬 상위 절반" 제약도 이 순서 위에서 계산된다.
- **한계**: 이름 모양은 '흔함'이 아니다. '올갱이국' 같은 지역 음식도 대표 메뉴로 잡힌다. 진짜 신호는 원본 CSV의 지역·제조사 컬럼이나 실제 기록 빈도이고, 둘 다 지금 DB에 없다 — 다음 단계다.
- **캐시**: 이미 만들어진 추천(`diet_recommendations`, 같은 사용자·날짜·끼니)은 그날은 그대로 나간다. 새 순서는 캐시가 없는 날·끼니부터 반영된다.

### 한 끼 양을 모르는 행은 추천하지 않는다 (2026-12-20)

원본 19,495행 중 **1,213행은 `식품중량`이 영양값 기준량(100 g/ml) 그대로**다. 한 끼 양이 아니라 100 g 당 값인데 임포트가 "1인분 (약 100g)"으로 저장해, 나트륨이 실제보다 낮게 보이고 `low_sodium` 정렬에서 앞에 왔다 — 신장병 저녁 후보에 김치순두부(100 ml·107 mg)·팟타이(100 g·270 mg)가 들어갔다(김치찌개는 400 g·1,964 mg). 운영 DB 도 같았다.

- **후보에서 뺀다**: `serving_size_g = 100` 인 행 전부, 그리고 한 그릇 음식(국·찌개·면·죽, `BOWL_GROUPS`)에서 150 g 미만인 행(`MIN_BOWL_SERVING_G` — 메밀묵국 62 ml 같은 급식 소량 행). 150 은 국 및 탕류 중앙값 300 ml 의 절반으로 잡은 **정책값**이다. 반찬은 작은 게 정상이라 하한이 없다.
- **환산하지 않은 이유**: 원본의 `1인(회)분량 참고량` 칸이 19,495행 전부 비어 있다. 근거 없이 300·400 g 을 곱하면 값을 지어내는 것이 된다.
- 정말 100 g 이 1인분인 행(삼각김밥 등)도 함께 빠진다. 기준량과 구분할 길이 없고, 과소평가가 더 위험하다.
- **남은 한계**: DB 값은 그대로라 **기록·estimate 에서는 이 행들이 여전히 1인분 100 g 으로 나온다**(사용자가 g 을 직접 넣으면 맞게 환산된다). 추천에 이미 저장된 그날 캐시도 다음 날부터 바뀐다.

### 남는 LLM 접점

`/api/gpt-predict`(레거시 서술)만 남는다 — 앱 신규 흐름은 소비하지 않으며 정리 후보다. `gpt_oss_service`의 import 시점 `HF_TOKEN` 요구는 알려진 문제로 유지(별도 정리).

---

## 14. 가공식품 DB 보강 — estimate 조회 전용 (2026-07-11)

> 미매칭 200개(13장 실측)의 다수는 음식(요리) DB 범위 밖이었다 — 음료·주류·과자·조미료. 식약처 가공식품 DB(29.8만 행)에서 이 영역을 보강한다. 스크립트: `scripts/import_mfds_processed.py`.

### 집계 원칙

- **상품이 아니라 대표식품명 단위 일반 항목**(270종 → 선별 후 219종)으로 적재한다. 브랜드 상품명("○○사이다 245ml")은 인식 라벨과 이어질 수 없다. 영양값은 **상품별 100g/100ml 기준값의 중앙값**, 1회 제공량은 `1회 섭취참고량`의 중앙값(없으면 "100g당").
- "비스킷/쿠키/크래커" 같은 복합 대표식품명은 이름별 행으로 **분리**한다 (총 249행).
- `source='mfds_processed'`. 같은 이름의 기존 `mfds`(요리 실측)·`curated` 행은 **건드리지 않는다** — upsert 가드로 스킵 (실측 29건).
- **제외**: 대분류 식용유지류(원물 라벨이 기름으로 오폭 — 포도→포도씨유 800kcal)·특수영양식품·특수의료용도식품, "기타*" 대표식품명(잡동사니 집계), 코코아·코코아매스(분말 원료가 음료 라벨을 가로챔 — 실측 회귀로 확인).
- **추천에는 들어가지 않는다**: 추천 후보 풀은 음식 DB 대분류 화이트리스트(12·13장)라 가공식품 대분류는 자동 배제. 이 행들은 estimate 조회 전용이다.

### 조회 2b단계 추가 (nutrition_service)

식약처 라벨은 "카테고리_이름" 패턴이다("과ㆍ채주스_토마토 주스"). 접두어가 trgm 유사도를 깎아 짧은 라벨이 오폭하므로("토마토주스"→토마토케첩), **'_' 뒤 이름과의 정확(공백 무시) 일치**를 유사도 앞 단계로 넣었다. 조회는 4단계: 정확 → 공백 제거 → 접미부 정확 → pg_trgm.

**뒤 이름 보정 (2026-10-17)**: trgm 은 문자열 앞을 공백으로 채워 세므로 **앞쪽 재료가 이긴다** — 사진 인식이 "소고기쌀국수"를 정확히 냈는데 소고기 0.375 · 쌀국수 0.222(하한 0.3 미달)로 생고기(나트륨 51 mg)가 골라졌다(쌀국수 1,650 mg). 한국어 음식 이름은 뒤가 요리라, **유사도 결과가 라벨 끝 두 글자(요리 부분)를 담으면 그대로 쓰고**("참치김밥"→김밥_참치), 앞 재료만 맞혔거나 결과가 없으면 **라벨이 그 이름으로 끝나는 DB 행 중 가장 긴 것**(2글자 이상)을 쓴다. 운영 인식 라벨·LLM 행·흔한 복합 이름 110개 대조에서 5건만 바뀌었다(소고기쌀국수→쌀국수, 김치볶음밥: 김치볶음→볶음밥, 해물짬뽕·양지쌀국수→짬뽕·쌀국수, 버터치킨카레: LLM 추정→카레). 먼저 조건 없이 뒤 이름을 앞세웠을 때는 김밥_참치→김밥처럼 구체적인 행을 일반 행으로 덮어 15건이 바뀌었다 — 그래서 조건을 둔다. 회귀 `tests/test_food_lookup.py`.

### 원재료성식품 DB 보강 (같은 날 추가, `scripts/import_mfds_raw.py`)

농진청(국가표준식품성분표 1,858행)·해수부(수산물 1,846행) 원재료성 CSV로 원물 영역을 닫는다. `source='mfds_raw'`, 1,384행:

- 행이 분석 변형 단위("포도_거봉_생것")라 **일반명 중앙값 집계**. 키는 **중분류명·대표식품명 양쪽**에 잡는다 — 농진청은 품종이 중분류라(거봉·캠벨얼리) 한쪽만 쓰면 "포도" 키에 말린것(건포도 297kcal)만 남는 오염이 실측됐다. 꼬리 '류'("가리비류")와 괄호("파프리카(착색단고추)")는 뗀다 — 안 떼면 조미료 분말 520kcal이 "파프리카"를 차지한다.
- 상태 선택: **'생것' 우선**(없으면 전체 — 곶감처럼 말린 것이 본체인 키). **차류만 '추출/용액' 한정** — 말린 잎(~380kcal/100g)을 찻잔 kcal로 주면 안 된다. 유지류 제외(포도→포도씨유 오폭)는 가공식품과 동일.
- 이 CSV엔 식품중량이 없어 전부 "100g당". 우선순위는 요리(mfds)·감수(curated)·가공식품(mfds_processed) 다음 — upsert 가드로 기존 행 보존(김=조미김, 달걀=알가공 유지). `serving_size_g`(리비전 0019)는 원물·가공식품 임포트(`import_mfds_raw.py`·`import_mfds_processed.py`)에서 **"100g당" 기준량형은 `serving_size_g=100`으로 채운다**(2026-07-18) — 100g/100ml 기준값이라 사용자가 g을 입력하면 kcal × 입력g/100으로 정확히 환산된다. 가공식품 "1회 제공량 (약 Xg)"은 공용 헬퍼(`services/serving_size.py`)로 파싱한다. upsert `set_`에 `serving_size_g`를 넣되 `where source in (...)` 가드로 다른 경로(mfds 요리·curated 보정)가 채운 값은 덮지 않는다. 무게 없는 표기("반 모" 등)만 NULL로 남고 앱은 인분 모드로 폴백한다.

### 실측 (YOLO 721라벨 전수, 2026-07-11)

매칭 505(70.0%)→동의어 521(72.3%)→가공식품 546(75.7%)→원재료 **608(84.3%)**. 질 교정이 더 크다: 원물 라벨 93건이 요리·디저트 오매칭에서 원물 실측값으로 이동(사과: 와플 378→52, 파인애플: 피자 2,063→53, 수박: 수박화채 84→34). 알려진 오폭 잔재: 칠리크랩→칠리(건고추 363kcal) 등 소수는 라벨 별칭으로 개별 관리한다.

**curated 시드로 외국 요리·일반명 보강 (2026-07-12):** 남은 미매칭 113개(외국 요리 가츠동·똠양꿍·파에야, 일반명 생선구이·회 등 — 국내 식약처 DB 범위 밖)를 `scripts/seed_curated_foods.py`로 대표 65항목 채웠다(1인분 kcal 근사값, `source='curated'`, macros·food_group은 우선 NULL). **721 실측: 84.3%→674(93.5%)**, 미매칭 113→47. curated는 추천 후보 풀(`source='mfds'`)에 안 들어가므로 estimate 전용이다. 완벽 커버리지가 아니라 "동작하는 뼈대 + 대표 항목" 방침 — 테스트하며 `CURATED_FOODS`에 계속 추가한다. 남은 47개는 주로 원물·주류·소스류.

**1인분 값 보정 (2026-07-16):** 식약처 원본의 **식품중량(1인분 무게)이 일부 음식에서 비현실적으로 작아**(떡볶이 75g·제육볶음 136g·달걀말이 49g) 1인분 kcal이 크게 과소평가됐다. 원물(mfds_raw)은 "100g당"이라 사과 한 개(약 180g)를 100g로 계산했다. → 사용자 체감 "칼로리가 너무 작게 나온다". `scripts/correct_common_foods.py`로 자주 먹는 **31개 음식의 1인분 값만 현실화**(제육볶음 202→430·떡볶이 193→360·돈가스 148→560·볶음밥 193→600·사과 52→95·고구마 134→180 등). 계산 **모델(1인분 × serving_ratio 0.5~2)은 불변** — 앱은 그대로다. `seed_curated_foods.py`와 달리 **source 제한 없이 덮어쓰고**(대상이 이미 mfds/raw로 존재), 보정 후 `source='curated'`라 mfds 재적재(WHERE source in llm,mfds)에도 보정이 유지되지만 추천 후보 풀(`source='mfds'`)에선 빠진다(estimate 전용). 매크로·food_group은 옛 서빙 기준이라 비운다. 이미 정상인 음식(김치찌개 244·비빔밥 634·쌀밥 300·짜장면 683)은 미보정.

---

## 15. 주/월 추이 집계 API (2026-07-11 확정)

> 앱 추이 탭(주/월 섭취 그래프·목표 달성률)의 선행 작업. 기존 `GET /api/me/summary`는 하루 단위라 추이를 그리려면 날짜별 N회 호출이 필요했다. 신규 테이블 없음 — `meal_logs` 집계 전용이다.

| 메서드 | 경로 | 역할 | 선행 조건 |
|---|---|---|---|
| `GET` | `/api/me/trends?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD` | 기간 내 날짜별 섭취 kcal·끼니 수 집계 | `Authorization: Bearer` 필수 |

### 검증 규약

- `end_date >= start_date`. 위반 시 **400** + 한국어 `detail`.
- 범위는 **최대 92일**(양끝 포함 — 3개월 그래프 상한). 초과 시 **400**.
- 날짜 형식 오류는 FastAPI 기본 **422**.

### 응답 스키마 (확정)

```jsonc
{
  "start_date": "2026-07-05",
  "end_date": "2026-07-11",
  "target_kcal": 2017,          // 현재 열린 목표. 미설정 시 null. 0 이 아니다 — summary(4장)와 동일 규칙
  "days": [                     // 범위 내 모든 날짜를 오름차순으로 채운다. 기록 없는 날도 0 으로 존재한다 (그래프용)
    { "date": "2026-07-05", "consumed_kcal": 0, "meal_count": 0 },
    { "date": "2026-07-11", "consumed_kcal": 288, "meal_count": 1 }
  ]
}
```

### 집계 규칙

- `meal_logs` 기준, soft delete(`deleted_at IS NOT NULL`) 제외 — 4장 summary 와 동일.
- 날짜 경계는 summary 와 같은 **UTC 자정** 기준(`logged_at`을 UTC 날짜로 절단).
- **날짜별 GROUP BY 단일 쿼리**로 집계한다. 날짜 수만큼 쿼리를 반복하지 않는다.
- `target_kcal`은 조회 시점의 열린 목표 하나다. 과거 목표 이력별 달성률이 필요해지면 그때 별도 계약으로 확장한다.
- **체중은 이 API에 넣지 않는다.** 앱은 기존 `GET /api/weights`를 그대로 쓴다.

---

## 16. 기록 시 알러지·질병 경고 판정 API (2026-07-11 확정)

> **개정 (2026-07-25) — 당류 축과 단위.** 경고 축(`nutrient`)에 **`sugar`**가 추가됐다(당뇨, 리비전 0024). 다른 축과 두 가지가 다르다:
>
> 1. **등급(`tier`)이 없다.** 간식·음료 행의 "1인분"이 제품 한 통·한 판이라 경계를 대면 거의 전부 '높음'이 된다 (`CHRONIC_NUTRITION_SOURCES.md` §2-5의 실측). 발동은 **이름 축만** 쓴다 — 지침 대상이 총당류가 아니라 첨가당이라, 실측으로 발동하면 지침이 유익하다고 명시한 생과일·흰우유가 걸린다(§2-2).
> 2. **단위가 g다.** 그래서 응답에 **`nutrient_unit`**(`"mg" | "g" | null`)이 추가됐다. 필드명은 `nutrient_mg`로 두고 단위를 따로 내린다 — 계약을 깨지 않기 위해서다. 옛 앱은 이 필드를 무시하고 mg로 읽으므로 하위호환이며, 1인분으로 볼 수 없는 당류(50 g 초과)는 `nutrient_mg`가 **null**로 내려간다(수치 없이 경고만).
>
> **개정 (2026-07-25) — 판정하지 못한 음식.** 응답에 **`unmeasured: string[]`**가 추가됐다(하위호환, 옛 앱은 무시). 실측이 없고 지침 키워드에도 없으면 경고가 한 건도 나가지 않는데, 화면에서는 그것이 **"괜찮다"로 읽힌다** — 신장병 환자가 돈까스·보쌈·통닭(전부 curated 결측 행이다)을 기록하면 아무 말도 나가지 않았다. 근거가 없다는 사실 자체가 사용자가 알아야 할 근거다(`PRODUCT_STRATEGY.md` §0-1). 판정 대상은 **실측이 필요한 축**(나트륨·칼륨·인)뿐이고 당류는 이름 축만 쓰므로 여기 들어가지 않으며, 질환이 없는 사용자에게는 빈 배열이다. 경고가 나간 음식은 판정된 것이므로 제외한다.

> 같은 리비전에서 **당뇨에 `low_sodium` 태그**를 넣어 나트륨 축을 켰다(KDA2025 권고 9, 2,300 mg). 그전까지 당뇨 사용자는 나트륨 경고를 전혀 받지 못했다. ⚠️ 질병에 영양소 축이 붙으면 판정이 `exclude_keywords` 경로를 더 이상 타지 않으므로, 그 키워드를 축이 **흡수**해야 한다 — 빠뜨리면 기존 경고가 조용히 사라진다(`tests/test_record_warnings_ckd.py`가 회귀를 건다).

> 기획 근거: `k-calAI-RN/docs/HEALTHCARE_EXPANSION.md` 12장 — "사진 분석 결과에 제외 재료가 보이면 기록할 때 경고합니다". 앱이 사진 분석(`/api/predict`) 결과를 끼니로 기록하기 전에 호출해, 사용자의 질병·알러지에 걸리는 라벨이 있으면 경고를 그린다.

### 노출 원칙 — 판정 결과만 내려준다

`condition_types.exclude_keywords` · `allergen_types.exclude_keywords`는 추천 엔진 내부용이며 **메타 API로 노출하지 않는다**(10장). 이 API도 키워드 사전을 내려주지 않고 **서버가 판정한 결과만** 반환한다.

단, 응답의 `matched_keyword`로 **걸린 키워드 원문 1개**는 노출한다 — "왜 걸렸는지"를 앱이 설명하는 데 필요한 최소 노출이며, 전체 키워드 사전은 여전히 비노출이다. (2026-07-11 확정)

### 테이블 변경 — `condition_types.exclude_keywords` (리비전 0010)

10장의 `condition_types`에는 `dietary_tags`(정렬용 상대 우선순위)만 있어 문자열 키워드 판정이 불가능했다. 0010에서 `exclude_keywords` JSONB(문자열 배열, NOT NULL)를 추가하고 시드를 넣는다:

| condition_types.code | exclude_keywords |
|---|---|
| `diabetes` | `["설탕", "시럽", "꿀", "사탕", "초콜릿", "케이크"]` |
| `pregnancy` | `["소주", "맥주", "와인", "막걸리", "육회", "생선회"]` |
| `ckd` | `["젓갈", "장아찌", "라면"]` |
| `cancer` | `["육회", "생선회"]` |
| `hypertension` | `["젓갈", "장아찌", "라면"]` |

시드는 초기값이며 전문가 감수 전까지의 잠정 사전이다. **추천 엔진은 이 컬럼을 읽지 않는다** — 추천의 질병 반영은 기존대로 `dietary_tags` 정렬(13장), 알러지 키워드 제외만 후보 필터에 쓴다. 추천 동작 불변.

### API

| 메서드 | 경로 | 역할 |
|---|---|---|
| `POST` | `/api/nutrition/warnings` | 기록 직전 경고 판정. **Bearer + `sensitive_health` 동의 필수(403)** — 질병·알러지를 조회에 사용하므로 7장 규약을 따른다 |

요청:

```jsonc
{ "food_labels": ["계란찜", "달걀찜"] }   // 1~10개, 중복 허용 — 서버가 dedupe
```

- 빈 배열 / 10개 초과 / 문자열 아님 → **422** (스키마 검증). 라벨은 각 1~100자.

응답 (200 — 해당 없으면 빈 배열):

```jsonc
{
  "warnings": [
    {
      "source": "condition",        // "condition" | "allergy"
      "code": "diabetes",           // condition_types.code 또는 allergen_types.code
      "label": "당뇨",               // 한국어 표시명 (label_ko)
      "matched_keyword": "설탕",     // 어떤 키워드에 걸렸는지 (최소 노출 — 위 원칙)
      "matched_label": "설탕물",     // 입력 중 어떤 라벨이 걸렸는지
      "nutrient": null              // 영양 축 경고면 "sodium"|"potassium"|"phosphorus", 아니면 null
    }
  ]
}
```

> **개정 (2026-07-21, `docs/CKD_NUTRITION.md` 3-5):** 항목에 `nutrient_mg: float|None`·`tier: "low"|"mid"|"high"|None`이 **추가**됐다(하위호환). 그 축의 1인분 실측값과 상대 등급이며, 앱이 "칼륨이 높은 편이에요 (1인분 681mg · 높음)"처럼 근거를 함께 보인다.
>
> 판정 축도 늘었다 — **이름 키워드에 걸리거나 실측 등급이 `high`면** 경고한다. 이름 목록은 원물 중심이라 요리명(안동찜닭 칼륨 3,120mg)이 통째로 새고 있었다. 실측만으로 발동한 경고는 `matched_keyword`가 **빈 문자열**이다. 실측 조회는 유사도 매칭을 쓰지 않는다(틀린 경고 방지).

> **2026-07-20 강화 (신장병·고혈압, `docs/CKD_NUTRITION.md` 3-3):** 영양 제한 태그(low_sodium/low_potassium/low_phosphorus)가 있는 질병은 exclude_keywords 대신 대한신장학회 지침 분류(`services/ckd_food_rules.py`)로 판정하고, `nutrient`(어느 영양소가 높은지)를 담아 "칼륨이 높은 편"으로 안내한다. 그 외 질병·알러지는 아래 규칙 그대로(nutrient=null). `nutrient`는 **추가·nullable → 하위호환**(앱·구버전 서버 모두 안전). dedupe 단위에 `nutrient`가 추가돼, 한 음식이 칼륨·인 두 축에 걸리면 각각 보고한다.

### 판정 규칙 (영양 축이 없는 질병·알러지 — 기존)

- 사용자의 `user_conditions` · `user_allergies`에 연결된 참조 행의 `exclude_keywords`를 모아, 각 `food_label` 문자열에 키워드가 **부분 문자열로 포함**되는지 검사한다 — 추천 후처리 필터(11장)와 **같은 매칭 함수**를 쓴다 (`services/meta_service.py:match_exclude_keyword`, 추천·경고 공용).
- 행 순서는 condition 먼저, 각 소스 안에서는 `sort_order` 오름차순. 라벨은 입력 순서(중복 제거 후).
- 한 (참조 행, 라벨) 쌍에서는 **첫 매칭 키워드 1개**만 보고한다 (추천 필터와 동일).
- dedupe 단위: `(source, code, matched_label)` — 입력에 같은 라벨이 중복돼도 경고는 1건이다.
- `is_active=false`인 참조 행도 사용자에게 이미 연결돼 있으면 판정에 포함한다 (사용자 데이터가 남아 있는 한 경고가 우선).

---

## 17. 그룹 라이프사이클 API (2026-07-11 확정)

> 9장의 생성·참여만 있고 나올 방법이 없던 구멍을 닫는다. 스키마 변경 없음 — 마이그레이션 없이 기존 5테이블로 구현.

9장의 규약(Bearer 필수, `{"detail": "<한국어>"}`, `ValueError`→400 / `PermissionError`→403 / `LookupError`→404)을 그대로 따르되, **파괴적 라우트는 비멤버에게 그룹 존재 자체를 숨긴다(404)** — 남의 펫 404 은닉과 같은 규칙이다. (9장 `GET /api/groups/{id}`의 비멤버 403은 초대 코드 기반 참여 흐름을 위한 조회 실패이며 그대로 유지한다.)

| 메서드 | 경로 | 역할 | 권한·오류 |
|---|---|---|---|
| `DELETE` | `/api/groups/{id}/members/me` | 멤버 탈퇴 → `{message}`. 탈퇴자 소유 펫의 `group_pets` 연결도 함께 해제한다 (펫 공유의 전제인 소유자 멤버십이 사라지므로) | 멤버만. **소유자는 400** ("그룹 삭제로 진행" 안내). 비멤버·없는 그룹 404 |
| `DELETE` | `/api/groups/{id}` | 그룹 삭제 → `{message}`. `group_members`·`group_pets` 연결을 함께 지우고 그룹 행을 **물리 삭제**한다 (`groups`에 `deleted_at` 없음). **펫·급여 기록은 삭제하지 않는다** — 소유자·펫에 귀속 | **소유자만.** 비소유 멤버 403, 비멤버 404 (존재 은닉) |
| `DELETE` | `/api/groups/{id}/members/{user_id}` | 멤버 제거 → `{message}`. 제거 대상 소유 펫의 `group_pets` 연결도 함께 해제 (탈퇴와 동일). **초대 코드를 새로 만든다**(2026-12-13) | **소유자만** (비소유 멤버 403, 비멤버 404). 소유자 자신 제거 400, 대상이 멤버가 아니면 404 |
| `DELETE` | `/api/groups/{id}/pets/{pet_id}` | 펫 참여 해제 → `{message}` | **펫 소유자 또는 그룹 소유자.** 그 외 멤버 403, 비멤버 404, 미참여·soft delete된 펫 404 |

### 데이터 관계 결정 (근거)

- **급여 기록(`pet_feeding_logs`)은 어떤 라우트에서도 삭제하지 않는다.** `pet_id` FK로 펫에 귀속되며, 9장에서 펫 soft delete 시에도 기록을 지우지 않고 조회만 차단하는 것과 같은 규칙이다. 그룹은 기록의 소유자가 아니라 공유 통로일 뿐이다.
- **그룹 삭제는 물리 삭제다.** `groups`·`group_members`·`group_pets`에는 `deleted_at`이 없고(리비전 0004), 연결 테이블만 지우면 다른 엔티티(사용자·펫·기록)는 무손실이므로 soft delete를 새로 도입하지 않았다. `invite_code`(unique)도 함께 반환된다.
- **탈퇴·제거 시 해당 사용자 소유 펫의 그룹 참여를 자동 해제한다.** 9장의 펫 참여 조건이 "그룹 멤버이면서 펫 소유자"이므로, 소유자가 멤버가 아니게 되면 참여의 전제가 깨진다. 남은 멤버가 그 펫의 급여 기록에 계속 접근하는 것(`_get_accessible_pet`의 그룹 공유 경로)을 막는 개인정보 최소노출 결정이기도 하다.
- **멤버를 내보내면 초대 코드를 바꾼다** (2026-12-13 보안 점검). 내보낸 사람은 옛 코드를 알고 있어 바로 다시 들어올 수 있었다 — 그룹은 식단·펫 급여 기록을 보는 통로다. 남은 멤버는 상세(`GET /api/groups/{id}`)에서 새 코드를 본다(앱은 제거 뒤 상세를 다시 불러 그린다). 스스로 나간 멤버(`members/me`)는 바꾸지 않는다 — 다시 초대받는 것이 정상 흐름이다. 회귀 `tests/test_group_service.py`.
- 라우트 등록 순서: `/members/me`를 `/members/{user_id}`보다 먼저 등록한다 — `me`가 int 경로 매개변수에 걸려 422가 나는 것을 막는다 (`api/group_api.py`).

### 실측 (2026-07-11, 로컬)

소유자 탈퇴 400 · 비멤버 탈퇴/삭제/해제 404 · 무관 멤버 펫 해제 403 · 펫 소유자/그룹 소유자 해제 200 · 비소유 멤버 삭제/제거 403 · 소유자 자신 제거 400 · 삭제 후 상세 404, 그룹 삭제 후 `pets`·`pet_feeding_logs` 행 보존 확인.

---

## 18. 회원 탈퇴(계정 파기) · 펫 권장 칼로리 (2026-07-11 확정)

> 스키마 변경 없음 — 마이그레이션 없이 기존 테이블·컬럼으로 구현 (리비전 0010 유지). 구현: `services/account_service.py` · `api/account_api.py` · `services/pet_service.py`(RER/MER).

### `DELETE /api/me` — 회원 탈퇴

개인정보보호법 제21조(개인정보의 파기)에 따라, 탈퇴(= 처리 목적 달성·동의 철회)한 사용자의 개인정보는 지체 없이 파기해야 한다. 따라서 탈퇴는 **soft delete가 아니라 물리 삭제**다 — 7장 "민감정보는 soft delete가 아니다"와 같은 원칙을 계정 전체로 확장한 것이다. `meal_logs.deleted_at`이 찍힌 soft delete 행도 파기 대상이다.

- **Bearer 필수.** 성공 시 200 `{"message": "회원 탈퇴가 완료되었습니다. 모든 개인 데이터가 파기되었습니다."}`.
- 세션 행을 파기하므로 해당 유저의 **모든 토큰이 즉시 무효(401)** 가 된다.
- **트랜잭션 하나** — `commit`은 마지막 한 번이고, 중간 실패 시 전체 롤백된다 (api 레이어는 실패를 ERROR 로그에만 남기고 500 한국어 메시지를 준다).
- 동의 이력(`user_consents`)도 함께 파기한다. 동의 증빙 보존(분쟁 대비)이 필요하다는 판단이 서면 별도 분리 보관을 도입한다 — **잠정 결정**.

#### 삭제 연쇄 (FK 실측 기반 — 전 FK가 `ON DELETE NO ACTION`이라 자식 → 부모 순서가 강제된다)

| 순서 | 테이블 | 조건 | 처리 |
|---|---|---|---|
| 1 | `auth_sessions` | `user_id` | 물리 삭제 (토큰 전체 무효) |
| 2 | `kakao_link_codes` | `kakao_id` (FK 없음 — 회원번호로 귀속) | 물리 삭제 |
| 2-2 | `user_subscriptions` · `vision_usage_daily` | `user_id` | 물리 삭제 (`plans` 참조 테이블은 불변) |
| 2-3 | `billing_keys` | `user_id` | **물리 삭제** — 카드를 다시 긁을 수 있는 자격증명이라 보존할 이유가 없다 (암호문이어도 마찬가지) |
| 2-4 | `payments` | `user_id` | **익명화 (`user_id = NULL`), 행은 보존** — 아래 참고 |
| 3 | `user_consents` | `user_id` | 물리 삭제 (잠정 — 위 참고) |
| 4 | `user_health_profiles` · `user_conditions` · `user_allergies` | `user_id` | 물리 삭제 (7장 파기 규칙과 동일) |
| 5 | `meal_items` | `meal_log_id ∈ 내 meal_logs` | 물리 삭제 (soft delete된 끼니의 항목 포함) |
| 6 | `meal_logs` · `weight_logs` · `user_goals` · `user_profiles` · `diet_recommendations` | `user_id` | 물리 삭제 |
| 7 | `pet_feeding_logs` | `pet_id ∈ 내 pets` | 물리 삭제 — 기록은 작성자가 아니라 **펫에 귀속**이다. 타인이 내 펫에 남긴 기록도 함께 파기된다 |
| 8 | `group_pets` | `pet_id ∈ 내 pets` (남의 그룹 참여분 포함) | 물리 삭제 |
| 9 | `group_pets` · `group_members` | `group_id ∈ 내 소유 groups` (타인 펫 연결·타인 멤버십) | 물리 삭제 — **소유 그룹은 그룹째 삭제** (17장 그룹 삭제와 동일 연쇄) |
| 10 | `group_members` | `user_id` (남의 그룹 멤버십) | 물리 삭제 — **그룹 자체는 보존** |
| 11 | `groups` | `owner_id` | 물리 삭제 |
| 12 | `pets` | `owner_id` (soft delete된 펫 포함) | 물리 삭제 |
| 13 | `users` | `id` | 물리 삭제 — `apple_sub`·`apple_refresh_token`(리비전 0029)도 이 행과 함께 파기된다 |

#### 외부 로그인 연결 해제 — 파기 커밋 **뒤**에 (2026-10-05 Apple 추가)

카카오 회원은 `unlink`(어드민 키), Apple 회원은 삭제 전에 꺼내 둔 refresh token 으로 `revoke` 를 부른다
(21장). 둘 다 **우리 쪽 파기를 커밋한 뒤** 부르고, 실패해도 예외를 올리지 않는다 — 외부 장애가
개인정보 파기(법정 의무)를 막으면 안 된다. Apple 은 토큰을 이미 파기했으므로 실패하면 재시도할 수 없다.

#### 타인 데이터에 남는 참조 — 실측 근거

- `pet_feeding_logs`에는 **작성자 FK가 없다** (컬럼: `pet_id`·`fed_at`·`food_label`·`amount_g`·`kcal`, `models/pet_model.py` 실측). 따라서 **내가 타인 펫에 남긴 급여 기록은 참조가 없어 그대로 보존**된다 — 삭제도 null화도 불필요하다. 기록은 펫의 데이터다 (17장 "그룹은 공유 통로일 뿐"과 같은 원칙).
- `users`를 참조하는 FK **17개** 전부와 `pets`·`groups`·`meal_logs`의 자식 FK가 위 표에서 전부 소거된다. DB `information_schema` 전수 조회로 대조했다. **`tests/test_account_service.py`가 이 대조를 자동화한다** — FK가 늘었는데 연쇄에 없으면 테스트가 그 테이블 이름을 지목하고 실패한다.

#### 🔴 결제 원장은 파기하지 않고 익명화한다 (2026-07-16)

**두 법이 반대 방향을 가리킨다.** 개인정보보호법 제21조는 탈퇴 시 파기하라 하고, 전자상거래법 제6조는 대금결제 기록을 5년 보존하라 한다. 둘을 동시에 지키는 방법은 **원장 행은 남기고 개인 식별자만 끊는 것**이다 — `payments.user_id = NULL`로 만들면 주문번호·금액·일시·결제수단은 감사 근거로 남으면서 그 행은 더 이상 특정 개인과 연결되지 않는다. `order_id`는 `ord_{uuid4}`라 회원 정보를 담지 않고(`_new_order_id`), `fail_reason`은 우리가 만든 한국어 문구다(23장). 조회는 `user_id` 일치로만 하므로(`payment_service`) 익명화된 행은 누구에게도 노출되지 않는다.

`billing_keys`는 **반대로 반드시 파기**한다. 거래 기록이 아니라 카드 재청구 자격증명이라 보존할 이유가 없다.

리비전 **0018**이 `payments.user_id`를 nullable로 바꿨다. FK는 그대로 `NO ACTION`으로 둔다 — `ON DELETE SET NULL`로 DB에 맡기면 "익명화한다"는 의도가 코드에서 사라지고, 실수로 `users`를 지웠을 때 원장이 조용히 끊기는 것을 막지 못한다.

> **이것이 고쳐지기 전까지 결제 이력이 있는 회원은 탈퇴가 500으로 실패했다** — `/api/billing/confirm`을 한 번이라도 부른 회원 전부이며, **청구가 실패한 사람도 포함**된다(`_create_ready_payment`가 청구 전에 `ready` 행을 커밋한다). 원인은 이 표의 낡음이다: 삭제 연쇄는 2026-07-11 작성인데 `payments`·`billing_keys`는 **0017(2026-07-16)**에 추가됐고 목록이 갱신되지 않았다. 위 FK 대조 테스트가 같은 사고를 막는다.

#### 실측 (2026-07-11, 로컬 — 일회용 계정 2개)

가입→동의 3종→프로필·목표·건강정보·질병·알러지→끼니 2건(1건 soft delete)→체중→추천 캐시→펫 4마리→소유 그룹(펫 참여·급여 기록 포함)→타인 그룹 멤버 참여 상태에서 `DELETE /api/me` → 200, 같은 토큰 401, 위 표의 관련 테이블 **전부 0행** 실측. 타인 그룹은 보존되고 내 멤버십만 제거, 내 소유 그룹은 그룹째 삭제(참여했던 타인 펫·기록은 보존), 내가 타인 펫에 남긴 급여 기록 보존 확인.

### 펫 권장 일일 칼로리 (RER/MER) — `recommended_kcal`

6장에서 "다음 단계"로 미뤄둔 항목. **스키마 변경 없이** 기존 `pets.weight_kg`·`species`로 응답 시마다 계산한다 (저장하지 않는다 — 체중 수정에 항상 따라간다).

```
RER = 70 × 체중(kg)^0.75
recommended_kcal = round(RER × MER 계수)
```

| species | MER 계수 | 근거 |
|---|---|---|
| `dog` | **1.6** | 성체·중성화 가정의 보수적 기본값 |
| `cat` | **1.2** | 〃 |
| `other` | 산출 안 함 (`null`) | 종 계수 근거 없음 |

- **계수는 잠정값이다.** 실제 MER 계수는 중성화·연령·비만도·활동량에 따라 1.2~1.8로 갈리지만(6장), MVP는 `is_neutered`·`birth_year`를 계수에 반영하지 않고 성체·중성화 가정의 보수값 하나로 고정한다. 수의학 감수 시 세분화한다.
- `weight_kg`가 `null`이면 `recommended_kcal`도 `null`.
- 노출 위치: `PetResponse` (`POST /api/pets` · `GET /api/pets` · `PUT /api/pets/{id}`). 그룹 상세의 `pets` 요약에는 넣지 않는다.
- **급여 기록의 `kcal` 수동 입력 계약은 그대로다** — `recommended_kcal`은 목표치일 뿐 `pet_feeding_logs.kcal`을 자동 계산하지 않는다.

실측: dog 4.2kg → 329 (70×4.2^0.75×1.6=328.6), cat 3.5kg → 215, PUT으로 6.0kg 변경 → 429 재계산, other 5.0kg → null, 체중 없는 dog → null.

---

## 19. 미등록 음식 LLM 추정·적재 (2026-07-13 확정)

> 13장은 "LLM 전면 배제"로 커버리지를 **404로 닫았다**. 그 결과 데이터셋 밖 음식(721 실측 기준 47개 + 실사용 롱테일)은 영구히 수동 입력이었다. 이 장은 13장의 **결정성 원칙은 유지한 채** 커버리지만 연다.

### 원칙 — LLM은 쓰기 경로에만, 읽기는 항상 DB

13장이 LLM을 배제한 이유는 "같은 입력 → 항상 같은 출력"이었다. 그 요구는 LLM을 **조회에서 빼는 것**으로 충족되지, LLM을 아예 안 쓰는 것으로만 충족되는 게 아니다.

```
estimate(라벨)
  1패스  데이터셋 4단계 조회 (mfds·curated·mfds_processed·mfds_raw)   ← 13·14장 그대로
  2패스  llm 캐시 조회 — 정확·정규화(공백 무시) 일치만
  3      둘 다 실패 → Gemini 1회 추정 → 게이트 → insert(source='llm') → 그 값을 응답
```

**미등록 라벨은 생애 딱 한 번 LLM을 탄다.** 적재된 값은 **동결**되고, 이후 같은 라벨은 그 행을 읽는다 — 사용자에게 LLM의 값 흔들림이 보이지 않는다. `meal_items`에 기록된 과거 kcal과도 어긋나지 않는다.

### 2패스에 유사도(trgm)를 쓰지 않는 이유

llm 행은 근사값이다. 여기에 trgm 유사도 매칭을 허용하면 **한 번 잘못 추정된 값이 이름이 비슷한 다른 음식들로 번진다**(추정 오차 위에 추정 매칭이 얹히는 구조). llm 행은 자기 이름 정확 일치(공백 무시 포함)일 때만 반환한다. 유사도는 실측 데이터셋(1패스)에만 허용한다.

### 적재 게이트 — 통과 못 하면 버리고 404

추정값을 무검증으로 넣으면 DB가 **영구히** 오염된다(동결되므로 자정되지 않는다). `services/gemini_nutrition_service.py`:

| 게이트 | 기준 | 탈락 시 |
|--------|------|---------|
| 음식 여부 | `is_food=false`면 폐기 | 404 (적재 안 함) |
| kcal 범위 | 1인분 1~2,000kcal | 404 (적재 안 함) |
| 매크로 정합성 | `탄4+단4+지9`가 kcal과 ±30% 이내 | **macros만 NULL로 버리고 kcal은 적재** |
| temperature | `0.0` — 그 1회의 흔들림을 줄인다 | — |

매크로 검증은 50kcal 미만에서 건너뛴다(반올림 오차가 비율을 지배한다). 게이트 탈락은 "오매칭보다 404가 정직하다"는 13장 원칙을 그대로 따른다.

### 동시성 — ON CONFLICT DO NOTHING

같은 라벨이 동시에 요청되면 둘 다 Gemini를 타지만 **행은 하나만 남고**, 진 쪽은 이긴 쪽의 행을 읽는다(값이 갈라지지 않는다). 이미 실측(mfds 등) 행이 있는 라벨도 충돌로 스킵되므로 **실측값을 절대 덮지 않는다**.

### 신뢰도 사다리 · 승격 경로

```
mfds(실측) > curated(감수) > mfds_processed > mfds_raw > llm(추정)
```

`llm`은 최하위다. import 스크립트에 "llm 행은 mfds가 덮어쓴다, curated는 보존" 가드가 이미 있어, 나중에 식약처가 그 음식을 커버하면 추정값은 **자동으로 실측값에 자리를 내준다**. 검증된 llm 행은 사람이 감수해 `scripts/seed_curated_foods.py`의 `CURATED_FOODS`로 승격시킨다(그러면 `source='curated'`가 되어 코드에 커밋되고 추천 후보 진입도 검토 가능).

`llm` 행은 `food_group`이 NULL이라 **추천 후보 풀(`source='mfds'`)에 들어가지 않는다** — estimate 전용이다.

### API 계약 변경

`POST /api/nutrition/estimate` — 스키마 불변, 상태코드 1개 추가:

| 코드 | 언제 | 앱 처리 |
|------|------|---------|
| 200 | 데이터셋·캐시 히트 또는 **신규 추정 성공** | `source='llm'`이면 **"추정값" 배지** + 수정 쉽게 |
| 404 | 추정도 실패(음식 아님·게이트 탈락) | 기존 kcal 수동 입력 |
| **503** (신규) | Gemini 장애·타임아웃·키 없음 | 재시도 또는 수동 입력 |

`cached`의 의미가 부활한다: 기존 행을 읽었으면 `true`, 이번 요청에서 새로 추정·적재했으면 `false`.

503을 404로 뭉개지 않는 이유 — "이 음식은 DB에 없다"와 "지금 서버가 추정을 못 한다"는 다른 사건이다. 후자를 404로 감추면 **장애가 미매칭 통계에 묻힌다**.

### 스키마 변경 없음

`food_nutrition`의 기존 컬럼(`source='llm'`)으로 충분하다. 마이그레이션 없다. `food_label`의 UNIQUE 제약이 "한 라벨 = 한 값"을 DB 레벨에서 보장한다.

> **개정 (serving_size_g, 2026-07-18 · 리비전 0019):** 위 "스키마 불변·마이그레이션 없다"는 19장 원래 기능에 한한다. 이후 `estimate` 응답에 **`serving_size_g: float | None`**을 추가했다(1인분이 몇 g인가 — 12장 스키마 절). 앱이 사용자가 먹은 g을 자유 입력하면 kcal을 재계산하는 환산 계수이며 **앱 계약 변경이라 `k-calAI-RN`과 같은 작업 단위로 배포**한다. llm 신규 적재는 Gemini가 준 `serving_desc`("1인분(약 350g)")를 공용 헬퍼(`services/serving_size.py`)로 파싱해 채운다 — **프롬프트·응답 스키마는 건드리지 않는다**(기존 serving_desc 파싱으로 충분). 파싱 실패 시 NULL. 나머지 컬럼·게이트·동결 규칙은 불변.

### 실측 (2026-07-13, 로컬)

김치찌개 → mfds 244kcal (LLM 호출 0회) / 뿔레아사도(미등록) → LLM 1회, 400kcal·`1인분(약 300g)`·탄5.5·단45.0·지22.0 적재(매크로 합 400kcal로 정합) / 재요청·공백 변형("뿔레 아사도") → 캐시 히트, 같은 행·같은 값, **LLM 0회** / "플라스틱 의자" → 404, **DB 미적재**.

### 인식 음식 전량 적재 (프리워밍, 2026-07-13 추가 · 2026-07-16 다중 음식으로 개정)

`/api/predict`는 사진에 있는 **서로 다른 음식**(밥·국·반찬 등)을 각각 돌려준다(최대 10, 22장). 사용자는 그중 일부를 끼니로 기록한다. 인식된 라벨은 전부 **버리기 아까운 결과**이므로, predict가 응답을 보낸 **뒤** 백그라운드(`BackgroundTasks`)로 전 라벨을 조회·적재한다 — `services/nutrition_service.prewarm_labels()`.

- 이미 데이터셋·llm 캐시에 있으면 **LLM을 타지 않는다**. 대부분의 라벨이 여기서 끝나므로 호출량은 크게 늘지 않는다.
- 실패(음식 아님·게이트 탈락·Gemini 장애)는 **삼킨다**. 백그라운드가 사용자 응답을 깨뜨리면 안 되고, 실패한 라벨은 다음에 다시 시도되면 그만이다.
- 요청 세션은 응답과 함께 닫히므로 **자체 세션**(`SessionLocal`)을 연다.
- 부수 효과: 사용자가 **어느 음식을 기록하든 estimate가 캐시 히트**한다(첫 선택도 즉시 응답).

> **실측 (2026-07-13):** 사모사 사진 → 후보 `사모사`·`튀김만두`. 응답 8.5초(백그라운드는 응답을 막지 않음). 적재 결과 — `사모사`는 미등록이라 **llm 301kcal 신규 적재**, `튀김만두`는 이미 mfds에 있어 **LLM 미호출 스킵**.

> **개정 (2026-07-21, `docs/CKD_NUTRITION.md` 3-5):** 응답에 `sodium_mg`·`potassium_mg`·`phosphorus_mg`(nullable, DB 실측 그대로)가 **추가**됐다. 신장병 사용자가 **먹은 음식**의 수치를 확인하는 근거다. 등급(tier)은 **싣지 않는다** — 등급 판정은 질병 태그를 읽어야 해서 이 라우트의 동의 요건(Bearer만)이 `sensitive_health` 필수로 바뀌고, 미동의 사용자의 칼로리 조회까지 403이 되기 때문이다. 등급은 경고 API(16장)가 담당한다.

### 회원별 하루 추정 상한 (2026-12-13 보안 점검 · 리비전 0034)

`/api/nutrition/estimate` 는 미등록 라벨마다 Gemini 를 불렀고 사용량을 세지 않았다 — 아무 이름이나 보내면 무제한으로 부를 수 있어 비용이 나가고, 키 한도가 차면 사진 인식까지 멈춘다.

- 회원별 **하루 20건**(`subscription_service.DAILY_ESTIMATE_LIMIT`, 요금제 무관, KST 자정 리셋). 데이터셋·llm 캐시에 있는 라벨은 세지 않는다 — **Gemini 를 부르기 직전에만** 센다. 사진 인식 라벨은 prewarm 이 미리 적재해 여기까지 오지 않으므로, 세는 것은 손으로 적은 새 이름뿐이다.
- 카운터는 비전 쿼터와 같은 행 `vision_usage_daily.estimate_count`(20장)이고 같은 한 문장 UPSERT(`WHERE estimate_count < limit`)다.
- **센 것을 Gemini 호출 전에 커밋한다** — 추정이 404(음식 아님·게이트 탈락)·503 으로 끝나도 남는다. 환불하지 않는다: 음식 아닌 이름을 쏟아붓는 것도 막아야 해서다.
- 넘으면 **기존 404**(`FoodNotFoundError`, 같은 문구)다 — 앱은 이미 404 를 kcal 수동 입력으로 잇는다. 응답 계약 변경 없음.
- prewarm(`user_id` 없음)은 세지 않는다 — 사진 인식 쿼터가 이미 묶는다(사진당 최대 10라벨).
- 회귀 `tests/test_nutrition_estimate_quota.py` (21번째 요청은 Gemini 를 부르지 않고 404).

### 남은 과제

- 앱(`k-calAI-RN`)의 `source='llm'` 배지·503 처리 — API 계약 변경이므로 같은 작업 단위에서 반영한다.
- 사용자가 llm 행의 kcal을 수동 교정한 빈도는 그 추정이 나빴다는 가장 강한 신호다. 교정 로그를 재감수 큐로 쓰는 것은 후속 과제.

---

## 25. 운동 기록 (2026-07-21 확정 — 리비전 0020)

> 근거·설계는 **`docs/ACTIVITY_GUIDANCE.md` 3-2**가 정본이다. 여기에는 계약만 적는다.

**원칙: 앱과 웹은 같은 레벨의 서비스다.** 기록·조회·집계 API 는 전부 플랫폼 중립이고, 기기 연동(3단계)은
`source` 가 하나 느는 **입력 경로**일 뿐이다. 웹 사용자는 수동 입력으로 같은 기능을 계속 쓴다.

### `exercise_logs` (신규 테이블)

식단(`meal_logs`)과 같은 규약 — 하루 여러 건, 하루 경계는 **UTC 자정**, **soft delete**, 남의 것은 **404 존재 은닉**.

| 컬럼 | 타입 | 비고 |
|---|---|---|
| `user_id` | FK users.id, index | ⚠️ **`account_service.delete_account` 삭제 연쇄와 `tests/test_account_service.py`의 `handled` 집합에 이미 추가함** |
| `performed_at` | timestamptz, index | 끼니 `logged_at`과 같은 규약(과거 날짜는 UTC 정오 앵커) |
| `exercise_type` | varchar(30) | `fitness_rules.EXERCISE_TYPES`의 키. 참조 테이블이 아니다 — MET 값이 코드에 있어야 해서 목록도 같은 곳에 둔다 |
| `duration_minutes` | int | 1~1440 |
| `intensity` | varchar(10) | `light`·`moderate`·`vigorous` — 보건복지부 지침의 강도 축과 일치 |
| `kcal` | int NULL | MET×체중×시간 산출값 또는 사용자 입력. **체중을 모르면 NULL**(지어내지 않는다) |
| `source` | varchar(20) default `'manual'` | `manual`·`healthkit`·`health_connect`. 3단계에서 스키마를 안 바꾸려고 미리 뒀다 |
| `memo` · `deleted_at` · `created_at` · `updated_at` | | |

복합 인덱스 `(user_id, performed_at)` — 날짜별 조회와 기간 집계가 주 질의다.

### API (전부 Bearer)

| 메서드 | 경로 | 비고 |
|---|---|---|
| `GET` | `/api/exercise-types` | 선택지(코드·라벨·기본 강도). 앱이 목록을 하드코딩하지 않게 서버가 준다 |
| `POST` | `/api/exercises` | **201**. `intensity` 생략 시 종류별 기본값, `kcal` 생략 시 서버 산출. 없는 종류는 400 |
| `GET` | `/api/exercises?date=` | 그날 목록(오름차순). 생략 시 오늘(UTC) |
| `PUT` | `/api/exercises/{id}` | **전체 교체**. `performed_at` 생략 시 기존 시각 유지(끼니 PUT과 같은 예외) |
| `DELETE` | `/api/exercises/{id}` | **204**, soft delete |
| `GET` | `/api/me/exercise-summary?start_date&end_date` | 기간 집계 + 권장 대비 |

### 개인 주간 목표 `exercise_goals` (리비전 0021)

| 메서드 | 경로 | 역할 |
|---|---|---|
| `GET` | `/api/me/exercise-goal` | `{weekly_minutes, weekly_strength_days, is_default}` |
| `PUT` | `/api/me/exercise-goal` | 목표 변경 — 이전 행을 닫고 새 행을 연다(`user_goals`와 같은 이력 구조) |

- **행이 없으면 지침 권장량(150분·2일)이 기본값**이고 `is_default: true`다. 목표 미설정이 기능 부재가 되면 안 된다.
- ⚠️ `users` 참조 — `delete_account` 삭제 연쇄와 `test_account_service`의 `handled`에 추가돼 있다.
- 요약 응답 += `target_minutes`·`target_strength_days`·`goal_is_default`·`streak_weeks`. **달성 판정은 목표 기준**이고
  `recommended_min_minutes`(지침 하한)도 함께 준다.
- `streak_weeks`: 목표를 연속 달성한 주 수(**월요일 시작**, 최대 26주 조회). **진행 중인 주는 달성했을 때만 센다** —
  아직 기회가 남은 주를 실패로 세면 월요일마다 0이 된다.

**요약 응답의 핵심**: `equivalent_moderate_minutes = moderate + vigorous × 2` (**고강도 1분 = 중강도 2분**, KPAG).
이 값을 권장 하한(150분)과 대조해 `remaining_minutes`·`achieved`를 준다. 저강도는 **권장량 집계에 넣지 않는다**
(지침 기준). 근력운동은 분이 아니라 **날짜 수**로 센다(`strength_days` — 같은 날 두 번 해도 1일).

---

## 26. 그룹 운동 챌린지 (2026-07-21 확정 — 리비전 0022)

> 근거·설계는 `docs/ACTIVITY_GUIDANCE.md` 3-4가 정본이다.

### ⚠️ 동의 신설 — `group_activity_share`

순위는 **제3자 노출**이라 `sensitive_health`(우리가 수집·이용)로 커버되지 않는다. `consent_service`에
`GROUP_ACTIVITY_SHARE`(버전 `v1.0`)를 신설했고 앱 `constants/consent.ts`의
`GROUP_ACTIVITY_SHARE_VERSION`과 **같은 값이어야** 한다(`ensure_current_version`).

- **동의한 멤버만 순위에 담긴다.** 참여자 테이블이 없는 이유다 — 동의가 곧 참여 의사다.
- 철회하면 **즉시 순위에서 빠진다**.
- 미동의 멤버는 `entries`에 아예 없다. `participant_count < member_count`로 그 차이만 알린다.

### `group_challenges`

| 컬럼 | 비고 |
|---|---|
| `group_id` | FK groups.id |
| `created_by` | FK users.id **nullable** — 만든 사람이 탈퇴해도 챌린지는 그룹의 것이라 남는다(삭제 시 NULL로 끊음) |
| `title` · `target_minutes` | 1인당 목표(중강도 환산 분) |
| `start_date` · `end_date` · `deleted_at` | soft delete |

⚠️ `users`·`groups` 참조 — `delete_account`가 소유 그룹의 챌린지는 삭제하고, **남의 그룹에 내가 만든
챌린지는 `created_by`만 NULL로 끊는다**(payments 익명화와 같은 판단). `test_account_service`의 `handled`에 포함.

### API (전부 Bearer · 그룹 멤버만, 비멤버는 404 은닉)

| 메서드 | 경로 |
|---|---|
| `POST` | `/api/groups/{id}/challenges` (201) |
| `GET` | `/api/groups/{id}/challenges` |
| `GET` | `/api/groups/{id}/challenges/{cid}` — 순위 포함 |
| `DELETE` | `/api/groups/{id}/challenges/{cid}` (204, 만든 사람 또는 그룹 소유자만 — 아니면 403) |

순위 항목은 `user_id`·`nickname`·`minutes`·`achieved`·`rank`·`is_me`**뿐**이다. 환산은 개인 요약과 동일
(고강도 ×2, 저강도 제외).

---

## 27. 주간 조언 (2026-07-21 확정 — 신규 테이블 없음)

> 근거·규칙표는 `docs/ACTIVITY_GUIDANCE.md` 3-5가 정본이다.

`GET /api/me/coaching` — **Bearer + `sensitive_health` 동의 필수**(질병을 읽어 문구를 바꾼다. 미동의 403).

```jsonc
{
  "week_start": "2026-07-20", "week_end": "2026-07-26",
  "conditions": ["신장 질환"],          // 반영된 질병 표시명
  "items": [
    { "code": "strength_short", "tone": "tip",
      "message": "근력운동은 주 2일 이상이 권장돼요. 어떤 운동이 맞을지는 의료진과 상의하세요.",
      "evidence": "이번 주 0일 / 권장 2일" }
  ],
  "notice": "… 의료기기가 아니며 …"
}
```

- **규칙 기반. LLM 없음** — 같은 상황이면 같은 답이어야 한다(estimate 조회와 같은 원칙).
- 신규 테이블이 없다. 기존 `exercise_logs`·`exercise_goals`·`weight_logs`·`meal_logs`를 읽어 계산한다.
- 톤은 `good`·`tip`·`caution` 3종이고 **caution 우선 정렬 · 최대 4개**.
- 질병이 있으면 종목·강도 제시를 빼고 의료진 상담으로 돌린다.

---

## 20. 요금제·일일 쿼터 · 가입 강화 (2026-07-14 확정 — 리비전 0014)

> 구현 범위: `plans`(참조 테이블) · `user_subscriptions`(회원 1:1) · `vision_usage_daily`(비전 카운터) 3테이블, `GET /api/plans` · `GET·PUT /api/me/subscription`, 그룹·펫·predict 한도 강제, 가입 시 약관 동의 필수화, SMS 실발송 연동. **결제(인앱결제) 연동은 이 범위 밖이다.**

### 요금제 (확정)

| code | label | 가격 | 비전 LLM/일 | 그룹 추가 인원 | 반려동물 | 소유 그룹 |
|---|---|---:|---:|---:|---:|---:|
| `lite` | Lite | **0원 (무료)** | **5** | 1 | 1 | 1 |
| `pro` | Pro | 5,000원 | **30** | 5 | 5 | 3 |
| `premium` | Premium | 10,000원 | **100** | 10 | 10 | 5 |

> Lite 비전 쿼터는 2026-07-16에 3 → **5**로 올렸다(리비전 0016, 22장). 0014는 fresh DB에 3을 넣고, 0016 UPDATE가 fresh·기존 DB 양쪽을 5로 수렴시킨다. 아래 본문의 `daily_vision_quota` 판정 로직은 값에 무관하게 동일하다.

- **`max_group_members`는 "본인(owner) 제외" 추가 인원이다.** 정원 = 이 값 + 1 (Lite 그룹은 총 2명).
- **`max_owned_groups`가 없으면 인원 한도가 무의미하다** — 그룹을 여러 개 만들어 우회할 수 있기 때문이다. 그래서 소유 그룹 개수도 요금제 한도다.
- Premium 100건/일 근거: Gemini flash 비전 1건 원가가 약 1원이라 100건×30일이라도 3,000원대(요금의 30%)이고, 실사용은 하루 끼니 3~5건 + 재촬영이라 사실상 무제한처럼 쓰인다.
- 요금제를 **코드 enum 이 아니라 참조 테이블**로 둔 이유는 10장 규칙 그대로다 — 가격·한도는 릴리즈 없이 조정돼야 하고, 앱이 목록을 그려야 한다.

### 테이블

| 테이블 | 컬럼 |
|---|---|
| `plans` | `code` `String(20)` PK · `label_ko` · `price_krw` · `daily_vision_quota` · `max_group_members` · `max_pets` · `max_owned_groups` · `sort_order` · `is_active` |
| `user_subscriptions` | `user_id` **PK**/FK(users) · `plan_code` FK(plans) · `started_at` · `updated_at` |
| `vision_usage_daily` | `user_id` + `usage_date` **복합 PK** · `used_count` · `estimate_count`(미등록 음식 LLM 추정 건수, 리비전 0034 — 19장) · `updated_at` |

`user_subscriptions.user_id`를 PK로 둬서 **회원 1 : 요금제 1을 스키마로 강제**한다.

### 쿼터 리셋은 KST 자정

기록(`meal_logs`·`weight_logs`)의 하루 경계는 UTC지만, **쿼터는 KST(Asia/Seoul) 자정에 리셋**한다 — "오늘 몇 건 남았나"는 사용자가 체감하는 값이라 국내 서비스 기준시를 따라야 한다. `vision_usage_daily.usage_date`는 KST 날짜다 (`timeutil.today_kst()`). 서버 TZ 설정에 의존하지 않도록 고정 오프셋(+09:00)으로 둔다.

### 쿼터 차감은 원자적 UPSERT — 그리고 선차감·환불이다

```sql
INSERT INTO vision_usage_daily (user_id, usage_date, used_count) VALUES (:u, :d, 1)
ON CONFLICT (user_id, usage_date) DO UPDATE SET used_count = vision_usage_daily.used_count + 1
WHERE vision_usage_daily.used_count < :limit
RETURNING used_count
```

- `WHERE`가 거짓이면 갱신되는 행이 없어 **RETURNING이 비고, 그것이 곧 한도 초과 신호**다. 판정과 증가가 한 문장이라, 동시 요청이 각자 COUNT를 읽고 둘 다 통과하는 경합이 생기지 않는다.
- **Gemini 호출 전에 차감하고, 실패(503)하면 환불한다.** 성공 후 차감으로 미루면 동시 요청이 전부 한도를 통과한다. 먼저 잠그고, 사용자 잘못이 아닌 실패에만 되돌린다.
- 차감은 **업로드 검증을 통과한 뒤**다 — 형식 오류(413/415/400)로 실패한 요청이 쿼터를 먹으면 안 된다.
- `consume_vision_quota`는 `(사용량, 한도, **차감한 날짜**)`를 반환하고, **환불은 반드시 그 날짜로** 한다. 환불 시점에 `today_kst()`를 다시 부르면 자정을 걸친 요청(23:59 차감 → 00:00 실패)이 엉뚱한 날의 카운터를 깎는다.

### 그룹·펫 한도는 행 잠금으로 직렬화한다

비전 쿼터와 달리 그룹·펫 한도는 count-then-insert라 원자적이지 않다. `ensure_can_*`는 **소유자의 `user_subscriptions` 행을 `SELECT ... FOR UPDATE`로 잠근 뒤** 센다 (`get_user_plan(..., for_update=True)`). 잠금은 호출자의 commit까지 유지되므로 같은 소유자의 '추가'가 직렬화된다 — 없으면 동시 join 두 건이 둘 다 COUNT를 읽고 통과해 정원을 1 넘긴다.

### `is_active`는 "판매 중"이지 "구독 유효"가 아니다

- `get_plan()` — **기존 구독 해석용. `is_active`를 보지 않는다.** 여기서 활성 플랜만 반환하면, 요금제 하나를 판매 중단하는 순간 그 요금제를 쓰던 **기존 회원 전원의 요청이 깨진다**(predict는 500).
- `get_purchasable_plan()` — **새로 고르는 경로(가입·변경)용.** 판매 중단된 플랜은 선택할 수 없다.

### 402 Payment Required — 한도 초과의 단일 응답

`429`(레이트리밋, 기다리면 풀림)와 달리 **402는 "결제해야 풀린다"**는 뜻이다. `PlanLimitError`(서비스 레이어의 순수 예외)를 `main.py`의 **전역 예외 핸들러**가 변환한다 — 어느 라우트에서 나든 본문이 같아야 앱이 한 곳에서 업그레이드 화면으로 분기한다.

```jsonc
{
  "detail": "Lite 요금제는 반려동물을 1마리까지 등록할 수 있습니다. 요금제를 업그레이드해주세요.",
  "code": "plan_limit_exceeded",
  "resource": "pets",          // vision_daily | owned_groups | group_members | pets
  "plan": "lite",
  "limit": 1
}
```

`PlanLimitError`는 **`ValueError`(`BadRequestError`)를 상속하지 않는다** — 400 전역 핸들러나 라우트의 `except ValueError`에 잡히면 업그레이드 유도가 일반 입력 오류로 뭉개진다.

| 라우트 | 402가 나는 조건 | resource |
|---|---|---|
| `POST /api/predict` | 오늘 사용량 ≥ `daily_vision_quota` | `vision_daily` |
| `POST /api/groups` | 소유 그룹 수 ≥ `max_owned_groups` | `owned_groups` |
| `POST /api/groups/join` | (멤버 수 − 1) ≥ `max_group_members` | `group_members` |
| `POST /api/groups/{id}/pets` | 그룹 참여 펫 수 ≥ `max_pets` | `pets` |
| `POST /api/pets` | 소유 펫 수(`deleted_at IS NULL`) ≥ `max_pets` | `pets` |

### 그룹 자원은 **소유자의 요금제**로 판정한다

정원·펫 참여 한도는 참여자가 아니라 **그룹 owner의 플랜**을 본다 — 정원을 결제한 사람은 소유자다. 무료 회원도 Premium 소유자의 그룹에는 들어갈 수 있다.

### 다운그레이드 — 초과분은 유지하고 추가만 막는다

Pro에서 펫 3마리를 만든 뒤 Lite로 내려가도 **기존 3마리는 그대로 둔다.** 서버가 사용자가 만든 것을 말없이 지우지 않는다. 초과 상태에서는 '추가'만 402로 막힌다.

### API

| 메서드 | 경로 | 역할 | 인증 |
|---|---|---|---|
| `GET` | `/api/plans` | 요금제 목록 | **무인증** — 7장 Bearer 규약의 예외(가동 확인 `GET /api/health`도 그렇다). 가격표는 비밀이 아니고, 가입 화면이 로그인 전에 그려야 한다 |
| `GET` | `/api/me/subscription` | 내 요금제 + 오늘 사용량 + `resets_at`(다음 KST 자정) | Bearer |
| `PUT` | `/api/me/subscription` | 요금제 변경. body `{plan_code}` | Bearer |

`POST /api/predict` 응답에 `vision_used` · `vision_limit`가 추가됐다 (앱이 별도 조회 없이 "오늘 2/3건"을 보여준다).

> **`PUT /api/me/subscription`은 결제 검증이 없다.** 인앱결제를 붙일 때 영수증 검증(App Store / Play Billing)을 통과한 뒤에만 `change_plan`을 호출하도록 좁혀야 한다. 지금은 누구나 Premium으로 바꿀 수 있다 — **이 상태로 운영 배포하면 안 된다.**

### 가입 강화 — 약관 동의 필수화

`POST /api/auth/signup/verify` 바디에 3개 필드가 추가됐다 (**로그인은 무변**):

```jsonc
{ "phone_number": "010...", "code": "123456",
  "agreed_terms": true, "agreed_privacy": true,   // 필수. 누락 422 / false 400
  "plan_code": "lite" }                            // 생략 시 무료 플랜
```

- 동의 검증은 **회원 행을 만들기 전**에 한다 — 미동의 요청이 인증번호만 소비하고 끝나면 안 된다.
- **회원·동의(`terms`·`privacy`)·구독이 한 트랜잭션**이다. 동의 없는 회원이나 요금제 없는 회원이 생기면 안 된다.
- 버전 상수는 `services/consent_service.py`의 `TERMS_VERSION`·`PRIVACY_VERSION`. 약관 문구를 고치면 여기를 올린다.
- 기존 회원은 0014가 전원 무료 플랜으로 백필한다. 조회 경로(`get_subscription`)에도 자기치유가 있어 구독 행이 없어도 500이 나지 않는다.

### SMS 실발송 (`services/sms_service.py`)

| 항목 | 결정 |
|---|---|
| 공급자 | **Solapi** (`SMS_PROVIDER=solapi`). 개인(비사업자) 가입 가능, 본인 명의 휴대폰 문자인증으로 발신번호 등록, SMS 18원/건 |
| **AWS SNS · Twilio는 후보가 아니다** | 한국은 AWS End User Messaging의 발신번호(long code·short code·sender ID)를 **하나도 지원하지 않는다.** 전기통신사업법 제84조의2가 요구하는 사전등록 발신번호를 확보할 방법이 없어 `[국제발신]`으로 나가고 통신 3사 스팸 필터에 걸린다 — **API는 200인데 사용자는 문자를 못 받는다.** 배포가 Lightsail이라는 이유로 SMS까지 AWS로 통일하면 안 된다 (발송은 어차피 HTTPS 아웃바운드다) |
| 발송 실패 | 방금 만든 코드 행을 **지운다**. 남기면 60초 쿨다운·시간당 한도(발급 이력 행을 센다)만 소진되어, 문자를 받지도 못한 사용자가 재요청까지 막힌다. api는 **503**(재시도 가능) |
| 트랜잭션 경계 | 코드 행을 **커밋한 뒤** 발송한다. 트랜잭션을 연 채 외부 HTTP(최대 5초)를 기다리면 공급자가 느려질 때마다 DB 커넥션·행 잠금이 붙잡혀 풀이 마른다 |
| provider 화이트리스트 | `SUPPORTED_SMS_PROVIDERS = {none, solapi}`. 오타(`solapy`)를 기동 시점에 막는다 — 안 막으면 서버는 뜨고 **모든 발송이 503**이 된다 |
| 개발 | `SMS_PROVIDER=none`(기본) — 발송하지 않고 인증번호가 `dev_code`로 응답에 나간다 |
| 운영 게이트 | `APP_ENV=production`이면 `SMS_PROVIDER=none`일 때 **기동 실패** (`ensure_production_sms_config`). 발송 경로가 없으면 아무도 가입할 수 없다 |
| 발신번호 유효기간 | Solapi 문자인증 등록번호는 **6개월**. 갱신하지 않으면 어느 날 전체 발송이 막힌다 (서류 제출 시 12개월) |

### 실측 (2026-07-14, 로컬)

가입(동의 2종 기록·lite 부여) → `GET /api/me/subscription` = `{used:0, limit:3, resets_at:"2026-07-15T00:00:00+09:00"}` / 펫 1마리 201 → 2마리째 **402** (`resource:"pets"`, `limit:1`) → `PUT /api/me/subscription` `pro` → 재시도 **201** / 사용량을 3으로 채운 뒤 `POST /api/predict` → **402** (`resource:"vision_daily"`, Gemini 미호출) / production 기동 게이트: `SMS_PROVIDER` 미설정·오타 모두 **기동 거부** 확인 / 회귀 테스트 `tests/test_subscription_service.py` 16건 포함 **67건 통과**.

### 남은 과제 (운영 배포 전 필수)

1. **인앱결제 연동** — `PUT /api/me/subscription`에 영수증 검증을 붙이기 전까지 유료 플랜은 사실상 무료다.
2. 쿼터 소진 알림(푸시)·월 사용량 집계는 범위 밖.

> **SMS 발송(Solapi)은 2026-07-14에 도입 직후 철회했다** — 인증을 카카오 로그인으로 교체했기 때문이다. 21장 참조.

---

## 21. 카카오 로그인 — SMS 인증 교체 (2026-07-14 확정 — 리비전 0015)

> 구현 범위: `users.kakao_id`·`nickname` · `kakao_link_codes` 테이블, `GET /api/auth/kakao/start`·`callback` · `POST /api/auth/kakao/login`·`signup`, 그룹 멤버 표시 교체, 탈퇴 시 카카오 연결 끊기. **휴대폰 OTP(SMS)와 `phone_verification_codes`·`services/sms_service.py`는 제거했다.**

### 왜 바꿨나 — 그리고 무엇을 잃었나

SMS(Solapi)를 붙였다가 **카카오 로그인으로 교체**했다. 인증 비용이 0원이고(SMS는 건당 18원), 전화번호는 이 서비스에서 **로그인 식별자와 그룹 멤버 표시 외에 쓰이는 곳이 없었다** — 알림 발송도, 본인확인도 하지 않는다. 즉 없어도 기능이 줄지 않는다.

**대신 무료 티어 어뷰징 방어를 잃었다.** 카카오계정은 **이메일 인증만으로 만들 수 있어**(휴대폰 인증은 카카오톡 앱 사용에 필요한 것이지 계정 생성 요건이 아니다) 회원번호를 새로 얻는 데 비용이 거의 없다. 즉 **Lite 3건/일은 계정을 갈아타면 우회된다.** 사람 단위로 묶을 수 있는 값은 CI뿐인데 사업자 정보가 등록된 비즈 앱만 신청할 수 있다.

이를 감수한 근거: 이 앱은 **기록이 쌓이는 앱**이라 계정을 버리면 끼니·추이·그룹·펫을 전부 잃는다. 우회의 실익이 있는 층은 "기록은 필요 없고 인식만 공짜로 쓰려는" 소수이며 어차피 유료 전환 대상이 아니다. **쿼터 방어가 실제로 필요해지면 카카오 계정 유일성이 아니라 서버 측(IP·디바이스 레이트리밋, 비용 상한)으로 해결한다.**

### 카카오 앱 등급별로 받을 수 있는 정보 (공식 문서 기준)

| 항목 | 요건 |
|---|---|
| **회원번호(`id`)** | 동의 없이 **항상 제공**. 우리의 로그인 식별자 |
| **닉네임 · 프로필 사진** | **일반(기본) 앱, 심사 없음** ← 지금 쓰는 범위 (`scope=profile_nickname`) |
| 카카오계정 이메일 | **비즈 앱** 전환 필요. 개인 개발자도 **본인인증만으로 전환 가능**, 심사 없음 |
| **전화번호 · CI** | 비즈 앱 **+ 개인정보 동의항목 심사**(영업일 3~5일). 카카오 공식 FAQ는 **"사업자 정보가 등록된 비즈앱만 신청 가능"**이라고 명시 → 개인 개발자 단계에서는 **설계에서 배제** |

### 흐름 — 서버가 코드를 교환하고, 앱에는 1회용 연동 코드를 준다

```
앱  →  GET /api/auth/kakao/start?platform=native|web    (expo-web-browser 로 연다)
서버 →  302 kauth.kakao.com/oauth/authorize?...&state=<서명값>
카카오 → GET /api/auth/kakao/callback?code=&state=       (서버가 받는다)
서버 →  코드 교환(client_secret) → /v2/user/me → **kakao_link_codes** 발급
서버 →  302 kcalairn://auth?code=<연동코드>&is_new=true|false   (웹은 /auth?...)
앱  →  POST /api/auth/kakao/{login|signup}  {link_code, ...}  → 세션 토큰
```

**왜 이렇게 도나 (셋 다 카카오의 제약이다):**

1. **커스텀 스킴(`kcalairn://`)은 카카오 Redirect URI 로 등록할 수 없다.** 카카오는 http/https만 받는다(불일치 시 `KOE006`). 그래서 콜백을 **서버가** 받고, 서버가 앱으로 딥링크를 되돌려준다.
2. **`client_secret` 이 사실상 필수**다(신규 REST 키는 기본 활성). 앱 번들에 시크릿을 넣으면 추출되므로 **토큰 교환은 반드시 서버**에서 한다. 그래서 앱에는 REST 키조차 필요 없다 — 서버 URL만 연다.
3. **카카오 인가 코드는 1회용**이다. 신규 회원은 약관 동의·요금제 선택을 거쳐야 가입이 완료되는데, 그 사이 인가 코드를 다시 쓸 수 없다. 그래서 콜백이 회원번호·닉네임을 담은 **1회용 연동 코드(TTL 10분)** 를 발급하고, 앱이 그걸로 로그인 또는 가입을 마무리한다.

**네이티브 카카오 SDK는 쓰지 않는다.** 얻는 건 카톡 앱-투-앱 UX뿐인데, 대가로 iOS/Android 네이티브 설정·키해시·Maven 저장소가 붙고 **웹 빌드에서 동작하지 않는다**(웹은 FastAPI가 서빙한다). REST 방식 하나로 앱·웹을 통일한다.

### 테이블

| 테이블 | 컬럼 |
|---|---|
| `users` (변경) | **`kakao_id`** `String(32)` UNIQUE (로그인 식별자) · **`nickname`** `String(50)` · `phone_number` → **nullable·유니크 해제** |
| `kakao_link_codes` (신규) | `code_hash` `String(64)` UNIQUE · `kakao_id` · `nickname` · `expires_at` · `consumed_at` · `created_at` |
| ~~`phone_verification_codes`~~ | **삭제** |

- **`phone_number` 컬럼은 남긴다.** 비즈 앱 전환 후 전화번호 동의항목을 받게 되면 다시 채울 자리이고, 기존 행의 값을 지우지 않기 위해서다. 신규 회원은 NULL이다.
- **연동 코드도 세션 토큰과 같이 해시만 저장한다.** 원문이 딥링크 URL에 실려 나가므로, DB 유출과 조합되면 안 된다.
- **기존 회원(0015 이전)은 삭제하지 않았다.** `kakao_id`가 NULL이라 로그인만 불가능하다.

### OAuth state — 서명값이라 테이블이 없다

CSRF 방어용 `state`는 `{platform, nonce, exp}`를 `AUTH_CODE_PEPPER`로 HMAC 서명한 값이다. 콜백이 우리가 시작시킨 요청인지, 어느 플랫폼(앱/웹)으로 돌려보낼지를 여기서 읽는다. 서명이 깨지거나 만료되면 **딥링크에 `error=invalid_state`를 실어 되돌린다** — 사용자를 브라우저에 갇히게 두지 않는다.

### API

| 메서드 | 경로 | 역할 | 인증 |
|---|---|---|---|
| `GET` | `/api/auth/kakao/start?platform=native\|web` | 카카오 인가 화면으로 302 | 무인증 |
| `GET` | `/api/auth/kakao/callback` | 카카오가 코드를 들고 오는 지점. **JSON이 아니라 리다이렉트로 답한다** (브라우저가 여는 화면이다). 실패도 딥링크에 `error=`를 실어 보낸다 | 무인증 |
| `POST` | `/api/auth/kakao/login` | body `{link_code}` → 세션 토큰. **미가입 계정은 404** (앱은 가입 화면으로) | 무인증 |
| `POST` | `/api/auth/kakao/signup` | body `{link_code, agreed_terms, agreed_privacy, plan_code?}` → 세션 토큰 | 무인증 |
| `POST` | `/api/auth/logout` | 기존과 동일 | Bearer |

- 동의는 **회원 행을 만들기 전에** 본다 — 미동의 요청이 연동 코드만 소비하고 끝나면 안 된다(그러면 카카오 로그인부터 다시 해야 한다).
- 회원·동의(`terms`·`privacy`)·구독은 **한 트랜잭션**이다 (20장과 동일).
- 로그인할 때마다 **닉네임을 카카오 값으로 갱신**한다 — 그룹 멤버에게 보이는 이름이다.

### 그룹 멤버 표시 — 마스킹 번호 → 닉네임

`GET /api/groups/{id}` 의 `members[].phone_number_masked`(`010****1234`)가 **`members[].nickname`** 으로 바뀌었다. 번호 자체가 없어졌기 때문이다. 프로필 동의를 거부해 닉네임이 없으면 `"이름 미설정"`을 준다. **앱 계약 변경이라 같은 작업 단위에서 앱도 고쳤다.**

### 회원 탈퇴 — 카카오 연결 끊기는 **의무**

카카오 공식 문서: *"서비스에서 탈퇴 … 시 서비스는 반드시 탈퇴 과정에 연결 해제 요청을 포함해야 합니다."*

- `POST https://kapi.kakao.com/v1/user/unlink` 를 **어드민 키** 방식(`target_id_type=user_id`)으로 부른다 — 카카오 액세스 토큰을 서버에 보관하지 않기 때문이다.
- **우리 쪽 파기를 커밋한 뒤에** 부르고, **실패해도 예외를 올리지 않는다.** 카카오 장애로 개인정보 파기(법정 의무)가 막히면 안 된다. 실패는 로그로 남긴다 — **회원번호는 뒤 4자리만**(2026-12-13 보안 점검: 파기한 식별자가 로그에 남으면 파기가 아니다). 그래서 로그만으로는 실패 건을 다시 끊을 수 없다 — 연결은 사용자가 카카오 계정 설정(연결된 서비스 관리)에서도 끊을 수 있다. 회귀 `tests/test_kakao_client.py`.

### 환경변수

| 변수 | 필수 | 비고 |
|---|:---:|---|
| `KAKAO_REST_API_KEY` | 예 | 인가 URL에 실려 나가는 **공개값** |
| `KAKAO_CLIENT_SECRET` | 예 | **비밀값.** 신규 REST 키는 기본 활성이라 없으면 토큰 교환 실패 |
| `KAKAO_ADMIN_KEY` | 예 | **비밀값.** 탈퇴 시 unlink |
| `KAKAO_REDIRECT_URI` | 예 | 카카오 콘솔 등록값과 **문자 단위로 동일**해야 한다. 운영은 https 강제 |
| `APP_DEEPLINK_SCHEME` | 아니오 | 기본 `kcalairn` |

`APP_ENV=production`이면 위 4개가 없을 때 **기동 실패**한다(`ensure_production_kakao_config`) — 카카오가 유일한 인증 수단이라 설정이 없으면 아무도 로그인하지 못한다.

### 실측 (2026-07-14, 로컬)

`GET /api/auth/kakao/start` → `kauth.kakao.com/oauth/authorize?...&scope=profile_nickname&state=<서명값>` 302 확인 / 위조 state 콜백 → `kcalairn://auth?error=invalid_state` (브라우저에 갇히지 않음) / 동의 취소 → `error=cancelled` / 회귀 테스트: 카카오 인증 `tests/test_auth_service.py`(19건)·`tests/test_auth_api.py`(11건) 포함 **64건 통과**. **카카오 실호출 e2e는 콘솔에 Redirect URI 등록 후 수행해야 한다 (미완).**

### 남은 과제

1. **카카오 콘솔 설정** — Redirect URI 등록(`http://localhost:8000/api/auth/kakao/callback`, 운영은 https), 클라이언트 시크릿 생성, 어드민 키 확보. 이게 끝나야 실호출 e2e가 된다.
2. **연결 해제 웹훅** — 사용자가 카카오 [연결된 서비스 관리]에서 직접 끊으면 우리 DB가 모른다. 웹훅으로 동기화하는 것은 후속 과제.
3. 무료 티어 어뷰징 대응(IP·디바이스 레이트리밋)은 실제 남용이 관측되면 착수한다.

### Sign in with Apple (2026-10-05 확정 — 리비전 0029)

**왜**: App Store 심사 4.8 — 소셜 로그인(카카오)만 쓰는 앱은 동등한 대안 로그인을 함께 제공해야 한다
(`docs/LEGAL_COMPLIANCE.md` §6-6). Apple 로그인으로 충족한다. 웹·Android 는 카카오 그대로다.

**카카오와 흐름이 다르다** — 서버 주도 OAuth 가 아니라, **iOS 가 기기에서** identity token(JWT)과
authorization code 를 받고 앱이 서버로 보낸다. 서버는 서명만 검증하면 되므로 콜백·state·연동 코드
테이블이 없다. 신규 회원의 약관 동의 동안 토큰을 들고 있는 쪽은 앱이다.

```
iOS(expo-apple-authentication) → identity_token, authorization_code, fullName(첫 로그인만)
앱 → POST /api/auth/apple/login  {identity_token}                 → 200 세션 | 404 미가입(→ 약관 동의)
앱 → POST /api/auth/apple/signup {identity_token, authorization_code, nickname?, agreed_*, ...} → 200 세션
```

#### 토큰 검증 — `services/apple_client.verify_identity_token`

- `jwt.PyJWKClient("https://appleid.apple.com/auth/keys")` 로 kid 에 맞는 공개키를 찾고
  `jwt.decode(..., algorithms=["RS256"], audience=APPLE_BUNDLE_ID, issuer="https://appleid.apple.com")`.
  `exp`·`iat`·`sub` 는 필수 클레임이다. **`alg` 는 토큰 헤더를 믿지 않는다**(none·HS256 위조 차단).
- JWK Set 은 5분 캐시(라이브러리 기본). 모르는 kid 의 강제 갱신은 라이브러리가 **30초 쿨다운**으로 묶는다
  — 무인증 라우트라 위조 kid 로 Apple 을 대신 두드리게 만드는 통로가 되면 안 된다.
- JWKS 조회의 CA 는 requests 와 같은 **certifi** 다. PyJWKClient 는 urllib 라 OS CA 저장소를 보는데,
  python.org 빌드(macOS)는 그걸로 Apple 인증서 검증에 실패했다(2026-10-05 로컬 실측).
- 로그에는 **예외 타입명만** 남긴다 — 무인증 라우트라 공격자가 만든 문자열(kid 등)이 메시지에 실린다.

#### API 계약 (앱 `k-calAI-RN` 과 같은 작업 단위 — 무인증)

| 경로 | 바디 | 응답 |
|---|---|---|
| `POST /api/auth/apple/login` | `{identity_token: str(1~4096)}` | 200 `AuthTokenResponse`(카카오와 같다) · **404** "가입되지 않은 Apple 계정입니다. 회원가입을 먼저 진행해주세요." · 400 "Apple 로그인 정보가 만료되었습니다. 다시 시도해주세요." · 503 "Apple 로그인을 지금 확인할 수 없어요. 잠시 후 다시 시도해주세요." |
| `POST /api/auth/apple/signup` | `{identity_token, authorization_code: str(1~512), nickname?: str\|null(≤50), agreed_terms: bool, agreed_privacy: bool, terms_version?, privacy_version?, plan_code?}` — `agreed_*` 는 기본값 없이 필수(카카오와 같다) | 200 `AuthTokenResponse` · 400(아래 순서) · 503 |

가입 처리 순서 — 외부 자원(1회용 코드)을 쓰기 전에 거를 수 있는 것부터 거른다:

1. 동의 둘 다 true 가 아니면 400 (카카오와 같은 문구), terms/privacy 버전 대조(`ensure_current_version`)
2. identity token 검증 — 실패 400, JWKS 조회 실패 503
3. 같은 `sub` 회원이 있으면 400 "이미 가입된 Apple 계정입니다. 로그인으로 진행해주세요." (교환하지 않는다)
4. **authorization code → refresh token 교환** (`POST /auth/token`, client secret 은 ES256 JWT·5분) —
   실패 400 "만료" 문구(앱이 Apple 로그인을 다시 띄운다. 코드는 1회용·5분). 단 Apple 이 `invalid_client`
   를 주면 **우리 키 설정이 틀린 것**이라 재시도로 풀리지 않으므로 503 "Apple 로그인을 지금 쓸 수 없어요."
5. 회원(`apple_sub`, `nickname`, 암호화한 refresh token)·가입 동의·구독을 **한 트랜잭션**으로 → 세션 발급

- **SIWA 설정(`APPLE_TEAM_ID`·`APPLE_SIWA_KEY_ID`·`APPLE_SIWA_PRIVATE_KEY_B64`)이 비면 가입은 503**
  "Apple 로그인을 지금 쓸 수 없어요." — 설정 없이 가입을 받으면 탈퇴 때 폐기할 토큰이 없다. 로그인
  (토큰 검증만)은 설정 없이도 동작한다. `APP_ENV=production` 기동 검사에는 넣지 않았다(운영 `.env` 에
  아직 없어 기동이 막히면 안 된다).
- `nickname` 은 Apple 이 **첫 로그인에만** 주는 이름을 앱이 조합해 보낸다. 비거나 공백이면 null.
  로그인 때 갱신하지 않는다(Apple 이 다시 주지 않는다).
- **이메일은 받지도 저장하지도 않는다** — 앱이 이메일 범위를 요청하지 않는다(최소 수집).
- identity token 은 발급 10분, authorization code 는 5분·1회용이다. 동의 화면에 오래 머물면 가입이 400 이
  되고, 앱이 Apple 로그인을 다시 띄운다.

#### 테이블 (리비전 0029)

| 컬럼 | 타입 | 비고 |
|---|---|---|
| `users.apple_sub` | `String(64)` UNIQUE INDEX, nullable | identity token 의 `sub`. Apple 회원의 로그인 식별자 |
| `users.apple_refresh_token` | `String(1024)`, nullable | **암호문**(`crypto.EncryptedString`, 키 `HEALTH_ENCRYPTION_KEY`). ORM 은 `deferred` — 매 요청 인증마다 자격증명을 복호화하지 않는다 |

카카오 컬럼·`kakao_link_codes` 는 그대로다. 기존 회원은 둘 다 NULL.

#### 회원 탈퇴 — Apple 토큰 폐기는 **의무**

Apple 로그인을 제공하는 앱은 계정 삭제 시 토큰을 폐기해야 한다. `account_service.delete_account` 가
카카오 unlink 와 **같은 자리·같은 규칙**으로 `POST /auth/revoke`(`token_type_hint=refresh_token`)를
부른다 — 파기를 **커밋한 뒤**, 실패해도 예외 없이 로그만. 토큰은 그 시점에 이미 파기됐으므로 **재시도할
수 없다**. 실패하면 Apple 쪽 연결은 사용자가 설정 > Apple ID > Apple로 로그인에서 끊을 수 있다.

#### 한계

- **카카오 계정과 Apple 계정을 병합하지 않는다.** 같은 사람이 둘로 가입하면 별개 회원이고, 기록이
  나뉜다. 병합하려면 로그인 상태에서 다른 수단을 '연결'하는 흐름이 필요하다 — 요구가 생기면 착수한다.
- **nonce 를 쓰지 않는다.** identity token 이 유출되면 만료(10분)까지 재사용될 수 있다. 앱이
  `nonce`(SHA-256)를 넣어 요청하고 서버가 대조하면 막힌다 — 계약 변경이라 앱과 함께 한다.
- Apple 의 계정 상태 알림(server-to-server notification — 사용자가 Apple 쪽에서 연결 해제·계정 삭제)은
  받지 않는다. 카카오 연결 해제 웹훅과 같은 후속 과제다.

### 이메일 가입 (2026-10-06 확정 — 리비전 0030)

카카오·Apple 계정이 없는 사람도 가입할 수 있게 **이메일 + 비밀번호**를 붙였다. App Store 심사관에게
아이디·비밀번호 데모 계정을 줄 수 있게 된 것도 이유다(2026-10-06 베타 심사 2.1(a) — 카카오·Apple 만으로는
'내용이 든 계정'을 넘길 방법이 없었다). 이메일은 **6자리 코드 메일**로 확인한다 — SMS 는 건당 비용이 들어
2026-07-14 에 걷어냈고, SMTP 는 무료다(운영은 고객문의 메일과 같은 네이버 메일 SMTP, `services/mail_client.py`).

#### 흐름

```
POST /api/auth/email/signup/code   {email}                      → 200 (가입 여부와 무관하게 같은 응답)
POST /api/auth/email/signup/verify {email, code}                → 200 (맞는지만 — 소비하지 않는다)
POST /api/auth/email/signup/nickname {email, code, nickname}    → 200 (닉네임 중복확인 — 코드가 있어야 한다)
POST /api/auth/email/signup        {email, code, password, nickname, agreed_*, *_version} → 200 토큰
POST /api/auth/email/login         {email, password}            → 200 토큰
POST /api/auth/email/password-reset/code {email}                → 200 (같은 응답)
POST /api/auth/email/password-reset      {email, code, new_password} → 200 (모든 세션 폐기)
```

실패: 400(형식·코드·비밀번호 규칙·닉네임·동의·로그인 실패) · **429**(코드 재요청 1분 간격·주소당 하루 10통)
· **503**(계정 전체 하루 한도 `MAIL_DAILY_LIMIT`). 400 문구는 서비스가 정한다.
**메일은 응답 뒤에 보낸다**(2026-10-17, FastAPI `BackgroundTasks`) — 응답이 SMTP 왕복을 기다리면 메일을 보내는 회원(~600ms)과 보내지 않는 비회원 재설정(~10ms)이 응답 시간으로 갈리고, SMTP 장애의 503 도 회원에게만 나서 가입 여부가 샌다(운영 로그 실측). 그래서 SMTP 설정 없음·발송 실패는 200 + 에러 로그다.

#### 테이블

- `users.email`(UNIQUE, 소문자 정규화) · `password_hash`(scrypt `scrypt$n$r$p$salt$hash`, deferred) ·
  `failed_login_count` · `login_locked_until`. 카카오·Apple 회원은 email·password_hash 가 NULL.
- `email_verification_codes(email, purpose[signup|reset], code_hash, attempt_count, expires_at, consumed_at,
  created_at)` — 회원이 없을 수 있어 **FK 없이 이메일로 귀속**. `created_at` 은 서비스가 앱 시계로 채운다
  (DB `now()` 는 트랜잭션 시작 시각이라 만료와 기준이 갈린다). 정리 배치가 발급 1일 뒤 지운다.

#### 규칙 — 무엇을 지키나

| 규칙 | 왜 |
|---|---|
| 코드 6자리 · 10분 · **5회 틀리면 그 코드는 죽는다** · 가장 최근 코드만 유효 | 100만 가지라 횟수 제한 없이는 대입된다 |
| 코드는 pepper HMAC(`purpose:email:code`)으로만 저장 | 6자리는 해시만으로는 대입이 쉽다. 용도·주소를 묶어 다른 행의 코드로 못 쓴다 |
| **코드 요청 응답은 가입 여부와 무관하게 같다** — 이미 회원이면 코드 대신 '이미 가입됨' 안내 메일, 미가입 재설정이면 메일 없음. **코드 행은 어느 쪽이든 쌓인다** | 만성질환 앱에 가입했다는 사실 자체가 건강 정보다. 응답·429 가 갈리면 주소만으로 가입 여부를 알아낸다 |
| 로그인 실패는 **하나의 문구**(없는 이메일·틀린 비밀번호·잠김) · 없는 이메일도 해시를 한 번 계산 | 문구나 응답 시간으로 가입 여부가 새지 않게 |
| 연속 10회 실패 → 15분 잠금, 성공·재설정 때 해제 | 비밀번호 대입. 잠금으로 남의 로그인을 15분 막을 수는 있다 — 감수한 트레이드오프 |
| 코드 대조·로그인은 **행을 잠그고(`FOR UPDATE`) 읽는다** (2026-12-13) | 동시에 보낸 추측들이 같은 시도 횟수를 읽고 하나로 덮어쓰면 5회·10회 제한이 요청 수만큼 풀린다(수정 전 실측: 동시 2건이 1회로 셌다). 회귀 `tests/test_auth_race.py` |
| **`/api/auth/*` 전체에 IP 당 분당 10회** (2026-12-13, `api/dependencies.limit_auth_rate`) | 없는 주소의 로그인도 scrypt 를 돌리고, 코드 요청은 하루 메일 한도를 쓴다. 넘으면 429. 가입 한 번이 6요청쯤이라 정상 사용은 걸리지 않는다. IP 는 uvicorn 메모리에만 1분 두고 저장·로그하지 않는다. Caddy 가 X-Forwarded-For 를 접속 주소로 덮어 넘기고 uvicorn 이 오른쪽부터 믿지 않는 첫 주소를 쓰므로 클라이언트가 보낸 헤더로는 못 바꾼다. `shortcut:` — 프로세스 하나·고정 1분 창이라 재시작하면 0, 창 경계에서 2배까지, 워커를 늘리면 그만큼 풀린다(그때 Redis·Caddy 제한으로) |
| 비밀번호 영문+숫자 8~64자, scrypt(N=2^14, r=8, p=5 — OWASP 최소 권장, 1건 약 0.1초) | 느린 해시라 DB 가 털려도 대입이 느리다. bcrypt 가 아니라 scrypt 인 이유: 메모리를 써서 GPU 대입이 어렵고, 72바이트에서 잘리지 않고, stdlib 다(OWASP 순위 Argon2id → scrypt → bcrypt). 비용은 해시 문자열에 담겨 나중에 올려도 옛 해시가 검증된다. ⚠️ AES(혈액형·Apple 토큰)는 되돌려 읽어야 하는 값이라 해시로 바꿀 수 없다 — 그쪽 위험은 대입이 아니라 키가 DB 와 함께 새는 것이다 |
| 재설정하면 **그 계정의 모든 세션 폐기** | 잃어버린 기기·탈취된 세션이 남지 않게 |
| SMTP 는 465(TLS) 또는 STARTTLS **필수**, 평문은 localhost 만 | 평문으로 떨어지면 코드와 SMTP 비밀번호가 그대로 흐른다 |
| **닉네임 중복확인은 확인된 가입 코드가 있어야 묻는다** · '이미 있음'은 코드 시도 횟수를 하나 쓴다 · 가입 때 다시 본다 · 대소문자·앞뒤 공백 무시, 카카오·Apple 회원 닉네임까지 비교 | 아무나 부르는 '닉네임 있나요?'는 그 닉네임(카카오 닉네임·Apple 실명인 경우가 많다)의 주인이 만성질환 앱 회원인지 알려 준다. 카카오·Apple 가입은 닉네임이 그쪽에서 와서 막을 수 없으므로 이메일 가입에만 건다. DB UNIQUE 는 기존 카카오 닉네임끼리 겹쳐 걸 수 없다(앱 레벨 검사 — 동시 가입은 겹칠 수 있다) |
| 다른 수단의 회원과 병합하지 않는다 | Apple 과 같은 판단 — 연결 흐름은 요구가 생기면 |

#### 회원 탈퇴

`users` 행과 함께 email·password_hash 가 파기되고, `email_verification_codes` 는 FK 가 없어 **이메일 기준으로
따로 지운다**(`account_service.delete_account` — kakao_link_codes 와 같은 규칙). 외부에 알릴 곳은 없다.

#### 한계

- 계정 전체 하루 한도는 남이 아무 주소로나 요청해 소진하면 그날 이메일 가입이 막힌다(`ponytail:` 주석).
  2026-12-13 부터 IP 당 분당 10회 제한이 있어 한 곳에서 쏟아붓지는 못하지만, 여러 IP 로 나눠 보내면 여전히 이 한도가 마지막 방어선이다.
  통신사 공유 IP(CGNAT) 뒤의 정상 사용자가 같은 1분에 몰리면 함께 429 를 받을 수 있다.
- 발송이 실패해도 코드 행이 남아 재요청이 1분 막힌다(사용자는 '보냈어요'를 보고 메일을 못 받는다). 응답 뒤에 보내는 대가다.
- 로그인 중 비밀번호 변경·이메일 변경은 없다. 재설정(코드 메일)으로 대신한다.
- 메일이 스팸함에 들어갈 수 있다(개인 메일 계정 발송). 도메인 메일(SPF·DKIM)로 옮길 때 `SMTP_*` 만 바꾼다.

---

## 22. `/api/predict` 다중 음식 인식 · Lite 쿼터 5 (2026-07-16 확정 — 리비전 0016)

두 가지를 바꾼다. (1) Lite 무료 요금제의 일일 비전 쿼터를 3 → **5**로 올린다. (2) `/api/predict`가 **한 음식의 후보 나열**이 아니라 **사진에 있는 서로 다른 음식들**을 각각 돌려주도록 응답 계약을 바꾼다.

### Lite 쿼터 3 → 5 (리비전 0016)

- `alembic/versions/0016_lite_vision_quota_5.py` — `upgrade`는 `UPDATE plans SET daily_vision_quota = 5 WHERE code = 'lite'`, `downgrade`는 3으로 되돌린다.
- **0014의 시드는 건드리지 않는다.** 0014는 fresh DB에 3을 넣고, 0016이 그 뒤에서 5로 수렴시킨다. 이미 3이 적재된 기존 배포 DB도 이 UPDATE로 5가 된다 — 히스토리 재작성이 아니라 신규 리비전 체인이다.
- 판정 로직(`consume_vision_quota`, 원자적 UPSERT `WHERE used_count < limit`)은 값에 무관하게 동일하다. 20장 요금제 표를 5로 갱신했다.
- 회귀: `tests/test_subscription_service.py`의 `test_free_plan_allows_five_vision_calls_then_402`(5회 통과 후 6회째 402)·`test_upgrade_raises_the_daily_quota`(5 소진 후 pro 승격 시 6회째 통과)로 고정.

### `/api/predict` 응답 계약 — `predictions` → `foods`

기존 응답의 `predictions`(**한 음식의 후보들**)를 **`foods`(사진 속 서로 다른 음식들)**로 대체한다. 밥·국·반찬이 한 상에 있으면 각각 별도 항목이다.

```jsonc
// POST /api/predict (multipart: file 1장) 응답
{
  "foods": [
    { "label": "김치찌개", "score": 0.92, "portion_g": 250 },
    { "label": "쌀밥",     "score": 0.88, "portion_g": 210 }
  ],
  "vision_used": 2,
  "vision_limit": 5
}
```

- 각 항목: `label`(흔한 한글 요리명 — mfds/curated 매핑 유도), `score`(0~1 confidence), `portion_g`(int|null, 1인분 추정 g — **신규 필드**).
- **개수 상한 10** (`_MAX_FOODS`, `services/gemini_vision_service.py`). 폭주 응답이 prewarm 부하로 번지는 것을 막는다.
- **쿼터는 사진(호출)당 1건** 선차감/환불 그대로 — `foods` 개수와 무관하다. 음식 여러 개를 한 사진으로 한 번에 인식하는 것이 이 변경의 취지다.
- **음식 없음(빈 배열)** → `VisionError` → **503 + 쿼터 환불** (기존과 동일). 사용자 잘못이 아닌 실패에만 환불.
- 프롬프트도 "같은 음식의 후보 나열이 아니라 실제로 존재하는 서로 다른 음식을 각각" 반환하도록 바꿨다.

변경 파일: `schemas/predict_schema.py`(`Prediction`→`DetectedFood{label,score,portion_g}`, `PredictionResponse.predictions`→`foods`), `services/gemini_vision_service.py`(프롬프트·`_RESPONSE_SCHEMA{foods:[...]}`·`_MAX_FOODS`·`identify_food`가 portion_g 포함 반환), `api/predict_api.py`(반환 dict·로그·prewarm). prewarm은 인식된 **전 음식 라벨**을 예열한다(19장).

### 앱 계약 (같은 작업 단위에서 반영 필요)

`k-calAI-RN/services/calorie-api.ts`가 `data.predictions`를 읽으므로 **`foods`로 바꿔야** 한다(안 바꾸면 "predictions 배열이 없습니다"로 실패). `Prediction` 타입에 `portion_g?: number | null` 추가. 서버 계약만으로는 완결되지 않는 **크로스 레포 변경**이다.

---

## 23. 결제 내역 조회 API (읽기 전용, 리비전 0017 테이블 기반)

`payments` 테이블(`models/subscription_model.py`의 `Payment` — 리비전 0017)을 **읽기 전용으로 노출**한다. 청구(토스 빌링) 흐름은 아직 미구현이라 결제 데이터는 없다 — 조회 계약만 먼저 고정한다. **마이그레이션·스키마 변경 없음** (테이블은 이미 존재).

### API

| 메서드 | 경로 | 역할 | 인증 |
|---|---|---|---|
| `GET` | `/api/payments` | 내 결제 내역 (최신순, `created_at` desc → `id` desc) | Bearer |
| `GET` | `/api/payments/{id}` | 결제 1건 상세. **본인 것만** — 없거나 남의 것이면 **404**(존재 은닉) | Bearer |

`404` 규칙은 `meal_logs`·`pets`와 같다(남의 소유도 존재 자체를 숨긴다). 서비스 레이어는 `get_payment`에서 `LookupError`를 던지고 `api/payment_api.py`가 404로 변환한다. `LookupError` 메시지는 서비스가 만든 한국어 사용자 메시지라 그대로 노출한다(라이브러리 예외 `str(e)` 노출 금지 규칙과 무관).

### 응답 스키마 (`PaymentItem`)

```jsonc
// GET /api/payments → { "payments": [PaymentItem] }   (없으면 빈 배열)
// GET /api/payments/{id} → PaymentItem
{
  "id": 1,
  "order_id": "ord_...",
  "plan_code": "pro",
  "plan_label": "Pro",         // plans.label_ko 조회. 요금제 삭제·조회 실패 시 plan_code 로 폴백
  "amount": 5000,
  "status": "done",            // ready | done | failed | canceled (토스 어휘라 Literal 로 굳히지 않음)
  "method": "카드",            // nullable
  "approved_at": "2026-07-16T00:00:00Z",  // nullable
  "fail_reason": null,         // nullable
  "created_at": "2026-07-16T00:00:00Z"
}
```

- `payment_key`·`fail_code`는 응답에 **노출하지 않는다**(결제 게이트웨이 내부 식별자·코드). 사용자에게 필요한 필드만 내린다.
- `plan_label`은 `payment_service.payment_view`가 `plans`에서 조회한다(subscription_service 와 같은 조회 방식, 없으면 `plan_code` 폴백) — api 레이어는 조립하지 않는다.

### 앱 계약

`k-calAI-RN`에는 아직 `/api/payments` 소비처가 없다(결제 화면 미구현). 이 라우트는 앱 계약을 **깨지 않는 신규 추가**다. 결제/구독 관리 화면을 붙일 때 이 계약을 소비한다.

### 변경 파일

`schemas/payment_schema.py`(신규) · `services/payment_service.py`(신규) · `api/payment_api.py`(신규) · `main.py`(라우터 등록). `Payment` 모델·`payments` 테이블은 리비전 0017에서 이미 만들어졌다.

---

## 24. 토스페이먼츠 자동결제(빌링) (2026-07-16 확정 — 리비전 0017 테이블 기반)

> 구현 범위: `services/toss_client.py`(어댑터) · `services/billing_service.py`(흐름) · `api/billing_api.py`(3라우트) · 만료 강등(`subscription_service`) · `PUT /api/me/subscription` 유료 차단 · 갱신 배치. **마이그레이션 없음** — `billing_keys`·`payments`·`user_subscriptions` 확장 컬럼은 리비전 0017에 이미 있다. 23장(결제 내역 조회)이 이 장이 만든 데이터를 읽는다.

### 흐름

```
① POST /api/billing/checkout {plan_code}          Bearer
     └─ 유료·판매중 검증 → customerKey(uuid4) 발급 → {customer_key, client_key, plan_code, amount, order_name}
        (앱은 client_key + customer_key 로 토스 결제창을 띄운다. 서버는 아직 아무것도 기록하지 않는다)

② 토스 결제창 → 카드 등록 성공 → 앱이 authKey 수신

③ POST /api/billing/confirm {auth_key, customer_key, plan_code}    Bearer   ← **금액 필드가 없다**
     ├─ 플랜 검증 → amount = plans.price_krw            (서버가 정한다)
     ├─ toss: POST /v1/billing/authorizations/issue     → billingKey + card{company,number,cardType}
     ├─ billing_keys UPSERT (billing_key 는 EncryptedString 암호화 저장)
     ├─ payments INSERT (order_id=uuid4, status='ready') → **commit**
     ├─ toss: POST /v1/billing/{billingKey}             → paymentKey, method, approvedAt
     ├─ 성공: payments.status='done' + 구독 활성화(plan_code, active, period_end=+1개월, next_billing_at=period_end)
     └─ 실패: payments.status='failed'(fail_code·fail_reason) + **구독 미활성화** → 502

④ POST /api/billing/cancel                        Bearer
     └─ status='canceled', cancel_at_period_end=true, next_billing_at=null  (기간까지는 유료 유지)

⑤ scripts/charge_due_subscriptions.py (cron)
     └─ next_billing_at <= now 이고 해지 아님 → 청구
        성공: period_end·next_billing_at += 1개월 / 실패: past_due + 다음날 재시도
```

### 절대 규칙 (위반하면 돈이 샌다)

| 규칙 | 구현 |
|---|---|
| **금액은 서버가 정한다** | `confirm` 요청 스키마(`BillingConfirmRequest`)에 금액 필드가 **없다**. `plans.price_krw`만 쓴다 — 클라이언트가 보낸 금액을 받으면 100원짜리 Premium이 팔린다 |
| **시크릿 키·빌링키는 서버 전용** | `TOSS_SECRET_KEY`는 이 값만으로 임의 청구가 가능하고 `billingKey`는 그 회원 카드의 재청구 자격증명이다. 로그·응답·에러 메시지에 **절대** 넣지 않는다 (로그에는 결제사 **코드**만). 앱에 내려가는 키는 `client_key`(공개값)뿐 |
| **빌링키는 암호화 저장** | `BillingKey.billing_key`는 `crypto.EncryptedString`(AES-256-GCM). 청구 직전에만 복호화 |
| **멱등 — 갱신 배치** | `payments.order_id` UNIQUE + `_mark_payment_done`이 이미 `done`인 주문을 재반영하지 않는다(기간 이중 연장 방지). 갱신 배치는 성공 시 `next_billing_at`이 한 달 뒤로 밀려 같은 날 재실행해도 대상에서 빠진다. ⚠️ **이 둘은 `confirm`을 덮지 못한다** — 주문번호가 같아야 걸리는데 `confirm`은 호출마다 새 `order_id`를 만든다 |
| **멱등 — `confirm`** | **이미 낸 기간에 다시 청구하지 않는다** (`_is_duplicate_confirm`, 2026-07-16). 같은 플랜 + `active` + 기간이 남아 있으면 청구·토스 호출 없이 현재 구독을 **200**으로 돌려준다. 통과시키는 경우: 다른 플랜(업그레이드는 별개 결제) · `past_due`(카드 바꿔 재결제하려는 정당한 시도를 막으면 복구할 길이 사라진다) · `canceled`(재구독 의사표시) · 기간이 없거나 지난 경우 |
| **결제 실패 시 구독 미활성화** | 청구 예외가 나면 구독 행을 건드리지 않는다 — 결제 안 된 Pro가 생기면 안 된다 |
| **예외 원문 미노출** | `TossError.message`는 **우리가 만든 한국어 문구**다(토스 원문이 아니다). 원문·`fail_code`는 ERROR 로그와 원장에만 남는다 |

### 중복 `confirm` — 상태로 막는다 (2026-07-16)

`confirm`은 **다시 들어온다**. 새로고침·뒤로가기(토스가 브라우저를 통째로 되돌려 만든 실제 URL이라 재마운트가 흔하다), 502·타임아웃 뒤 사용자의 재시도, 결제창 2회 완주가 전부 같은 결과를 낸다. 그런데 이 경로는 호출마다 새 `order_id`를 만들어 위 '멱등 — 갱신 배치'의 두 방어선이 **하나도 걸리지 않았다**. 남은 방어는 "토스가 authKey 재사용을 거절해 준다"뿐이었는데, 그건 **결제사에 위임된 것**이고 결제창을 두 번 완주하면 authKey가 서로 달라 그마저 통하지 않는다. 실측 결과 confirm 2회에 **5,000원이 두 번 청구되고 둘 다 `done`**, 기간은 연장이 아니라 `now+1개월`로 **재설정**됐다(= 산 날이 사라진다).

그래서 `_is_duplicate_confirm`이 청구 전에 판정한다. **주문번호가 아니라 구독 상태**가 기준이다 — "이미 이 플랜을 사서 기간이 남아 있는가".

**한계**: 게이트와 청구 사이에 토스 HTTP가 있어 구독 행을 잠근 채 통과할 수 없다(잠금을 쥔 채 결제사를 기다리면 커넥션 풀이 마른다 — 바로 아래 규약). 따라서 **완전히 동시에 도착한** confirm 둘은 여전히 각자 청구할 수 있다. 실제 재호출 경로는 전부 순차(사람이 결제창을 두 번 완주하는 데 최소 수 초, 첫 청구는 토스 왕복 ~1초)라 이 게이트가 막는다. 완전한 방어가 필요해지면 멱등성 키 테이블이 다음 수순이다.

앱은 이 변경으로 **더 안전해질 뿐 계약은 그대로다** — 응답 스키마가 같고, 중복 confirm이 502 대신 200을 준다(앱은 200을 성공으로 그린다). `k-calAI-RN/app/billing/success.tsx`의 서버 상태 되묻기는 이중 방어로 남는다.

### 원장(`payments`)이 먼저다

청구 **전에** `ready` 행을 만들고 **커밋한 뒤** 토스를 부른다. 이유 두 가지:
1. 외부 HTTP 중 프로세스가 죽어도 "청구를 시도했다"는 사실이 남는다(감사 근거).
2. 트랜잭션을 연 채 결제사(최대 10초)를 기다리면 DB 커넥션·행 잠금이 붙잡혀 풀이 마른다 — SMS 연동에서 얻은 규약(20장)과 같다.

`fail_code`(결제사 코드)는 원장·로그 전용이고, `fail_reason`에는 **사용자용 한국어 메시지**를 넣는다 — 23장 계약상 `fail_reason`은 `GET /api/payments`로 사용자에게 나가기 때문이다.

### 상태 전이 (`user_subscriptions.status`)

```
                confirm 성공          cancel              기간 만료(해석)
   (lite) ──────────────────→ active ──────→ canceled ──────────→ 실효 lite
                                 │  ↑                                  ↑
                    갱신 실패 ↓  │  │ 갱신 성공(재시도 포함)          │
                              past_due ────────────────────────────────┘
                        (다음날 재시도, 최대 기간종료+3일)
```

- `canceled`는 **즉시 해지가 아니다.** `current_period_end`까지 유료를 유지한다 — 이미 받은 돈의 이용권을 회수하지 않는다.
- `past_due`는 유예다. **기간을 줄이지 않고** 다음날 재시도한다. 재시도는 `current_period_end + BILLING_RETRY_MAX_DAYS`(3일)까지만 — 만료된 카드를 영원히 재시도하면 이미 lite로 강등된 회원 때문에 결제사만 매일 두드리게 된다.
- 결제수단이 없는 유료 구독(데이터 이상)은 `past_due` + `next_billing_at=null`로 두고 만료에 맡긴다.

### 만료 강등 — 행을 바꾸지 않고 **읽을 때 해석**한다

`subscription_service.get_effective_plan()`이 유료 플랜인데 `current_period_end < now`면 **lite로 해석해서** 반환한다. `plan_code`를 lite로 덮어쓰지 않는 이유:

1. 갱신 배치가 무엇을 청구해야 할지 잃는다.
2. "이 회원은 Pro였다"는 이력이 사라진다.
3. 만료를 감지한 첫 **읽기** 요청이 쓰기 트랜잭션을 여는 부작용이 생긴다.

강등이 `get_user_plan` 한 곳에 있으므로 **비전 쿼터·그룹 정원·펫 한도가 전부 자동으로 만료를 존중**한다. `my_subscription_view`도 같은 실효 플랜을 쓴다 — 화면의 쿼터 표시가 402 판정과 어긋나면 안 된다.

> **`current_period_end`가 `null`인 유료 구독은 만료 개념이 없다**(강등하지 않는다). 결제 이전에 부여된 구독 — 즉 `POST /api/auth/kakao/signup`의 `plan_code` 선택 — 이 여기 해당한다. **이건 남은 구멍이다** (아래 '남은 과제' 1번).

### 갱신 배치는 `get_plan`을 쓴다 (`get_purchasable_plan`이 아니다)

판매 중단된(`is_active=false`) 플랜이라도 **이미 구독 중인 회원의 갱신은 계속돼야 한다** — 20장의 `get_plan`/`get_purchasable_plan` 구분 그대로다. 구매 경로(`checkout`·`confirm`)만 `get_purchasable_plan`을 쓴다.

기간 계산은 **달력 인식**(`billing_service.add_one_month`, stdlib `calendar.monthrange`)이다. `timedelta(days=30)`을 쓰면 결제 기념일이 매달 밀린다(30일씩 12번이면 5일 어긋남). 말일은 클램프한다 — 1/31 + 1개월 = 2/28(윤년 2/29). 외부 의존(`dateutil`)은 들이지 않는다.

갱신 기준 시각은 **기존 `current_period_end`**다(now가 아니다) — 재시도로 이틀 늦게 성공해도 기념일이 밀리지 않는다. 다만 배치가 오래 멈췄다 돌아온 경우를 대비해, 계산된 기간이 과거면 미래가 될 때까지 민다(재청구 루프 방지).

### `PUT /api/me/subscription`은 이제 **무료로만** 바꿀 수 있다

유료 플랜으로의 변경은 **400 "결제를 통해 업그레이드해주세요"**다. 이 경로에는 결제 검증이 없어, 열어 두면 누구나 Premium으로 바꿀 수 있었다 (20장이 남긴 과제였다). 업그레이드는 `POST /api/billing/confirm`(실제 청구)을 거친다.

무료 전환은 **즉시** 적용되고 남은 유료 기간을 포기하며, 청구 상태(`current_period_end`·`next_billing_at`)를 비운다 — 남겨 두면 갱신 배치가 이미 무료인 회원을 청구 대상으로 집어 든다. **기간을 유지한 채 자동갱신만 끄려면 `/api/billing/cancel`**이다 — 유료 구독자에게는 그쪽이 정답이므로, 앱의 요금제 화면은 유료 구독자에게 PUT lite가 아니라 cancel을 붙여야 한다.

### API

| 메서드 | 경로 | 역할 | 실패 |
|---|---|---|---|
| `POST` | `/api/billing/checkout` | 결제창 값 발급 `{plan_code}` → `{customer_key, client_key, plan_code, amount, order_name}` | 400(무료·없는 플랜) · 401 · 503(키 미설정) |
| `POST` | `/api/billing/confirm` | 카드 등록 + 최초 청구 `{auth_key, customer_key, plan_code}` → `MySubscriptionResponse` | 400 · 401 · **502**(결제사 오류) · 503 |
| `POST` | `/api/billing/cancel` | 자동갱신 해지 (바디 없음) → `MySubscriptionResponse` | 400(무료 회원) · 401 |

전부 Bearer 필수. **502는 "우리 서버가 아니라 결제사 쪽 실패"**라 503(미구성)·400(사용자 입력)과 구분한다.

`MySubscriptionResponse`에 4필드가 **추가**됐다 (기존 필드는 불변 — 앱 계약을 깨지 않는 추가다):

```jsonc
{
  "plan": { ... },              // **실효 플랜** — 만료된 유료 구독은 lite 로 보인다
  "vision_usage": { ... },
  "started_at": "...",
  "status": "active",           // active | canceled | past_due
  "current_period_end": null,   // 유료 기간 종료(해지해도 이때까지는 유료)
  "next_billing_at": null,      // 다음 자동청구(해지·무료면 null)
  "cancel_at_period_end": false
}
```

### 환경변수

| 변수 | 필수 | 설명 |
|---|:---:|---|
| `TOSS_SECRET_KEY` | production 필수 | **비밀값.** Basic `base64("{키}:")` 인증. 없으면 `APP_ENV=production` 기동 실패, 개발에서는 빌링 라우트가 503 |
| `TOSS_CLIENT_KEY` | production 필수 | 공개값. 결제창 SDK 초기화용으로 앱에 내려간다 |
| `TOSS_TIMEOUT_SECONDS` | 아니오 | 기본 10 |

> 운영 서버에 **테스트 키(`test_sk_`)를 넣어도 기동은 된다** — 스테이징이 `APP_ENV=production`을 쓰기 때문에 접두어로 막지 않았다. 실결제 전환 시 키 교체를 체크리스트에 둘 것.

### 테스트

`tests/test_billing_service.py` **33건**(2026-07-16 중복 confirm 방어 5건 추가 — confirm 2회에 청구 1회·기간 미재설정·토스 미호출 · 업그레이드는 청구 · `past_due` 재결제는 청구 · 만료 후 재결제는 청구 · 해지 후 재구독은 청구). **토스 API는 호출하지 않는다** — `toss_client`의 `issue_billing_key`·`charge_billing`·`ensure_configured`를 monkeypatch로 대체한다(실제 호출은 테스트 키라도 결제사 트래픽이고, 네트워크에 의존하면 회귀가 아니게 된다). 커버: checkout 검증(무료·없는 플랜·키 미설정·customerKey 재사용) · confirm 성공(빌링키 **암호문** 저장을 원문 컬럼 조회로 확인 · payment done · 구독 활성화 · 기간 +1개월 · 서버 결정 금액) · confirm 청구 실패(payment failed · 구독 미활성화) · 멱등(배치 2회 실행 · done 주문 재반영 거부) · cancel(기간 유지 · 다음청구 null) · 만료 강등(`get_user_plan`→lite, 행 보존) · PUT 유료 차단 · 배치(연장 · past_due 재시도 · 재시도 창 만료 · 해지 건 제외 · 한 건 실패가 배치를 죽이지 않음) · 말일 클램프.

기존 `tests/test_subscription_service.py`는 유료 플랜 부여를 `change_plan` → `_grant_paid_plan`(결제 성공 후 상태를 직접 구성)으로 바꿨다 — 유료 전환이 막혔기 때문이며, 각 테스트의 의도(한도·판매중단·다운그레이드)는 그대로다.

`tests/test_toss_client.py` 8건 (2026-07-16 추가). 어댑터 자체에 테스트가 없어 **빌링키 로그 유출이 살아남았던** 자리다(아래 실측). 여기서도 토스는 호출하지 않는다 — 연결 실패는 **닫힌 로컬 포트**(127.0.0.1:9)로 만들고(가짜 예외를 던지는 monkeypatch로는 "requests가 URL을 메시지에 담는다"는 전제 자체를 검증할 수 없다), 그 밖은 `requests.post`를 대체한다. 커버: 연결 실패 시 빌링키·시크릿 미유출 + 진단(action·예외 타입)은 남음 · `TossError.__cause__`가 **끊겨 있음**(체인을 남기면 상위가 트레이스백을 찍는 순간 URL이 다시 샌다) · URL을 담은 임의 예외 메시지 미기록 · 4xx는 결제사 코드만 로깅 + 사용자에겐 우리 문구 · 미지 코드 폴백(코드는 원장용으로 보존) · non-json 응답 · Basic `base64("{키}:")` 규격 · 키 미설정 시 `TossNotConfiguredError`.

### 실측 (2026-07-16, 로컬)

`venv/bin/python -m pytest` **108건 통과**(기존 80 + 신규 28). `import main` OK. openapi: 3라우트 계약 확인(`BillingConfirmRequest`에 금액 필드 없음, `MySubscriptionResponse`에 4필드 추가). curl 실측 — 무토큰 401 / 유료 checkout(키 미설정) **503** / 무료 플랜 checkout **400** / 없는 플랜 **400** / `PUT /me/subscription` premium **400 "결제를 통해 업그레이드해주세요"** / lite **200** / 무료 회원 cancel **400** / confirm(키 미설정) **503**(토스 미호출). production 기동 게이트: 키 없음·한쪽만 있음 모두 **기동 거부**, 둘 다 있으면 기동. 로그 유출 검사: 결제사 400 응답을 흉내낸 호출에서 `error_log.txt`에 남은 것은 `status=400 code=REJECT_CARD_COMPANY`뿐이고 **시크릿 키·빌링키는 0건**, 사용자 메시지에 결제사 원문 미포함.

> ⚠️ **위 로그 유출 검사는 400 분기만 봤고, 그 범위 밖에 실제 유출이 있었다** (2026-07-16 발견·수정). `charge_billing`은 토스 규격상 빌링키를 **URL 경로**에 싣는데(`/v1/billing/{billingKey}`), `requests`의 연결 계열 예외(ConnectionError → MaxRetryError, SSLError 등)는 **메시지에 URL을 통째로 담는다**. 이를 `{error!r}`로 찍던 `_post`의 `except requests.RequestException` 분기에서 빌링키가 평문으로 `error_log.txt`와 journald에 남았다 — `BillingKey.billing_key`를 AES-256-GCM으로 암호화해 둔 것이 무의미해지는 유출이다(빌링키 하나면 그 회원 카드를 재청구할 수 있다). read timeout은 URL을 담지 않아 눈에 띄지 않았다.
>
> 수정: 예외 **타입 이름만** 로깅하고(`type(error).__name__` — action과 함께면 진단에 충분하다), `raise ... from None`으로 원인 체인을 끊는다(체인을 남기면 상위의 `logger.exception`·미처리 예외 경로로 같은 URL이 다시 샌다). `tests/test_toss_client.py`가 닫힌 포트로 이 속성을 건다 — 수정을 되돌리면 3건이 실패하는 것으로 유효성을 확인했다. 카나리아 빌링키가 로그에 0건.

### 재실측 (2026-07-16, 로컬 — 중복 confirm 방어 후)

`venv/bin/python -m pytest` **121건 통과**(108 + toss_client 8 + 중복 confirm 5). `import main` OK. 두 수정 모두 **테스트를 되돌려 유효성을 확인**했다 — 로그 유출 수정을 되돌리면 3건, 중복 게이트를 무력화하면 1건이 실패한다(로그에 `confirm ok`가 두 번 찍힌다).

curl 실측(중복 confirm): 구독을 `pro`·`active`·기간 한 달 남김으로 두고 소비된 authKey로 `POST /api/billing/confirm` → **200**(이전 502) + 현재 구독 반환, `payments` 신규 행 **0건**(= 청구 없음), 토스 미호출(키 미설정 환경인데도 200 — 게이트가 `issue_billing_key` 앞에서 걸러서 `ensure_configured`에 닿지 않는다).

### 남은 과제

1. ~~**가입 시 유료 `plan_code` 선택이 결제 없이 그대로 부여된다** (`POST /api/auth/kakao/signup`). `current_period_end`가 null이라 만료 강등도 비켜간다 — 즉 **무료로 Premium을 얻는 경로가 남아 있다.**~~ **해소** — `subscription_service.create_subscription`이 `plan.price_krw > 0`이면 lite로 강등한다(유료 선택은 '의사표시'로만 받고, 400으로 막지 않는 이유는 가입 자체가 실패하면 서비스에 들어오지도 못하기 때문). 유료 부여 경로는 `POST /api/billing/confirm` 하나뿐이다.
2. ~~**웹훅 미구현.** 토스 결제 상태 변경(취소·매입 실패)을 서버가 알 수 없다. 현재는 우리가 부른 청구의 응답만 원장에 반영한다.~~ **해소** (2026-07-26, **29장**) — `POST /api/billing/webhook`. 단 토스 상점관리자에 URL을 등록해야 동작한다.
3. **부분 환불·비례 배분(proration) 없음.** 업그레이드는 새 기간 1개월 전액 청구다.
4. ~~**앱 화면 미구현** — `k-calAI-RN`에 `/api/billing/*` 소비처가 없다(결제창 SDK 연동 포함).~~ **구현됨** — `app/plan.tsx`·`app/billing/`·`app/payments/` + `services/billing-api.ts`. 실결제 end-to-end는 아직 사람이 확인하지 않았다.
5. 결제 실패 알림(푸시·메일)이 없다 — `past_due` 회원이 카드 교체 시점을 알 방법이 없다. **알림 채널 자체가 없어** 이것만 따로 붙일 수 없다.
6. ~~**갱신 배치가 cron에 등록되어 있지 않다** (2026-07-26 운영 실측). `scripts/charge_due_subscriptions.py`가 존재할 뿐 **아무도 부르지 않는다.**~~ **해소** (2026-07-26) — `deploy/kcalai.cron` → `/etc/cron.d/kcalai`(갱신 UTC 19:00 · 정리 UTC 20:00), `provision.sh` 7단계가 재구축 때도 설치한다. **cron이 실제로 실행하는 것까지 실측**했다(임시 항목으로 당겨 실행 → `due=0 charged=0`, `task-logs/cron_billing.log`에 기록). `deploy/DEPLOY.md` §6.

---

## 28. 하루 질환 축 누적 — 홈의 "오늘의 영양" (2026-07-23 확정 — 리비전 0023)

### 왜

경고(16장)는 **기록 확정 직전 그 순간**에만 보인다. 저장하면 사라져서, 만성질환자가 "오늘 나트륨 얼마나 먹었지"를 볼 화면이 없었다. 홈은 칼로리 링과 끼니 카드뿐이라 일반 다이어트 앱과 구조가 같았다 — 정작 대상 사용자에게 중요한 숫자가 홈에 없다는 뜻이다 (`PRODUCT_STRATEGY.md` §1).

### 계약 — `GET /api/me/summary` += `nutrients`

```jsonc
"nutrients": {                    // 해당 질환이 없으면 null (앱은 카드를 그리지 않는다)
  "axes": [
    {
      "nutrient": "sodium",       // sodium | potassium | phosphorus
      "label": "나트륨",
      "consumed_mg": 1200.5,
      "limit_mg": 2000,           // **나트륨에만 있다.** null 이면 게이지 없이 수치만
      "reference_mg": null,       // 상한이 아닌 실무 참고치(투석 칼륨·인). 게이지로 쓰지 않는다
      "basis": "고혈압 기준 하루 2,000 mg · 대한고혈압학회 진료지침 2026 권고 21",
      "measured_items": 2         // 이 축의 실측을 찾은 항목 수
    }
  ],
  "total_items": 2,
  "notice": "…"                   // 추정치라는 사실 + (참고치를 노출하면) 지침 권고가 아니라는 고지
}
```

기존 필드는 그대로다. 옛 앱은 `nutrients`를 무시하면 그만이다.

**민감정보 동의가 ACTIVE 가 아니면 `nutrients`는 null 이다** (2026-09-13). 질병·병기를 읽지 않으니 축이 없다 — 라우트는 칼로리 요약 때문에 막지 않고 `day_nutrition`이 거른다 (7장 "읽기도 동의 상태를 따른다").

### 판단 세 가지 (근거에서 온 것이라 임의로 바꾸지 않는다)

**① 나트륨만 상한을 갖는다.** KDIGO 2024는 CKD 전반에 1일 2 g 미만(소금 5 g)을 권고하고(2C), 투석은 KSN2 기준 3,000 mg으로 완화된다. 반면 **KDOQI 2020은 칼륨·인을 혈청 수치 기반 개인화로 두고 하루 mg 상한을 권고하지 않는다.** KDIGO 2024는 한 발 더 나아가 보편적 칼륨 제한에서 물러섰다(가공식품의 칼륨은 줄이되 과일·채소는 제한하지 말 것). 그래서 칼륨·인에는 `limit_mg`를 만들지 않는다 — 없는 기준을 만들어내는 셈이 된다.

**`basis`에는 출처가 같은 줄에 붙는다** (2026-09-13, KCAL-15) — 앱·리포트는 이 문자열을 그대로 쓰므로 출처를 따로 조립하지 않는다. 문자열 형식이 바뀌는 것은 계약 변경이 아니다(자유 텍스트).

**② 병기를 모르면 나트륨 상한도 만들지 않는다.** 비투석 2,000과 투석 3,000 중 하나를 임의로 고르면 한쪽에게는 반드시 틀린 기준이다(투석 환자에겐 과잉 제한, 비투석 환자에겐 느슨). 대신 `basis`에 범위를 알리고 병기 입력을 유도한다. 여러 질환이 겹치면 **더 엄격한 쪽**을 쓴다(투석 3,000 + 고혈압 2,000 → 2,000).

**③ 못 센 항목 수를 숨기지 않는다.** 실측이 없는 음식은 합계에서 빠져 실제보다 적게 보인다. `measured_items` < `total_items`면 앱이 "기록 N개 중 M개 음식의 실측만 반영됐어요"라고 밝힌다. 감추면 커버리지 구멍이 "적게 먹었다"로 읽힌다 — `PRODUCT_STRATEGY.md` §5-2의 curated 결측 사건과 같은 종류의 실수다.

### 구현

- `services/day_nutrition.py`. 실측 조회는 **경고와 같은 규약**(`nutrition_service.measured_nutrition_for` — 정확·공백무시 일치만)을 쓴다. 두 곳이 다르게 찾으면 "경고는 떴는데 합계에는 안 잡히는" 음식이 생긴다.
- 영양소는 `meal_items`에 저장하지 않는다(kcal만). 조회 때 `food_label`로 실측 행을 찾아 `serving_ratio`를 곱한다 — DB 값이 보정되면 과거 합계도 따라 바뀌지만, 이 수치는 참고용 안내라 그 편이 낫다고 판단했다.
- 하루 경계는 끼니 조회와 같은 **UTC 자정**이다.
- 당뇨는 `dietary_tags`에 나트륨이 없지만 1일 상한이 지침에 있어(KDA2025 권고 9 — 2,300 mg) 축을 준다. 태그가 아니라 근거를 따른다.
- 테스트: `tests/test_day_nutrition.py` 11건.

### 리비전 0023 — `user_health_profiles.ckd_stage`

`nondialysis` / `hemodialysis` / `peritoneal`, 미입력은 NULL. **암호화하지 않는다** — 조회 시 기준선을 고르는 기능 키라 condition·allergen을 평문으로 둔 판단과 같다(0013의 범위 정정 이력).

- `GET·PUT /api/me/health-profile` += `ckd_stage`. ⚠️ 이 PUT은 **전체 교체**라 병기만 바꿀 때도 혈액형·Rh를 함께 보내야 한다.
- `GET /api/meta/options` += `ckd_stages` (참조 테이블이 아니라 지침에서 온 고정 3종이지만, 라벨은 서버가 정한다 — 앱이 의학 용어를 임의로 쓰지 않게).
- **단백질 개인 목표(g/kg) 산출은 여전히 하지 않는다** (`CKD_NUTRITION.md` §4 유지). 병기는 나트륨 기준선과 칼륨·인 참고치 노출에만 쓴다.

---

## 29. 토스 웹훅 — 바깥에서 일어난 상태 변화 동기화 (2026-07-26 확정 — 신규 테이블 없음)

### 왜

24장까지의 원장은 **우리가 부른 청구의 응답만** 반영했다. 그래서 두 가지가 새어 나갔다.

1. **상점관리자에서 손으로 취소한 결제가 원장에 남지 않는다.** 환불 규정을 약관에 쓰려면 이행 수단과 **기록**이 함께 있어야 하는데(`LEGAL_COMPLIANCE.md` §2), "환불했다"를 증명할 자리가 비어 있었다. 그래서 지금까지는 "환불은 반드시 `scripts/refund_payment.py`로"라는 절차적 제약을 걸어 두고 있었다.
2. **돈은 나갔는데 기록은 실패인 상태.** 청구 HTTP 응답을 받기 전에 타임아웃·프로세스 종료가 나면 토스에는 승인이, 우리에겐 `failed`가 남는다. 사용자는 결제하고도 무료 회원이다.

웹훅은 이 둘을 **바깥에서 알려 주는 유일한 경로**다.

### 검증 — 본문에는 서명이 없다

토스의 `tosspayments-webhook-signature` 헤더는 **지급대행(`payout.changed`)·셀러(`seller.changed`) 이벤트에만** 붙는다(공식 문서 「웹훅 이벤트」). 결제 웹훅(`PAYMENT_STATUS_CHANGED`·`CANCEL_STATUS_CHANGED`)에는 서명이 없다. 즉 **본문만 보고 원장을 고치면 누구나 "그 결제 취소됐다"고 우리 서버에 알릴 수 있다.**

그래서 규약을 뒤집었다 — **웹훅은 알림일 뿐이고, 사실은 우리가 확인한다.**

| 무엇을 | 어디서 |
|---|---|
| `orderId` | 웹훅 본문 (이것만 읽는다) |
| 상태·금액·승인시각·취소사유 | **`GET /v1/payments/orders/{orderId}`** — 우리 시크릿 키로 인증한 조회 |

`paymentKey`가 아니라 `orderId`로 조회하는 이유: `orderId`는 **우리가 만들어 원장에 갖고 있는 값**이라, 외부에서 받은 식별자를 믿지 않고도 조회할 수 있다.

**모르는 주문이면 토스를 부르지 않는다.** 원장에 없는 `order_id`는 조회 없이 즉시 무시한다 — 이게 없으면 임의의 주문번호를 던지는 것만으로 우리가 결제사 API를 대신 두드리게 만들 수 있다(증폭).

### 계약 — 상태코드가 곧 재전송 정책이다

```
POST /api/billing/webhook      (무인증 — 토스가 우리 Bearer 토큰을 가질 수 없다)
요청:  {"eventType": "...", "createdAt": "...", "data": {"orderId": "...", ...}}
응답:  {"received": true}
```

토스는 **200이 아니면 최대 7회, 3일 19시간에 걸쳐 재전송**한다(1분→4분→16분→…→4096분). 이걸 이용한다.

| 상황 | 코드 | 이유 |
|---|:---:|---|
| 처리했다 / 처리할 것이 없다(모르는 주문·모르는 이벤트·`orderId` 없음) | **200** | 재전송해도 결과가 같다 |
| 토스가 그 주문을 모른다 (`404 NOT_FOUND_PAYMENT`) | **200** | 〃 — 답이 달라질 수 없는 실패다 |
| 토스 조회 실패(통신·결제사 오류) | **502** | **아직 판단하지 못했다.** 흘리면 원장이 영영 어긋난다 |
| 토스 키 미설정 | **503** | 〃 (장애가 아니라 미구성) |

**실패를 두 갈래로 나누는 것이 이 표의 핵심이다.** "재시도하면 달라질 수 있는 실패"(통신·장애)만 재전송을 받고, "몇 번을 물어도 같은 답"(404)은 200으로 닫는다. 404를 502로 두면 무의미한 재전송을 7번 받는다 — 2026-07-26 실측에서 실제로 이 경로를 밟고 고쳤다. 이때 원장은 **건드리지 않는다**: 토스가 모른다는 것은 "승인된 적 없다"는 뜻이지만, 그 판정을 웹훅 경로에서 확정할 근거는 아니다.

요청 스키마(`TossWebhookEvent`)는 **모든 필드가 선택값**이다. 모르는 모양이 와도 422로 거절하지 않는다 — 거절하면 같은 실패를 7번 더 받을 뿐이다.

응답에 **처리 결과를 싣지 않는다.** 존재하지 않는 주문과 방금 취소된 주문의 응답이 구별되면, 무인증 호출자가 주문번호의 존재 여부를 떠볼 수 있다(다른 라우트의 404 존재 은닉과 같은 규칙).

### 동기화 규칙 (`billing_service.sync_payment_from_toss`)

| 토스 status | 원장 | 구독 |
|---|---|---|
| `CANCELED` · `PARTIAL_CANCELED` | `canceled` + `canceled_at`·`refunded_amount`·`refund_reason` | **건드리지 않는다** |
| `DONE` (원장이 done이 아닐 때) | `done` 승격 + `payment_key`·`method`·`approved_at` | 아직 반영 전이면 **활성화** |
| `ABORTED` · `EXPIRED` | `failed` + `fail_code` = 토스 status | — |
| `READY` · `IN_PROGRESS` · `WAITING_FOR_DEPOSIT` | 그대로 | — |

**취소가 구독을 회수하지 않는 이유**는 `refund_payment`와 같다 — 환불과 이용권 회수는 다른 판단이라, 필요하면 운영자가 `cancel_billing`을 따로 부른다.

**`DONE` 승격이 구독까지 살리는 이유**: 원장만 고치면 사용자는 돈을 내고도 무료로 남는다. 이미 반영됐는지는 confirm과 **같은 게이트**(`_is_duplicate_confirm` — 같은 플랜 + `active` + 기간 남음)로 판정해, 재전송이 기간을 두 번 늘리지 못하게 한다. 탈퇴로 익명화된 원장(`user_id`=NULL)은 붙일 구독이 없어 기록만 바로잡는다. 이 복구는 **ERROR 로그에 남긴다** — 우리가 놓친 승인이라, 조용히 지나가면 청구 경로의 타임아웃 빈도를 알 길이 없다.

**부분 취소 금액은 `cancels` 배열을 더하지 않고 `totalAmount - balanceAmount`로 얻는다.** 잔액은 토스가 관리하는 값이라 부분 취소가 여러 번이어도 누계가 어긋나지 않는다. 원장의 `amount`(원래 받은 금액)는 그대로 두고 `refunded_amount`만 채운다.

### 다루지 않는 것

- **`BILLING_DELETED`(빌링키 삭제)** — 빌링키를 AES-GCM 암호문으로 저장해 평문 역조회가 안 된다(해시 컬럼을 새로 두면 가능하지만 마이그레이션이 붙는다). 그리고 삭제된 키는 **다음 갱신에서 청구 실패 → `past_due` → 재시도 창 만료**로 스스로 드러난다. 즉 방치해도 자연 복구되는 종류라, 화이트리스트에서 뺐다.
- **가상계좌·간편결제 이벤트** — 자동결제(카드 빌링) 단일 수단이라 해당 없다.

### 운영 설정 (코드로 되지 않는 것)

토스 **상점관리자 → 개발자센터 → 웹훅**에서 URL을 등록해야 알림이 온다. 등록하지 않으면 이 라우트는 영원히 호출되지 않는다.

```
https://api.kcalai.link/api/billing/webhook
이벤트: PAYMENT_STATUS_CHANGED · CANCEL_STATUS_CHANGED
```

> ⚠️ 토스는 **10초 이내 200**을 기대하는데 우리 조회 타임아웃은 `TOSS_TIMEOUT_SECONDS`(기본 10)다. 초과하면 토스가 재전송하고 그때 반영되므로 유실은 없지만, 타임아웃을 늘릴 때는 이 상한을 넘기지 않는 편이 낫다.

### 테스트

`tests/test_billing_webhook.py` **21건**. 토스는 호출하지 않는다(`get_payment_by_order_id`를 monkeypatch).

핵심은 `test_forged_cancel_does_not_touch_ledger` — 본문이 "취소"라고 해도 조회가 `DONE`이면 원장이 그대로다. 사실 이 속성은 시그니처가 이미 보장한다(`sync_payment_from_toss(db, order_id)`는 본문의 상태를 **받을 수 없다**). 커버: 모르는 주문에 토스 미호출 · 취소 반영 · 부분 취소 잔액 기준 · 재전송 멱등 · 취소가 구독을 회수하지 않음 · `failed`→`done` 복구 + 구독 활성화 · 활성 구독 기간 미연장 · 익명 원장 · `ABORTED`/`EXPIRED` 마감 · `done`을 뒤집지 못함 · 진행 중 무시 · 404는 200으로 닫힘 · 라우트 200/502/503 · 모르는 본문이 422가 아님 · 응답이 결과를 감춤.

### 실측 (2026-07-26, 로컬)

`venv/bin/python -m pytest` **333건 통과**(기존 312 + 21). `import main` OK, openapi 라우트 **50개**(`/api/billing/webhook` 추가, security 없음 = 무인증).

**방어 유효성은 되돌려 확인했다** — 원장 확인보다 토스 조회를 먼저 하도록 순서를 뒤집으면 2건이 실패한다(`test_unknown_order_does_not_call_toss`·`test_webhook_response_hides_result`).

curl 실측(별도 포트 8099, 로컬 `.env`에 토스 **테스트 키**가 있는 상태):

| 보낸 것 | 결과 |
|---|---|
| 모르는 주문 · 모르는 이벤트 · `orderId` 없음 · `{"hello":"world"}` · `{}` | 전부 **200** `{"received":true}`, 토스 미호출 |
| 무토큰 (대조: `POST /api/billing/cancel`) | 웹훅 **200** vs cancel **401** — 무인증 라우트 확인 |
| 원장에 있는 주문(토스엔 없음) | 조회가 실제로 나가 **404 `NOT_FOUND_PAYMENT`** → **200**으로 닫힘, 원장 `ready` 불변 |

이 실측이 세 가지를 동시에 확인해 준다: **Basic 인증 규격이 맞다**(인증이 통과해 404까지 갔다), **로그에 시크릿 키가 남지 않는다**(남은 것은 `code=NOT_FOUND_PAYMENT`뿐), **위조 본문이 원장을 바꾸지 못한다**(취소를 주장했지만 `status=ready` 그대로).

### 24장 남은 과제와의 관계

24장 남은 과제 2번(**웹훅 미구현**)이 이 장으로 해소됐다. 1·3·4·5번(가입 시 유료 플랜 무상 부여, proration, 앱 화면, 결제 실패 알림)은 그대로 남아 있다.

---

## 30. 인앱결제(IAP) — 스토어 출시를 위한 설계 (2026-07-26 작성 — **착수 전 설계이며 확정 사양이 아니다**)

> 이 장은 구현되지 않았다. 스토어 출시를 하기로 정한 뒤(2026-07-26) 무엇을 해야 하는지 조사·정리한 것이다. 착수할 때 이 장을 확정 사양으로 승격한다.

### 왜 — 지금 설계는 심사에서 걸린다

앱은 네이티브에서 결제를 막고 **"결제는 웹에서 진행해주세요"** 를 띄운다(`k-calAI-RN/services/toss-sdk.ts`). 이것이 정확히 anti-steering 위반이다:

> **3.1.3** Apps in this section **cannot, within the app, encourage users to use a purchasing method other than in-app purchase**, except for apps on the **United States storefront**

미국 스토어만 예외이고 한국은 아니다. 그리고 웹 구독을 앱에서 쓰게 하는 근거 조항은 **조건부**다:

> **3.1.3(b) Multiplatform Services:** Apps that operate across multiple platforms may allow users to access content, subscriptions, or features they have acquired ... on other platforms or your web site, **provided those items are also available as in-app purchases within the app.**

즉 **"웹에서만 판다"는 성립하지 않는다.** 앱에도 파는 수단이 있어야 웹 구독의 앱 내 사용이 허용된다. 그리고 우리 유료 플랜은 앱 기능(비전 쿼터·그룹 인원·펫 수)을 푸는 것이라 3.1.1의 정면 대상이다:

> **3.1.1** If you want to unlock features or functionality within your app, (by way of example: **subscriptions**, ... access to premium content ...), **you must use in-app purchase.**

> ### ⚠️ 2026-08-03 결정 변경 — **A안 → C안 (IAP 단독)**
>
> **토스 자동결제(빌링) 계약에 초기비용 약 33만원이 든다는 것을 확인**하고(사용자 확인,
> 정확한 항목·조건은 토스 1544-7772 문의 필요), **웹 결제를 접고 IAP만 간다**로 바꿨다.
>
> **손익 계산이 명확하다.** Pro 5,000원 기준 건당 수령액은 토스(수수료 ~3%) 약 4,850원,
> IAP 15%(Apple 소규모 사업자 프로그램 · Google Play 연매출 100만 달러 이하) 4,250원 —
> 차이 약 600원이다. **33만원을 회수하려면 유료 구독 550건**, 즉 46명이 1년을 유지해야 한다.
> **현재 유료 사용자 0명**인 상태에서 낼 선투자가 아니다.
>
> **심사 관점에서는 오히려 단순해진다.** A안이 웹 토스를 유지한 것은 3.1.3(b)를 만족시키기
> 위해서였는데, **웹 결제 자체가 없어지면 그 조항이 무관해진다.** 남는 일은
> `toss-sdk.ts`의 "결제는 웹에서 진행해주세요" 문구를 지우는 것뿐이다.
>
> **버리지 않는 것** — 토스 코드는 **지우지 않는다**:
> - `payments` 원장은 전자상거래법상 **5년 보존 의무**가 있다
> - `scripts/refund_payment.py`·환불 웹훅(29장)은 **기존 결제의 환불 이행 수단**이다
> - `charge_due_subscriptions` cron은 유지하되, 아래 `provider='toss'` 조건이 있으면 대상 0건으로 안전하게 돈다
>
> 바꾸는 것은 **신규 결제 경로를 닫는 것**뿐이다 — `POST /api/billing/checkout`·`confirm`을
> 비활성화하고 웹 요금제 화면에서 구독 버튼을 내린다.
>
> **웹의 위치가 바뀐다.** 웹은 이제 **무료 이용·기록 조회·진료 리포트 인쇄** 용도이고
> 결제는 앱에서만 한다. ⚠️ 스토어 심사를 통과할 때까지 **유료 결제 경로가 0**이라는 뜻이며,
> 이는 감수한 트레이드오프다(현재 유료 사용자 0명).
>
> **2026-08-03 추가 결정 — 첫 출시는 결제 없이 낸다.**
>
> Play Billing 8 마감(8/31)은 **Billing Library 를 쓰는 앱**에만 걸린다. IAP 를 아직 넣지
> 않았고 웹 결제도 접었으므로, **결제 없는 무료 앱으로 먼저 출시하면 이 마감과 무관하다.**
> 나중에 IAP 를 붙일 때 그때의 최신 Billing 을 쓰면 된다. (연장 신청은 Play Console 을 통해
> 하는 것이라 개발자 계정이 없으면 신청할 방법도 없다 — 지금은 신청 대상이 아니다.)
>
> 순서상으로도 이쪽이 낫다: 의료 앱 심사(1.4.1)와 결제 심사를 **동시에** 통과하려 하면
> 리젝 사유가 두 배가 되고 원인 분리도 어렵다. 그리고 지금 가장 부족한 것은 결제가 아니라
> **외부 사용자 검증**이다(`PRODUCT_STRATEGY.md` §8 — "실제 환자 5명이 2주를 버티는지").
> 유료 사용자가 0명이라 잃는 것도 없다.
>
> **정리한 것 (2026-08-03)**: 앱에서 다른 결제수단을 가리키는 문구를 전부 제거했다 —
> `app/plan.tsx`·`app/billing/fail.tsx`의 "결제는 웹에서 진행해주세요" → "앱 내 구독은
> 준비 중이에요", `services/toss-sdk.ts`의 내부 방어 메시지도 같은 이유로 교체.
> 3.1.3 이 금지하는 것은 앱 안에서 **IAP 아닌 결제수단을 권유**하는 행위이므로,
> "준비 중"이라는 사실만 남기고 어디서 살 수 있는지는 말하지 않는다.

> **⏰ IAP 를 넣는 시점에는 마감이 걸린다** — 아래 'Google Play Billing 8' 절.
> 그리고 그 앞에 **더 급한 선행 조건**이 있다: `eas.json`이 없다 = **스탠드얼론 빌드를 한 번도
> 한 적이 없다.** IAP 이전에 **네이티브 앱이 동작하는지부터** 확인해야 한다(앱 알려진 문제 9 —
> Expo Go에서 카카오 로그인이 되지 않아 실기기 검증이 미완료다).

### (구) 채택안 — A안 (웹=토스 유지 · 앱=IAP 추가)

검토한 대안은 **한국 특례**(StoreKit External Purchase Entitlement)였다. 토스는 Apple 사전 승인 PSP 목록에 있어(KCP·Inicis·Toss·NICE) 쓸 수는 있지만 채택하지 않았다:

| | A안 (IAP) | B안 (한국 특례) |
|---|---|---|
| Apple 수수료 | 30% (구독 2년차 15%) | **26%** |
| 배포 | 전 세계 | **한국 전용 별도 바이너리**, 스토어 노출도 한국으로 제한 |
| 앱 내 결제 UI | StoreKit | **네이티브 필수 — 웹뷰 금지** (지금의 토스 웹 SDK 재사용 불가) |
| 의무 | 없음 | Apple 고지 모달 강제 · **월간 매출 보고**(회계월 종료 후 15일 내) · 환불·문의 전담 |
| IAP 병용 | — | **불가** |

4%p를 아끼려고 별도 바이너리와 월간 보고 의무를 지는 것은 초기 서비스에 맞지 않고, **웹뷰 금지 조항 때문에 어차피 네이티브 결제를 새로 만들어야 한다** — 새로 만드는 양이 같은데 부담만 크다.

### 시한 — Google Play Billing 8 (2026-08-31)

Android는 **2026-08-31까지 모든 신규 앱·업데이트가 Billing Library 8 이상**을 써야 한다(연장 신청 시 2026-11-01). 이것이 이 작업의 실질적 마감이다.

라이브러리 선택도 여기서 갈린다 — **`expo-in-app-purchases`는 사용하지 않는다.** 3년째 릴리스가 없고 Billing v4를 쓰는데, 그 버전은 Play Console이 이미 거부한다. 후보는 `expo-iap`(Expo Module, OpenIAP 규격)와 `react-native-iap`(Nitro Modules)이며, 우리는 Expo라 **`expo-iap`가 1순위**다.

### 서버 설계

#### 검증은 영수증이 아니라 **서버 API 조회**다

Apple의 `verifyReceipt`는 **deprecated**다. 지금 방식은 **App Store Server API**로, ES256 JWT로 우리를 인증하고 Apple이 서명한 JWS 트랜잭션을 받는다(`GET /inApps/v1/transactions/{transactionId}`·`/subscriptions/{transactionId}`). Google은 Play Developer API(`purchases.subscriptionsv2.get`)다.

**이것은 우리가 29장에서 이미 세운 규약과 같은 모양이다** — 클라이언트가 준 것을 믿지 않고, 우리 자격증명으로 스토어에 다시 물어본다. 앱이 보낸 `transactionId`/`purchaseToken`은 **조회 키**일 뿐이고 구독 상태·만료는 스토어 응답만 쓴다.

#### 갱신 알림도 웹훅이다 — 29장 규약을 그대로 쓴다

| | 알림 | 우리 대응 |
|---|---|---|
| Apple | **App Store Server Notifications V2** | 서명 검증 후에도 **재조회**로 확정 |
| Google | **Real-time Developer Notifications** (Pub/Sub) | 〃 |
| 토스 | `POST /api/billing/webhook` (29장) | 〃 |

Apple/Google 알림은 토스와 달리 **서명이 있다**(Apple은 JWS, Google은 Pub/Sub 인증). 그래도 재조회 규약은 유지한다 — 서명 검증은 "누가 보냈나"를 말할 뿐 "지금 상태가 무엇인가"를 말하지 않는다.

#### 스키마 변경 (리비전 미정)

**`user_subscriptions.provider`** — `toss` | `appstore` | `play`. **이 컬럼이 없으면 사고가 난다:**

`charge_due_subscriptions`는 지금 `next_billing_at <= now`인 **모든** 구독을 청구한다. IAP 구독은 스토어가 자동 갱신하므로 우리가 청구하면 안 되는데, 빌링키가 없어 `past_due`로 떨어지고 3일 뒤 포기한다 — **결제는 정상인데 우리가 멋대로 연체 처리**하는 셈이다. 그래서 배치 쿼리에 **`provider = 'toss'`** 조건을 반드시 넣는다.

| 필드 | 토스 | IAP |
|---|---|---|
| `next_billing_at` | 다음 청구 예정 | **NULL** — 우리가 청구하지 않는다 |
| `current_period_end` | 우리가 계산 | **스토어가 알려준 만료 시각** |
| `cancel_at_period_end` | 우리 DB 상태 변경 | 스토어에서 해지 → 알림으로 반영 |

**`payments.provider`** + **`payments.external_id`** — IAP는 `order_id`가 없다(Apple `transactionId`, Google `purchaseToken`). `order_id` UNIQUE는 토스 전용 멱등 장치이므로, IAP는 `external_id`에 UNIQUE를 걸어 같은 역할을 시킨다.

#### 이중 구독 — 막을 수 없고, 막지 않는다

한 사람이 웹(토스)에서 사고 앱(IAP)에서 또 살 수 있다. 스토어 구매는 우리 서버를 거치지 않고 진행되므로 **결제 시점에 막을 방법이 없다.** 그래서:

1. **앱이 구매 버튼을 그리지 않는다** — 서버가 이미 활성 구독을 알려주므로 UI에서 1차 차단
2. 그럼에도 결제가 들어오면 **기간을 이어붙인다**(현재 기간 종료 뒤에 붙임). 환불로 되돌리는 것보다 사용자 손해가 없다
3. 단 `provider`가 바뀌는 전환이므로 **원장에 두 건이 남는다** — 정산 때 구분되도록 `provider`를 반드시 기록한다

### 앱 변경

1. **`toss-sdk.ts`의 `NOT_WEB_MESSAGE`("결제는 웹에서 진행해주세요")를 제거한다.** 이 문구 자체가 위반이다.
2. 네이티브: `expo-iap`로 상품 조회·구매 → `transactionId`/`purchaseToken`을 서버에 보내 검증 → 구독 상태를 서버에서 다시 읽는다.
3. 웹: 지금의 토스 흐름 유지.
4. **가격 정합성** — `plans.price_krw`와 스토어 상품 가격이 어긋나면 사용자가 다른 금액을 본다. 스토어 콘솔에 상품을 만들고 `plans`에 상품 ID를 매핑하는 참조가 필요하다(테이블 추가 여부는 착수 시 결정).

### 착수 전에 정해야 할 것

1. **상품 구성** — Pro/Premium을 스토어 상품으로 각각 만들 것인가, 기간(월/연)을 늘릴 것인가. 연 구독은 지금 없다.
2. ~~**가격** — 스토어 수수료를 흡수할 것인가, 앱 가격을 웹보다 높일 것인가~~ → **C안에서 해소.** 웹에 파는 가격이 없으므로 비교 대상이 사라졌다. `plans.price_krw`를 스토어 상품 가격과 맞추기만 하면 된다.
3. ~~**기존 웹 구독자 처리**~~ → **해당 없음** (유료 구독자 0명). 다만 향후 생기면 3.1.3(b)로 유지 가능.
4. **Google Play의 자체 결제 옵션** — 2026-06-30부터 미국·영국·EEA에서 외부 결제가 열렸으나 **한국은 대상이 아니다.** 재확인 후 판단.
5. **소규모 사업자 프로그램 신청** (C안 추가) — Apple **App Store Small Business Program**은 **신청해야** 15%가 적용된다(자동 아님). Google Play는 연매출 100만 달러까지 15%가 자동 적용. **신청을 빠뜨리면 30%를 낸다** — 위 손익 계산이 무너진다.

### C안 실행 순서 (2026-08-03) — IAP보다 먼저 할 것이 있다

| # | 작업 | 왜 이 순서인가 |
|:-:|---|---|
| 1 | **개발자 계정 등록** (Apple $99/년 · Google $25 1회) | 사업자 정보가 필요했는데 이제 있다. 스토어 상품 등록의 전제 |
| 2 | **EAS Build 설정 + 실기기 스탠드얼론 빌드** | `eas.json`이 **없다**. 빌드가 되는지부터 모른다 |
| 3 | **네이티브 카카오 로그인 검증** | 앱 알려진 문제 9 — Expo Go는 스킴이 `exp://`라 동작하지 않아 **한 번도 확인되지 않았다.** 로그인이 안 되면 IAP는 의미가 없다 |
| 4 | **결제 경로 전환** — 웹 구독 버튼 내림 + `checkout`·`confirm` 비활성 | 신규 토스 결제를 닫는다. 원장·환불 경로는 유지 |
| 5 | **`expo-iap` 연동 + 서버 검증** | 위 스키마 변경(`provider`·`external_id`)과 함께 |
| 6 | 스토어 상품 등록 · 심사 제출 | 심사 기간이 마감에 포함된다 |

**2·3번이 진짜 리스크다.** 웹으로만 개발해 온 앱이라 네이티브 경로가 검증된 적이 없다.
IAP는 그 위에 얹는 것이라, 2·3이 막히면 4~6은 시작도 못 한다.

### 관련 문서

- 심사 대응 전반은 `docs/LEGAL_COMPLIANCE.md` §6(스토어 출시 요건)에 정리한다.
- 웹훅 규약은 29장이 정본이다 — IAP 알림도 같은 규약을 쓴다.

---

## 31. 진료 일정 — 케어 루프의 시작과 끝 (2026-08-19 확정 — 리비전 0028 `care_visits`)

이 앱의 완결은 "예약"이 아니라 **진료와 진료 사이 한 바퀴**다(`CARE_LOOP.md` §1). 그런데
그 바퀴가 언제 시작해 언제 끝나는지를 앱이 몰랐다 — §9의 열린 결정 4번("3개월 주기를 앱이
알 수 있는가")이 그것이고, 이 리비전이 그 답이다.

진료일을 알면 세 가지가 생긴다: **리포트를 언제 뽑아야 하는지**, **오늘 기록해야 할 이유**,
그리고 기간을 무엇으로 끊어야 하는지.

### 계약

| 메서드 | 경로 | 요청 | 응답 |
|---|---|---|---|
| `GET` | `/api/me/next-visit` | — | `{ scheduled_on: date\|null, outcome: str\|null, questions: str\|null, notice }` |
| `PUT` | `/api/me/next-visit` | `{ scheduled_on?: date, outcome?: str, questions?: str }` | 같음 (400 = 범위 밖·**보낸 값 없음**, **403 = 메모에 동의 필요**) |
| `DELETE` | `/api/me/next-visit` | — | 204 (지울 것이 없어도 204 — 멱등) |

**등록되지 않은 상태는 404가 아니라 `scheduled_on: null`이다.** 404로 두면 앱이 "없음"과
"실패"를 구분하려고 예외 처리를 하게 된다. 등록하지 않은 것은 오류가 아니라 정상 상태다.

**D-day를 서버가 계산하지 않는다.** 서버 시각은 UTC이고 사용자는 자기 지역의 '오늘'에서
남은 날을 센다 — 서버가 계산하면 자정 전후로 하루가 어긋난다. 날짜만 주고 앱이 센다.

### 진료 메모 (`outcome`, 2026-08-19 추가)

진료에서 들은 것(식단 지침·주의사항)을 사용자가 옮겨 적는 자유 텍스트다. 이것으로
`CARE_LOOP.md` §1 도식 좌측의 **"환자가 진료에서 받은 것을 앱에 이어 적는다"**가 성립한다.

- **`outcome` 생략 = 안 건드림, 빈 문자열 = 지움.** 날짜만 고치는 요청이 메모를 날리면 안 되고,
  잘못 적은 메모를 지울 방법도 있어야 한다.
- **동의는 필드 단위로 요구한다.** 날짜만 보내면 동의가 필요 없고, **메모에 내용이 있으면**
  `sensitive_health` 동의를 요구한다(403) — 자유 텍스트라 질병 정보가 들어올 수 있기 때문이다.
  반대로 날짜에까지 동의를 걸면 온보딩 직후 홈 D-day 가 사라진다.
- **동의가 없을 때 GET 은 `outcome` 을 null 로 내린다.** 저장값을 지우지는 않는다 — 다시
  동의하면 그대로 보인다. 날짜는 계속 보여야 D-day 가 살아 있다.
- **버전이 낡은 동의(v1.0)도 "동의 없음"이다** (2026-09-13, 7장). GET 은 null, 메모를 실은 PUT 은
  403(`"건강 정보 동의 내용이 바뀌었어요. …"`), 날짜만 보낸 PUT 은 그대로 200.
- `clinic_label`(병원 이름)은 **여전히 열지 않았다.** "OO신장내과"는 질환을 추론하게 해서,
  열려면 민감도 판단을 다시 해야 한다.

### 물어볼 것 (`questions`, 2026-10-05 추가)

진료 전에 의사에게 물어볼 것을 담아 두는 칸이다. `outcome`(진료 후)의 짝으로, 진료 탭의
'진료 가방'에 들어간다(`CARE_LOOP.md` §7-1). 컬럼은 리비전 0028에 이미 있어 **마이그레이션 없음**.

- **줄바꿈으로 나눈 목록 문자열이다** — 한 줄이 질문 하나. 서버는 나누지 않고 그대로 저장한다
  (앱 `services/visit-api.ts`의 `splitQuestions`가 나누고 빈 줄을 버린다). 최대 1,000자(outcome과 같다).
- **규칙은 `outcome`과 똑같다.** 생략 = 안 건드림, 빈 문자열 = 지움(strip 후 비면 null),
  내용이 있으면 `sensitive_health` 동의 필요(403 문구도 같다), 동의가 없으면 GET이 null로 가린다
  (저장값은 유지), 동의 철회 시 `outcome`과 함께 파기한다(`consent_service._destroy_sensitive_data`).
- **`scheduled_on`도 선택이 됐다.** 생략하면 날짜를 건드리지 않는다. 질문부터 담는 사람이 있어서,
  예정 행이 없는데 날짜 없이 `questions`·`outcome`만 오면 **`scheduled_on = null`인 예정 행을 만든다** —
  GET은 그때 `scheduled_on: null`과 질문을 함께 준다. 나중에 날짜를 넣으면 같은 행이 채워진다(예정은 하나).
- 날짜가 오면 범위 검사(과거 1년~미래 5년)는 그대로다. 세 값이 모두 없으면(`{}`·`{"scheduled_on": null}`)
  400 `"저장할 진료일이나 메모를 입력해주세요."`.

```
PUT /api/me/next-visit  {"questions": "칼륨 약 계속 먹나요?\n운동 해도 되나요?"}
→ 200 {"scheduled_on": null, "outcome": null,
       "questions": "칼륨 약 계속 먹나요?\n운동 해도 되나요?", "notice": "…"}
PUT /api/me/next-visit  {"scheduled_on": "2026-11-02"}      → questions 그대로, 날짜만 채워짐
PUT /api/me/next-visit  {"questions": ""}                    → questions null (동의 없이도 된다)
```

### 결정

- **예정은 사용자당 하나.** 여러 예약을 관리하는 캘린더가 아니라 "다음 한 바퀴가 언제
  끝나는가"를 아는 값이라, 새로 넣으면 기존 예정을 덮어쓴다.
- **라우트에 `sensitive_health` 동의를 걸지 않는다.** 검사 수치(§4)와 다른 판단이고 근거는
  **날짜**에는 질병명도 수치도 없다는 점이다(메모 두 칸만 필드 단위로 동의를 요구한다 — 위 절). 동의를 요구하면
  온보딩 직후 홈에 D-day를 못 그리는데, 그러면 이 기능의 존재 이유가 첫날부터 사라진다.
  가이드(`/api/guides`)를 동의 없이 여는 것과 같은 층위다.
  > ⚠️ `clinic_label`(병원 이름)을 API로 여는 순간 이 판단을 다시 한다 — "OO신장내과"는
  > 질환을 추론하게 하므로 그때는 민감정보에 가깝다.
- **범위 검증은 오타 방어일 뿐이다.** 과거 1년~미래 5년 밖이면 400. 최근 과거를 허용하는
  이유는, 진료를 다녀오고 다음 일정을 아직 못 정한 사람의 날짜가 지나 있는 것이 정상이기
  때문이다.
- **예약 시스템이 아니다.** 병원과 아무것도 주고받지 않는다. 방향이 반대라야 의료법
  제27조 제3항(영리 목적 소개·알선 금지)에 닿지 않는다(`CARE_LOOP.md` §3). 같은 이유로
  `clinic_label`은 자유 텍스트이고 병원 마스터 DB를 참조하지 않는다.

### 테이블

`care_visits` — 컬럼은 `CARE_LOOP.md` §4-3 설계 그대로 만들었고, **지금 API가 여는 것은
`scheduled_on`·`outcome`(08-19)·`questions`(10-05) 셋**이다. `clinic_label`·`visited_on`·
`report_from`/`report_to`는 아직 닫혀 있다 — 컬럼 몇 개의 비용보다 마이그레이션을 또 도는
비용이 커서 미리 만들어 둔 자리다.

⚠️ `account_service.delete_account`에 추가했고 `tests/test_account_service.py`의 handled
집합에도 넣었다. 빠뜨리면 그 사용자는 영구히 탈퇴할 수 없다.

---

## 32. 플러스 — App Store 인앱 구독과 진료 리포트 기간 (2026-10-06 확정 — 리비전 0031)

> 30장(착수 전 조사)을 이 장이 대체한다. 화면은 화면 기획서 캔버스 P-01~P-04·Paywall·MyPlan·ReportFree·ReportPlus.
> 사용자 결정(2026-10-06): 유료는 **플러스 하나** · 월 4,900원/연 39,000원 · ~~7일 무료 체험~~ · **iOS 만**(Android 결제는 나중)
> **2026-10-13 변경: 무료 체험 없음** — "7일 무료체험 앱이 아니라 기본적으로 무료로 쓰는 앱에 구독 결제를 더한 것"(사용자). ASC 도입 오퍼를 지웠다. 앱의 체험 문구는 상품에 체험이 있을 때만 나오므로 코드는 그대로다.
> · 무료 리포트는 **모두 2주**(출시 전이라 기존 회원은 운영자·관계자뿐 — 30일을 남기는 예외를 두지 않는다, 사용자 결정) · 웹에서는 팔지 않는다(앱에서 산 이용권이 웹에서도 열림, 3.1.3(b)).

### 32-1. 무엇이 갈리나 — 리포트 기간과 사진 횟수뿐이다

| | 무료 | 플러스 |
|---|---|---|
| 기록·경고·오늘 영양·진료 준비·인쇄 | 그대로 | 그대로 |
| 진료 리포트 기간 | **최근 14일** | **최대 365일**, 기본은 **지난 진료일부터 오늘** |
| 지난 진료 구간과 나란히 (`/api/me/report/compare`) | 402 | 열림 |
| 검사 수치와 식단 겹쳐 보기 | 화면이 막는다(데이터는 리포트에 이미 있다 — 보안 문제가 아니다) | 열림 |
| 사진 인식 | 하루 5회 | 하루 30회 |

**기간 제한은 서버가 건다** — 앱만 막으면 웹 인쇄로 샌다. 기록 자체는 무료든 아니든 지워지지 않는다(기록은 볼모가 아니다).

### 32-2. 요금제·구독 테이블 (리비전 0031)

- `plans` 에 `plus` 행: 라벨 '플러스', `price_krw` 4900(월 기준 표시값 — 실제 청구는 Apple), `daily_vision_quota` 30, 그룹 한도는 pro 와 같게. `pro`·`premium` 은 `is_active=false`(숨김 — 지우지 않는다, 유료 구독자 0명).
- `user_subscriptions` 에 컬럼 추가:
  - `provider` (`toss`|`appstore`|`review`|NULL=무료 — `review` 는 2026-10-14 스토어 심사용 계정에 운영자 스크립트로만 붙인 플러스, 만료일 필수·청구·알림 없음. CLAUDE.md '결제 검증 없이 유료 플랜을 부여하지 않는다'의 유일한 예외) — **갱신 배치 `charge_due_subscriptions` 는 `provider='toss'` 만 청구한다.** 이게 없으면 IAP 구독을 우리가 청구하려다 빌링키가 없어 `past_due` 로 떨어뜨린다(30장의 '가장 위험한 지점'). 기존 행은 유료 요금제(pro·premium)이면서 청구 예정·기간 종료가 있으면 `toss` 로 채운다(32-9).
  - `store_original_transaction_id` (UNIQUE, NULL 허용) — 한 Apple 구독은 한 회원에게만 붙는다.
  - `store_product_id`, `store_environment`(`Production`|`Sandbox`), `is_trial`(bool, 기본 false).
- IAP 구독의 `current_period_end` = Apple `expiresDate`(유예 기간이면 `gracePeriodExpiresDate` 중 늦은 쪽), 환불·취소(`revocationDate`)면 그 시각. `next_billing_at` 은 **NULL**(우리가 청구하지 않는다). `cancel_at_period_end` = 자동 갱신 꺼짐(`autoRenewStatus=0`). 만료는 지금처럼 **읽을 때 해석**한다(`get_effective_plan`) — 행을 lite 로 덮지 않는다.

### 32-3. 구매 확인 — 앱이 준 것은 조회 키일 뿐이다

```
앱  GET /api/me/subscription → app_account_token (회원마다 고정 UUID)
앱  StoreKit 구매(sku, appAccountToken=위 값) → transactionId
앱  POST /api/billing/appstore/verify {transaction_id}
서버  App Store Server API GET /inApps/v1/transactions/{id}   (운영 → 4040010·401 이면 샌드박스로 다시)
     → bundleId·productId(플러스 상품 2개)·appAccountToken==이 회원 토큰·만료 확인
     → GET /inApps/v1/subscriptions/{originalTransactionId} 로 갱신 상태(autoRenewStatus·유예)
     → user_subscriptions upsert (plan=plus, provider=appstore)
앱  서버 200 을 받은 뒤에만 finishTransaction
```

- **서버 인증**: 인앱 결제 키(ES256, `APPLE_IAP_KEY_ID`·`APPLE_IAP_ISSUER_ID`·`APPLE_IAP_PRIVATE_KEY_B64`) JWT(`aud=appstoreconnect-v1`, `bid`=번들 ID). Apple 응답은 우리 키로 인증한 HTTPS 조회 결과라 그 안의 JWS 페이로드를 그대로 읽는다 — **서명 검증 라이브러리를 들이지 않는다**(본문을 믿는 경로가 없으므로).
- **`app_account_token`** = HMAC(`AUTH_CODE_PEPPER`, `appstore:{user_id}`) 앞 16바이트로 만든 UUID. 같은 Apple ID 로 다른 회원 계정에서 '구매 복원'을 눌러 남의 구독을 가져가는 것을 막는다 → **409** "다른 계정에서 구독한 이용권이에요. 마지막으로 구독한 계정으로 로그인해주세요." **2026-11-10: 보는 것은 앱이 보낸 거래가 아니라 그 구독의 최신 거래의 토큰이고, 그 토큰이 이 회원이면 `originalTransactionId` 가 다른 회원에게 붙어 있어도 옮겨 준다 — 32-10.** 토큰이 없는 구매가 이미 다른 회원에게 붙어 있으면 409.
- **샌드박스**: App Review 는 운영 서버에 샌드박스 구매로 들어온다. 운영→샌드박스 순서로 조회하지 않으면 '구매가 안 된다'로 반려된다(가장 흔한 IAP 반려 사유). **출시 전 앱에는 운영이 401 을 준다**(2026-10-13 실측 — 같은 키로 샌드박스는 정상) — 그래서 운영 401 도 샌드박스로 넘어간다. 키가 틀렸으면 샌드박스도 401 이라 503 이다.
- 실패: 400(플러스 상품이 아님·번들 불일치·거래 없음) · 409(위) · 503(Apple 조회 실패·키 미설정). **결제 원장(`payments`)에 행을 쓰지 않는다** — 대금 수령·영수증·환불은 Apple 이 한다(토스 원장은 토스 전용으로 남긴다). **2026-10-23: 결제 1건마다의 이력은 스토어 원장 `store_transactions` 에 남긴다 — 35장.**

### 32-4. 갱신·해지·환불 알림 — 본문을 믿지 않는다 (29장 규약 그대로)

`POST /api/billing/appstore/notifications` (**무인증** — Apple 이 부른다, App Store Server Notifications V2). 본문 `signedPayload` 를 **검증 없이 디코드**해 `originalTransactionId` 만 꺼내고, **우리 원장(user_subscriptions)에 없는 거래면 조회 없이 버린다**(증폭 통로 차단, 29장). 있으면 `GET /inApps/v1/subscriptions/{originalTransactionId}` 를 다시 불러 그 결과로만 갱신한다. 200 = 처리·무시 / 503 = Apple 조회 실패(Apple 이 재전송). ASC 앱 정보의 서버 알림 URL(운영·샌드박스 둘 다)에 `https://api.kcalai.link/api/billing/appstore/notifications` 를 넣는다.

### 32-5. 진료 리포트 — 기간을 서버가 정한다

`GET /api/me/report` 의 `start_date`·`end_date` 를 **생략 가능**으로 바꾼다(앱은 보통 생략하고 서버 기본을 쓴다).

- 상한: 무료 14일 · 플러스 365일. 요청 기간이 상한보다 길면 **`start_date` 를 당겨 자른다**(400 이 아니다 — 무료 사용자가 오류가 아니라 2주 리포트를 받아야 한다).
- 기본 기간: 플러스 = **지난 진료일부터 오늘**(지난 진료가 없거나 365일보다 오래면 최근 90일), 무료 = 상한만큼 최근.
- 응답에 `range` 추가: `{plan: 'free'|'plus', max_days, last_visit_on: date|null, clamped: bool, default_start_date}`. 기존 필드 불변.
- 추이 계산(`get_trends`)의 92일 상한은 리포트 경로에서만 365일까지 연다.

`GET /api/me/report/compare` (플러스 전용, 무료면 402 `PlanLimitError(resource='report_compare')`): 지난 진료 구간(직전 진료일 → 지난 진료일 전날)과 이번 구간(지난 진료일 → 오늘)을 같은 모양으로 준다.
```
{ current: Interval, previous: Interval | null }
Interval = { start_date, end_date, total_days, recorded_days, kcal_daily_avg: number|null,
             nutrients: [{ nutrient, label, unit, daily_avg: number|null, measured_days }] }
```
**판정하지 않는다** — '좋아졌다·나빠졌다'를 서버도 앱도 말하지 않는다(색·화살표 금지). 지난 진료가 하나뿐이면 `previous=null`(앱이 비교 표를 숨긴다).

### 32-6. 지난 진료 이력 — 덮어쓰지 않고 남긴다

`care_visits` 는 지금까지 '다음 진료' 한 행을 덮어썼다. 앞으로 **열린 예정 행의 날짜가 오늘 이전이고, 새 날짜가 들어오면** 그 행을 `visited_on = scheduled_on` 으로 닫고 **새 행**을 만든다(메모·질문은 닫힌 행에 남는다 — 그날 물어본 것·들은 것이 그 진료의 기록이다). 날짜 없이 메모만 오면 지금처럼 열린 행에 쓴다.
- 지난 진료일 = `visited_on` 최댓값과, 열린 행의 `scheduled_on` 이 오늘 이전이면 그 날 중 늦은 쪽. 직전 진료일 = 그 이전 것.
- `GET /api/me/visits` — 지난 진료 목록(최신순, `visited_on`·`questions`·`outcome`). 메모는 `sensitive_health` 동의가 없으면 null(next-visit 과 같은 규칙).
- 동의 철회 파기(`_destroy_sensitive_data`)는 이미 user_id 전체 행의 메모를 지운다 — 행이 여럿이어도 된다.

### 32-7. 앱 (`k-calAI-RN`)

- `expo-iap`(네이티브 — 새 빌드 필요). 상품 ID `com.kcalai.kcalairn.plus.monthly`·`com.kcalai.kcalairn.plus.yearly`. **iOS 에서만 판다** — 웹·Android 는 구매 버튼 없이 상태만 보인다(Android 는 Play 결제 정책상 다른 결제 안내 금지 → '준비 중').
- `/plus`(Paywall): 혜택 4가지·무료로 계속 쓰는 것·연간 기본 선택·(체험 상품일 때만) 무료로 시작 — 10-13부터 체험 없음·**3.1.2 고지**(가격·갱신 주기·해지 방법·약관·처리방침·구매 복원). 가격은 **스토어가 준 현지화 가격 문자열**을 쓴다(하드코딩 금지 — 심사관 스토어프런트가 다를 수 있다).
- `/plan`(이용권): 지금 이용권·체험 종료일·다음 결제일·구독 해지·변경(App Store 구독 화면 열기 — 앱 안에서 해지하지 않는다)·구매 복원·'끝나면' 안내.
- 리포트: 무료(P-01 — 고정 기간, 지난 진료부터 남긴 날 수, 범위 그림, 기록 안심, 플러스로) / 플러스(P-03 — 기간 바꾸기, 지난 구간과 나란히, 검사 수치와 식단 겹쳐 보기). 칼륨·인은 상한선 없이 막대만, 나트륨만 상한 점선.

### 32-8. 운영 전 체크

인앱 결제 키 발급·운영 `.env` · ASC 구독 그룹/상품/가격/체험/심사 스크린샷 · 서버 알림 URL · 개인정보 라벨 '구매 내역'·매니페스트 `PurchaseHistory` · 약관·처리방침 **1.4**(유료 조항 + 판매자 교체, 출시 전이라 공지 기간 없이 시행 — 사용자 결정)

2026-10-13 상태:
- ✅ 인앱 결제 키 `J8RS65U28T` 발급 → 운영 `.env` `APPLE_IAP_*` 반영(백업 `.env.bak-20261013-iap`). 같은 키로 샌드박스 조회는 정상이고 **운영은 401**(출시 전) — 위 32-3 폴백.
- ✅ ASC 구독 그룹 `Plus`(ko '케어테이블 플러스') · `plus.yearly`(레벨 1, ₩39,000) · `plus.monthly`(레벨 2, ₩4,900) · ko 현지화 · 175개 지역 환산가 — ASC API. 7일 무료 체험도 넣었다가 같은 날 **삭제**(체험 없음 결정).
- ✅ 서버 알림 URL(운영·샌드박스 V2) ASC API 로 저장. 저장 직후 테스트 알림 API 는 'URL 없음'(4040007)이었지만, 빌드 9 TestFlight 실구매(회원 7, 월간) 때 **Apple 알림이 실제로 도착했다**(200). 첫 알림은 앱의 verify 보다 4초 먼저 와서 원장에 없는 거래라 `result=unknown` 으로 버려진다 — 설계대로이고(모르는 거래는 Apple 미호출) 구독은 verify 가 붙인다.
- ✅ 샌드박스 구매 → `POST /appstore/verify` 200(운영 401 → 샌드박스 폴백) → `plus`·`appstore`·`Sandbox`·`active`. **TestFlight 의 월간 구독은 하루 단위로 갱신된다**(`current_period_end` = 구매 + 1일) — 다음 갱신 알림은 원장에 있는 거래라 재조회로 반영돼야 한다.
- ✅ 심사용 스크린샷(빌드 9 TestFlight `/plus` — 샌드박스 가격·구독 버튼) 두 상품에 등록 → 상태 `READY_TO_SUBMIT`. ⚠️ 6.3"(1206×2622)·6.9"(1290×2796) 원본은 `IMAGE_INCORRECT_DIMENSIONS` 로 거절됐고 **6.5" 1242×2688 JPEG(알파 없음)** 가 통과했다. 첫 구독은 앱 버전과 **함께** 제출한다.
- ✅ 운영의 마지막 토스 구독(회원 7 — 7월 테스트 키 Premium, 해지 예약)을 무료로 내렸다(`change_plan` lite). 이제 `provider='toss'` 행이 없어 옛 토스 요금제 화면(`LegacyTossPlan`)을 보는 회원이 없다.
- ✅ 매니페스트 `PurchaseHistory`(빌드 9) · ASC 개인정보 라벨 게시(구매 내역 포함 9개 — 앱 `docs/APP_STORE_SUBMISSION.md` §3). ✅ 약관·처리방침 **1.4**(플러스 결제·자동 갱신·해지·환불 + 구독 정보·Apple 국외 이전, 사업자 → 미드나잇모찌 880-54-00995, 2026-10-13 시행) — 서버 `consent_service` 1.4 와 앱 빌드 10 이 함께 나간다(빌드 9 이하는 가입 때 1.3 을 보내 400).

### 32-9. 구현하며 정한 세부 (2026-10-06 — 서버 구현 완료, 리비전 0031)

위 사양을 바꾸지 않고 **비어 있던 자리**를 채운 것들이다. 계약(경로·필드)은 위 그대로다.

**API 최종 모양**

| 메서드 | 경로 | 요청 | 응답 / 실패 |
|---|---|---|---|
| `POST` | `/api/billing/appstore/verify` | Bearer · `{transaction_id}` (숫자 1~40자 — Apple URL 경로에 실리므로 그 밖은 422) | `MySubscriptionResponse` / 400 · 401 · **409** · 503 |
| `POST` | `/api/billing/appstore/notifications` | 무인증 · `{signedPayload}` (전부 선택값 — 모르는 모양도 422 가 아니다) | 200 `{}` (처리·무시 구분 없이 같은 본문) / 503 |
| `GET` | `/api/me/subscription` | — | 기존 필드 + `provider`(toss\|appstore\|null) · `store_product_id` · `is_trial` · `app_account_token` |
| `GET` | `/api/me/report` | `start_date?`·`end_date?` | 기존 필드 + `range{plan, max_days, last_visit_on, clamped, default_start_date}` / 400(역순만) |
| `GET` | `/api/me/report/compare` | — | `{current, previous}` (32-5 모양) / 402 `resource=report_compare`, `limit=0` |
| `GET` | `/api/me/visits` | — | `{visits: [{visited_on, questions, outcome}]}` 최신순 (메모는 동의 없으면 null) |

**구독 (32-2·32-3)**

- **백필**: `plan_code IN ('pro','premium')` 이면서 `next_billing_at IS NOT NULL` **또는 `current_period_end IS NOT NULL`** 이면 `toss`. 해지(canceled)·재시도 포기(past_due) 토스 구독은 next_billing_at 이 이미 NULL 이라 기간 종료도 본다. **lite 행은 청구 흔적이 남아 있어도 NULL** — 토스 테스트 결제를 해 봤다가 무료로 돌아간 계정이 '토스 구독자'로 잡혀 이용권 화면에 옛 토스 화면이 뜨는 것을 막는다(그 행의 낡은 next_billing_at 은 배치가 provider 로 거르므로 청구되지 않는다).
- 토스 `confirm`·웹훅 `DONE` 복구(`_activate_subscription`)가 이제 `provider='toss'` 를 쓴다 — 안 쓰면 배치 필터 때문에 새 토스 구독이 갱신되지 않는다. `PUT /me/subscription` lite 는 `provider` 를 NULL 로 되돌리되 App Store 거래 식별자는 남긴다(Apple 쪽 구독은 App Store 에서 해지해야 끝나고, 알림이 오면 그 거래로 회원을 다시 찾는다).
- **`appAccountToken` 이 비어 있는 거래는 통과**시킨다 — App Store 프로모션·오퍼 코드처럼 앱 밖에서 시작한 구매에는 토큰이 없다. 그때 소유권은 `originalTransactionId` UNIQUE(먼저 확인한 회원)가 지킨다. 토큰이 **있고 다르면** 409.
- 동시에 두 회원이 같은 구독을 확인하면 UNIQUE 위반 → 롤백 → 409.
- Apple `status` → 우리 `status`: 1 → active(단 `autoRenewStatus=0` 이면 **canceled** — 토스 해지와 같은 모양, 기간까지는 플러스) · 2 만료 → canceled · 3 재시도·4 유예 → past_due · 5 환불 → canceled. 만료는 여전히 기간으로 읽을 때 해석한다.
- **만료 시각을 모르는 응답은 지금 끝난 것으로 둔다** — `current_period_end` 가 NULL 인 유료 구독은 만료되지 않는 것으로 해석되므로(24장), 모른다고 무기한 플러스를 줄 수 없다.
- `is_trial` = `offerType == 1` 이고 `offerDiscountType` 이 `FREE_TRIAL`(필드가 없던 옛 페이로드도 체험 — 지금은 도입 오퍼가 없다 — 10-13 체험 없음 결정. 오퍼 코드 등으로 무료 기간이 생기면 체험으로 읽힌다).
- 거래는 있는데 구독 상태 조회가 비면 확인한 거래만으로 기간을 정한다(자동갱신 여부는 모름 → `cancel_at_period_end=false`).
- 가입 요청의 `plan_code` 가 **판매 중단된 유료 코드**(pro·premium)여도 400 이 아니라 lite 로 시작한다 — 옛 앱의 가입을 막지 않는다. 없는 코드만 400.
- ⚠️ `app_account_token` 은 `AUTH_CODE_PEPPER` 에서 나온다. **pepper 를 바꾸면 기존 구독자의 '구매 복원'이 409** 가 된다.
- 어댑터는 Apple 의 200·400·404 만 "답이 정해진 응답"으로 보고(400·404 → 거래 없음), 401(우리 키 오류)·429·5xx·네트워크 실패는 503 이다. 로그에는 Apple `errorCode` 와 예외 타입명만 남고 JWT·키는 남지 않는다(체인도 끊는다).

**알림 (32-4)**: 본문에서 꺼내는 것은 `data.signedTransactionInfo` 안의 `originalTransactionId` 하나다. 재조회 환경은 본문의 `environment` 가 아니라 **원장의 `store_environment`**(verify 때 Apple 이 답한 환경)다. 원장에 있는데 Apple 이 모르는 거래는 200 으로 닫고 원장을 건드리지 않는다(토스 404 와 같은 판단).

**리포트 (32-5)**: "오늘"은 앱과 같은 **KST 날짜**다. 무료 회원에게도 `last_visit_on` 을 준다(무료 화면이 '지난 진료부터 남긴 날 수'를 그린다) — 기본 기간은 상한만큼 최근 그대로다. 플러스 기본은 지난 진료일부터, 지난 진료가 없거나 `(오늘 - 지난 진료) + 1 > 365` 면 최근 90일. 무료는 가입일과 상관없이 14일이다(기존 회원 예외 없음 — 출시 전). 실효 요금제가 유료면 `plus`(만료된 플러스는 free). compare 는 지난 진료가 하나도 없으면 `current` = 최근 90일·`previous` = null, 한 구간이 365일을 넘으면 그 구간의 시작을 당긴다. `nutrients` 는 질환 축이 없거나 동의가 없으면 **빈 목록**, `daily_avg` 는 리포트의 `average_mg`(기록한 날만 나눈 평균), `measured_days` 는 그 축의 실측을 하나라도 찾은 날 수, `unit` 은 `mg`.

**진료 이력 (32-6)**: 닫는 조건은 "열린 행의 날짜가 오늘 이전" **이고 새 날짜가 그보다 늦을 때**다 — 같거나 이른 날짜는 지난 날짜를 고치는 것이라 덮어쓴다(닫으면 오타 하나가 없던 진료를 기록에 남긴다). 닫는 요청에 같이 온 `outcome`(들은 것)은 **닫힌 행**에, `questions`(물어볼 것)는 새 행에 간다 — 앱 편집기가 날짜와 들은 것을 함께 보내기 때문이다. 오늘 잡힌 진료는 아직 '지난' 진료가 아니다. `/me/visits` 와 '지난 진료일'은 같은 함수(`visit_service.list_past_visits`)를 쓰고, **닫히지 않은 채 날짜가 지난 예정 행도 포함**한다(`visited_on` 자리에 그 예정일) — 빼면 다음 날짜를 아직 안 넣은 사람의 지난 진료일이 한 바퀴 밀린다. `DELETE /me/next-visit` 은 지금처럼 열린 행만 지운다.

**테스트**: `tests/test_appstore_purchase.py` 35건(Apple 미호출 — 서비스는 조회 함수, 어댑터는 `requests.get` 을 대체) · `tests/test_report_range.py` 19건 · `tests/test_visit_service.py` +8건. 기존 `test_billing_service.py` 는 토스 경로 회귀에 판매 중인 유료 플랜 둘이 필요해 파일 안에서만 pro·premium 을 다시 연다(트랜잭션 롤백). 전체 532건 — 로컬 3.13·운영 3.10 둘 다 통과.

### 32-10. 다른 회원 계정에서 다시 산 구독 — 산 회원에게 옮긴다 (2026-11-10 사용자 결정)

> 2026-11-10 실측(샌드박스): 회원 7 이 10-13 에 구독했다가 만료된 Apple ID 로, 회원 13 으로 로그인해 다시 샀다. Apple 은 같은 Apple ID 의 재구매를 **같은 `originalTransactionId`** 로 잇고 `appAccountToken` 만 산 회원 것으로 바꾼다. 그래서 산 회원(13)은 '이미 다른 회원에게 붙은 구독', 처음 회원(7)은 '남의 토큰'으로 **둘 다 409** 였다 — 낸 돈을 어느 계정도 확인할 수 없었다(플러스는 토큰을 보지 않는 알림 경로로 회원 7 에 붙었다). 로그인 수단 셋이 병합되지 않아(21장) 한 사람이 계정 둘을 갖기 쉽다.

**원칙: 구독은 가장 최근에 산 회원 것이다.** 결제할 때 로그인해 있던 계정이 플러스를 받는다.

- **verify (32-3)**: `appAccountToken` 을 앱이 보낸 거래뿐 아니라 **그 구독의 최신 거래**(`subscriptions/{originalTransactionId}` 의 `lastTransactions`)에서도 읽는다 — 옛 거래 번호를 다시 보내 되찾을 수 없다. 상태 조회가 비면 확인한 거래의 토큰만 본다.
  - 둘 중 하나라도 토큰이 있고 이 회원 것이 아니면 409. 보낸 거래의 토큰을 계속 보는 이유: 최신 거래에 토큰이 없을 때(App Store 설정에서 다시 구독) 남의 토큰이 찍힌 옛 거래 번호로 가져갈 수 없게 한다.
  - 최신 거래의 토큰이 이 회원 것인데 `originalTransactionId` 가 다른 회원 행에 있으면 **옮긴다** — 옛 회원 행에서 식별자를 지우고(그 행이 `provider='appstore'` 일 때만 lite 로 내린다. 다른 스토어 구독이 쓴 상태는 그 스토어 것이다 — 33-8) flush 한 뒤 이 회원 행에 붙인다. UNIQUE 라 옛 행에서 지운 것이 먼저 나가야 한다. 떼는 일은 Apple 조회(상태·거래 이력)와 이 회원 행 준비가 끝난 뒤에 한다 — 조회가 503 이면 아무것도 바뀌지 않는다.
  - 토큰이 **없는** 구매(앱 밖에서 시작)는 누가 샀는지 알 수 없다 → 다른 회원 행에 있으면 409 그대로(먼저 확인한 회원).
- **알림 (32-4) 은 바꾸지 않았다** — 여전히 토큰을 보지 않고 **지금 붙어 있는 회원**에게 반영한다. 알림이 토큰을 보게 하면 `AUTH_CODE_PEPPER` 를 교체하는 순간 모든 구독자의 갱신이 끊긴다(지금은 복원만 409). 그래서 다른 회원이 다시 산 직후에는 알림이 옛 회원에게 잠깐 플러스를 붙일 수 있고(실측: 알림이 verify 보다 2초 빨랐다), 산 회원의 verify 가 그것을 옮긴다. verify 가 끝내 오지 않으면 옛 회원에게 남는다 — 산 회원이 '구매 복원'을 누르면 옮겨진다. 바꾼 것은 하나다: 스토어 조회가 끝난 뒤 **붙어 있는 회원을 `FOR UPDATE` 로 다시 읽는다**(없으면 `unknown`). 조회를 기다리는 사이에 verify 가 구독을 옮기면, 처음 읽어 둔 옛 회원 행에 낡은 상태를 쓰지 않는다 — 쓰면 옮겨 준 구독이 옛 회원에게 되살아난다(Play 알림도 같다).
- **원장 (35장)**: 옮길 때, 거래 이력에서 **이 회원 토큰이 찍힌 거래** 가운데 옛 회원 번호로 적힌 행(알림이 먼저 쓴 것)의 `user_id` 를 이 회원으로 바꾼다. 옛 회원이 낸 예전 결제는 옛 회원 것으로 남는다. `user_id` 를 덮지 않는 35-4 규칙의 유일한 예외다 — 탈퇴로 끊긴 행(`user_id` NULL)은 조건(`user_id = 옛 회원`)에 걸리지 않는다.
- **Google Play (33-3)** 도 같은 원칙이다. 새 구매의 `obfuscatedExternalAccountId` 가 이 회원이고 `linkedPurchaseToken`(옛 토큰)이 다른 회원 행에 있으면, acknowledge 뒤에 옛 행에서 토큰을 떼고(그 행이 `provider='play'` 일 때만 lite) 이 회원에게 붙인다 — 예전엔 둘 다 409 라 확인되지 않아 3일 뒤 자동 환불됐다. obfuscated 가 비어 있으면(Play 스토어에서 다시 구독하는 등 앱 밖 구매) 옛 토큰 주인 것 → 409. 새 토큰 자체가 다른 회원 행에 있으면 409 그대로. Play 는 새 토큰의 RTDN 이 verify 전에는 '모르는 토큰'이라 원장 행이 옛 회원 번호로 적히는 일이 없다. ⚠️ Google 이 실제로 이 모양(다른 회원 계정의 재구매에 `linkedPurchaseToken`)을 주는지는 실기기로 보지 못했다 — 코드와 테스트로만 맞췄다.
- **남의 구독을 가져가는 길이 아니다**: 옮기려면 그 구독의 최신 거래에 이 회원 토큰이 찍혀야 하고, 그건 그 Apple ID·구글 계정으로 이 회원 계정에서 직접 결제해야만 생긴다. 한 구독은 여전히 한 회원에게만 붙는다(UNIQUE).
- **문구**: 409 는 "다른 계정에서 구독한 이용권이에요. **마지막으로** 구독한 계정으로 로그인해주세요." — 처음 회원이 받는 경우가 생겨 '처음 구독한 계정'을 바꿨다. 앱은 서버 문구를 그대로 보여 준다(앱 수정 없음).

**테스트**: `tests/test_appstore_purchase.py` +7건(산 회원으로 옮김 · 옛 회원은 새 구매도 자기 옛 거래 번호도 409 · 알림이 먼저 와도 원장 행까지 넘어감 · 최신 구매를 따라가고 재전송으로 되찾지 못함 · 옛 회원의 Play 플러스는 유지 · 토큰 없는 재구독을 남의 토큰이 찍힌 옛 거래로 가져가지 못함 · 조회 중에 옮겨진 구독의 알림은 옛 회원 행에 쓰지 않음) · `tests/test_play_purchase.py` 1건을 둘로(산 회원으로 옮김 / 표식 없으면 409) +1건(옛 토큰 알림이 조회 중에 옮겨진 뒤 옛 회원 행에 쓰지 않음). 방어 유효성은 되돌려 확인했다 — 최신 거래 대신 보낸 거래의 토큰만 보거나, 보낸 거래의 토큰을 안 보거나, 토큰 없는 구매의 409 를 빼거나, 뗀 뒤 flush 를 빼거나, 원장 행을 넘기지 않거나, Play 에서 표식 없이 옮기거나, 옛 회원의 다른 스토어 플러스까지 내리거나, 알림이 붙어 있는 회원을 다시 읽지 않으면 각각 실패한다. 전체 702건 — 로컬 3.13·운영 3.12 둘 다 통과.

## 33. 플러스 — Google Play 구독 (2026-10-14 계약 — 리비전 0032)

> 사용자 결정(2026-10-14): **Android 에서도 플러스를 판다**(10-06 '나중' 번복) — 비공개 테스트 전에 넣는다. 결제는 **Google Play 결제 하나만**(한국 '개발자 제공 결제 시스템'은 쓰지 않는다 — 수수료 4%p 인하보다 PG 수수료·24시간 거래 보고·환불 직접 처리 부담이 크다). 상품·가격·체험 없음은 32장 그대로. 원칙은 32장과 같다 — **앱이 준 것은 조회 키일 뿐**이고, 상태·기간은 우리 키로 Google 에 다시 물은 결과만 쓴다.

### 33-1. 상품 (Play Console — 2026-10-15 콘솔에서 만들고 활성화. API 쓰기는 403 이라 조회만 된다)

구독 **두 개**를 만들고 각자 기본 요금제 하나: `com.kcalai.kcalairn.plus.monthly`(기본 요금제 `monthly`, P1M, ₩4,900) · `com.kcalai.kcalairn.plus.yearly`(`yearly`, P1Y, ₩39,000). 상품 ID 를 iOS 와 같게 둬서 서버 `PLUS_PRODUCT_IDS`·앱 `plusPeriodOf` 를 그대로 쓴다. 판매 지역 대한민국. 무료 체험·할인 오퍼 없음.

### 33-2. 테이블 (리비전 0032)

- `user_subscriptions.store_purchase_token` (TEXT, **UNIQUE**, NULL 허용) — Google 구매 토큰. 한 토큰은 한 회원에게만 붙는다. Apple 거래 ID(`store_original_transaction_id`, 64자)와 길이·모양이 달라 컬럼을 나눈다.
- `provider` 에 **`play`** 추가. 갱신 배치(`provider='toss'` 만)는 그대로라 Google 구독을 청구하지 않는다.
- `store_product_id` 는 그대로 쓰고, `store_environment` 는 `Production` | `Test`(구독 응답에 `testPurchase` 가 있으면 — 라이선스 테스터의 테스트 카드).

### 33-3. 구매 확인

```
앱  GET /api/me/subscription → app_account_token (iOS 와 같은 값 — 회원마다 고정 UUID)
앱  Play 결제(sku, offerToken, obfuscatedAccountId = 위 값) → purchaseToken
앱  POST /api/billing/play/verify {product_id, purchase_token}
서버  purchases.subscriptionsv2.get(packageName, token)  (서비스 계정)
     → lineItems[].productId 가 플러스 상품 · externalAccountIdentifiers.obfuscatedExternalAccountId == 이 회원 토큰
       (비어 있으면 통과 — 프로모션 코드처럼 앱 밖 구매. 그때 소유권은 토큰 UNIQUE 가 지킨다)
     → acknowledgementState 가 PENDING 이면 **서버가 acknowledge** (3일 안에 안 하면 Google 이 자동 환불한다)
     → user_subscriptions upsert (plan=plus, provider=play)
앱  서버 200 을 받은 뒤에만 finishTransaction (서버가 이미 acknowledge 했으므로 실패는 삼킨다)
```

| 메서드 | 경로 | 요청 | 응답 / 실패 |
|---|---|---|---|
| `POST` | `/api/billing/play/verify` | Bearer · `{product_id, purchase_token}` (토큰 1~512자, URL 경로에 실리므로 `[A-Za-z0-9._:-]` 밖은 422) | `MySubscriptionResponse` / 400 플러스 상품 아님·구매 없음·**결제 대기(PENDING)** / **409** 다른 회원 / 503 Google 조회 실패·키 미설정 |
| `POST` | `/api/billing/play/notifications` | 무인증 — Pub/Sub push `{message:{data, messageId}, subscription}` | 200 `{}`(처리·무시 같은 본문) / 503(Pub/Sub 이 재전송) |
| `GET` | `/api/me/subscription` | — | `provider` 에 `play` 가 올 수 있다(필드 추가 없음) |

- **상태 매핑**(`subscriptionState`): `ACTIVE` → active(단 `autoRenewingPlan.autoRenewEnabled=false` 면 canceled — 기간까지는 플러스) · `IN_GRACE_PERIOD` → past_due(이용권 유지) · `ON_HOLD`·`PAUSED` → past_due · `CANCELED`·`EXPIRED` → canceled · `PENDING`·`PENDING_PURCHASE_CANCELED` → 부여하지 않음(400). `current_period_end` = lineItems 의 가장 늦은 `expiryTime`(만료·환불이면 지난 시각 → 읽을 때 무료). **만료 시각을 모르면 지금 끝난 것으로 둔다**(32-9 와 같다).
- 같은 회원이 월간↔연간을 바꾸거나 다시 구독하면 Google 은 **새 토큰**(`linkedPurchaseToken` = 옛 토큰)을 준다. 새 토큰의 verify 가 오면 옛 토큰 행을 같은 회원으로 보고 새 토큰으로 갈아 끼운다. 옛 토큰이 다른 회원 것이면 — 새 구매의 obfuscated 가 이 회원이면 산 회원에게 옮기고(2026-11-10, 32-10), 비어 있으면 409.
- 어댑터는 Google 의 200·204(acknowledge 성공)·404·410(토큰 없음·만료) 만 답이 정해진 응답으로 본다. **구매 조회(`subscriptionsv2.get`)만 400 도 '구매 없음'이다**(2026-12-04 — 형식이 틀린 토큰에 Google 이 400 'Invalid Value' 를 준다, 10-14 실측. 다시 물어도 같은 답이라 503 으로 '구매 복원'을 안내하면 헛걸음이다. acknowledge·주문 조회의 400 은 그대로 503). 401·403(서비스 계정 권한 — Play Console 에 '재무 데이터 보기'·'주문 및 구독 관리'가 없을 때)·429·5xx·네트워크 실패는 503. 로그에 토큰·키를 남기지 않는다(토큰은 앞 8자만).
- **결제 원장(`payments`)에 쓰지 않는다** — 32-3 과 같다. 결제 주문 이력은 스토어 원장 `store_transactions` 에 남긴다(35장).

### 33-4. 실시간 개발자 알림 (RTDN)

Play Console › 수익 창출 설정 › 실시간 개발자 알림의 Pub/Sub 주제(Cloud 프로젝트 `caretable-play`) → push 구독 → `POST /api/billing/play/notifications`. `message.data`(base64 JSON)에서 **`subscriptionNotification.purchaseToken` 하나만** 꺼내고, `packageName` 이 우리 것이 아니면 버린다. **원장에 없는 토큰이면 Google 을 부르지 않고 200**(증폭 차단 — 29장·32-4). 있으면 `subscriptionsv2.get` 재조회 결과로만 갱신한다. `testNotification`·`oneTimeProductNotification` 은 200 으로 버린다. 알림 본문의 `notificationType` 으로 상태를 정하지 않는다.

### 33-5. 설정

| 변수 | 내용 |
|---|---|
| `GOOGLE_PLAY_SERVICE_ACCOUNT_B64` | **비밀값.** 서비스 계정 JSON 을 base64 한 줄로(`base64 -i play-service-account.json \| tr -d '\n'`). 파일로 두지 않는 이유는 Apple 키와 같다(배포가 rsync --delete). 비면 verify·알림 재조회가 503 |
| `GOOGLE_PLAY_PACKAGE_NAME` | 기본 `com.kcalai.kcalairn` |

서비스 계정 `play-publisher@caretable-play.iam.gserviceaccount.com` 은 Play Console 에서 **재무 데이터 보기·주문 및 구독 관리** 권한이 있어야 구매를 조회할 수 있다.

### 33-6. 약관·처리방침 1.5

결제 조항에 Google Play 결제(구글 계정 결제·Play 스토어에서 해지·환불은 Google 정책)를, 처리방침에 Google(구독 정보·구매 확인, 국외 이전)을 더한다. 서버 `TERMS_VERSION`·`PRIVACY_VERSION` 을 1.5 로 올리되 **가입은 1.4 와 1.5 를 모두 받는다** — 지금 App Store 심사 중인 iOS 빌드 10 이 1.4 를 보내기 때문이다(받지 않으면 심사관 가입이 400). 받은 버전 그대로 기록한다. 약관 버전은 가입 때만 검증하므로 기존 회원 재동의는 없다.

### 33-7. 앱

- `services/iap.ts` 가 Android 도 지원한다(네이티브 모듈이 있을 때) — `obfuscatedAccountIdAndroid` = `app_account_token`, 구독 상품의 `offerToken` 으로 구매, verify 는 `/api/billing/play/verify`.
- 가격은 스토어가 준 현지화 문자열. 고지 문구는 플랫폼별: Android 는 "Google Play로 결제 · Play 스토어 › 결제 및 정기 결제에서 해지". 구독 관리 링크 `https://play.google.com/store/account/subscriptions?sku=<상품>&package=com.kcalai.kcalairn`.
- '플러스 알아보기' 진입점(리포트·402 배너)은 iOS 만 → **결제가 되는 플랫폼(iOS·Android)**. 웹은 "휴대폰 앱에서 구독할 수 있어요".

### 33-8. 구현하며 정한 세부 (2026-10-14 — 서버 구현 완료, 리비전 0032)

위 계약(경로·필드·상태 매핑)은 바꾸지 않고 **비어 있던 자리**만 채운 것들이다.

**구매 확인 (33-3)**

- 요청의 `product_id` 는 1~100자이고 **1차 거르기**일 뿐이다 — 플러스 상품이 아니면 Google 을 부르지 않고 400. 붙이는 상품·기간은 Google 응답의 플러스 line item 중 **만료가 가장 늦은 것**으로 정한다(`store_product_id`·acknowledge 의 `subscriptionId` 도 그 값). 앱은 월간이라고 했는데 Google 이 연간이라고 하면 연간이다.
- 순서: Google 조회 → 플러스 상품 → PENDING 거절 → `obfuscatedExternalAccountId`(소문자 비교) → 토큰·`linkedPurchaseToken` 소유 → **acknowledge** → 원장 쓰기·커밋. 소유 확인을 통과하지 못한 구매는 확인하지 않는다(남의 구매를 우리가 확정하지 않는다 — 진짜 주인이 확인한다). 2026-11-10: 옛 토큰(`linkedPurchaseToken`)이 다른 회원 것이어도 **이 회원이 산 구매**(obfuscated 일치)면 소유 확인을 통과한다 — acknowledge 뒤에 옛 회원 행에서 떼고 이 회원에게 붙인다(32-10).
- acknowledge 는 `acknowledgementState` 가 `ACKNOWLEDGEMENT_STATE_PENDING` 이고 상태가 **`EXPIRED` 가 아닐 때만** 한다 — 끝난 구매는 대개 확인하지 않아 자동 환불된 것이라 확인할 것이 없다. acknowledge 가 404·410 이면 400(구매 없음), 실패(503)면 원장에 쓰지 않는다 → 앱이 finishTransaction 하지 않고 다시 확인한다. 두 회원이 같은 토큰을 동시에 확인해 UNIQUE 로 409 가 나도 acknowledge 는 이미 나갔을 수 있다 — 먼저 커밋한 회원의 구매라 환불되지 않는 편이 맞다.
- `linkedPurchaseToken` 의 '갈아 끼우기'는 구독 행이 회원당 하나(1:1)라 **이 회원 행의 `store_purchase_token` 을 새 토큰으로 덮는 것**이다. 그 뒤 옛 토큰의 알림은 원장에 없는 토큰 → Google 미호출로 버려진다.
- `subscriptionState` 는 `SUBSCRIPTION_STATE_` 접두를 떼고 비교한다. 모르는 상태는 active 로 두고 기간(`expiryTime`)으로 판단한다(32-9 Apple 과 같은 기본값).
- **자동 갱신 꺼짐**: proto3 JSON 은 `false` 를 싣지 않아 꺼지면 `autoRenewEnabled` 가 아예 빠진다 — `true` 일 때만 켜진 것으로 보고, `cancel_at_period_end = 켜짐이 아님`.
- `expiryTime` 은 RFC 3339 를 직접 읽는다 — 운영 3.10 의 `fromisoformat` 은 `Z`·9자리 소수 초를 못 읽는다. 못 읽으면 '만료 모름' → 지금 끝남.
- `store_environment` = 응답에 `testPurchase` 키가 있으면 `Test`, 아니면 `Production`. `is_trial` 은 항상 false(체험 오퍼 없음).
- 심사용 플러스(`grant_review_plus`)는 Play 토큰이 있는 회원에게도 붙지 않는다(Apple 거래가 있을 때와 같은 이유).
- ⚠️ **한 회원이 두 스토어 구독을 동시에 가지면** 행이 하나라 마지막에 확인·알림을 받은 쪽이 상태를 쓴다(다른 스토어의 식별자는 지우지 않는다). 드문 경우라 그대로 두었다 — 생기면 '플러스 회원에게 다른 플랫폼 구매 버튼을 숨기는 것'이 먼저다.

**알림 (33-4)**: `packageName` 확인을 원장 조회보다 먼저 한다. 원장에 있는데 Google 이 모르는 토큰(404·410)은 200 으로 닫고 원장을 건드리지 않는다(32-9 와 같은 판단). 재조회 결과가 플러스 상품이 아니거나 PENDING 이면 원장을 건드리지 않고 200. 요청 스키마는 `message` 의 모양도 강제하지 않는다(`{"message": 42}` 도 200). 결과 라벨(ignored·unknown·not-found·updated)은 로그에만 남긴다.

**어댑터 (`services/play_client.py`)**: 서비스 계정 자격 증명은 프로세스에 하나 두고 액세스 토큰(1시간)을 만료 전까지 재사용한다. 토큰 교환 타임아웃은 10초로 줄였다(google-auth 기본 120초 — Pub/Sub push 응답 기한을 넘긴다). acknowledge 는 **204**(본문 없음)를 준다 — 200·204 둘 다 성공이다(2026-10-15 첫 실구매에서 204 를 503 으로 바꿔 앱이 "확인할 수 없어요"를 띄웠다. Google 쪽 확인은 이미 끝나 다시 확인하면 ACKNOWLEDGED 라 건너뛰고 붙는다). ⚠️ Google 은 형식이 틀린 토큰에 **400('Invalid Value')** 을 주는 것으로 알려져 있는데, 계약(200·204·404·410 만 답이 정해진 응답)대로 **503** 으로 둔다 — 실기기 구매로 실측한 뒤 400 을 '구매 없음'으로 옮길지 정한다. 앱이 보내는 토큰은 실제 구매에서 온 것이라 정상 경로에는 영향이 없다.

**약관 1.5 (33-6)**: 직전 버전은 `consent_service._ACCEPTED_PREVIOUS_VERSIONS`(terms·privacy 에 `1.4`)로 받는다. `ensure_current_version` 공용이라 가입 외의 `POST /me/consents` 도 1.4 를 받지만, 받은 버전 그대로 기록하므로 증빙은 거짓이 되지 않는다. `is_current` 는 1.4 에 false 그대로다. 1.5 를 보내는 iOS·Android 빌드가 깔리면 이 집합에서 1.4 를 뺀다.

**운영 반영 전**: 운영 `.env` 에 `GOOGLE_PLAY_SERVICE_ACCOUNT_B64`(없으면 verify·알림 재조회 503 — 기동은 된다) · 배포는 `--migrate`(0032) · Pub/Sub push 구독의 엔드포인트 `https://api.kcalai.link/api/billing/play/notifications`, **확인 기한(ackDeadline) 30초 이상**(토큰 교환 + 조회가 최악 20초) · 서비스 계정에 Play Console 권한 · 라이선스 테스터 구매로 verify 200(`store_environment=Test`) 실측.

**테스트**: `tests/test_play_purchase.py` 68건(Google 미호출 — 서비스는 `play_client.get_subscription`·`acknowledge` 를, 어댑터는 `requests.request`·`requests.Session.request` 를 대체) · `tests/test_consent_version.py` +3건(1.4·1.5 가입 통과와 받은 버전 그대로 기록, 1.3 거절). 방어 유효성은 되돌려 확인했다 — 원장 확인보다 Google 조회를 먼저 하거나, obfuscated 대조·linked 소유 확인·PENDING 거절·'만료 모름 = 지금 끝남'을 빼면 각각 1~3건이 실패한다. 전체 605건 — 로컬 3.13·운영 3.10 둘 다 통과.

## 34. 출처 링크 — 의료 정보의 원문으로 가는 길 (2026-10-20 확정 — 테이블 없음)

> **2026-10-20 App Store 1.4.1 반려**(Safety: Physical Harm, 1.0(10)): "건강·의료 계산, 참고 정보, 웰니스 리포트에 출처가 없다. 출처를 **링크처럼** 앱 안에 넣고, 사용자가 **쉽게 찾을 수 있게** 하라." 근거 문장(가이드 `sources`·검사 `source`·나트륨 `basis`)은 이미 있었지만 **링크가 없었고**, 질환 도감 안쪽에만 있어 심사관이 찾지 못했다.

### 34-1. 원칙

- **근거 문장은 바꾸지 않는다.** 문장은 쪽수까지 담은 사람용 기록이고, 링크는 그 문장에 나온 문헌을 `services/citations.py` 의 목록에서 **이름으로 찾아** 붙인다. 문장 하나에 여러 문헌이 이어 붙어도(`…1권 p101·105, 2권 p114 · KDIGO 2024`) 전부 걸린다.
- **새 문헌을 근거 문장에 쓰면 `CITATIONS` 에도 넣는다.** 빠지면 링크만 조용히 사라져 이번 반려 상태로 돌아간다 — `tests/test_citations.py` 가 화면에 나가는 근거 문장 전부(가이드·검사·나트륨 기준선·참고치·등급 고지)를 돌려 링크 없는 문장을 잡는다.
- **판정만 내려가는 응답**(경고 문장·추천 등급)은 문장에 문헌 이름이 없다 → 질환 코드로 근거 문헌을 붙인다(`for_conditions` — ckd: 대한신장학회 1·2권, hypertension: 대한고혈압학회 2026, diabetes: 대한당뇨병학회 2025). 근거 문서가 없는 질환은 비운다.
- **앱이 직접 쓰는 근거는 앱이 갖는다** — 목표 칼로리 계산식(Mifflin-St Jeor)과 식약처 식품영양성분 DB. 서버 목록에는 서버가 쓰는 문헌만 둔다(옵션 A, 2026-10-20 사용자 결정).
- 링크는 2026-10-20 에 하나씩 열어 확인했다. 학회 PDF 주소는 자주 바뀌니 깨지면 `url` 만 고친다.

### 34-2. 계약 (전부 덧붙이는 필드 — 옛 앱은 무시한다)

`CitationLink = {title, publisher, url}`

| API | 필드 | 내용 |
|---|---|---|
| `GET /api/guides/{condition}` | `axes[].citations` | 그 축 `sources` 문장의 문헌 |
| `GET /api/me/lab-panels` | `panels[].citations` | 항목 `source` 의 문헌. 혈압(사용자 입력)은 `[]` |
| `GET /api/me/labs` | `results[].citations` | 같은 규칙 |
| `GET /api/me/summary`·`/trends` | `nutrients.citations` | 축들의 `basis`·`notice` 의 문헌 + 칼륨·인 축이 있으면 **KDOQI 2020**(앱이 그리는 "하루 상한 없음"의 근거 — 비투석이면 basis·notice 어디에도 없다) |
| `GET /api/me/report` | `citations` (최상위) | `nutrients.citations` + 실린 검사 항목의 문헌. 민감정보를 싣지 않은 리포트는 `[]`(질환 기준의 출처만 남으면 질환을 짐작할 수 있다) |
| `POST /api/nutrition/warnings` | `citations` (최상위) | 질환 경고의 질환 코드로. 알러지 경고만이면 `[]` |
| `GET /api/recommendations` | `citations` (최상위) | 사용자 질환 코드로 |
| **`GET /api/citations`** (신규, Bearer) | `{citations}` | 서버 문헌 전체 — 앱 '근거와 출처' 화면. 공개 정보라 동의 불필요(가이드와 같은 판단) |

나트륨 등급 고지(`SODIUM_TIER_NOTICE`)에 "대한고혈압학회 진료지침 2026"을 넣었다 — 상한이 누구의 기준인지 문장에 없어서 링크를 걸 수 없었다.

**테스트**: `tests/test_citations.py` 49건(근거 문장 전수·다문헌 표기·순서·중복·URL 형식·가이드 축) + 응답 수준 4건(`test_day_nutrition`·`test_diabetes_food_rules`·`test_recommendation_ckd_integration`·`test_sensitive_read_gating`). 전체 660건 — 로컬 3.13·운영 3.10 둘 다 통과.

## 35. 스토어 결제 원장 — 결제 1건마다 1행 (2026-10-23 — 리비전 0033 `store_transactions`)

> 사용자 요청(2026-10-23): "결제 이력도 남아야 한다." 32·33장은 `user_subscriptions` **한 행을 덮어써** 지금 상태만 남겼다 — 언제 얼마가 청구됐고 언제 환불됐는지가 우리 DB 에 없었다(스토어 콘솔에만).
> ⚠️ **처리방침 1.5 와 충돌한다** — "인앱 구독의 결제 기록은 Apple 또는 Google이 보관하며, 회사는 결제 정보를 보관하지 않습니다"·"플러스 구독 정보는 회원 탈퇴 시 파기". 그래서 **처리방침 1.6**(앱 `constants/legal.ts`, 서버 `PRIVACY_VERSION`)을 함께 만들었고, **1.6 시행일(`PRIVACY_EFFECTIVE_DATE`)에 이 원장과 함께 배포한다** — 그 전에 배포하지 않는다.

### 35-1. 무엇을 남기나

| 컬럼 | App Store | Google Play |
|---|---|---|
| `transaction_id` | `transactionId`(갱신마다 새 값) | `orderId`(`GPA.…`, 갱신마다 `..0`·`..1`) |
| `product_id` | `productId` | 주문 `lineItems[0].productId` |
| `environment` | 조회한 환경(`Production`·`Sandbox`) | `Production`·`Test`(구독 응답의 `testPurchase`) |
| `status` | `paid` · `refunded`(`revocationDate` 있음) | `PROCESSED`·`PENDING_REFUND` → `paid` · `REFUNDED` → `refunded` · `PARTIALLY_REFUNDED` → `partially_refunded` · `PENDING` → `pending` · `CANCELED` → `canceled` |
| `purchased_at` | `purchaseDate` | `createTime` |
| `period_end` | `expiresDate` | `subscriptionDetails.servicePeriodEndTime` |
| `amount`·`currency` | `price`(밀리 단위 — 4900000 = 4,900원)·`currency` | `total`(세금 포함 낸 금액, Money `units`+`nanos`)·`currencyCode` |
| `refunded_at` | `revocationDate` | `orderHistory.refundEvent.eventTime`(부분 환불이면 마지막 `partialRefundEvents` 시각) |

`(provider, transaction_id)` UNIQUE — 같은 거래를 몇 번 다시 받아도 한 행이고 상태(환불 등)만 갱신된다. 카드 번호 등 결제 수단은 여전히 받지 않는다(스토어가 주지 않는다).

### 35-2. 언제 쓰나 — 32·33장의 재조회에 얹는다

- **App Store**: 구매 확인·알림마다 `GET /inApps/v2/history/{originalTransactionId}`(거래 이력, `revision` 페이지 끝까지)를 불러 **그 구독의 거래 전부**를 upsert 한다. 알림 하나를 놓쳐도 다음 알림·확인이 빈 거래를 채운다(자기치유). 거래 이력은 그 Apple ID 의 이 앱 거래 전부라 **`originalTransactionId` 가 이 구독인 것만** 넣는다.
- **Google Play**: 구매 확인·RTDN 마다 플러스 line item 의 `latestSuccessfulOrderId`(없으면 `latestOrderId`)로 `orders.get` 을 불러 그 주문을 upsert 한다. 갱신은 RTDN 마다 새 주문이 최근 주문이 되어 남고, 환불은 대개 해지와 함께 와(REVOKED) 재조회가 그 주문을 다시 본다. ⚠️ **지난 주문 하나만 따로 환불되면 안 잡힌다**(`shortcut:` 주석 — 필요해지면 RTDN `voidedPurchaseNotification.orderId` 로 재조회). 서비스 계정에 Play Console **'재무 데이터 보기'** 권한이 필요하다(없으면 403 → 503).
- 본문을 믿지 않는 규약(29장)은 그대로다 — 원장 값은 전부 우리 키로 다시 물은 응답에서 온다. 원장에 없는 거래·토큰의 알림은 여전히 스토어를 부르지 않는다.

### 35-3. 실패하면 — 원장을 못 쓰면 구독도 쓰지 않는다

거래 이력·주문 조회가 503 이면 구독 행도 커밋하지 않는다 → 앱은 finishTransaction 하지 않고 다시 확인하고, 스토어는 알림을 재전송한다(24장 "원장이 먼저다"와 같은 판단). **Google 은 주문 조회를 acknowledge 전에 한다** — 확인부터 하면 끝내 원장을 못 쓸 때 돈은 나가고 플러스는 없는 상태가 남는다. 확인 전이면 Google 이 3일 뒤 자동 환불한다. 주문이 없다(404·410)는 답은 막지 않는다 — 플러스는 붙이고 에러 로그를 남긴다(Google 이 스스로 알려 준 주문 번호라 다음 RTDN 에서 다시 본다).

### 35-4. 탈퇴 — 소프트 딜리트, 결제일로부터 5년 뒤 파기 (2026-10-23 사용자 결정)

사용자 결정: "탈퇴할 때 기록도 지워 주되, 소프트 딜리트로 서버에 남겨 둔다." 탈퇴하면 `deleted_at` 을 찍고 `user_id` 를 NULL 로 끊는다(users 행이 물리 삭제되므로 FK 를 남길 수 없다). 어떤 API 도 이 테이블을 읽지 않으니 삭제 처리된 행은 어디에도 보이지 않는다. 다시 받은 거래로 upsert 할 때 **`user_id`·`deleted_at` 은 덮지 않는다** — 같은 Apple ID·Google 계정으로 새로 가입한 회원에게 탈퇴 회원의 결제 기록을 잇거나 되살리지 않는다. (예외 하나 — 32-10: 다른 회원 계정에서 다시 산 구독을 옮길 때, 산 회원의 토큰이 찍힌 거래가 옛 회원 번호로 적혀 있으면 산 회원으로 바꾼다. 탈퇴로 끊긴 행은 대상이 아니다.)

- **파기**: `subscription_service.purge_expired_store_transactions` 가 `deleted_at` 이 있고 결제일(`purchased_at`, 없으면 `created_at`)이 **5년**(`STORE_LEDGER_RETENTION_YEARS`, 전자상거래법 시행령 제6조 대금결제 기록) 지난 행을 물리 삭제한다. cron 줄을 새로 만들지 않고 매일 도는 `scripts/purge_expired_auth.py`(UTC 20:00)에 얹었다. 탈퇴하지 않은 회원의 기록은 지우지 않는다.
- **처리방침 1.6** 이 이를 사실대로 적는다 — 8항 "회원 탈퇴 후에도 결제일로부터 5년이 지날 때까지 보존 … 회원 정보와의 연결을 끊고 삭제 처리하여 서비스에서 더 이상 조회되지 않게 하고, 다른 개인정보와 분리하여 보관하다가 보존 기간이 지나면 파기", 9항 파기 절차에 그 예외. **'파기'라고 쓰지 않는다** — 소프트 딜리트는 개인정보 보호법 제21조의 파기가 아니라서, 파기라고 쓰면 거짓 고지다. 분리 보관 인정 여부 등은 `LEGAL_COMPLIANCE.md` 5-3.
- `payments`(토스 원장)는 그대로 익명화만 한다(토스 실결제 0건).

### 35-6. 처리방침 1.6 과 배포 순서

1. 처리방침 1.6 공지(시행 7일 전 — 15항). 공지가 늦어지면 `PRIVACY_EFFECTIVE_DATE` 를 민다.
2. **시행일에** `/kcal-release web` 으로 서버(`--migrate` 0033)와 웹(1.6 문서)을 함께 배포한다. 서버 `PRIVACY_VERSION`=1.6, 이미 깔린 앱 빌드가 보내는 1.5 는 `_ACCEPTED_PREVIOUS_VERSIONS` 로 받는다.
3. 앱 번들의 처리방침 문구는 다음 네이티브 빌드(iOS 1.0.1·Android 다음 버전)부터 1.6 이다. 그 빌드가 깔리면 1.5 를 받는 집합에서 뺀다.

### 35-5. 하지 않은 것

- 앱 화면(결제 내역)에 보여 주지 않는다 — `/payments` 는 토스 원장이고 진입점이 숨겨져 있다.
- 배포 전 구매의 소급: App Store 는 다음 알림·확인 때 거래 이력 전체가 들어온다. Google 은 그때의 최근 주문만 들어온다(2026-10-23 기준 Play 실결제 0건 — 테스트 주문 1건뿐).

**테스트**: `tests/test_appstore_purchase.py` +8건(구독 거래만 기록·환불은 같은 행·이력 실패 시 구독도 안 씀·**탈퇴 소프트 딜리트와 재연결·되살림 금지**·**5년 지난 삭제 행만 파기(활성 회원 기록은 남김)**·윤년·이력 페이지 넘김·없음) · `tests/test_play_purchase.py` +13건(주문 기록·**주문 조회는 acknowledge 전**·주문 없음은 막지 않음·갱신 추가와 환불 표시·모르는 토큰은 주문 미조회·Money 파싱·어댑터) · `test_account_service` FK 대조에 `store_transactions` · `test_consent_version` 처리방침 1.6(1.5 가입도 받음). 방어 유효성은 되돌려 확인했다 — `user_id` 를 덮거나, 주문 조회를 acknowledge 뒤로 옮기거나, 다른 구독 거래를 거르지 않거나, 탈퇴 때 `deleted_at` 을 안 찍거나, 파기에서 `deleted_at` 조건을 빼면 각각 실패한다. 2026-10-23 실제 응답(샌드박스 구독 거래 10건·Play 테스트 주문 1건)으로 행 변환을 확인했다(DB 미기록). 전체 690건 — 로컬 3.13·운영 3.12 둘 다 통과.
