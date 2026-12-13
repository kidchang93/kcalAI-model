"""nutrition estimate daily quota

DATA_MODEL.md 19·20장 (2026-12-13 보안 점검). `/api/nutrition/estimate` 가 미등록 라벨마다 Gemini 를 부르면서
사용량을 세지 않았다. 사진 인식 쿼터와 같은 카운터 행(`vision_usage_daily`, user_id + KST 날짜)에 칸 하나를 더해
같은 UPSERT 로 센다 — 탈퇴 연쇄는 이미 이 테이블을 지운다.

- `vision_usage_daily.estimate_count` (INTEGER, NOT NULL, 기본 0)

Revision ID: 0034_estimate_quota
Revises: 0033_store_transactions
Create Date: 2026-12-13
"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "0034_estimate_quota"
down_revision = "0033_store_transactions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "vision_usage_daily",
        sa.Column("estimate_count", sa.Integer(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("vision_usage_daily", "estimate_count")
