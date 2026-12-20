import random
from datetime import date
from math import ceil

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from models.health_model import FoodNutrition
from models.meta_model import AllergenType, ConditionType
from models.recommendation_model import DietRecommendation
from services import citations, ckd_food_rules, health_service, meta_service

MAX_ITEMS = 3
# 12장 확정 범위(30~50) 안에서 고정.
CANDIDATE_POOL_SIZE = 40

# 추천 후보의 최소 열량. **정책값이다** (지침 근거가 아니다).
#
# 추천이 답하는 질문은 "이번 끼니에 뭘 먹을까"인데, 열량이 사실상 없는 항목(아메리카노 9 kcal·
# 허브차 0 kcal)은 그 답이 되지 못한다. 게다가 나트륨·칼륨 정렬에서 0 mg 인 무열량 음료가
# 구조적으로 최상단을 차지해, 신장병·고혈압 사용자일수록 "차 목록"만 보게 된다(실측: 간식
# 추천 3건 중 2건이 0~7 kcal 음료).
#
# 30 kcal 은 "한 입이라도 먹은 것으로 칠 수 있는 최소치"로 잡은 값이다. 후보 풀에서만 빼는
# 것이라 사용자가 차를 직접 기록하는 데는 아무 영향이 없다.
MIN_RECOMMENDABLE_KCAL = 30

# 한 끼 양을 모르는 행은 추천하지 않는다. **정책값이다** (지침 근거가 아니다, 2026-12-20).
#
# 식약처 원본에는 '식품중량'이 영양값 기준량(100 g/ml) 그대로인 행이 있다(19,495행 중 1,213행). 한 끼
# 양이 아니라 100 g 당 값인데 1인분으로 저장돼, 나트륨이 실제보다 낮아 보이고 질환 태그 정렬에서 앞에
# 온다 (김치순두부 100 ml·107 mg ↔ 김치찌개 400 g·1,964 mg). 원본의 '1인(회)분량 참고량' 칸이 전부
# 비어 있어 환산할 근거가 없으므로 후보에서만 뺀다.
#
# 한 그릇 음식은 기준량이 아니어도 너무 작은 행이 있다(메밀묵국 62 ml). 국 및 탕류 중앙값 300 ml 의 절반을
# 하한으로 둔다. 반찬은 작은 게 정상이라 하한이 없다.
NUTRIENT_BASE_G = 100
BOWL_GROUPS = ("국 및 탕류", "찌개 및 전골류", "면 및 만두류", "죽 및 스프류")
MIN_BOWL_SERVING_G = 150

# 이름에 이 글자가 있으면 "변형·상품 행"으로 보고 같은 그룹의 대표 메뉴 뒤로 보낸다. **정책값이다**
# (지침 근거가 아니다, 2026-10-05).
#
# 식약처 음식 DB 의 한 그룹에는 '잔치국수'·'흰죽'·'연근조림' 같은 대표 메뉴와 '닭튀김_마늘 치킨'·
# '감자튀김_포테이트(R)'·'쌀죽(흰죽) 새일미' 같은 변형·제조사 상품 행이 섞여 있다. 질환 태그 정렬만
# 하면 수치가 조금 낮은 상품 행이 앞을 차지해 "이번 끼니에 뭘 먹을까"의 답이 낯선 상품명이 된다.
# 원본은 변형을 '메뉴_변형', 규격·상품명을 '(…)'로 적어서, 이름 모양을 대표성의 대용 신호로 쓴다.
# 실측(로컬): 식사 그룹 후보 2,011개 중 845개가 대표 메뉴이고 14개 그룹 모두에 있다.
#
# 필터가 아니라 **정렬의 첫 키**다 — 대표 메뉴가 쿼터보다 적은 그룹은 변형 행이 채운다. 알러지·
# 칼륨/인 상한은 여전히 필터라 안전성은 이 정렬과 무관하다.
#
# 한계: 이름 모양은 '흔함'이 아니다. '올갱이국' 같은 지역 음식도 대표 메뉴로 잡힌다. 진짜 신호는
# 원본 CSV 의 지역·제조사 컬럼이나 실제 기록 빈도인데, 둘 다 지금 DB 에 없다 — 다음 단계다.
VARIANT_NAME_MARKERS = ("_", "(")

