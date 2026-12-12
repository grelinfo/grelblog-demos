"""Part 2: Two phones, one meal. Each test name ends with its rule id in SPEC.md."""

import importlib
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import STEPS, Database

FONDUE = {"recipe": "fondue"}
MEALS = "/plans/2026-W45/meals"


def test_setting_a_slot_twice_keeps_one_P2_R01(run, db: Database) -> None:
    app = run("4_add_meal")
    url = f"{app.url}/slots/2026-11-03/dinner"
    assert httpx.put(url, json={"recipe": "fondue"}).status_code == 200
    assert httpx.put(url, json={"recipe": "fondue"}).status_code == 200
    assert db.rows("SELECT recipe FROM slots") == [{"recipe": "fondue"}]


@pytest.mark.parametrize("step", ["4_add_meal_first", "4_add_meal"])
def test_without_a_key_adds_twice_P2_R02(run, db: Database, step: str) -> None:
    app = run(step)
    httpx.post(f"{app.url}{MEALS}", json=FONDUE)
    httpx.post(f"{app.url}{MEALS}", json=FONDUE)  # the same tap, sent again
    assert len(db.rows("SELECT * FROM meals")) == 2


def key() -> dict[str, str]:
    """What the phone sends: one new key per tap."""
    return {"Idempotency-Key": str(uuid.uuid4())}


def test_same_key_replays_the_answer_P2_R03(run, db: Database) -> None:
    app = run("4_add_meal")
    tap = key()
    first = httpx.post(f"{app.url}{MEALS}", json=FONDUE, headers=tap)
    again = httpx.post(f"{app.url}{MEALS}", json=FONDUE, headers=tap)
    assert first.status_code == again.status_code == 200
    assert again.json() == first.json()  # the same meal id
    assert again.headers["idempotent-replayed"] == "true"
    assert len(db.rows("SELECT * FROM meals")) == 1


def test_same_key_at_once_adds_once_P2_R04(run, db: Database) -> None:
    app = run("4_add_meal")
    tap = key()
    with ThreadPoolExecutor(max_workers=10) as pool:
        answers = list(
            pool.map(lambda _: httpx.post(f"{app.url}{MEALS}", json=FONDUE, headers=tap), range(10))
        )
    url = f"{app.url}{MEALS}"
    assert_one_meal(answers, retry=lambda: httpx.post(url, json=FONDUE, headers=tap))
    assert len(db.rows("SELECT * FROM meals")) == 1


def assert_one_meal(answers: list[httpx.Response], retry) -> None:
    """A duplicate still in flight gets 409. Its retry gets the first answer."""
    assert {a.status_code for a in answers} <= {200, 409}
    ids = {a.json()["id"] for a in answers if a.status_code == 200}
    assert len(ids) == 1
    again = retry()
    assert again.status_code == 200
    assert again.json()["id"] in ids
    assert again.headers["idempotent-replayed"] == "true"


def test_same_key_other_meal_refused_P2_R05(run, db: Database) -> None:
    app = run("4_add_meal")
    tap = key()
    assert httpx.post(f"{app.url}{MEALS}", json=FONDUE, headers=tap).status_code == 200
    other = httpx.post(f"{app.url}{MEALS}", json={"recipe": "pizza"}, headers=tap)
    assert other.status_code == 422
    assert db.rows("SELECT recipe FROM meals") == [{"recipe": "fondue"}]


def test_crash_after_the_write_adds_once_P2_R07(postgres_url, db: Database, monkeypatch) -> None:
    monkeypatch.setenv("POSTGRES_URL", postgres_url)
    monkeypatch.syspath_prepend(str(STEPS))
    sys.modules.pop("4_add_meal", None)
    step = importlib.import_module("4_add_meal")
    added = step.Added

    def crash_before_answer(**kwargs):  # the row is in, the answer is not stored
        monkeypatch.setattr(step, "Added", added)
        raise RuntimeError("the process dies here")

    monkeypatch.setattr(step, "Added", crash_before_answer)
    with TestClient(step.app, raise_server_exceptions=False) as client:
        tap = key()
        assert client.post(MEALS, json=FONDUE, headers=tap).status_code == 500
        assert client.post(MEALS, json=FONDUE, headers=tap).status_code == 200
    assert len(db.rows("SELECT * FROM meals")) == 1  # the first write rolled back


def test_new_tap_adds_another_meal_P2_R08(run, db: Database) -> None:
    app = run("4_add_meal")
    httpx.post(f"{app.url}{MEALS}", json=FONDUE, headers=key())
    httpx.post(f"{app.url}{MEALS}", json=FONDUE, headers=key())  # fondue twice, on purpose
    assert len(db.rows("SELECT * FROM meals")) == 2


def test_two_replicas_add_once_P2_R09(run, db: Database) -> None:
    one = run("4_add_meal", GREL_ENVIRONMENT="production")
    two = run("4_add_meal", GREL_ENVIRONMENT="production")
    # Behind one load balancer, both replicas see the same Host.
    tap = {**key(), "Host": "planner.example.com"}
    urls = [f"{app.url}{MEALS}" for app in (one, two)] * 5
    with ThreadPoolExecutor(max_workers=10) as pool:
        answers = list(pool.map(lambda url: httpx.post(url, json=FONDUE, headers=tap), urls))
    assert_one_meal(answers, retry=lambda: httpx.post(urls[0], json=FONDUE, headers=tap))
    assert len(db.rows("SELECT * FROM meals")) == 1
