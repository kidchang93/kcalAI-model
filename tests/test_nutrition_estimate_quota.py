"""미등록 음식의 LLM 영양 추정에 회원별 하루 상한이 있다 (2026-12-13 보안 점검, DATA_MODEL 19·20장).

상한이 없으면 아무 이름이나 보내 Gemini 를 무제한으로 부를 수 있다 — 비용이 나가고 키 한도가 차면 사진
인식까지 멈춘다. 넘으면 기존 404(수동 입력 유도)로 보낸다. Gemini 는 부르지 않는다(대체한다).
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.dependencies import get_current_user
from api.nutrition_api import router
from database import get_db
from main import add_service_error_handlers
from services import nutrition_service, subscription_service
from services.gemini_nutrition_service import NutritionEstimationError


@pytest.fixture
def gemini_calls(monkeypatch) -> list[str]:
    calls: list[str] = []

    def fake_estimate(label: str):
        calls.append(label)
        # 음식이 아니라고 답한다 — 적재되지 않아 매번 새 라벨로 LLM 을 탄다.
        raise NutritionEstimationError("음식 아님")

    monkeypatch.setattr(nutrition_service, "estimate_by_label", fake_estimate)
    return calls


@pytest.fixture
def client(db, user):
    app = FastAPI()
    app.include_router(router, prefix="/api")
    add_service_error_handlers(app)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user

    with TestClient(app) as test_client:
        yield test_client


def test_llm_estimates_stop_at_the_daily_limit(client, db, user, gemini_calls):
    limit = subscription_service.DAILY_ESTIMATE_LIMIT

    for index in range(limit + 1):
        # 공유 개발 DB 의 실제 음식과 유사도로도 겹치지 않을 이름.
        response = client.post("/api/nutrition/estimate", json={"food_label": f"zqxjvq{index}"})
        assert response.status_code == 404

    # 넘친 요청은 Gemini 를 부르지 않고 같은 404 로 수동 입력에 보낸다.
    assert len(gemini_calls) == limit
    # 사진 인식 쿼터는 쓰지 않는다.
    assert subscription_service.get_vision_usage(db, user.id) == 0
