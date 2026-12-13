import base64
import hashlib
import hmac
import json
import re
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from log_utils import get_logger
from models.group_model import Group, GroupMember, GroupPet
from models.pet_model import Pet
from models.subscription_model import Plan, StoreTransaction, UserSubscription, VisionUsageDaily
from services import appstore_client, play_client
from services.errors import BadRequestError
from timeutil import KST, UTC, today_kst

logger = get_logger(__name__)

# 가입 시 요금제를 고르지 않으면 무료 플랜으로 시작한다.
DEFAULT_PLAN_CODE = "lite"

# user_subscriptions.status (24장). 구독 행의 해석은 이 모듈이 주인이라 여기서 정의하고,
# billing_service 가 import 해서 쓴다 (양쪽에 리터럴을 두면 조용히 어긋난다).
STATUS_ACTIVE = "active"
STATUS_CANCELED = "canceled"  # 자동갱신 해지 — 기간 만료까지는 유료 유지
STATUS_PAST_DUE = "past_due"  # 갱신 실패 — 유예 중

# user_subscriptions.provider (32-2·33-2). NULL = 무료. 갱신 배치는 toss 만 청구한다.
PROVIDER_TOSS = "toss"
PROVIDER_APPSTORE = "appstore"
PROVIDER_PLAY = "play"
# 스토어 심사용 계정에 운영자가 붙인 플러스(결제 없음 — grant_review_plus). 갱신·알림 어느 경로도 건드리지 않는다.
PROVIDER_REVIEW = "review"

# 지금 파는 유료는 플러스 하나다 (32장). pro·premium 은 숨겼다(is_active=false) — 지우지 않았다.
PLUS_PLAN_CODE = "plus"
# App Store Connect·Play Console 의 구독 상품 ID(두 스토어가 같다 — 33-1). 이 둘이 아니면 플러스를 주지 않는다.
PLUS_PRODUCT_IDS = frozenset(
    {"com.kcalai.kcalairn.plus.monthly", "com.kcalai.kcalairn.plus.yearly"}
)

# 402 본문의 resource 값 — 앱이 어떤 업그레이드 화면을 띄울지 이걸로 분기한다.
RESOURCE_VISION_DAILY = "vision_daily"
RESOURCE_OWNED_GROUPS = "owned_groups"
RESOURCE_GROUP_MEMBERS = "group_members"
RESOURCE_PETS = "pets"
RESOURCE_REPORT_COMPARE = "report_compare"


class PlanLimitError(Exception):
    """요금제 한도 초과. main.py 의 전역 핸들러가 402 로 변환한다.

    `ValueError`(`BadRequestError`)를 상속하지 않는다 — 400 핸들러나 라우트의 `except ValueError`
    에 잡히면 업그레이드 유도가 일반 입력 오류로 뭉개진다.
    """

    def __init__(self, message: str, *, resource: str, plan_code: str, limit: int) -> None:
        super().__init__(message)
        self.message = message
        self.resource = resource
        self.plan_code = plan_code
        self.limit = limit


# ---- 요금제 조회 ----

def list_plans(db: Session) -> list[Plan]:
    return list(
        db.scalars(
            select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.sort_order.asc())
        ).all()
    )


def get_plan(db: Session, plan_code: str) -> Plan:
    """기존 구독을 해석할 때 쓴다 — `is_active` 를 보지 않는다.

    `is_active` 는 "지금 **판매** 중인가"이지 "기존 구독을 인정하는가"가 아니다. 여기서
    활성 플랜만 반환하면, 요금제 하나를 판매 중단하는 순간 그 요금제를 쓰던 기존 회원 전원의
    요청이 ValueError 로 깨진다 (predict 는 500).
    """
    plan = db.scalar(select(Plan).where(Plan.code == plan_code))

    if plan is None:
        raise ValueError("존재하지 않는 요금제입니다.")

    return plan


def get_purchasable_plan(db: Session, plan_code: str) -> Plan:
    """새로 **선택**하는 경로(가입·변경)에서 쓴다 — 판매 중단된 플랜은 고를 수 없다."""
    plan = db.scalar(select(Plan).where(Plan.code == plan_code, Plan.is_active.is_(True)))

    if plan is None:
        raise BadRequestError("존재하지 않는 요금제입니다.")

    return plan


def get_subscription(
    db: Session, user_id: int, for_update: bool = False
) -> UserSubscription:
    """회원의 구독 행. 없으면 무료 플랜으로 만들어 준다.

    가입 시 항상 만들지만(`create_subscription`), 0014 이전에 가입한 회원이나 백필 누락에
    대비해 조회 경로에서도 자기치유한다 — 구독 행이 없다고 기능이 500 으로 죽으면 안 된다.

    `for_update=True` 면 구독 행에 행 잠금을 건다. 한도 판정(ensure_can_*)은 count-then-insert
    라 잠금 없이는 동시 요청이 둘 다 통과해 정원을 넘길 수 있다. 잠금은 **호출자의 commit 까지**
    유지되므로, 같은 소유자의 '추가'가 직렬화된다.
    """
    statement = select(UserSubscription).where(UserSubscription.user_id == user_id)

    if for_update:
        statement = statement.with_for_update()

    subscription = db.scalar(statement)

    if subscription is None:
        subscription = create_subscription(db, user_id, DEFAULT_PLAN_CODE)

        # 자기치유는 그 자체로 완결된 복구다 — 읽기 전용 경로(GET /me/subscription)에서도
        # 남아야 한다. commit 하지 않으면 세션 종료와 함께 롤백되어 매 요청 재삽입된다.
        # 단 for_update 경로에서는 커밋하면 방금 건 잠금이 풀리므로 호출자의 commit 에 맡긴다.
        if not for_update:
            db.commit()

    return subscription


def get_effective_plan(db: Session, subscription: UserSubscription) -> Plan:
    """구독 행을 **실효 요금제**로 해석한다 — 유료인데 기간이 지났으면 무료(lite)다.

    행을 바꾸지 않는 이유가 핵심이다. 만료 시점에 `plan_code` 를 lite 로 써 버리면 (1) 갱신
    배치가 무엇을 청구해야 할지 잃고, (2) "이 회원은 Pro 였다"는 이력이 사라지며, (3) 만료를
    감지한 첫 요청이 쓰기 트랜잭션을 여는 부작용이 생긴다. 그래서 저장은 사실 그대로 두고
    **읽을 때 해석**한다 — 만료 강등이 한 곳(여기)에만 있으면 비전 쿼터·그룹·펫 한도가 전부
    자동으로 만료를 존중한다.

    `current_period_end` 가 없는 유료 구독은 만료 개념이 없는 것으로 본다 — 결제 이전에
    부여된 구독(가입 시 plan_code 선택)이 여기 해당한다.
    """
    plan = get_plan(db, subscription.plan_code)

    if plan.price_krw <= 0 or subscription.current_period_end is None:
        return plan

    period_end = subscription.current_period_end
    # DB(timestamptz)는 tz-aware 를 주지만 수기·테스트 데이터의 naive 값을 UTC 로 간주한다.
    if period_end.tzinfo is None:
        period_end = period_end.replace(tzinfo=UTC)

    if period_end > datetime.now(UTC):
        return plan

    return get_plan(db, DEFAULT_PLAN_CODE)


