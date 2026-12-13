"""동시 요청이 시도 횟수를 덜 세지 않는다 — 이메일 코드 틀린 횟수·로그인 실패 횟수 (2026-12-13 보안 점검).

읽고 `+= 1` 해서 쓰면 동시에 온 요청들이 같은 값을 읽어 한 번으로 덮는다. 코드 5회·로그인 10회 제한이
동시 요청 수만큼 풀린다. 행을 `FOR UPDATE` 로 잠가 막는다.

conftest 의 `db` 는 한 연결 안의 SAVEPOINT 라 동시성을 재현할 수 없다 — 여기서는 연결 둘이 실제로 커밋한다.
고유 주소로 만들고 끝나면 지운다.
"""

import threading
import time
import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.orm import Session

from models.auth_model import EmailVerificationCode, User
from services import auth_service
from services.errors import BadRequestError
from timeutil import UTC

# 두 번째 요청이 첫 요청의 행 잠금에 막힐 때까지 기다리는 시간.
WAIT_SECONDS = 0.3


def _run_while_first_holds(first: Session, second) -> None:
    """첫 트랜잭션이 행을 고친 채 커밋하지 않은 사이에 두 번째 요청을 보내고, 그 뒤 첫 트랜잭션을 커밋한다."""
    thread = threading.Thread(target=second)
    thread.start()
    time.sleep(WAIT_SECONDS)
    first.commit()
    first.close()
    thread.join(10)
    assert not thread.is_alive()


def test_concurrent_wrong_codes_are_all_counted(_engine):
    email = f"race-{uuid.uuid4().hex[:10]}@example.com"
    now = datetime.now(UTC)

    with Session(_engine) as setup:
        row = EmailVerificationCode(
            email=email,
            purpose=auth_service.EMAIL_SIGNUP,
            code_hash=auth_service._hash_email_code(email, auth_service.EMAIL_SIGNUP, "123456"),
            expires_at=now + timedelta(minutes=10),
            created_at=now,
        )
        setup.add(row)
        setup.commit()
        row_id = row.id

    try:
        first = Session(_engine)
        auth_service._match_email_code(first, email, auth_service.EMAIL_SIGNUP, "000000")

        def second() -> None:
            with Session(_engine) as session:
                auth_service._match_email_code(session, email, auth_service.EMAIL_SIGNUP, "000000")
                session.commit()

        _run_while_first_holds(first, second)

        with Session(_engine) as check:
            assert check.get(EmailVerificationCode, row_id).attempt_count == 2
    finally:
        with Session(_engine) as cleanup:
            cleanup.execute(delete(EmailVerificationCode).where(EmailVerificationCode.email == email))
            cleanup.commit()


def test_concurrent_failed_logins_are_all_counted(_engine):
    email = f"race-{uuid.uuid4().hex[:10]}@example.com"

    with Session(_engine) as setup:
        user = User(
            email=email,
            password_hash=auth_service._hash_password("right-pass1"),
            nickname=f"race-{uuid.uuid4().hex[:8]}",
        )
        setup.add(user)
        setup.commit()
        user_id = user.id

    try:
        # 다른 로그인 실패가 횟수를 올린 채 아직 커밋하지 않은 상태.
        first = Session(_engine)
        first.get(User, user_id).failed_login_count += 1
        first.flush()
        errors: list[Exception] = []

        def second() -> None:
            with Session(_engine) as session:
                try:
                    auth_service.email_login(session, email, "wrong-pass1")
                except BadRequestError as error:
                    errors.append(error)

        _run_while_first_holds(first, second)

        assert len(errors) == 1
        with Session(_engine) as check:
            assert check.get(User, user_id).failed_login_count == 2
    finally:
        with Session(_engine) as cleanup:
            cleanup.execute(delete(User).where(User.id == user_id))
            cleanup.commit()
