"""Alembic autogenerate filter for preserved legacy schema tables.

The historical ``item`` table was created in ``20260713_0001_initial`` before
EquityLens replaced the FastAPI starter template. Its ORM model was removed
from application code without issuing destructive DDL, so Alembic autogenerate
must ignore the reflected ``item`` table in the default schema rather than
proposing ``drop_table('item')``.
"""

from typing import Any

LEGACY_IGNORED_TABLES: frozenset[str] = frozenset({"item"})


def include_object(
    object_: Any,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: Any,
) -> bool:
    return not (
        type_ == "table"
        and reflected
        and compare_to is None
        and getattr(object_, "schema", None) is None
        and name in LEGACY_IGNORED_TABLES
    )