def get_user_plan(db: Session, user_id: int, for_update: bool = False) -> Plan:
    return get_effective_plan(db, get_subscription(db, user_id, for_update))


def create_subscription(db: Session, user_id: int, plan_code: str | None) -> UserSubscription:
    """가입 시 구독 행 생성. **유료 플랜은 여기서 부여하지 않는다.**

    가입 요청의 `plan_code` 를 그대로 믿으면 **결제 없이 Premium 을 얻는 경로**가 된다
    (게다가 `current_period_end` 가 null 이라 만료 강등도 비켜간다). 유료를 골랐더라도
    **무료로 시작**하고, 업그레이드는 `/api/billing/*` 결제 흐름(실제 청구 성공)으로만 한다.

    400 으로 막지 않는 이유: 가입 자체가 실패하면 사용자가 서비스에 들어오지도 못한다.
    유료 선택은 '의사표시'로 받고, 결제는 가입 후 요금제 화면에서 잇는다.

    가입 트랜잭션 안에서도 불리므로 commit 하지 않는다 (호출자가 커밋한다).
    """
    # 없는 plan_code 는 여기서 BadRequestError → 400 (기존 계약 유지). 판매 중단된 유료 코드(pro 를 고르던
    # 옛 앱)는 400 이 아니다 — 어차피 유료는 무료로 시작하므로 가입을 막을 이유가 없다 (0031).
    plan = db.scalar(select(Plan).where(Plan.code == (plan_code or DEFAULT_PLAN_CODE)))

    if plan is None:
        raise BadRequestError("존재하지 않는 요금제입니다.")

    if plan.price_krw > 0 or not plan.is_active:
        plan = get_purchasable_plan(db, DEFAULT_PLAN_CODE)

    subscription = UserSubscription(user_id=user_id, plan_code=plan.code)
    db.add(subscription)
    db.flush()
    return subscription


def change_plan(db: Session, user_id: int, plan_code: str) -> UserSubscription:
    """요금제 변경 — **무료(lite)로의 다운그레이드만** 허용한다 (24장).

    유료 플랜으로의 변경은 여기서 막는다. 이 경로에는 결제 검증이 없어, 열어 두면 누구나
    Premium 으로 바꿀 수 있다. 업그레이드는 `POST /api/billing/confirm`(실제 청구)을 거친다.

    다운그레이드로 이미 보유한 그룹·펫이 새 한도를 넘더라도 기존 데이터는 건드리지 않는다
    (사용자가 만든 것을 서버가 말없이 지우지 않는다). 초과 상태에서는 '추가'만 막힌다.

    무료 전환은 **즉시** 적용되며 남은 유료 기간을 포기한다. 기간을 유지한 채 자동갱신만 끄려면
    `POST /api/billing/cancel` 을 쓴다 — 유료 구독자에게는 그쪽이 정답이다.
    """
    plan = get_purchasable_plan(db, plan_code)

    if plan.price_krw > 0:
        raise BadRequestError("결제를 통해 업그레이드해주세요.")

    subscription = get_subscription(db, user_id)
    subscription.plan_code = plan.code
    # 무료로 내려가면 청구 상태를 비운다 — 남겨 두면 갱신 배치가 이미 무료인 회원을 청구 대상으로
    # 집어 든다(next_billing_at 이 살아 있으므로). 스토어 거래 식별자(Apple 거래·Play 토큰)는 남긴다 — 스토어 쪽 구독은
    # 여기서 끝나지 않으므로, 알림이 오면 그 식별자로 다시 회원을 찾아야 한다(해지는 스토어에서 한다).
    subscription.provider = None
    subscription.status = STATUS_ACTIVE
    subscription.current_period_end = None
    subscription.next_billing_at = None
    subscription.cancel_at_period_end = False
    db.commit()
    db.refresh(subscription)
    return subscription


def grant_review_plus(db: Session, user_id: int, until: datetime) -> UserSubscription:
    """스토어 **심사용 계정**에만 플러스를 붙인다 — 결제 없는 유일한 유료 부여 경로(2026-10-14).

    Google Play 로그인 세부정보는 '유료 콘텐츠까지 볼 수 있는 계정'을 요구하는데 검토자는 구매하지 못한다.
    그래서 API 로는 열지 않고 운영자 스크립트(`scripts/grant_review_plus.py`)만 부른다. 만료일이 필수인 이유는
    잊혀도 영구 무료 플러스가 남지 않게 하려는 것이다 — 만료는 다른 구독처럼 `get_effective_plan` 이 읽을 때 해석한다.
    결제·스토어 구독이 붙은 회원은 거절한다(덮어쓰면 Apple 알림이 갈 곳을 잃고, 토스 배치가 청구 대상을 잃는다).
    """
    subscription = get_subscription(db, user_id)

    if (
        subscription.provider == PROVIDER_TOSS
        or subscription.store_original_transaction_id is not None
        or subscription.store_purchase_token is not None
    ):
        raise BadRequestError("결제·스토어 구독이 있는 회원에게는 심사용 플러스를 붙이지 않습니다.")

    subscription.plan_code = PLUS_PLAN_CODE
    subscription.provider = PROVIDER_REVIEW
    subscription.status = STATUS_ACTIVE
    subscription.current_period_end = until
    subscription.next_billing_at = None
    subscription.cancel_at_period_end = False
    subscription.is_trial = False
    db.commit()
    db.refresh(subscription)
    return subscription


# ---- 비전 LLM 일일 쿼터 ----

def get_vision_usage(db: Session, user_id: int, usage_date: date | None = None) -> int:
    used = db.scalar(
        select(VisionUsageDaily.used_count).where(
            VisionUsageDaily.user_id == user_id,
            VisionUsageDaily.usage_date == (usage_date or today_kst()),
        )
    )
    return int(used or 0)


def consume_vision_quota(db: Session, user_id: int) -> tuple[int, int, date]:
    """비전 호출 1건을 선차감한다. 한도를 넘으면 `PlanLimitError`.

    판정과 증가를 한 문장의 UPSERT 로 원자화한다 — 동시 요청이 각자 COUNT 를 읽고 둘 다
    통과하는 경합을 막는다. `WHERE used_count < limit` 이 거짓이면 갱신되는 행이 없어
    RETURNING 이 비고, 그것이 곧 한도 초과 신호다.

    반환: `(사용량, 한도, 차감한 날짜)`. **환불은 반드시 이 날짜로 해야 한다** — 자정을 걸친
    요청에서 환불 시점의 오늘을 다시 계산하면 엉뚱한 날의 카운터를 깎는다.
    """
    plan = get_user_plan(db, user_id)
    limit = plan.daily_vision_quota
    usage_date = today_kst()

    _ensure_under(plan, 0, limit, RESOURCE_VISION_DAILY, _quota_message(plan))

    statement = (
        pg_insert(VisionUsageDaily)
        .values(user_id=user_id, usage_date=usage_date, used_count=1)
        .on_conflict_do_update(
            index_elements=[VisionUsageDaily.user_id, VisionUsageDaily.usage_date],
            set_={
                "used_count": VisionUsageDaily.used_count + 1,
                "updated_at": func.now(),
            },
            where=VisionUsageDaily.used_count < limit,
        )
        .returning(VisionUsageDaily.used_count)
    )
    used = db.scalar(statement)

    if used is None:
        db.rollback()
        # RETURNING 이 비었다 = 카운터가 이미 한도에 닿아 있다.
        _ensure_under(plan, limit, limit, RESOURCE_VISION_DAILY, _quota_message(plan))

    db.commit()
    return int(used), limit, usage_date


