import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Column, Integer, MetaData, Table, create_engine, inspect, text
from sqlmodel import SQLModel

from app.migrations.metadata_filter import include_object
from app.models import (  # noqa: F401
    auth_model,
    chat_model,
    company_model,
    job_model,
    market_model,
    research_model,
    supply_chain_model,
    user_model,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def test_include_object_ignores_only_reflected_legacy_item_in_default_schema() -> None:
    default_item = SimpleNamespace(schema=None)
    custom_schema_item = SimpleNamespace(schema="analytics")
    other_table = SimpleNamespace(schema=None)

    assert include_object(default_item, "item", "table", True, None) is False
    assert include_object(custom_schema_item, "item", "table", True, None) is True
    assert include_object(default_item, "item", "table", False, None) is True
    assert include_object(default_item, "item", "table", True, object()) is True
    assert include_object(default_item, "item", "column", True, None) is True
    assert include_object(other_table, "user", "table", True, None) is True
    assert include_object(other_table, "_probe_table", "table", True, None) is True


@pytest.mark.postgres
def test_legacy_item_table_survives_upgrade_and_autogenerate_filter() -> None:
    migration_url = os.environ.get("MIGRATION_TEST_URL", "").strip()
    if not migration_url:
        pytest.skip("MIGRATION_TEST_URL is not configured")

    env = {**os.environ, "DATABASE_URL": migration_url}
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout

    sa_url = migration_url
    if sa_url.startswith("postgres://"):
        sa_url = sa_url.replace("postgres://", "postgresql+psycopg2://", 1)
    elif sa_url.startswith("postgresql://"):
        sa_url = sa_url.replace("postgresql://", "postgresql+psycopg2://", 1)

    engine = create_engine(sa_url, future=True)
    probe_name = "_legacy_item_filter_probe"
    try:
        inspector = inspect(engine)
        assert "item" in inspector.get_table_names()
        fks = inspector.get_foreign_keys("item")
        assert any(
            fk["referred_table"] == "user"
            and fk["constrained_columns"] == ["owner_id"]
            and fk["referred_columns"] == ["id"]
            for fk in fks
        )

        with engine.connect() as connection:
            ctx = MigrationContext.configure(
                connection,
                opts={"include_object": include_object},
            )
            diffs = compare_metadata(ctx, SQLModel.metadata)
            assert not any(
                diff[0] == "remove_table" and diff[1].name == "item"
                for diff in diffs
                if isinstance(diff, tuple)
            )

        probe_meta = MetaData()
        Table(probe_name, probe_meta, Column("id", Integer, primary_key=True))
        probe_meta.create_all(engine)
        try:
            with engine.connect() as connection:
                ctx = MigrationContext.configure(
                    connection,
                    opts={"include_object": include_object},
                )
                diffs_with_probe = compare_metadata(ctx, SQLModel.metadata)
                assert any(
                    diff[0] == "remove_table" and diff[1].name == probe_name
                    for diff in diffs_with_probe
                    if isinstance(diff, tuple)
                )
                assert not any(
                    diff[0] == "remove_table" and diff[1].name == "item"
                    for diff in diffs_with_probe
                    if isinstance(diff, tuple)
                )
        finally:
            with engine.begin() as connection:
                connection.execute(text(f'DROP TABLE IF EXISTS "{probe_name}"'))
    finally:
        engine.dispose()
