"""Chat attachments, and a purpose for emailed codes (sign-up vs reset).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    offline = context.is_offline_mode()
    inspector = None if offline else sa.inspect(op.get_bind())

    if offline or not inspector.has_table("attachments"):
        op.create_table(
            "attachments",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.String(length=36), nullable=False),
            sa.Column("message_id", sa.String(length=36), nullable=True),
            sa.Column("filename", sa.String(length=255), nullable=False),
            sa.Column("content_type", sa.String(length=127), nullable=False),
            sa.Column("size_bytes", sa.Integer(), nullable=False),
            sa.Column("kind", sa.String(length=16), nullable=False),
            sa.Column("text_content", sa.Text(), nullable=True),
            sa.Column("data", sa.LargeBinary(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(
                ["message_id"], ["messages.id"], ondelete="CASCADE"
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_attachments_message_id", "attachments", ["message_id"])
        op.create_index(
            "ix_attachments_user_id_created_at",
            "attachments",
            ["user_id", "created_at"],
        )

    columns = (
        set()
        if offline
        else {c["name"] for c in inspector.get_columns("email_verifications")}
    )
    if offline or "purpose" not in columns:
        with op.batch_alter_table("email_verifications") as batch:
            batch.add_column(
                sa.Column(
                    "purpose",
                    sa.String(length=16),
                    nullable=False,
                    server_default="signup",
                )
            )


def downgrade() -> None:
    with op.batch_alter_table("email_verifications") as batch:
        batch.drop_column("purpose")
    op.drop_index("ix_attachments_user_id_created_at", table_name="attachments")
    op.drop_index("ix_attachments_message_id", table_name="attachments")
    op.drop_table("attachments")