def refund_vision_quota(db: Session, user_id: int, usage_date: date) -> None:
    """선차감한 1건을 되돌린다 (인식 백엔드 장애 등 사용자 잘못이 아닌 실패).

    차감을 성공 후로 미루지 않는 이유는, 그러면 동시 요청이 전부 한도를 통과해 버리기
    때문이다. 먼저 잠그고, 실패하면 돌려준다.

    `usage_date` 는 **차감할 때 쓴 날짜**를 그대로 받는다. 여기서 today_kst() 를 다시 부르면,
    KST 자정을 걸친 요청(23:59 차감 → 00:00 실패)이 어제 깎은 것을 오늘 카운터에서 빼려 한다.
    """
    db.execute(
        update(VisionUsageDaily)
        .where(
            VisionUsageDaily.user_id == user_id,
            VisionUsageDaily.usage_date == usage_date,
            VisionUsageDaily.used_count > 0,
        )
        .values(used_count=VisionUsageDaily.used_count - 1, updated_at=func.now())
    )
    db.commit()


# ---- 미등록 음식 LLM 영양 추정 하루 상한 (2026-12-13 보안 점검, 19장) ----
# 요금제와 무관하다. 사진 인식 라벨은 응답 뒤 미리 적재돼(prewarm) 여기까지 오지 않고 손으로 적은 새 이름만 온다 —
# 정상 사용은 넉넉히 들어간다. 넘으면 호출부가 기존 404(수동 입력)로 보낸다.
DAILY_ESTIMATE_LIMIT = 20


def consume_estimate_quota(db: Session, user_id: int) -> bool:
    """LLM 추정 1건을 센다(flush 까지 — 커밋은 호출부). 오늘 상한에 닿아 있으면 False.

    비전 쿼터와 같은 한 문장 UPSERT 다 — 동시 요청이 각자 읽고 함께 넘지 못한다.
    """
    used = db.scalar(
        pg_insert(VisionUsageDaily)
        .values(user_id=user_id, usage_date=today_kst(), estimate_count=1)
        .on_conflict_do_update(
            index_elements=[VisionUsageDaily.user_id, VisionUsageDaily.usage_date],
            set_={"estimate_count": VisionUsageDaily.estimate_count + 1, "updated_at": func.now()},
            where=VisionUsageDaily.estimate_count < DAILY_ESTIMATE_LIMIT,
        )
        .returning(VisionUsageDaily.estimate_count)
    )
    return used is not None


def next_vision_reset_at() -> datetime:
    # 다음 KST 자정. tz-aware 라 응답에서 UTC 로 직렬화된다.
    return datetime.combine(today_kst() + timedelta(days=1), time.min, tzinfo=KST)


# ---- 응답 조립 (api 레이어는 HTTP 변환만 한다) ----

def plan_view(plan: Plan) -> dict:
    return {
        "code": plan.code,
        "label": plan.label_ko,
        "price_krw": plan.price_krw,
        "daily_vision_quota": plan.daily_vision_quota,
        "max_group_members": plan.max_group_members,
        "max_pets": plan.max_pets,
        "max_owned_groups": plan.max_owned_groups,
    }


def list_plans_view(db: Session) -> dict:
    return {"plans": [plan_view(plan) for plan in list_plans(db)]}


def my_subscription_view(db: Session, user_id: int) -> dict:
    subscription = get_subscription(db, user_id)
    # 실효 플랜이다 — 만료된 유료 구독은 lite 로 보인다. 화면의 쿼터 표시가 402 판정과
    # 어긋나면 안 되므로, 여기서도 get_user_plan 과 같은 해석을 쓴다.
    plan = get_effective_plan(db, subscription)
    used = get_vision_usage(db, user_id)

    return {
        "plan": plan_view(plan),
        "vision_usage": {
            "used": used,
            "limit": plan.daily_vision_quota,
            "remaining": max(plan.daily_vision_quota - used, 0),
            "resets_at": next_vision_reset_at(),
        },
        "started_at": subscription.started_at,
        # 구독 상태(24장). 앱이 "해지 예약됨 · 7/31까지 이용 가능"을 그리려면 셋 다 필요하다.
        "status": subscription.status,
        "current_period_end": subscription.current_period_end,
        "next_billing_at": subscription.next_billing_at,
        "cancel_at_period_end": subscription.cancel_at_period_end,
        # App Store 구독 (32-3). 앱은 구매할 때 app_account_token 을 StoreKit 에 넘긴다.
        "provider": subscription.provider,
        "store_product_id": subscription.store_product_id,
        "is_trial": subscription.is_trial,
        "app_account_token": app_account_token(user_id),
    }


# ---- App Store 인앱 구독 (DATA_MODEL 32-3·32-4) ----
# 유료 부여 경로는 토스 confirm(실제 청구)과 **Apple 이 확인해 준 구독**뿐이다. 앱이 보낸 transactionId 와
# 알림 본문은 조회 키일 뿐이고, 상태·기간은 우리 키로 Apple 에 다시 물은 응답만 쓴다.

# 구독은 가장 최근에 산 회원 것이라(32-10) '처음 구독한 계정'이 아니다 — 처음 회원이 이 문구를 받는 경우도 있다.
APPSTORE_CONFLICT_MESSAGE = (
    "다른 계정에서 구독한 이용권이에요. 마지막으로 구독한 계정으로 로그인해주세요."
)
APPSTORE_NOT_FOUND_MESSAGE = "구매 내역을 찾을 수 없어요. 구매를 다시 확인해주세요."
APPSTORE_NOT_PLUS_MESSAGE = "케어테이블 플러스 구매 내역이 아니에요."

# App Store Server API 의 구독 status → 우리 status. 만료 강등은 여전히 기간으로 **읽을 때** 해석한다
# (get_effective_plan) — 여기서 plan_code 를 lite 로 쓰지 않는다.
_APPLE_STATUS = {
    1: STATUS_ACTIVE,
    2: STATUS_CANCELED,  # 만료
    3: STATUS_PAST_DUE,  # 결제 재시도
    4: STATUS_PAST_DUE,  # 유예(이 동안은 이용권 유지 — 기간이 gracePeriodExpiresDate 까지 늘어난다)
    5: STATUS_CANCELED,  # 환불·취소
}


class AppStoreConflictError(Exception):
    """이 구독은 다른 회원 것이다. api 가 409 로 바꾼다(메시지는 사용자 문구).

    `BadRequestError` 를 상속하지 않는다 — 400 전역 핸들러에 잡히면 "다시 시도"와 "계정을 바꿔라"가
    구분되지 않는다.
    """


