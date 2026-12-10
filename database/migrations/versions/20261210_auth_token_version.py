"""Revoke existing sessions after password reset."""

from alembic import context, op
import sqlalchemy as sa


revision = "20261210_auth_security"
down_revision = "20261207_job_applications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = (
        set()
        if context.is_offline_mode()
        else {column["name"] for column in sa.inspect(op.get_bind()).get_columns("users")}
    )
    if context.is_offline_mode() or "auth_token_version" not in columns:
        op.add_column(
            "users",
            sa.Column(
                "auth_token_version",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
        )
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "totp_secret",
            existing_type=sa.String(length=32),
            type_=sa.String(length=256),
            existing_nullable=True,
        )


def downgrade() -> None:
    # Keep the additive security columns on downgrade. Shrinking the TOTP column
    # would truncate encrypted values; removing the token version would undo revocation.
    return
