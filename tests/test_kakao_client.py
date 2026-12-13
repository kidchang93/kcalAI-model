"""카카오 연결 끊기(unlink)가 실패해도 로그에 카카오 회원번호가 남지 않는다 (2026-12-13 보안 점검).

탈퇴로 우리 쪽 개인정보는 지웠는데 실패 로그에 회원번호가 남으면 파기가 아니다. 카카오는 부르지 않는다.
"""

import logging

import pytest
import requests

from services import kakao_client

KAKAO_ID = "4812345678"


class _Response:
    status_code = 500


@pytest.mark.parametrize(
    "fake_post",
    [
        pytest.param(lambda *args, **kwargs: (_ for _ in ()).throw(requests.ConnectionError("down")), id="network"),
        pytest.param(lambda *args, **kwargs: _Response(), id="status"),
    ],
)
def test_unlink_failure_log_hides_kakao_id(monkeypatch, caplog, fake_post):
    monkeypatch.setattr(kakao_client, "KAKAO_ADMIN_KEY", "test-admin-key")
    monkeypatch.setattr(kakao_client.requests, "post", fake_post)

    with caplog.at_level(logging.ERROR):
        kakao_client.unlink(KAKAO_ID)

    assert "kakao unlink fail" in caplog.text
    assert KAKAO_ID not in caplog.text