def app_account_token(user_id: int) -> str:
    """StoreKit `appAccountToken` 으로 쓸 회원별 고정 UUID — HMAC(pepper, "appstore:{id}") 앞 16바이트.

    같은 Apple ID 로 다른 회원 계정에서 '구매 복원'을 눌러 남의 구독을 가져가는 것을 막는다. 추측할 수
    없어야 해서 user_id 를 그대로 쓰지 않는다. ⚠️ `AUTH_CODE_PEPPER` 를 바꾸면 이 값이 전부 바뀌어 기존
    구독자의 복원이 409 가 된다 — pepper 교체는 이 영향을 함께 본다.
    """
    # auth_service 가 이 모듈(create_subscription)을 import 하므로 여기서 늦게 가져온다(순환 회피).
    from services.auth_service import AUTH_CODE_PEPPER

    digest = hmac.new(
        AUTH_CODE_PEPPER.encode("utf-8"), f"appstore:{user_id}".encode("utf-8"), hashlib.sha256
    ).digest()
    return str(uuid.UUID(bytes=digest[:16]))


def verify_appstore_purchase(db: Session, user_id: int, transaction_id: str) -> UserSubscription:
    """앱이 받은 transactionId 를 Apple 에 다시 물어 플러스를 붙인다 (32-3).

    실패: BadRequestError(거래 없음·번들·상품 불일치 → 400) · AppStoreConflictError(남의 구독 → 409) ·
    AppStoreUnavailableError(키 미설정·Apple 조회 실패 → 503). 토스 원장(payments)에는 쓰지 않고, 이 구독의 거래
    이력을 스토어 원장(store_transactions, 35장)에 남긴다.
    """
    found = appstore_client.get_transaction(transaction_id)

    if found is None:
        raise BadRequestError(APPSTORE_NOT_FOUND_MESSAGE)

    transaction, environment = found

    if transaction.get("bundleId") != appstore_client.APPLE_BUNDLE_ID:
        logger.error(f"appstore verify bundle mismatch user_id={user_id}")
        raise BadRequestError(APPSTORE_NOT_PLUS_MESSAGE)

    if transaction.get("productId") not in PLUS_PRODUCT_IDS:
        raise BadRequestError(APPSTORE_NOT_PLUS_MESSAGE)

    original_id = str(transaction.get("originalTransactionId") or "")

    if not original_id:
        raise BadRequestError(APPSTORE_NOT_FOUND_MESSAGE)

    status = appstore_client.get_subscription_status(original_id, environment)
    # 이 구독은 **가장 최근에 산 회원** 것이다(32-10). 같은 Apple ID 로 다른 회원 계정에서 다시 사면 거래는 같은
    # originalTransactionId 로 이어지고 appAccountToken 만 산 회원 것으로 바뀐다 — 그래서 앱이 보낸 거래가 아니라
    # 최신 거래의 토큰을 본다(옛 거래 번호를 다시 보내 되찾아 갈 수 없다). 상태 조회가 비면 확인한 거래로 본다.
    latest = transaction if status is None else status.transaction
    # 토큰이 **비어 있으면** 통과시킨다 — 앱 밖(App Store 프로모션·오퍼 코드)에서 시작한 구매에는 토큰이
    # 없다. 그때 소유권은 아래 originalTransactionId UNIQUE(먼저 확인한 회원)가 지킨다.
    token = latest.get("appAccountToken")
    mine = app_account_token(user_id)

    # 앱이 보낸 거래의 토큰도 본다 — 최신 거래에 토큰이 없을 때(App Store 설정에서 다시 구독) 남의 토큰이 찍힌
    # 옛 거래 번호로 가져갈 수 없다.
    if any(mark and str(mark).lower() != mine for mark in (transaction.get("appAccountToken"), token)):
        logger.info(f"appstore verify token mismatch user_id={user_id} original={original_id}")
        raise AppStoreConflictError(APPSTORE_CONFLICT_MESSAGE)

    owner_id = db.scalar(
        select(UserSubscription.user_id).where(
            UserSubscription.store_original_transaction_id == original_id
        )
    )
    previous_owner_id = owner_id if owner_id not in (None, user_id) else None

    # 다른 회원 행에 붙어 있는데 이 회원이 샀다는 표식(토큰)이 없으면 누가 샀는지 알 수 없다 — 먼저 확인한 회원 것이다.
    if previous_owner_id is not None and not token:
        logger.info(f"appstore verify owned by other user_id={user_id} original={original_id}")
        raise AppStoreConflictError(APPSTORE_CONFLICT_MESSAGE)

    history = appstore_client.get_transaction_history(original_id, environment)
    subscription = get_subscription(db, user_id)

    if previous_owner_id is not None:
        # Apple 조회와 이 회원 행 준비(자기치유 커밋)가 끝난 뒤에 뗀다 — 떼기만 하고 붙이지 못한 상태를 커밋하지 않는다.
        _release_store_subscription(db, previous_owner_id, PROVIDER_APPSTORE)
        logger.info(f"appstore verify moved user_id={user_id} from={previous_owner_id} original={original_id}")

    if status is None:
        # 거래는 있는데 구독 상태 조회가 비었다. 확인한 거래만으로 기간을 정한다(자동갱신은 모름).
        _apply_appstore_state(subscription, original_id, environment, transaction, None, {})
    else:
        _apply_appstore_state(
            subscription, original_id, environment, status.transaction, status.status, status.renewal
        )

    try:
        # 원장 INSERT 가 위 구독 변경을 먼저 flush 한다 — UNIQUE 위반은 여기서도 날 수 있어 try 안에 둔다.
        _record_store_transactions(
            db, user_id, PROVIDER_APPSTORE, _appstore_ledger_rows(history, original_id, environment)
        )

        if previous_owner_id is not None:
            # 알림은 지금 붙어 있는 회원에게 쓴다 — 확인보다 먼저 왔다면 이 회원이 낸 결제가 옛 회원 번호로 적혀 있다.
            bought_here = [
                str(item["transactionId"])
                for item in history
                if item.get("transactionId")
                and str(item.get("originalTransactionId")) == original_id
                and str(item.get("appAccountToken") or "").lower() == mine
            ]
            db.execute(
                update(StoreTransaction)
                .where(
                    StoreTransaction.provider == PROVIDER_APPSTORE,
                    StoreTransaction.user_id == previous_owner_id,
                    StoreTransaction.transaction_id.in_(bought_here),
                )
                .values(user_id=user_id)
            )

        db.commit()
    except IntegrityError:
        # 같은 구독을 두 회원이 동시에 확인했다 — UNIQUE 가 늦게 온 쪽을 막았다.
        db.rollback()
        raise AppStoreConflictError(APPSTORE_CONFLICT_MESSAGE) from None

    logger.info(
        f"appstore verify ok user_id={user_id} original={original_id} env={environment} "
        f"status={subscription.status}"
    )
    return subscription


def _release_store_subscription(db: Session, owner_id: int, provider: str) -> None:
    """같은 스토어 계정으로 다른 회원이 다시 사서 구독이 옮겨 갈 때(32-10), 옛 회원 행에서 그 구독을 뗀다."""
    previous = db.scalar(select(UserSubscription).where(UserSubscription.user_id == owner_id))

    if provider == PROVIDER_APPSTORE:
        previous.store_original_transaction_id = None
    else:
        previous.store_purchase_token = None

    # 그 행이 이 스토어 구독으로 플러스였을 때만 무료로 내린다 — 다른 스토어 구독이 쓴 상태(33-8)는 그 스토어 것이다.
    if previous.provider == provider:
        previous.plan_code = DEFAULT_PLAN_CODE
        previous.provider = None
        previous.status = STATUS_ACTIVE
        previous.current_period_end = None
        previous.cancel_at_period_end = False
        previous.store_product_id = None
        previous.store_environment = None
        previous.is_trial = False

    # 스토어 식별자는 UNIQUE 다 — 새 회원 행에 붙이기 전에 옛 행에서 지운 것이 먼저 나가야 한다.
    db.flush()


