"""체중 기록 수정 (`update_weight`) — 잰 시각 유지, 프로필 최신값 캐시, 소유자 검증."""

from datetime import datetime, timedelta

import pytest

from factories import make_user
from services import health_service
from services.errors import NotFoundError
from timeutil import UTC

NOW = datetime.now(UTC)


def _profile(db, user):
    return health_service.upsert_profile(db, user.id, "female", 1980, 160, 60, "light")


def test_latest_log_updates_profile_and_keeps_measured_at(db, user):
    profile = _profile(db, user)
    log = health_service.create_weight(db, user.id, 705, NOW)

    updated = health_service.update_weight(db, user.id, log.id, 70.5)

    assert float(updated.weight_kg) == 70.5
    assert updated.measured_at == NOW
    assert float(profile.weight_kg) == 70.5


def test_older_log_leaves_profile(db, user):
    profile = _profile(db, user)
    old = health_service.create_weight(db, user.id, 72, NOW - timedelta(days=7))
    health_service.create_weight(db, user.id, 70, NOW)

    health_service.update_weight(db, user.id, old.id, 71)

    assert float(profile.weight_kg) == 70


def test_other_users_log_is_hidden(db, user):
    log = health_service.create_weight(db, user.id, 70, NOW)
    other = make_user(db, kakao_id="weight-other")

    with pytest.raises(NotFoundError):
        health_service.update_weight(db, other.id, log.id, 50)

    assert float(log.weight_kg) == 70
