"""Keep human outline decisions separate from generated evidence."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "047_outline_review"
down_revision = "046_embedding_space"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chapter_outline_reviews",
        sa.Column("chapter_id", sa.String(32), sa.ForeignKey("chapters.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("basis", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("decisions", JSONB(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_outline_review_version_positive"),
    )


def downgrade() -> None:
    op.drop_table("chapter_outline_reviews")