# breakfast/lunch/dinner 는 가능하면 이 계열 1개를 포함한다 (13장 구성 다양성).
STAPLE_GROUPS = ("밥류", "죽 및 스프류")

# 임포트 후 SELECT DISTINCT food_group 실측(25종)으로 확정한 매핑 (DATA_MODEL.md 12장).
# 제외: 장류·양념류/장아찌·절임류/젓갈류(양념·소량 반찬), 원재료성 소수 그룹(수·조·어·육류 등).
_MEAL_GROUPS: tuple[str, ...] = (
    "밥류",
    "죽 및 스프류",
    "국 및 탕류",
    "찌개 및 전골류",
    "면 및 만두류",
    "구이류",
    "볶음류",
    "찜류",
    "조림류",
    "튀김류",
    "전·적 및 부침류",
    "생채·무침류",
    "나물·숙채류",
    "김치류",
)
_SNACK_GROUPS: tuple[str, ...] = (
    "빵 및 과자류",
    "음료 및 차류",
    "유제품류 및 빙과류",
    "과일류",
)
MEAL_FOOD_GROUPS: dict[str, tuple[str, ...]] = {
    "breakfast": _MEAL_GROUPS,
    "lunch": _MEAL_GROUPS,
    "dinner": _MEAL_GROUPS,
    "snack": _SNACK_GROUPS,
}

# 질병 dietary_tags → 오름차순 정렬 컬럼 (12장). 임계값 판정이 아니라 상대 우선순위다.
TAG_SORT_COLUMNS = {
    "low_sodium": FoodNutrition.sodium_mg,
    "low_sugar": FoodNutrition.sugar_g,
    "low_gi": FoodNutrition.sugar_g,
    "low_potassium": FoodNutrition.potassium_mg,
    "low_phosphorus": FoodNutrition.phosphorus_mg,
}

# reason 템플릿에 쓰는 태그별 문구 (13장 — LLM 문장 생성 없음).
TAG_REASON_PHRASES = {
    "low_sodium": "나트륨이 낮은",
    "low_sugar": "당류가 낮은",
    "low_gi": "당류가 낮은",
    "low_potassium": "칼륨이 낮은",
    "low_phosphorus": "인이 낮은",
}


