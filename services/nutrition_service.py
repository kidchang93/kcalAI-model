from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from database import SessionLocal
from log_utils import get_logger
from models.health_model import FoodNutrition
from services.errors import NotFoundError
from services import chronic_food_rules, ckd_food_rules, citations, meta_service
from services.food_synonyms import expand_variants
from services.serving_size import parse_serving_size_g
from services.subscription_service import consume_estimate_quota
from services.gemini_nutrition_service import (
    NutritionEstimationError,
    NutritionEstimationUnavailable,
    estimate_by_label,
)


class FoodNotFoundError(NotFoundError):
    """데이터셋·llm 캐시·신규 추정이 모두 실패했을 때. 전역 핸들러가 404 로 변환한다 (19장)."""


# pg_trgm similarity 하한. 실측(YOLO 721라벨 대조): 0.3 미만 구간은 오매칭이 다수
# (새우만두→새우탕, 계란말이→계란빵)라 초기값 0.3 을 유지한다 (13장).
SIMILARITY_THRESHOLD = 0.3

# 실측·감수 데이터셋. 유사도 매칭까지 허용하는 1패스 대상이다 (13·14장).
DATASET_SOURCES = ("mfds", "curated", "mfds_processed", "mfds_raw")

# LLM 추정 행. 2패스에서 **정확·정규화 일치만** 허용한다 — 추정값에 유사도 매칭을 얹으면
# 추정 오차가 엉뚱한 라벨로 번진다("파에야" 추정값이 "파이"를 먹는 식) (19장).
LLM_SOURCE = "llm"

_NOT_FOUND_MESSAGE = "일치하는 음식을 찾지 못했습니다. 칼로리를 직접 입력해주세요."
_UNAVAILABLE_MESSAGE = "지금은 영양 정보를 계산할 수 없습니다. 잠시 후 다시 시도해주세요."

logger = get_logger(__name__)


class NutritionUnavailableError(RuntimeError):
    """추정 백엔드 장애. api 가 503 으로 변환한다 — 미매칭(404)과 구분한다 (19장)."""


def estimate_nutrition(
    db: Session, food_label: str, user_id: int | None = None
) -> tuple[FoodNutrition, bool]:
    """영양 조회. 1패스 데이터셋 → 2패스 llm 캐시 → 실패 시 LLM 1회 추정·적재 (19장).

    조회 경로에 LLM 은 없다. 미등록 라벨만 **한 번** 추정해 food_nutrition(source='llm')
    으로 동결하고, 이후 같은 라벨은 그 행을 그대로 읽는다 — 같은 음식은 항상 같은 값이다.

    `user_id` 가 있으면(사용자 요청) LLM 추정을 회원별 하루 상한으로 센다 — 넘으면 404(수동 입력).
    prewarm 은 넘기지 않는다 — 사진 인식 쿼터가 이미 묶는다(사진당 최대 10라벨).

    반환의 두 번째 값(cached)은 기존 행을 읽었으면 True, 이번에 새로 추정·적재했으면 False.
    """
    label = food_label.strip()

    dataset_row = _find_in_dataset(db, label)
    if dataset_row is not None:
        return dataset_row, True

    # 이미 추정·동결해 둔 llm 행 — 유사도(trgm)를 쓰지 않는 것이 핵심이다. llm 행은 근사값이라,
    # 유사도 매칭을 허용하면 한 번 잘못 추정된 값이 이름이 비슷한 다른 음식들까지 오염시킨다 (19장).
    cached_row = _exact_or_spaceless(db, label, (LLM_SOURCE,))
    if cached_row is not None:
        return cached_row, True

    if user_id is not None:
        if not consume_estimate_quota(db, user_id):
            logger.info(f"nutrition estimate daily limit user_id={user_id}")
            raise FoodNotFoundError(_NOT_FOUND_MESSAGE)
        # 추정이 실패(404·503)로 끝나도 센 것은 남겨야 한다 — 음식 아닌 이름을 쏟아붓는 것도 막는다.
        db.commit()

    return _estimate_and_store(db, label), False