def handle_appstore_notification(db: Session, signed_payload: str | None) -> str:
    """App Store Server Notifications V2 (32-4). **본문을 믿지 않는다** — originalTransactionId 하나만 꺼내고,
    우리 원장에 없는 거래면 Apple 을 부르지 않고 버린다(증폭 통로 차단, 29장). 있으면 다시 조회한 결과로만
    갱신한다. 반환값은 로그용 라벨이다 — 응답에 싣지 않는다(무인증 호출자에게 거래의 존재를 알려 주지 않는다).

    AppStoreUnavailableError 는 올려 보낸다 → 503 → Apple 이 재전송한다.
    """
    original_id = _notification_original_transaction_id(signed_payload)

    if original_id is None:
        return "ignored"

    subscription = db.scalar(
        select(UserSubscription).where(UserSubscription.store_original_transaction_id == original_id)
    )

    if subscription is None:
        return "unknown"

    # 환경도 본문이 아니라 원장(verify 때 Apple 이 답한 환경)을 쓴다.
    environment = subscription.store_environment or appstore_client.PRODUCTION
    status = appstore_client.get_subscription_status(original_id, environment)

    if status is None:
        # 우리 원장엔 있는데 Apple 이 모른다 — 재전송해도 같은 답이라 닫는다. 원장은 건드리지 않는다.
        logger.error(f"appstore notification original unknown to apple original={original_id}")
        return "not-found"

    history = appstore_client.get_transaction_history(original_id, environment)
    # Apple 을 기다리는 사이에 다른 회원의 확인이 이 구독을 옮겨 갔을 수 있다(32-10). 붙어 있는 회원을 잠그고 다시
    # 읽는다 — 처음 읽은 행에 그대로 쓰면 옮겨 준 구독이 옛 회원에게 되살아난다.
    subscription = db.scalar(
        select(UserSubscription)
        .where(UserSubscription.store_original_transaction_id == original_id)
        .with_for_update()
    )

    if subscription is None:
        return "unknown"

    _apply_appstore_state(
        subscription, original_id, environment, status.transaction, status.status, status.renewal
    )
    _record_store_transactions(
        db, subscription.user_id, PROVIDER_APPSTORE, _appstore_ledger_rows(history, original_id, environment)
    )
    db.commit()
    logger.info(
        f"appstore notification applied user_id={subscription.user_id} original={original_id} "
        f"status={subscription.status}"
    )
    return "updated"


def _notification_original_transaction_id(signed_payload: str | None) -> str | None:
    # 서명 검증 없이 읽는다(32-4) — 이 값으로는 우리 원장을 찾을 뿐, 상태는 Apple 조회가 정한다.
    try:
        payload = appstore_client.decode_jws(signed_payload)
        transaction = appstore_client.decode_jws(payload["data"]["signedTransactionInfo"])
    except (ValueError, TypeError, KeyError):
        return None

    original_id = transaction.get("originalTransactionId")
    return str(original_id) if original_id else None


def _apply_appstore_state(
    subscription: UserSubscription,
    original_id: str,
    environment: str,
    transaction: dict,
    apple_status: int | None,
    renewal: dict,
) -> None:
    """Apple 이 확인해 준 상태를 구독 행에 옮긴다. `next_billing_at` 은 비운다 — 우리가 청구하지 않는다."""
    revoked_at = _from_apple_ms(transaction.get("revocationDate"))
    ends = [
        moment
        for moment in (
            _from_apple_ms(transaction.get("expiresDate")),
            _from_apple_ms(renewal.get("gracePeriodExpiresDate")),
        )
        if moment is not None
    ]
    # 환불·취소면 그 시각에 끝난다. 만료 시각을 모르면 **지금 끝난 것**으로 둔다 — 기간이 NULL 인 유료
    # 구독은 만료되지 않는 것으로 해석되므로(get_effective_plan), 모른다고 무기한을 줄 수는 없다.
    period_end = revoked_at or (max(ends) if ends else datetime.now(UTC))
    auto_renew_off = renewal.get("autoRenewStatus") == 0
    status = _APPLE_STATUS.get(apple_status, STATUS_ACTIVE)

    if status == STATUS_ACTIVE and auto_renew_off:
        # 토스 해지와 같은 모양 — 기간까지는 플러스, 그 뒤엔 읽을 때 무료로 해석된다.
        status = STATUS_CANCELED

    subscription.plan_code = PLUS_PLAN_CODE
    subscription.provider = PROVIDER_APPSTORE
    subscription.status = status
    subscription.current_period_end = period_end
    subscription.next_billing_at = None
    subscription.cancel_at_period_end = auto_renew_off
    subscription.store_original_transaction_id = original_id
    subscription.store_product_id = transaction.get("productId")
    subscription.store_environment = environment
    # offerType 1 = 도입 오퍼. 우리 도입 오퍼는 7일 무료 체험 하나라, 할인 유형이 없던 옛 페이로드도 체험으로 본다.
    subscription.is_trial = (
        transaction.get("offerType") == 1
        and transaction.get("offerDiscountType", "FREE_TRIAL") == "FREE_TRIAL"
    )


def _from_apple_ms(value: object) -> datetime | None:
    # Apple 날짜는 UNIX epoch 밀리초다.
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None

    return datetime.fromtimestamp(value / 1000, tz=UTC)


# ---- Google Play 구독 (DATA_MODEL 33-3·33-4) ----
# 32장과 같은 원칙이다 — 앱이 보낸 purchaseToken 과 RTDN 본문은 조회 키일 뿐이고, 상태·기간은 서비스 계정으로
# Google 에 다시 물은 응답만 쓴다. 사용자 문구는 스토어 공통이라 App Store 의 것을 그대로 쓴다.

PLAY_PENDING_MESSAGE = "결제가 아직 끝나지 않았어요. 결제가 완료되면 다시 확인해주세요."

# subscriptionsv2 의 subscriptionState(접두 SUBSCRIPTION_STATE_ 를 뗀 값) → 우리 status. 만료 강등은 기간으로 읽을 때
# 해석한다(get_effective_plan). PENDING·PENDING_PURCHASE_CANCELED 는 결제가 끝나지 않아 부여하지 않는다.
_PLAY_STATUS = {
    "ACTIVE": STATUS_ACTIVE,
    "IN_GRACE_PERIOD": STATUS_PAST_DUE,  # 유예 — 이용권 유지(expiryTime 이 유예 끝)
    "ON_HOLD": STATUS_PAST_DUE,
    "PAUSED": STATUS_PAST_DUE,
    "CANCELED": STATUS_CANCELED,  # 자동 갱신 해지 — expiryTime 까지는 플러스
    "EXPIRED": STATUS_CANCELED,
}
_PLAY_PENDING_STATES = frozenset({"PENDING", "PENDING_PURCHASE_CANCELED"})
_PLAY_ACK_PENDING = "ACKNOWLEDGEMENT_STATE_PENDING"
# RFC 3339 (Google 은 소수 초를 0·3·6·9자리로 준다 — 3.10 의 fromisoformat 은 9자리·Z 를 못 읽는다).
_RFC3339 = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class PlayConflictError(Exception):
    """이 Google Play 구독은 다른 회원 것이다. api 가 409 로 바꾼다 — AppStoreConflictError 와 같은 이유로 400 과 가른다."""