def get_recommendation(
    db: Session,
    user_id: int,
    rec_date: date,
    meal_type: str,
) -> dict:
    """RecommendationResponse 형태의 dict 를 반환한다."""
    # tips 는 현재 질병 기준으로 매 요청 계산한다 (저장 안 함) — 캐시된 추천에도 최신 안내가 붙는다.
    conditions = meta_service.list_user_condition_types(db, user_id)
    stage = meta_service.get_user_ckd_stage(db, user_id)

    def respond(recommendation: DietRecommendation, cached: bool) -> dict:
        return {
            "meal_type": recommendation.meal_type,
            "rec_date": recommendation.rec_date,
            # 저장된 items 가 아니라 상대 등급을 매 요청 얹은 응답용 items 다. 등급을 저장하지 않는
            # 이유는 사용자가 질병을 추가·삭제하면 캐시된 등급이 어긋나기 때문이다 (CKD_NUTRITION.md 3-4).
            "items": _annotate_tiers(recommendation.items, conditions, stage),
            "excluded": recommendation.excluded,
            "tips": _condition_tips(conditions),
            # 등급을 실제로 얹었을 때만 채워지는 고지. 등급 없는 사용자에겐 None.
            "tier_notice": _tier_notice(conditions),
            # 등급·식이 도움말이 기대는 학회 지침의 원문 링크 (DATA_MODEL 34장).
            "citations": citations.for_conditions([condition.code for condition in conditions]),
            "cached": cached,
        }

    cached = db.scalar(
        select(DietRecommendation).where(
            DietRecommendation.user_id == user_id,
            DietRecommendation.rec_date == rec_date,
            DietRecommendation.meal_type == meal_type,
        )
    )
    if cached is not None:
        return respond(cached, True)

    # 남은 칼로리는 summary 와 동일 산식 (target_kcal - consumed, 목표 미설정이면 None).
    remaining_kcal = health_service.get_summary(db, user_id, rec_date)["remaining_kcal"]
    allergens = meta_service.list_user_allergen_types(db, user_id)

    excluded: list[dict] = [
        {"type": "condition", "code": row.code, "label": row.label_ko} for row in conditions
    ] + [
        {"type": "allergen", "code": row.code, "label": row.label_ko} for row in allergens
    ]

    # 후보도 선정도 식약처 실측 DB 규칙만 쓴다 — LLM 없음 (13장).
    pool = _candidate_pool(db, meal_type, remaining_kcal, conditions, allergens)
    candidates = _select_items(user_id, rec_date, meal_type, pool, conditions)
    items = _filter_by_exclude_keywords(candidates, allergens, excluded)

    recommendation = DietRecommendation(
        user_id=user_id,
        rec_date=rec_date,
        meal_type=meal_type,
        items=items,
        excluded=excluded,
        source="rule",
    )
    db.add(recommendation)
    db.commit()
    db.refresh(recommendation)
    return respond(recommendation, False)


def _tier_axes(conditions: list[ConditionType]) -> tuple[bool, bool]:
    """(칼륨 등급 노출, 인 등급 노출). 제한 태그를 가진 사용자에게만 등급을 보인다."""
    tags = {tag for condition in conditions for tag in condition.dietary_tags}
    return "low_potassium" in tags, "low_phosphorus" in tags


def _tier_notice(conditions: list[ConditionType]) -> str | None:
    """등급을 하나라도 노출하면 그 해석 고지를 함께 내려보낸다 (CKD_NUTRITION.md 3-4)."""
    return ckd_food_rules.TIER_NOTICE if any(_tier_axes(conditions)) else None


def _annotate_tiers(
    items: list[dict], conditions: list[ConditionType], stage: str | None = None
) -> list[dict]:
    """실측 수치에 상대 등급(저/중/고)을 얹는다 (docs/CKD_NUTRITION.md 3-4).

    칼륨·인 제한 대상(신장병 등)에게만 채운다 — 그 외 사용자에게 칼륨 등급은 노이즈다.
    저장된 items 를 변형하지 않고 복사본을 만든다(캐시 행은 JSONB 원본 그대로 둔다).
    칼륨 과일 분류는 병기를 따른다 — 투석 전(보존기)이 확인되면 귤·포도를 저칼륨으로 본다(KSN1).
    병기를 모르면 투석 기준(엄격)이다. 예전엔 병기 필드가 생긴 뒤에도 여기에 넘기지 않았다(KCAL-15).
    """
    show_potassium, show_phosphorus = _tier_axes(conditions)

    if not show_potassium and not show_phosphorus:
        return list(items)

    annotated: list[dict] = []
    for item in items:
        entry = dict(item)
        # 구버전 캐시 행에는 영양 키가 아예 없다 — get 으로 읽어 None 으로 눕힌다.
        name = entry.get("name", "")
        if show_potassium:
            entry["potassium_tier"] = ckd_food_rules.potassium_display_tier(
                name, entry.get("potassium_mg"), ckd_food_rules.uses_dialysis_fruit_table(stage)
            )
        if show_phosphorus:
            entry["phosphorus_tier"] = ckd_food_rules.phosphorus_display_tier(
                name, entry.get("phosphorus_mg")
            )
        annotated.append(entry)
    return annotated