def prewarm_labels(food_labels: list[str]) -> None:
    """인식 후보 라벨들을 미리 조회·적재한다 — predict가 백그라운드로 호출한다 (19장).

    사용자는 후보 하나만 고르지만 나머지도 **버리기 아까운 인식 결과**다. 여기서 미리
    추정·적재해 두면 데이터가 쌓이고, 사용자가 어느 후보를 고르든 estimate가 캐시 히트한다.

    - 이미 데이터셋·llm 캐시에 있으면 **LLM을 타지 않는다** (대부분의 라벨이 여기서 끝난다).
    - 실패(음식 아님·게이트 탈락·Gemini 장애)는 **삼킨다** — 백그라운드라 사용자 응답에
      영향을 주면 안 되고, 적재 실패는 다음 요청에서 다시 시도되면 그만이다.
    - 요청 세션은 응답과 함께 닫히므로 **자체 세션**을 연다.
    """
    db = SessionLocal()
    try:
        for label in food_labels:
            clean = label.strip()
            if not clean:
                continue
            try:
                estimate_nutrition(db, clean)
            except (FoodNotFoundError, NutritionUnavailableError) as error:
                logger.info(f"prewarm skip label={clean} ({type(error).__name__})")
            except Exception as error:  # 백그라운드 작업이 요청을 깨뜨리면 안 된다.
                db.rollback()
                logger.error(f"prewarm 실패 label={clean}: {type(error).__name__}")
    finally:
        db.close()


def _find_in_dataset(db: Session, food_label: str) -> FoodNutrition | None:
    """식약처 DB 조회: 정확 → 공백 제거 → '_' 뒤 이름 정확 → pg_trgm 유사도(앞 재료만 맞혔으면 뒤 이름).

    각 단계는 동의어 변형 후보 전체(expand_variants)를 대상으로 한다 —
    "계란찜"은 정확 일치 단계에서 이미 "달걀찜" 행을 찾는다.
    반환 food_label 은 매칭된 DB 행의 이름이다 (요청 라벨과 다를 수 있음).
    """
    # 1·2단계: 변형 후보를 순서대로 — 원 라벨이 항상 우선한다.
    exact = _exact_or_spaceless(db, food_label, DATASET_SOURCES)
    if exact is not None:
        return exact

    variants = expand_variants(food_label)

    # 2b단계: 식약처 라벨은 "카테고리_이름" 패턴이다("과ㆍ채주스_사과주스"). 접두어가
    # trgm 유사도를 깎아 짧은 라벨이 오폭하므로("토마토주스"→케첩), '_' 뒤 이름과의
    # 정확(공백 무시) 일치를 유사도보다 먼저 본다.
    for variant in variants:
        suffix_match = db.scalar(
            select(FoodNutrition)
            .where(
                func.replace(func.split_part(FoodNutrition.food_label, "_", -1), " ", "")
                == variant.replace(" ", ""),
                FoodNutrition.source.in_(DATASET_SOURCES),
            )
            .order_by(FoodNutrition.id.asc())
            .limit(1)
        )
        if suffix_match is not None:
            return suffix_match

    # 3단계: 변형 후보 전체에서 유사도 최고 1건. 변형 내부는 쿼리가 낮은 id 를,
    # 변형 간 동률은 앞선 변형을 우선한다 — 같은 라벨은 항상 같은 행 (결정성, 13장).
    best: tuple[float, FoodNutrition] | None = None
    for variant in variants:
        similarity = func.similarity(FoodNutrition.food_label, variant)
        similar = db.execute(
            select(FoodNutrition, similarity)
            .where(
                similarity >= SIMILARITY_THRESHOLD,
                FoodNutrition.source.in_(DATASET_SOURCES),
            )
            .order_by(similarity.desc(), FoodNutrition.id.asc())
            .limit(1)
        ).first()
        if similar is None:
            continue

        row, score = similar[0], float(similar[1])
        if best is None or score > best[0]:
            best = (score, row)

    # 4단계(2026-10-17): 한국어 음식 이름은 **뒤가 요리**다(소고기쌀국수·김치볶음밥). trgm 은 문자열
    # 앞을 공백으로 채워 세므로 앞쪽 재료가 이긴다 — "소고기쌀국수"가 소고기 0.375 · 쌀국수 0.222 로
    # 생고기(나트륨 51 mg)가 됐다(쌀국수 1,650 mg). 유사도 결과가 요리 부분(이름 끝 두 글자)을 담고
    # 있으면 그대로 쓰고("참치김밥"→김밥_참치), 앞 재료만 맞혔으면 라벨이 **그 이름으로 끝나는** DB 행 중
    # 가장 긴 것(2글자 이상)으로 바꾼다. LIKE 는 '_'가 와일드카드라 right() 로 비교한다.
    compact = food_label.replace(" ", "")
    if best is not None and compact[-2:] in best[1].food_label.replace(" ", ""):
        return best[1]

    name = func.replace(FoodNutrition.food_label, " ", "")
    tail_match = db.scalar(
        select(FoodNutrition)
        .where(
            FoodNutrition.source.in_(DATASET_SOURCES),
            func.length(name).between(2, len(compact) - 1),
            func.right(compact, func.length(name)) == name,
        )
        .order_by(func.length(name).desc(), FoodNutrition.id.asc())
        .limit(1)
    )
    if tail_match is not None:
        return tail_match

    return best[1] if best is not None else None


