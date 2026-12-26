"""The app's plain SQL, shared by every step. Not shown in the posts."""

from datetime import date
from uuid import UUID

from asyncpg import Connection
from fastapi import HTTPException

FINISH = """
UPDATE plans SET finished_at = now()
WHERE week = $1 AND finished_at IS NULL RETURNING week
"""


async def mark_finished(conn: Connection, week: str) -> bool:
    """Finish the plan. False if it was already finished."""
    return await conn.fetchval(FINISH, week) is not None


async def family_emails(conn: Connection) -> list[str]:
    rows = await conn.fetch(
        "SELECT email FROM family ORDER BY email"
    )
    return [row["email"] for row in rows]


async def set_slot(
    conn: Connection, day: date, meal_type: str, recipe: str
) -> None:
    await conn.execute(
        "INSERT INTO slots (day, meal_type, recipe) VALUES ($1, $2, $3)"
        " ON CONFLICT (day, meal_type) DO UPDATE SET recipe = $3",
        day,
        meal_type,
        recipe,
    )


async def insert_meal(
    conn: Connection, meal_id: UUID, week: str, recipe: str
) -> None:
    await conn.execute(
        "INSERT INTO meals (id, week, recipe) VALUES ($1, $2, $3)",
        meal_id,
        week,
        recipe,
    )


async def meals_of(conn: Connection, week: str) -> list[dict]:
    rows = await conn.fetch(
        "SELECT id, recipe, version FROM meals WHERE week = $1 ORDER BY recipe, id",
        week,
    )
    return [dict(row) for row in rows]


async def lock_version(conn: Connection, meal_id: UUID) -> int:
    """The meal's version. The meal stays locked until the transaction ends."""
    version = await conn.fetchval(
        "SELECT version FROM meals WHERE id = $1 FOR UPDATE",
        meal_id,
    )
    if version is None:
        raise HTTPException(404, "This meal was deleted")
    return version


async def change_meal(
    conn: Connection, meal_id: UUID, recipe: str
) -> dict:
    """Change the meal, add one to its version, and return it."""
    row = await conn.fetchrow(
        "UPDATE meals SET recipe = $2, version = version + 1 WHERE id = $1 RETURNING id, recipe, version",
        meal_id,
        recipe,
    )
    return dict(row)
