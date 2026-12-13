import time
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from database import get_db
from models.auth_model import User
from services import consent_service
from services.auth_service import get_user_by_session_token


def extract_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None

    scheme, _, token = authorization.partition(" ")

    if scheme.lower() != "bearer" or not token.strip():
        return None

    return token.strip()


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    token = extract_bearer_token(authorization)

    if token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="로그인이 필요합니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = get_user_by_session_token(db, token)

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="세션이 만료되었거나 유효하지 않습니다. 다시 로그인해주세요.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user


# 로그인 전 인증 라우트(/api/auth/*)의 IP당 분당 요청 수 (2026-12-13 보안 점검). 이메일 로그인은 없는 주소에도 scrypt
# 를 돌리고, 코드 요청은 하루 메일 한도를 쓴다. 한 사람의 가입(코드·확인·닉네임·가입)·로그인 몇 번·재발송은 넉넉히 들어간다.
AUTH_RATE_LIMIT_PER_MINUTE = 10
_auth_rate_window = 0
_auth_rate_hits: dict[str, int] = {}


async def limit_auth_rate(request: Request) -> None:
    # shortcut: uvicorn 프로세스 하나의 메모리에서 고정 1분 창으로 센다 — 재시작하면 0 이 되고, 창 경계에서 2배까지
    # 몰릴 수 있고, 워커를 늘리거나 서버를 나누면 프로세스마다 따로 세서 그만큼 풀린다. 그렇게 되면 Redis 나 Caddy
    # 쪽 제한으로 옮긴다. async 라 이벤트 루프 하나에서만 돌아 dict 갱신이 겹치지 않는다.
    # IP 는 Caddy 가 X-Forwarded-For 를 접속 주소로 덮어 넘기고, uvicorn 이(--proxy-headers 기본값,
    # forwarded-allow-ips=127.0.0.1) 오른쪽부터 믿지 않는 첫 주소를 client 로 쓴다 — 클라이언트가 보낸 값으로는 못 바꾼다.
    global _auth_rate_window
    window = int(time.monotonic() // 60)

    if window != _auth_rate_window:
        _auth_rate_window = window
        _auth_rate_hits.clear()

    ip = request.client.host if request.client else ""
    _auth_rate_hits[ip] = _auth_rate_hits.get(ip, 0) + 1

    if _auth_rate_hits[ip] > AUTH_RATE_LIMIT_PER_MINUTE:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="요청이 너무 잦아요. 1분 뒤에 다시 시도해주세요.",
        )


def require_sensitive_consent(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> User:
    # 401(미로그인)은 get_current_user 가 처리한다. 여기는 로그인된 사용자의 동의 여부만 본다.
    # 버전이 낡은 동의도 403 이다 — 판정과 문구는 서비스가 정한다(ensure_sensitive_consent).
    consent_service.ensure_sensitive_consent(db, current_user.id)
    return current_user


# 라우트 시그니처용 별칭: `def read_goal(current_user: CurrentUser, db: DB):`
CurrentUser = Annotated[User, Depends(get_current_user)]
ConsentedUser = Annotated[User, Depends(require_sensitive_consent)]
DB = Annotated[Session, Depends(get_db)]