def verify_play_purchase(
    db: Session, user_id: int, product_id: str, purchase_token: str
) -> UserSubscription:
    """앱이 받은 purchaseToken 을 Google 에 다시 물어 플러스를 붙인다 (33-3).

    실패: BadRequestError(플러스 상품 아님·구매 없음·결제 대기 → 400) · PlayConflictError(남의 구독 → 409) ·
    PlayUnavailableError(키 미설정·Google 조회 실패 → 503). acknowledge 는 서버가 한다 — 3일 안에 안 하면 Google 이
    자동 환불한다. 토스 원장(payments)에는 쓰지 않고 최근 결제 주문을 스토어 원장(store_transactions, 35장)에 남긴다.
    """
    # 앱이 말한 상품부터 거른다 — 플러스가 아니면 Google 을 부를 이유가 없다. 실제 상품은 Google 응답으로 다시 본다.
    if product_id not in PLUS_PRODUCT_IDS:
        raise BadRequestError(APPSTORE_NOT_PLUS_MESSAGE)

    purchase = play_client.get_subscription(purchase_token)

    if purchase is None:
        raise BadRequestError(APPSTORE_NOT_FOUND_MESSAGE)

    item = _play_plus_item(purchase)

    if item is None:
        raise BadRequestError(APPSTORE_NOT_PLUS_MESSAGE)

    state = _play_state(purchase)

    if state in _PLAY_PENDING_STATES:
        raise BadRequestError(PLAY_PENDING_MESSAGE)

    masked = play_client.mask_token(purchase_token)
    # 비어 있으면 통과시킨다 — 프로모션 코드처럼 앱 밖에서 시작한 구매에는 없다. 그때 소유권은 토큰 UNIQUE 가 지킨다.
    account = (purchase.get("externalAccountIdentifiers") or {}).get("obfuscatedExternalAccountId")

    if account and str(account).lower() != app_account_token(user_id):
        logger.info(f"play verify account mismatch user_id={user_id} token={masked}")
        raise PlayConflictError(APPSTORE_CONFLICT_MESSAGE)

    # 월간↔연간 변경·재구독은 새 토큰을 주고 linkedPurchaseToken 이 옛 토큰이다. 옛 토큰이 이 회원 것이면 아래에서
    # 같은 행의 토큰을 새것으로 갈아 끼운다. 다른 회원 것인데 이 구매를 **이 회원이 샀다는 표식**(obfuscated)이 있으면
    # 같은 구글 계정으로 다른 회원 계정에서 다시 산 것이라 산 회원에게 옮기고(32-10), 표식이 없으면 409 다.
    linked = purchase.get("linkedPurchaseToken")
    linked_owner_id = _play_token_owner(db, linked) if isinstance(linked, str) and linked else None
    previous_owner_id = linked_owner_id if account and linked_owner_id not in (None, user_id) else None

    if _play_token_owner(db, purchase_token) not in (None, user_id) or (
        previous_owner_id is None and linked_owner_id not in (None, user_id)
    ):
        logger.info(f"play verify owned by other user_id={user_id} token={masked}")
        raise PlayConflictError(APPSTORE_CONFLICT_MESSAGE)

    # 주문 조회는 acknowledge **전에** 한다 — 원장을 못 쓰면 구독도 쓰지 않는데(503), 확인을 먼저 해 버리면 돈은
    # 나가고 플러스는 없는 상태가 남는다. 확인 전이면 끝내 실패해도 Google 이 3일 뒤 자동 환불한다.
    ledger_rows = _play_ledger_rows(purchase)

    # 이미 끝난 구독은 확인할 것이 없다(대개 확인하지 않아 자동 환불된 구매다).
    if purchase.get("acknowledgementState") == _PLAY_ACK_PENDING and state != "EXPIRED":
        if not play_client.acknowledge(item["productId"], purchase_token):
            raise BadRequestError(APPSTORE_NOT_FOUND_MESSAGE)

    subscription = get_subscription(db, user_id)

    if previous_owner_id is not None:
        _release_store_subscription(db, previous_owner_id, PROVIDER_PLAY)
        logger.info(f"play verify moved user_id={user_id} from={previous_owner_id} token={masked}")

    _apply_play_state(subscription, purchase_token, purchase)

    try:
        # 원장 INSERT 가 위 구독 변경을 먼저 flush 한다 — UNIQUE 위반은 여기서도 날 수 있어 try 안에 둔다.
        _record_store_transactions(db, user_id, PROVIDER_PLAY, ledger_rows)
        db.commit()
    except IntegrityError:
        # 같은 토큰을 두 회원이 동시에 확인했다 — UNIQUE 가 늦게 온 쪽을 막았다.
        db.rollback()
        raise PlayConflictError(APPSTORE_CONFLICT_MESSAGE) from None

    logger.info(
        f"play verify ok user_id={user_id} token={masked} env={subscription.store_environment} "
        f"status={subscription.status}"
    )
    return subscription


def handle_play_notification(db: Session, body: object) -> str:
    """실시간 개발자 알림(RTDN, Pub/Sub push) (33-4). **본문을 믿지 않는다** — 우리 패키지의 구독 알림 토큰 하나만
    꺼내고, 원장에 없는 토큰이면 Google 을 부르지 않고 버린다(증폭 통로 차단, 29장). 있으면 다시 조회한 결과로만
    갱신한다 — `notificationType` 으로 상태를 정하지 않는다. 반환값은 로그용 라벨이다(응답에 싣지 않는다).

    PlayUnavailableError 는 올려 보낸다 → 503 → Pub/Sub 이 재전송한다.
    """
    purchase_token = _play_notification_token(body)

    if purchase_token is None:
        return "ignored"

    subscription = db.scalar(
        select(UserSubscription).where(UserSubscription.store_purchase_token == purchase_token)
    )

    if subscription is None:
        return "unknown"

    purchase = play_client.get_subscription(purchase_token)

    if purchase is None:
        # 우리 원장엔 있는데 Google 이 모른다 — 재전송해도 같은 답이라 닫는다. 원장은 건드리지 않는다.
        logger.error(f"play notification token unknown to google token={play_client.mask_token(purchase_token)}")
        return "not-found"

    if _play_plus_item(purchase) is None or _play_state(purchase) in _PLAY_PENDING_STATES:
        return "ignored"

    ledger_rows = _play_ledger_rows(purchase)
    # Google 을 기다리는 사이에 이 토큰의 구독이 다른 회원에게 옮겨 갔을 수 있다(32-10) — App Store 알림과 같은 이유로
    # 붙어 있는 회원을 잠그고 다시 읽는다.
    subscription = db.scalar(
        select(UserSubscription)
        .where(UserSubscription.store_purchase_token == purchase_token)
        .with_for_update()
    )

    if subscription is None:
        return "unknown"

    _apply_play_state(subscription, purchase_token, purchase)
    _record_store_transactions(db, subscription.user_id, PROVIDER_PLAY, ledger_rows)
    db.commit()
    logger.info(
        f"play notification applied user_id={subscription.user_id} "
        f"token={play_client.mask_token(purchase_token)} status={subscription.status}"
    )
    return "updated"