def _exact_or_spaceless(db: Session, food_label: str, sources: tuple[str, ...]) -> FoodNutrition | None:
    """변형 후보 전체에서 정확 일치를 먼저, 없으면 공백 무시 일치를 본다. 같으면 낮은 id."""
    variants = expand_variants(food_label)

    for variant in variants:
        exact = db.scalar(
            select(FoodNutrition)
            .where(FoodNutrition.food_label == variant, FoodNutrition.source.in_(sources))
            .order_by(FoodNutrition.id.asc())
            .limit(1)
        )
        if exact is not None:
            return exact

    for variant in variants:
        normalized = db.scalar(
            select(FoodNutrition)
            .where(
                func.replace(FoodNutrition.food_label, " ", "") == variant.replace(" ", ""),
                FoodNutrition.source.in_(sources),
            )
            .order_by(FoodNutrition.id.asc())
            .limit(1)
        )
        if normalized is not None:
            return normalized

    return None


def _estimate_and_store(db: Session, food_label: str) -> FoodNutrition:
    """LLM 으로 1회 추정해 food_nutrition(source='llm')에 적재하고 그 행을 반환한다 (19장).

    적재는 ON CONFLICT DO NOTHING 이다 — 같은 라벨이 동시에 요청돼도 행은 하나만 남고,
    진 쪽은 이긴 쪽의 행을 그대로 읽는다(값이 갈라지지 않는다). 이미 실측(mfds 등) 행이
    있는 라벨도 충돌로 스킵되므로 실측값을 절대 덮지 않는다.
    """
    try:
        estimated = estimate_by_label(food_label)
    except NutritionEstimationError as error:
        # 음식이 아니거나 게이트 탈락 — DB에 남기지 않고 수동 입력으로 유도한다.
        raise FoodNotFoundError(_NOT_FOUND_MESSAGE) from error
    except NutritionEstimationUnavailable as error:
        # Gemini 재시도 소진·키 없음. 라우트는 503 문구만 내리므로 원인은 여기에만 남는다.
        logger.error(f"nutrition estimate unavailable label={food_label}: {error!r}")
        raise NutritionUnavailableError(_UNAVAILABLE_MESSAGE) from error

    db.execute(
        insert(FoodNutrition)
        .values(
            food_label=food_label,
            kcal_per_serving=estimated.kcal_per_serving,
            serving_desc=estimated.serving_desc,
            # Gemini 가 준 serving_desc("1인분(약 350g)")에서 1인분 무게를 뽑는다. 못 뽑으면 None.
            # 프롬프트는 건드리지 않는다 — 기존 serving_desc 파싱으로 충분하다 (19장).
            serving_size_g=parse_serving_size_g(estimated.serving_desc),
            carbs_g=estimated.carbs_g,
            protein_g=estimated.protein_g,
            fat_g=estimated.fat_g,
            # sugar/sodium/potassium/phosphorus 는 실측 전용 컬럼이라 비운다 (12장).
            # food_group 도 비운다 — 추천 후보 풀(source='mfds')에 llm 행은 들어가지 않는다.
            source=LLM_SOURCE,
        )
        .on_conflict_do_nothing(index_elements=["food_label"])
    )
    db.commit()

    stored = db.scalar(select(FoodNutrition).where(FoodNutrition.food_label == food_label))
    if stored is None:
        # 적재 직후 조회가 비는 건 정상 경로에 없다(충돌이어도 상대 행이 있어야 한다).
        raise FoodNotFoundError(_NOT_FOUND_MESSAGE)

    logger.info(
        f"nutrition estimate stored label={food_label} kcal={stored.kcal_per_serving} "
        f"source={stored.source}"
    )
    return stored