def _condition_tips(conditions: list[ConditionType]) -> list[str]:
    """사용자 질병 태그 기반 식이 안내 문구 (docs/CKD_NUTRITION.md 3-1).

    신장병(ckd)이면 dietary_tags 에 low_sodium·low_potassium·low_phosphorus 가 있어
    저염·칼륨 저감·인 주의 안내가 붙는다. 처방이 아니라 지침 근거의 상대 안내다.
    """
    tags = {tag for condition in conditions for tag in condition.dietary_tags}
    tips: list[str] = []
    if "low_sodium" in tags:
        tips.append(ckd_food_rules.SODIUM_REDUCTION_TIP)
    if "low_potassium" in tags:
        # 칼륨 저감 조리법 핵심 3개 (담그기·데치기·흰쌀밥).
        tips.extend(ckd_food_rules.POTASSIUM_REDUCTION_TIPS[1:4])
    if "low_phosphorus" in tags:
        tips.append(ckd_food_rules.PHOSPHORUS_REDUCTION_TIP)
    return tips


def _candidate_pool(
    db: Session,
    meal_type: str,
    remaining_kcal: int | None,
    conditions: list[ConditionType],
    allergens: list[AllergenType],
) -> list[FoodNutrition]:
    """대분류별 상위 쿼터로 후보 풀을 만든다 (합계는 12장 범위 30~50 이내).

    전역 단일 정렬이면 무가당 음료 396종이 snack 풀 40개를 독식해 13장의
    구성 다양성("차 3잔" 방지)이 불가능하다 (실측). 태그 정렬은 그룹 안에서 적용한다.
    """
    groups = MEAL_FOOD_GROUPS[meal_type]
    group_quota = ceil(CANDIDATE_POOL_SIZE / len(groups))

    filters = [
        FoodNutrition.source == "mfds",
        FoodNutrition.food_group.in_(groups),
        # 무열량 음료 배제 (MIN_RECOMMENDABLE_KCAL 주석 참고).
        FoodNutrition.kcal_per_serving >= MIN_RECOMMENDABLE_KCAL,
        # 한 끼 양을 모르는 행 배제 (NUTRIENT_BASE_G 주석 참고). 무게 미상(NULL)은 그대로 둔다.
        or_(
            FoodNutrition.serving_size_g.is_(None),
            and_(
                FoodNutrition.serving_size_g != NUTRIENT_BASE_G,
                or_(
                    FoodNutrition.food_group.not_in(BOWL_GROUPS),
                    FoodNutrition.serving_size_g >= MIN_BOWL_SERVING_G,
                ),
            ),
        ),
    ]

    if remaining_kcal is not None:
        filters.append(FoodNutrition.kcal_per_serving <= remaining_kcal)

    # 알러지 키워드는 이름 매칭으로 사전 제거한다. 후처리 필터와 이중 방어 (12장).
    for allergen in allergens:
        for keyword in allergen.exclude_keywords:
            filters.append(FoodNutrition.food_label.not_like(f"%{keyword}%"))

    # 신장병(low_potassium/low_phosphorus) 이름 기반 사전 제거 — 수치 정렬을 보완한다.
    # 식사 대분류는 칼륨·인이 83% 채워져 정렬로 걸러지지만, 간식(빵·음료)은 K/P가 거의 없어
    # 정렬이 무력하다. 지침의 고칼륨/고인 식품(바나나·초콜릿·견과 등)을 이름으로 제거한다
    # (docs/CKD_NUTRITION.md 3-2). 고→제한이라 병기와 무관하게 동일 목록.
    condition_tags = {tag for condition in conditions for tag in condition.dietary_tags}
    ckd_exclude_keywords: list[str] = []
    if "low_potassium" in condition_tags:
        ckd_exclude_keywords.extend(ckd_food_rules.POTASSIUM_HIGH_KEYWORDS)
        # 실측 칼륨 상한 초과 후보는 하드 배제한다 — 정렬만으론 성긴 그룹에서 고칼륨이 새어
        # 든다(실측: 고구마 804 mg). 급성 심정지 위험이라 정렬이 아닌 배제다 (CKD_NUTRITION §3-2).
        # NULL(미측정)은 통과시키고 이름 기반 목록이 받는다 — 간식 상보.
        filters.append(
            or_(
                FoodNutrition.potassium_mg.is_(None),
                FoodNutrition.potassium_mg <= ckd_food_rules.POTASSIUM_SERVING_HIGH_MG,
            )
        )
    if "low_phosphorus" in condition_tags:
        ckd_exclude_keywords.extend(ckd_food_rules.HIGH_PHOSPHORUS_KEYWORDS)
        # 실측 인 상한 초과 후보 배제 (내장육 등). 칼륨보다 관대 — 단백질원은 지켜야 한다.
        filters.append(
            or_(
                FoodNutrition.phosphorus_mg.is_(None),
                FoodNutrition.phosphorus_mg <= ckd_food_rules.PHOSPHORUS_SERVING_HIGH_MG,
            )
        )
    for keyword in ckd_exclude_keywords:
        filters.append(FoodNutrition.food_label.not_like(f"%{keyword}%"))

    # 첫 키: 대표 메뉴(0)가 변형·상품 행(1)보다 앞 (VARIANT_NAME_MARKERS 주석 참고).
    # ⚠️ LIKE 를 쓰지 않는다 — '_' 는 LIKE 의 한 글자 와일드카드라 모든 행이 걸린다.
    is_variant = or_(
        *(func.strpos(FoodNutrition.food_label, marker) > 0 for marker in VARIANT_NAME_MARKERS)
    )
    order_by = [case((is_variant, 1), else_=0).asc()]

    # 그다음 태그가 여럿이면 질병 sort_order 순서대로 순차 정렬 키가 된다. 실측 없는 행은 뒤로.
    seen_columns: set[str] = set()
    for condition in conditions:
        for tag in condition.dietary_tags:
            column = TAG_SORT_COLUMNS.get(tag)
            if column is None or column.key in seen_columns:
                continue
            seen_columns.add(column.key)
            order_by.append(column.asc().nulls_last())
    # 시드 셔플 재현성을 위해 id 로 tie-break 한다 — 같은 데이터면 풀 순서가 항상 같다.
    order_by.append(FoodNutrition.id.asc())

    rank = (
        func.row_number()
        .over(partition_by=FoodNutrition.food_group, order_by=order_by)
        .label("group_rank")
    )
    ranked = select(FoodNutrition.id.label("food_id"), rank).where(*filters).subquery()

    query = (
        select(FoodNutrition)
        .join(ranked, FoodNutrition.id == ranked.c.food_id)
        .where(ranked.c.group_rank <= group_quota)
        # 그룹별 정렬 상위 순서로 묶어 반환한다 — _select_items 의 그룹 내 상위 절반 계산 근거.
        .order_by(FoodNutrition.food_group.asc(), ranked.c.group_rank.asc())
    )
    return list(db.scalars(query).all())