def _play_notification_token(body: object) -> str | None:
    # Pub/Sub push 본문 {message: {data}} — data 는 base64 JSON(DeveloperNotification). 테스트·일회성 상품 알림과
    # 다른 패키지의 알림은 여기서 버린다.
    try:
        notification = json.loads(base64.b64decode(body["message"]["data"]))
        package = notification["packageName"]
        purchase_token = notification["subscriptionNotification"]["purchaseToken"]
    except (ValueError, TypeError, KeyError):
        return None

    if package != play_client.GOOGLE_PLAY_PACKAGE_NAME or not isinstance(purchase_token, str):
        return None

    return purchase_token or None


def _play_token_owner(db: Session, purchase_token: str) -> int | None:
    return db.scalar(
        select(UserSubscription.user_id).where(UserSubscription.store_purchase_token == purchase_token)
    )


def _play_state(purchase: dict) -> str:
    return str(purchase.get("subscriptionState") or "").removeprefix("SUBSCRIPTION_STATE_")


def _play_plus_item(purchase: dict) -> dict | None:
    """플러스 상품 line item 중 만료가 가장 늦은 것. 없으면 None."""
    items = [
        item
        for item in purchase.get("lineItems") or []
        if isinstance(item, dict) and item.get("productId") in PLUS_PRODUCT_IDS
    ]

    if not items:
        return None

    return max(items, key=lambda item: _from_google_time(item.get("expiryTime")) or _EPOCH)


def _apply_play_state(subscription: UserSubscription, purchase_token: str, purchase: dict) -> None:
    """Google 이 확인해 준 상태를 구독 행에 옮긴다. `next_billing_at` 은 비운다 — 우리가 청구하지 않는다."""
    item = _play_plus_item(purchase)
    # 만료 시각을 모르면 **지금 끝난 것**으로 둔다 — 기간이 NULL 인 유료 구독은 만료되지 않는 것으로 해석되므로
    # (get_effective_plan) 모른다고 무기한을 줄 수는 없다 (32-9 와 같다).
    period_end = _from_google_time(item.get("expiryTime")) or datetime.now(UTC)
    # proto3 JSON 은 false 를 싣지 않는다 — 자동 갱신이 꺼지면 autoRenewEnabled 가 아예 빠진다. true 일 때만 켜짐이다.
    auto_renew = (item.get("autoRenewingPlan") or {}).get("autoRenewEnabled") is True
    status = _PLAY_STATUS.get(_play_state(purchase), STATUS_ACTIVE)

    if status == STATUS_ACTIVE and not auto_renew:
        # 토스 해지와 같은 모양 — 기간까지는 플러스, 그 뒤엔 읽을 때 무료로 해석된다.
        status = STATUS_CANCELED

    subscription.plan_code = PLUS_PLAN_CODE
    subscription.provider = PROVIDER_PLAY
    subscription.status = status
    subscription.current_period_end = period_end
    subscription.next_billing_at = None
    subscription.cancel_at_period_end = not auto_renew
    subscription.store_purchase_token = purchase_token
    subscription.store_product_id = item.get("productId")
    subscription.store_environment = _play_environment(purchase)
    # Play 플러스에는 체험 오퍼가 없다 (33-1).
    subscription.is_trial = False


def _play_environment(purchase: dict) -> str:
    # 라이선스 테스터의 테스트 카드 구매면 testPurchase 가 (빈 객체로) 온다.
    return "Test" if "testPurchase" in purchase else "Production"


def _from_google_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None

    match = _RFC3339.fullmatch(value)

    if match is None:
        return None

    seconds, fraction, zone = match.groups()
    micro = (fraction or "").ljust(6, "0")[:6]

    try:
        parsed = datetime.fromisoformat(f"{seconds}.{micro}{'+00:00' if zone == 'Z' else zone}")
    except ValueError:
        return None

    return parsed.astimezone(UTC)


# ---- 스토어 결제 원장 (DATA_MODEL 35장) ----
# user_subscriptions 는 현재 상태만 덮어쓴다. 결제 1건마다의 이력은 store_transactions 에 남는다 — 값은 위 확인·알림이
# 우리 키로 다시 물은 응답에서만 온다. 원장 조회가 실패하면 구독도 쓰지 않는다(503 → 앱·스토어가 다시 부른다).

# orders.get 의 state → 원장 status. 환불 대기는 아직 돈이 돌아가지 않았으니 paid 다.
_PLAY_ORDER_STATUS = {
    "PROCESSED": "paid",
    "PENDING_REFUND": "paid",
    "REFUNDED": "refunded",
    "PARTIALLY_REFUNDED": "partially_refunded",
    "PENDING": "pending",
    "CANCELED": "canceled",
}
# 탈퇴로 삭제 처리된 결제 기록의 보존 기간 — 전자상거래법 시행령 제6조(대금결제·재화 공급 기록 5년), 처리방침 8항.
STORE_LEDGER_RETENTION_YEARS = 5
# 같은 거래를 다시 받으면 이 값들만 새로 쓴다. user_id·deleted_at 은 빠져 있다(_record_store_transactions).
_LEDGER_REFRESHED = (
    "product_id", "environment", "status", "purchased_at", "period_end", "amount", "currency", "refunded_at",
)


def _appstore_ledger_rows(history: list[dict], original_id: str, environment: str) -> list[dict]:
    # 거래 이력은 그 Apple ID 의 이 앱 거래 전부다 — 이 구독(originalTransactionId)의 것만 이 회원 원장에 넣는다.
    return [
        {
            "transaction_id": str(transaction["transactionId"]),
            "product_id": transaction.get("productId"),
            "environment": environment,
            "status": "refunded" if transaction.get("revocationDate") else "paid",
            "purchased_at": _from_apple_ms(transaction.get("purchaseDate")),
            "period_end": _from_apple_ms(transaction.get("expiresDate")),
            "amount": _apple_amount(transaction.get("price")),
            "currency": transaction.get("currency"),
            "refunded_at": _from_apple_ms(transaction.get("revocationDate")),
        }
        for transaction in history
        if transaction.get("transactionId") and str(transaction.get("originalTransactionId")) == original_id
    ]


def _apple_amount(price: object) -> Decimal | None:
    # Apple price 는 밀리 단위 정수다(4,900원 → 4900000).
    if not isinstance(price, int) or isinstance(price, bool):
        return None

    return Decimal(price) / 1000


