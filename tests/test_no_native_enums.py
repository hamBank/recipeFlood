"""Enum-like columns are plain strings (CLAUDE.md, "Incident rules").

2026-12-21: adding MeasureUnit.handful made every recipe save that used it
fail on production Postgres (`invalid input value for enum measureunit`).
`recipeingredient.unit` was still a native enum whose database type had only
the original values. Nothing caught it: the tests build the schema with
create_all(), which makes the type from the current Python enum, and
`alembic check` does not compare enum values. This test fails on any model
column that would be a database enum, which is the only way that bug can
come back.
"""

import sqlalchemy as sa
from sqlmodel import SQLModel

import backend.models  # noqa: F401  (registers every table)


def test_no_column_is_a_native_database_enum():
    native = [
        f"{table.name}.{column.name}"
        for table in SQLModel.metadata.tables.values()
        for column in table.columns
        if isinstance(column.type, sa.Enum) and column.type.native_enum
    ]
    assert native == [], (
        "use SAEnum(..., native_enum=False, create_constraint=False, length=...) "
        f"for: {', '.join(native)}"
    )


def test_a_new_unit_saves_without_a_migration(client):
    # The production failure, end to end.
    response = client.post(
        "/recipes",
        json={
            "title": "Salad",
            "steps": [],
            "ingredients": [{"name": "baby spinach leaves", "quantity": 2, "unit": "handful"}],
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["ingredients"][0]["unit"] == "handful"