def _select_items(
    user_id: int,
    rec_date: date,
    meal_type: str,
    pool: list[FoodNutrition],
    conditions: list[ConditionType],
) -> list[dict]:
    if not pool:
        # 후보 풀이 비면 빈 items 를 그대로 저장한다 (11·13장).
        return []

    has_sort_tags = any(
        tag in TAG_SORT_COLUMNS for condition in conditions for tag in condition.dietary_tags
    )
    if has_sort_tags:
        # 질병 태그가 있으면 정렬 상위 절반에서만 뽑아 수치 우선순위를 유지한다 (13장).
        # 절반은 그룹 안에서 계산한다 — 전역 절반이면 특정 그룹이 사라져 구성 다양성이 깨진다.
        by_group: dict[str, list[FoodNutrition]] = {}
        for row in pool:  # pool 은 (food_group, 그룹 내 정렬 순위) 순서다.
            by_group.setdefault(row.food_group, []).append(row)
        selection_pool = [
            row
            for rows in by_group.values()
            for row in rows[: max(1, ceil(len(rows) / 2))]
        ]
    else:
        selection_pool = list(pool)

    # 같은 (user, 날짜, 끼니)는 캐시 없이도 같은 결과, 날이 바뀌면 다른 조합 (13장 재현성·다양성).
    rng = random.Random(f"{user_id}:{rec_date.isoformat()}:{meal_type}")
    shuffled = list(selection_pool)
    rng.shuffle(shuffled)

    picked: list[FoodNutrition] = []
    used_groups: set[str] = set()

    if meal_type != "snack":
        # 가능하면 밥·죽 계열 1개를 포함한다 (13장).
        staple = next((row for row in shuffled if row.food_group in STAPLE_GROUPS), None)
        if staple is not None:
            picked.append(staple)
            used_groups.add(staple.food_group)

    # food_group 비중복 우선 선택 — "차 3잔" 같은 구성을 막는다 (13장).
    for row in shuffled:
        if len(picked) == MAX_ITEMS:
            break
        if row in picked or row.food_group in used_groups:
            continue
        picked.append(row)
        used_groups.add(row.food_group)

    # 그룹 종류가 모자라면 중복을 허용해 채운다 (비중복은 "가능한 경우"만, 13장).
    for row in shuffled:
        if len(picked) == MAX_ITEMS:
            break
        if row in picked:
            continue
        picked.append(row)

    reason = _rule_reason(conditions)
    return [
        {
            "name": row.food_label,
            "kcal": row.kcal_per_serving,
            "reason": reason,
            # 1인분 실측 영양값 노출 (docs/CKD_NUTRITION.md 3-1). 미측정 행은 None.
            "sodium_mg": _to_float(row.sodium_mg),
            "potassium_mg": _to_float(row.potassium_mg),
            "phosphorus_mg": _to_float(row.phosphorus_mg),
            "protein_g": _to_float(row.protein_g),
        }
        for row in picked
    ]