def _play_ledger_rows(purchase: dict) -> list[dict]:
    """플러스 line item 의 최근 결제 주문을 orders.get 으로 받아 원장 행으로 만든다. 주문 번호가 없으면 빈 목록.

    shortcut: 최근 주문만 본다 — 갱신은 RTDN 마다 새 주문이 최근 주문이 되어 남고, 환불은 대개 해지와 함께 와
    재조회가 그 주문을 다시 본다. 지난 주문 하나만 따로 환불되면 원장에 안 잡힌다 — 필요해지면 RTDN 의
    voidedPurchaseNotification.orderId 로 그 주문을 다시 조회한다.
    """
    item = _play_plus_item(purchase) or {}
    order_id = item.get("latestSuccessfulOrderId") or purchase.get("latestOrderId")

    if not isinstance(order_id, str) or not order_id:
        return []

    order = play_client.get_order(order_id)

    if order is None:
        return []

    line = next((li for li in order.get("lineItems") or [] if isinstance(li, dict)), {})
    history = order.get("orderHistory") or {}
    partial = [event for event in history.get("partialRefundEvents") or [] if isinstance(event, dict)]
    refunded_at = (history.get("refundEvent") or {}).get("eventTime") or (
        partial[-1].get("processTime") or partial[-1].get("createTime") if partial else None
    )
    total = order.get("total") or {}
    state = str(order.get("state") or "")

    return [
        {
            "transaction_id": order_id,
            "product_id": line.get("productId") or item.get("productId"),
            "environment": _play_environment(purchase),
            "status": _PLAY_ORDER_STATUS.get(state, state.lower() or "unknown"),
            "purchased_at": _from_google_time(order.get("createTime")),
            "period_end": _from_google_time((line.get("subscriptionDetails") or {}).get("servicePeriodEndTime")),
            "amount": _google_money(total),
            "currency": total.get("currencyCode"),
            "refunded_at": _from_google_time(refunded_at),
        }
    ]


def _google_money(money: dict) -> Decimal | None:
    # Money = units(정수 문자열) + nanos(10⁻⁹). 0 은 proto3 JSON 이 빼고 보낸다 — 통화만 있으면 0 원이다.
    if not isinstance(money, dict) or not money.get("currencyCode"):
        return None

    try:
        return Decimal(str(money.get("units") or 0)) + Decimal(int(money.get("nanos") or 0)) / 10**9
    except (InvalidOperation, ValueError, TypeError):
        return None


def _record_store_transactions(db: Session, user_id: int, provider: str, rows: list[dict]) -> None:
    """원장 upsert — 같은 거래를 다시 받으면 상태(환불 등)만 새로 쓴다. **user_id·deleted_at 은 덮지 않는다** — 탈퇴로
    삭제 처리된 옛 행을 같은 Apple ID·Google 계정으로 다시 가입한 새 회원에게 잇거나 되살리지 않는다."""
    # 한 INSERT 안에 같은 키가 두 번 있으면 ON CONFLICT DO UPDATE 가 실패한다.
    unique_rows = {row["transaction_id"]: row for row in rows}

    if not unique_rows:
        return

    statement = pg_insert(StoreTransaction).values(
        [{**row, "user_id": user_id, "provider": provider} for row in unique_rows.values()]
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["provider", "transaction_id"],
            set_={**{column: statement.excluded[column] for column in _LEDGER_REFRESHED}, "updated_at": func.now()},
        )
    )


def purge_expired_store_transactions(db: Session, now: datetime | None = None) -> int:
    """삭제 처리된(탈퇴 회원) 결제 기록 중 결제일로부터 보존 기간이 지난 행을 물리 삭제한다. 정기 배치용(멱등).

    탈퇴하지 않은 회원의 기록은 지우지 않는다 — 그 회원의 계정 정보이고, 탈퇴하면 그때부터 이 규칙을 탄다.
    """
    now = now or datetime.now(UTC)

    try:
        cutoff = now.replace(year=now.year - STORE_LEDGER_RETENTION_YEARS)
    except ValueError:  # 2월 29일
        cutoff = now.replace(year=now.year - STORE_LEDGER_RETENTION_YEARS, day=28)

    deleted = db.execute(
        delete(StoreTransaction).where(
            StoreTransaction.deleted_at.is_not(None),
            func.coalesce(StoreTransaction.purchased_at, StoreTransaction.created_at) < cutoff,
        )
    ).rowcount
    db.commit()
    return deleted


# 402 문구에 요금제·업그레이드를 쓰지 않는다(2026-09-29) — 출시는 무료이고 유료화는 인앱 결제로
# 한다. 앱에서 판매 경로 없이 '업그레이드'를 권하면 스토어 심사(3.1.1)에 걸린다.
def _quota_message(plan: Plan) -> str:
    return (
        f"사진 인식은 하루 {plan.daily_vision_quota}건까지 쓸 수 있어요. "
        "내일 0시에 다시 쓸 수 있고, 오늘은 직접 입력으로 기록할 수 있어요."
    )


# ---- 그룹·반려동물 한도 ----
# 그룹 자원의 한도는 언제나 **그룹 소유자(owner)의 요금제**로 판정한다. 참여자가 무료 회원이어도
# 소유자가 결제한 정원 안에서는 들어올 수 있다 — 정원을 산 사람은 소유자다.

def _ensure_under(plan: Plan, used: int, limit: int, resource: str, message: str) -> None:
    if used >= limit:
        raise PlanLimitError(message, resource=resource, plan_code=plan.code, limit=limit)


def ensure_can_create_group(db: Session, owner_id: int) -> None:
    plan = get_user_plan(db, owner_id, for_update=True)
    owned = int(
        db.scalar(select(func.count()).select_from(Group).where(Group.owner_id == owner_id))
    )
    _ensure_under(
        plan,
        owned,
        plan.max_owned_groups,
        RESOURCE_OWNED_GROUPS,
        f"그룹은 {plan.max_owned_groups}개까지 만들 수 있어요.",
    )


def ensure_can_add_member(db: Session, group: Group) -> None:
    plan = get_user_plan(db, group.owner_id, for_update=True)
    member_count = int(
        db.scalar(
            select(func.count()).select_from(GroupMember).where(GroupMember.group_id == group.id)
        )
    )
    # 한도는 "본인(owner) 제외 추가 인원"이다. 정원 = max_group_members + 1.
    _ensure_under(
        plan,
        max(member_count - 1, 0),
        plan.max_group_members,
        RESOURCE_GROUP_MEMBERS,
        f"이 그룹은 만든 사람 외 {plan.max_group_members}명까지 참여할 수 있어요.",
    )


def ensure_can_create_pet(db: Session, owner_id: int) -> None:
    plan = get_user_plan(db, owner_id, for_update=True)
    owned = int(
        db.scalar(
            select(func.count())
            .select_from(Pet)
            .where(Pet.owner_id == owner_id, Pet.deleted_at.is_(None))
        )
    )
    _ensure_under(
        plan,
        owned,
        plan.max_pets,
        RESOURCE_PETS,
        f"{plan.label_ko} 요금제는 반려동물을 {plan.max_pets}마리까지 등록할 수 있습니다. "
        "요금제를 업그레이드해주세요.",
    )


def ensure_can_attach_pet(db: Session, group: Group) -> None:
    plan = get_user_plan(db, group.owner_id, for_update=True)
    attached = int(
        db.scalar(
            select(func.count()).select_from(GroupPet).where(GroupPet.group_id == group.id)
        )
    )
    _ensure_under(
        plan,
        attached,
        plan.max_pets,
        RESOURCE_PETS,
        f"이 그룹은 {plan.label_ko} 요금제라 반려동물을 {plan.max_pets}마리까지 참여시킬 수 있습니다. "
        "그룹 소유자가 요금제를 업그레이드해야 합니다.",
    )