def get_record_warnings(db: Session, user_id: int, food_labels: list[str]) -> list[dict]:
    """기록 직전 알러지·질병 경고 판정 (DATA_MODEL.md 16장, docs/CKD_NUTRITION.md 3-3).

    - 알러지: exclude_keywords 이름 매칭 (기존).
    - 질병: 영양 제한 태그(low_sodium/low_potassium/low_phosphorus)가 있는 질병
      (신장병·고혈압)은 대한신장학회 지침 분류로 어느 영양소가 높은지(nutrient)까지 알려준다.
      그 외 질병(당뇨·임신·암)은 기존 exclude_keywords 이름 매칭.
    키워드 사전은 노출하지 않고 걸린 키워드 1개(matched_keyword)만 내려준다.
    """
    # 입력 순서를 보존하며 중복 라벨을 제거한다 (16장 — 서버 dedupe).
    labels = list(dict.fromkeys(food_labels))

    # 라벨별 실측 행을 한 번만 조회해 재사용한다 (라벨은 최대 10개).
    measured = {label: measured_nutrition_for(db, label) for label in labels}

    warnings: list[dict] = []
    # 축(nutrient)까지 포함해 dedupe — 같은 음식이 칼륨·인 두 축에 걸리면 각각 알린다.
    seen: set[tuple[str, str, str, str | None]] = set()

    def add(
        source: str,
        code: str,
        label_ko: str,
        matched: str,
        label: str,
        nutrient: str | None,
        nutrient_mg: float | None = None,
        tier: str | None = None,
    ):
        key = (source, code, label, nutrient)
        if key in seen:
            return
        seen.add(key)
        warnings.append(
            {
                "source": source,
                "code": code,
                "label": label_ko,
                "matched_keyword": matched,
                "matched_label": label,
                "nutrient": nutrient,
                "nutrient_mg": nutrient_mg,
                # 수치의 단위. 당류만 g 다 — 앱이 "1인분 27g"처럼 그대로 붙여 쓴다.
                "nutrient_unit": _axis_unit(nutrient) if nutrient is not None else None,
                "tier": tier,
            }
        )

    for allergen in meta_service.list_user_allergen_types(db, user_id):
        for label in labels:
            matched = meta_service.match_exclude_keyword(label, allergen.exclude_keywords)
            if matched is not None:
                add("allergy", allergen.code, allergen.label_ko, matched, label, None)

    # 칼륨 과일 분류가 병기에서 갈린다(보존기는 귤·포도가 저칼륨) — 한 번만 읽는다.
    on_dialysis = ckd_food_rules.uses_dialysis_fruit_table(meta_service.get_user_ckd_stage(db, user_id))

    for condition in meta_service.list_user_condition_types(db, user_id):
        tags = set(condition.dietary_tags)
        nutrient_axes = [axis for axis in ckd_food_rules.WARNING_AXES if axis[0] in tags]
        if nutrient_axes:
            # 영양 제한 질병 — 지침 분류로 축별 경고 (exclude_keywords 는 이 축들에 흡수됨).
            for label in labels:
                for _tag, nutrient, _display in nutrient_axes:
                    matched = _ckd_axis_match(nutrient, label)
                    nutrient_mg = _axis_measured_mg(measured[label], nutrient)
                    tier = _axis_tier(
                        nutrient, label, nutrient_mg, condition.code, matched, on_dialysis
                    )

                    # 이름에 안 걸려도 **실측이 높으면** 알린다 — 지침 키워드 목록은 원물 중심이라
                    # 요리명(예: 감자탕이 아닌 '알감자조림')이 새어 나간다. 추천의 이름+실측
                    # 이중 방어(3-2)를 경고에도 대칭으로 적용한다 (3-5).
                    if matched is None and tier != "high":
                        continue

                    add(
                        "condition",
                        condition.code,
                        condition.label_ko,
                        # 실측만으로 발동하면 걸린 키워드가 없다 — 빈 문자열로 구분한다.
                        matched if matched is not None else "",
                        label,
                        nutrient,
                        nutrient_mg,
                        tier,
                    )
        else:
            # 그 외 질병 — 기존 키워드 매칭 (nutrient 없음).
            for label in labels:
                matched = meta_service.match_exclude_keyword(label, condition.exclude_keywords)
                if matched is not None:
                    add("condition", condition.code, condition.label_ko, matched, label, None)
    return warnings


