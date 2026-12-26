from datetime import date
from typing import Literal
from uuid import UUID, uuid4

from db import (
    change_meal,
    family_emails,
    insert_meal,
    lock_version,
    mark_finished,
    meals_of,
    set_slot,
)
from fastapi import FastAPI
from grelmicro import Grelmicro
from grelmicro.http import (
    ConditionalRequests,
    IdempotentRequests,
    check_precondition,
    route_scoped,
)
from grelmicro.integrations.fastapi import TransactionConnection
from grelmicro.outbox import Message, Outbox
from grelmicro.providers.postgres import PostgresProvider
from mail import render, send_email
from pydantic import BaseModel

# Reads POSTGRES_URL. Tables get the grelmicro_ prefix.
postgres = PostgresProvider(table_names="prefixed")
outbox = Outbox(postgres)  # a table in the same Postgres
micro = Grelmicro(
    uses=[
        postgres,
        outbox,
        # A retry with the same key gets the first answer.
        IdempotentRequests(
            postgres, key=route_scoped, fingerprint_body=True
        ),
        # Reads the version the phone sends back.
        ConditionalRequests(),
    ]
)
app = FastAPI()
micro.install(app)


# The intent, not the rendered email.
class PlanReady(BaseModel):
    to: str
    week: str


# Runs in the relay, retried with backoff on failure.
@outbox.handler(PlanReady)
async def send_plan_ready(message: Message[PlanReady]) -> None:
    assert message.data is not None
    mail = render("plan_ready", week=message.data.week)
    await send_email(message.data.to, mail)


class Plan(BaseModel):
    week: str


@app.post("/plans/{week}/finish")
async def finish_plan(week: str) -> Plan:
    async with (
        postgres.client.acquire() as conn,
        conn.transaction(),
    ):
        # A retry finds the plan finished: no new emails.
        if not await mark_finished(conn, week):
            return Plan(week=week)
        # One message per person, saved with the plan.
        for email in await family_emails(conn):
            await outbox.publish(
                conn, PlanReady(to=email, week=week)
            )
    return Plan(week=week)


class Slot(BaseModel):
    recipe: str


# One dinner per date: setting it twice keeps one row.
@app.put("/slots/{day}/{meal_type}")
async def put_slot(
    day: date, meal_type: Literal["lunch", "dinner"], slot: Slot
) -> Slot:
    async with postgres.client.acquire() as conn:
        await set_slot(conn, day, meal_type, slot.recipe)
    return slot


class Meal(BaseModel):
    recipe: str


class Added(BaseModel):
    id: UUID


# The meal and its answer commit together.
@app.post("/plans/{week}/meals")
async def add_meal(
    week: str, meal: Meal, conn: TransactionConnection
) -> Added:
    meal_id = uuid4()
    await insert_meal(conn, meal_id, week, meal.recipe)
    return Added(id=meal_id)


class SavedMeal(BaseModel):
    id: UUID
    recipe: str
    version: int


# Each meal in the plan carries its own version.
@app.get("/plans/{week}/meals")
async def read_plan(week: str) -> list[SavedMeal]:
    async with postgres.client.acquire() as conn:
        meals = await meals_of(conn, week)
    return [SavedMeal(**meal) for meal in meals]


# Refused if the meal changed since the phone read it.
@app.put("/meals/{meal_id}")
async def edit_meal(meal_id: UUID, meal: Meal) -> SavedMeal:
    async with (
        postgres.client.acquire() as conn,
        conn.transaction(),
    ):
        # Other changes to this meal wait here.
        version = await lock_version(conn, meal_id)
        # Compares it with the If-Match header.
        check_precondition(version)
        new = await change_meal(conn, meal_id, meal.recipe)
    return SavedMeal(id=meal_id, recipe=meal.recipe, version=new)