def _to_float(value) -> float | None:
    # Numeric(Decimal) → float, None 은 그대로. JSONB 저장·응답 직렬화 공용.
    return float(value) if value is not None else None


def _rule_reason(conditions: list[ConditionType]) -> str:
    phrases: list[str] = []
    for condition in conditions:
        for tag in condition.dietary_tags:
            phrase = TAG_REASON_PHRASES.get(tag)
            if phrase is not None and phrase not in phrases:
                phrases.append(phrase)
    if phrases:
        return f"식약처 영양 DB에서 {'·'.join(phrases)} 순으로 고른 메뉴입니다."
    return "식약처 영양 DB에서 남은 칼로리에 맞춰 고른 메뉴입니다."


def _filter_by_exclude_keywords(
    candidates: list[dict],
    allergens: list[AllergenType],
    excluded: list[dict],
) -> list[dict]:
    # 후보 풀 사전 제거가 1차, 이 후처리가 최종 보장이다 (11·12장 이중 방어).
    items: list[dict] = []
    for candidate in candidates:
        matched_keyword = _match_exclude_keyword(candidate["name"], allergens)
        if matched_keyword is not None:
            excluded.append(
                {"type": "filtered", "name": candidate["name"], "matched_keyword": matched_keyword}
            )
            continue
        # 영양 필드까지 그대로 통과시킨다 (candidate 는 _select_items 가 만든 완성 dict).
        items.append(candidate)
    return items


def _match_exclude_keyword(name: str, allergens: list[AllergenType]) -> str | None:
    # 매칭 규칙은 기록 경고 판정과 공용이다 (16장).
    for allergen in allergens:
        matched = meta_service.match_exclude_keyword(name, allergen.exclude_keywords)
        if matched is not None:
            return matched
    return None
