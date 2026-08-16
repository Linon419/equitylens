"""Use Nemotron embeddings with 2048-dimensional half vectors."""

from collections.abc import Sequence

from alembic import op
from pgvector.sqlalchemy import HALFVEC, Vector

revision: str = "20260816_0006"
down_revision: str | None = "20260714_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "ix_filing_chunk_embedding_hnsw"


def upgrade() -> None:
    _replace_embedding_column(
        existing_type=Vector(1_536),
        target_type=HALFVEC(2_048),
        postgres_using="embedding::halfvec(2048)",
        operator_class="halfvec_cosine_ops",
    )


def downgrade() -> None:
    _replace_embedding_column(
        existing_type=HALFVEC(2_048),
        target_type=Vector(1_536),
        postgres_using="embedding::vector(1536)",
        operator_class="vector_cosine_ops",
    )


def _replace_embedding_column(
    *,
    existing_type,
    target_type,
    postgres_using: str,
    operator_class: str,
) -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    op.execute("DELETE FROM filing_chunk")
    if dialect == "postgresql":
        op.execute(f"DROP INDEX IF EXISTS {INDEX_NAME}")
    if dialect == "sqlite":
        with op.batch_alter_table("filing_chunk", recreate="always") as batch:
            batch.alter_column(
                "embedding",
                existing_type=existing_type,
                type_=target_type,
                existing_nullable=False,
            )
    else:
        op.alter_column(
            "filing_chunk",
            "embedding",
            existing_type=existing_type,
            type_=target_type,
            existing_nullable=False,
            postgresql_using=postgres_using,
        )
    if dialect == "postgresql":
        op.execute(
            f"CREATE INDEX {INDEX_NAME} ON filing_chunk "
            f"USING hnsw (embedding {operator_class})"
        )
