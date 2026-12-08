"""Track the job applications table in Alembic."""

from alembic import context, op
import sqlalchemy as sa


revision = "20261207_job_applications"
down_revision = "20261201_product_learning_events_phase19"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Older API starts used metadata.create_all before Alembic tracked this table.
    # Keep those installs intact while giving fresh databases a migration path.
    if not context.is_offline_mode() and sa.inspect(op.get_bind()).has_table(
        "job_applications"
    ):
        return

    op.create_table(
        "job_applications",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("source_name", sa.String(length=128), nullable=False),
        sa.Column("submit_mode", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("proposal", sa.Text(), nullable=False),
        sa.Column("bid_amount", sa.Float(), nullable=True),
        sa.Column("currency", sa.String(length=16), nullable=True),
        sa.Column("delivery_days", sa.Integer(), nullable=True),
        sa.Column("milestone_plan", sa.Text(), nullable=True),
        sa.Column("external_id", sa.String(length=256), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("response_payload", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_job_applications_job_id", "job_applications", ["job_id"])
    op.create_index("ix_job_applications_source_name", "job_applications", ["source_name"])
    op.create_index("ix_job_applications_user_id", "job_applications", ["user_id"])


def downgrade() -> None:
    # This table may predate this revision via metadata.create_all and may contain
    # user data. Retain it on downgrade rather than guessing whether it is safe to drop.
    return