# 실측이 있어야 판정할 수 있는 축. 당류(sugar)는 이름 축만 쓰므로 여기 없다 — 실측이 없어도
# 판정 자체는 이뤄진다.
_MEASURED_AXES: frozenset[str] = frozenset({"sodium", "potassium", "phosphorus"})


def unmeasured_labels(db: Session, user_id: int, food_labels: list[str], warnings: list[dict]) -> list[str]:
    """질환 축을 **판정하지 못한** 음식. 경고가 없는 것과 안전한 것은 다르다.

    실측이 없고 지침 키워드에도 없으면 경고가 한 건도 나가지 않는다. 그런데 화면에서는
    "경고 없음"과 "안전함"이 똑같이 보인다 — 신장병 환자가 돈까스·보쌈·통닭을 기록하면
    (셋 다 curated 결측 행이다) 아무 말도 나가지 않아 **괜찮다는 뜻으로 읽힌다.**

    근거가 없다는 사실 자체가 사용자가 알아야 할 근거다 (`PRODUCT_STRATEGY.md` §0-1).
    """
    axes = set()
    for condition in meta_service.list_user_condition_types(db, user_id):
        axes.update(
            nutrient
            for tag, nutrient, _label in ckd_food_rules.WARNING_AXES
            if tag in condition.dietary_tags and nutrient in _MEASURED_AXES
        )

    if not axes:
        return []

    warned = {warning["matched_label"] for warning in warnings}
    result: list[str] = []

    for label in dict.fromkeys(food_labels):
        if label in warned:
            continue

        row = measured_nutrition_for(db, label)

        if row is None or all(_axis_measured_mg(row, nutrient) is None for nutrient in axes):
            result.append(label)

    return result


def get_record_warnings_response(db: Session, user_id: int, food_labels: list[str]) -> dict:
    """경고 + 고지문. 등급을 노출하면 고지문을 반드시 함께 내린다 (노출 원칙 — 전 질환 공통).

    나트륨 등급의 1인분 경계(높음 600 mg)는 **지침 컷오프가 아니라** 1일 상한을 끼니로 나눈
    정책값이다. "1일 상한 ÷ 끼니 수"를 지지하는 지침 문장은 확인되지 않았으므로
    (`CHRONIC_NUTRITION_SOURCES.md` §5-6), 그 사실을 고지 없이 등급만 보여주지 않는다.
    """
    warnings = get_record_warnings(db, user_id, food_labels)

    notices: list[str] = []
    if any(w["nutrient"] == "sodium" and w["tier"] is not None for w in warnings):
        notices.append(chronic_food_rules.SODIUM_TIER_NOTICE)
    # 당류 경고에는 등급이 없는 대신 **한계 고지**가 따라간다 (§2-4). 우리는 양만 보고 있고
    # 혈당 반응을 가르는 GI·식이섬유는 DB 에 없다 — 이 사실을 숨기면 수치가 과신을 부른다.
    if any(w["nutrient"] == "sugar" for w in warnings):
        notices.append(chronic_food_rules.DIABETES_LIMIT_NOTICE)

    return {
        "warnings": warnings,
        # 축이 둘 다 걸리면 이어 붙인다 — 앱 계약은 문자열 하나(`notice`)다.
        "notice": " ".join(notices) if notices else None,
        # 판정하지 못한 음식. 앱은 "확인하지 못했다"고 밝힌다 — 침묵을 안전으로 읽지 않게.
        "unmeasured": unmeasured_labels(db, user_id, food_labels, warnings),
        # 질환 경고가 기대는 학회 지침의 원문 링크 (DATA_MODEL 34장). 알러지 경고는 지침 판정이 아니다.
        "citations": citations.for_conditions(
            [w["code"] for w in warnings if w["source"] == "condition"]
        ),
    }


