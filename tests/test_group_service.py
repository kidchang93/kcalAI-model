"""그룹에서 내보낸 멤버는 예전 초대 코드로 다시 들어오지 못한다 (2026-12-13 보안 점검, DATA_MODEL 17장)."""

import pytest

from factories import make_user
from services import group_service
from services.errors import NotFoundError


def test_removed_member_cannot_rejoin_with_the_old_code(db):
    owner = make_user(db, kakao_id="group-owner", nickname="소유자")
    member = make_user(db, kakao_id="group-member", nickname="멤버")
    group = group_service.create_group(db, owner.id, "가족", "family")
    old_code = group["invite_code"]
    group_service.join_group(db, member.id, old_code)

    group_service.remove_member(db, owner.id, group["id"], member.id)

    with pytest.raises(NotFoundError):
        group_service.join_group(db, member.id, old_code)

    # 남은 멤버는 새 코드를 상세에서 본다.
    new_code = group_service.get_group_detail(db, owner.id, group["id"])["invite_code"]
    assert new_code != old_code