def measured_nutrition_for(db: Session, food_label: str) -> FoodNutrition | None:
    """실측 행 조회 — **정확·공백무시 일치만** 쓴다. 경고 판정과 기록 스냅샷(health_service)이
    같은 규약을 쓴다 — 두 곳이 다르게 찾으면 "경고는 떴는데 합계에는 안 잡히는" 음식이 생긴다.

    estimate(`_find_in_dataset`)와 달리 유사도(trgm) 매칭을 쓰지 않는다. 이름이 비슷한 다른
    음식의 칼륨으로 "높다"고 알리면 틀린 경고가 되고, 경고는 한 번 틀리면 전부 무시된다.
    못 찾으면 None — 그때 판정은 지침 이름 분류만으로 한다.
    """
    return _exact_or_spaceless(db, food_label, DATASET_SOURCES)


def _axis_measured_mg(row: FoodNutrition | None, nutrient: str) -> float | None:
    """축의 1인분 실측값. **당류만 단위가 g** 이다 (`_axis_unit`).

    당류는 그 위에 신뢰 필터가 하나 더 붙는다 — 간식·음료 행의 "1인분"이 제품 한 통·한 판이라
    수치를 그대로 근거로 붙이면 사용자가 먹지도 않은 양이 문장에 실린다
    (`chronic_food_rules.trustworthy_sugar_g`).
    """
    if row is None:
        return None
    if nutrient == "sugar":
        value = row.sugar_g
        return chronic_food_rules.trustworthy_sugar_g(float(value)) if value is not None else None

    value = {
        "sodium": row.sodium_mg,
        "potassium": row.potassium_mg,
        "phosphorus": row.phosphorus_mg,
    }.get(nutrient)
    return float(value) if value is not None else None


def _axis_unit(nutrient: str) -> str:
    """경고 수치의 단위. 당류만 g 이고 나머지는 mg 다 (앱이 이 값으로 표기한다)."""
    return "g" if nutrient == "sugar" else "mg"


def _axis_tier(
    nutrient: str,
    label: str,
    nutrient_mg: float | None,
    condition_code: str,
    name_matched: str | None,
    on_dialysis: bool,
) -> str | None:
    if nutrient == "potassium":
        return ckd_food_rules.potassium_display_tier(label, nutrient_mg, on_dialysis)
    if nutrient == "phosphorus":
        return ckd_food_rules.phosphorus_display_tier(label, nutrient_mg)
    if nutrient == "sodium":
        # **나트륨 등급은 질환에 따라 갈린다.**
        # - CKD: 1인분 경계가 병기마다 달라(비투석 2,000 · 투석 3,000) 등급을 매기지 않는다
        #   (CKD_NUTRITION.md 3-4). 여기서 단일 등급을 매기면 투석 환자에게 과잉 경고가 된다.
        # - 고혈압·당뇨: 병기 구분이 없어 단일 기준이 성립한다 (KSH2026 권고 21 · KDA2025 권고 9,
        #   CHRONIC_NUTRITION_SOURCES.md §1-1·§4-2).
        if condition_code in chronic_food_rules.SODIUM_TIER_CONDITIONS:
            name_tier = "high" if name_matched is not None else None
            return chronic_food_rules.sodium_display_tier(label, nutrient_mg, name_tier)
        return None
    # **당류에는 등급이 없다.** 1인분 기준이 무너진 데이터 위에 경계를 대면 간식·음료가
    # 거의 전부 '높음'이 된다 (`chronic_food_rules.py` 첨가당 절 주석의 2026-07-25 실측).
    return None


def _ckd_axis_match(nutrient: str, label: str) -> str | None:
    # 영양소 축별 고함량 판정 (services/ckd_food_rules.py). 매칭 키워드 또는 None.
    if nutrient == "sodium":
        return ckd_food_rules.sodium_caution(label)
    if nutrient == "potassium":
        return ckd_food_rules.potassium_high_match(label)
    if nutrient == "phosphorus":
        return ckd_food_rules.phosphorus_caution(label)
    if nutrient == "sugar":
        # 당류만 이름 축이 **유일한** 근거다 — 총당류 실측으로 발동하면 지침이 유익하다고 명시한
        # 생과일·흰우유를 경고하게 된다 (CHRONIC_NUTRITION_SOURCES.md §2-2·§5-2).
        return chronic_food_rules.added_sugar_caution(label)
    return None
